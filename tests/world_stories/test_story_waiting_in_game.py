"""People from a story wait for the player, with both sides together: Mantella's World Stories and the real script MantellaMeetings.psc of the game,
which only hear of each other through the messages between them (game_messages.py). The language models and the rest of the game are made up"""
import pytest

from src.http.communication_constants import communication_constants as comm_consts
from src.world_stories import game_messages
from tests.world_stories.story_world import MARE, PLAYER, WORLD_ID, World, section
from tests.world_stories.test_story_meetings import INN, JORRVASKR, Game, Person

ANNA, BJORN, CARLA = "Anna Longhair", "Bjorn Oakhand", "Carla Swift"
WHY = "Dova has agreed to come along"
SINCE = "## Since the Last Step"
assert MARE == INN


class BothSides:
    def __init__(self, world: World):
        self.world, self.game = world, Game()
        self.game.player.name = PLAYER
        self.people = {name: Person(name, "Whiterun", (5.0, 6.0, 7.0)) for name in (ANNA, BJORN, CARLA)}
        for name, person in self.people.items():
            person.ids = tuple(int(form_id, 16) for form_id in (world.person(name).base_id, world.person(name).ref_id))
        self.game.known = dict(self.people)
        self.news_id = ""

    def exchange(self) -> None:
        """The game's requests for news, one after the other, until Mantella has nothing new. Only what fits into a message gets to the other side"""
        for _ in range(6):
            request = self.game.request() | {comm_consts.KEY_WORLDSTORIES_NEWSID: self.news_id}
            if self.game.meetings.next_try == 0.1:
                self.game.meetings.next_try = None
                self.game.meetings.OnUpdate()
            self.world.stories.request_for_news(WORLD_ID, game_messages.read_news_request(request))
            reply = game_messages.write_news({}, self.world.stories.news(WORLD_ID))
            if reply[comm_consts.KEY_WORLDSTORIES_NEWSID] == self.news_id:
                return
            self.game.meetings.TakeStoryPeople(reply)
            self.news_id = reply[comm_consts.KEY_WORLDSTORIES_NEWSID]
        raise AssertionError("The two sides never agree")

    def day(self, day: int) -> None:
        self.game.wait((day - self.game.now) * 24)
        self.world.day(day)
        self.exchange()

    def begin(self, *names: str, place: str = "The Bannered Mare") -> None:
        """A story with one step on Day 10. On Day 11, these people begin to wait"""
        self.game.now = 10.0
        self.world.with_story()
        self.exchange()
        self.world.judge.waiting.waits, self.world.judge.waiting.place = {name: WHY for name in names}, place
        self.day(11)
        self.world.judge.waiting.waits = {}

    def talk(self, *names: str) -> list[str]:
        """Remembered, with what it is told. The game says with it where the player is"""
        message = {comm_consts.KEY_CONTEXT: {comm_consts.KEY_CONTEXT_STORYPLACE: self.game.place_here}}
        told = self.world.talk(*names, at=game_messages.read_place_here(message))
        assert self.game.talk(*(self.people[name] for name in names)) == [] # Nobody is told by both
        self.game.end_talk()
        self.exchange()
        return told

    def stands(self, name: str) -> bool:
        return self.game.stands(self.people[name])


@pytest.fixture
def both(world: World) -> BothSides:
    return BothSides(world)


def test_the_player_comes_to_the_place(both: BothSides):
    both.begin(ANNA, BJORN)
    assert both.game.journal == [f"Meet {ANNA} at The Bannered Mare", f"Meet {BJORN} at The Bannered Mare"]
    assert both.world.shown == [f"{ANNA} and {BJORN} are waiting for you at The Bannered Mare."]
    both.day(12)
    assert len(both.world.story.steps) == 1
    both.game.go(INN)
    assert both.stands(ANNA) and both.stands(BJORN) and not both.stands(CARLA)
    assert both.talk(ANNA)[0] == f"{ANNA} and {BJORN} are waiting here for {PLAYER}. The reason of {ANNA}: {WHY}"
    assert both.game.journal == [] and both.world.shown == [] and both.stands(ANNA) and both.stands(BJORN) # Until the player leaves
    both.game.go("Whiterun")
    assert not both.stands(ANNA) and both.people[BJORN].position == (5.0, 6.0, 7.0)
    both.day(13)
    assert len(both.world.story.steps) == 2 and SINCE not in both.world.writer.prompts[-1]


