"""The stories of one playthrough: conversations/<playthrough>/world_stories.json, and what an older save does to them. World Events keeps
its events in the same way, so what both need is in WorldRecord and WorldStore.

Whether a step has happened follows from its day and the current day. When an older save is loaded, the later steps stay in this file
and only wait until their day comes again. Nothing here sends a request or touches somebody's memories.
"""
import json
import os
import re
import shutil
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Generic, Iterator, TypeVar

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.quest_tags.history import write_json
from src.world_stories.names_in_game import NamesInGame
from src.world_stories.story import WRITTEN, MemoryEntry, PersonRef, Story, StoryStep, is_among
from src.world_stories.story_mark import MARK_RE
from src.world_stories.story_people import Answer

log = get_topic_logger(LogTopic.WORLD_STORIES)

FILE_NAME = "world_stories.json"
R = TypeVar("R", bound="WorldRecord")


@dataclass
class Removal:
    """An entry that has to disappear from somebody's memories, because its step was deleted"""
    person: PersonRef
    folder: str
    story: int
    step: int
    name_in_file: str = ""

    @property
    def key(self) -> tuple[int, int]:
        return self.story, self.step

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Removal":
        return Removal(PersonRef.from_dict(data["person"]), str(data.get("folder", "")), int(data["story"]), int(data["step"]), str(data.get("name_in_file", "")))


@dataclass
class WorldRecord:
    """What World Stories and World Events both know about one playthrough. Each of them has its own"""
    player_name: str = ""
    current_day: int | None = None # The last day Mantella heard of
    hold: str = "" # Where the player was last, as the tag of the hold
    last_checked_day: int | None = None # The last day whose check has finished
    last_check_hold: str = ""
    times_gone_back: int = 0 # How often an older save was loaded. An answer that was asked for before that is thrown away
    next_number: int = 1
    last_message: str = "" # What happened in the last check, for the World tab
    drives_used: list[str] = field(default_factory=list) # The drives of everything that has begun, the newest last, also of what was deleted
    answers: dict[str, Answer] = field(default_factory=dict)
    names: NamesInGame = field(default_factory=NamesInGame)
    removals: list[Any] = field(default_factory=list) # Entries that have to disappear: person, folder, name_in_file and key of each

    def _read(self, data: dict[str, Any], *more_numbers: str) -> None:
        for name in ("player_name", "current_day", "hold", "last_checked_day", "last_check_hold", "times_gone_back", "next_number", "last_message", *more_numbers):
            if name in data:
                setattr(self, name, data[name])
        self.drives_used = [str(drive) for drive in data.get("drives_used", [])]
        self.answers = {key: Answer.from_dict(answer) for key, answer in data.get("answers", {}).items()}
        self.names = NamesInGame.from_dict(data.get("names", {}))

    def item(self, number: int) -> Any:
        """The story or event with this number. None if there is none"""
        raise NotImplementedError

    def delete(self, item: Any) -> None:
        """Takes a story or an event out of the record. What people remember of it disappears with the next sync"""
        raise NotImplementedError

    def happenings(self) -> "Iterator[tuple[tuple[int, ...], Any]]":
        """Everything people can remember, with what its entries are called in the memory files. Each has a day, is_waiting, hidden_at and memories"""
        raise NotImplementedError

    def has_hidden(self) -> bool:
        """Whether an older save has hidden something whose day hasn't come again yet"""
        return any(happening.hidden_at for _, happening in self.happenings())

    def _begin_day_again(self, day: int) -> None:
        self.current_day = day
        self.last_checked_day = day # Loading a save sends no requests
        self.times_gone_back += 1
        self.answers = {key: answer for key, answer in self.answers.items() if answer.day <= day} # Who has died since then is alive again


