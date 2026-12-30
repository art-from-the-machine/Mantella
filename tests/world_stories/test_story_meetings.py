"""How a meeting works in the game: the real script MantellaMeetings.psc of Mantella-Spell, in a small made-up game (tests/papyrus.py). Whether the
game itself does what the script asks of it is checked in the game, by MantellaMeetTest.psc"""
import csv
import itertools
import json
import math
import os
import re
import struct
import zlib
from types import SimpleNamespace

import pytest

from src.http.communication_constants import communication_constants as comm_consts
from src.world_stories import game_messages
from src.world_stories.game_news import GameNews, WaitsInGame
from src.world_stories.places import Places
from src.world_stories.story import Meeting, PersonRef
from src.world_stories.story_people import HOLD_NAMES, HOLDS_BY_ID
from tests.papyrus import SPELL_PATH, Array, load_script

INN, JORRVASKR = "Skyrim.esm:01605E", "Skyrim.esm:0165B5"
NAMES = {INN: "The Bannered Mare", JORRVASKR: "Jorrvaskr"}
HOUR = 1 / 24
NEW_PLUGIN = (1 << 24) + (3 << 16)


class Cell(str):
    """A building, or a part of the open country"""
    def IsInterior(self): return self in NAMES
    def GetName(self): return NAMES.get(self, "")


class Thing:
    """Something with a place in the game"""
    def __init__(self, cell: str, position=(0.0, 0.0, 0.0)):
        self.cell, self.position = cell, position
        self.moved_to: list[tuple] = []

    def GetParentCell(self): return Cell(self.cell)
    def MoveTo(self, other):
        self.cell, self.position = other.cell, other.position
        self.moved_to.append((self.cell, self.position))
    def SetPosition(self, x, y, z): self.position = (x, y, z)
    def SetAngle(self, x, y, z): self.angle = z
    def GetDistance(self, other): return math.dist(self.position, other.position) if self.cell == other.cell else 1e30


class Songs:
    """The game's quest BardSongs, with its script BardSongsScript. Every song is a scene, and at its end the script begins the next one, unless it was
    told to stop"""
    def __init__(self):
        self.bard: Person | None = None
        self.scene, self.sung = None, 0

    def play(self, bard: "Person") -> None:
        self.bard, self.sung = bard, self.sung + 1
        self.scene = SimpleNamespace(GetOwningQuest=lambda: self, Stop=lambda: self.play(bard))

    def StopAllSongs(self): self.bard = self.scene = None


class Person(Thing):
    def __init__(self, name: str, cell: str, position=(1.0, 1.0, 1.0)):
        super().__init__(cell, position)
        self.name, self.reason, self.is_dead, self.follows = name, "", False, False
        self.looks_what_to_do = 0
        self.is_bard, self.songs = False, None
        self.ids = 0x1A66E, 0x1A670 # Of the character and of this one person
        self.location = self.home = SimpleNamespace(GetName=lambda: self.cell)

    def GetDisplayName(self): return self.name
    def IsDead(self): return self.is_dead
    def GetCurrentScene(self): return self.songs.scene if self.songs and self.songs.bard is self else None
    def IsInFaction(self, faction): return faction == "bards" and self.is_bard
    def EvaluatePackage(self): self.looks_what_to_do += 1
    def GetActorBase(self): return SimpleNamespace(GetFormID=lambda: self.ids[0])
    def GetFormID(self): return self.ids[1]
    def GetCurrentLocation(self): return self.location
    def GetEditorLocation(self): return self.home
    def PlaceAtMe(self, form, count, persistent, disabled=False):
        thing = Thing(self.cell, self.position)
        thing.kind, thing.is_disabled = form, disabled
        return thing


class Alias:
    reference = None
    def ForceRefTo(self, reference):
        assert reference is not None
        self.reference = reference
    def GetReference(self): return self.reference
    def Clear(self): self.reference = None


class Quest:
    """What a quest can do without its script"""
    is_running, is_active = True, False
    def __init__(self):
        self.aliases: dict[int, Alias] = {number: Alias() for number in range(1, 37)}
        self.lines: dict[int, bool] = {number: False for number in range(10, 22)}
        self.lines_shown = 0 # So often, the game says on the screen that there is something new in the journal
        self.menus, self.mod_events = set(), {}
        self.next_look = self.next_try = None

    def IsRunning(self): return self.is_running
    def Start(self): self.is_running = True
    def GetAlias(self, number): return self.aliases[number]
    def SetActive(self, active): self.is_active = active
    def SetObjectiveDisplayed(self, number, shown, force=False):
        assert number in self.lines
        self.lines[number] = shown
        self.lines_shown += shown
    def IsObjectiveDisplayed(self, number): return self.lines[number]
    def RegisterForModEvent(self, name, function): self.mod_events[name] = function
    def RegisterForMenu(self, name): self.menus.add(name)
    def UnregisterForMenu(self, name): self.menus.discard(name)
    def RegisterForSingleUpdateGameTime(self, hours):
        assert hours > 0
        self.next_look = self.game.now + hours * HOUR
    def UnregisterForUpdateGameTime(self): self.next_look = None
    def RegisterForSingleUpdate(self, seconds): self.next_try = seconds
    def SendModEvent(self, name):
        assert name == self.CHANGED_EVENT()
        self.game.changes += 1


# As a German game names them, with Dragonborn as the fifth file
HOLDS = [SimpleNamespace(GetFormID=lambda number=number, hold=hold: int(number, 16) + (0x04000000 if hold == "solstheim" else 0), GetName=lambda hold=hold: f"Fürstentum {hold}")
         for number, hold in HOLDS_BY_ID.items()]
HOLD_LINES = [f"{int(number, 16)}|Fürstentum {hold}" for number, hold in HOLDS_BY_ID.items()]


def in_story(name: str, place: str = INN, waiting_id: str = "", day: int | None = None, hour: int | None = None) -> WaitsInGame:
    """Somebody who waits because of a story, as Mantella says it"""
    where = NAMES.get(place, place)
    line = f"Meet {name}" + (f" at {where}" if place else "") + ("" if hour is None else f" at {hour} o'clock")
    return WaitsInGame(PersonRef(name, "01A66E", "01A670"), place, line, waiting_id, where, "To talk about the farm.", day, hour)


class Game:
    """The game around the script. A day begins at midnight, and the first one is the 17th of Last Seed"""
    mistakes_in_checks: dict[str, str] | None = None # In MantellaActorChecks.psc

    def __init__(self, mistakes: dict[str, str] | None = None):
        self.now, self.real = 12 * HOUR, 100.0
        self.calendar = {0x36: 7, 0x37: 17} # GameMonth and GameDay when now is 0
        self.player = Person("Ado", "Whiterun")
        self.doors = {place: Thing(place, (0.0, 0.0, 0.0)) for place in NAMES}
        self.loading = 0 # So many times, the place isn't there yet
        self.arrival = (10.0, 0.0, 0.0) # Just inside of the door
        self.room = 99 # How many people can stand in a place
        self.places = [f"{INN}|The Bannered Mare|Whiterun Hold|Whiterun"]
        self.meanwhile = lambda: None # What happens the next time the script waits
        self.version = NEW_PLUGIN
        self.notes: list[str] = []
        self.events: list[str] = []
        self.sent: list[dict] = []
        self.answer_takes = 0.3 # Seconds until Mantella answers which place is meant
        self.answers: list[tuple[float, dict]] = [] # On their way
        self.numbers_drawn = itertools.count(7)
        self.texts: dict[int, str] = {}
        self.talking: list[Person] = []
        self.songs = Songs()
        self.changes = 0 # So often, MantellaListenerScript was told to ask for news again
        self.known: dict[str, Person] = {} # Whom the plugin finds, by their name
        self.story_meetings: list[str] = [] # The agreed days that still count in Mantella
        self.meetings = load_script("MantellaMeetings", self.found_by_the_script(), mistakes)
        self.meetings.game = self
        self.meetings.PlayerRef = self.player
        self.meetings.mConsts = SimpleNamespace(**{name: value for name, value in vars(comm_consts).items() if name.isupper()}, ACTION_ARG_SOURCE="source", HTTP_ROUTE_MAIN="mantella")
        self.meetings.EventInterface = SimpleNamespace(EVENT_ADVANCED_ACTIONS_PREFIX="Advanced_", EVENT_ACTIONS_PREFIX="Action_", EVENT_CONVERSATION_NPC_ADDED="Added", AddMantellaEvent=self.events.append)
        self.meetings.conversation = SimpleNamespace(
            IsRunning=lambda: bool(self.talking), IsPlayerInConversation=lambda: self.player in self.talking, repository=SimpleNamespace(HttpPort=4999, storyPlaceHere="", hideStoryMessages=False),
            Participants=SimpleNamespace(HasForm=lambda person: person in self.talking), GetActorByName=lambda name: next((p for p in self.talking if p.name == name), None))
        self.meetings.OnInit()

    def found_by_the_script(self) -> dict:
        def global_variable(number, file):
            days = math.floor(self.now)
            month, day = self.calendar[0x36], self.calendar[0x37] + days
            for length in (31, 30, 31): # Last Seed, Hearthfire, Frostfall
                if day <= length:
                    break
                day, month = day - length, month + 1
            return SimpleNamespace(GetValueInt=lambda: {0x36: month, 0x37: day}[number])

        def spots(place, count):
            if self.player.cell != place or self.loading > 0:
                self.loading -= 1
                return Array()
            return Array(number for i in range(min(count, self.room)) for number in (100.0 * (i + 1), 0.0, 0.0, 90.0))

        def send(handle, port, route):
            self.sent.append(handle)
            name = game_messages.read_place_question(handle)
            if name is not None:
                places = Places()
                places.take(game_messages.read_places(handle))
                self.answers.append((self.real + self.answer_takes, game_messages.write_place(handle, places.find(name))))

        def wait(seconds):
            self.real += seconds
            for answer in [answer for answer in self.answers if answer[0] <= self.real]:
                self.answers.remove(answer)
                self.meetings.TakePlace(answer[1])
            meanwhile, self.meanwhile = self.meanwhile, lambda: None
            meanwhile()

        def find_people(names, base_ids, ref_ids):
            assert len(names) == len(base_ids) == len(ref_ids) > 0
            return Array(self.known.get(name) for name in names)

        def form(number, file): return self.meetings if number == 0x34DF93 else global_variable(number, file) if number in (0x36, 0x37) else others.get(number) or object()

        def why_unavailable(person): return "dead" if person.is_dead else person.reason or ("in a scene" if person.GetCurrentScene() else "")
        others = {0x74A55: self.songs, 0xCF8F9: "bards"}
        checks = load_script("MantellaActorChecks", {"Game": SimpleNamespace(GetFormFromFile=form), "Utility": SimpleNamespace(Wait=wait)}, self.mistakes_in_checks)
        return {
            "Quest": Quest,
            "Math": SimpleNamespace(Floor=math.floor, LogicalAnd=lambda left, right: left & right),
            "Utility": SimpleNamespace(GetCurrentGameTime=lambda: self.now, GetCurrentRealTime=lambda: self.real, Wait=wait, RandomInt=lambda least, most: next(self.numbers_drawn),
                                       CreateStringArray=lambda count: Array([""] * count)),
            "Debug": SimpleNamespace(Notification=self.notes.append),
            "Game": SimpleNamespace(GetFormFromFile=form),
            "SKSE": SimpleNamespace(GetPluginVersion=lambda name: self.version),
            "SKSE_HTTP": SimpleNamespace(getStringArray=lambda handle, key: Array(handle[key]), getString=lambda handle, key, default: handle.get(key, default),
                                         getBool=lambda handle, key, default: handle.get(key, default), getInt=lambda handle, key, default: handle.get(key, default),
                                         createDictionary=dict, hasKey=lambda handle, key: key in handle, setString=dict.__setitem__, setStringArray=dict.__setitem__, setInt=dict.__setitem__,
                                         sendLocalhostHttpRequest=send),
            "MantellaQuestChecks": SimpleNamespace(FindPlaceDoor=lambda place: self.doors.get(place), FindArrivalSpot=lambda place: Array([*self.arrival, 0.0]),
                                                   FindStandingSpots=spots, ListPlaces=lambda: Array(self.places), FindPeople=find_people,
                                                   SetObjectiveText=lambda quest, line, text: self.texts.__setitem__(line, text)),
            "MantellaListenerScript": SimpleNamespace(FindHolds=lambda: Array(HOLDS)),
            "MantellaActorChecks": SimpleNamespace(UnavailableReasonInOneCall=why_unavailable, IsActiveFollower=lambda person, repository: person.follows,
                                                   IsPerforming=checks.IsPerforming, StopPerforming=checks.StopPerforming),
        }

    # --- What the player does ---

    def go(self, cell: str) -> None:
        self.player.cell = cell
        self.real += 60
        if "Loading Menu" in self.meetings.menus:
            self.meetings.OnMenuClose("Loading Menu")

    def wait(self, hours: float) -> None:
        until = self.now + hours * HOUR
        while self.meetings.next_look is not None and self.meetings.next_look <= until:
            self.now, self.meetings.next_look = self.meetings.next_look, None
            self.real += 60
            self.meetings.OnUpdateGameTime()
        self.now = until

    def try_again(self) -> None:
        assert self.meetings.next_try == 10.0
        self.meetings.next_try = None
        self.real += 10
        self.meetings.OnUpdate()

    def talk(self, *people: Person, with_player=True) -> list[str]:
        """A conversation begins. Returns what the people are told"""
        self.talking = [*people, self.player] if with_player else list(people)
        before = len(self.events)
        for person in self.talking:
            self.meetings.OnSomebodyJoined(person)
        return self.events[before:]

    def end_talk(self) -> None:
        self.talking = []

    def agree(self, *people: Person, **values) -> None:
        """As Mantella sends the action"""
        arguments = {"source": [person.name for person in people], "place": "The Bannered Mare", "place_id": INN, "place_succeeded": True, "places_missing": False,
                     "days_from_now": 0, "hour": 20, "reason": "To talk about the inn.", **values}
        self.talking = [*people, self.player]
        self.meetings.OnMeetAt(people[0], self.meetings.conversation, {key: value for key, value in arguments.items() if value is not None})
        self.end_talk()

    def hear(self, *waits: tuple[str, str] | WaitsInGame, days: int = 0, called_off: bool = False) -> list[str]:
        """Mantella's news: who waits because of a story, and where ('' for nowhere). Returns what the game answers for each of them

        Args:
            days: how many days whoever has no agreed day waits
            called_off: the meetings that came of an agreed day until now no longer count, such as because their story was deleted
        """
        waiting = tuple(one if isinstance(one, WaitsInGame) else in_story(*one) for one in waits)
        self.story_meetings = ([] if called_off else self.story_meetings) + [one.waiting_id for one in waiting if one.day is not None]
        self.meetings.TakeStoryPeople(game_messages.write_news({}, GameNews(waiting=waiting, days_waits=days, story_meetings=tuple(self.story_meetings))))
        return self.ask()

    def ask(self) -> list[str]:
        """The game's next request for news. If somebody new waits, the script looks at once whether the player is there already"""
        request = game_messages.read_news_request(self.request())
        answers = [text for _, text in request.answers]
        assert [person.name for person, _ in request.answers] == list(self.meetings._waitNames)[:len(answers)]
        if self.meetings.next_try == 0.1:
            self.meetings.next_try = None
            self.meetings.OnUpdate()
        return answers

    def request(self) -> dict:
        request: dict = {}
        self.meetings.AddToNewsRequest(request)
        return request

    # --- What can be seen ---

    @property
    def place_here(self) -> str:
        return self.meetings.conversation.repository.storyPlaceHere

    @property
    def agreed(self) -> list[Meeting]:
        """What Mantella hears about the meetings from MeetAt"""
        return list(game_messages.read_news_request(self.request()).meetings)

    def stands(self, person: Person) -> bool:
        spot = self.meetings.SpotOf(person)
        held = [alias.reference for number, alias in self.meetings.aliases.items() if number <= 12]
        assert (person in held) is (spot is not None)
        return spot is not None and spot.cell == INN

    @property
    def journal(self) -> list[str]:
        return [self.texts[line] for line, is_shown in self.meetings.lines.items() if is_shown]


