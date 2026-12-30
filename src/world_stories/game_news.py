"""What the game has to know about the stories: which ones are in the player's journal, and while somebody wants to talk to the player or waits
for them, the messages it shows, who can come to the player, and who waits where. And what the game says about them.

The game can't be told anything unless it asks. So it asks once and waits (OpenRequests), and gets an answer as soon as there is something
new. Then it asks again.
"""
import asyncio
import hashlib
import json
import threading
from dataclasses import asdict, dataclass

from src.world_stories.player_talks import is_with_player, waitings_of_those_there, wishes_of_those_there
from src.world_stories.story import MEETING_INSTEAD, Meeting, PersonRef, WaitsForPlayer, clean_name
from src.world_stories.story_journal import JournalStory
from src.world_stories.story_people import StoryPeople
from src.world_stories.story_store import Record
from src.world_stories.story_texts import hour_text, names_text

MOST_NAMES = 3 # In one message, so it fits on the screen


@dataclass(frozen=True)
class WaitsInGame:
    """Somebody who waits for the player, as the game needs it"""
    person: PersonRef
    place_id: str # '' if they are not brought anywhere
    line: str # For the journal
    waiting_id: str = "" # Another one once they wait again, so their time begins anew
    place_name: str = ""
    reason: str = ""
    day: int | None = None # The day they have agreed on. The game makes it a meeting, as if they had just agreed on it with MeetAt
    hour: int | None = None


@dataclass(frozen=True)
class GameNews:
    messages: tuple[str, ...] = () # Finished texts. The game shows them in turns
    can_come: tuple[PersonRef, ...] = () # Whoever has wanted to talk for the longest time first
    waiting: tuple[WaitsInGame, ...] = () # Also those the game could not find before, as it tries again with every news
    is_over: bool = False # The game doesn't have to ask again: World Stories was turned off
    days_waits: int = 0 # How long those without an agreed day wait, each day 24 hours. The game counts them. 0 for no limit, or if nobody waits
    journal: tuple[JournalStory, ...] = () # Always all of them. Whatever is missing disappears from the player's journal
    story_meetings: tuple[str, ...] = () # Which meetings that came of an agreed day still count (WaitsInGame.waiting_id). The game calls off the others

    @property
    def id(self) -> str:
        """The same for the same news, also after Mantella was closed and opened"""
        return hashlib.sha256(json.dumps(asdict(self)).encode()).hexdigest()[:12]


def wants_to_talk_message(names: list[str]) -> str:
    return f"{names_text(names, MOST_NAMES)} want{'s' if len(names) == 1 else ''} to talk to you."


def waiting_message(names: list[str], where: str) -> str:
    """
    Args:
        where: "at The Bannered Mare", or '' if it isn't known
    """
    return f"{names_text(names, MOST_NAMES)} {'is' if len(names) == 1 else 'are'} waiting for you{f' {where}' if where else ''}."


def meeting_message(names: list[str], where: str, hour: int | None) -> str:
    """On the day they have agreed on

    Args:
        hour: None if they have not agreed on one
    """
    return f"{names_text(names, MOST_NAMES)} will meet you{f' {where}' if where else ''} today{'' if hour is None else f' at {hour_text(hour)}'}."


def _waiting_id(story: int, step: int, waits: WaitsForPlayer) -> str:
    return f"{story}|{step}|{waits.round}|{waits.day}"


def story_meetings(record: Record) -> tuple[str, ...]:
    """Which of the meetings that the game has made of an agreed day still count (WaitsInGame.waiting_id). Like those who wait, only the ones that came
    of a story's newest step. One the player has missed counts until they have talked, as long as the story still has that step"""
    found: list[str] = []
    for story in record.stories:
        newest = story.step_about_player() if story.cut_short_day is None else None
        for number, step in enumerate(story.steps, start=1):
            for waits in step.waitings:
                if not waits.is_agreed_day or not (waits.is_open or waits.how_it_ended == MEETING_INSTEAD):
                    continue
                in_game = [meeting for meeting in record.meetings if any(record.is_meeting_of(waiter.person, meeting) for waiter in waits.people)]
                is_to_come = waits.is_open or any(not meeting.was_missed for meeting in in_game)
                if (is_to_come and newest and newest[1] is step) or any(meeting.was_missed for meeting in in_game):
                    found.append(_waiting_id(story.number, number, waits))
    return tuple(found)


def make_news(record: Record, people: StoryPeople, days_waits: int = 0) -> GameNews:
    """What the game shows and does now because of the people who want to talk to the player or wait for them, for all stories together

    Args:
        days_waits: Days a Story Waits for You
    """
    def as_in_game(person: PersonRef) -> tuple[str, PersonRef]:
        return people.name_in_game(person) or person.name, PersonRef(person.name, person.base_id, people.ref_id_in_game(person))

    want: dict[str, str] = {}
    can_come: dict[str, PersonRef] = {}
    for wish in wishes_of_those_there(record, people):
        name, person = as_in_game(wish.person)
        want.setdefault(clean_name(name), name)
        if not is_with_player(wish.person, people):
            can_come.setdefault(wish.person.key, person)
    at_places: dict[tuple[str, bool, int | None], dict[str, str]] = {} # Where and when -> the people who wait there, also from different stories
    waiting: list[WaitsInGame] = []
    for group in waitings_of_those_there(record, people):
        waits, where = group.waits, group.waits.where
        waiting_id = _waiting_id(group.story, group.step, waits)
        line_end = f"{f' {where}' if where else ''}{'' if waits.hour is None else f' at {hour_text(waits.hour)}'}"
        is_anybody_brought = any(not waiter.is_missing for waiter in group.at_place)
        for waiter in group.present:
            name, person = as_in_game(waiter.person)
            if waiter not in group.at_place:
                want.setdefault(clean_name(name), name)
                continue
            waiting.append(WaitsInGame(person, waits.place_id, f"Meet {name}{line_end}", waiting_id, waits.place, waiter.reason,
                                       waits.day if waits.is_agreed_day else None, waits.hour))
            if not waiter.is_missing or not is_anybody_brought:
                at_places.setdefault((where, waits.is_agreed_day, waits.hour), {}).setdefault(clean_name(name), name)
    messages = [wants_to_talk_message(list(want.values()))] if want else []
    messages += [meeting_message(list(names.values()), where, hour) if is_agreed_day else waiting_message(list(names.values()), where)
                 for (where, is_agreed_day, hour), names in at_places.items()]
    return GameNews(tuple(messages), tuple(can_come.values()), tuple(waiting), days_waits=days_waits if waiting else 0)


# --- What the game says with its request for news ---

BROUGHT = "brought" # They are at the place as soon as the player comes in
MISSING = "missing" # The game doesn't find them
IS_AT = "at|" # They are not brought anywhere, and this is where they are now
OVER = "over" # Their time is over, and the player has not come


@dataclass(frozen=True)
class NewsRequest:
    known_id: str = "" # Which news the game has already. '' if none, such as after a save was loaded
    answers: tuple[tuple[PersonRef, str], ...] = () # What the game could do about the people who wait for the player: BROUGHT, MISSING, OVER, or IS_AT and the name of the place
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
