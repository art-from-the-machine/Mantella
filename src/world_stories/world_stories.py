"""World Stories: people in Skyrim who live through their own stories, without the player.

This is the part the rest of Mantella talks to. When a check is made, and everything else that isn't about stories in particular, is in
daily_work.py. See world-stories-doc.md in Mantella-Spell.
"""
from typing import Any, Iterable

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_stories.daily_work import MOST_FAILURES_IN_A_ROW, DailyWork, GameReply, Job, WaitingCheck
from src.world_stories.editable_list import ChangeRefused
from src.world_stories.game_news import GameNews, OpenRequest, OpenRequests, make_news
from src.world_stories.player_talks import PlayerTalks, Wish, wishes, wishes_of_those_there
from src.world_stories.story import PersonRef, Story
from src.world_stories.story_context import StoryContext
from src.world_stories.story_keeper import StoryKeeper, is_main_traveling, why_main_cannot_go_on
from src.world_stories.story_people import StoryPeople
from src.world_stories.story_questions import DrawnPeople, StoryQuestions, is_due, new_stories_wanted
from src.world_stories.story_requests import RequestCancelled, StoryRequestFailed
from src.world_stories.story_store import FILE_NAME, Record, StoryStore
from src.world_stories.story_teller import Beginning, StoryTeller

__all__ = ["GameReply", "Job", "WorldStories"]

log = get_topic_logger(LogTopic.WORLD_STORIES)