@pytest.fixture
def game() -> Game:
    return Game()


@pytest.fixture
def ysolda() -> Person:
    return Person("Ysolda", "Whiterun", (5.0, 6.0, 7.0))


AGREED, MISSED, NOTHING = 1, 2, 0


# --- Agreeing ---

def test_a_meeting_is_agreed_on(game, ysolda):
    game.agree(ysolda, days_from_now=1)
    assert game.notes == ["Ysolda will meet you at The Bannered Mare tomorrow at 8 PM."]
    assert game.events == ["Ysolda will meet Ado at The Bannered Mare tomorrow at 8 PM."]
    assert game.journal == ["Meet Ysolda at The Bannered Mare on the 18th of Last Seed at 8 PM"]
    assert game.meetings.aliases[25].reference is game.doors[INN] and game.meetings.is_active # Where the arrow leads. It only shows for an active quest
    assert ysolda.cell == "Whiterun" and not game.stands(ysolda) # She goes on with her day


@pytest.mark.parametrize("days,hour,when,date", [
    (0, 20, "today at 8 PM", "17th of Last Seed at 8 PM"), (0, 13, "today at 1 PM", "17th of Last Seed at 1 PM"), (1, 0, "tomorrow at midnight", "18th of Last Seed at midnight"),
    (0, 24, "tomorrow at midnight", "18th of Last Seed at midnight"), (1, 12, "tomorrow at noon", "18th of Last Seed at noon"), (4, 9, "in 4 days at 9 AM", "21st of Last Seed at 9 AM"),
    (5, 9, "in 5 days at 9 AM", "22nd of Last Seed at 9 AM"), (6, 9, "in 6 days at 9 AM", "23rd of Last Seed at 9 AM"), (14, 9, "in 14 days at 9 AM", "31st of Last Seed at 9 AM"),
    (15, 9, "in 15 days at 9 AM", "1st of Hearthfire at 9 AM"), (26, 9, "in 26 days at 9 AM", "12th of Hearthfire at 9 AM"), (45, 9, "in 45 days at 9 AM", "1st of Frostfall at 9 AM"),
    (150, 9, "in 150 days at 9 AM", "14th of Morning Star at 9 AM"), (196, 9, "in 196 days at 9 AM", "1st of First Seed at 9 AM")])
def test_the_time_in_words(game, ysolda, days, hour, when, date):
    game.agree(ysolda, days_from_now=days, hour=hour)
    assert game.notes == [f"Ysolda will meet you at The Bannered Mare {when}."]
    assert game.journal == [f"Meet Ysolda at The Bannered Mare on the {date}"]


def test_the_first_of_every_month(game, ysolda):
    """A year of the game, from the 17th of Last Seed"""
    days, dates = 15, []
    for month, length in [("Hearthfire", 30), ("Frostfall", 31), ("Sun's Dusk", 30), ("Evening Star", 31), ("Morning Star", 31), ("Sun's Dawn", 28), ("First Seed", 31),
                          ("Rain's Hand", 30), ("Second Seed", 31), ("Midyear", 30), ("Sun's Height", 31), ("Last Seed", 31)]:
        game.agree(ysolda, days_from_now=days, hour=9)
        dates.append((game.journal, [f"Meet Ysolda at The Bannered Mare on the 1st of {month} at 9 AM"]))
        days += length
    assert all(found == expected for found, expected in dates), dates


def test_the_script_listens_from_the_beginning(game):
    """In a new playthrough, no save is loaded"""
    assert game.meetings.mod_events == {f"Advanced_{comm_consts.ACTION_NPC_MEETAT}": "OnMeetAt", f"Action_{comm_consts.ACTION_NPC_CANCELTRAVEL}": "OnCancelTravel", "Added": "OnSomebodyJoined"}


def test_the_player_and_strangers_are_not_the_ones_who_wait(game, ysolda):
    """If the AI model names them"""
    game.agree(ysolda, source=["Ado", "Somebody Else", "Ysolda"])
    assert game.notes == ["Ysolda will meet you at The Bannered Mare today at 8 PM."] and len(game.journal) == 1


UNCLEAR = ("at The Bannered Mare: the day or the hour is not clear", "The time was not clear")


@pytest.mark.parametrize("values,note,why", [
    ({"place": "The Winking Skeever", "place_id": "", "place_succeeded": False}, "at The Winking Skeever: there is no building with that name", "There is no building called The Winking Skeever"),
    ({"place": "Old Mod Inn", "place_id": "Gone.esp:000801"}, "at Old Mod Inn: there is no building with that name", "There is no building called Old Mod Inn"), # The mod was removed since Mantella got the list
    ({"place": None, "place_id": "", "place_succeeded": False}, "at that place: there is no building with that name", "There is no building called "),
    ({"hour": -2}, *UNCLEAR), ({"days_from_now": None}, *UNCLEAR), ({"hour": 25}, *UNCLEAR), ({"days_from_now": -1}, *UNCLEAR),
    ({"days_from_now": None, "hour": None}, *UNCLEAR),
    ({"hour": 10}, "at The Bannered Mare today at 10 AM: that time is already over", "That time is already over")])
def test_no_meeting_is_agreed_on(game, ysolda, values, note, why):
    """The note says who, where and why. The AI model learns why, so the person can propose something else"""
    game.agree(ysolda, **values)
    assert game.notes == [f"Ysolda can't meet you {note}."] and game.events == [f"No meeting was agreed on. {why}."]
    assert game.journal == [] and game.meetings.next_look is None and not game.meetings.menus


@pytest.mark.parametrize("named,who", [
    (["Ysolda", "Mikael"], "Ysolda and Mikael"), (["Hulda", "Ado", "Ysolda", "Mikael"], "Hulda, Ysolda and Mikael"), (["Ado", "Mikael"], "Mikael"),
    (["Mikael", "Mikael"], "Mikael"), (["Somebody Else"], "Ysolda"), ([], "Ysolda")])
def test_the_note_names_everybody_who_cannot_come(game, ysolda, named, who):
    game.agree(ysolda, Person("Mikael", INN), Person("Hulda", INN), source=named, hour=10)
    assert game.notes == [f"{who} can't meet you at The Bannered Mare today at 10 AM: that time is already over."]


def test_right_away(game, ysolda):
    """They mean now, even if the hour has already begun"""
    game.now = 20.5 * HOUR
    game.agree(ysolda, hour=20)
    assert game.meetings.AgreementWith(ysolda) == AGREED
    game.wait(2.9) # Three hours from now, and not from eight
    game.go(INN)
    assert game.stands(ysolda)


def test_right_here_and_right_away(game):
    """Everybody is there already, and no loading screen comes"""
    hulda = Person("Hulda", INN)
    game.go(INN)
    game.agree(hulda, hour=12)
    assert game.stands(hulda) and hulda.moved_to == []


# --- Mantella has no list of places yet ---

NO_LIST = {"place_id": "", "place_succeeded": False, "places_missing": True}
NO_ANSWER = "Ysolda can't meet you at bannered mare yet: Mantella didn't answer. Ask once more."


def test_the_list_is_sent_and_the_meeting_agreed_on(game, ysolda):
    """The player only asks once"""
    started = game.real
    game.agree(ysolda, place="bannered mare", days_from_now=1, **NO_LIST)
    assert game.sent == [{comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_WORLDSTORIES_PLACES, comm_consts.KEY_WORLDSTORIES_PLACES: game.places,
                          comm_consts.KEY_WORLDSTORIES_HOLDNAMES: HOLD_LINES, comm_consts.KEY_WORLDSTORIES_PLACENAME: "bannered mare", comm_consts.KEY_WORLDSTORIES_PLACENUMBER: 7}]
    assert game.notes == ["Ysolda will meet you at The Bannered Mare tomorrow at 8 PM."] and game.events == ["Ysolda will meet Ado at The Bannered Mare tomorrow at 8 PM."]
    assert game.journal == ["Meet Ysolda at The Bannered Mare on the 18th of Last Seed at 8 PM"] and game.real - started < 0.5
    game.wait(32.1)
    game.go(INN)
    assert game.stands(ysolda) and game.talk(ysolda) == ["Ysolda and Ado meet here now, as they had agreed. Ysolda was waiting for Ado. Reason: To talk about the inn."]


@pytest.mark.parametrize("values,note", [
    ({"place": "Old Mill"}, "at Old Mill: there is no building with that name"), ({"place": None}, "at that place: there is no building with that name"),
    ({"hour": 30}, "at The Bannered Mare: the day or the hour is not clear"), ({"hour": 10}, "at The Bannered Mare today at 10 AM: that time is already over")])
def test_the_list_is_sent_but_no_meeting_is_possible(game, ysolda, values, note):
    game.agree(ysolda, **NO_LIST, **values)
    assert game.notes == [f"Ysolda can't meet you {note}."] and game.journal == [] and len(game.sent) == 1