def test_the_player_does_not_come(both: BothSides):
    both.begin(ANNA)
    for day in (12, 13):
        both.day(day)
        assert len(both.game.journal) == 1 and len(both.world.story.steps) == 1
    both.day(14)
    assert both.game.journal == [] and both.world.shown == [] and len(both.world.story.steps) == 2
    assert f"{ANNA} waited for {PLAYER} at The Bannered Mare, but {PLAYER} did not show up." in section(both.world.writer.prompts[-1], SINCE)
    both.game.go(INN)
    assert not both.stands(ANNA)


def test_the_button_go_on_without_me(both: BothSides):
    both.begin(ANNA)
    both.world.go_on_without_me()
    both.exchange()
    assert both.game.journal == [] and both.world.shown == []


def test_a_place_nobody_knows(both: BothSides):
    """They wait where the first one of them is. Whoever is in a building stays in it, and the others are brought there"""
    both.people[ANNA].cell = JORRVASKR
    both.world.game.places.take([f"{INN}|The Bannered Mare|Whiterun Hold|Whiterun", f"{JORRVASKR}|Jorrvaskr|Whiterun Hold|Whiterun"], {"whiterun_hold": "Whiterun Hold"})
    both.begin(ANNA, BJORN, place="The house of a friend")
    assert both.world.shown == [f"{ANNA} and {BJORN} are waiting for you at Jorrvaskr."]
    both.game.go(JORRVASKR)
    assert both.people[BJORN].cell == JORRVASKR and both.game.place_here == JORRVASKR
    assert both.talk(BJORN)[0].startswith(f"{BJORN} and {ANNA} are waiting here for {PLAYER}.")
    assert both.game.journal == []


def test_a_place_nobody_knows_and_everybody_is_outside(both: BothSides):
    both.begin(ANNA, place="The market")
    assert both.world.shown[0].startswith(f"{ANNA} is waiting for you ") and "Whiterun" in both.world.shown[0]
    assert len(both.game.journal) == 1 and both.game.meetings.aliases[25].reference is both.people[ANNA] # The arrow leads to her
    assert both.talk(ANNA)[0].startswith(f"{ANNA} is waiting here for {PLAYER}.") and both.people[ANNA].moved_to == []
    assert both.game.journal == [] and both.world.waiting == []


def test_one_of_them_is_not_found(both: BothSides):
    del both.game.known[BJORN]
    both.begin(ANNA, BJORN)
    assert both.world.shown == [f"{ANNA} is waiting for you at The Bannered Mare."] and len(both.game.journal) == 1
    both.game.known[BJORN] = both.people[BJORN] # The player has come near the place where he lives
    both.exchange()
    assert both.world.shown == [f"{ANNA} and {BJORN} are waiting for you at The Bannered Mare."] and len(both.game.journal) == 2
    del both.game.known[BJORN]
    both.exchange()
    both.game.go(INN)
    assert both.talk(ANNA)[0] == f"{ANNA} is waiting here for {PLAYER}. {BJORN} did not come. Reason: {WHY}"


def test_nobody_is_found(both: BothSides):
    """They wait in the town they live in, until the player comes there"""
    both.game.known = {}
    both.begin(ANNA)
    assert both.world.shown == [f"{ANNA} is waiting for you in Whiterun."] and both.game.journal == []
    both.game.known = dict(both.people)
    both.exchange()
    assert len(both.game.journal) == 1 and both.game.meetings.aliases[25].reference is both.people[ANNA]


def test_somebody_dies_while_they_wait(both: BothSides):
    both.begin(ANNA, BJORN)
    both.people[BJORN].is_dead = True
    both.world.is_like(BJORN, dead=True)
    both.game.go(INN)
    assert both.game.changes == 1 and not both.stands(BJORN) and len(both.game.journal) == 1
    both.exchange()
    assert both.world.shown == [f"{ANNA} is waiting for you at The Bannered Mare."]
    both.day(12)
    assert both.game.journal == [] and len(both.world.story.steps) == 2 # The step is written differently now


def test_world_stories_is_turned_off(both: BothSides):
    both.begin(ANNA)
    both.world.config.world_stories_enabled = False
    both.exchange()
    assert both.game.journal == [] and not both.game.meetings.DoesStoryWait()


def test_a_save_from_before_the_waiting(both: BothSides):
    """The game's own save has no line in its journal then. Later, the waiting comes back on its day"""
    both.begin(ANNA)
    both.day(12)
    before, both.game = both.game, Game()
    both.game.known, both.game.now, both.news_id = before.known, 10.5, ""
    both.world.load_save(10)
    both.exchange()
    assert both.game.journal == [] and both.world.shown == []
    both.day(11)
    assert both.game.journal == [f"Meet {ANNA} at The Bannered Mare"]


