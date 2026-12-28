"""What the game calls people. In a game that is not in English, or with a mod that renames somebody, it differs from Mantella's character
list, and the files with their memories are named after it. Loading an older save doesn't change a name, so nothing here is ever forgotten.
"""
from dataclasses import dataclass, field
from typing import Any, Iterable

from src.remember.npc_folder import NpcFolder
from src.world_stories.story import PersonRef


@dataclass
class NameInGame:
    name: str = ""
    ref_id: str = ""
    was_nearby: bool = False # A mod can rename one person. The game only knows that while they are near the player

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "NameInGame":
        return NameInGame(str(data.get("name", "")), str(data.get("ref_id", "")), bool(data.get("was_nearby", False)))


@dataclass
class NamesInGame:
    answered: dict[str, NameInGame] = field(default_factory=dict) # The key of a person in the character list -> what the game answered
    heard: dict[str, str] = field(default_factory=dict) # Base and reference identifier -> the name in their last conversation

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "NamesInGame":
        return NamesInGame({key: NameInGame.from_dict(name) for key, name in data.get("answered", {}).items()}, {key: str(name) for key, name in data.get("heard", {}).items()})

    def copy(self) -> "NamesInGame":
        return NamesInGame(dict(self.answered), dict(self.heard))

    def learn_from_answer(self, person: PersonRef, name: str, ref_id: str, is_nearby: bool) -> None:
        """
        Args:
            person: as in the character list
            name, ref_id: '' for what the game doesn't know now
        """
        before = self.answered.get(person.key, NameInGame())
        if not name or (before.was_nearby and not is_nearby):
            name, is_nearby = before.name, before.was_nearby
        if name or ref_id:
            self.answered[person.key] = NameInGame(name, ref_id or before.ref_id, is_nearby)

    def is_news(self, people: Iterable[PersonRef]) -> bool:
        return any(self.heard.get(ids) != name for ids, name in self.__read(people))

    def learn_from_conversation(self, people: Iterable[PersonRef]) -> None:
        """
        Args:
            people: as the game names them. Their memories of the conversation are saved under this name, so it counts more than an answer
        """
        self.heard.update(self.__read(people))

    @staticmethod
    def __read(people: Iterable[PersonRef]) -> list[tuple[str, str]]:
        return [(f"{person.base_id}|{person.ref_id}", NpcFolder.base_name(person.name)) for person in people if person.base_id and person.ref_id]

    def ref_id_of(self, person: PersonRef) -> str:
        """'' if it isn't known"""
        answer = self.answered.get(person.key)
        return (answer.ref_id if answer else "") or person.ref_id

    def name_of(self, person: PersonRef) -> str:
        """'' if it isn't known"""
        answer = self.answered.get(person.key)
        return self.heard.get(f"{person.base_id}|{self.ref_id_of(person)}", "") or (answer.name if answer else "")
