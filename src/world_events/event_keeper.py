"""Keeps the events and people's memories together: adds what everybody remembers, takes it out when an older save is loaded, and brings it
back when the day of the event comes again. Nothing here sends a request.
"""
from typing import Callable

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_events.event import Event
from src.world_events.event_context import EventContext
from src.world_events.event_store import EventRecord, EventStore
from src.world_stories.story import MemoryEntry, PersonRef, is_among
from src.world_stories.story_keeper import MemoryKeeper
from src.world_stories.story_people import StoryPeople

log = get_topic_logger(LogTopic.WORLD_EVENTS)


class EventKeeper(MemoryKeeper):
    """While a conversation is running, the hidden events of the people in it stay as they are, like their memories"""
    LOG = log

    def __init__(self, get_context: Callable[[], EventContext]):
        super().__init__(get_context)
        self.__get_context = get_context

    def go_back(self, store: EventStore, day: int) -> None:
        """An older save was loaded: later events are taken out of people's memories, until their day comes again"""
        self.forget_what_changed(store) # What was hidden by an even earlier change of the day
        with store.changing() as record:
            hidden = sum(1 for event in record.events if event.day > day and not event.is_waiting)
            log.info(f"An older save was loaded, so it is Day {day} again. {hidden} later event{'' if hidden == 1 else 's'} "
                     f"wait{'s' if hidden == 1 else ''} until {'its' if hidden == 1 else 'their'} day comes again")
            record.go_back_to(day, self.__get_context().now())
        self.sync(store)

    def forget_what_changed(self, store: EventStore) -> None:
        """After an older save was loaded: if somebody from a later event has had a conversation since then, the event is deleted, as the
        player does something different this time. So are later ones that share somebody with it"""
        with store.reading() as record:
            if not record.has_hidden():
                return
            people = self.__get_context().people_for(record, store)
            has_talked = [event.number for event in record.events if event.is_waiting and event.hidden_at and self._have_talked(store, people, event.people(), event.hidden_at)]
        if not has_talked:
            return
        with store.changing() as record:
            for number in has_talked:
                event = record.item(number)
                if event: # Otherwise, it was deleted with an earlier one
                    self.__delete(record, event, "Somebody from it has had a conversation since the older save was loaded.")

    @staticmethod
    def __delete(record: EventRecord, event: Event, reason: str) -> None:
        log.info(f"{event.title} doesn't come back: {reason}")
        for later in record.delete_with_later(event):
            log.info(f"{later.title} doesn't come back either, as it happened later and shares somebody with an event that is gone")

    def settle(self, store: EventStore) -> list[str]:
        """Brings back every event whose day has come, unless the world is different now. Then writes what is missing into people's memories.
        An event with somebody who is in a conversation waits until it is over: what they talk about can change it. So do later ones that
        share somebody with it, as they are deleted with it

        Returns:
            what happened, for the World tab
        """
        self.forget_what_changed(store)
        with store.reading() as record:
            is_any_due = record.current_day is not None and bool(record.due_again(record.current_day))
        notes: list[str] = []
        if is_any_due:
            with store.changing() as record:
                context = self.__get_context()
                people = context.people_for(record, store)
                have_to_wait: list[PersonRef] = []
                for event in record.due_again(record.current_day or 0):
                    if event not in record.events:
                        continue # Deleted with an earlier one
                    if context.who_is_in_conversation(people, event) or any(is_among(person, have_to_wait) for person in event.people()):
                        have_to_wait += event.people()
                    elif reason := self._why_not_again(store, event, people, quests_count=True):
                        self.__delete(record, event, reason)
                    else:
                        event.is_waiting, event.hidden_at = False, 0
                        event.version += 1
                        notes.append(f"{event.title} has happened again")
        self.sync(store)
        return notes

    def why_still_waiting(self, store: EventStore) -> list[str]:
        """What to say about each event whose day has come, but that has to wait for the end of a conversation"""
        context = self.__get_context()
        with store.reading() as record:
            due = record.due_again(record.current_day or 0)
            if not due:
                return []
            people = context.people_for(record, store)
        notes: list[str] = []
        for event in due:
            talking = context.who_is_in_conversation(people, event)
            notes.append(f"{event.title} happens again after the conversation" + (f" with {talking}" if talking else ""))
        return notes

    def text_in_file(self, store: EventStore, people: StoryPeople, event: Event, entry: MemoryEntry) -> str | None:
        """What this person remembers of an event now, as the player may have changed it in the Bio Editor. None if it is no longer there"""
        return self._text_in_file(store, people, (event.number,), entry)
