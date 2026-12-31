"""A small made-up game for the stories in the player's journal, around the real scripts MantellaStoryJournal.psc, MantellaMeetings.psc and
MantellaListenerScript.psc of Mantella-Spell (tests/papyrus.py). It only has the rules of Skyrim's journal that the test add-on found out
(JournalTest in Mantella-Spell)"""
import copy
from types import SimpleNamespace
from typing import Any

from src.http.communication_constants import communication_constants as comm_consts
from src.world_stories import game_messages
from src.world_stories.game_news import GameNews, WaitsInGame
from src.world_stories.story import PersonRef
from src.world_stories.story_journal import JournalStory
from tests.papyrus import Array, load_script
from tests.world_stories.test_story_meetings import Alias, Game, Person, Quest

FIRST_QUEST, FIRST_TEXT, JOURNAL = 0x34E000, 0x34E040, 0x34DFA0
IN_THE_ESP = "A story" # The names in Mantella.esp, which the player should never see
LINE_IN_THE_ESP = "Talk to somebody"


def line(name: str) -> str:
    """So the player can tell the stories from the game's own quests"""
    return f"Talk to {name} in Mantella"


class TextKind:
    name = IN_THE_ESP
    def SetName(self, name): self.name = name


class StoryQuest:
    """A quest of a story. A line that is shown goes to the top of the others and has no tick. The names and the lines are not kept in saves"""
    def __init__(self, game: "JournalGame"):
        self.game = game
        self.name = IN_THE_ESP
        self.texts = {number: LINE_IN_THE_ESP for number in range(10, 18)}
        self.starts = 0
        self.is_running, self.is_active, self.is_completed, self.has_text = False, False, False, False
        self.aliases = {number: Alias() for number in range(1, 10)}
        self.lines: list[int] = [] # The one at the top first
        self.ticked: set[int] = set()

    def IsRunning(self): return self.is_running and self.game.can_quests_start
    def IsStopped(self): return not self.is_running
    def Start(self):
        assert not self.is_running and not self.has_text and not self.lines, "This quest was not reset"
        self.is_running = True
        self.starts += 1
    def Stop(self):
        self.is_running = self.is_active = False
    def Reset(self):
        assert not self.is_running
        self.is_active, self.is_completed, self.has_text = False, False, False
        self.aliases = {number: Alias() for number in range(1, 10)}
        self.lines, self.ticked = [], set()
    def GetAlias(self, number): return self.aliases[number]
    def SetName(self, name): self.name = name
    def IsActive(self): return self.is_active
    def SetActive(self, is_active):
        assert self.is_running and is_active
        self.is_active = True
    def SetStage(self, stage):
        assert stage == 10 and self.is_running and self.name != IN_THE_ESP and self.aliases[9].reference.is_disabled and self.text != IN_THE_ESP
        self.has_text = True
        self.game.notices.append(f"Started: {self.name}")
    def SetObjectiveDisplayed(self, number, shown, force=False):
        assert self.is_running and not self.is_completed and (number in self.lines) is not shown
        if not shown:
            self.lines.remove(number)
            return
        assert self.aliases[number - 9].reference and self.has_text and self.texts[number] != LINE_IN_THE_ESP
        self.lines.insert(0, number)
        self.ticked.discard(number)
        self.game.notices.append(self.texts[number])
    def SetObjectiveCompleted(self, number, done):
        assert done and number in self.lines
        self.ticked.add(number)
    def CompleteQuest(self):
        assert self.is_running and not self.lines
        self.is_completed, self.is_active = True, False
        self.game.notices.append(f"Completed: {self.name}")

    @property
    def text(self) -> str:
        return self.aliases[9].reference.kind.name

    @property
    def people(self) -> list[str]:
        """The lines from the top to the bottom, with a sign for a tick"""
        for number in self.lines:
            assert self.texts[number] == line(self.aliases[number - 9].reference.GetDisplayName()) # The arrow leads to them
        return [self.texts[number].removeprefix("Talk to ").removesuffix(" in Mantella") + (" +" if number in self.ticked else "") for number in self.lines]


def story(number: int, *people: str, step: str = "", title: str = "", text: str | None = None, ended: bool = False) -> JournalStory:
    """As Mantella says it"""
    step = step or "1|0"
    return JournalStory(number, step, title or f"Story {number}", f"The text of {number}, {step}" if text is None else text, tuple(PersonRef(name, "01A66E", "01A670") for name in people), ended)


