"""The stories of one playthrough: conversations/<playthrough>/world_stories.json, and what an older save does to them.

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
from typing import Any, Iterator

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.quest_tags.history import write_json
from src.world_stories.names_in_game import NamesInGame
from src.world_stories.story import WRITTEN, MemoryEntry, PersonRef, Story, is_among
from src.world_stories.story_mark import MARK_RE
from src.world_stories.story_people import Answer

log = get_topic_logger(LogTopic.WORLD_STORIES)

FILE_NAME = "world_stories.json"
_MARK_IN_FILE_RE = re.compile(MARK_RE.pattern, re.MULTILINE)


@dataclass
class Removal:
    """An entry that has to disappear from somebody's memories, because its step was deleted"""
    person: PersonRef
    folder: str
    story: int
    step: int
    name_in_file: str = ""

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Removal":
        return Removal(PersonRef.from_dict(data["person"]), str(data.get("folder", "")), int(data["story"]), int(data["step"]), str(data.get("name_in_file", "")))


@dataclass
class Record:
    """Everything World Stories knows about one playthrough"""
    player_name: str = ""
    current_day: int | None = None # The last day Mantella heard of
    hold: str = "" # Where the player was last, as the tag of the hold
    last_checked_day: int | None = None # The last day whose check has finished
    last_check_hold: str = ""
    times_gone_back: int = 0 # How often an older save was loaded. An answer that was asked for before that is thrown away
    next_number: int = 1
    new_stories_day: int | None = None # For Most New Stories per Day: the day the next number counts for
    new_stories: int = 0
    last_message: str = "" # What happened in the last check, for the World tab
    drives_used: list[str] = field(default_factory=list) # The drives of all stories in the order they began, also of deleted ones
    answers: dict[str, Answer] = field(default_factory=dict)
    names: NamesInGame = field(default_factory=NamesInGame)
    removals: list[Removal] = field(default_factory=list)
    stories: list[Story] = field(default_factory=list)

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Record":
        record = Record()
        for name in ("player_name", "current_day", "hold", "last_checked_day", "last_check_hold", "times_gone_back", "next_number", "new_stories_day", "new_stories",
                     "last_message"):
            if name in data:
                setattr(record, name, data[name])
        record.drives_used = [str(drive) for drive in data.get("drives_used", [])]
        record.answers = {key: Answer.from_dict(answer) for key, answer in data.get("answers", {}).items()}
        record.names = NamesInGame.from_dict(data.get("names", {}))
        record.removals = [Removal.from_dict(removal) for removal in data.get("removals", [])]
        record.stories = [Story.from_dict(story) for story in data.get("stories", [])]
        return record

    def story(self, number: int) -> Story | None:
        return next((story for story in self.stories if story.number == number), None)

    def running(self) -> list[Story]:
        """Those that are not over. One whose steps wait for their day counts as well"""
        return [story for story in self.stories if not story.is_over()]

    # --- Changes ---

    def go_back_to(self, day: int, now: int) -> None:
        """An older save was loaded: every later step waits until its day comes again"""
        self.current_day = day
        self.last_checked_day = day # Loading a save sends no requests
        self.times_gone_back += 1
        self.answers = {key: answer for key, answer in self.answers.items() if answer.day <= day} # Who has died since then is alive again
        if self.new_stories_day is not None and self.new_stories_day > day:
            self.new_stories_day, self.new_stories = None, 0
        for story in self.stories:
            for step in story.steps:
                if step.day > day and not step.is_waiting:
                    step.is_waiting, step.hidden_at = True, now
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

    def delete_story(self, story: Story) -> None:
        self.cut_steps(story, 0)
        if story in self.stories: # It had no steps
            self.stories.remove(story)

    def later_stories_with(self, people: list[PersonRef], except_story: int) -> list[Story]:
        """Stories that begin after the current day, share somebody with these people, and weren't written ahead"""
        return [story for story in self.stories if story.number != except_story and story.steps and story.steps[0].is_waiting
                and not any(step.is_written_ahead for step in story.steps) and any(is_among(person, people) for person in story.people())]


class StoryStore:
    """One file per playthrough, behind one lock, as the background thread, the game's messages and the settings page all use it"""

    def __init__(self, folder: str):
        """
        Args:
            folder: the folder of the playthrough
        """
        self.__path = os.path.join(folder, FILE_NAME)
        self.__folder = folder
        self.__lock = threading.RLock()
        self.__record = self.__load()

    @property
    def path(self) -> str:
        return self.__path

    @property
    def world_id(self) -> str:
        return os.path.basename(os.path.normpath(self.__folder))

    @contextmanager
    def reading(self) -> Iterator[Record]:
        with self.__lock:
            yield self.__record

    @contextmanager
    def changing(self) -> Iterator[Record]:
        """Saves the changes at the end. If something goes wrong in between, or the file can't be written, nothing has changed"""
        with self.__lock:
            before = self.__record
            self.__record = Record.from_dict(asdict(before))
            try:
                yield self.__record
                self.__save()
            except BaseException:
                self.__record = before
                raise

    def __save(self) -> None:
        data = asdict(self.__record)
        if os.path.exists(self.__path) or data != asdict(Record()):
            write_json(self.__path, data)

    def __load(self) -> Record:
        if os.path.exists(self.__path):
            try:
                with open(self.__path, encoding="utf-8") as f:
                    return Record.from_dict(json.load(f))
            except Exception as e:
                copy = self.__path + ".broken"
                shutil.copyfile(self.__path, copy)
                log.error(f"Could not read {self.__path}, so the stories of this playthrough begin anew. The unreadable file was kept as {copy}. Error: {e}")
        return Record(next_number=self.__highest_story_in_memories() + 1)

    def __highest_story_in_memories(self) -> int:
        """Without a readable file, memories can still have entries from earlier stories. A new story must not have the number of one of them"""
        highest = 0
        for folder, _, files in os.walk(self.__folder):
            for file in files:
                if file.endswith(".txt") and "_summary_" in file:
                    try:
                        with open(os.path.join(folder, file), encoding="utf-8", errors="replace") as f:
                            highest = max([highest, *(int(number) for number, _ in _MARK_IN_FILE_RE.findall(f.read()))])
                    except OSError:
                        continue
        return highest


