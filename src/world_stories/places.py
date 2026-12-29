"""The indoor places of the game, by their names: where somebody can meet the player.

The game sends all of them once after Mantella has started, also those from mods, when they are needed (game_messages.py). An AI model writes
a name, and the game needs the place's ID.
"""
import re
from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class Place:
    id: str # The same in every game with this file: "Skyrim.esm:01605E"
    name: str
    hold: str = "" # '' if the game doesn't say
    town: str = ""


def clean_place_name(name: str) -> str:
    """For comparing: capital letters, punctuation and a "The" at the beginning don't matter"""
    words = re.sub(r"[^\w\s]", "", name.casefold().replace("-", " ").replace("_", " ")).split()
    return " ".join(words[1:] if len(words) > 1 and words[0] == "the" else words)


class Places:
    def __init__(self) -> None:
        self.__places: dict[str, list[Place]] = {} # By their cleaned names
        self.current = "" # Where the player is, as the game names it

    @property
    def are_known(self) -> bool:
        """Whether the game has sent its list"""
        return bool(self.__places)

    def __len__(self) -> int:
        return sum(len(places) for places in self.__places.values())

    def take(self, lines: Iterable[str]) -> None:
        """The list of the game, each place as "id|name|hold|town" (MantellaQuestChecks.ListPlaces). An empty or unreadable one changes nothing"""
        places: dict[str, list[Place]] = {}
        for line in lines:
            parts = [part.strip() for part in str(line).split("|")]
            if len(parts) == 4 and parts[0] and clean_place_name(parts[1]):
                places.setdefault(clean_place_name(parts[1]), []).append(Place(*parts))
        self.__places = places or self.__places

    def find(self, name: str) -> Place | None:
        """The place with this name. If there are several, the one in the town or the hold the player is in comes first, and one that is in no
        town comes last"""
        found = self.__places.get(clean_place_name(name or ""), [])
        towns, holds = self.__around_the_player()
        return min(found, key=lambda place: (place.town not in towns, place.hold not in holds, not place.town, not place.hold), default=None)

    def __around_the_player(self) -> tuple[set[str], set[str]]:
        """The game names the building, the town or the hold the player is in"""
        here = clean_place_name(self.current)
        if not here:
            return set(), set()
        inside = self.__places.get(here, [])
        inside = inside if len(inside) == 1 else [] # Several with this name say nothing about where the player is
        everywhere = [place for places in self.__places.values() for place in places]
        towns = {place.town for place in inside if place.town} | {place.town for place in everywhere if clean_place_name(place.town) == here}
        holds = {place.hold for place in everywhere if place.hold and (place.town in towns or clean_place_name(place.hold) == here)}
        return towns, holds | {place.hold for place in inside if place.hold}