def test_mantella_does_not_answer(game, ysolda):
    """Such as after it was closed. The next try works again, and an answer that comes too late changes nothing"""
    game.answer_takes = 11
    started = game.real
    game.agree(ysolda, place="bannered mare", **NO_LIST)
    assert game.notes == [NO_ANSWER] and game.events == ["No meeting was agreed on. They can agree on it again now."] and 9.9 < game.real - started < 10.3
    game.answer_takes, game.places = 1.5, [f"{JORRVASKR}|Jorrvaskr|Whiterun Hold|Whiterun"]
    game.agree(ysolda, place="jorrvaskr", **NO_LIST)
    assert game.notes[1:] == ["Ysolda will meet you at Jorrvaskr today at 8 PM."] and game.answers == []


def test_the_game_has_no_places_at_all(game, ysolda):
    game.places = []
    game.agree(ysolda, place="bannered mare", **NO_LIST)
    assert game.sent == [] and game.notes == [NO_ANSWER]
    game.meetings.SendPlaces()
    assert game.sent == []


def test_the_list_without_a_question(game):
    """After Mantella asked for it in the reply to the daily message"""
    game.meetings.SendPlaces()
    assert game.sent == [{comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_WORLDSTORIES_PLACES, comm_consts.KEY_WORLDSTORIES_PLACES: game.places,
                          comm_consts.KEY_WORLDSTORIES_HOLDNAMES: HOLD_LINES}]
    assert game_messages.read_hold_names(game.sent[0]) == {hold: f"Fürstentum {hold}" for hold in HOLD_NAMES}


def test_the_conversation_ends_before_the_answer(game, ysolda):
    game.meanwhile = game.end_talk
    game.agree(ysolda, **NO_LIST)
    assert game.notes == ["Ysolda will meet you at The Bannered Mare today at 8 PM."] and len(game.journal) == 1


def test_an_older_save_is_loaded_before_the_answer(game, ysolda):
    """The meeting isn't part of that save, so the answer has nothing to belong to"""
    game.meetings._placeNumber = 3
    game.meetings._isAskingForPlace = True
    game.meetings.OnGameLoaded()
    game.meetings.TakePlace({comm_consts.KEY_WORLDSTORIES_PLACENUMBER: 7, comm_consts.KEY_WORLDSTORIES_PLACEID: INN, comm_consts.KEY_WORLDSTORIES_PLACENAME: "The Bannered Mare"})
    assert not game.meetings._isPlaceAnswered and game.journal == [] and game.notes == []
    started = game.real
    game.agree(ysolda, **NO_LIST) # Nobody waits for a question from before
    assert len(game.journal) == 1 and game.real - started < 0.5


def test_two_people_agree_on_something_at_the_same_time(game, ysolda):
    """The second one asks once the first one has the answer"""
    mikael = Person("Mikael", "Whiterun")
    game.places.append(f"{JORRVASKR}|Jorrvaskr|Whiterun Hold|Whiterun")

    def first_is_done():
        game.meetings._isAskingForPlace = False
    game.meetings._isAskingForPlace, game.meanwhile = True, first_is_done
    game.agree(mikael, place="Jorrvaskr", **NO_LIST)
    assert game.sent and not game.meetings._isAskingForPlace and game.notes == ["Mikael will meet you at Jorrvaskr today at 8 PM."]
    game.meetings._isAskingForPlace = True # The other one never ends
    game.agree(ysolda, **NO_LIST)
    assert len(game.journal) == 2


def test_an_older_plugin(game, ysolda):
    game.version = (1 << 24) + (2 << 16)
    assert not game.meetings.CanMeet()
    game.agree(ysolda)
    assert game.notes == ["Ysolda can't meet you at The Bannered Mare: update the Mantella add-on in your game first."]
    assert game.events == ["No meeting was agreed on. They can't arrange it right now."] and game.journal == []


def test_a_new_time_replaces_the_old_one(game, ysolda):
    game.agree(ysolda)
    game.agree(ysolda, days_from_now=1, hour=9, place="Jorrvaskr", place_id=JORRVASKR)
    assert game.journal == ["Meet Ysolda at Jorrvaskr on the 18th of Last Seed at 9 AM"]
    game.wait(8.5)
    game.go(INN)
    assert not game.stands(ysolda) and game.meetings.AgreementWith(ysolda) == AGREED


def test_the_meeting_is_called_off_by_the_one_who_uses_the_action(game, ysolda):
    hulda = Person("Hulda", INN)
    game.agree(ysolda, hulda)
    game.meetings.OnCancelTravel(ysolda)
    assert game.notes[-1] == game.events[-1] == "The meeting at The Bannered Mare was called off."
    assert game.meetings.AgreementWith(ysolda) == NOTHING and game.meetings.AgreementWith(hulda) == AGREED and len(game.journal) == 1
    count = len(game.notes)
    game.meetings.OnCancelTravel(ysolda) # Nothing to call off
    game.meetings.OnCancelTravel(Person("Mikael", INN))
    assert len(game.notes) == count


def test_calling_off_without_any_meeting(game, ysolda):
    game.meetings.OnCancelTravel(ysolda)
    assert game.notes == [] and game.talk(ysolda) == []


def test_there_is_room_for_twelve(game):
    people = [Person(f"Guard {i}", "Whiterun") for i in range(13)]
    for person in people:
        game.agree(person)
    assert len(game.journal) == 12 and game.notes[-1] == "Guard 12 can't meet you at The Bannered Mare: you already have 12 meetings."
    game.wait(24)
    assert game.journal == [] and game.meetings.AgreementWith(people[0]) == MISSED
    game.agree(people[12]) # Now somebody who waited in vain is forgotten
    assert game.meetings.AgreementWith(people[12]) == AGREED and game.meetings.AgreementWith(people[0]) == NOTHING


# --- The meeting ---

def test_she_is_there_when_the_player_comes_in_and_back_when_they_leave(game, ysolda):
    game.agree(ysolda)
    game.wait(9)
    assert ysolda.cell == "Whiterun" # Nobody is moved while the player isn't there
    game.go(INN)
    assert game.stands(ysolda) and ysolda.moved_to == [(INN, (100.0, 0.0, 0.0))] # At once, not through the door
    assert game.meetings.SpotOf(ysolda).angle == 90.0 and ysolda.looks_what_to_do == 1
    assert game.talk(ysolda) == ["Ysolda and Ado meet here now, as they had agreed. Ysolda was waiting for Ado. Reason: To talk about the inn."]
    assert game.journal == []
    game.end_talk()
    assert game.talk(ysolda) == [] and game.stands(ysolda) # Only told once, and she stays until the player leaves
    game.go("Whiterun")
    assert not game.stands(ysolda) and (ysolda.cell, ysolda.position) == ("Whiterun", (5.0, 6.0, 7.0)) and ysolda.looks_what_to_do == 2
    assert not game.meetings.menus and game.meetings.next_look is None # Nothing is asked of the game any more
    assert not game.meetings.IsSomebodyExpected() and all(alias.reference is None for alias in game.meetings.aliases.values()) # There is room for others
    game.wait(48)
    game.go(INN)
    assert not game.stands(ysolda) and game.talk(ysolda) == []


def test_nobody_is_there_too_early_or_too_late(game, ysolda):
    game.agree(ysolda)
    game.wait(7)
    game.go(INN)
    assert not game.stands(ysolda)
    game.go("Whiterun")
    game.wait(4.1)
    game.go(INN)
    assert not game.stands(ysolda) and game.meetings.AgreementWith(ysolda) == MISSED


def test_she_comes_in_through_the_door_if_the_player_is_there_already(game, ysolda):
    game.agree(ysolda)
    game.go(INN)
    game.wait(8.1)
    assert game.stands(ysolda) and ysolda.moved_to == [(INN, (10.0, 0.0, 0.0))]
    assert game.meetings.SpotOf(ysolda).position == (100.0, 0.0, 0.0) # Where she walks to


def test_somebody_who_lives_there(game):
    """She is on her spot too when the player comes in, and goes on with her day from there"""
    hulda = Person("Hulda", INN, (700.0, 0.0, 0.0))
    game.agree(hulda)
    game.wait(8.1)
    game.go(INN)
    assert game.stands(hulda) and hulda.moved_to == [(INN, (100.0, 0.0, 0.0))] and game.meetings.next_try is None
    game.go("Whiterun")
    assert not game.stands(hulda) and len(hulda.moved_to) == 1 and hulda.cell == INN


@pytest.fixture
def hulda(game) -> Person:
    """The player is in her inn when the time begins, and she is at the other end of the room"""
    hulda = Person("Hulda", INN, (700.0, 0.0, 0.0))
    game.go(INN)
    game.agree(hulda, hour=13)
    game.wait(1.1)
    assert game.stands(hulda) and hulda.moved_to == []
    return hulda


def test_she_walks_to_her_spot(game, hulda):
    """She isn't moved in front of the player if she gets there by herself"""
    hulda.position = (400.0, 0.0, 0.0)
    game.try_again()
    hulda.position = (150.0, 0.0, 0.0) # Others are in the way
    game.try_again()
    assert hulda.moved_to == [] and game.meetings.next_try is None


def test_she_does_not_get_to_her_spot(game, hulda):
    """It happened in the game: she had the way there, but stayed in the middle of the room"""
    game.try_again()
    assert hulda.moved_to == []
    game.try_again()
    assert hulda.moved_to == [(INN, (100.0, 0.0, 0.0))] and hulda.looks_what_to_do == 2 and game.meetings.next_try is None


def test_somebody_from_elsewhere_does_not_get_away_from_the_door(game, ysolda):
    game.arrival = (900.0, 0.0, 0.0)
    game.agree(ysolda)
    game.go(INN)
    game.wait(8.1)
    assert ysolda.position == (900.0, 0.0, 0.0)
    game.try_again()
    game.try_again()
    assert ysolda.position == (100.0, 0.0, 0.0) and game.meetings.next_try is None
    game.go("Whiterun")
    assert ysolda.position == (5.0, 6.0, 7.0)


def test_she_is_busy_on_the_way(game, hulda):
    hulda.reason = "in combat"
    for _ in range(4):
        game.try_again()
    assert hulda.moved_to == []
    hulda.reason = "asleep"
    game.try_again()
    assert hulda.position == (100.0, 0.0, 0.0) and game.meetings.next_try is None


@pytest.mark.parametrize("reason", ["dead", "disabled", "gone", "follows"])
def test_something_happens_to_her_on_the_way(game, hulda, reason):
    """Nobody looks for her again and again"""
    game.try_again()
    hulda.follows, hulda.is_dead, hulda.reason = reason == "follows", reason == "dead", "" if reason == "follows" else reason
    game.try_again()
    assert hulda.moved_to == [] and game.meetings.next_try is None


def test_the_player_talks_to_her_on_the_way(game, hulda):
    """Then she stays with the player"""
    game.talk(hulda)
    game.try_again()
    assert hulda.moved_to == [] and game.meetings.next_try is None


def test_the_player_leaves_while_she_is_on_the_way(game, hulda):
    game.go("Whiterun")
    game.try_again()
    assert not game.stands(hulda) and hulda.moved_to == [] and game.meetings.next_try is None


def test_a_save_from_while_she_was_on_the_way(game, hulda):
    """The real time begins anew with the game, so what was left of her time doesn't count"""
    game.real = 5.0
    game.meetings.OnGameLoaded()
    assert hulda.position == (100.0, 0.0, 0.0) and len(hulda.moved_to) == 1


def test_the_player_comes_back_in_time(game, ysolda):
    game.agree(ysolda)
    game.wait(8.1)
    for _ in range(3):
        game.go(INN)
        assert game.stands(ysolda)
        game.go("Whiterun")
        assert not game.stands(ysolda) and ysolda.position == (5.0, 6.0, 7.0) and len(game.journal) == 1
    game.wait(3)
    assert game.meetings.AgreementWith(ysolda) == MISSED


def test_several_people_stand_next_to_each_other(game, ysolda):
    mikael, hulda = Person("Mikael", "Whiterun"), Person("Hulda", INN)
    game.agree(ysolda, mikael)
    game.agree(hulda)
    game.wait(8.1)
    game.go(INN)
    assert [game.meetings.SpotOf(person).position[0] for person in (ysolda, mikael, hulda)] == [100.0, 200.0, 300.0]
    told = game.talk(ysolda, mikael)
    assert len(told) == 2 and told[0].startswith("Ysolda and Ado meet here now") and told[1].startswith("Mikael and Ado meet here now")
    assert len(game.journal) == 1 # Hulda is still waiting


def test_no_room_left(game, ysolda):
    game.room = 1
    mikael = Person("Mikael", "Whiterun")
    game.agree(ysolda, mikael)
    game.wait(8.1)
    game.go(INN)
    assert game.stands(mikael) and game.meetings.SpotOf(mikael).position == (10.0, 0.0, 0.0)


