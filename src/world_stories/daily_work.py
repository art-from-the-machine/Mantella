"""What World Stories and World Events do alike: both learn the day from the game, decide when to check what is new, and do the work on a
background thread of their own, one thing at a time. Neither knows about the other. They only take turns with their requests, so each of
them has read what the other has added to people's memories.
"""
import os
import threading
import time
from collections import deque
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Iterator, Sequence

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_stories.editable_list import ChangeRefused
from src.world_stories.player_choice import PlayerChoice
from src.world_stories.story import DriveText, PersonRef, clean_name, without_repeats
from src.world_stories.story_context import WorldContext
from src.world_stories.story_people import HOLD_NAMES, HOLDS_BY_ID, Answer, Character, Problem, StoryPeople
from src.world_stories.story_questions import MAINS_ASKED, DrawnPeople, Questions
from src.world_stories.story_requests import StoryRequestFailed
from src.world_stories.story_store import WorldStore
from src.world_stories.story_teller import Beginning

LONGEST_WAIT_FOR_ANSWERS = 60 # Seconds. Then the check goes on with the last answers of the game
MOST_FAILURES_IN_A_ROW = 2 # The service is down, so this check asks for nothing more


@dataclass
class Job:
    """Something the player started with a button. The page shows the message, and asks again until it is done"""
    message: str
    is_done: bool = False
    has_failed: bool = False
    work: Callable[[], str] | None = None
    what: tuple[Any, ...] = () # What it writes. Nothing else is written there until it is done (_start_job)

    def finish(self, message: str, has_failed: bool = False) -> None:
        self.message, self.has_failed = message, has_failed
        self.is_done = True


@dataclass
class WaitingCheck:
    """The newest day that has not been checked yet. A newer day replaces it"""
    store: Any
    day: int
    hold: str
    questions: Questions | None
    asked_since: float
    is_answered: bool = False
    is_rest: bool = False # What waited for the end of a conversation, or can go on since the check. Everything else has already been checked on this day
    has_failed: bool = False # The service did not answer at least once, so the day does not count as checked


@dataclass
class GameReply:
    """What the game is asked in the reply to its message"""
    people: list[PersonRef] = field(default_factory=list)
    wants_quest_checks: bool = False
    asks_for_news: bool = False # Only for the daily message: the game asks for news now, and waits for it (game_news.py)
    wants_places: bool = False # The game sends its list of indoor places (places.py)


