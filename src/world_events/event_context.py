"""What every part of World Events needs from the rest of Mantella. The game, the characters and their memories are reached in the same way
as in World Stories, but the settings, the drives and the events are its own.
"""
from dataclasses import dataclass
from typing import Any

from src.config.config_loader import ConfigLoader
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_events.event import EventOnDay
from src.world_events.event_store import EventRecord, EventStore
from src.world_stories.story_context import WorldBios, WorldContext
from src.world_stories.story_drives import StoryDrives
from src.world_stories.story_mark import event_mark_line, read_event_mark
from src.world_stories.story_memories import MarkedFile, StoryMemories
from src.world_stories.story_people import Problem, StoryPeople, split_names
from src.world_stories.story_tables import DRIVES

log = get_topic_logger(LogTopic.WORLD_EVENTS)

EVENT_DRIVES = "event_drives.csv" # What the player changed about the drives for events


@dataclass(frozen=True)
class EventSettings:
    """The settings of World Events on the World tab, within their limits"""
    is_enabled: bool
    events_at_once: int
    additional_in_new_hold: int
    most_new_per_day: int | None # None for no limit
    people_suggested: int
    shortest: int
    longest: int
    pause_minutes: int
    want: list[str]
    leave_out: list[str]

    @staticmethod
    def from_config(config: ConfigLoader) -> "EventSettings":
        shortest = max(0, config.world_events_days_shortest)
        return EventSettings(
            is_enabled=bool(config.world_events_enabled), events_at_once=max(0, config.world_events_at_once), additional_in_new_hold=max(0, config.world_events_additional),
            most_new_per_day=config.world_events_new_per_day if config.world_events_new_per_day > 0 else None, people_suggested=max(1, config.world_events_people),
            shortest=shortest, longest=max(shortest, config.world_events_days_longest), pause_minutes=max(0, config.world_events_pause_minutes),
            want=split_names(config.world_events_want), leave_out=split_names(config.world_events_leave_out))


class EventDrives(StoryDrives):
    """The same drives come with Mantella for stories and events. What the player changes about one list doesn't reach the other"""
    FILE_NAME = EVENT_DRIVES
    SHIPPED_FILE_NAME = DRIVES
    DRAWN_FOR = "event"
    LOG = log


class EventMemoryFile(MarkedFile):
    """One summary file, with the entries of events"""

    def has(self, event: int) -> bool:
        return self._has(event_mark_line(event))

    def text_of(self, event: int) -> str | None:
        return self._text_of(event_mark_line(event))

    def add(self, event: int, *, day: int, saved_at: int, text: str) -> None:
        self._add(event_mark_line(event), day, saved_at, text)

    def remove(self, event: int) -> str | None:
        return self._remove(event_mark_line(event))

    def change(self, event: int, *, text: str) -> bool:
        return self._change(event_mark_line(event), text)


class EventMemories(StoryMemories):
    FILE = EventMemoryFile


class EventContext(WorldContext):
    DRIVES = EventDrives
    MEMORIES = EventMemories

    @property
    def settings(self) -> EventSettings:
        return EventSettings.from_config(self.config)

    def _who_is_busy(self, record: EventRecord, day: int) -> dict[str, Any]:
        """Nobody is in two events on one day. Stories don't count, and nobody is more likely to be drawn because of an earlier event"""
        return {"stories": [EventOnDay(event, day) for event in record.events], "busy": Problem.IN_AN_EVENT, "left_out": Problem.LEFT_OUT_OF_EVENTS, "has_more_tickets": False}


class EventBios(WorldBios):
    """The bios for the requests of World Events"""

    def __init__(self, context: EventContext, store: EventStore, people: StoryPeople, replaced: int | None = None):
        """
        Args:
            replaced: the number of an event that is being written again, so nobody remembers it in the request
        """
        super().__init__(context, store, people)
        self.__replaced = replaced

    def _key_of(self, block: str) -> tuple[int, ...] | None:
        return next(((number,) for line in block.split("\n") if (number := read_event_mark(line)) is not None), None)

    def _mark_of(self, key: tuple[int, ...]) -> str:
        return event_mark_line(*key)

    def _is_replaced(self, key: tuple[int, ...]) -> bool:
        return self.__replaced is not None and key[0] == self.__replaced
