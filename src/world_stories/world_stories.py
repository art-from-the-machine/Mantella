"""World Stories: people in Skyrim who live through their own stories, without the player.

This is the part the rest of Mantella talks to. When a check is made, and everything else that isn't about stories in particular, is in
daily_work.py. See world-stories-doc.md in Mantella-Spell.
"""
from dataclasses import replace
from typing import Any, Iterable, Sequence

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_stories.daily_work import MOST_FAILURES_IN_A_ROW, DailyWork, GameReply, Job, WaitingCheck
from src.world_stories.editable_list import ChangeRefused
from src.world_stories.game_news import OVER, GameNews, NewsRequest, OpenRequest, OpenRequests, make_news, meeting_message, story_meetings, waiting_message
from src.world_stories.player_talks import (PlayerTalks, Waiting, Wish, does_anybody_need_player, how_waiting_ends, waitings_of_those_there, wishes,
                                            wishes_of_those_there)
from src.world_stories.story import MEETING_INSTEAD, NOT_COME, NOT_POSSIBLE, PERSON_GONE, SKIPPED, TRAVELS, Meeting, PersonRef, Story, WaitsForPlayer
from src.world_stories.story_context import StoryContext
from src.world_stories.story_journal import MOST_STORIES, make_journal
from src.world_stories.story_keeper import StoryKeeper, is_main_traveling, why_main_cannot_go_on
from src.world_stories.story_people import StoryPeople
from src.world_stories.story_questions import DrawnPeople, StoryQuestions, is_agreed_day, is_due, new_stories_wanted
from src.world_stories.story_requests import RequestCancelled, StoryRequestFailed
from src.world_stories.story_store import FILE_NAME, Record, StoryStore
from src.world_stories.story_teller import Beginning, StoryTeller
from src.world_stories.story_texts import names_text
from src.world_stories.story_waiting import WaitingQuestion, use_answers, use_meetings, why_nobody_waits_any_more

__all__ = ["GameReply", "Job", "WorldStories"]

log = get_topic_logger(LogTopic.WORLD_STORIES)

WHY_OVER = {NOT_COME: "you did not come", PERSON_GONE: "somebody who was expected there is gone", NOT_POSSIBLE: "the Mantella add-on in your game is too old",
            MEETING_INSTEAD: "you have agreed on a meeting", TRAVELS: "you travel together"}