class DailyWork:
    """The subclasses say what is written, and what the player can do with it"""
    NAME = ""
    KIND = "" # "story"
    KINDS = "" # "stories"
    A_KIND = "" # "a story"
    HAS_BEGUN = "has begun" # What a new one has done
    FILE_NAME = ""
    NOTHING_TO_DO = "" # For the log, if a check had nothing to do. The page leaves it out (is_news)
    LOG = get_topic_logger(LogTopic.WORLD_STORIES)

    def __init__(self, context: WorldContext, runs_in_background: bool = True, turn: Any = None):
        """
        Args:
            runs_in_background: False only for tests, which call run_waiting_work() themselves
            turn: the lock (threading.RLock) that whoever sends requests has to hold. The same one for both features
        """
        self._context: Any = context
        self.__runs_in_background = runs_in_background
        self.__turn = turn or threading.RLock()
        self.__stores: dict[str, Any] = {}
        self.__stores_lock = threading.Lock()
        self.__last_world_id = "" # The playthrough the game named last
        self.__heard: dict[str, tuple[str, int, str]] = {} # While the feature is off: player name, day and hold, in case it is turned on or a button is pressed
        self.__changed = threading.Condition(threading.RLock())
        self.__check: WaitingCheck | None = None
        self.__jobs: deque[Job] = deque()
        self.__unfinished: list[Job] = [] # Those that wait, and the one that is being written now
        self.__to_settle: dict[str, Any] = {}
        self.__after_conversation: WaitingCheck | None = None # The last check, if something in it waits for the end of the conversation
        self._last_paid_check: float | None = None # Real time, for the pause between checks
        self._activity = "" # What is being written now
        self.__is_busy = False
        self.__checking: tuple[str, int] | None = None # The playthrough and the day of the check that is running
        self.__thread: threading.Thread | None = None
        self._keeper: Any = self._make_keeper()
        self._teller: Any = self._make_teller()

    # --- For subclasses: their own parts ---

    def _make_store(self, folder: str) -> Any:
        raise NotImplementedError

    def _make_keeper(self) -> Any:
        raise NotImplementedError

    def _make_teller(self) -> Any:
        raise NotImplementedError

    # --- For subclasses: what a check does ---

    def _questions(self, record: Any, people: StoryPeople, day: int, hold: str) -> Questions:
        """The questions to the game for the check of a new day"""
        raise NotImplementedError

    def _go_on(self, check: WaitingCheck, drawn: DrawnPeople, times_gone_back: int, waiting: list[str]) -> tuple[list[str], int]:
        """What happens before anything new begins.

        Args:
            waiting: gets a note for everything that waits until a conversation is over

        Returns:
            what happened, and how often in a row the service did not answer at the end
        """
        return [], 0

    def _new_ones_wanted(self, record: Any, people: StoryPeople, check: WaitingCheck) -> int:
        """How many begin by themselves in this check"""
        raise NotImplementedError

    def _has_free_place(self, record: Any) -> bool:
        """Whether one would begin if Mantella knew the hold"""
        raise NotImplementedError

    def _after_beginning(self, check: WaitingCheck, item: Any, drawn: DrawnPeople, waiting: list[str]) -> tuple[bool, list[str]]:
        """What happens right after something new has begun. Returns whether the service did not answer, and what happened"""
        return False, []

    @contextmanager
    def _my_turn(self) -> Iterator[None]:
        """Waits while the other feature is writing. Can be used inside itself"""
        if not self.__turn.acquire(blocking=False):
            before, self._activity = self._activity, "Waiting until something else has been written"
            self.__turn.acquire()
            self._activity = before
        try:
            yield
        finally:
            self.__turn.release()

    # --- What the rest of Mantella can ask for ---

    @property
    def context(self) -> Any:
        return self._context

    @property
    def keeper(self) -> Any:
        return self._keeper

    @property
    def turn(self) -> Any:
        """The lock that whoever sends requests has to hold"""
        return self.__turn

    def replace_context(self, context: WorldContext) -> None:
        """The settings or the characters were loaded again. What is being written now is finished with the old ones"""
        with self.__changed:
            has_moved = os.path.normcase(os.path.abspath(context.game.conversation_folder_path)) != os.path.normcase(os.path.abspath(self._context.game.conversation_folder_path))
            context.conversation = self._context.conversation
            self._context = context
            if has_moved:
                with self.__stores_lock:
                    self.__stores = {}
                self.__check, self.__after_conversation, self.__to_settle = None, None, {}
            self.__changed.notify_all()

    @property
    def last_world_id(self) -> str:
        """The playthrough the game named last since Mantella started. '' if none"""
        return self.__last_world_id

    def store(self, world_id: str) -> Any:
        with self.__stores_lock:
            if world_id not in self.__stores:
                self.__stores[world_id] = self._make_store(os.path.join(self._context.game.conversation_folder_path, world_id))
            return self.__stores[world_id]

    def has_file(self, world_id: str) -> bool:
        """Whether the feature has been used in this playthrough"""
        return os.path.exists(os.path.join(self._context.game.conversation_folder_path, world_id, self.FILE_NAME))

    @property
    def activity(self) -> str:
        """What is being written now, for the page. '' if nothing is"""
        return self._activity

    def is_news(self, message: str) -> bool:
        """Whether a saved message says anything the player can use. On most days, there is nothing to write"""
        return not message.endswith(f": {self.NOTHING_TO_DO}.")

    # --- Messages from the game ---

    def on_day(self, world_id: str, player_name: str, day: int | None, hold_id: str = "", is_without_conversation: bool = False,
               can_people_come: bool = False) -> GameReply:
        """The game sent its daily message, or a save was loaded.

        Args:
            hold_id: the game's identifier of the hold the player was in last. '' if they have not been in any place yet
            is_without_conversation: a save was loaded in which no conversation is running. One that Mantella still knows about is over
            can_people_come: the add-on can let somebody come to the player. Only World Stories uses it
        """
        if not world_id or day is None or day < 0:
            return GameReply()
        self.__last_world_id = world_id
        store, settings = self.store(world_id), self._context.settings
        hold = HOLDS_BY_ID.get(hold_id.upper(), "")
        if not settings.is_enabled and not self.has_file(world_id):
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
            self.__to_settle[world_id] = store # Also while the feature is off: what was written before comes back without a request
            reply = self.__prepare_check(store, day) if settings.is_enabled else GameReply()
            self.__wake()
        return reply

    def __note_day(self, store: WorldStore, day: int) -> None:
        with store.reading() as record:
            current_day = record.current_day
        if current_day is not None and day < current_day:
            with self.__changed:
                if self.__check and self.__check.store is store:
                    self.__check = None
                if self.__after_conversation and self.__after_conversation.store is store:
                    self.__after_conversation = None
            self._keeper.go_back(store, day)
        elif day != current_day:
            with store.changing() as record:
                record.current_day = day

    def __prepare_check(self, store: WorldStore, day: int) -> GameReply:
        """The check of a new day waits until the game has answered, and nothing else is being written. During a conversation, the game is not
        asked for the quest checks: a quest that has just changed has to come with the player's next line, so the NPCs are told about it"""
        may_ask_quests = not self._context.conversation.is_running
        with store.reading() as record:
            hold = record.hold
            if record.last_checked_day == day or self.__checking == (store.world_id, day):
                # Nothing new to check. But after an older save was loaded, the quests are at an earlier point
                return GameReply(wants_quest_checks=may_ask_quests and record.has_hidden())
            people = self._context.people_for(record, store, is_by_itself=True)
            questions = self._questions(record, people, day, hold)
        asked = questions.next_round(people)
        wants_quest_checks = may_ask_quests and questions.is_anything_needed
        self.__check = WaitingCheck(store, day, hold, questions, self._context.clock(), is_answered=not asked and not wants_quest_checks)
        return GameReply(asked, wants_quest_checks)

    def on_answers(self, world_id: str, day: int | None, answers: list[Answer]) -> GameReply:
        """The game has answered. The reply may contain the next questions"""
        if not world_id or not self.has_file(world_id):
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
            asked = check.questions.next_round(self._context.people(store, is_by_itself=True))
            check.is_answered = not asked
            check.asked_since = self._context.clock()
            self.__wake()
        return GameReply(asked)

    @staticmethod
    def __save_answers(store: WorldStore, answers: list[Answer]) -> None:
        if not answers:
            return
        with store.changing() as record:
            for told in answers:
                answer = replace(told) # The other feature gets the same ones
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
            if world_id and day is not None and self.has_file(world_id):
                self.__note_day(self.store(world_id), day)
        except Exception as e: # Never stops a conversation
            self.LOG.error(f"{self.NAME} could not look at the day when the conversation started: {e}", exc_info=True)
        people = list(people)
        self.__learn_names(people)
        self._context.conversation.starts(people)
        self._keeper.wait_until_written()

    def joined_conversation(self, people: Iterable[PersonRef]) -> None:
        """Before the conversation reads the memories of somebody who joins. Can be called again with the same people"""
        people = list(people)
        self.__learn_names(people)
        if self._context.conversation.joined(people):
            self._keeper.wait_until_written()

    def __learn_names(self, people: list[PersonRef]) -> None:
        """If the game calls somebody by another name than Mantella thought, their entries move into the file of that name, which the conversation
        is about to read. Before they count as part of the conversation, as their memories stay as they are from then on"""
        try:
            if not self.__last_world_id or not self.has_file(self.__last_world_id):
                return
            store = self.store(self.__last_world_id)
            with store.reading() as record:
                if not record.names.is_news(people):
                    return
            with store.changing() as record:
                record.names.learn_from_conversation(people)
            self._keeper.sync(store)
        except Exception as e: # Never stops a conversation
            self.LOG.error(f"{self.NAME} could not look at the names of the people in the conversation: {e}", exc_info=True)

    def conversation_ended(self, talked_with: Iterable[str] = ()) -> None:
        """After its summary was saved, if summaries are on. Never sends a request, except for what waited for this

        Args:
            talked_with: who was in it for long enough for a summary, as the game names them. Only World Stories uses it
        """
        with self.__changed:
            if not self._context.conversation.ended():
                return
            with self.__stores_lock:
                self.__to_settle.update(self.__stores)
            self.__check_the_rest()
            self.__wake()

    def __check_the_rest(self) -> None:
        """Goes on with the last check, for what waited for the end of the conversation. The check of a newer day includes it"""
        rest, self.__after_conversation = self.__after_conversation, None
        if rest and not self.__check:
            self.__check = replace(rest, is_rest=True, is_answered=True)

    def _check_again(self, store: WorldStore) -> None:
        """Something can go on now, although the day has been checked. A check that has not begun yet includes it"""
        with store.reading() as record:
            day, hold = record.current_day, record.hold
        with self.__changed:
            if day is not None and not self.__check:
                self.__check = WaitingCheck(store, day, hold, None, self._context.clock(), is_answered=True, is_rest=True)
            self.__wake()

    # --- The background thread ---

    def __wake(self) -> None:
        self.__changed.notify_all()
        if self.__runs_in_background and (self.__thread is None or not self.__thread.is_alive()):
            self.__thread = threading.Thread(target=self.__run, name=self.NAME, daemon=True)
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
            self.LOG.error(f"{self.NAME} ran into a problem: {e}", exc_info=True)
        finally:
            with self.__changed:
                self.__is_busy, self._activity, self.__checking = False, "", None
                self.__changed.notify_all()

    def __next_work(self) -> Callable[[], None] | None:
        """What can be done now: the buttons first, then what happens again after an older save, then the check of a new day"""
        if self.__jobs:
            job = self.__jobs.popleft()
            return lambda: self.__run_job(job)
        check = self.__check
        for world_id, store in self.__to_settle.items():
            # What was written before only comes back once the game has said how its people are now
            if not check or check.store is not store or self.__seconds_until_answered(check) <= 0:
                del self.__to_settle[world_id]
                return lambda: self.__settle(store)
        if check and self.__seconds_until_check(check) <= 0:
            self.__check = None
            self.__checking = (check.store.world_id, check.day)
            return lambda: self.__run_check(check)
        return None

    def __seconds_until_answered(self, check: WaitingCheck) -> float:
        return 0.0 if check.is_answered else max(0.0, check.asked_since + LONGEST_WAIT_FOR_ANSWERS - self._context.clock())

    def __seconds_until_check(self, check: WaitingCheck) -> float:
        wait = self.__seconds_until_answered(check)
        if check.is_rest:
            return wait # The pause was already over when this check began
        pause = self._context.settings.pause_minutes * 60
        if pause and self._last_paid_check is not None:
            wait = max(wait, self._last_paid_check + pause - self._context.clock())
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

    # --- The check of a day ---

    def __settle(self, store: WorldStore) -> None:
        notes = self._keeper.settle(store)
        if notes:
            self._say(store, notes)
        self.__shorten_memories()

    def __shorten_memories(self) -> None:
        if self._keeper.has_to_shorten:
            with self._my_turn():
                self._keeper.shorten_memories()

    def __run_check(self, check: WaitingCheck) -> None:
        store, settings = check.store, self._context.settings
        if not settings.is_enabled:
            return
        with store.reading() as record:
            times_gone_back = record.times_gone_back
            if record.current_day is None or (record.last_checked_day == check.day and not check.is_rest):
                return
        with self.__changed:
            if self.__after_conversation and self.__after_conversation.store is store:
                self.__after_conversation = None # This check looks at everything again, also at what an earlier one left waiting
        drawn = check.questions.drawn if check.questions else DrawnPeople(check.day, check.hold)
        self.LOG.info(f"Day {check.day}: checking the {self.KINDS} of {store.world_id}")
        notes = self._keeper.settle(store)
        waiting: list[str] = [] # What each one that waits for the end of the conversation says about it
        more_notes, failures = self._go_on(check, drawn, times_gone_back, waiting)
        notes += more_notes
        if failures < MOST_FAILURES_IN_A_ROW and self._may_go_on(store, times_gone_back):
            notes += self.__start_new(check, drawn, times_gone_back, waiting)
        with store.changing() as record:
            is_same_save = record.times_gone_back == times_gone_back # Otherwise, an older save was loaded, which has its own day
            if is_same_save:
                if not check.has_failed:
                    record.last_check_hold = check.hold
                # Otherwise, loading a save from this day tries again, also if Mantella is closed before the conversation is over
                is_done = not check.has_failed and not waiting
                record.last_checked_day = check.day if is_done else None if record.last_checked_day == check.day else record.last_checked_day
        if is_same_save and check.has_failed:
            notes.append("load a save from this day to try again, or wait for the next day")
        if waiting and is_same_save:
            with self.__changed:
                self.__after_conversation = check
                if not self._context.conversation.is_running: # It has ended while something else was being written
                    self.__check_the_rest()
        if notes or waiting or not check.is_rest:
            self._say(store, notes + waiting or [self.NOTHING_TO_DO], check.day)
        self.__shorten_memories()

    def _may_go_on(self, store: WorldStore, times_gone_back: int) -> bool:
        with store.reading() as record:
            return record.times_gone_back == times_gone_back and self._context.settings.is_enabled

    def _say(self, store: WorldStore, notes: list[str], day: int | None = None) -> None:
        text = "; ".join(notes)
        with store.changing() as record:
            record.last_message = f"Day {day if day is not None else record.current_day}: {text}."
        self.LOG.info(f"{self.NAME}: {text}")

    # --- Something new ---

    def __start_new(self, check: WaitingCheck, drawn: DrawnPeople, times_gone_back: int, waiting: list[str]) -> list[str]:
        store = check.store
        notes: list[str] = []
        failures = 0
        with store.reading() as record:
            wanted = self._new_ones_wanted(record, self._context.people_for(record, store), check)
            if not check.hold and not check.is_rest and self._has_free_place(record):
                return [f"no new {self.KIND}, because Mantella does not know yet in which hold you are. Enter a town or a building"]
        tried: set[str] = set()
        while wanted > 0 and failures < MOST_FAILURES_IN_A_ROW:
            with self._my_turn():
                if not self._may_go_on(store, times_gone_back): # Looked at again, as it may have had to wait for its turn
                    break
                people = self._context.people(store, is_by_itself=True)
                order = drawn.mains or people.draw_mains(people.of_hold(check.hold), self._context.rng)[:MAINS_ASKED]
                main = next(iter(people.who_can([character for character in order if character.key not in tried], 1)), None)
                if main is None:
                    notes.append(f"nobody who was drawn in {HOLD_NAMES[check.hold]} can be in a new {self.KIND} today")
                    break
                tried.add(main.key)
                tag, others = self._suggest(people, main, check.hold, drawn.others.get(main.key))
                is_service_problem, new_notes, item = self._create(store, Beginning(main, others, check.hold, self._draw_drives(store), tag), is_by_itself=True)
                notes += new_notes
                wanted -= 1
                if item:
                    failures = 0
                    is_service_problem, new_notes = self._after_beginning(check, item, drawn, waiting)
                    notes += new_notes
                if is_service_problem:
                    check.has_failed = True
                    failures += 1
        return notes

    def _suggest(self, people: StoryPeople, main: Character, hold: str, drawn: tuple[str, list[Character]] | None = None) -> tuple[str, list[Character]]:
        """The people who are suggested besides the main person, and the tag they all share with them ('' if none). If nobody with a tag can take part, another tag is drawn"""
        most = self._context.settings.people_suggested
        if drawn and (found := people.who_can([character for character in drawn[1] if not character.person.is_same(main.person)], most)):
            return drawn[0], found
        skipped = [drawn[0]] if drawn and drawn[0] else []
        while True:
            tag, others = people.draw_others(main, hold, self._context.rng, skipped)
            found = people.who_can(others, most)
            if found or not tag:
                return tag, found
            skipped.append(tag)

    def _draw_drives(self, store: WorldStore) -> list[DriveText]:
        with store.reading() as record:
            return self._context.drives.draw(record.drives_used, self._context.rng)

    def _create(self, store: WorldStore, beginning: Beginning, is_by_itself: bool = False) -> tuple[bool, list[str], Any]:
        """Creates a story or an event. Returns whether the service did not answer, what happened, and what was created"""
        name = beginning.main.name
        try:
            with self._my_turn(): # Until the memories are written, so the other feature reads them before it goes on
                self._activity = f"Inventing {self.A_KIND} about {name}"
                if is_by_itself:
                    self._last_paid_check = self._context.clock()
                item = self._teller.create(store, beginning, is_by_itself)
                self._keeper.sync(store)
        except StoryRequestFailed as e:
            self.LOG.warning(f"The {self.KIND} about {name} was not created: {e}")
            return e.is_service_problem, [f"no {self.KIND} about {name}. {str(e).rstrip('.')}"], None
        return False, [self._news_of(item)], item

    def _news_of(self, item: Any) -> str:
        """What the page says about one that was just created"""
        return f"{item.title} {self.HAS_BEGUN}, {self.A_KIND} about {item.main.name}"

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
            self.__shorten_memories()

    def _start_job(self, what: tuple[Any, ...], check: Callable[[], None], work: Callable[[], str], message: str, is_one_turn: bool = True, busy: str = "") -> Job:
        """Refuses right away what can't be done, and does the rest on the background thread

        Args:
            what: the playthrough and the number of the story or event, or what a new one begins with. While a job for it is unfinished, another
                one is refused, so a double click is not paid for twice
            is_one_turn: False for something long that lets the other feature write in between
            busy: what to say then. '' for a story or an event that is already there
        """
        try:
            check()
        except ChangeRefused as e:
            return Job(str(e), is_done=True, has_failed=True)

        def check_and_work() -> str:
            with self._my_turn() if is_one_turn else nullcontext():
                check() # Again, as it may have had to wait for its turn
                return work()

        job = Job(message, work=check_and_work, what=what)
        with self.__changed:
            self.__unfinished = [other for other in self.__unfinished if not other.is_done]
            if any(other.what == what for other in self.__unfinished):
                return Job(busy or f"This {self.KIND} is being written already. Wait until that is done.", is_done=True, has_failed=True)
            self.__unfinished.append(job)
            self.__jobs.append(job)
            self.__wake()
        return job

    def _check_ready(self, store: WorldStore) -> None:
        """The buttons also work while the feature is off. Then nothing is written by itself, but whoever presses a button wants something"""
        heard = self.__heard.pop(store.world_id, None)
        if heard and not self.has_file(store.world_id):
            with store.changing() as record:
                record.player_name, record.current_day, record.hold = heard
        with store.reading() as record:
            if record.current_day is None:
                raise ChangeRefused("Mantella has not heard from the game in this playthrough yet, so it does not know the day. Load a save in Skyrim while Mantella is running.")

    def _start(self, world_id: str, about: PersonRef | None, tag: str, others: Sequence[PersonRef] = (), idea: str = "") -> Job:
        """The buttons that begin something new: with anybody in the hold of the player, with one person, with people who have a tag, or with
        what the player chose on the World tab

        Args:
            about: the main person
            others: who else takes part. Without a tag, nobody but them
            idea: how it begins. Only with a main person
        """
        store, idea = self.store(world_id), idea.strip()

        def check() -> None:
            self._check_ready(store)
            self.__draw_beginning(store, about, tag, others, idea)

        def work() -> str:
            _, notes, item = self._create(store, self.__draw_beginning(store, about, tag, others, idea))
            self._say(store, notes)
            if item is None:
                raise ChangeRefused(self._as_sentence(notes))
            return f"{self._news_of(item)}. You can read it on the World tab."

        what = (world_id, about.key if about else "", tag, tuple(person.key for person in others), idea)
        subject = f" about {about.name}" if about else f" with the tag {tag}" if tag else ""
        return self._start_job(what, check, work, f"Inventing {self.A_KIND}{subject}. This takes about a minute.",
                               busy=f"{self.A_KIND[:1].upper()}{self.A_KIND[1:]} that begins with exactly this is being written already. Wait until it is there, or choose something else.")

    @staticmethod
    def _find_selected(people: StoryPeople, wanted: Iterable[PersonRef], except_item: int | None = None) -> list[Character]:
        """The people the player selected, everybody once. Refuses if one of them can't take part, and says why, for each of them

        Args:
            except_item: the number of the story or event that is written again. Being part of it is no obstacle
        """
        found: list[Character] = []
        reasons: list[str] = []
        for person in without_repeats(wanted):
            character = people.find(person)
            if character is None:
                reasons.append((Problem.NO_BIO if people.has_no_story_bio(person) else Problem.UNKNOWN).for_player(person.name))
            elif problem := people.problem_with(character, except_item):
                reasons.append(people.explain(character, problem, except_item))
            else:
                found.append(character)
        if reasons:
            raise ChangeRefused(" ".join(reasons))
        names = [clean_name(character.name) for character in found]
        if same := next((character.name for character in found if names.count(clean_name(character.name)) > 1), None):
            raise ChangeRefused(f"You selected two people with the name {same}. The AI can't tell them apart, so select only one of them.")
        return found

    def _choice_of(self, item: Any, people: StoryPeople) -> PlayerChoice:
        """What the player chose for a story or event, for writing it again. Refuses if one of the people they selected can't take part any more"""
        return PlayerChoice(item.idea, tuple(self._find_selected(people, item.selected, item.number)), item.may_others_join)

    def _drives_again(self, record: Any, item: Any) -> list[DriveText]:
        """The same drives as before. None if it came from an idea"""
        return [] if item.idea else item.drives_drawn or self._context.drives.draw(record.drives_used, self._context.rng)

    def __draw_beginning(self, store: WorldStore, about: PersonRef | None, tag: str, others: Sequence[PersonRef], idea: str) -> Beginning:
        """See _start for the arguments. Refuses what can't be done, and says why"""
        if about is None and (others or idea):
            raise ChangeRefused(f"Select a Main Person first. Mantella has to know who the {self.KIND} is about.")
        people = self._context.people(store)
        with store.reading() as record:
            players_hold = record.hold
        choice = PlayerChoice(idea)
        if about is not None:
            main, *selected = self._find_selected(people, [about, *others])
            choice = PlayerChoice(idea, tuple(selected), may_others_join=not selected or bool(tag))
        elif tag:
            tagged = people.with_tag(tag)
            possible = people.who_can(people.draw_mains(tagged, self._context.rng, uses_wishes=False), 1)
            if not possible:
                reasons = "; ".join(people.explain(character, problem).rstrip(".") for character in tagged[:3] if (problem := people.problem_with(character)))
                raise ChangeRefused(f"Nobody with the tag {tag} can be in {self.A_KIND} right now" + (f": {reasons}." if reasons else "."))
            main = possible[0]
        else:
            if not players_hold:
                raise ChangeRefused("Mantella does not know yet in which hold you are. Enter a town or a building in Skyrim, then load a save.")
            possible = people.who_can(people.draw_mains(people.of_hold(players_hold), self._context.rng), 1)
            if not possible:
                raise ChangeRefused(f"Nobody in {HOLD_NAMES[players_hold]} can be in a new {self.KIND} right now.")
            main = possible[0]
        hold = players_hold if players_hold in main.holds or not main.holds else main.holds[0]
        chosen = {clean_name(name) for name in (main.name, *choice.names)} # By name, as the AI could not tell two people with the same one apart
        # Whoever was a main person recently can be one of the others
        with_tag = [character for character in people.with_tag(tag) if clean_name(character.name) not in chosen] if tag else []
        suggested = people.who_can(people.raffle(with_tag, self._context.rng), self._context.settings.people_suggested)
        if not suggested and not choice.people:
            tag, suggested = self._suggest(people, main, hold)
        return Beginning(main, suggested, hold, [] if idea else self._draw_drives(store), tag, choice=choice)

    @staticmethod
    def _as_sentence(notes: list[str]) -> str:
        text = "; ".join(notes).rstrip(".")
        return f"{text[:1].upper()}{text[1:]}."

    def _needed(self, record: Any, number: int) -> Any:
        item = record.item(number)
        if item is None:
            raise ChangeRefused(f"This {self.KIND} no longer exists.")
        return item

    # --- Changes without a request. They happen at once ---

    def _delete(self, world_id: str, number: int) -> str:
        store = self.store(world_id)
        with store.changing() as record:
            item = self._needed(record, number)
            title = item.title
            record.delete(item)
        self._after_change(store)
        return f"{title} was deleted."

    def _after_change(self, store: WorldStore) -> None:
        """Brings the memory files up to date now. Those of the people in a conversation follow as soon as it is over"""
        if not self._keeper.sync(store):
            with self.__changed:
                self.__to_settle[store.world_id] = store

    def change(self, world_id: str, number: int, make_change: Callable[[Any, Any], None]) -> None:
        """A change by hand. It also throws away an answer that is still on its way for this story or event"""
        store = self.store(world_id)
        with store.changing() as record:
            item = self._needed(record, number)
            make_change(record, item)
            item.version += 1
        self._after_change(store)
