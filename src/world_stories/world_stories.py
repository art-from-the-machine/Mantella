"""World Stories: people in Skyrim who live through their own stories, without the player.

This is the part the rest of Mantella talks to. It learns the day from the game, decides when to check the stories, and does the work on
a background thread of its own, one thing at a time. See world-stories-doc.md in Mantella-Spell.
"""
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_stories.editable_list import ChangeRefused
from src.world_stories.story import PersonRef, Story
from src.world_stories.story_context import StoryContext
from src.world_stories.story_keeper import StoryKeeper, is_main_traveling, why_main_cannot_go_on
from src.world_stories.story_people import HOLD_NAMES, HOLDS_BY_ID, Answer, Character, Problem, StoryPeople
from src.world_stories.story_questions import DrawnPeople, Questions, is_due, new_stories_wanted
from src.world_stories.story_requests import RequestCancelled, StoryRequestFailed
from src.world_stories.story_store import FILE_NAME, Record, StoryStore
from src.world_stories.story_teller import NewStory, StoryTeller

log = get_topic_logger(LogTopic.WORLD_STORIES)

LONGEST_WAIT_FOR_ANSWERS = 60 # Seconds. Then the check goes on with the last answers of the game
MOST_FAILURES_IN_A_ROW = 2 # The service is down, so this check asks for nothing more


@dataclass
class Job:
    """Something the player started with a button. The page shows the message, and asks again until it is done"""
    message: str
    is_done: bool = False
    has_failed: bool = False
    work: Callable[[], str] | None = None

    def finish(self, message: str, has_failed: bool = False) -> None:
        self.message, self.has_failed = message, has_failed
        self.is_done = True


@dataclass
class _WaitingCheck:
    """The newest day that has not been checked yet. A newer day replaces it"""
    store: StoryStore
    day: int
    hold: str
    questions: Questions | None
    asked_since: float
    is_answered: bool = False
    is_rest: bool = False # The stories that waited for the end of a conversation. All others have already been checked on this day
    has_failed: bool = False # The service did not answer at least once, so the day does not count as checked


@dataclass
class GameReply:
    """What the game is asked in the reply to its message"""
    people: list[PersonRef] = field(default_factory=list)
    wants_quest_checks: bool = False


