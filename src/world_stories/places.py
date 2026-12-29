"""The indoor places of the game, by their names: where somebody can meet the player, or wait for them.

The game sends all of them once after Mantella has started, also those from mods, when they are needed (game_messages.py). An AI model writes
a name, and the game needs the place's ID.
"""
import re
import threading
from dataclasses import dataclass
from typing import Iterable, Mapping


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
        self.__hold_names: dict[str, str] = {} # The tag of a hold -> its cleaned name in the game
        self.__is_asked = False # Whether the list is on its way
        self.__has_come = threading.Event()
        self.current = "" # Where the player is, as the game names it

    @property
    def are_known(self) -> bool:
        """Whether the game has sent its list"""
        return bool(self.__places)

    def __len__(self) -> int:
        return sum(len(places) for places in self.__places.values())

    def take(self, lines: Iterable[str], hold_names: Mapping[str, str] | None = None) -> None:
        """The list of the game, each place as "id|name|hold|town" (MantellaQuestChecks.ListPlaces). An empty or unreadable one changes nothing

        Args:
            hold_names: the tag of a hold -> what the game calls it
        """
        places: dict[str, list[Place]] = {}
        for line in lines:
            parts = [part.strip() for part in str(line).split("|")]
            if len(parts) == 4 and parts[0] and clean_place_name(parts[1]):
                places.setdefault(clean_place_name(parts[1]), []).append(Place(*parts))
        if places:
            self.__places = places
            self.__hold_names = {hold: clean_place_name(name) for hold, name in (hold_names or {}).items()}
        self.__is_asked = False
        self.__has_come.set()

    def asked(self) -> None:
        """The game is about to send its list"""
        self.__has_come.clear()
        self.__is_asked = True

    def wait_until_known(self, seconds: float) -> None:
        """Only waits if the list is on its way"""
        if self.__is_asked and not self.are_known and not self.__has_come.wait(seconds):
            self.__is_asked = False # It doesn't come, so nobody waits for it again

    def find(self, name: str, hold: str = "", towns: Iterable[str] = ()) -> Place | None:
        """The place with this name. If there are several, the one in the town or the hold the player is in comes first, and one that is in no
        town comes last

        Args:
            hold, towns: for somebody in a story: the tag of its hold, and the names of the towns they live in. They count instead of where the player is
        """
        found = self.__places.get(clean_place_name(name or ""), [])
        if hold or towns:
            home_towns, home_hold = {clean_place_name(town) for town in towns}, self.__hold_names.get(hold)
            return min(found, key=lambda place: (clean_place_name(place.town) not in home_towns, clean_place_name(place.hold) != home_hold, not place.town, not place.hold), default=None)
        around, holds = self.__around_the_player()
        return min(found, key=lambda place: (place.town not in around, place.hold not in holds, not place.town, not place.hold), default=None)

    def names_in(self, hold: str) -> list[str]:
        """The names of all places in a hold, by its tag, as the game writes them. Empty if the game has not sent its list"""
        name = self.__hold_names.get(hold)
        return sorted({place.name for places in self.__places.values() for place in places if name and clean_place_name(place.hold) == name}, key=str.casefold)

    def town_among(self, names: Iterable[str]) -> str:
        """The first of these names that is a town, as the game writes it. '' if none is"""
        towns = {clean_place_name(place.town): place.town for places in self.__places.values() for place in places if place.town}
        return next((towns[clean_place_name(name)] for name in names if clean_place_name(name) in towns), "")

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