@pytest.mark.parametrize("loading,x", [(1, 100.0), (6, 100.0), (50, 10.0)])
def test_the_place_is_still_loading(game, ysolda, loading, x):
    """She stands in the door if it takes too long"""
    game.agree(ysolda)
    game.wait(8.1)
    game.loading = loading
    game.go(INN)
    assert game.stands(ysolda) and game.meetings.SpotOf(ysolda).position == (x, 0.0, 0.0)


def test_the_player_leaves_while_somebody_is_brought(game, ysolda):
    """The script looks again once it is done, and not twice at the same time"""
    game.agree(ysolda)
    game.wait(8.1)
    game.loading = 1

    def leave():
        game.go("Whiterun")
        assert ysolda.moved_to == [] # Still the first look
    game.meanwhile = leave
    game.go(INN)
    assert not game.stands(ysolda) and (ysolda.cell, ysolda.position) == ("Whiterun", (5.0, 6.0, 7.0)) and game.meetings.AgreementWith(ysolda) == AGREED


def test_the_time_runs_out_while_the_player_is_there(game, ysolda):
    """She stays, and the meeting is only missed once the player has left without a word"""
    game.agree(ysolda)
    game.wait(10)
    game.go(INN)
    game.wait(3)
    assert game.stands(ysolda) and game.meetings.AgreementWith(ysolda) == AGREED
    assert "meet here now" in game.talk(ysolda)[0]


def test_the_player_was_there_but_did_not_talk_to_her(game, ysolda):
    game.agree(ysolda)
    game.wait(10)
    game.go(INN)
    game.wait(3)
    game.go("Whiterun")
    assert ysolda.position == (5.0, 6.0, 7.0) and game.meetings.AgreementWith(ysolda) == MISSED and game.journal == []


def test_another_building_does_not_count(game, ysolda):
    game.agree(ysolda)
    game.wait(8.1)
    game.go(JORRVASKR)
    assert not game.stands(ysolda) and game.talk(ysolda) == [] and game.meetings.AgreementWith(ysolda) == AGREED


def test_a_conversation_that_has_begun_before_the_time(game):
    hulda = Person("Hulda", INN)
    game.agree(hulda)
    game.go(INN)
    assert game.talk(hulda) == [] # Still to come
    game.wait(8.1)
    assert "meet here now" in game.events[-1] and game.journal == []


# --- Missed ---

def test_a_missed_meeting_is_told_at_the_next_talk(game, ysolda):
    game.agree(ysolda)
    game.wait(12)
    assert game.notes[-1] == "Ysolda waited for you at The Bannered Mare." and game.journal == [] and game.meetings.aliases[25].reference is None
    assert ysolda.moved_to == [] and not game.stands(ysolda)
    game.wait(24 * 30)
    assert game.talk(Person("Mikael", INN)) == [] and game.talk(ysolda, with_player=False) == []
    assert game.talk(ysolda) == ["Ysolda waited for Ado at The Bannered Mare, as they had agreed, but Ado did not come to talk to Ysolda. Reason: To talk about the inn."]
    game.end_talk()
    assert game.talk(ysolda) == [] and not game.meetings.menus


def test_the_player_joins_last(game, ysolda):
    """As in NPC Events"""
    game.agree(ysolda)
    game.wait(12)
    game.talking = [ysolda]
    game.meetings.OnSomebodyJoined(ysolda)
    assert len(game.events) == 1
    game.talking.append(game.player)
    game.meetings.OnSomebodyJoined(game.player)
    assert "waited for Ado" in game.events[-1]


def test_without_a_reason(game, ysolda):
    game.agree(ysolda, reason=None)
    game.wait(12)
    assert game.talk(ysolda)[0].endswith("did not come to talk to Ysolda.")


def test_a_new_meeting_after_a_missed_one(game, ysolda):
    game.agree(ysolda)
    game.wait(12)
    game.agree(ysolda)
    assert game.meetings.AgreementWith(ysolda) == AGREED and len(game.journal) == 1
    game.wait(21)
    game.go(INN)
    assert game.stands(ysolda)


# --- Somebody can't come ---

@pytest.mark.parametrize("reason", ["dead", "disabled", "gone"])
def test_somebody_who_is_no_longer_there(game, ysolda, reason):
    game.agree(ysolda)
    ysolda.reason, ysolda.is_dead = reason, reason == "dead"
    game.wait(8.1)
    game.go(INN)
    assert not game.stands(ysolda) and ysolda.moved_to == [] and game.journal == [] and game.meetings.AgreementWith(ysolda) == NOTHING
    assert game.meetings.next_try is None and game.meetings.next_look is None # Nobody is waited for any more


def test_somebody_dies_before_and_the_player_does_not_come(game, ysolda):
    game.agree(ysolda)
    ysolda.is_dead = True
    game.wait(12)
    assert game.journal == [] and not any("waited" in note for note in game.notes)


@pytest.mark.parametrize("reason", ["in combat", "in a scene", "hostile to the player", "in game dialogue with the player", "unconscious", "bleeding out"])
def test_somebody_who_cannot_come_right_now(game, ysolda, reason):
    game.agree(ysolda)
    game.wait(8.1)
    ysolda.reason = reason
    game.go(INN)
    assert not game.stands(ysolda)
    game.try_again()
    assert not game.stands(ysolda)
    ysolda.reason = ""
    game.try_again()
    assert game.stands(ysolda) and ysolda.moved_to == [(INN, (10.0, 0.0, 0.0))] and game.meetings.next_try is None


def bard(game: Game) -> Person:
    """Mikael, who lives in the inn, has agreed to meet the player there, and the meeting has begun"""
    mikael = Person("Mikael", INN, (300.0, 0.0, 0.0))
    mikael.is_bard, mikael.songs = True, game.songs
    game.agree(mikael)
    game.wait(8.1)
    return mikael


def test_a_bard_stops_performing_for_a_meeting(game):
    """Every time the player comes in, the game lets him begin anew"""
    mikael = bard(game)
    for _ in range(2):
        game.songs.play(mikael)
        game.go(INN)
        assert game.stands(mikael) and game.songs.bard is None
        game.try_again()
        assert game.stands(mikael) and game.meetings.next_try is None
        game.go("Whiterun")


def test_a_bard_begins_to_perform_after_the_player_has_come_in(game):
    mikael = bard(game)
    game.go(INN)
    assert game.stands(mikael)
    game.songs.play(mikael)
    game.try_again()
    assert game.stands(mikael) and game.songs.bard is None and game.meetings.next_try is None


def test_a_bard_nobody_waits_for_goes_on(game, ysolda):
    sven = Person("Sven", INN)
    sven.is_bard, sven.songs = True, game.songs
    game.songs.play(sven)
    game.agree(ysolda)
    game.wait(8.1)
    game.go(INN)
    assert game.stands(ysolda) and game.songs.bard is sven and game.songs.sung == 1 and game.meetings.next_try is None


def test_a_bard_in_a_scene_of_a_quest_is_not_disturbed(game):
    mikael = bard(game)
    scene = SimpleNamespace(GetOwningQuest=lambda: "a quest", Stop=lambda: pytest.fail("The scene was stopped"))
    mikael.GetCurrentScene = lambda: scene
    game.go(INN)
    game.try_again()
    assert not game.stands(mikael)
    mikael.GetCurrentScene = lambda: None
    game.try_again()
    assert game.stands(mikael)


@pytest.mark.parametrize("script, right, wrong, test", [
    ("checks", "songs.StopAllSongs()", "npc.GetCurrentScene().Stop()", test_a_bard_stops_performing_for_a_meeting),
    ("meetings", "MantellaActorChecks.StopPerforming(person, waitsUntilOver = true) ; A bard's song\n        reason = MantellaActorChecks.UnavailableReasonInOneCall(person)", "true\n        reason = \"\"", test_a_bard_in_a_scene_of_a_quest_is_not_disturbed),
    ("meetings", 'reason == "in a scene" && MantellaActorChecks', 'reason == "" && MantellaActorChecks', test_a_bard_stops_performing_for_a_meeting),
    ("meetings", "< _arrivedAt + 8.0 && IsBard(person)", "< _arrivedAt", test_a_bard_begins_to_perform_after_the_player_has_come_in),
])
def test_a_mistake_about_bards_is_noticed(monkeypatch, script, right, wrong, test):
    if script == "checks":
        monkeypatch.setattr(Game, "mistakes_in_checks", {right: wrong})
    game = Game({right: wrong} if script == "meetings" else None)
    with pytest.raises((AssertionError, pytest.fail.Exception)):
        test(game)


def test_it_is_not_the_players_fault(game, ysolda):
    game.agree(ysolda)
    game.wait(8.1)
    ysolda.reason = "in combat"
    game.go(INN)
    game.go("Whiterun")
    game.meetings.next_try = None
    game.wait(4)
    assert game.meetings.AgreementWith(ysolda) == NOTHING and game.journal == [] and game.talk(ysolda) == []


def test_a_new_time_after_somebody_could_not_come(game, ysolda):
    """The next meeting counts by itself"""
    game.agree(ysolda)
    game.wait(8.1)
    ysolda.reason = "in combat"
    game.go(INN)
    game.go("Whiterun")
    ysolda.reason, game.meetings.next_try = "", None
    game.agree(ysolda, days_from_now=1)
    game.wait(28)
    assert game.meetings.AgreementWith(ysolda) == MISSED


def test_nobody_is_tried_again_after_the_player_has_left(game, ysolda):
    game.agree(ysolda)
    game.wait(8.1)
    ysolda.reason = "in combat"
    game.go(INN)
    game.go("Whiterun")
    game.try_again()
    assert game.meetings.next_try is None


def test_somebody_asleep_is_woken(game, ysolda):
    game.agree(ysolda)
    game.wait(8.1)
    ysolda.reason = "asleep"
    game.go(INN)
    assert game.stands(ysolda)


def test_a_follower_comes_along_anyway(game, ysolda):
    ysolda.follows = True
    game.agree(ysolda)
    game.wait(8.1)
    ysolda.cell = INN
    game.go(INN)
    assert not game.stands(ysolda) and ysolda.moved_to == [] and game.meetings.next_try is None
    assert "meet here now" in game.talk(ysolda)[0] and game.journal == []


def test_a_follower_never_waited(game, ysolda):
    ysolda.follows = True
    game.agree(ysolda)
    game.wait(8.1)
    game.go(INN)
    game.wait(4)
    assert game.meetings.AgreementWith(ysolda) == NOTHING and game.talk(ysolda) == []


def test_somebody_who_leaves_with_the_player_is_not_put_back(game, ysolda):
    game.agree(ysolda)
    game.wait(8.1)
    game.go(INN)
    game.talk(ysolda)
    game.end_talk()
    ysolda.follows, ysolda.cell, ysolda.position = True, "Whiterun", (9.0, 9.0, 9.0)
    game.go("Whiterun")
    assert not game.stands(ysolda) and ysolda.position == (9.0, 9.0, 9.0)


def test_somebody_dies_at_the_meeting(game, ysolda):
    game.agree(ysolda)
    game.wait(8.1)
    game.go(INN)
    ysolda.is_dead = True
    game.go("Whiterun")
    game.wait(4)
    assert ysolda.cell == INN and game.journal == [] and game.meetings.AgreementWith(ysolda) == NOTHING


# --- Agreeing again at the meeting ---

def test_the_next_meeting_is_agreed_on_at_this_one(game, ysolda):
    """She stays until the player leaves, and is put back. The next one begins from there"""
    game.agree(ysolda)
    game.wait(8.1)
    game.go(INN)
    game.talk(ysolda)
    game.agree(ysolda, days_from_now=1, hour=9, place="Jorrvaskr", place_id=JORRVASKR)
    assert game.stands(ysolda) and len(game.journal) == 1
    game.go("Whiterun")
    assert ysolda.position == (5.0, 6.0, 7.0) and len(game.journal) == 1
    game.wait(13)
    game.go(JORRVASKR)
    assert ysolda.cell == JORRVASKR
    game.go("Whiterun")
    assert ysolda.position == (5.0, 6.0, 7.0)


# --- Saves ---

def test_loading_a_save_writes_the_lines_again(game, ysolda):
    """The texts aren't kept in saves, and neither is what the script listens to"""
    game.agree(ysolda)
    game.texts.clear()
    game.meetings.menus.clear()
    game.meetings.mod_events.clear()
    game.real = 5.0 # The game was started again
    game.meetings.OnGameLoaded()
    assert game.journal == ["Meet Ysolda at The Bannered Mare on the 17th of Last Seed at 8 PM"] and game.meetings.menus == {"Loading Menu"}
    assert set(game.meetings.mod_events) == {f"Advanced_{comm_consts.ACTION_NPC_MEETAT}", f"Action_{comm_consts.ACTION_NPC_CANCELTRAVEL}", "Added"}
    game.wait(8.1)
    game.go(INN)
    assert game.stands(ysolda) and ysolda.moved_to == [(INN, (100.0, 0.0, 0.0))]


