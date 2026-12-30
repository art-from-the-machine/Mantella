"""The small Skyrim of the World Stories tests, in which World Events is played. WorldWithBoth plays both features side by side"""
import re
import threading
from typing import Any, Sequence

from src.config.config_loader import ConfigLoader
from src.world_events.event import Event
from src.world_events.event_context import EventContext, EventDrives
from src.world_events.event_editor import EventEditor
from src.world_events.world_events import WorldEvents
from src.world_stories.daily_work import DailyWork, Job
from src.world_stories.story_editor import StoryEditor
from src.world_stories.story_tables import StoryTables
from src.world_stories.world_stories import WorldStories
from tests.world_stories.story_world import RIFTEN, WHITERUN, WORLD_ID, FakeJudge, FakeWriter, World, names_in, new_ones_wanted, section

ANNA, BJORN, CARLA = "Anna Longhair", "Bjorn Oakhand", "Carla Swift" # Everybody with the tag bannered_mare
KARI, LEIF = "Kari Hook", "Leif Barrel" # Everybody with the tag ragged_flagon, in another hold

WHITERUN_NAMES, RIFTEN_NAMES = {name for name, _ in WHITERUN}, {name for name, _ in RIFTEN}

EVENT_MARKS = re.compile(r"^\[Event (\d+)\]\r?$", re.MULTILINE)


class FakeEventWriter(FakeWriter):
    """The first two people it is told about take part, or everybody who was selected"""

    def good_answer(self, prompt: str) -> dict[str, Any]:
        number = len(self.prompts)
        drives, others = new_ones_wanted(prompt)
        return {"events": [{
            **drive, "just_happened": f"just happened {number}{letter}", "goal": f"goal {number}{letter}", "reason": f"reason {number}{letter}",
            "loses_if_fails": f"loses {number}{letter}", "obstacle": f"obstacle {number}{letter}", "why_no_easy_way_out": f"no way out {number}{letter}",
            "others": [{"name": name, "wants": f"wants {number}{letter}", "part_in_story": f"part {number}{letter}"} for name in others],
            "what_happens": f"happens {number}{letter}", "title": f"Event {number}{letter}"} for drive, letter in zip(drives, "abc")]}


class FakeEventJudge(FakeJudge):
    MAIN_PERSON = r"an event about (.+?), which begins and ends today"
    remembers = "remembers" # So a test can tell what comes from a story and what from an event

    def __init__(self) -> None:
        super().__init__()
        self.days = None # An event has no next step

    def good_answer(self, prompt: str) -> dict[str, Any]:
        answer = super().good_answer(prompt)
        for entry in answer["memories"]:
            entry["text"] = entry["text"].replace("remembers", self.remembers)
        return answer


def turn_on_events(config: ConfigLoader) -> None:
    config.world_events_enabled = True
    config.world_events_at_once = 1
    config.world_events_additional = 1
    config.world_events_new_per_day = 0
    config.world_events_days_shortest = 1
    config.world_events_days_longest = 1


def names_of(event: Any) -> set[str]:
    """Everybody in an event or a story"""
    return {person.name for person in event.people()}


def events_in(memories: str) -> list[int]:
    return [int(number) for number in EVENT_MARKS.findall(memories)]


