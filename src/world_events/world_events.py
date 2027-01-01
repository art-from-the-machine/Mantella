"""World Events: something that happens to people in Skyrim in a single day, without the player.

This is the part the rest of Mantella talks to. When a check is made, and everything else that World Stories does in the same way, is in
src/world_stories/daily_work.py. The two features know nothing about each other. See world-events-doc.md in Mantella-Spell.
"""
from typing import Sequence

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_events.event import Event
from src.world_events.event_context import EventContext, EventSettings
from src.world_events.event_keeper import EventKeeper
from src.world_events.event_store import FILE_NAME, EventRecord, EventStore
from src.world_events.event_teller import EventTeller
from src.world_stories.daily_work import DailyWork, Job, WaitingCheck
from src.world_stories.editable_list import ChangeRefused
from src.world_stories.story import PersonRef
from src.world_stories.story_people import Character, StoryPeople
from src.world_stories.story_questions import DrawnPeople, Places, Questions, new_ones_wanted
from src.world_stories.story_teller import Beginning

log = get_topic_logger(LogTopic.WORLD_EVENTS)


def new_events_wanted(record: EventRecord, settings: EventSettings, day: int, hold: str, about_to_be_free: int = 0, is_rest: bool = False) -> int:
    """How many events Mantella starts by itself in this check, in the hold where the player is. For the rest of a check that was already
    made (is_rest), no additional one"""
    if not hold:
        return 0
    may_add = not is_rest and record.last_check_hold == hold
    return new_ones_wanted(Places(settings.events_at_once, settings.additional_in_new_hold, settings.most_new_per_day), [event.hold for event in record.with_a_place(day)],
                           hold, may_add, record.new_events if record.new_events_day == day else 0, about_to_be_free)


class WorldEvents(DailyWork):
    NAME = "World Events"
    KIND, KINDS, A_KIND = "event", "events", "an event"
    HAS_BEGUN = "has happened"
    FILE_NAME = FILE_NAME
    NOTHING_TO_DO = "no new event was needed"
    LOG = log

    def _make_store(self, folder: str) -> EventStore:
        return EventStore(folder)

    def _make_keeper(self) -> EventKeeper:
        return EventKeeper(lambda: self._context)

    def _make_teller(self) -> EventTeller:
        return EventTeller(lambda: self._context)

    @property
    def context(self) -> EventContext:
        return self._context

    # --- The check of a day ---

    def _questions(self, record: EventRecord, people: StoryPeople, day: int, hold: str) -> Questions:
        """Also about everybody in the events whose day has come again: if somebody has died, the event doesn't come back, and its place is free"""
        settings, due = self._context.settings, record.due_again(day)
        first = [person for event in due for person in event.people()]
        return Questions(people, settings.people_suggested, day, hold, self._context.rng, first, new_events_wanted(record, settings, day, hold, about_to_be_free=len(due)))

    def _new_ones_wanted(self, record: EventRecord, people: StoryPeople, check: WaitingCheck) -> int:
        return new_events_wanted(record, self._context.settings, record.current_day or 0, check.hold, is_rest=check.is_rest)

    def _has_free_place(self, record: EventRecord) -> bool:
        return len(record.with_a_place(record.current_day or 0)) < self._context.settings.events_at_once

    def _go_on(self, check: WaitingCheck, drawn: DrawnPeople, times_gone_back: int, waiting: list[str]) -> tuple[list[str], int]:
        """An event is over on its day, so nothing goes on. But one that comes back may have to wait for the end of a conversation"""
        waiting += self._keeper.why_still_waiting(check.store)
        return [], 0

    def _news_of(self, item: Event) -> str:
        if item.is_waiting:
            return f"{item.title} was written, {self.A_KIND} about {item.main.name}. It happens on Day {item.day}"
        return super()._news_of(item)

    # --- The buttons ---

    def start_event(self, world_id: str, about: PersonRef | None = None, tag: str = "", others: Sequence[PersonRef] = (), idea: str = "") -> Job:
        """Start an Event, on the World tab, with what the player chose there. Only with about: Start an Event About This NPC. Only with tag:
        Start an Event with This Tag. For what they mean together, see _start"""
        return self._start(world_id, about, tag, others, idea)

    def write_event_again(self, world_id: str, number: int) -> Job:
        """Replaces an event with a new one, with the same main person, suggested people and drives, or from the same idea with the same selected people"""
        store = self.store(world_id)

        def check() -> None:
            self._check_ready(store)
            _, people = self.__main_of(store, number)
            with store.reading() as record:
                self._choice_of(self._needed(record, number), people)

        def work() -> str:
            main, people = self.__main_of(store, number)
            with store.reading() as record:
                old: Event = self._needed(record, number)
                others = people.who_can([character for character in (people.find(person) for person in old.suggested) if character], except_story=number)
                beginning = Beginning(main, others, old.hold, self._drives_again(record, old), old.tag, number, self._choice_of(old, people))
            _, notes, event = self._create(store, beginning)
            self._say(store, notes)
            if event is None:
                raise ChangeRefused(self._as_sentence(notes))
            return self._as_sentence(notes)

        return self._start_job((world_id, number), check, work, "Writing this event again. This takes about a minute.")

    def __main_of(self, store: EventStore, number: int) -> tuple[Character, StoryPeople]:
        """The main person of an event that is written again, if they can still be in it, and everybody as they are on its day"""
        with store.reading() as record:
            event: Event = self._needed(record, number)
            people = self._context.people_for(record, store, day=EventTeller.day_of(record, event))
        main = people.find(event.main)
        if main is None:
            raise ChangeRefused(f"{event.main.name} is no longer in the character list, so {event.title} can't be written again.")
        if problem := people.problem_with(main, except_story=number):
            raise ChangeRefused(people.explain(main, problem, except_story=number))
        return main, people

    def delete_event(self, world_id: str, number: int) -> str:
        return self._delete(world_id, number)
