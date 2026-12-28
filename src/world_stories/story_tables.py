"""Reads the lists World Stories comes with (drives, results of a step, tags of each hold, ...) and the player's changes to them.

A list can be in three places: Mantella's own folder, a mod's folder, and the player's personal folder. The player's file only holds
what they changed, so an update of Mantella can add lines and improve the texts they left alone.
"""
import csv
import io
import os
import tempfile
import threading
from dataclasses import dataclass
from src import utils
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

log = get_topic_logger(LogTopic.WORLD_STORIES)

HOLD_TAGS = "hold_tags.csv"
DRIVES = "story_drives.csv"
RESULTS = "step_results.csv"
UNDER_EIGHTEEN = "under_eighteen.csv"
HIDDEN_AT_START = "hidden_at_start.csv"

Row = dict[str, str]


@dataclass(frozen=True)
class TableFolders:
    """Where the lists are. shipped: with Mantella, then with mods. personal: the player's own"""
    shipped: tuple[str, ...]
    personal: str

    @staticmethod
    def from_config(config) -> "TableFolders":
        own = os.path.join(utils.resolve_path(), "data", "Skyrim", "world_stories")
        shipped = [own]
        mod_path_base = getattr(config, "mod_path_base", "")
        if isinstance(mod_path_base, str) and mod_path_base:
            from_mods = os.path.join(mod_path_base, "SKSE", "Plugins", "MantellaSoftware", "data", "Skyrim", "world_stories")
            if os.path.normcase(os.path.abspath(from_mods)) != os.path.normcase(os.path.abspath(own)):
                shipped.append(from_mods)
        return TableFolders(tuple(shipped), os.path.join(config.save_folder, "data", "Skyrim", "world_stories"))


class StoryTables:
    __write_lock = threading.Lock()

    def __init__(self, folders: TableFolders):
        self.__folders = folders

    @property
    def folders(self) -> TableFolders:
        return self.__folders

    def shipped(self, file_name: str) -> list[Row]:
        """The lines that come with Mantella, then those of mods"""
        return [row for folder in self.__folders.shipped for row in self.__read(os.path.join(folder, file_name))]

    def personal(self, file_name: str) -> list[Row]:
        return self.__read(os.path.join(self.__folders.personal, file_name))

    def save_personal(self, file_name: str, columns: list[str], rows: list[Row]) -> None:
        """Writes a new file first, then swaps it in, so a crash never leaves half a file"""
        text = io.StringIO(newline="")
        writer = csv.DictWriter(text, columns, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        with StoryTables.__write_lock:
            os.makedirs(self.__folders.personal, exist_ok=True)
            handle, temp_path = tempfile.mkstemp(dir=self.__folders.personal, prefix=file_name, suffix=".tmp")
            try:
                with os.fdopen(handle, "w", encoding="utf-8", newline="") as f:
                    f.write(text.getvalue())
                os.replace(temp_path, os.path.join(self.__folders.personal, file_name))
            except Exception:
                os.remove(temp_path)
                raise

    @staticmethod
    def __read(path: str) -> list[Row]:
        if not os.path.exists(path):
            return []
        try:
            return [{str(column).strip().lower(): (value or "").strip() for column, value in row.items() if column and not isinstance(value, list)}
                    for row in csv.DictReader(io.StringIO(StoryTables.__text_of(path), newline=""))]
        except Exception as e:
            log.error(f"Could not read {path}, so it is left out. Error: {e}")
            return []

    @staticmethod
    def __text_of(path: str) -> str:
        """UTF-8, as Mantella saves it, or whatever a spreadsheet program made of it"""
        with open(path, "rb") as f:
            data = f.read()
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return data.decode(utils.get_file_encoding(path) or "utf-8", errors="replace")