class WorldStories(DailyWork):
    NAME = "World Stories"
    KIND, KINDS, A_KIND = "story", "stories", "a story"
    FILE_NAME = FILE_NAME
    NOTHING_TO_DO = "no step was due, and no new story was needed"
    LOG = log

    def __init__(self, context: StoryContext, runs_in_background: bool = True, turn: Any = None):
        self.__open_requests = OpenRequests()
        self.__can_people_come: dict[str, bool] = {} # What the add-on said about itself, also for a playthrough without a file
        self.__left_out_of_journal = 0 # How many running stories the log has already named
        super().__init__(context, runs_in_background, turn)
        self.__talks = PlayerTalks(lambda: self._context, self._keeper)
        self.__question = WaitingQuestion(lambda: self._context)

    def _make_store(self, folder: str) -> StoryStore:
        return StoryStore(folder, self.__open_requests.look_again)

    def _make_keeper(self) -> StoryKeeper:
        return StoryKeeper(lambda: self._context)

    def _make_teller(self) -> StoryTeller:
        return StoryTeller(lambda: self._context, self.__can_anybody_talk)

    def has_stories(self, world_id: str) -> bool:
        return self.has_file(world_id)

    # --- People who want to talk to the player, or wait for them ---

    def __can_add_on_do_it(self, store: StoryStore) -> bool | None:
        """None if the game has not said it yet"""
        with store.reading() as record:
            return self.__can_people_come.get(store.world_id, record.can_people_come)

    def __can_anybody_talk(self, store: StoryStore) -> bool:
        """Whether it is saved who wants to, and whether anybody can wait for the player. Also while World Stories is off and a button writes a
        step, as it can be turned on again"""
        return self.__can_add_on_do_it(store) is not False

    def __can_people_come_now(self, world_id: str) -> bool:
        """Whether people in stories can come to the player or wait for them now"""
        return self._context.settings.is_enabled and self.__can_anybody_talk(self.store(world_id))

    def why_nobody_comes(self, world_id: str) -> str:
        """Why people in stories can't come to the player now, for the World tab. '' if they can"""
        if not self._context.settings.is_enabled:
            return "World Stories is turned off, so nobody in a story comes to talk to you or waits for you."
        if self.__can_add_on_do_it(self.store(world_id)) is False:
            return "Nobody in a story comes to talk to you or waits for you, because the Mantella add-on in your game is too old for this. Install the newest one."
        return ""

    def on_day(self, world_id: str, player_name: str, day: int | None, hold_id: str = "", is_without_conversation: bool = False,
               can_people_come: bool = False) -> GameReply:
        if is_without_conversation:
            self.__talks.save_was_loaded()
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
        """What the game shows and does now, because of the people who want to talk to the player or wait for them, and the stories in the journal.
        The journal has them also if nobody can come to the player"""
        if not self._context.settings.is_enabled:
            return GameNews(is_over=True)
        if not self.has_file(world_id):
            return GameNews()
        can_come, store = self.__can_people_come_now(world_id), self.store(world_id)
        with store.reading() as record:
            if not record.stories:
                return GameNews()
            people = self._context.people_for(record, store)
            news = make_news(record, people, self._context.settings.days_waits) if can_come and does_anybody_need_player(record) else GameNews()
            meetings = story_meetings(record) if can_come else ()
            journal, left_out = make_journal(record, people)
        if left_out != self.__left_out_of_journal:
            self.__left_out_of_journal = left_out
            if left_out:
                log.warning(f"The journal has room for {MOST_STORIES} running stories, so the newest {left_out} of them {'is' if left_out == 1 else 'are'} not in it")
        return replace(news, journal=journal, story_meetings=meetings)

    def request_for_news(self, world_id: str, request: NewsRequest) -> None:
        """The game asks for news, and says what it has done with the last ones, and what the player has agreed on. Once for each request"""
        if not request.known_id:
            self.__talks.save_was_loaded()
        if not self.has_file(world_id) or not self._context.settings.is_enabled:
            return
        store, context = self.store(world_id), self._context
        with store.reading() as record:
            has_other_meetings = record.meetings != list(request.meetings)
        if has_other_meetings:
            settings = context.settings
            with store.changing() as record:
                if request.known_id: # Otherwise, what is missing may not have been agreed on yet in the loaded save
                    self.__talks.meetings_changed(record.meetings, list(request.meetings))
                was_just_missed = use_meetings(record, list(request.meetings), lambda: context.dice.days_until_next(settings.shortest, settings.longest), settings.longest)
            self._after_change(store) # Whoever has waited in vain remembers it
            if was_just_missed:
                self._check_again(store)
        if request.known_id and request.known_id == self.news(world_id).id and self.__can_people_come_now(world_id):
            self.__news_have_arrived(store, request)

    def __news_have_arrived(self, store: StoryStore, request: NewsRequest) -> None:
        """The game knows who waits for the player, so their time begins. It also says when it is over"""
        context = self._context
        with store.reading() as record:
            if not any(story.open_waitings() for story in record.stories):
                return
        is_time_over = False
        with store.changing() as record:
            people, today = context.people_for(record, store), record.current_day or 0
            for story in record.stories:
                for waiting in story.open_waitings():
                    if waiting.received_day is None:
                        waiting.received_day = today
                    first = people.find(waiting.people[0].person)
                    use_answers(waiting, request.answers, context.game.places, story.hold, first.tags if first else ())
                    if waiting.over_day is None and any(answer == OVER and waiting.has(person) for person, answer in request.answers):
                        waiting.over_day = today
                        is_time_over = True
        if is_time_over:
            self._check_again(store) # The story goes on now, and not only tomorrow

    def who_waits(self, world_id: str, number: int) -> list[Waiting]:
        """Who in one story waits for the player now, for the World tab: one for each place and time. Nobody while they can't"""
        if not self.has_file(world_id) or not self.__can_people_come_now(world_id):
            return []
        store = self.store(world_id)
        with store.reading() as record:
            if not does_anybody_need_player(record):
                return []
            return [waiting for waiting in waitings_of_those_there(record, self._context.people_for(record, store)) if waiting.story == number]

    def meeting_before(self, world_id: str, number: int) -> Meeting | None:
        """The meeting agreed on with MeetAt that a running story waits for, for the World tab"""
        if not self.has_file(world_id) or not self.__can_people_come_now(world_id):
            return None
        with self.store(world_id).reading() as record:
            story = record.story(number)
            return record.meeting_before_next_step(story, self._context.settings.longest) if story and not story.is_over() else None

    def who_wants_to_talk(self, world_id: str, number: int) -> list[Wish]:
        """Who in one story wants to talk to the player now, for the World tab. Nobody while they can't come"""
        if not self.has_file(world_id) or not self.__can_people_come_now(world_id):
            return []
        store = self.store(world_id)
        with store.reading() as record:
            if not wishes(record):
                return []
            return [wish for wish in wishes_of_those_there(record, self._context.people_for(record, store)) if wish.story == number]

    def tell_conversation(self, people: list[PersonRef], place_here: str = "") -> list[str]:
        """Why the people in the conversation with the player want to talk to them or wait for them, and what they remember of it. Each of them
        is only told about once, so this can be called again whenever somebody joins

        Args:
            place_here: the ID of the building the player is in, if somebody from a story waits for them there
        """
        world_id = self.last_world_id
        if not world_id or not self.has_file(world_id) or not self.__can_people_come_now(world_id):
            return []
        return self.__talks.tell(self.store(world_id), people, place_here)

    def conversation_starts(self, world_id: str, day: int | None, people: Iterable[PersonRef] = ()) -> None:
        self.__talks.forget()
        super().conversation_starts(world_id, day, people)

    def conversation_ended(self, talked_with: Iterable[str] = ()) -> None:
        try:
            store = self.store(self.last_world_id) if self.last_world_id else None
            self.__talks.conversation_ended(store, talked_with) # First, as a step that waited for the end of the conversation is written after this
        finally:
            super().conversation_ended(talked_with)

    # --- The check of a day ---

    def _questions(self, record: Record, people: StoryPeople, day: int, hold: str) -> StoryQuestions:
        return StoryQuestions(record, people, self._context.settings, day, hold, self._context.rng)

    def _new_ones_wanted(self, record: Record, people: StoryPeople, check: WaitingCheck) -> int:
        return new_stories_wanted(record, people, self._context.settings, record.current_day or 0, check.hold, is_rest=check.is_rest)

    def _has_free_place(self, record: Record) -> bool:
        return len(record.running()) < self._context.settings.stories_at_once

    def _go_on(self, check: WaitingCheck, drawn: DrawnPeople, times_gone_back: int, waiting: list[str]) -> tuple[list[str], int]:
        """Every running story, the one that is due the longest first. Then those that are over, if somebody can still wait for the player"""
        store = check.store
        notes: list[str] = []
        failures = 0
        with store.reading() as record:
            numbers = [story.number for story in sorted(record.running(), key=lambda story: story.next_step_day)]
            numbers += [story.number for story in record.stories if story.is_over() and (story.open_waitings() or story.has_question_after_last_step())]
        for number in numbers:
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
        """Writes the step of a story that is due, and the ones after it if they happen on the same day. Before each of them, and after the last
        one, somebody may begin to wait for the player.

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
        """Writes one step, if one is due and nobody waits for the player or meets them before it. For a story that is over, and on a day on which
        somebody has agreed to meet the player while others still wait, only the question who waits can be due.

        Args:
            notes: gets what happened

        Returns:
            whether the service did not answer, and whether to go on right away: the next step happens on the same day, or the story has just ended
        """
        if not self.__is_anything_due(store, number, waiting, notes):
            return False, False # Nothing to ask for, so there is no need to wait for a turn
        with self._my_turn():
            if not self.__is_anything_due(store, number, waiting, notes): # Again, as it may have had to wait
                return False, False
            with store.reading() as record:
                story = record.story(number)
                step_number, title, is_over = len(story.steps) + 1, story.title, story.is_over()
                is_asked = is_over or (self.__can_anybody_talk(store) and (story.steps[-1].is_question_needed or is_agreed_day(story, record.current_day or 0)))
            try:
                self._last_paid_check = self._context.clock()
                if is_asked:
                    self.__ask_who_waits(store, number, notes)
                if is_over or not self.__is_step_due(store, number):
                    return False, False
                self._activity = f"Writing step {step_number} of {title}"
                saved = self._teller.write_step(store, number, drawn.for_steps.pop(number, None), is_by_itself=True)
            except StoryRequestFailed as e:
                failed = f"Mantella does not know yet who waits for you now that {title} is over" if is_over else f"step {step_number} of {title} was not written"
                log.warning(f"{failed}: {e}")
                notes.append(f"{failed}. {str(e).rstrip('.')}")
                return e.is_service_problem, False
            self._keeper.sync(store)
        step = saved.steps[-1]
        notes.append(f"step {len(saved.steps)} of {saved.title} was written" + (", and the story has ended" if step.is_ending else ""))
        return False, step.asks_who_waits if step.is_ending else saved.next_step_day <= step.day

    def __is_step_due(self, store: StoryStore, number: int) -> bool:
        """Not once somebody waits for the player, or has agreed to meet them on a later day"""
        with store.reading() as record:
            return is_due(record, self._needed(record, number), record.current_day or 0, self._context.settings.longest)

    def __ask_who_waits(self, store: StoryStore, number: int, notes: list[str]) -> None:
        """Asks who waits for the player now or meets them later, before the next step or after the last one"""
        self._activity = "Asking who waits for you"
        found = self.__question.ask(store, number)
        with store.reading() as record:
            title = self._needed(record, number).title
        for waits in found.now:
            if all(waiter.was_with_player for waiter in waits.people):
                what = f"{names_text(waits.names)} want{'s' if len(waits.names) == 1 else ''} to talk to you"
            elif waits.is_agreed_day:
                what = meeting_message(waits.names, waits.where, waits.hour).rstrip(".")
            else:
                what = waiting_message(waits.names, waits.where).rstrip(".")
            notes.append(f"{what} because of {title}")
        notes += [f"{agreed.person.name} has agreed to meet you on Day {agreed.day} because of {title}" for agreed in found.later]

    def __is_anything_due(self, store: StoryStore, number: int, waiting: list[str], notes: list[str]) -> bool:
        """Whether a step can be written now, or the question who waits has to be asked again or after the last step. Also ends a waiting whose time
        is over. If nothing is due, and there is something to say about it, one of the lists gets a note"""
        with store.changing() as record:
            story = record.story(number)
            day = record.current_day or 0
            if story is None:
                return False
            people, settings, can_wait = self._context.people_for(record, store), self._context.settings, self.__can_anybody_talk(store)
            over = [(waits, why_over) for waits in story.open_waitings()
                    if (why_over := why_nobody_waits_any_more(record, story, waits, people, day, settings.days_waits, can_wait))]
            is_question_left = can_wait and (self.__has_question_now(record, story) or is_agreed_day(story, day))
            has_something_now = over or is_question_left or is_due(record, story, day, settings.longest) or any(step.day <= day for step in story.waiting_steps())
            if has_something_now and (talking := self._context.who_is_in_conversation(people, story)):
                waiting.append(f"{story.title} goes on after the conversation with {talking}")
                return False
            if story.waiting_steps():
                return False
            if not story.is_over() and (main_problem := why_main_cannot_go_on(story, people)):
                notes.append(self._keeper.cut_short(story, main_problem, day))
                return False
            for waits, why_over in over:
                notes.append(f"{names_text(waits.names)} no longer wait{'s' if len(waits.names) == 1 else ''} for you{f' {waits.where}' if waits.where else ''} "
                             f"({story.title}), because {WHY_OVER[why_over]}")
                record.end_waiting(story, waits, why_over)
            is_anything_due = is_question_left or (not story.is_over() and is_due(record, story, day, settings.longest))
            if is_anything_due and not story.is_over() and is_main_traveling(story, people):
                notes.append(f"{story.title} waits until {story.main.name} no longer travels with you")
                is_anything_due = False
        if over:
            self._keeper.sync(store) # They remember that they waited in vain
        return is_anything_due

    def __has_question_now(self, record: Record, story: Story) -> bool:
        """The question after the last step. While somebody in the story has a meeting with the player, it waits, like a next step. So it does until
        the first day on which somebody has agreed to meet the player"""
        return (story.has_question_after_last_step() and record.meeting_before_next_step(story, self._context.settings.longest) is None
                and (not story.agreed_days() or story.steps[-1].has_agreed_day(record.current_day or 0)))

    # --- The buttons ---

    def start_story(self, world_id: str, about: PersonRef | None = None, tag: str = "", others: Sequence[PersonRef] = (), idea: str = "") -> Job:
        """Start a Story, on the World tab, with what the player chose there. Only with about: Start a Story About This NPC. Only with tag: Start
        a Story with This Tag. For what they mean together, see _start"""
        return self._start(world_id, about, tag, others, idea)

    def write_next_step(self, world_id: str, number: int) -> Job:
        store = self.store(world_id)

        return self._start_job((world_id, number), lambda: self.__check_can_continue(store, number), lambda: self.__write_by_button(store, number),
                               "Writing the next step. This takes about a minute.")

    def __write_by_button(self, store: StoryStore, number: int, replaces_step: int | None = None) -> str:
        """Writes a step without asking who waits for the player before it. Whoever waits no longer does. After the last step, Mantella asks as always"""
        self._activity = "Writing the next step" if replaces_step is None else f"Writing step {replaces_step} again"
        story = self._teller.write_step(store, number, replaces_step=replaces_step)
        self._keeper.sync(store)
        message = self.__say_written(store, story)
        with store.reading() as record:
            is_question_left = self.__has_question_now(record, story)
        if is_question_left and self._context.settings.is_enabled:
            notes: list[str] = []
            try:
                self.__ask_who_waits(store, number, notes)
            except StoryRequestFailed as e: # Asked again with the next check
                log.warning(f"Mantella does not know yet who waits for the player now that {story.title} is over: {e}")
            if notes:
                self._say(store, [message.rstrip("."), *notes])
                return f"{message} {self._as_sentence(notes)}"
        return message

    def go_on_without_me(self, world_id: str, number: int) -> Job:
        """Nobody waits for the player any more, and the next step is written at once"""
        store = self.store(world_id)

        def needed(record: Record) -> tuple[Story, list[WaitsForPlayer]]:
            story = self._needed(record, number)
            if not (waitings := story.open_waitings()):
                raise ChangeRefused(f"Nobody waits for you because of {story.title} any more.")
            return story, waitings

        def check() -> None:
            self._check_ready(store)
            with store.reading() as record:
                story, _ = needed(record)
                people = self._context.people_for(record, store)
            if not story.is_over():
                self.__check_main(story, people)

        def work() -> str:
            with store.changing() as record:
                story, waitings = needed(record)
                people = self._context.people_for(record, store)
                text = f"{self.__no_longer_waits(waitings)} because of {story.title}"
                if story.waiting_steps(): # From before an older save was loaded
                    self._keeper.change_from(record, story)
                for waits in waitings:
                    record.end_waiting(story, waits, how_waiting_ends(waits, people, SKIPPED))
                is_over = story.is_over()
            self._after_change(store)
            if is_over:
                self._say(store, [text])
                return self._as_sentence([text])
            return self.__write_by_button(store, number)

        return self._start_job((world_id, number), check, work, "The story goes on without you. This takes about a minute.")

    @staticmethod
    def __no_longer_waits(waitings: list[WaitsForPlayer]) -> str:
        names = list(dict.fromkeys(name for waits in waitings for name in waits.names))
        return f"{names_text(names)} no longer wait{'s' if len(names) == 1 else ''} for you"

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

        return self._start_job((world_id, number), lambda: self.__check_can_continue(store, number, may_have_waiting_steps=True), work,
                               "Writing the whole story to its ending. This takes about five minutes. Each step appears as soon as it is written.", is_one_turn=False)

    def write_step_again(self, world_id: str, number: int, step_number: int) -> Job:
        """Replaces a step and everything after it. For the first step, the whole story is invented again"""
        store = self.store(world_id)

        def check() -> None:
            self._check_ready(store)
            people, story = self.__check_can_change_steps(store, number, step_number, step_number - 1)
            self.__check_main(story, people)
            if step_number == 1:
                self._choice_of(story, people)

        def work() -> str:
            if step_number > 1:
                return self.__write_by_button(store, number, step_number)
            people = self._context.people(store)
            with store.reading() as record:
                old = self._needed(record, number)
                main = people.find(old.main)
                assert main is not None
                others = people.who_can([character for character in (people.find(person) for person in old.suggested) if character], except_story=number)
                beginning = Beginning(main, others, old.hold, self._drives_again(record, old), old.tag, number, self._choice_of(old, people))
            _, notes, story = self._create(store, beginning)
            self._say(store, notes)
            if story is None:
                raise ChangeRefused(self._as_sentence(notes))
            return self._as_sentence(notes)

        return self._start_job((world_id, number), check, work, f"Writing step {step_number} again. This takes about a minute.")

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
            settings, today, step = context.settings, record.current_day or 0, story.steps[-1]
            story.next_step_day = max(today, step.day + context.dice.days_until_next(settings.shortest, settings.longest))
            step.due_day, step.moved_day = None, None
            agreed_day = step.next_agreed_day(today)
            if agreed_day is not None and agreed_day < story.next_step_day:
                story.move_next_step(step, agreed_day, today)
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
            when = f"on Day {max(story.next_step_day, record.current_day or 0)}"
            if waitings := story.open_waitings():
                when = f"once {self.__no_longer_waits(waitings)}"
        return f"{story.title} will come to its ending with step {len(story.steps) + 1}, {when}."

    def delete_story(self, world_id: str, number: int) -> str:
        return self._delete(world_id, number)
