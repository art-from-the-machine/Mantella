"""What the game has to know while somebody in a story wants to talk to the player or waits for them: the messages it shows, who can come to
the player, and who waits where. And what the game says about them.

The game can't be told anything unless it asks. So it asks once and waits (OpenRequests), and gets an answer as soon as there is something
new. Then it asks again.
"""
import asyncio
import hashlib
import json
import threading
from dataclasses import dataclass

from src.world_stories.player_talks import is_with_player, waitings_of_those_there, wishes_of_those_there
from src.world_stories.story import Meeting, PersonRef, clean_name
from src.world_stories.story_people import StoryPeople
from src.world_stories.story_store import Record
from src.world_stories.story_texts import names_text

MOST_NAMES = 3 # In one message, so it fits on the screen


@dataclass(frozen=True)
class WaitsInGame:
    """Somebody who waits for the player, as the game needs it"""
    person: PersonRef
    place_id: str # '' if they are not brought anywhere
    line: str # For the journal


@dataclass(frozen=True)
class GameNews:
    messages: tuple[str, ...] = () # Finished texts. The game shows them in turns
    can_come: tuple[PersonRef, ...] = () # Whoever has wanted to talk for the longest time first
    waiting: tuple[WaitsInGame, ...] = () # Also those the game could not find before, as it tries again with every news
    is_over: bool = False # The game doesn't have to ask again: World Stories was turned off

    @property
    def id(self) -> str:
        """The same for the same news, also after Mantella was closed and opened"""
        content = [self.messages, [(person.name, person.base_id, person.ref_id) for person in self.can_come],
                   [(waits.person.name, waits.person.base_id, waits.person.ref_id, waits.place_id, waits.line) for waits in self.waiting], self.is_over]
        return hashlib.sha256(json.dumps(content).encode()).hexdigest()[:12]


def wants_to_talk_message(names: list[str]) -> str:
    return f"{names_text(names, MOST_NAMES)} want{'s' if len(names) == 1 else ''} to talk to you."


def waiting_message(names: list[str], where: str) -> str:
    """
    Args:
        where: "at The Bannered Mare", or '' if it isn't known
    """
    return f"{names_text(names, MOST_NAMES)} {'is' if len(names) == 1 else 'are'} waiting for you{f' {where}' if where else ''}."


def make_news(record: Record, people: StoryPeople) -> GameNews:
    """What the game shows and does now, for all stories together"""
    def as_in_game(person: PersonRef) -> tuple[str, PersonRef]:
        return people.name_in_game(person) or person.name, PersonRef(person.name, person.base_id, people.ref_id_in_game(person))

    want: dict[str, str] = {}
    can_come: dict[str, PersonRef] = {}
    for wish in wishes_of_those_there(record, people):
        name, person = as_in_game(wish.person)
        want.setdefault(clean_name(name), name)
        if not is_with_player(wish.person, people):
            can_come.setdefault(wish.person.key, person)
    at_places: dict[str, dict[str, str]] = {} # Where -> the people who wait there, also from different stories
    waiting: list[WaitsInGame] = []
    for group in waitings_of_those_there(record, people):
        where = group.waits.where
        is_anybody_brought = any(not waiter.is_missing for waiter in group.at_place)
        for waiter in group.present:
            name, person = as_in_game(waiter.person)
            if waiter not in group.at_place:
                want.setdefault(clean_name(name), name)
                continue
            waiting.append(WaitsInGame(person, group.waits.place_id, f"Meet {name}{f' {where}' if where else ''}"))
            if not waiter.is_missing or not is_anybody_brought:
                at_places.setdefault(where, {}).setdefault(clean_name(name), name)
    messages = [wants_to_talk_message(list(want.values()))] if want else []
    messages += [waiting_message(list(names.values()), where) for where, names in at_places.items()]
    return GameNews(tuple(messages), tuple(can_come.values()), tuple(waiting))


# --- What the game says with its request for news ---

BROUGHT = "brought" # They are at the place as soon as the player comes in
MISSING = "missing" # The game doesn't find them
IS_AT = "at|" # They are not brought anywhere, and this is where they are now


@dataclass(frozen=True)
class NewsRequest:
    known_id: str = "" # Which news the game has already. '' if none, such as after a save was loaded
    answers: tuple[tuple[PersonRef, str], ...] = () # What the game could do about the people who wait for the player: BROUGHT, MISSING, or IS_AT and the name of the place
    meetings: tuple[Meeting, ...] = () # Everything that was agreed on with MeetAt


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
