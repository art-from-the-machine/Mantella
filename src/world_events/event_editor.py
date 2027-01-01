"""Changing an event by hand on the World tab. No request is needed for it, and nobody checks the texts"""

from src.world_events.event import Event
from src.world_events.event_store import EventRecord
from src.world_events.world_events import WorldEvents
from src.world_stories.editable_list import ChangeRefused
from src.world_stories.story import GONE, WRITTEN, MemoryEntry, PersonRef
from src.world_stories.story_people import Problem

TEXT_FIELDS = ("just_happened", "goal", "reason", "loses_if_fails", "obstacle", "why_no_easy_way_out", "what_happens")
OTHER_FIELDS = ("wants", "part_in_story")


class EventEditor:
    def __init__(self, world_events: WorldEvents):
        self.__world_events = world_events

    # --- Reading ---

    def events(self, world_id: str) -> list[Event]:
        """Copies of all events, the newest first"""
        if not self.__world_events.has_file(world_id):
            return []
        with self.__world_events.store(world_id).reading() as record:
            return [Event.from_dict(event.to_dict()) for event in sorted(record.events, key=lambda event: (event.day, event.number), reverse=True)]

    def last_message(self, world_id: str) -> str:
        if not self.__world_events.has_file(world_id):
            return ""
        with self.__world_events.store(world_id).reading() as record:
            return record.last_message

    def today(self, world_id: str) -> int | None:
        """The day in the game. None if the game has not said it yet"""
        if not self.__world_events.has_file(world_id):
            return None
        with self.__world_events.store(world_id).reading() as record:
            return record.current_day

    def event(self, world_id: str, number: int) -> Event | None:
        """A copy of an event. What people remember is read from their memories, as the player may have changed it in the Bio Editor"""
        event = next((event for event in self.events(world_id) if event.number == number), None)
        if event is None:
            return None
        world_events = self.__world_events
        store = world_events.store(world_id)
        people = world_events.context.people(store)
        for entry in event.memories:
            text = world_events.keeper.text_in_file(store, people, event, entry)
            if text is None:
                entry.state = GONE
            else:
                entry.text = text
        return event

    # --- Changing ---

    @staticmethod
    def __cleaned(text: str) -> str:
        cleaned = (text or "").strip()
        if not cleaned:
            raise ChangeRefused("This text can't be empty.")
        return cleaned

    @staticmethod
    def __entry(event: Event, person: PersonRef) -> MemoryEntry:
        entry = event.entry_of(person)
        if entry is None:
            raise ChangeRefused(f"{person.name} is no longer part of this event.")
        return entry

    def change_title(self, world_id: str, number: int, text: str) -> None:
        title = " ".join(self.__cleaned(text).split())
        self.__world_events.change(world_id, number, lambda _, event: setattr(event, "title", title))

    def change_text(self, world_id: str, number: int, field: str, text: str) -> None:
        if field not in TEXT_FIELDS:
            raise ValueError(field)
        cleaned = self.__cleaned(text)
        self.__world_events.change(world_id, number, lambda _, event: setattr(event, field, cleaned))

    def change_other(self, world_id: str, number: int, person: PersonRef, field: str, text: str) -> None:
        """What one of the others wants, or their part in the event"""
        if field not in OTHER_FIELDS:
            raise ValueError(field)
        cleaned = self.__cleaned(text)

        def make_change(_: EventRecord, event: Event) -> None:
            other = next((other for other in event.others if other.person.is_same(person)), None)
            if other is None:
                raise ChangeRefused(f"{person.name} is no longer part of this event.")
            setattr(other, field, cleaned)
        self.__world_events.change(world_id, number, make_change)

    def change_memory(self, world_id: str, number: int, person: PersonRef, text: str) -> str:
        """Returns a remark for the player if the change doesn't reach this person any more, or only after the conversation"""
        cleaned = self.__cleaned(text)

        def make_change(_: EventRecord, event: Event) -> None:
            entry = self.__entry(event, person)
            entry.text, entry.is_changed = cleaned, entry.state == WRITTEN
        self.__world_events.change(world_id, number, make_change)
        with self.__world_events.store(world_id).reading() as record:
            event = record.item(number)
            entry = event.entry_of(person) if event else None
            if entry and entry.state == GONE:
                return f"The memories of {person.name} have been shortened since then, so this change does not reach them any more."
            if entry and entry.is_changed:
                return f"{person.name} remembers the new text as soon as the conversation is over."
        return ""

    def add_person(self, world_id: str, number: int, name: str, text: str) -> str:
        """Adds somebody to an event, with what they remember of it. Returns their full name"""
        cleaned = self.__cleaned(text)
        context = self.__world_events.context
        store = self.__world_events.store(world_id)
        event = next((event for event in self.events(world_id) if event.number == number), None)
        if event is None:
            raise ChangeRefused("This event no longer exists.")
        with store.reading() as record:
            people = context.people_for(record, store, day=event.day)
        found = people.find_by_name(name, [])
        if isinstance(found, Problem):
            raise ChangeRefused(found.for_player((name or "").strip() or "This name"))
        if problem := people.problem_with(found, except_story=number):
            raise ChangeRefused(people.explain(found, problem, except_story=number))
        outcomes = context.outcomes_of(found, context.quest_outcomes(store))

        def make_change(_: EventRecord, event: Event) -> None:
            if event.entry_of(found.person):
                raise ChangeRefused(f"{found.name} is already part of this event. Change the text of what they remember instead.")
            event.memories.append(MemoryEntry(found.person, cleaned))
            event.quest_outcomes[found.key] = outcomes
        self.__world_events.change(world_id, number, make_change)
        return found.name

    def remove_person(self, world_id: str, number: int, person: PersonRef) -> None:
        """This person remembers nothing of the event any more"""
        def make_change(record: EventRecord, event: Event) -> None:
            entry = self.__entry(event, person)
            record.forget_entry(event, entry)
            event.memories.remove(entry)
            event.quest_outcomes.pop(entry.person.key, None)
        self.__world_events.change(world_id, number, make_change)