def test_loading_a_save_from_the_middle_of_a_meeting(game, ysolda):
    game.agree(ysolda)
    game.wait(8.1)
    game.go(INN)
    game.meetings._isLooking = True # The save was made during a look
    game.meetings.OnGameLoaded()
    assert game.stands(ysolda) and len(ysolda.moved_to) == 1
    game.go("Whiterun")
    assert not game.stands(ysolda) and ysolda.position == (5.0, 6.0, 7.0)


def test_the_time_begins_a_while_after_a_save_was_loaded_there(game, ysolda):
    """The real time begins anew with the game, and she still comes in through the door"""
    game.agree(ysolda)
    game.go(INN)
    game.real = 5.0
    game.meetings.OnGameLoaded()
    game.wait(8.1)
    assert game.stands(ysolda) and ysolda.moved_to == [(INN, (10.0, 0.0, 0.0))]


def test_a_save_from_before_mantella_had_meetings(game):
    game.meetings.is_running = False
    game.meetings.OnGameLoaded()
    assert game.meetings.is_running and not game.meetings.menus and game.meetings.next_look is None


def test_a_mod_with_the_place_was_removed(game, ysolda):
    game.agree(ysolda)
    game.meetings.aliases[25].reference = None
    game.wait(8.1)
    game.go(INN)
    assert not game.stands(ysolda)
    game.wait(4)
    assert game.journal == []


def test_everything_is_closed(game, ysolda):
    mikael = Person("Mikael", "Whiterun")
    game.agree(ysolda)
    game.agree(mikael, days_from_now=3)
    game.wait(8.1)
    game.go(INN)
    game.meetings.CloseAll()
    assert not game.stands(ysolda) and game.journal == [] and game.meetings.next_look is None and not game.meetings.IsSomebodyExpected()
    game.meetings.CloseAll()


# --- Waiting because of a story ---

@pytest.fixture
def jon(game) -> Person:
    """He waits for the player at the Bannered Mare. The player is somewhere else"""
    jon = game.known["Jon"] = Person("Jon", "Whiterun", (5.0, 6.0, 7.0))
    assert game.hear(("Jon", INN)) == ["brought"]
    return jon


def test_somebody_from_a_story_waits(game, jon):
    assert game.journal == ["Meet Jon at The Bannered Mare"] and game.meetings.aliases[25].reference is game.doors[INN] and game.meetings.is_active
    assert jon.moved_to == [] and not game.stands(jon) and game.place_here == "" # He goes on with his day
    game.go(INN)
    assert game.stands(jon) and jon.moved_to == [(INN, (100.0, 0.0, 0.0))] and game.place_here == INN
    assert game.talk(jon) == [] and len(game.journal) == 1 # Mantella tells the conversation, and says when it is over
    game.end_talk()
    assert game.hear() == [] and game.journal == [] and game.stands(jon) # He stays until the player leaves
    assert game.place_here == INN
    game.go("Whiterun")
    assert not game.stands(jon) and (jon.cell, jon.position) == ("Whiterun", (5.0, 6.0, 7.0)) and game.place_here == ""
    assert not game.meetings.menus and game.meetings.next_look is None and not game.meetings.IsSomebodyExpected()
    assert game.notes == game.events == [] and game.changes == 0 and all(alias.reference is None for alias in game.meetings.aliases.values())


def test_a_story_has_no_hour_and_waits_until_mantella_says_so(game, jon):
    assert game.meetings.next_look is None
    game.wait(24 * 100)
    for _ in range(2):
        game.go(INN)
        assert game.stands(jon)
        game.go("Whiterun")
        assert not game.stands(jon) and len(game.journal) == 1
    assert game.hear() == [] and game.journal == [] and game.notes == []
    game.go(INN)
    assert not game.stands(jon) and game.place_here == ""


def test_the_player_is_at_the_place_when_the_waiting_begins(game):
    """No loading screen comes. He comes in through the door, and somebody who lives there walks to their spot"""
    jon, hulda = Person("Jon", "Whiterun"), Person("Hulda", INN, (700.0, 0.0, 0.0))
    game.known = {"Jon": jon, "Hulda": hulda}
    game.go(INN)
    game.real += 60
    assert game.hear(("Jon", INN), ("Hulda", INN)) == ["brought", "brought"]
    assert game.stands(jon) and jon.moved_to == [(INN, (10.0, 0.0, 0.0))] and game.stands(hulda) and hulda.moved_to == [] and game.place_here == INN


def test_several_people_from_stories_wait(game, jon):
    game.known["Ysolda"] = ysolda = Person("Ysolda", "Whiterun")
    game.known["Farkas"] = farkas = Person("Farkas", "Whiterun")
    assert game.hear(("Jon", INN), ("Olfrid", INN), ("Ysolda", INN), ("Farkas", JORRVASKR)) == ["brought", "missing", "brought", "brought"]
    assert game.journal == ["Meet Jon at The Bannered Mare", "Meet Ysolda at The Bannered Mare", "Meet Farkas at Jorrvaskr"]
    game.go(INN)
    assert [game.meetings.SpotOf(person).position[0] for person in (jon, ysolda)] == [100.0, 200.0] and farkas.moved_to == []
    assert game.hear(("Ysolda", INN), ("Farkas", JORRVASKR)) == ["brought", "brought"]
    assert game.journal == ["Meet Ysolda at The Bannered Mare", "Meet Farkas at Jorrvaskr"]
    game.go(JORRVASKR)
    assert farkas.cell == JORRVASKR and jon.cell == ysolda.cell == "Whiterun" and game.place_here == JORRVASKR


def test_somebody_the_game_finds_later(game):
    """The player comes near the place where they live. The game tries again with every request"""
    assert game.hear(("Jon", INN)) == ["missing"] and game.journal == [] and game.meetings.DoesStoryWait()
    game.known["Jon"] = Person("Jon", "Whiterun")
    assert game.ask() == ["brought"] and len(game.journal) == 1


@pytest.mark.parametrize("cell,place", [(INN, "The Bannered Mare"), ("Whiterun", "Whiterun")])
@pytest.mark.parametrize("waits_at", ["", "Gone.esp:000801"])
def test_somebody_who_is_not_brought_anywhere(game, cell, place, waits_at):
    """No place was named, or it has no door. The arrow leads to them, and nobody moves them"""
    jon = game.known["Jon"] = Person("Jon", cell)
    assert game.hear(("Jon", waits_at)) == [f"at|{place}"]
    assert len(game.journal) == 1 and game.meetings.aliases[25].reference is jon and not game.meetings.menus and game.meetings.next_try is None
    game.go(cell)
    game.wait(48)
    assert not game.stands(jon) and jon.moved_to == [] and game.place_here == "" and len(game.journal) == 1
    assert game.hear() == [] and game.journal == [] and not game.meetings.IsSomebodyExpected()


def test_where_somebody_is_whom_the_game_has_not_loaded(game):
    """The place they were put in by the maker of the game counts, or none at all"""
    jon = game.known["Jon"] = Person("Jon", "Whiterun")
    jon.location, jon.home = None, SimpleNamespace(GetName=lambda: "Riverwood")
    assert game.hear(("Jon", "")) == ["at|Riverwood"]
    jon.home = None
    assert game.ask() == ["at|"]


@pytest.mark.parametrize("reason", ["dead", "disabled", "gone"])
def test_somebody_from_a_story_is_no_longer_there(game, jon, reason):
    """Noticed when the player comes in. Mantella hears of it with a new request, and nothing goes round in circles"""
    jon.reason, jon.is_dead = reason, reason == "dead"
    game.go(INN)
    assert jon.moved_to == [] and game.journal == [] and game.changes == 1
    assert game.ask() == ["missing"] == game.ask() and game.changes == 1 and game.journal == [] and game.meetings.next_try is None


def test_somebody_from_a_story_dies_before_the_player_comes(game, jon):
    jon.is_dead = True
    assert game.ask() == ["missing"] and game.journal == [] and game.changes == 0


def test_somebody_from_a_story_cannot_come_right_now(game, jon):
    jon.reason = "in combat"
    assert game.ask() == ["brought"]
    game.go(INN)
    assert not game.stands(jon) and game.place_here == INN
    jon.reason = ""
    game.try_again()
    assert game.stands(jon) and game.changes == 0


def test_somebody_from_a_story_follows_the_player(game, jon):
    """They come along anyway. A conversation there counts like the meeting"""
    jon.follows, jon.cell = True, INN
    game.go(INN)
    assert not game.stands(jon) and jon.moved_to == [] and game.place_here == INN and len(game.journal) == 1
    game.go("Whiterun")
    assert game.place_here == ""


def test_a_conversation_that_has_begun_before_somebody_waits(game):
    """The game tells it nothing: Mantella does"""
    jon = game.known["Jon"] = Person("Jon", INN)
    game.go(INN)
    game.talk(jon)
    game.hear(("Jon", INN))
    assert game.events == [] and len(game.journal) == 1


def test_the_same_news_again_show_nothing_new(game, jon):
    game.go(INN)
    for _ in range(3):
        assert game.hear(("Jon", INN)) == ["brought"] and game.meetings.next_try is None
    assert game.meetings.lines_shown == 1 and len(jon.moved_to) == 1


def test_the_story_waits_somewhere_else_now(game, jon):
    """A step was written again"""
    assert game.hear(("Jon", JORRVASKR)) == ["brought"] and game.journal == ["Meet Jon at Jorrvaskr"]
    game.go(INN)
    assert not game.stands(jon) and game.place_here == ""
    game.go(JORRVASKR)
    assert jon.cell == JORRVASKR and game.place_here == JORRVASKR


def test_the_story_waits_somewhere_else_while_they_stand_there(game, jon):
    """They stay until the player leaves"""
    game.go(INN)
    game.hear(("Jon", JORRVASKR))
    assert game.stands(jon)
    game.go("Whiterun")
    assert not game.stands(jon) and jon.position == (5.0, 6.0, 7.0)
    game.go(JORRVASKR)
    assert jon.cell == JORRVASKR


def test_the_action_cancel_travel_does_not_end_the_waiting(game, jon):
    game.meetings.OnCancelTravel(jon)
    assert len(game.journal) == 1 and game.notes == game.events == [] and game.changes == 0


def test_there_is_no_room_for_somebody_from_a_story(game):
    for i in range(12):
        game.agree(Person(f"Guard {i}", "Whiterun"), days_from_now=i)
    game.known["Jon"] = Person("Jon", "Whiterun")
    assert game.hear(("Jon", INN)) == ["missing"] and len(game.journal) == 12
    game.wait(12) # The first one has waited in vain, and makes room
    assert game.ask() == ["brought"] and "Meet Jon at The Bannered Mare" in game.journal


# --- A story, and a meeting from MeetAt with the same person ---

def test_what_they_agreed_on_with_the_player_comes_first(game, jon):
    """The line in the journal says the time. Once that is over, they wait because of the story again if it still does"""
    game.agree(jon)
    assert game.journal == ["Meet Jon at The Bannered Mare on the 17th of Last Seed at 8 PM"] and game.changes == 1
    assert game.ask() == ["brought"] and len(game.journal) == 1
    game.go(INN)
    assert not game.stands(jon)
    game.wait(8.1)
    assert game.stands(jon) and game.place_here == INN
    assert "meet here now" in game.talk(jon)[0] and game.changes == 2
    game.end_talk()
    assert game.ask() == ["brought"] and game.journal == ["Meet Jon at The Bannered Mare"] and game.stands(jon)
    assert game.hear() == [] and game.journal == []


def test_they_have_agreed_on_a_meeting_before(game):
    jon = game.known["Jon"] = Person("Jon", "Whiterun")
    game.agree(jon, days_from_now=1)
    assert game.hear(("Jon", JORRVASKR)) == ["brought"] and game.journal == ["Meet Jon at The Bannered Mare on the 18th of Last Seed at 8 PM"]
    game.wait(36)
    assert game.notes[-1] == "Jon waited for you at The Bannered Mare."
    assert game.ask() == ["brought"] and game.journal == ["Meet Jon at Jorrvaskr"]


def test_the_story_does_not_end_a_meeting(game, ysolda):
    game.known["Ysolda"] = ysolda
    game.agree(ysolda)
    assert game.hear() == [] and len(game.journal) == 1
    assert game.hear(("Ysolda", INN)) == ["brought"] and game.hear() == [] and len(game.journal) == 1


