"""The entries of stories in people's memory files: adding, reading, changing and removing them.

An entry is a block of its own in the summary file, like every summary, with a line that says which story and which step it comes from:

    ts=1766700000
    [Day 44]
    [Story 7, Step 2]
    - Brenuin got drunk at the Bannered Mare, and told Hulda that ...

Everything else in the file always stays exactly as it is.
"""
import os
import re
import tempfile
import time
from dataclasses import dataclass
from typing import Any

from src.remember.npc_folder import NpcFolder
from src.world_stories.story_mark import is_mark, mark_line

_TS_RE = re.compile(r"^ts=(\d+)$")
_DAY_RE = re.compile(r"^\[Day \d+(?:, [^\]]+)?\]$")
_FILE_RE = re.compile(r"_summary_(\d+)\.txt$", re.IGNORECASE)


@dataclass
class _Block:
    """One memory in a file: its lines, up to the next empty line or the next real time"""
    start: int # The first line
    end: int # The line after the last empty line that follows it
    lines: list[str]

    @property
    def saved_at(self) -> int | None:
        match = _TS_RE.match(self.lines[0])
        return int(match.group(1)) if match else None

    @property
    def mark(self) -> str | None:
        """The line that says where it comes from. None for a memory of a conversation"""
        return next((line for line in self.lines if is_mark(line)), None)

    def is_text(self, line: str) -> bool:
        return not (_TS_RE.match(line) or _DAY_RE.match(line) or is_mark(line))

    @property
    def text(self) -> str:
        text = "\n".join(line for line in self.lines if self.is_text(line)).strip()
        return text[1:].strip() if text.startswith("-") else text