class WorldStories(DailyWork):
    NAME = "World Stories"
    KIND, KINDS, A_KIND = "story", "stories", "a story"
    FILE_NAME = FILE_NAME
    NOTHING_TO_DO = "no step was due, and no new story was needed"
    LOG = log

    def __init__(self, context: StoryContext, runs_in_background: bool = True, turn: Any = None):
        self.__open_requests = OpenRequests()
        self.__can_people_come: dict[str, bool] = {} # What the add-on said about itself, also for a playthrough without a file
        super().__init__(context, runs_in_background, turn)
        self.__talks = PlayerTalks(lambda: self._context, self._keeper)

    def _make_store(self, folder: str) -> StoryStore:
        return StoryStore(folder, self.__open_requests.look_again)

    def _make_keeper(self) -> StoryKeeper:
        return StoryKeeper(lambda: self._context)

    def _make_teller(self) -> StoryTeller:
        return StoryTeller(lambda: self._context, self.__can_anybody_talk)

    def has_stories(self, world_id: str) -> bool:
        return self.has_file(world_id)

    # --- People who want to talk to the player ---

    def __can_add_on_do_it(self, store: StoryStore) -> bool | None:
        """None if the game has not said it yet"""
        with store.reading() as record:
            return self.__can_people_come.get(store.world_id, record.can_people_come)

    def __can_anybody_talk(self, store: StoryStore) -> bool:
        """Whether it is saved who wants to. Also while World Stories is off and a button writes a step, as it can be turned on again"""
        return self._context.settings.talks_are_remembered and self.__can_add_on_do_it(store) is not False

    def why_nobody_comes(self, world_id: str) -> str:
        """Why people in stories can't come to talk to the player now, for the World tab. '' if they can"""
        if not self._context.settings.is_enabled:
            return "World Stories is turned off, so nobody in a story comes to talk to you."
        if not self._context.settings.talks_are_remembered:
            return ("Nobody in a story comes to talk to you, because they would not remember what you say. "
                    "Turn on Enable Conversation Summaries on the Large Language Model tab.")
        if self.__can_add_on_do_it(self.store(world_id)) is False:
            return "Nobody in a story comes to talk to you, because the Mantella add-on in your game is too old for this. Install the newest one."
        return ""

    def on_day(self, world_id: str, player_name: str, day: int | None, hold_id: str = "", is_without_conversation: bool = False,
               can_people_come: bool = False) -> GameReply:
        if not world_id or day is None:
            return super().on_day(world_id, player_name, day, hold_id, is_without_conversation, can_people_come)
        self.__can_people_come[world_id] = can_people_come # First, as a step may be written as soon as the day is known
        reply = super().on_day(world_id, player_name, day, hold_id, is_without_conversation, can_people_come)
        if self.has_file(world_id):
            store = self.store(world_id)
            with store.reading() as record:
                is_news = record.can_people_come != can_people_come
            if is_news:
                with store.changing() as record:
                    record.can_people_come = can_people_come
        reply.asks_for_news = can_people_come and self._context.settings.is_enabled
        return reply

    def open_request(self) -> OpenRequest:
        """The game asks for news and waits for it. Called in the server's event loop"""
        return self.__open_requests.open()

    def close_request(self, request: OpenRequest) -> None:
        self.__open_requests.close(request)

    def settings_changed(self) -> None:
        """Something was changed on the settings page"""
        self.__open_requests.look_again()

    def replace_context(self, context: StoryContext) -> None:
        super().replace_context(context)
        self.__open_requests.look_again()

    def news(self, world_id: str) -> GameNews:
        """What the game shows and does now, because of the people who want to talk to the player"""
        if not self._context.settings.is_enabled:
            return GameNews(is_over=True)
        if self.why_nobody_comes(world_id) or not self.has_file(world_id):
            return GameNews()
        store = self.store(world_id)
        with store.reading() as record:
            return make_news(record, self._context.people_for(record, store)) if wishes(record) else GameNews()

    def who_wants_to_talk(self, world_id: str, number: int) -> list[Wish]:
        """Who in one story wants to talk to the player now, for the World tab. Nobody while they can't come"""
        if not self.has_file(world_id) or self.why_nobody_comes(world_id):
            return []
        store = self.store(world_id)
        with store.reading() as record:
            if not wishes(record):
                return []
            return [wish for wish in wishes_of_those_there(record, self._context.people_for(record, store)) if wish.story == number]

    def tell_conversation(self, people: list[PersonRef]) -> list[str]:
        """Why the people in the conversation with the player want to talk to them, and what they remember of it. Each of them is only told
        about once, so this can be called again whenever somebody joins"""
        world_id = self.last_world_id
        if not world_id or not self.has_file(world_id) or self.why_nobody_comes(world_id):
            return []
        return self.__talks.tell(self.store(world_id), people)

    def conversation_starts(self, world_id: str, day: int | None, people: Iterable[PersonRef] = ()) -> None:
        self.__talks.forget()
        super().conversation_starts(world_id, day, people)

    def conversation_ended(self, remembered_by: Iterable[str] = ()) -> None:
        try:
            self.__talks.conversation_ended(remembered_by) # First, as a step that waited for the end of the conversation is written after this
        finally:
            super().conversation_ended(remembered_by)

    # --- The check of a day ---

    def _questions(self, record: Record, people: StoryPeople, day: int, hold: str) -> StoryQuestions:
        return StoryQuestions(record, people, self._context.settings, day, hold, self._context.rng)

    def _new_ones_wanted(self, record: Record, people: StoryPeople, check: WaitingCheck) -> int:
        return new_stories_wanted(record, people, self._context.settings, record.current_day or 0, check.hold, is_rest=check.is_rest)

    def _has_free_place(self, record: Record) -> bool:
        return len(record.running()) < self._context.settings.stories_at_once

    def _go_on(self, check: WaitingCheck, drawn: DrawnPeople, times_gone_back: int, waiting: list[str]) -> tuple[list[str], int]:
        """Every running story, the one that is due the longest first"""
        store = check.store
        notes: list[str] = []
        failures = 0
        with store.reading() as record:
            running = [story.number for story in sorted(record.running(), key=lambda story: story.next_step_day)]
        for number in running:
            if failures >= MOST_FAILURES_IN_A_ROW or not self._may_go_on(store, times_gone_back):
                break
            is_service_problem, story_notes = self.__continue_story(store, number, drawn, waiting)
            failures = failures + 1 if is_service_problem else 0
            check.has_failed |= is_service_problem
            notes += story_notes
        return notes, failures

    def _after_beginning(self, check: WaitingCheck, item: Story, drawn: DrawnPeople, waiting: list[str]) -> tuple[bool, list[str]]:
        """The second step happens on the same day if zero days were drawn"""
        if item.next_step_day > item.steps[0].day:
            return False, []
        return self.__continue_story(check.store, item.number, drawn, waiting)

    def __continue_story(self, store: StoryStore, number: int, drawn: DrawnPeople, waiting: list[str]) -> tuple[bool, list[str]]:
        """Writes the step of a story that is due, and the ones after it if they happen on the same day.

        Args:
            waiting: gets a note if the step waits, because somebody from the story is in a conversation

        Returns:
            whether the service did not answer, and what happened
        """
        notes: list[str] = []
        while True:
            has_failed, is_due_again = self.__write_due_step(store, number, drawn, waiting, notes)
            if not is_due_again:
                return has_failed, notes

    def __write_due_step(self, store: StoryStore, number: int, drawn: DrawnPeople, waiting: list[str], notes: list[str]) -> tuple[bool, bool]:
        """Writes one step, if one is due. Returns whether the service did not answer, and whether the next step happens on the same day.

        Args:
            notes: gets what happened
        """
        if not self.__is_step_due(store, number, waiting, notes):
            return False, False # Nothing to write, so there is no need to wait for a turn
        with self._my_turn():
            if not self.__is_step_due(store, number, waiting, notes): # Again, as it may have had to wait
                return False, False
            with store.reading() as record:
                story = record.story(number)
                step_number, title = len(story.steps) + 1, story.title
            try:
                self._activity = f"Writing step {step_number} of {title}"
                self._last_paid_check = self._context.clock()
                saved = self._teller.write_step(store, number, drawn.for_steps.pop(number, None), is_by_itself=True)
            except StoryRequestFailed as e:
                log.warning(f"Step {step_number} of {title} was not written: {e}")
                notes.append(f"step {step_number} of {title} was not written. {str(e).rstrip('.')}")
                return e.is_service_problem, False
            self._keeper.sync(store)
        step = saved.steps[-1]
        notes.append(f"step {len(saved.steps)} of {saved.title} was written" + (", and the story has ended" if step.is_ending else ""))
        return False, not step.is_ending and saved.next_step_day <= step.day

    def __is_step_due(self, store: StoryStore, number: int, waiting: list[str], notes: list[str]) -> bool:
        """Whether a step can be written now. If not, and there is something to say about it, one of the lists gets a note"""
        with store.changing() as record:
            story = record.story(number)
            day = record.current_day or 0
            if story is None or story.is_over():
                return False
            people = self._context.people_for(record, store)
            has_step_now = is_due(story, day) or any(step.day <= day for step in story.waiting_steps())
            if has_step_now and (talking := self._context.who_is_in_conversation(people, story)):
                waiting.append(f"{story.title} goes on after the conversation with {talking}")
                return False
            if story.waiting_steps():
                return False
            main_problem = why_main_cannot_go_on(story, people)
            if main_problem:
                notes.append(self._keeper.cut_short(story, main_problem, day))
                return False
            if not is_due(story, day):
                return False
            if is_main_traveling(story, people):
                notes.append(f"{story.title} waits until {story.main.name} no longer travels with you")
                return False
        return True

    # --- The buttons ---

    def start_story(self, world_id: str, about: PersonRef | None = None, tag: str = "") -> Job:
        """Start a Story, on the World tab. With about: Start a Story About This NPC. With tag: Start a Story with This Tag"""
        return self._start(world_id, about, tag)

    def write_next_step(self, world_id: str, number: int) -> Job:
        store = self.store(world_id)

        def work() -> str:
            self._activity = "Writing the next step"
            story = self._teller.write_step(store, number)
            self._keeper.sync(store)
            return self.__say_written(store, story)

        return self._start_job(lambda: self.__check_can_continue(store, number), work, "Writing the next step. This takes about a minute.")

    def __say_written(self, store: StoryStore, story: Story) -> str:
        step = story.steps[-1]
        text = f"step {len(story.steps)} of {story.title} was written" + (", and it is the ending" if step.is_ending else "")
        self._say(store, [text])
        return self._as_sentence([text])

    def __check_can_continue(self, store: StoryStore, number: int, may_have_waiting_steps: bool = False) -> None:
        self._check_ready(store)
        with store.reading() as record:
            story = self._needed(record, number)
            if story.is_over() or (may_have_waiting_steps and story.is_fully_written()):
                raise ChangeRefused(f"{story.title} already has its ending.")
            if story.waiting_steps() and not may_have_waiting_steps:
                raise ChangeRefused(f"{story.title} has steps that have not happened yet. The next one can be written when they have.")
            people = self._context.people_for(record, store)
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
                with self._my_turn():
                    with store.reading() as record:
                        story = record.story(number)
                        count = len(story.steps) if story else 0
                    if story is None:
                        raise RequestCancelled("The story was deleted.")
                    self._activity = f"Writing step {count + 1} of {story.title}"
                    story = self._teller.write_step(store, number, is_ahead=True)
                    self._keeper.sync(store)
                message = self.__say_written(store, story)
                if story.steps[-1].is_ending:
                    return message

        return self._start_job(lambda: self.__check_can_continue(store, number, may_have_waiting_steps=True), work,
                               "Writing the whole story to its ending. This takes about five minutes. Each step appears as soon as it is written.", is_one_turn=False)

    def write_step_again(self, world_id: str, number: int, step_number: int) -> Job:
        """Replaces a step and everything after it. For the first step, the whole story is invented again"""
        store = self.store(world_id)

        def check() -> None:
            self._check_ready(store)
            people, story = self.__check_can_change_steps(store, number, step_number, step_number - 1)
            self.__check_main(story, people)

        def work() -> str:
            if step_number > 1:
                self._activity = f"Writing step {step_number} again"
                story = self._teller.write_step(store, number, replaces_step=step_number)
                self._keeper.sync(store)
                return self.__say_written(store, story)
            people = self._context.people(store)
            with store.reading() as record:
                old = self._needed(record, number)
                main = people.find(old.main)
                assert main is not None
                others = people.who_can([character for character in (people.find(person) for person in old.suggested) if character], except_story=number)
                beginning = Beginning(main, others, old.hold, old.drives_drawn or self._context.drives.draw(record.drives_used, self._context.rng), old.tag, number)
            _, notes, story = self._create(store, beginning)
            self._say(store, notes)
            if story is None:
                raise ChangeRefused(self._as_sentence(notes))
            return self._as_sentence(notes)

        return self._start_job(check, work, f"Writing step {step_number} again. This takes about a minute.")

    def __check_can_change_steps(self, store: StoryStore, number: int, step_number: int, keep: int) -> tuple[StoryPeople, Story]:
        """A story that goes back to an earlier step is running again. That needs everybody from the steps that stay"""
        with store.reading() as record:
            story = self._needed(record, number)
            if not 1 <= step_number <= len(story.steps):
                raise ChangeRefused("This step no longer exists.")
            people = self._context.people_for(record, store)
            for person in story.people(keep):
                other_story = people.story_of(person, except_story=number)
                if other_story:
                    raise ChangeRefused(f"{person.name} is part of another running story now: {other_story.title}.")
        return people, story

    # --- Changes without a request. They happen at once ---

    def rewind(self, world_id: str, number: int, step_number: int) -> str:
        """Deletes every step after this one, so the story can go on differently"""
        store = self.store(world_id)
        context = self._context
        _, story = self.__check_can_change_steps(store, number, step_number, step_number)
        if step_number == len(story.steps):
            raise ChangeRefused(f"Step {step_number} is the last one, so there is nothing after it to delete.")
        with store.changing() as record:
            story = self._needed(record, number)
            record.cut_steps(story, step_number)
            settings = context.settings
            story.next_step_day = max(record.current_day or 0, story.steps[-1].day + context.dice.days_until_next(settings.shortest, settings.longest))
        self._after_change(store)
        return f"{story.title} is back at step {step_number}. The next step is due on Day {story.next_step_day}."

    def end_story(self, world_id: str, number: int) -> str:
        """The next step becomes the ending"""
        store = self.store(world_id)
        self.__check_can_continue(store, number)
        with store.changing() as record:
            story = self._needed(record, number)
            story.ends_next = True
            story.version += 1
        return f"{story.title} will come to its ending with step {len(story.steps) + 1}, on Day {max(story.next_step_day, record.current_day or 0)}."

    def delete_story(self, world_id: str, number: int) -> str:
        return self._delete(world_id, number)
