"""What the player chose for a story or an event that they start themselves: an idea, and who takes part besides the main person"""
import re
from dataclasses import dataclass
from typing import Iterable

from src.world_stories.story import clean_name
from src.world_stories.story_people import Character

# The conditions of the prompts and of their answer formats
PLAYER_IDEA = "player_idea"
PEOPLE_SELECTED = "people_selected"
ONLY_SELECTED_PEOPLE = "only_selected_people"

_SHORTEST_WORD = 3 # Of a name, to look for it in a text. Leaves out "of"
_NO_NAMES = {"the", "and"}
_LETTERS_THAT_CAN_CHANGE = 2 # At the end of a name, as in many languages


@dataclass(frozen=True)
class PlayerChoice:
    """Without anything in it, Mantella decides everything, as for each story and event that begins by itself"""
    idea: str = ""
    people: tuple[Character, ...] = () # Besides the main person
    may_others_join: bool = True # False: exactly these people take part

    @property
    def names(self) -> list[str]:
        return [person.name for person in self.people]

    @property
    def conditions(self) -> set[str]:
        """Which conditions of the prompts are true"""
        found = {PLAYER_IDEA: bool(self.idea), PEOPLE_SELECTED: bool(self.people), ONLY_SELECTED_PEOPLE: bool(self.people) and not self.may_others_join}
        return {name for name, is_true in found.items() if is_true}

    def texts(self, main_person: str) -> dict[str, str]:
        """The variables of the prompts"""
        return {"idea": self.idea, "selected_people": ", ".join([main_person, *self.names])}

    def problems_with(self, title: str, main_person: str, others: Iterable[Character], text: str) -> list[str]:
        """What is wrong with a version of a story or an event, because of the people the player selected

        Args:
            others: everybody who takes part besides the main person
            text: what happens, in which each of the selected people has to be
        """
        if not self.people:
            return []
        others = list(others)
        taking_part, selected = {person.key for person in others}, {person.key for person in self.people}
        problems = [f"{title}: {person.name} has to take part, but is not one of the others." for person in self.people if person.key not in taking_part]
        if is_named_in(main_person, text): # Otherwise, the text writes names in another way, for example with other letters, and says nothing about anybody
            problems += [f"{title}: {person.name} has to take part, but nothing happens with them." for person in self.people
                         if person.key in taking_part and not is_named_in(person.name, text)]
        if not self.may_others_join:
            problems += [f"{title}: {person.name} cannot take part. Only these people can: {', '.join([main_person, *self.names])}."
                         for person in others if person.key not in selected]
        return problems


NOTHING_CHOSEN = PlayerChoice()


def is_named_in(name: str, text: str) -> bool:
    """Whether a text names somebody, also only by a part of their name, and with another ending"""
    text = clean_name(text)
    words = [word for word in re.findall(r"\w[\w'-]*", clean_name(name)) if len(word) >= _SHORTEST_WORD and word not in _NO_NAMES] or [clean_name(name)]
    patterns = [re.escape(word[:max(_SHORTEST_WORD, len(word) - _LETTERS_THAT_CAN_CHANGE)]) if len(word) > _SHORTEST_WORD
                else rf"{re.escape(word)}\w{{0,{_SHORTEST_WORD}}}(?!\w)" for word in words] # A short name can also be the beginning of a longer word
    return any(re.search(rf"(?<!\w){pattern}", text) for pattern in patterns)