class EventWorld(World):
    """Only World Events is turned on. What the parent calls stories is World Events here"""
    stories: Any
    editor: Any

    def __init__(self, folder: str, config: ConfigLoader, seed: int = 1):
        super().__init__(folder, config, seed)
        config.world_stories_enabled = False
        turn_on_events(config)
        self.writer, self.judge = FakeEventWriter(), FakeEventJudge()
        self.start_again()

    def make_context(self) -> Any:
        story_context = super().make_context()
        return EventContext(self.config, self.game, "English", story_context.rememberer, lambda: self.writer, lambda: self.judge, self.rng, lambda: self.time, self.folders)

    def start_again(self) -> None:
        self.stories = WorldEvents(self.make_context(), runs_in_background=False)
        self.editor = EventEditor(self.stories)

    @property
    def world_events(self) -> WorldEvents:
        return self.stories

    # --- What is there now ---

    @property
    def all(self) -> Any:
        """Copies of all events, the oldest first"""
        with self.store.reading() as record:
            return [Event.from_dict(event.to_dict()) for event in record.events]

    @property
    def event(self) -> Event:
        """The only event"""
        events = self.all
        assert len(events) == 1, [event.title for event in events]
        return events[0]

    @property
    def numbers(self) -> list[int]:
        return [event.number for event in self.all]

    def events_in_memory(self, name: str) -> list[int]:
        return events_in(self.memories(name))

    def entries_in_files(self) -> dict[str, Any]:
        """In whose file which entries are: name in the game -> number of each event"""
        found = {file.split("_summary_")[0]: events_in(text) for file, text in self.all_memories().items()}
        return {name: entries for name, entries in found.items() if entries}

    # --- The buttons ---

    def start(self, name: str = "", tag: str = "", others: Sequence[str] = (), idea: str = "") -> Job:
        return self.press(self.world_events.start_event(WORLD_ID, self.person(name) if name else None, tag, [self.person(other) for other in others], idea))

    def again(self, number: int = 1) -> Job:
        return self.press(self.world_events.write_event_again(WORLD_ID, number))

    def delete(self, number: int = 1) -> str:
        return self.world_events.delete_event(WORLD_ID, number)

    def only_buttons(self) -> None:
        """No event happens by itself"""
        self.config.world_events_at_once = self.config.world_events_additional = 0

    def with_event(self, name: str = ANNA, day: int = 10) -> Event:
        """An event on this day. No other one happens by itself"""
        self.only_buttons()
        self.day(day)
        before = set(self.numbers)
        job = self.start(name)
        assert not job.has_failed, job.message
        return next(event for event in self.all if event.number not in before)

    def with_events(self, *days_and_names: tuple[int, str]) -> list[Event]:
        return [self.with_event(name, day) for day, name in days_and_names]

    def drives(self) -> EventDrives:
        return EventDrives(StoryTables(self.folders))


class WorldWithBoth(World):
    """World Stories as always, and World Events next to it with two language models of its own. Both use the same lock, like in the game manager"""

    def __init__(self, folder: str, config: ConfigLoader, seed: int = 1):
        self.event_writer, self.event_judge = FakeEventWriter(), FakeEventJudge()
        self.event_judge.remembers = "remembers event"
        self.runs_in_background = False
        super().__init__(folder, config, seed)
        turn_on_events(config)
        config.world_events_additional = config.world_stories_additional = 0
        self.start_again()

    def make_event_context(self) -> EventContext:
        return EventContext(self.config, self.game, "English", lambda: self.rememberer, lambda: self.event_writer, lambda: self.event_judge, self.rng, lambda: self.time, self.folders)

    def start_again(self) -> None:
        turn = threading.RLock()
        self.stories = WorldStories(self.make_context(), self.runs_in_background, turn)
        self.editor = StoryEditor(self.stories)
        self.events = WorldEvents(self.make_event_context(), self.runs_in_background, turn)
        self.event_editor = EventEditor(self.events)

    def changed_characters(self) -> None:
        super().changed_characters()
        self.events.replace_context(self.make_event_context())

    @property
    def features(self) -> list[DailyWork]:
        return [self.stories, self.events]

    def work(self) -> None:
        """Twice, as something can happen during a request of the second one that brings work for the first"""
        super().work()
        super().work()

    @property
    def all_events(self) -> list[Event]:
        with self.events.store(WORLD_ID).reading() as record:
            return [Event.from_dict(event.to_dict()) for event in record.events]

    @property
    def event_message(self) -> str:
        with self.events.store(WORLD_ID).reading() as record:
            return record.last_message

    def events_in_memory(self, name: str) -> list[int]:
        return events_in(self.memories(name))

    @property
    def every_prompt(self) -> list[str]:
        return self.writer.prompts + self.judge.prompts + self.event_writer.prompts + self.event_judge.prompts

    def event_entries_in_files(self) -> dict[str, list[int]]:
        found = {file.split("_summary_")[0]: events_in(text) for file, text in self.all_memories().items()}
        return {name: entries for name, entries in found.items() if entries}

    def start_event(self, name: str = "", tag: str = "", others: Sequence[str] = (), idea: str = "") -> Job:
        return self.press(self.events.start_event(WORLD_ID, self.person(name) if name else None, tag, [self.person(other) for other in others], idea))

    def only_buttons(self) -> None:
        self.config.world_events_at_once = self.config.world_stories_at_once = 0


__all__ = ["ANNA", "BJORN", "CARLA", "KARI", "LEIF", "WHITERUN_NAMES", "RIFTEN_NAMES", "WORLD_ID", "EventWorld", "WorldWithBoth", "FakeEventWriter", "FakeEventJudge",
           "names_in", "section", "events_in", "names_of", "turn_on_events"]