class JournalGame(Game):
    def __init__(self, mistakes: dict[str, str] | None = None, *names: str):
        self.quests = [StoryQuest(self) for _ in range(50)]
        self.kinds = [TextKind() for _ in range(50)]
        self.can_quests_start = True
        self.notices: list[str] = [] # What the game itself says about the journal
        self.pending: list[Any] = [] # Events that have been sent and not arrived yet
        self.writes = 0 # How often a name or a line was written
        super().__init__()
        self.repository = self.meetings.conversation.repository
        vars(self.repository).update(hideStoryQuests=False, worldID="1", CanStoryPeopleCome=lambda: True)
        self.meetings.conversation.repository = self.repository
        self.meetings.conversation.Participants = SimpleNamespace(HasForm=lambda person: person in self.talking, GetSize=lambda: len(self.talking), GetAt=lambda i: self.talking[i])
        self.meetings.conversation.mConsts = self.consts = self.meetings.mConsts
        world = self.found_by_the_script() | {"MantellaMeetings": self.meetings}
        self.stories = load_script("MantellaStoryJournal", world, mistakes)
        self.listener = load_script("MantellaListenerScript", world | {"MantellaStoryJournal": self.stories})
        for script in (self.stories, self.listener):
            script.game = self
            script.conversation, script.mConsts, script.EventInterface, script.PlayerRef = self.meetings.conversation, self.consts, self.meetings.EventInterface, self.player
        self.listener.repository = self.repository
        self.stories.OnInit()
        for name in names:
            self.add(name)

    def found_by_the_script(self) -> dict:
        world = super().found_by_the_script()
        find_before = world["Game"].GetFormFromFile

        def form(number, file):
            assert file in ("Mantella.esp", "Skyrim.esm")
            if number == JOURNAL:
                return self.stories
            if FIRST_QUEST <= number < FIRST_QUEST + 50:
                return self.quests[number - FIRST_QUEST]
            if FIRST_TEXT <= number < FIRST_TEXT + 50:
                return self.kinds[number - FIRST_TEXT]
            return find_before(number, file)

        def write_line(quest, line, text):
            if isinstance(quest, StoryQuest):
                quest.texts[line] = text
                self.writes += 1
            else:
                self.texts[line] = text
        world["Game"].GetFormFromFile = form
        world["MantellaQuestChecks"].SetObjectiveText = write_line
        world["MantellaActorChecks"].UnavailableReasons = lambda people: Array("gone" if person is None else "dead" if person.is_dead else person.reason for person in people)
        vars(world["Utility"]).update(CreateFormArray=lambda count: Array([None] * count), CreateBoolArray=lambda count: Array([False] * count))
        world["Debug"].Trace = lambda text: None
        world["SKSE_HTTP"].setBool = dict.__setitem__
        return world

    def add(self, name: str) -> Person:
        self.known[name] = Person(name, "Whiterun")
        return self.known[name]

    def settle(self) -> None:
        """Whatever was sent arrives, and the short waits of the scripts are over"""
        for _ in range(20):
            events, self.pending = self.pending, []
            for event in events:
                event()
            for script in (self.meetings, self.stories):
                if script.next_try == 0.1:
                    script.next_try = None
                    script.OnUpdate()
                    events = [script]
            if not events and not self.pending:
                return
        raise AssertionError("The scripts never come to an end")

    @property
    def changes(self) -> int:
        return self.__changes

    @changes.setter
    def changes(self, value: int) -> None:
        """MantellaMeetings has sent its event"""
        if value:
            self.pending.append(lambda: self.listener.OnMeetingsChanged("", "", 0.0, None))
        self.__changes = value

    # --- Mantella's side ---

    def hear(self, *stories: JournalStory, waiting: tuple[WaitsInGame, ...] = (), is_over: bool = False) -> None: # type: ignore[override]
        self.take(game_messages.write_news({comm_consts.KEY_WORLDSTORIES_NEWSNUMBER: self.listener._storyNewsNumber}, GameNews(waiting=waiting, is_over=is_over, journal=stories)))

    def take(self, reply: dict) -> None:
        """The reply to a request for news"""
        self.listener.AnswerWorldStories(reply, self.consts)
        self.settle()

    def daily_message(self) -> dict:
        self.listener.SendWorldStoriesDay()
        return self.sent[-1]

    # --- What the player does ---

    def talk(self, *people: Person, with_player=True) -> list[str]:
        told = super().talk(*people, with_player=with_player)
        for person in self.talking:
            self.stories.OnSomebodyJoined(person)
        self.settle()
        return told

    def switch(self, is_on: bool) -> None:
        """Show Stories in the Journal, in the menu of Mantella. The menu is closed at once"""
        self.repository.hideStoryQuests = not is_on
        self.stories.OnSwitched()
        assert self.stories.next_try == 0.1
        self.settle()

    def select(self, number: int) -> None:
        """In the journal"""
        self.quest(number).is_active = True

    # --- Saves ---

    def save(self) -> list[tuple[Any, dict]]:
        kept = ("game", "conversation", "mConsts", "EventInterface", "PlayerRef", "repository")
        return self.__copy([(thing, {name: value for name, value in vars(thing).items() if name not in kept}) for thing in (self.stories, self.meetings, self.listener, *self.quests)])

    def __copy(self, saved: list[tuple[Any, dict]]) -> list[tuple[Any, dict]]:
        """The values change after the save was made or loaded, but not the things they belong to"""
        things = [self, self.player, self.stories, self.meetings, self.listener, *self.quests, *self.kinds, *self.doors.values(), *self.known.values()]
        return copy.deepcopy(saved, {id(thing): thing for thing in things})

    def load(self, saved: list[tuple[Any, dict]] | None = None) -> None:
        """This save, or the game as it is now"""
        for thing, values in self.__copy(saved or []):
            vars(thing).update(values)
        for quest in self.quests:
            quest.name, quest.texts = IN_THE_ESP, {number: LINE_IN_THE_ESP for number in range(10, 18)}
        for kind in self.kinds:
            kind.name = IN_THE_ESP
        self.pending, self.talking = [], []
        self.listener.ForgetStoryNews()
        self.stories.OnGameLoaded()
        self.meetings.OnGameLoaded()
        self.settle()

    # --- What can be seen ---

    def quest(self, number: int) -> StoryQuest:
        found = [quest for quest in self.quests if quest.has_text and quest.name == f"Story {number}"]
        assert len(found) == 1, (number, self.stories_shown)
        return found[0]

    @property
    def stories_shown(self) -> dict[str, tuple[str, list[str]]]:
        """The running ones: title -> text and people"""
        shown = [quest for quest in self.quests if quest.has_text and not quest.is_completed]
        assert all(quest.is_running for quest in shown) and len({quest.name for quest in shown}) == len(shown)
        return {quest.name: (quest.text, quest.people) for quest in shown}

    @property
    def completed(self) -> dict[str, str]:
        return {quest.name: quest.text for quest in self.quests if quest.has_text and quest.is_completed}

    def people(self, number: int) -> list[str]:
        return self.stories_shown[f"Story {number}"][1]
