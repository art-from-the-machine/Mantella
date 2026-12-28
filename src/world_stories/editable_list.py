"""A list that comes with Mantella and that the player can change on the World tab: the drives, and the results of a step.

Only what the player changed is saved: a line with a known identifier turns it off or replaces a text, and a line with a new one is
the player's own. A field they left alone stays empty in their file, so an update of Mantella can still change it.
"""
import re
import threading
from dataclasses import dataclass, replace
from typing import Any, Generic, TypeVar

from src.world_stories.story_tables import Row, StoryTables


class ChangeRefused(ValueError):
    """A change the page doesn't allow. The text says why, for the player"""


@dataclass(frozen=True)
class ListItem:
    id: str
    name: str
    sentence: str
    is_used: bool = True
    is_own: bool = False # Added by the player


T = TypeVar("T", bound=ListItem)


class EditableList(Generic[T]):
    """Reads the file again each time, so a file changed by hand counts from the next story on. Subclasses say what one line is,
    and which changes would leave too little"""
    KIND = "entry" # For the texts the player sees
    FILE_NAME = "" # The player's own file
    SHIPPED_FILE_NAME = "" # The file that comes with Mantella, if it has another name
    TEXT_FIELDS: tuple[str, ...] = ("name", "sentence") # The fields the player can change, with the names of the columns

    def __init__(self, tables: StoryTables):
        self.__tables = tables
        self.__lock = threading.Lock()

    # --- For subclasses ---

    def _make(self, row: Row, is_own: bool) -> T:
        raise NotImplementedError

    def _check_enough_left(self, items: list[T]) -> None:
        """Raises ChangeRefused if the change would leave too little to draw from"""
        raise NotImplementedError

    # --- Reading ---

    def items(self) -> list[T]:
        """Those that come with Mantella in their order, then those of the player"""
        return self.__combine(self.__shipped_rows(), self.__personal_rows())

    def used(self) -> list[T]:
        return [item for item in self.items() if item.is_used]

    def shipped_items(self) -> list[T]:
        """As they come with Mantella, whatever the player changed"""
        return self.__combine(self.__shipped_rows(), {})

    def has_own_text(self, item_id: str) -> bool:
        """Whether the player changed something about one that comes with Mantella, so Default has something to bring back"""
        row = self.__personal_rows().get(item_id, {})
        return item_id in self.__shipped_rows() and any(row.get(column) for column in self.TEXT_FIELDS)

    # --- Changing ---

    def set_used(self, item_id: str, is_used: bool) -> None:
        self.__change(item_id, {"use": "yes" if is_used else "no"})

    def change(self, item_id: str, **values: Any) -> None:
        """Changes texts of one of them. An empty name or sentence is refused"""
        cleaned = {column: re.sub(r"\s+", " ", str(value)).strip() for column, value in values.items()}
        for column in ("name", "sentence"):
            if column in cleaned and not cleaned[column]:
                raise ChangeRefused(f"A {self.KIND} needs a name and a sentence.")
        if "name" in cleaned:
            self.__check_name(cleaned["name"], item_id)
        self.__change(item_id, cleaned)

    def restore_default(self, item_id: str) -> None:
        """Brings back the texts of one that comes with Mantella. Whether it is ticked stays as it is"""
        shipped = self.__shipped_rows().get(item_id)
        if not shipped:
            raise ChangeRefused(f"This {self.KIND} is your own, so there is no original text.")
        self.__check_name(shipped["name"], item_id)
        self.__change(item_id, {column: "" for column in self.TEXT_FIELDS})

    def add(self, name: str, sentence: str, **values: Any) -> T:
        row = {column: re.sub(r"\s+", " ", str(value)).strip() for column, value in {"name": name, "sentence": sentence, **values}.items()}
        if not row["name"] or not row["sentence"]:
            raise ChangeRefused(f"A {self.KIND} needs a name and a sentence.")
        self.__check_name(row["name"], None)
        with self.__lock:
            personal = self.__personal_rows()
            row.update(id=self.__new_id(row["name"], set(personal) | set(self.__shipped_rows())), use="yes")
            personal[row["id"]] = row
            self.__save(personal)
        return next(item for item in self.items() if item.id == row["id"])

    def delete(self, item_id: str) -> None:
        if item_id in self.__shipped_rows():
            raise ChangeRefused(f"This {self.KIND} comes with Mantella. Untick it instead.")
        with self.__lock:
            personal = self.__personal_rows()
            personal.pop(item_id, None)
            self._check_enough_left(self.__combine(self.__shipped_rows(), personal))
            self.__save(personal)

    # --- Inside ---

    def __change(self, item_id: str, values: Row) -> None:
        with self.__lock:
            shipped, personal = self.__shipped_rows(), self.__personal_rows()
            if item_id not in shipped and item_id not in personal:
                raise ChangeRefused(f"This {self.KIND} no longer exists.")
            row = {**personal.get(item_id, {"id": item_id}), **values}
            original = shipped.get(item_id, {})
            for column in self.TEXT_FIELDS: # Typed back to the original text: not a change any more
                if original and row.get(column, "") == original.get(column, ""):
                    row[column] = ""
            personal[item_id] = row
            before = self.__combine(shipped, self.__personal_rows())
            after = self.__combine(shipped, personal)
            if {item.id for item in after if item.is_used} != {item.id for item in before if item.is_used} or "chance" in values or "limit" in values:
                self._check_enough_left(after)
            if original and not any(row.get(column) for column in self.TEXT_FIELDS) and row.get("use", "yes") != "no":
                del personal[item_id]
            self.__save(personal)

    def __check_name(self, name: str, own_id: str | None) -> None:
        if any(item.name.casefold() == name.casefold() and item.id != own_id for item in self.items()):
            raise ChangeRefused(f"There is already a {self.KIND} called {name}.")

    def __combine(self, shipped: dict[str, Row], personal: dict[str, Row]) -> list[T]:
        items: list[T] = []
        for item_id, row in shipped.items():
            changes = personal.get(item_id, {})
            merged = {**row, **{column: changes[column] for column in self.TEXT_FIELDS if changes.get(column)}}
            items.append(replace(self._make(merged, False), is_used=changes.get("use", "yes").lower() != "no"))
        for item_id, row in personal.items():
            if item_id not in shipped and row.get("name") and row.get("sentence"):
                items.append(replace(self._make(row, True), is_used=row.get("use", "yes").lower() != "no", is_own=True))
        return items

    def __shipped_rows(self) -> dict[str, Row]:
        """A mod's line replaces Mantella's own with the same identifier"""
        return {row["id"]: row for row in self.__tables.shipped(self.SHIPPED_FILE_NAME or self.FILE_NAME) if row.get("id") and row.get("name") and row.get("sentence")}

    def __personal_rows(self) -> dict[str, Row]:
        return {row["id"]: row for row in self.__tables.personal(self.FILE_NAME) if row.get("id")}

    def __save(self, rows: dict[str, Row]) -> None:
        self.__tables.save_personal(self.FILE_NAME, ["id", *self.TEXT_FIELDS, "use"], list(rows.values()))

    @staticmethod
    def __new_id(name: str, taken: set[str]) -> str:
        base = "own_" + (re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_") or "entry")
        new_id, number = base, 2
        while new_id in taken:
            new_id, number = f"{base}_{number}", number + 1
        return new_id