# --- What Mantella hears about the meetings from MeetAt ---

def test_mantella_hears_about_each_meeting(game, ysolda):
    assert game.request() == {} and game.agreed == []
    mikael = Person("Mikael", INN)
    ysolda.ids = 0x13BAE, 0xFE001802 - 2 ** 32 # Added by a small mod, whose numbers are negative in scripts
    game.agree(ysolda, reason="To sell | buy a mammoth tusk.")
    game.agree(mikael, days_from_now=2, place="Jorrvaskr", place_id=JORRVASKR, reason=None)
    assert game.changes == 2
    by_ysolda = PersonRef.of("Ysolda", "00013BAE", "FE001802")
    assert game.agreed == [Meeting(by_ysolda, "The Bannered Mare", "To sell | buy a mammoth tusk.", was_missed=False, day=0),
                           Meeting(PersonRef.of("Mikael", "0001A66E", "0001A670"), "Jorrvaskr", "", was_missed=False, day=2)]
    game.wait(12)
    assert game.changes == 3 and [(meeting.person.name, meeting.was_missed) for meeting in game.agreed] == [("Ysolda", True), ("Mikael", False)]
    game.talk(ysolda) # Now she has told the player
    game.end_talk()
    assert game.changes == 4 and [meeting.person.name for meeting in game.agreed] == ["Mikael"]
    game.meetings.OnCancelTravel(mikael)
    assert game.changes == 5 and game.agreed == [] and game.request() == {}


def test_mantella_hears_when_nobody_waited_after_all(game, ysolda):
    ysolda.follows = True
    game.agree(ysolda)
    game.wait(8.1)
    game.go(INN)
    game.wait(4)
    assert game.changes == 2 and game.agreed == []


def test_nothing_is_told_when_no_meeting_was_agreed_on(game, ysolda):
    game.agree(ysolda, hour=10)
    game.meetings.OnCancelTravel(ysolda)
    assert game.agreed == [] and game.request() == {}


# --- The place, for the conversations ---

def test_the_place_is_known_before_anybody_is_brought(game, jon):
    """Bringing somebody can take a few seconds, and the player may talk to somebody who lives there meanwhile"""
    game.loading, seen = 2, []
    game.meanwhile = lambda: seen.append(game.place_here)
    game.go(INN)
    assert seen == [INN]


def test_the_place_of_a_meeting_is_gone_with_it(game, ysolda):
    game.agree(ysolda)
    game.go(INN)
    assert game.place_here == "" # Too early
    game.wait(8.1)
    assert game.place_here == INN
    game.go("Whiterun")
    assert game.place_here == ""


# --- Stories and saves ---

def test_a_save_in_which_somebody_waits(game, jon):
    game.texts.clear()
    game.meetings.menus.clear()
    game.real = 5.0
    game.meetings.OnGameLoaded()
    assert game.journal == ["Meet Jon at The Bannered Mare"] and game.meetings.menus == {"Loading Menu"} and game.meetings.DoesStoryWait()
    game.go(INN)
    assert game.stands(jon)
    game.meetings.OnGameLoaded()
    assert game.stands(jon) and game.place_here == INN and len(jon.moved_to) == 1
    assert game.hear() == [] and not game.meetings.DoesStoryWait() # Mantella says that the story has gone on since


def test_a_save_from_before_stories_waited_for_the_player(game, ysolda):
    """It has a meeting from MeetAt, and the lists of that time"""
    game.agree(ysolda)
    game.meetings._storyLines = Array()
    game.meetings._waitNames = Array()
    game.meetings.OnGameLoaded()
    assert not game.meetings.DoesStoryWait() and game.journal == ["Meet Ysolda at The Bannered Mare on the 17th of Last Seed at 8 PM"] and len(game.agreed) == 1
    jon = game.known["Jon"] = Person("Jon", "Whiterun")
    assert game.hear(("Jon", INN)) == ["brought"] and len(game.journal) == 2
    game.wait(8.1)
    game.go(INN)
    assert game.stands(jon) and game.stands(ysolda)


def test_a_save_without_anybody_who_waits(game):
    game.meetings.conversation.repository.storyPlaceHere = INN # From another time
    game.meetings.OnGameLoaded()
    assert game.place_here == "" and game.request() == {} and not game.meetings.menus


def test_a_save_from_before_they_agreed_on_a_day(game, jon, ysolda):
    """It has people who wait and a meeting, without the lists of today"""
    game.agree(ysolda)
    game.meetings._storyWaits = Array()
    game.meetings._areAllDay = Array()
    game.meetings._waitIds = Array()
    game.meetings.OnGameLoaded()
    assert game.journal == ["Meet Jon at The Bannered Mare", "Meet Ysolda at The Bannered Mare on the 17th of Last Seed at 8 PM"]
    assert game.hear(in_story("Jon", INN, "1|2|1|0"), days=1) == ["brought"] and len(game.journal) == 2
    game.wait(24.1) # His time begins with the first news that say how long
    assert game.ask() == ["over"]


# --- Without an hour ---

def test_a_meeting_without_an_hour(game, ysolda):
    """She is there the whole day, and no text names an hour"""
    game.agree(ysolda, days_from_now=1, hour=None)
    assert game.notes == ["Ysolda will meet you at The Bannered Mare tomorrow."] and game.events == ["Ysolda will meet Ado at The Bannered Mare tomorrow."]
    assert game.journal == ["Meet Ysolda at The Bannered Mare on the 18th of Last Seed"] and [meeting.day for meeting in game.agreed] == [1]
    game.wait(11.9)
    game.go(INN)
    assert not game.stands(ysolda)
    game.wait(0.2) # Midnight
    assert game.stands(ysolda)
    game.go("Whiterun")
    game.wait(23.7)
    game.go(INN)
    assert game.stands(ysolda) and "meet here now" in game.talk(ysolda)[0]


def test_a_meeting_today_without_an_hour(game, ysolda):
    game.agree(ysolda, hour=None)
    assert game.notes == ["Ysolda will meet you at The Bannered Mare today."]
    game.go(INN)
    assert game.stands(ysolda) # From now on
    game.go("Whiterun")
    game.wait(12.1)
    assert game.notes[-1] == "Ysolda waited for you at The Bannered Mare." and game.agreed[0].was_missed and game.agreed[0].day == 0


def test_a_meeting_without_an_hour_after_loading_a_save(game, ysolda):
    game.agree(ysolda, days_from_now=2, hour=None)
    game.texts.clear()
    game.meetings.OnGameLoaded()
    assert game.journal == ["Meet Ysolda at The Bannered Mare on the 19th of Last Seed"]


def test_an_hour_is_agreed_on_later(game, ysolda):
    game.agree(ysolda, days_from_now=1, hour=None)
    game.agree(ysolda, days_from_now=1)
    assert game.journal == ["Meet Ysolda at The Bannered Mare on the 18th of Last Seed at 8 PM"]


# --- How long somebody waits because of a story ---

WAITING = "7|2|1|0" # Mantella's name for it


def begins_to_wait(game: Game, days: int = 1, at_hour: float = 12, **values) -> Person:
    """Jon, who has no agreed day. Without a place, he stays in Whiterun"""
    game.now = at_hour * HOUR
    jon = game.known["Jon"] = Person("Jon", "Whiterun", (5.0, 6.0, 7.0))
    game.hear(in_story("Jon", waiting_id=WAITING, **values), days=days)
    assert game.changes == 0 and len(game.journal) == 1
    return jon


@pytest.mark.parametrize("place", [INN, ""])
@pytest.mark.parametrize("days, at_hour", [(1, 8), (1, 22), (3, 12), (3, 23.9)])
def test_a_day_has_24_hours(game, place, days, at_hour):
    """From the moment the game hears of it, in the morning or late in the evening"""
    begins_to_wait(game, days, at_hour, place=place)
    game.wait(24 * days - 0.1)
    waits = game.ask()
    assert waits != ["over"] and game.changes == 0
    game.wait(0.2)
    assert game.changes == 1 and game.ask() == ["over"] and len(game.journal) == 1 # Mantella ends it
    assert game.hear() == [] and game.journal == [] and game.notes == [] and game.changes == 1


def test_no_limit(game):
    begins_to_wait(game, days=0)
    game.wait(24 * 200)
    assert game.ask() == ["brought"] and game.changes == 0


def test_the_time_goes_on_after_loading_a_save(game):
    begins_to_wait(game)
    game.wait(20)
    game.meetings.OnGameLoaded()
    assert game.hear(in_story("Jon", waiting_id=WAITING), days=1) == ["brought"]
    game.wait(4.1)
    assert game.ask() == ["over"]


def test_the_time_goes_on_with_other_news(game):
    """Somebody else has begun to wait as well, or the text has changed. And the setting only counts for whoever begins to wait"""
    begins_to_wait(game)
    game.known["Ysolda"] = Person("Ysolda", "Whiterun")
    game.wait(20)
    assert game.hear(in_story("Jon", JORRVASKR, WAITING), in_story("Ysolda", waiting_id="8|1|1|0"), days=3) == ["brought", "brought"]
    assert game.journal == ["Meet Jon at Jorrvaskr", "Meet Ysolda at The Bannered Mare"]
    game.wait(4.1)
    assert game.ask() == ["over", "brought"]


def test_they_wait_again(game):
    """At the same place, after a talk. Their time begins anew"""
    begins_to_wait(game)
    game.wait(20)
    assert game.hear(in_story("Jon", waiting_id="7|2|2|1"), days=1) == ["brought"]
    game.wait(20)
    assert game.ask() == ["brought"]
    game.wait(4.1)
    assert game.ask() == ["over"]


def test_the_time_runs_out_while_the_player_is_with_them(game):
    """They stay until the player leaves, as at a meeting"""
    jon = begins_to_wait(game)
    game.wait(23)
    game.go(INN)
    assert game.stands(jon)
    game.wait(2)
    assert game.ask() == ["brought"] and game.changes == 0 and game.stands(jon)
    game.go("Whiterun")
    assert game.changes == 1 and game.ask() == ["over"] and not game.stands(jon)


def test_nobody_is_brought_after_their_time(game):
    """Also if Mantella is closed and can't end it"""
    jon = begins_to_wait(game)
    game.wait(24.1)
    game.go(INN)
    assert not game.stands(jon) and jon.moved_to == [] and game.place_here == ""


def test_two_people_have_waited_long_enough(game):
    """Mantella is told once"""
    game.known = {name: Person(name, "Whiterun") for name in ("Jon", "Ysolda")}
    game.hear(in_story("Jon", waiting_id=WAITING), in_story("Ysolda", "", WAITING), days=1)
    game.wait(24.1)
    assert game.changes == 1 and game.ask() == ["over", "over"]


def test_an_older_mantella(game):
    """It says neither how long nor on which day, and ends the waiting itself"""
    game.known["Jon"] = Person("Jon", "Whiterun")
    news = game_messages.write_news({}, GameNews(waiting=(in_story("Jon", waiting_id=WAITING),), days_waits=1))
    for key in (comm_consts.KEY_WORLDSTORIES_WAITIDS, comm_consts.KEY_WORLDSTORIES_WAITPLACENAMES, comm_consts.KEY_WORLDSTORIES_WAITREASONS,
                comm_consts.KEY_WORLDSTORIES_WAITDAYS, comm_consts.KEY_WORLDSTORIES_WAITHOURS, comm_consts.KEY_WORLDSTORIES_DAYSWAITS):
        del news[key]
    game.meetings.TakeStoryPeople(news)
    assert game.ask() == ["brought"] and game.journal == ["Meet Jon at The Bannered Mare"]
    game.wait(24 * 9)
    assert game.ask() == ["brought"] and game.changes == 0


# --- On an agreed day because of a story ---

def on_agreed_day(game: Game, hour: int | None = 20, now: float = 9, place: str = INN, day: int = 0) -> Person:
    """The day has begun, and Mantella says that Jon has agreed on it"""
    game.now = now * HOUR
    jon = game.known["Jon"] = Person("Jon", "Whiterun", (5.0, 6.0, 7.0))
    game.hear(in_story("Jon", place, WAITING, day, hour), days=1)
    return jon