@dataclass
class Record(WorldRecord):
    """Everything World Stories knows about one playthrough"""
    new_stories_day: int | None = None # For Most New Stories per Day: the day the next number counts for
    new_stories: int = 0
    can_people_come: bool | None = None # Whether the add-on in the game can let somebody from a story come to the player. None until the game has said so
    stories: list[Story] = field(default_factory=list)

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Record":
        record = Record()
        record._read(data, "new_stories_day", "new_stories", "can_people_come")
        record.removals = [Removal.from_dict(removal) for removal in data.get("removals", [])]
        record.stories = [Story.from_dict(story) for story in data.get("stories", [])]
        return record

    def item(self, number: int) -> Story | None:
        return self.story(number)

    def happenings(self) -> Iterator[tuple[tuple[int, ...], StoryStep]]:
        """Every step, with the numbers of its story and its own"""
        for story in self.stories:
            for number, step in enumerate(story.steps, start=1):
                yield (story.number, number), step

    def story(self, number: int) -> Story | None:
        return next((story for story in self.stories if story.number == number), None)

    def running(self) -> list[Story]:
        """Those that are not over. One whose steps wait for their day counts as well"""
        return [story for story in self.stories if not story.is_over()]

    # --- Changes ---

    def go_back_to(self, day: int, now: int) -> None:
        """An older save was loaded: every later step waits until its day comes again"""
        self._begin_day_again(day)
        if self.new_stories_day is not None and self.new_stories_day > day:
            self.new_stories_day, self.new_stories = None, 0
        for story in self.stories:
            for step in story.steps:
                if step.day > day and not step.is_waiting:
                    step.is_waiting, step.hidden_at = True, now
                for wants in step.wants_to_talk:
                    if wants.talked_day is not None and wants.talked_day > day:
                        wants.talked_day = None # They have not talked yet in this save
            if story.cut_short_day is not None and story.cut_short_day > day:
                story.cut_short_day, story.cut_short_reason = None, "" # The main person is alive again
            story.version += 1

    def cut_steps(self, story: Story, keep: int) -> None:
        """Deletes every step after the first ones. Without any step left, the whole story is deleted"""
        if keep >= len(story.steps):
            return
        for number, step in enumerate(story.steps[keep:], start=keep + 1):
            for entry in step.memories:
                self.forget_entry(story, number, entry)
            log.debug(f"Deleted step {number} of {story.title}: {step.what_happens}")
        del story.steps[keep:]
        story.cut_short_day, story.cut_short_reason, story.ends_next = None, "", False
        story.version += 1
        if not story.steps:
            self.stories.remove(story)

    def forget_entry(self, story: Story, step_number: int, entry: MemoryEntry) -> None:
        """An entry has to disappear from the memory file, if it is there"""
        if entry.state == WRITTEN:
            self.removals.append(Removal(entry.person, entry.folder, story.number, step_number, entry.name_in_file))

    def delete(self, item: Story) -> None:
        self.delete_story(item)

    def delete_story(self, story: Story) -> None:
        self.cut_steps(story, 0)
        if story in self.stories: # It had no steps
            self.stories.remove(story)

    def later_stories_with(self, people: list[PersonRef], except_story: int) -> list[Story]:
        """Stories that begin after the current day, share somebody with these people, and weren't written ahead"""
        return [story for story in self.stories if story.number != except_story and story.steps and story.steps[0].is_waiting
                and not any(step.is_written_ahead for step in story.steps) and any(is_among(person, people) for person in story.people())]


class WorldStore(Generic[R]):
    """One file per playthrough, behind one lock, as the background thread, the game's messages and the settings page all use it"""
    FILE_NAME = ""
    RECORD: type[Any] = WorldRecord
    MARK = MARK_RE # What the entries in the memory files look like. The number comes first
    KIND = "" # For the log: what the file is about
    LOG = log

    def __init__(self, folder: str, on_change: Callable[[], None] | None = None):
        """
        Args:
            folder: the folder of the playthrough
            on_change: called after every change that was saved, from the thread that made it. It must be quick
        """
        self.__on_change = on_change
        self.__path = os.path.join(folder, self.FILE_NAME)
        self.__folder = folder
        self.__lock = threading.RLock()
        self.__record: R = self.__load()

    @property
    def path(self) -> str:
        return self.__path

    @property
    def world_id(self) -> str:
        return os.path.basename(os.path.normpath(self.__folder))

    @contextmanager
    def reading(self) -> Iterator[R]:
        with self.__lock:
            yield self.__record

    @contextmanager
    def changing(self) -> Iterator[R]:
        """Saves the changes at the end. If something goes wrong in between, or the file can't be written, nothing has changed"""
        with self.__lock:
            before = self.__record
            self.__record = self.RECORD.from_dict(asdict(before))
            try:
                yield self.__record
                self.__save()
            except BaseException:
                self.__record = before
                raise
        if self.__on_change:
            self.__on_change()

    def __save(self) -> None:
        data = asdict(self.__record)
        if os.path.exists(self.__path) or data != asdict(self.RECORD()):
            write_json(self.__path, data)

    def __load(self) -> R:
        if os.path.exists(self.__path):
            try:
                with open(self.__path, encoding="utf-8") as f:
                    return self.RECORD.from_dict(json.load(f))
            except Exception as e:
                copy = self.__path + ".broken"
                shutil.copyfile(self.__path, copy)
                self.LOG.error(f"Could not read {self.__path}, so the {self.KIND} of this playthrough begin anew. The unreadable file was kept as {copy}. Error: {e}")
        return self.RECORD(next_number=self.__highest_number_in_memories() + 1)

    def __highest_number_in_memories(self) -> int:
        """Without a readable file, memories can still have earlier entries. A new story or event must not have the number of one of them"""
        highest = 0
        mark_in_file = re.compile(self.MARK.pattern, re.MULTILINE)
        for folder, _, files in os.walk(self.__folder):
            for file in files:
                if file.endswith(".txt") and "_summary_" in file:
                    try:
                        with open(os.path.join(folder, file), encoding="utf-8", errors="replace") as f:
                            highest = max([highest, *(int(match.group(1)) for match in mark_in_file.finditer(f.read()))])
                    except OSError:
                        continue
        return highest


class StoryStore(WorldStore[Record]):
    """world_stories.json"""
    FILE_NAME = FILE_NAME
    RECORD = Record
    KIND = "stories"
