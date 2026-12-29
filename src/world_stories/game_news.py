"""What the game has to know while somebody in a story wants to talk to the player: the messages it shows, and who can come to them.

The game can't be told anything unless it asks. So it asks once and waits (OpenRequests), and gets an answer as soon as there is something
new. Then it asks again.
"""
import asyncio
import hashlib
import json
import threading
from dataclasses import dataclass

from src.world_stories.player_talks import wishes_of_those_there
from src.world_stories.story import PersonRef, clean_name
from src.world_stories.story_people import Problem, StoryPeople
from src.world_stories.story_store import Record
from src.world_stories.story_texts import names_text

MOST_NAMES = 3 # In one message, so it fits on the screen


@dataclass(frozen=True)
class GameNews:
    messages: tuple[str, ...] = () # Finished texts. The game shows them in turns
    can_come: tuple[PersonRef, ...] = () # Whoever has wanted to talk for the longest time first
    is_over: bool = False # The game doesn't have to ask again: World Stories was turned off

    @property
    def id(self) -> str:
        """The same for the same news, also after Mantella was closed and opened"""
        content = [self.messages, [(person.name, person.base_id, person.ref_id) for person in self.can_come], self.is_over]
        return hashlib.sha256(json.dumps(content).encode()).hexdigest()[:12]


def wants_to_talk_message(names: list[str]) -> str:
    return f"{names_text(names, MOST_NAMES)} want{'s' if len(names) == 1 else ''} to talk to you."


def make_news(record: Record, people: StoryPeople) -> GameNews:
    """What the game shows and does now, for all stories together"""
    names: dict[str, str] = {}
    can_come: dict[str, PersonRef] = {}
    for wish in wishes_of_those_there(record, people):
        name = people.name_in_game(wish.person) or wish.person.name
        names.setdefault(clean_name(name), name)
        if people.problem_in_game(wish.person) != Problem.FOLLOWER: # They are with the player already
            can_come.setdefault(wish.person.key, PersonRef(wish.person.name, wish.person.base_id, people.ref_id_in_game(wish.person)))
    return GameNews((wants_to_talk_message(list(names.values())),) if names else (), tuple(can_come.values()))


class OpenRequest:
    """The game's request that waits for news. Only used in the server's event loop, except for look_again and end"""

    def __init__(self) -> None:
        self.__loop = asyncio.get_running_loop()
        self.__may_have_changed = asyncio.Event()
        self.is_replaced = False # The game has sent a newer one since, or Mantella no longer needs it

    def is_looking(self) -> None:
        """Whatever changes from now on is noticed by the next wait"""
        self.__may_have_changed.clear()

    async def wait(self) -> None:
        """Until something may have changed"""
        await self.__may_have_changed.wait()

    def look_again(self) -> None:
        """From any thread"""
        try:
            self.__loop.call_soon_threadsafe(self.__may_have_changed.set)
        except RuntimeError:
            pass # The server has stopped: nobody waits any more

    def end(self) -> None:
        self.is_replaced = True
        self.look_again()


class OpenRequests:
    """One at a time: a new one ends the one before"""

    def __init__(self) -> None:
        self.__lock = threading.Lock()
        self.__open: OpenRequest | None = None

    def open(self) -> OpenRequest:
        """Called in the server's event loop"""
        request = OpenRequest()
        with self.__lock:
            before, self.__open = self.__open, request
        if before:
            before.end()
        return request

    def close(self, request: OpenRequest) -> None:
        with self.__lock:
            if self.__open is request:
                self.__open = None

    def look_again(self) -> None:
        """Something has changed that may be news. From any thread, and cheap, as it is called after every change"""
        with self.__lock:
            request = self.__open
        if request:
            request.look_again()