class MarkedFile:
    """One summary file. Line ends stay as they are. An entry is found by its mark, the line that says where it comes from. The subclasses know
    what the marks look like"""

    def __init__(self, path: str):
        self.path = path
        self.__lines: list[str] = []
        if os.path.exists(path):
            with open(path, encoding="utf-8", newline="") as f:
                self.__lines = f.read().splitlines(keepends=True)
        self.__line_end = "\r\n" if any(line.endswith("\r\n") for line in self.__lines) or (not self.__lines and os.name == "nt") else "\n"

    def __blocks(self) -> list[_Block]:
        blocks: list[_Block] = []
        is_open = False
        for number, line in enumerate(self.__lines):
            text = line.strip()
            if not text:
                is_open = False
            elif not is_open or _TS_RE.match(text):
                blocks.append(_Block(number, number + 1, [text]))
                is_open = True
            else:
                blocks[-1].lines.append(text)
            if blocks:
                blocks[-1].end = number + 1
        return blocks

    def __find(self, mark: str) -> _Block | None:
        return next((block for block in self.__blocks() if block.mark == mark), None)

    def _has(self, mark: str) -> bool:
        return self.__find(mark) is not None

    def _text_of(self, mark: str) -> str | None:
        block = self.__find(mark)
        return block.text if block else None

    def _add(self, mark: str, day: int, saved_at: int, text: str) -> None:
        """Adds an entry where it belongs by its real time. Does nothing if it is there already"""
        if self._has(mark):
            return
        entry = self.__line_end.join([f"ts={saved_at}", f"[Day {day}]", mark, f"- {self.__one_line(text)}", "", ""])
        position = next((block.start for block in self.__blocks() if block.saved_at is not None and block.saved_at > saved_at), len(self.__lines))
        before = "".join(self.__lines[:position])
        if before and not before.endswith(("\n\n", "\r\n\r\n")): # An older file may not end with an empty line
            before += self.__line_end if before.endswith("\n") else self.__line_end * 2
        self.__save(before + entry + "".join(self.__lines[position:]))

    def _remove(self, mark: str) -> str | None:
        """Removes an entry and returns its text, which the player may have changed. None if it isn't there"""
        block = self.__find(mark)
        if not block:
            return None
        self.__save("".join(self.__lines[:block.start] + self.__lines[block.end:]))
        return block.text

    def _change(self, mark: str, text: str) -> bool:
        """Changes the text of an entry. False if it isn't there"""
        block = self.__find(mark)
        if not block:
            return False
        lines = self.__lines[block.start:block.end]
        is_replaced = False
        kept: list[str] = []
        for line in lines:
            if not line.strip() or not block.is_text(line.strip()):
                kept.append(line)
            elif not is_replaced:
                kept.append(f"- {self.__one_line(text)}{self.__line_end}")
                is_replaced = True
        if not is_replaced: # The player had deleted the text below the mark
            kept.insert(len(block.lines), f"- {self.__one_line(text)}{self.__line_end}")
        self.__save("".join(self.__lines[:block.start] + kept + self.__lines[block.end:]))
        return True

    def newest_conversation(self) -> int:
        """The real time of the newest memory that comes from a conversation. 0 if there is none"""
        return max((block.saved_at or 0 for block in self.__blocks() if not block.mark), default=0)

    @staticmethod
    def __one_line(text: str) -> str:
        """An empty line would end the entry"""
        return re.sub(r"\s+", " ", text).strip().lstrip("-").strip()

    def __save(self, text: str) -> None:
        """Writes a new file first, then swaps it in, so somebody who reads it in between never gets half of it"""
        folder = os.path.dirname(self.path)
        os.makedirs(folder, exist_ok=True)
        handle, temp_path = tempfile.mkstemp(dir=folder, prefix=os.path.basename(self.path), suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            for attempt in range(5):
                try:
                    os.replace(temp_path, self.path)
                    break
                except PermissionError: # Windows refuses it while somebody else has the file open
                    if attempt == 4:
                        raise
                    time.sleep(0.05)
        except Exception:
            os.remove(temp_path)
            raise
        self.__lines = text.splitlines(keepends=True)


class MemoryFile(MarkedFile):
    """One summary file, with the entries of stories. The numbers of an entry are those of its story and its step, and of the waiting after that step"""

    def has(self, *numbers: int) -> bool:
        return self._has(mark_line(*numbers))

    def text_of(self, *numbers: int) -> str | None:
        return self._text_of(mark_line(*numbers))

    def add(self, *numbers: int, day: int, saved_at: int, text: str) -> None:
        self._add(mark_line(*numbers), day, saved_at, text)

    def remove(self, *numbers: int) -> str | None:
        return self._remove(mark_line(*numbers))

    def change(self, *numbers: int, text: str) -> bool:
        return self._change(mark_line(*numbers), text)


class StoryMemories:
    """Finds the memory file of a person"""
    FILE: type[MarkedFile] = MemoryFile

    def __init__(self, conversation_folder_path: str):
        self.__conversation_folder_path = conversation_folder_path

    def file_of(self, world_id: str, name: str, ref_id: str, folder: str = "", name_in_file: str = "") -> Any:
        """The newest summary file of a person.

        Args:
            name: the name the person has in the game
            ref_id: '' if it isn't known
            folder, name_in_file: the folder an entry was written into, if there was one, and the name the person had in the game then. They count
                as long as the folder exists
        """
        path = os.path.join(self.__conversation_folder_path, world_id, folder) if folder else ""
        if not path or not os.path.isdir(path):
            path = NpcFolder(self.__conversation_folder_path).path(world_id, name, ref_id)
        else:
            name = name_in_file or name
        numbers = [int(match.group(1)) for file in (os.listdir(path) if os.path.isdir(path) else []) if (match := _FILE_RE.search(file))]
        return self.FILE(f"{path}/{NpcFolder.base_name(name)}_summary_{max(numbers, default=1)}.txt".replace(os.sep, "/"))

    @staticmethod
    def folder_name(file: MarkedFile) -> str:
        return os.path.basename(os.path.dirname(file.path))
