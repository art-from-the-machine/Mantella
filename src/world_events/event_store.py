"""The events of one playthrough: conversations/<playthrough>/world_events.json, and what an older save does to them.

When an older save is loaded, the later events stay in this file and only wait until their day comes again. Nothing here sends a request
or touches somebody's memories.
"""
from dataclasses import dataclass, field
from typing import Any, Iterator

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_events.event import Event
from src.world_stories.story import WRITTEN, MemoryEntry, PersonRef, is_among
from src.world_stories.story_mark import EVENT_MARK_RE
from src.world_stories.story_store import WorldRecord, WorldStore

log = get_topic_logger(LogTopic.WORLD_EVENTS)

FILE_NAME = "world_events.json"


@dataclass
class EventRemoval:
    """An entry that has to disappear from somebody's memories, because its event was deleted"""
    person: PersonRef
    folder: str
    event: int
    name_in_file: str = ""

    @property
    def key(self) -> tuple[int, ...]:
        return (self.event,)

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "EventRemoval":
        return EventRemoval(PersonRef.from_dict(data["person"]), str(data.get("folder", "")), int(data["event"]), str(data.get("name_in_file", "")))


@dataclass
class EventRecord(WorldRecord):
    """Everything World Events knows about one playthrough"""
    new_events_day: int | None = None # For Most New Events per Day: the day the next number counts for
    new_events: int = 0
    events: list[Event] = field(default_factory=list)

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "EventRecord":
        record = EventRecord()
        record._read(data, "new_events_day", "new_events")
        record.removals = [EventRemoval.from_dict(removal) for removal in data.get("removals", [])]
        record.events = [Event.from_dict(event) for event in data.get("events", [])]
        return record

    def item(self, number: int) -> Event | None:
        return next((event for event in self.events if event.number == number), None)

    def happenings(self) -> Iterator[tuple[tuple[int, ...], Event]]:
        for event in self.events:
            yield (event.number,), event

    def with_a_place(self, today: int) -> list[Event]:
        """The events whose places are not free yet"""
        return [event for event in self.events if event.takes_a_place(today)]

    def due_again(self, today: int) -> list[Event]:
        """The events an older save has hidden, and whose day has come again, the earliest first"""
        return sorted((event for event in self.events if event.is_waiting and event.day <= today), key=lambda event: (event.day, event.number))

    # --- Changes ---

    def go_back_to(self, day: int, now: int) -> None:
        """An older save was loaded: every later event waits until its day comes again"""
        self._begin_day_again(day)
        if self.new_events_day is not None and self.new_events_day > day:
            self.new_events_day, self.new_events = None, 0
        for event in self.events:
            if event.day > day and not event.is_waiting:
                event.is_waiting, event.hidden_at = True, now
            event.version += 1

    def delete(self, item: Event) -> None:
        for entry in item.memories:
            self.forget_entry(item, entry)
        self.events.remove(item)
        log.debug(f"Deleted {item.title}: {item.what_happens}")

    def delete_with_later(self, event: Event) -> list[Event]:
        """Deletes an event that doesn't come back, and every later one that waits and shares somebody with it, as it may build on what no
        longer happens. The same goes for those that may build on these. Returns the later ones"""
        deleted, gone = [event], [event]
        self.delete(event)
        while gone:
            earlier = gone.pop(0)
            for later in [other for other in self.events if other.is_waiting and other.day > earlier.day and any(is_among(person, earlier.people()) for person in other.people())]:
                self.delete(later)
                deleted.append(later)
                gone.append(later)
        return deleted[1:]

    def forget_entry(self, event: Event, entry: MemoryEntry) -> None:
        """An entry has to disappear from the memory file, if it is there"""
        if entry.state == WRITTEN:
            self.removals.append(EventRemoval(entry.person, entry.folder, event.number, entry.name_in_file))


class EventStore(WorldStore[EventRecord]):
    """world_events.json"""
    FILE_NAME = FILE_NAME
    RECORD = EventRecord
    MARK = EVENT_MARK_RE
    KIND = "events"
    LOG = log
