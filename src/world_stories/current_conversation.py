"""Who is in the conversation that is running now. Their stories and their memories stay as they are until it is over"""
import threading
from typing import Iterable

from src.world_stories.story import PersonRef


def is_person_in_game(person: PersonRef, name_in_game: str, in_game: PersonRef) -> bool:
    """Whether the game means this person.

    Args:
        person: as in Mantella's character list
        name_in_game: differs from it in a game that is not in English. '' if it isn't known
        in_game: as the game names somebody
    """
    return bool(person.is_same(in_game) or (person.base_id and person.ref_id and (person.base_id, person.ref_id) == (in_game.base_id, in_game.ref_id))
                or (name_in_game and PersonRef(name_in_game, person.base_id, person.ref_id).is_same(in_game)))


class CurrentConversation:
    """Asked and changed from several threads: the requests of the game, and the one that writes the stories"""

    def __init__(self) -> None:
        self.__lock = threading.Lock()
        self.__is_running = False
        self.__people: list[PersonRef] = [] # As the game names them. Whoever leaves stays on the list, as their memories are saved at the end

    @property
    def is_running(self) -> bool:
        return self.__is_running

    @property
    def people(self) -> list[PersonRef]:
        with self.__lock:
            return list(self.__people)

    def starts(self, people: Iterable[PersonRef]) -> None:
        with self.__lock:
            self.__is_running, self.__people = True, list(people)

    def joined(self, people: Iterable[PersonRef]) -> bool:
        """Returns whether anybody is new"""
        with self.__lock:
            if not self.__is_running:
                return False
            new = [person for person in people if person not in self.__people]
            self.__people += new
            return bool(new)

    def ended(self) -> bool:
        """Returns whether one was running"""
        with self.__lock:
            was_running, self.__is_running, self.__people = self.__is_running, False, []
            return was_running

    def has(self, person: PersonRef, name_in_game: str = "") -> bool:
        """See is_person_in_game"""
        return any(is_person_in_game(person, name_in_game, other) for other in self.people)