def test_an_agreed_day_is_a_meeting(game):
    jon = on_agreed_day(game)
    assert game.notes == ["Jon will meet you at The Bannered Mare today at 8 PM."] and game.journal == ["Meet Jon at The Bannered Mare on the 17th of Last Seed at 8 PM"]
    assert game.agreed == [Meeting(PersonRef.of("Jon", "0001A66E", "0001A670"), "The Bannered Mare", "To talk about the farm.", day=0)]
    game.go(INN)
    assert not game.stands(jon) # Too early
    game.go("Whiterun")
    game.wait(11.5)
    game.go(INN)
    assert game.stands(jon) and game.talk(jon) == ["Jon and Ado meet here now, as they had agreed. Jon was waiting for Ado. Reason: To talk about the farm."]
    game.hear() # Since the meeting is in the game, Mantella's news no longer name him
    assert game.journal == [] and game.agreed == []


def test_an_agreed_day_without_an_hour(game):
    jon = on_agreed_day(game, hour=None)
    assert game.notes == ["Jon will meet you at The Bannered Mare today."] and game.journal == ["Meet Jon at The Bannered Mare on the 17th of Last Seed"]
    game.wait(14.9)
    game.go(INN)
    assert game.stands(jon)


def test_the_player_misses_the_agreed_day(game):
    on_agreed_day(game)
    game.wait(14.1)
    assert game.notes[-1] == "Jon waited for you at The Bannered Mare." and game.agreed[0].was_missed and game.changes == 1
    for _ in range(2): # Mantella has not ended it yet
        assert game.ask() == ["brought"] and game.journal == [] and len(game.notes) == 2
    game.hear(in_story("Jon", INN, "7|2|2|1"), days=1) # He waits again, as Mantella knows
    assert game.journal == ["Meet Jon at The Bannered Mare"] and game.agreed == []


def test_the_same_news_open_the_meeting_once(game):
    on_agreed_day(game)
    for _ in range(3):
        assert game.ask() == ["brought"]
    assert game.hear() == [] and len(game.journal) == 1 and len(game.notes) == 1 and game.meetings.lines_shown == 1 # The story no longer waits, but the meeting does


@pytest.mark.parametrize("now, until", [(20.5, 23.5), (22.9, 25.9)])
def test_the_agreed_hour_has_just_begun(game, now, until):
    """The player gets the message late, and still has three hours"""
    on_agreed_day(game, now=now)
    assert game.notes == [f"Jon will meet you at The Bannered Mare today at {round(now) - 12} PM."] or now == 20.5
    game.wait(until - now - 0.1)
    assert not game.agreed[0].was_missed
    game.wait(0.2)
    assert game.agreed[0].was_missed


@pytest.mark.parametrize("hour, now", [(8, 11.5), (0, 3), (None, 24.5)])
def test_the_agreed_time_is_over(game, hour, now):
    """Nobody was sent to the place then, so he waits as if they had not agreed on a day"""
    on_agreed_day(game, hour, now)
    assert game.agreed == [] and game.notes == [] and len(game.journal) == 1
    game.wait(23.9)
    assert game.ask() == ["brought"]
    game.wait(0.2)
    assert game.ask() == ["over"]


@pytest.mark.parametrize("hour, over", [(20, 23), (None, 24), (24, 27)])
@pytest.mark.parametrize("place", ["", "Gone.esp:000801"])
def test_an_agreed_day_without_a_building(game, hour, over, place):
    """He waits where he is, and the game counts the time"""
    jon = on_agreed_day(game, hour, place=place)
    assert game.ask() == ["at|Whiterun"] and game.agreed == [] and game.notes == [] and not game.meetings.menus
    assert game.meetings.aliases[25].reference is jon
    game.wait(over - 9 - 0.1)
    assert game.ask() == ["at|Whiterun"] and game.changes == 0
    game.wait(0.2)
    assert game.changes == 1 and game.ask() == ["over"] and jon.moved_to == []


def test_mantella_knows_the_building_after_all(game):
    """It has read in the answer where he is. The time they have agreed on still counts"""
    jon = on_agreed_day(game, place="")
    jon.cell = JORRVASKR
    assert game.ask() == ["at|Jorrvaskr"]
    game.hear(in_story("Jon", JORRVASKR, WAITING, 0, 20), days=1)
    assert game.notes == ["Jon will meet you at Jorrvaskr today at 8 PM."] and game.agreed[0].place == "Jorrvaskr" and len(game.journal) == 1


def test_the_agreed_day_of_somebody_the_game_finds_later(game):
    assert game.hear(in_story("Jon", INN, WAITING, 0, 20), days=1) == ["missing"] and game.notes == []
    game.known["Jon"] = Person("Jon", "Whiterun")
    assert game.ask() == ["brought"] and game.notes == ["Jon will meet you at The Bannered Mare today at 8 PM."]


def test_the_note_belongs_to_the_story_messages(game):
    game.meetings.conversation.repository.hideStoryMessages = True
    on_agreed_day(game)
    assert game.notes == [] and len(game.journal) == 1


def test_another_meeting_comes_first(game):
    """They have agreed on it with MeetAt. Mantella hears of it with the same request"""
    game.known["Jon"] = jon = Person("Jon", "Whiterun")
    game.agree(jon, days_from_now=3)
    assert game.hear(in_story("Jon", JORRVASKR, WAITING, 0, 20), days=1) == ["brought"]
    assert len(game.journal) == 1 and [meeting.day for meeting in game.agreed] == [3]


def test_no_room_on_an_agreed_day(game):
    for i in range(12):
        game.agree(Person(f"Guard {i}", "Whiterun"), days_from_now=i + 1)
    game.known["Jon"] = Person("Jon", "Whiterun")
    assert game.hear(in_story("Jon", INN, WAITING, 0, 20), days=1) == ["missing"] and len(game.journal) == 12


def test_an_agreed_day_is_called_off(game):
    """The meeting from MeetAt stays, and so does the one of another story"""
    on_agreed_day(game)
    ysolda = game.known["Ysolda"] = Person("Ysolda", "Whiterun")
    game.known["Idolaf"] = Person("Idolaf", "Whiterun")
    game.agree(ysolda, days_from_now=3)
    game.hear(in_story("Idolaf", JORRVASKR, "8|1|1|0", 0, 21), called_off=True)
    assert len(game.journal) == 2 and not any("Jon" in line for line in game.journal) and game.meetings.IsStoryExpectingPlayer()
    game.hear(called_off=True)
    assert len(game.journal) == 1 and "Ysolda" in game.journal[0] and not game.meetings.IsStoryExpectingPlayer()
    game.wait(14.1)
    assert len(game.notes) == 3 and not any("waited" in note for note in game.notes)


def test_a_missed_agreed_day_is_called_off(game):
    """Jon no longer says that he waited"""
    jon = on_agreed_day(game)
    game.wait(14.1)
    game.hear()
    assert game.agreed[0].was_missed
    game.hear(called_off=True)
    assert game.agreed == [] and game.talk(jon) == []


@pytest.mark.parametrize("right, wrong, test", [
    ("return now + _daysToWait", "return Math.Floor(now) + _daysToWait", lambda game: test_a_day_has_24_hours(game, INN, 1, 22)),
    ("return now + _daysToWait", "return 0.0", lambda game: test_a_day_has_24_hours(game, INN, 1, 8)),
    ("then <= now || _places[i] == \"\"", "then <= now && _places[i] != \"\"", lambda game: test_an_agreed_day_without_a_building(game, 20, 23, "")),
    ("begins = _begins[i]\n        ends = _ends[i]", "ends = now + 1.0", test_the_time_goes_on_with_other_news),
    ("if IsTimeOver(i) && !_areStanding[i]", "if IsTimeOver(i)", test_the_time_runs_out_while_the_player_is_with_them),
    ("if hasWaitedLongEnough", "if false", test_two_people_have_waited_long_enough),
    ("&& _storyWaits[i] == waitId ; They", "&& _storyLines[i] == line ; They", test_they_wait_again),
    ("_agreements[i] == MISSED() && waitId != \"\"", "_agreements[i] == MISSED() && waitId == \"\"", test_the_player_misses_the_agreed_day),
    ("elseIf begins < now\n        return now", "", lambda game: test_the_agreed_hour_has_just_begun(game, 20.5, 23.5)),
    ("if ends <= now\n        return 0.0", "if ends <= now\n        return now", lambda game: test_the_agreed_time_is_over(game, 8, 11.5)),
    ("float ends = begins + 1.0", "float ends = begins + 0.125", lambda game: test_a_meeting_without_an_hour(game, Person("Ysolda", "Whiterun"))),
    ("days[next] = \"\" + Math.Floor(_begins[i])", "days[next] = \"0\"", test_another_meeting_comes_first),
    ("return text as int", "return 0", test_an_agreed_day_is_a_meeting),
    ("elseIf _people[i] && IsCalledOffByStory(i)", "elseIf false", test_an_agreed_day_is_called_off),
    ("|| IsFromStory(i) || _storyWaits[i] == \"\"", "|| IsFromStory(i)", test_an_agreed_day_is_called_off),
    ("|| _storyMeetings.Find(_storyWaits[i]) < 0", "|| true", test_the_player_misses_the_agreed_day),
    ("_agreements[i] == NOTHING() || IsFromStory(i)", "_agreements[i] != AGREED() || IsFromStory(i)", test_a_missed_agreed_day_is_called_off),
])
def test_a_mistake_is_noticed(right, wrong, test):
    with pytest.raises((AssertionError, IndexError)): # Such as if there is no meeting to look at
        test(Game({right: wrong}))


# --- The test in the game (MantellaMeetTest.psc), played here first ---

ORGNARS_INN = "Skyrim.esm:0133C6"


class Rehearsal(Game):
    """The same made-up game, in which time goes by by itself, people walk to where they should stand, and the test can move the player"""
    def __init__(self, mistakes: dict[str, str] | None = None):
        self.stuck: list[Person] = [] # They don't get to where they should stand by themselves
        self.globals = {0x38: 8.0, 0x3A: 20.0} # GameHour and TimeScale
        self.orgnar, self.hulda = Person("Orgnar", ORGNARS_INN, (5.0, 6.0, 7.0)), Person("Hulda", INN, (300.0, 0.0, 0.0))
        self.is_orgnar_known = False # The game only knows him while the player is near
        self.results: list[str] = []
        self.boxes: list[str] = []
        self.numbers: dict[str, int] = {}
        self.saves: list[str] = []
        self.loads: list[str] = []
        super().__init__(mistakes)
        self.doors[ORGNARS_INN] = Thing(ORGNARS_INN)
        self.player.MoveTo = self.move_player
        for person in (self.orgnar, self.hulda):
            person.Is3DLoaded = lambda person=person: person.cell == self.player.cell
            person.IsInLocation = lambda location, person=person: person.cell == location
            person.GetCurrentScene = lambda person=person: SimpleNamespace(Stop=lambda: setattr(person, "reason", ""), GetOwningQuest=lambda: None) if person.reason == "in a scene" else None
        self.known = {"Orgnar": self.orgnar, "Hulda": self.hulda}
        self.asked_for: set[tuple] = set() # Whom the test had the plugin look for: name and IDs
        self.repository = self.meetings.conversation.repository
        self.repository.storyTestOnLoad = 0
        world ={name: value for name, value in self.found_by_the_script().items() if name != "Quest"}
        world["Debug"].MessageBox = self.boxes.append
        world["Game"].GetPlayer = lambda: self.player
        world["Game"].SaveGame, world["Game"].LoadGame = self.saves.append, self.loads.append
        world["MantellaQuestChecks"].ListPlaces = lambda: Array(["a place"] * 900)
        self.test = load_script("MantellaMeetTest", world | {
            "MantellaMeetings": self.meetings,
            "MantellaStoryTest": SimpleNamespace(ORGNAR=lambda: 0x13486, HULDA=lambda: 0x1A66E, GetPerson=lambda number: world["Game"].GetFormFromFile(number, "Skyrim.esm"),
                                                 IsThere=lambda person: bool(person) and not person.is_dead, EndScene=lambda person: person.GetCurrentScene() and person.GetCurrentScene().Stop()),
            "StorageUtil": SimpleNamespace(SetIntValue=lambda _, name, value: self.numbers.__setitem__(name, value), GetIntValue=lambda _, name: self.numbers.get(name, 0),
                                           AdjustIntValue=lambda _, name, value: self.numbers.__setitem__(name, self.numbers.get(name, 0) + value)),
            "MiscUtil": SimpleNamespace(WriteToFile=lambda file, text, append, timestamp: self.results.append(text.strip())),
            "StringUtil": SimpleNamespace(Find=str.find, GetLength=len), "PapyrusUtil": SimpleNamespace(StringJoin=lambda texts, between: between.join(texts)),
            "ModEvent": SimpleNamespace(Create=lambda name: [name], PushForm=list.append, Send=lambda event: getattr(self.meetings, self.meetings.mod_events[event[0]])(*event[1:]))})

    def found_by_the_script(self) -> dict:
        world = super().found_by_the_script()
        known = world["Game"].GetFormFromFile

        def form(number, file):
            if number in self.globals:
                return SimpleNamespace(GetValue=lambda: self.globals[number], SetValue=lambda value: self.globals.__setitem__(number, value))
            self.is_orgnar_known = self.is_orgnar_known or self.player.cell == ORGNARS_INN
            return {0x13486: self.orgnar if self.is_orgnar_known else None, 0x1A66E: self.hulda, 0x13163: ORGNARS_INN}.get(number) if number in (0x13486, 0x1A66E, 0x13163) else known(number, file)
        world["Game"].GetFormFromFile = form
        world["Utility"].Wait = self.let_time_pass
        find_people = world["MantellaQuestChecks"].FindPeople
        world["MantellaQuestChecks"].FindPeople = lambda *lists: (self.asked_for.update(zip(*lists)), find_people(*lists))[1]
        return world

    def let_time_pass(self, seconds: float) -> None:
        for _ in range(round(seconds * 10)):
            self.real += 0.1
            self.now += 0.1 * self.globals[0x3A] / 86400
            for number in range(1, 13):
                person, marker = self.meetings.aliases[number].reference, self.meetings.aliases[number + 12].reference
                if person and person.cell == self.player.cell and person not in self.stuck: # Nearly to the marker, as others are in the way
                    person.position = (marker.position[0] - 60.0, *marker.position[1:])
            if self.meetings.next_look is not None and self.meetings.next_look <= self.now:
                self.meetings.next_look = None
                self.meetings.OnUpdateGameTime()
            if self.meetings.next_try is not None:
                self.meetings.next_try -= 0.1
                if self.meetings.next_try <= 0:
                    self.meetings.next_try = None
                    self.meetings.OnUpdate()

    def move_player(self, marker: Thing) -> None:
        is_elsewhere = marker.cell != self.player.cell
        self.player.cell, self.player.position = marker.cell, marker.position
        if is_elsewhere and "Loading Menu" in self.meetings.menus:
            self.meetings.OnMenuClose("Loading Menu")

    def play(self) -> list[str]:
        """Both runs, with the loaded save in between. Returns the checks that failed"""
        self.test.Run(3, self.repository, self.meetings.conversation)
        if self.saves:
            assert self.saves == self.loads == ["mpm_middle"]
            self.repository.storyTestOnLoad = 0
            self.texts.clear()
            self.meetings.menus.clear()
            self.meetings.mod_events.clear()
            self.real = 5.0
            self.meetings.OnGameLoaded()
            self.test.Run(4, self.repository, self.meetings.conversation)
        return self.failed()

    def play_waiting(self) -> list[str]:
        """The short run about people who wait because of a story"""
        self.test.Run(5, self.repository, self.meetings.conversation)
        return self.failed()

    def failed(self) -> list[str]:
        return [line.split()[1] for line in self.results if line.startswith("FAIL")]