class WorldStories:
    def __init__(self, context: StoryContext, runs_in_background: bool = True):
        """
        Args:
            runs_in_background: False only for tests, which call run_waiting_work() themselves
        """
        self.__context = context
        self.__runs_in_background = runs_in_background
        self.__stores: dict[str, StoryStore] = {}
        self.__stores_lock = threading.Lock()
        self.__last_world_id = "" # The playthrough the game named last
        self.__heard: dict[str, tuple[str, int, str]] = {} # While World Stories is off: player name, day and hold, in case it is turned on or a button is pressed
        self.__changed = threading.Condition(threading.RLock())
        self.__check: _WaitingCheck | None = None
        self.__jobs: deque[Job] = deque()
        self.__to_settle: dict[str, StoryStore] = {}
        self.__after_conversation: _WaitingCheck | None = None # The last check, if a story in it waits for the end of the conversation
        self.__last_paid_check: float | None = None # Real time, for Pause Between Checks
        self.__activity = "" # What is being written now
        self.__is_busy = False
        self.__checking: tuple[str, int] | None = None # The playthrough and the day of the check that is running
        self.__thread: threading.Thread | None = None
        self.__keeper = StoryKeeper(lambda: self.__context)
        self.__teller = StoryTeller(lambda: self.__context)

    @property
    def context(self) -> StoryContext:
        return self.__context

    @property
    def keeper(self) -> StoryKeeper:
        return self.__keeper

    def replace_context(self, context: StoryContext) -> None:
        """The settings or the characters were loaded again. What is being written now is finished with the old ones"""
        with self.__changed:
            has_moved = os.path.normcase(os.path.abspath(context.game.conversation_folder_path)) != os.path.normcase(os.path.abspath(self.__context.game.conversation_folder_path))
            context.conversation = self.__context.conversation
            self.__context = context
            if has_moved:
                with self.__stores_lock:
                    self.__stores = {}
                self.__check, self.__after_conversation, self.__to_settle = None, None, {}
            self.__changed.notify_all()

    @property
    def last_world_id(self) -> str:
        """The playthrough the game named last since Mantella started. '' if none"""
        return self.__last_world_id

    def store(self, world_id: str) -> StoryStore:
        with self.__stores_lock:
            if world_id not in self.__stores:
                self.__stores[world_id] = StoryStore(os.path.join(self.__context.game.conversation_folder_path, world_id))
            return self.__stores[world_id]

    def has_stories(self, world_id: str) -> bool:
        return os.path.exists(os.path.join(self.__context.game.conversation_folder_path, world_id, FILE_NAME))

    # --- Messages from the game ---

    def on_day(self, world_id: str, player_name: str, day: int | None, hold_id: str = "", is_without_conversation: bool = False) -> GameReply:
        """The game sent its daily message, or a save was loaded.

        Args:
            hold_id: the game's identifier of the hold the player was in last. '' if they have not been in any place yet
            is_without_conversation: a save was loaded in which no conversation is running. One that Mantella still knows about is over
        """
        if not world_id or day is None or day < 0:
            return GameReply()
        self.__last_world_id = world_id
        store, settings = self.store(world_id), self.__context.settings
        hold = HOLDS_BY_ID.get(hold_id.upper(), "")
        if not settings.is_enabled and not self.has_stories(world_id):
            self.__heard[world_id] = (player_name, day, hold) # Never used in this playthrough, so no file is made
            if is_without_conversation:
                self.conversation_ended()
            return GameReply()
        self.__note_day(store, day)
        if is_without_conversation: # After the day, so an older save has already dropped the check that waited for the conversation
            self.conversation_ended()
        with store.reading() as record:
            is_news = (record.player_name, record.hold or hold) != (player_name, hold or record.hold)
        if is_news or hold:
            with store.changing() as record:
                record.player_name, record.hold = player_name, hold or record.hold
        with self.__changed:
            self.__to_settle[world_id] = store # Also while World Stories is off: written steps come back without a request
            reply = self.__prepare_check(store, day) if settings.is_enabled else GameReply()
            self.__wake()
        return reply

    def __note_day(self, store: StoryStore, day: int) -> None:
        with store.reading() as record:
            current_day = record.current_day
        if current_day is not None and day < current_day:
            with self.__changed:
                if self.__check and self.__check.store is store:
                    self.__check = None
                if self.__after_conversation and self.__after_conversation.store is store:
                    self.__after_conversation = None
            self.__keeper.go_back(store, day)
        elif day != current_day:
            with store.changing() as record:
                record.current_day = day

    def __prepare_check(self, store: StoryStore, day: int) -> GameReply:
        """The check of a new day waits until the game has answered, and nothing else is being written. During a conversation, the game is not
        asked for the quest checks: a quest that has just changed has to come with the player's next line, so the NPCs are told about it"""
        may_ask_quests = not self.__context.conversation.is_running
        with store.reading() as record:
            hold = record.hold
            if record.last_checked_day == day or self.__checking == (store.world_id, day):
                # Nothing new to check. But after an older save was loaded, the quests are at an earlier point
                return GameReply(wants_quest_checks=may_ask_quests and any(step.hidden_at for story in record.stories for step in story.steps))
            people = self.__context.people_for(record, store, is_by_itself=True)
            questions = Questions(record, people, self.__context.settings, day, hold, self.__context.rng)
        asked = questions.next_round(people)
        wants_quest_checks = may_ask_quests and questions.is_anything_needed
        self.__check = _WaitingCheck(store, day, hold, questions, self.__context.clock(), is_answered=not asked and not wants_quest_checks)
        return GameReply(asked, wants_quest_checks)

    def on_answers(self, world_id: str, day: int | None, answers: list[Answer]) -> GameReply:
        """The game has answered. The reply may contain the next questions"""
        if not world_id or not self.has_stories(world_id):
            return GameReply()
        store = self.store(world_id)
        with store.reading() as record:
            if day != record.current_day:
                return GameReply() # From before another save was loaded
        self.__save_answers(store, answers)
        with self.__changed:
            check = self.__check
            if not check or check.store is not store or not check.questions or check.is_answered:
                return GameReply()
            asked = check.questions.next_round(self.__context.people(store, is_by_itself=True))
            check.is_answered = not asked
            check.asked_since = self.__context.clock()
            self.__wake()
        return GameReply(asked)

    def __save_answers(self, store: StoryStore, answers: list[Answer]) -> None:
        if not answers:
            return
        with store.changing() as record:
            for answer in answers:
                before = record.answers.get(answer.person.key)
                record.names.learn_from_answer(answer.person, answer.game_name, answer.game_ref_id, is_nearby=answer.is_hidden is not None)
                answer.day = record.current_day or 0
                answer.has_appeared = answer.is_hidden is False or bool(before and before.has_appeared)
                if answer.is_hidden is None and answer.has_appeared:
                    answer.is_hidden = before.is_hidden if before else None
                record.answers[answer.person.key] = answer

    # --- Conversations ---

    def conversation_starts(self, world_id: str, day: int | None, people: Iterable[PersonRef] = ()) -> None:
        """Before a conversation reads anybody's memories. If Mantella has missed that an older save was loaded, it notices it now

        Args:
            people: everybody in it besides the player
        """
        try:
            self.__last_world_id = world_id or self.__last_world_id
            if world_id and day is not None and self.has_stories(world_id):
                self.__note_day(self.store(world_id), day)
        except Exception as e: # Never stops a conversation
            log.error(f"World Stories could not look at the day when the conversation started: {e}", exc_info=True)
        people = list(people)
        self.__learn_names(people)
        self.__context.conversation.starts(people)
        self.__keeper.wait_until_written()

    def joined_conversation(self, people: Iterable[PersonRef]) -> None:
        """Before the conversation reads the memories of somebody who joins. Can be called again with the same people"""
        people = list(people)
        self.__learn_names(people)
        if self.__context.conversation.joined(people):
            self.__keeper.wait_until_written()

    def __learn_names(self, people: list[PersonRef]) -> None:
        """If the game calls somebody by another name than Mantella thought, their entries move into the file of that name, which the conversation
        is about to read. Before they count as part of the conversation, as their memories stay as they are from then on"""
        try:
            if not self.__last_world_id or not self.has_stories(self.__last_world_id):
                return
            store = self.store(self.__last_world_id)
            with store.reading() as record:
                if not record.names.is_news(people):
                    return
            with store.changing() as record:
                record.names.learn_from_conversation(people)
            self.__keeper.sync(store)
        except Exception as e: # Never stops a conversation
            log.error(f"World Stories could not look at the names of the people in the conversation: {e}", exc_info=True)

    def conversation_ended(self) -> None:
        """After its summary was saved. Never sends a request for a story, except for those whose step waited for this"""
        with self.__changed:
            if not self.__context.conversation.ended():
                return
            with self.__stores_lock:
                self.__to_settle.update(self.__stores)
            self.__check_the_rest()
            self.__wake()

    def __check_the_rest(self) -> None:
        """Goes on with the last check, for the stories that waited for the end of the conversation. The check of a newer day includes them"""
        rest, self.__after_conversation = self.__after_conversation, None
        if rest and not self.__check:
            self.__check = replace(rest, is_rest=True, is_answered=True)

    # --- The background thread ---

    def __wake(self) -> None:
        self.__changed.notify_all()
        if self.__runs_in_background and (self.__thread is None or not self.__thread.is_alive()):
            self.__thread = threading.Thread(target=self.__run, name="World Stories", daemon=True)
            self.__thread.start()

    def __run(self) -> None:
        while True:
            with self.__changed:
                while not (work := self.__next_work()):
                    self.__changed.wait(self.__seconds_until_work())
                self.__is_busy = True
            self.__do(work)

    def run_waiting_work(self) -> None:
        """For tests: does everything that can be done now, on the thread that asks"""
        while True:
            with self.__changed:
                work = self.__next_work()
                if not work:
                    return
                self.__is_busy = True
            self.__do(work)

    def __do(self, work: Callable[[], None]) -> None:
        try:
            work()
        except Exception as e:
            log.error(f"World Stories ran into a problem: {e}", exc_info=True)
        finally:
            with self.__changed:
                self.__is_busy, self.__activity, self.__checking = False, "", None
                self.__changed.notify_all()

    def __next_work(self) -> Callable[[], None] | None:
        """What can be done now: the buttons first, then what has happened in the stories, then the check of a new day"""
        if self.__jobs:
            job = self.__jobs.popleft()
            return lambda: self.__run_job(job)
        check = self.__check
        for world_id, store in self.__to_settle.items():
            # A written step only comes back once the game has said how its people are now
            if not check or check.store is not store or self.__seconds_until_answered(check) <= 0:
                del self.__to_settle[world_id]
                return lambda: self.__settle(store)
        if check and self.__seconds_until_check(check) <= 0:
            self.__check = None
            self.__checking = (check.store.world_id, check.day)
            return lambda: self.__run_check(check)
        return None

    def __seconds_until_answered(self, check: _WaitingCheck) -> float:
        return 0.0 if check.is_answered else max(0.0, check.asked_since + LONGEST_WAIT_FOR_ANSWERS - self.__context.clock())

    def __seconds_until_check(self, check: _WaitingCheck) -> float:
        wait = self.__seconds_until_answered(check)
        if check.is_rest:
            return wait # The pause was already over when this check began
        pause = self.__context.settings.pause_minutes * 60
        if pause and self.__last_paid_check is not None:
            wait = max(wait, self.__last_paid_check + pause - self.__context.clock())
        return wait

    def __seconds_until_work(self) -> float | None:
        """None while only a message from the game, a button or the end of a conversation can bring work"""
        if not self.__check:
            return None
        return max(0.05, self.__seconds_until_answered(self.__check) if self.__to_settle else self.__seconds_until_check(self.__check))

    def wait_until_idle(self, seconds: float = 10) -> bool:
        """For tests with the background thread"""
        end = time.time() + seconds
        with self.__changed:
            while self.__is_busy or self.__jobs or self.__to_settle or (self.__check and self.__seconds_until_check(self.__check) <= 0):
                if time.time() >= end:
                    return False
                self.__changed.wait(0.05)
        return True

    @property
    def activity(self) -> str:
        """What is being written now, for the page. '' if nothing is"""
        return self.__activity

    # --- The check of a day ---

    def __settle(self, store: StoryStore) -> None:
        notes = self.__keeper.settle(store)
        if notes:
            self.__say(store, notes)
        self.__keeper.shorten_memories()

    def __run_check(self, check: _WaitingCheck) -> None:
        store, settings = check.store, self.__context.settings
        if not settings.is_enabled:
            return
        with store.reading() as record:
            times_gone_back = record.times_gone_back
            if record.current_day is None or record.last_checked_day == check.day:
                return
        with self.__changed:
            if self.__after_conversation and self.__after_conversation.store is store:
                self.__after_conversation = None # This check looks at every story again, also at those an earlier one left waiting
        drawn = check.questions.drawn if check.questions else DrawnPeople(check.day, check.hold)
        log.info(f"Day {check.day}: checking the stories of {store.world_id}")
        notes = self.__keeper.settle(store)
        failures = 0
        waiting: list[str] = [] # What each story that waits for the end of the conversation says about it
        with store.reading() as record:
            running = [story.number for story in sorted(record.running(), key=lambda story: story.next_step_day)]
        for number in running:
            if failures >= MOST_FAILURES_IN_A_ROW or not self.__may_go_on(store, times_gone_back):
                break
            is_service_problem, story_notes = self.__continue_story(store, number, drawn, waiting)
            failures = failures + 1 if is_service_problem else 0
            check.has_failed |= is_service_problem
            notes += story_notes
        if failures < MOST_FAILURES_IN_A_ROW and self.__may_go_on(store, times_gone_back):
            notes += self.__start_new_stories(store, check, drawn, times_gone_back, waiting)
        with store.changing() as record:
            is_same_save = record.times_gone_back == times_gone_back # Otherwise, an older save was loaded, which has its own day
            if is_same_save and not check.has_failed: # Otherwise, loading a save from this day tries again
                record.last_check_hold = check.hold
                if not waiting: # If Mantella is closed before the conversation is over, this day is checked again
                    record.last_checked_day = check.day
        if is_same_save and check.has_failed:
            notes.append("load a save from this day to try again, or wait for the next day")
        if waiting and is_same_save:
            with self.__changed:
                self.__after_conversation = check
                if not self.__context.conversation.is_running: # It has ended while the other stories were being written
                    self.__check_the_rest()
        if notes or waiting or not check.is_rest:
            self.__say(store, notes + waiting or ["no step was due, and no new story was needed"], check.day)
        self.__keeper.shorten_memories()

    def __may_go_on(self, store: StoryStore, times_gone_back: int) -> bool:
        with store.reading() as record:
            return record.times_gone_back == times_gone_back and self.__context.settings.is_enabled

    def __say(self, store: StoryStore, notes: list[str], day: int | None = None) -> None:
        text = "; ".join(notes)
        with store.changing() as record:
            record.last_message = f"Day {day if day is not None else record.current_day}: {text}."
        log.info(f"World Stories: {text}")

    def __continue_story(self, store: StoryStore, number: int, drawn: DrawnPeople, waiting: list[str]) -> tuple[bool, list[str]]:
        """Writes the step of a story that is due, and the ones after it if they happen on the same day.

        Args:
            waiting: gets a note if the step waits, because somebody from the story is in a conversation

        Returns:
            whether the service did not answer, and what happened
        """
        notes: list[str] = []
        while True:
            with store.changing() as record:
                story = record.story(number)
                day = record.current_day or 0
                if story is None or story.is_over():
                    return False, notes
                people = self.__context.people_for(record, store)
                has_step_now = is_due(story, day) or any(step.day <= day for step in story.waiting_steps())
                if has_step_now and (talking := self.__context.who_is_in_conversation(people, story)):
                    waiting.append(f"{story.title} goes on after the conversation with {talking}")
                    return False, notes
                if story.waiting_steps():
                    return False, notes
                main_problem = why_main_cannot_go_on(story, people)
                if main_problem:
                    return False, notes + [self.__keeper.cut_short(story, main_problem, day)]
                if not is_due(story, day):
                    return False, notes
                if is_main_traveling(story, people):
                    return False, notes + [f"{story.title} waits until {story.main.name} no longer travels with you"]
            try:
                self.__activity = f"Writing step {len(story.steps) + 1} of {story.title}"
                self.__last_paid_check = self.__context.clock()
                saved = self.__teller.write_step(store, number, drawn.for_steps.pop(number, None), is_by_itself=True)
            except StoryRequestFailed as e:
                log.warning(f"Step {len(story.steps) + 1} of {story.title} was not written: {e}")
                return e.is_service_problem, notes + [f"step {len(story.steps) + 1} of {story.title} was not written. {str(e).rstrip('.')}"]
            step = saved.steps[-1]
            self.__keeper.sync(store)
            notes.append(f"step {len(saved.steps)} of {saved.title} was written" + (", and the story has ended" if step.is_ending else ""))
            if step.is_ending or saved.next_step_day > step.day:
                return False, notes

    def __start_new_stories(self, store: StoryStore, check: _WaitingCheck, drawn: DrawnPeople, times_gone_back: int, waiting: list[str]) -> list[str]:
        notes: list[str] = []
        failures = 0
        with store.reading() as record:
            day = record.current_day or 0
            wanted = new_stories_wanted(record, self.__context.people_for(record, store), self.__context.settings, day, check.hold, is_rest=check.is_rest)
            if not check.hold and not check.is_rest and len(record.running()) < self.__context.settings.stories_at_once:
                return ["no new story, because Mantella does not know yet in which hold you are. Enter a town or a building"]
        tried: set[str] = set()
        while wanted > 0 and failures < MOST_FAILURES_IN_A_ROW and self.__may_go_on(store, times_gone_back):
            people = self.__context.people(store, is_by_itself=True)
            order = drawn.mains or people.draw_mains(people.of_hold(check.hold), self.__context.rng)[:10]
            main = next(iter(people.who_can([character for character in order if character.key not in tried], 1)), None)
            if main is None:
                notes.append(f"nobody who was drawn in {HOLD_NAMES[check.hold]} can be in a new story today")
                break
            tried.add(main.key)
            tag, others = self.__suggest(people, main, check.hold, drawn.others.get(main.key))
            is_service_problem, story_notes, story = self.__create(store, NewStory(main, others, check.hold, self.__draw_drives(store), tag), is_by_itself=True)
            notes += story_notes
            wanted -= 1
            check.has_failed |= is_service_problem
            if story:
                failures = 0
                if story.next_step_day <= story.steps[0].day: # Zero days were drawn
                    is_service_problem, more_notes = self.__continue_story(store, story.number, drawn, waiting)
                    check.has_failed |= is_service_problem
                    notes += more_notes
            if is_service_problem:
                failures += 1
        return notes

    def __suggest(self, people: StoryPeople, main: Character, hold: str, drawn: tuple[str, list[Character]] | None = None) -> tuple[str, list[Character]]:
        """The people who are suggested besides the main person, and the tag they all share with them ('' if none). If nobody with a tag can take part, another tag is drawn"""
        most = self.__context.settings.people_for_new_story
        if drawn and (found := people.who_can([character for character in drawn[1] if not character.person.is_same(main.person)], most)):
            return drawn[0], found
        skipped = [drawn[0]] if drawn and drawn[0] else []
        while True:
            tag, others = people.draw_others(main, hold, self.__context.rng, skipped)
            found = people.who_can(others, most)
            if found or not tag:
                return tag, found
            skipped.append(tag)

    def __draw_drives(self, store: StoryStore):
        with store.reading() as record:
            return self.__context.drives.draw(record.drives_used, self.__context.rng)

    def __create(self, store: StoryStore, new_story: NewStory, is_by_itself: bool = False) -> tuple[bool, list[str], Story | None]:
        """Creates a story. Returns whether the service did not answer, what happened, and the story"""
        try:
            self.__activity = f"Inventing a story about {new_story.main.name}"
            if is_by_itself:
                self.__last_paid_check = self.__context.clock()
            story = self.__teller.create(store, new_story, is_by_itself)
        except StoryRequestFailed as e:
            log.warning(f"The story about {new_story.main.name} was not created: {e}")
            return e.is_service_problem, [f"no story about {new_story.main.name}. {str(e).rstrip('.')}"], None
        self.__keeper.sync(store)
        return False, [f"{story.title} has begun, a story about {story.main.name}"], story

    # --- The buttons ---

    def __run_job(self, job: Job) -> None:
        try:
            assert job.work is not None
            job.finish(job.work())
        except (ChangeRefused, StoryRequestFailed) as e:
            job.finish(str(e), has_failed=True)
        except Exception as e:
            job.finish(f"Something went wrong: {e}", has_failed=True)
            raise
        finally:
            self.__keeper.shorten_memories()

    def __start_job(self, check: Callable[[], None], work: Callable[[], str], message: str) -> Job:
        """Refuses right away what can't be done, and does the rest on the background thread"""
        try:
            check()
        except ChangeRefused as e:
            return Job(str(e), is_done=True, has_failed=True)
        job = Job(message, work=lambda: (check(), work())[1]) # Checked again, as it may have to wait for its turn
        with self.__changed:
            self.__jobs.append(job)
            self.__wake()
        return job

    def __check_ready(self, store: StoryStore) -> None:
        """The buttons also work while World Stories is off. Then nothing is written by itself, but whoever presses a button wants a story"""
        heard = self.__heard.pop(store.world_id, None)
        if heard and not self.has_stories(store.world_id):
            with store.changing() as record:
                record.player_name, record.current_day, record.hold = heard
        with store.reading() as record:
            if record.current_day is None:
                raise ChangeRefused("Mantella has not heard from the game in this playthrough yet, so it does not know the day. Load a save in Skyrim while Mantella is running.")

    def start_story(self, world_id: str, about: PersonRef | None = None, tag: str = "") -> Job:
        """Start a Story, on the World tab. With about: Start a Story About This NPC. With tag: Start a Story with This Tag"""
        store = self.store(world_id)

        def check() -> None:
            self.__check_ready(store)
            self.__draw_new_story(store, about, tag)

        def work() -> str:
            _, notes, story = self.__create(store, self.__draw_new_story(store, about, tag))
            self.__say(store, notes)
            if story is None:
                raise ChangeRefused(self.__as_sentence(notes))
            return f"{story.title} has begun, a story about {story.main.name}. You can read it on the World tab."

        return self.__start_job(check, work, f"Inventing a story{f' about {about.name}' if about else ''}. This takes about a minute.")

    def __draw_new_story(self, store: StoryStore, about: PersonRef | None, tag: str) -> NewStory:
        people = self.__context.people(store)
        with store.reading() as record:
            players_hold = record.hold
        if about is not None:
            main = people.find(about)
            if main is None:
                raise ChangeRefused((Problem.NO_BIO if people.has_no_story_bio(about) else Problem.UNKNOWN).for_player(about.name))
            if problem := people.problem_with(main):
                raise ChangeRefused(people.explain(main, problem))
            with_tag: list[Character] = []
        elif tag:
            tagged = people.with_tag(tag)
            with_tag = people.who_can(people.draw_mains(tagged, self.__context.rng, uses_wishes=False))
            if not with_tag:
                reasons = "; ".join(people.explain(character, problem).rstrip(".") for character in tagged[:3] if (problem := people.problem_with(character)))
                raise ChangeRefused(f"Nobody with the tag {tag} can be in a story right now" + (f": {reasons}." if reasons else "."))
            main = with_tag[0]
        else:
            if not players_hold:
                raise ChangeRefused("Mantella does not know yet in which hold you are. Enter a town or a building in Skyrim, then load a save.")
            with_tag = []
            possible = people.who_can(people.draw_mains(people.of_hold(players_hold), self.__context.rng), 1)
            if not possible:
                raise ChangeRefused(f"Nobody in {HOLD_NAMES[players_hold]} can be in a new story right now.")
            main = possible[0]
        hold = players_hold if players_hold in main.holds or not main.holds else main.holds[0]
        if len(with_tag) > 1: # Whoever was a main person recently can be one of the others
            others = people.who_can(people.raffle([character for character in people.with_tag(tag) if character.key != main.key], self.__context.rng),
                                    self.__context.settings.people_for_new_story)
        else:
            tag, others = self.__suggest(people, main, hold)
        return NewStory(main, others, hold, self.__draw_drives(store), tag)

    def write_next_step(self, world_id: str, number: int) -> Job:
        store = self.store(world_id)

        def work() -> str:
            self.__activity = "Writing the next step"
            story = self.__teller.write_step(store, number)
            self.__keeper.sync(store)
            return self.__say_written(store, story)

        return self.__start_job(lambda: self.__check_can_continue(store, number), work, "Writing the next step. This takes about a minute.")

    def __say_written(self, store: StoryStore, story: Story) -> str:
        step = story.steps[-1]
        text = f"step {len(story.steps)} of {story.title} was written" + (", and it is the ending" if step.is_ending else "")
        self.__say(store, [text])
        return self.__as_sentence([text])

    @staticmethod
    def __as_sentence(notes: list[str]) -> str:
        text = "; ".join(notes).rstrip(".")
        return f"{text[:1].upper()}{text[1:]}."

    def __check_can_continue(self, store: StoryStore, number: int, may_have_waiting_steps: bool = False) -> None:
        self.__check_ready(store)
        with store.reading() as record:
            story = self.__needed(record, number)
            if story.is_over() or (may_have_waiting_steps and story.is_fully_written()):
                raise ChangeRefused(f"{story.title} already has its ending.")
            if story.waiting_steps() and not may_have_waiting_steps:
                raise ChangeRefused(f"{story.title} has steps that have not happened yet. The next one can be written when they have.")
            people = self.__context.people_for(record, store)
        self.__check_main(story, people)

    @staticmethod
    def __check_main(story: Story, people: StoryPeople) -> None:
        if why_main_cannot_go_on(story, people):
            raise ChangeRefused(f"{story.main.name} can't be in a story any more, so {story.title} can't go on.")
        if is_main_traveling(story, people):
            raise ChangeRefused(f"{story.main.name} is traveling with you. {story.title} goes on when they no longer do.")

    def write_to_the_end(self, world_id: str, number: int) -> Job:
        """Writes all remaining steps now. Each one happens on its own day"""
        store = self.store(world_id)

        def work() -> str:
            while True:
                with store.reading() as record:
                    story = record.story(number)
                    count = len(story.steps) if story else 0
                if story is None:
                    raise RequestCancelled("The story was deleted.")
                self.__activity = f"Writing step {count + 1} of {story.title}"
                story = self.__teller.write_step(store, number, is_ahead=True)
                self.__keeper.sync(store)
                message = self.__say_written(store, story)
                if story.steps[-1].is_ending:
                    return message

        return self.__start_job(lambda: self.__check_can_continue(store, number, may_have_waiting_steps=True), work,
                                "Writing the whole story to its ending. This takes about five minutes. Each step appears as soon as it is written.")

    def write_step_again(self, world_id: str, number: int, step_number: int) -> Job:
        """Replaces a step and everything after it. For the first step, the whole story is invented again"""
        store = self.store(world_id)

        def check() -> None:
            self.__check_ready(store)
            people, story = self.__check_can_change_steps(store, number, step_number, step_number - 1)
            self.__check_main(story, people)

        def work() -> str:
            if step_number > 1:
                self.__activity = f"Writing step {step_number} again"
                story = self.__teller.write_step(store, number, replaces_step=step_number)
                self.__keeper.sync(store)
                return self.__say_written(store, story)
            people = self.__context.people(store)
            with store.reading() as record:
                old = self.__needed(record, number)
                main = people.find(old.main)
                assert main is not None
                others = people.who_can([character for character in (people.find(person) for person in old.suggested) if character], except_story=number)
                new_story = NewStory(main, others, old.hold, old.drives_drawn or self.__context.drives.draw(record.drives_used, self.__context.rng), old.tag, number)
            _, notes, story = self.__create(store, new_story)
            self.__say(store, notes)
            if story is None:
                raise ChangeRefused(self.__as_sentence(notes))
            return self.__as_sentence(notes)

        return self.__start_job(check, work, f"Writing step {step_number} again. This takes about a minute.")

    @staticmethod
    def __needed(record: Record, number: int) -> Story:
        story = record.story(number)
        if story is None:
            raise ChangeRefused("This story no longer exists.")
        return story

    def __check_can_change_steps(self, store: StoryStore, number: int, step_number: int, keep: int) -> tuple[StoryPeople, Story]:
        """A story that goes back to an earlier step is running again. That needs everybody from the steps that stay"""
        with store.reading() as record:
            story = self.__needed(record, number)
            if not 1 <= step_number <= len(story.steps):
                raise ChangeRefused("This step no longer exists.")
            people = self.__context.people_for(record, store)
            for person in story.people(keep):
                other_story = people.story_of(person, except_story=number)
                if other_story:
                    raise ChangeRefused(f"{person.name} is part of another running story now: {other_story.title}.")
        return people, story

    # --- Changes without a request. They happen at once ---

    def rewind(self, world_id: str, number: int, step_number: int) -> str:
        """Deletes every step after this one, so the story can go on differently"""
        store = self.store(world_id)
        context = self.__context
        _, story = self.__check_can_change_steps(store, number, step_number, step_number)
        if step_number == len(story.steps):
            raise ChangeRefused(f"Step {step_number} is the last one, so there is nothing after it to delete.")
        with store.changing() as record:
            story = self.__needed(record, number)
            record.cut_steps(story, step_number)
            settings = context.settings
            story.next_step_day = max(record.current_day or 0, story.steps[-1].day + context.dice.days_until_next(settings.shortest, settings.longest))
        self.__after_change(store)
        return f"{story.title} is back at step {step_number}. The next step is due on Day {story.next_step_day}."

    def end_story(self, world_id: str, number: int) -> str:
        """The next step becomes the ending"""
        store = self.store(world_id)
        self.__check_can_continue(store, number)
        with store.changing() as record:
            story = self.__needed(record, number)
            story.ends_next = True
            story.version += 1
        return f"{story.title} will come to its ending with step {len(story.steps) + 1}, on Day {max(story.next_step_day, record.current_day or 0)}."

    def delete_story(self, world_id: str, number: int) -> str:
        store = self.store(world_id)
        with store.changing() as record:
            story = self.__needed(record, number)
            title = story.title
            record.delete_story(story)
        self.__after_change(store)
        return f"{title} was deleted."

    def __after_change(self, store: StoryStore) -> None:
        """Brings the memory files up to date now. Those of the people in a conversation follow as soon as it is over"""
        if not self.__keeper.sync(store):
            with self.__changed:
                self.__to_settle[store.world_id] = store

    def change(self, world_id: str, number: int, make_change: Callable[[Record, Story], None]) -> None:
        """A change by hand (see StoryEditor). It also throws away an answer that is still on its way for this story"""
        store = self.store(world_id)
        with store.changing() as record:
            story = self.__needed(record, number)
            make_change(record, story)
            story.version += 1
        self.__after_change(store)