def test_a_save_in_which_somebody_waited_who_has_talked_since(both: BothSides):
    """Loading it brings the waiting back. Until Mantella has said so, the game goes by what was saved"""
    both.begin(ANNA)
    saved = [list(both.game.meetings._waitNames), both.game.journal]
    both.game.go(INN)
    both.day(12)
    both.talk(ANNA)
    assert both.game.journal == [] and both.world.waiting == []
    both.world.load_save(11)
    both.news_id = ""
    both.exchange()
    assert [list(both.game.meetings._waitNames), both.game.journal] == saved


# --- MeetAt with somebody from a story ---

def test_a_story_does_not_go_on_before_the_meeting(both: BothSides):
    both.game.now = 10.0
    both.world.with_story()
    both.game.agree(both.people[ANNA], days_from_now=2, hour=20)
    both.exchange()
    both.day(11)
    both.day(12)
    assert len(both.world.story.steps) == 1 and both.world.questions == []
    both.game.wait(21)
    both.game.go(INN)
    assert both.stands(ANNA) and "meet here now" in both.game.talk(both.people[ANNA])[0]
    both.game.end_talk()
    both.exchange()
    both.day(14)
    assert len(both.world.story.steps) == 2 and SINCE not in both.world.writer.prompts[-1]


def test_a_missed_meeting_with_somebody_from_a_story(both: BothSides):
    both.game.now = 10.0
    both.world.with_story()
    both.game.agree(both.people[ANNA], days_from_now=1, hour=20)
    both.exchange()
    both.day(11)
    both.game.wait(23.5)
    assert both.game.notes[-1] == f"{ANNA} waited for you at The Bannered Mare."
    both.exchange()
    both.day(12)
    assert len(both.world.story.steps) == 2 and both.world.questions == []
    assert f"{ANNA} waited for {PLAYER} at The Bannered Mare, but {PLAYER} did not show up." in section(both.world.writer.prompts[-1], SINCE)


@pytest.mark.parametrize("days", [1, 5])
def test_somebody_who_waits_agrees_on_another_meeting(both: BothSides, days):
    """The new one counts, also if it is after the days the story waits"""
    both.begin(ANNA)
    both.game.agree(both.people[ANNA], days_from_now=days, hour=20, place="Jorrvaskr", place_id=JORRVASKR)
    both.exchange()
    assert both.world.shown == [] and len(both.game.journal) == 1 and "Jorrvaskr" in both.game.journal[0]
    both.game.go(INN)
    assert not both.stands(ANNA)
    both.game.go("Whiterun")
    for day in range(12, 12 + days):
        both.day(day)
        assert len(both.world.story.steps) == 1
    both.game.wait(20.5)
    both.game.go(JORRVASKR)
    assert both.people[ANNA].cell == JORRVASKR and "meet here now" in both.game.talk(both.people[ANNA])[0]
    both.game.end_talk()
    both.exchange()
    both.game.go("Whiterun")
    both.day(both.world.story.next_step_day)
    assert len(both.world.story.steps) == 2 and "did not show up" not in both.world.writer.prompts[-1]


def test_the_other_meeting_is_missed(both: BothSides):
    both.begin(ANNA)
    both.game.agree(both.people[ANNA], days_from_now=1, hour=20, place="Jorrvaskr", place_id=JORRVASKR)
    both.exchange()
    both.day(12)
    both.game.wait(23.7)
    both.exchange()
    assert both.game.journal == []
    both.day(13)
    since = section(both.world.writer.prompts[-1], SINCE)
    assert f"{ANNA} waited for {PLAYER} at Jorrvaskr, but {PLAYER} did not show up." in since and "The Bannered Mare" not in since


def test_somebody_who_waits_travels_with_the_player(both: BothSides):
    both.begin(ANNA, BJORN)
    both.people[BJORN].follows = True
    both.world.is_like(BJORN, follower=True)
    both.day(12)
    assert both.world.shown == [f"{BJORN} wants to talk to you.", f"{ANNA} is waiting for you at The Bannered Mare."]
    assert both.game.journal == [f"Meet {ANNA} at The Bannered Mare"]
    both.game.go(INN)
    assert both.stands(ANNA) and not both.stands(BJORN) and both.talk(ANNA, BJORN)[0].startswith(f"{ANNA} is waiting here for {PLAYER}.")
    assert both.game.journal == [] and both.world.shown == []


def test_a_meeting_with_somebody_who_is_in_no_story(both: BothSides):
    both.game.now = 10.0
    both.world.with_story()
    both.game.agree(Person("Hulda", INN), days_from_now=3)
    both.exchange()
    both.day(11)
    assert len(both.world.story.steps) == 2