CHECKS = ["agreed", "too-early", "comes-in", "lives-there", "next-to-each-other", "put-back", "still-agreed", "again", "lives-there-again", "after-load", "missed", "over", "called-off", "all-closed", "places"]


@pytest.mark.parametrize("reason", ["", "in a scene"])
def test_the_test_in_the_game_passes(reason):
    """Started anywhere, also if the game doesn't know Orgnar yet, and if he is busy at first"""
    game = Rehearsal()
    game.orgnar.reason = reason
    started = game.real
    assert game.play() == []
    assert [line.split()[1] for line in game.results if line.startswith("PASS")] == CHECKS
    assert len(game.boxes) == 1 and "everything passed" in game.boxes[0] and game.results[-1] == "=== The test is done. Failures: 0"
    assert game.globals[0x3A] == 20.0 and game.journal == [] and game.real - started < 300


def test_the_test_in_the_game_with_somebody_who_does_not_get_to_their_spot():
    """As it was in the game. The note shows that she had to be put there"""
    game = Rehearsal()
    game.hulda.position = (900.0, 0.0, 0.0)
    game.stuck = [game.hulda]
    assert game.play() == []
    assert [line for line in game.results if line.startswith("NOTE")] == ["NOTE after 8 seconds: Hulda is 700.0 from their spot, in " + INN]


HIDE_LINE = "SetObjectiveDisplayed(FIRST_LINE() + i, false)"


@pytest.mark.parametrize("right,wrong,failed", [
    ("SetObjectiveDisplayed(FIRST_LINE() + i, true, true)", "SetActive(true)", ["agreed", "still-agreed", "after-load", "called-off"]),
    ("!= \"\" && Utility.GetCurrentGameTime() >= _begins[i] && ", "!= \"\" && ", ["too-early"]),
    ("RegisterForSingleUpdateGameTime((next - now) * 24.0 + 0.02)", "UnregisterForUpdateGameTime()", ["comes-in", "missed"]),
    ("_wereBrought[i] = person.GetParentCell() != innerDoor.GetParentCell()", "_wereBrought[i] = person.GetParentCell() != innerDoor.GetParentCell()\nif !_wereBrought[i]\nreturn\nendIf", ["lives-there", "next-to-each-other", "lives-there-again"]),
    ("int first = others * 4", "int first = 0", ["next-to-each-other"]),
    ("person.MoveTo(_waysBack[i])", "person.EvaluatePackage()", ["put-back", "over"]),
    ("Function LetGo(int i)", "Function LetGo(int i)\nreturn", ["put-back", "over"]),
    ("_wereBrought[i] = false\n    person.EvaluatePackage()", "_agreements[i] = NOTHING()", ["still-agreed", "again", "missed"]),
    ("Function Listen()", "Function Listen()\nCloseAll()", ["after-load", "missed"]),
    ("_agreements[i] = MISSED()", "_agreements[i] = NOTHING()", ["missed"]),
    ("Utility.GetCurrentGameTime() >= _ends[i]", "Utility.GetCurrentGameTime() >= _ends[i] + 1.0", ["missed", "over"]),
    (HIDE_LINE, "SetActive(true)", ["missed", "called-off", "all-closed"]),
    ("Close(i)\n        Debug.Notification(text)", "CloseAll()\n        Debug.Notification(text)", ["called-off"]),
    ("Event OnCancelTravel(Form speaker)", "Event OnCancelTravel(Form speaker)\nreturn", ["called-off"]),
])
def test_the_test_in_the_game_notices_a_mistake(right, wrong, failed):
    game = Rehearsal({right: wrong})
    noticed = game.play()
    assert set(failed) <= set(noticed), noticed
    assert f"{len(noticed)} checks failed" in game.boxes[-1]


@pytest.mark.parametrize("reason", ["", "in a scene"])
def test_the_short_test_in_the_game_passes(reason):
    """About people who wait because of a story"""
    game = Rehearsal()
    game.orgnar.reason = reason
    started = game.real
    assert game.play_waiting() == []
    assert [line.split()[1] for line in game.results if line.startswith("PASS")] == ["answers", "lines", "waits", "not-moved", "place", "waits-at-once", "stays", "nobody", "all-back"]
    assert len(game.boxes) == 1 and "everything passed" in game.boxes[0] and game.journal == [] and not game.saves and game.real - started < 75
    with open(os.path.join("data", "Skyrim", "skyrim_characters.csv"), encoding="utf-8-sig") as f:
        ids = {(row["name"], row["base_id"], row["ref_id"]) for row in csv.DictReader(f)}
    assert game.asked_for - ids == {("Nobody With This Name", "", "")}


@pytest.mark.parametrize("right,wrong,failed", [
    ("_waitPlaces = places", "_waitPlaces = refIds", ["answers", "waits"]),
    ('return "missing"', 'return "brought"', ["answers"]),
    ('answer = "at|" + PlaceNameOf(person)', 'answer = "at|"', ["answers"]),
    ("SetObjectiveDisplayed(FIRST_LINE() + i, true, true)", "SetActive(true)", ["lines", "stays"]),
    ("elseIf _places[i] != \"\" && ", "elseIf ", ["not-moved"]),
    ("conversation.repository.storyPlaceHere = placeHere\n    if", "if", ["all-back"]),
    ("RegisterForSingleUpdate(0.1)", "SetActive(true)", ["waits-at-once"]),
    ("(!people || people.Find(_people[i]) < 0)", "false", ["stays", "nobody"]),
    ("Function Close(int i)", "Function Close(int i)\nLetGo(i)", ["stays"]),
    ("Function LetGo(int i)", "Function LetGo(int i)\nreturn", ["all-back"]),
    ("person.MoveTo(_waysBack[i])", "person.EvaluatePackage()", ["all-back"]),
])
def test_the_short_test_in_the_game_notices_a_mistake(right, wrong, failed):
    game = Rehearsal({right: wrong})
    noticed = game.play_waiting()
    assert set(failed) <= set(noticed), noticed


@pytest.mark.parametrize("why", ["older plugin", "a conversation", "somebody is dead"])
def test_the_test_in_the_game_says_why_it_cannot_run(why):
    game = Rehearsal()
    if why == "older plugin":
        game.version = (1 << 24) + (2 << 16)
    elif why == "a conversation":
        game.talking = [game.player]
    else:
        game.hulda.is_dead = True
    game.play()
    assert len(game.boxes) == 1 and "can't run" in game.boxes[0] and not game.saves


# --- Mantella.esp ---

def records(data: bytes):
    """Every record of a data file of the game, with its kind, ID and fields"""
    at = 0
    while at < len(data):
        kind, size, flags, form_id = struct.unpack("<4sIII", data[at:at + 16])
        if kind == b"GRUP":
            at += 24
            continue
        body, fields, field = data[at + 24:at + 24 + size], [], 0
        if flags & 0x40000:
            body = zlib.decompress(body[4:])
        while field < len(body):
            length = struct.unpack("<H", body[field + 4:field + 6])[0]
            fields.append((body[field:field + 4].decode(), body[field + 6:field + 6 + length]))
            field += 6 + length
        yield kind.decode(), form_id, fields
        at += 24 + size


def test_the_aliases_and_lines_are_those_the_script_uses(game):
    path = os.path.join(SPELL_PATH, "Mantella.esp")
    with open(path, "rb") as f:
        data = f.read()
    found = {form_id: (kind, fields) for kind, form_id, fields in records(data)}
    header = dict(found[0][1])["HEDR"]
    count, next_id = struct.unpack("<II", header[4:])
    assert count == len(found) - 1 + data.count(b"GRUP") and next_id > max(form_id & 0xFFFFFF for form_id in found if form_id >> 24 == 5)

    kind, fields = found[0x0534DF93]
    assert kind == "QUST" and b"MantellaMeetings" in dict(fields)["VMAD"]
    properties = set(re.findall(r"^Mantella\w+ Property (\w+) Auto|^Actor Property (\w+) Auto", open(os.path.join(SPELL_PATH, "Scripts", "Source", "MantellaMeetings.psc"), encoding="utf-8").read(), re.MULTILINE))
    assert properties and all((name or other).encode() in dict(fields)["VMAD"] for name, other in properties)
    aliases = {struct.unpack("<I", value)[0]: struct.unpack("<I", fields[i + 6][1])[0] if fields[i + 5][0] == "ALPC" or fields[i + 6][0] == "ALPC" else None
               for i, (name, value) in enumerate(fields) if name == "ALST"}
    meetings = game.meetings
    most = meetings.MOST_PEOPLE()
    assert set(aliases) == {first + i for first in (meetings.FIRST_PERSON(), meetings.FIRST_MARKER(), meetings.FIRST_DOOR()) for i in range(most)}
    lines = [struct.unpack("<H", value)[0] for name, value in fields if name == "QOBJ"]
    targets = [struct.unpack("<i", value[:4])[0] for name, value in fields if name == "QSTA"]
    assert lines == [meetings.FIRST_LINE() + i for i in range(most)] and targets == [meetings.FIRST_DOOR() + i for i in range(most)]
    packages = [struct.unpack("<I", value)[0] for name, value in fields if name == "ALPC"]
    assert len(set(packages)) == most
    for i, package in enumerate(packages): # Each keeps somebody at the marker with the same number
        kind, fields_of_package = found[package]
        alias = struct.unpack("<II", dict(fields_of_package)["PLDT"][:8])
        assert kind == "PACK" and alias == (8, meetings.FIRST_MARKER() + i)


def test_the_action_fits_the_script():
    with open(os.path.join(os.path.dirname(__file__), "..", "..", "data", "actions", "meet_at.json"), encoding="utf-8") as f:
        action = json.load(f)
    assert action["identifier"] == comm_consts.ACTION_NPC_MEETAT and [name for name in action["parameters"] if name != "hour"] == action["required"]
