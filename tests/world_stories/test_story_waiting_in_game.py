"""People from a story wait for the player, with both sides together: Mantella's World Stories and the real script MantellaMeetings.psc of the game,
which only hear of each other through the messages between them (game_messages.py). The language models and the rest of the game are made up"""
import pytest

from src.http.communication_constants import communication_constants as comm_consts
from src.world_stories import game_messages
from src.world_stories.story_texts import steps_text
from tests.world_stories.story_world import MARE, PLAYER, WORLD_ID, World, section, since_last_step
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
            self.world.work() # A step can be due because of what the game has said
            reply = game_messages.write_news({}, self.world.stories.news(WORLD_ID))
            if reply[comm_consts.KEY_WORLDSTORIES_NEWSID] == self.news_id:
                return
            self.game.meetings.TakeStoryPeople(reply)
            self.news_id = reply[comm_consts.KEY_WORLDSTORIES_NEWSID]
        raise AssertionError("The two sides never agree")

    def day(self, day: float) -> None:
        """The game hears of the new day at once. With a fraction, the player arrives at that time after a long trip"""
        self.game.wait((day - self.game.now) * 24)
        self.world.day(int(day + 0.001))
        self.exchange()

    def begin(self, *names: str, place: str = "The Bannered Mare", at_hour: float = 0) -> None:
        """A story with one step on Day 10. On Day 11, these people begin to wait"""
        self.game.now = 10.0
        self.world.with_story()
        self.exchange()
        self.world.judge.waiting.waits, self.world.judge.waiting.place = {name: WHY for name in names}, place
        self.game.now += at_hour / 24
        self.day(11 + at_hour / 24)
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
    lines, new_memories = since_last_step(both.world.writer.prompts[-1])
    assert len(both.world.story.steps) == 2 and lines == [] and list(new_memories) == [ANNA]


def test_the_player_does_not_come(both: BothSides):
    """She waits for two days of 24 hours, as the setting of the test says"""
    both.begin(ANNA)
    both.day(12)
    assert len(both.game.journal) == 1 and len(both.world.story.steps) == 1
    both.day(13)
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


# --- How long they wait: the game counts the hours ---

def test_after_24_hours_the_next_step_comes_at_once(both: BothSides):
    """The player hears of it at 10 PM, so she waits until 10 PM of the next day. Then the step is written, and not only at midnight"""
    both.world.config.world_stories_days_waits = 1
    both.begin(ANNA, at_hour=22)
    both.day(12)
    both.game.wait(21.9)
    both.exchange()
    assert both.game.changes == 0 and len(both.world.story.steps) == 1 and len(both.game.journal) == 1
    both.game.wait(0.2)
    assert both.game.changes == 1
    both.exchange()
    assert both.game.journal == [] and [step.day for step in both.world.story.steps] == [10, 12] and both.world.shown == []
    assert f"{ANNA} waited for {PLAYER} at The Bannered Mare, but {PLAYER} did not show up." in section(both.world.writer.prompts[-1], SINCE)


def test_their_time_is_over_while_the_player_talks_to_somebody_from_the_story(both: BothSides):
    """It is Carla, and the step is written after the conversation"""
    both.world.config.world_stories_days_waits = 1
    both.begin(ANNA)
    both.game.wait(23.9)
    both.world.talk_to(CARLA)
    both.game.wait(0.2)
    both.exchange()
    assert len(both.world.story.steps) == 1
    both.world.end_talk(CARLA)
    both.exchange()
    assert len(both.world.story.steps) == 2 and both.game.journal == []


def test_a_save_from_while_they_waited(both: BothSides):
    """The hours that have passed are in the save"""
    both.world.config.world_stories_days_waits = 1
    both.begin(ANNA, at_hour=6)
    both.game.wait(10)
    both.game.meetings.OnGameLoaded()
    both.world.load_save(11)
    both.news_id = ""
    both.exchange()
    assert len(both.game.journal) == 1 and both.game.meetings.lines_shown == 1
    both.day(12)
    both.game.wait(5.9)
    both.exchange()
    assert len(both.world.story.steps) == 1
    both.game.wait(0.2)
    both.exchange()
    assert len(both.world.story.steps) == 2


# --- An agreed day, without MeetAt ---

def agree_on(both: BothSides, day: int, hour: int | None = None, name: str = ANNA, place: str = "The Bannered Mare") -> None:
    """What the language model answers from now on"""
    waiting = both.world.judge.waiting
    waiting.waits[name], waiting.days[name], waiting.hours[name], waiting.places[name] = WHY, day, hour, place


@pytest.fixture
def agreed(both: BothSides) -> BothSides:
    """The story has had one step on Day 10, and waits for a meeting until Day 14 at the latest"""
    both.world.config.world_stories_days_longest = 3
    both.game.now = 10.0
    both.world.with_story()
    both.exchange()
    return both


def test_the_player_keeps_the_agreed_day(agreed: BothSides):
    agree_on(agreed, 12, 20)
    agreed.day(11)
    assert agreed.game.journal == [] and agreed.world.shown == [] and len(agreed.world.story.steps) == 1
    agreed.day(12)
    assert agreed.game.notes == [f"{ANNA} will meet you at The Bannered Mare today at 8 PM."] and len(agreed.game.journal) == 1 and agreed.game.journal[0].endswith("at 8 PM")
    assert agreed.world.shown == [] and agreed.world.waiting == [] # Only the game knows of it now, so no second message comes
    agreed.game.go(INN)
    assert not agreed.stands(ANNA)
    agreed.game.go("Whiterun")
    agreed.game.wait(20.5)
    agreed.game.go(INN)
    assert agreed.stands(ANNA) and agreed.game.talk(agreed.people[ANNA]) == [f"{ANNA} and {PLAYER} meet here now, as they had agreed. {ANNA} was waiting for {PLAYER}. Reason: {WHY}"]
    agreed.game.end_talk()
    agreed.world.talk(ANNA)
    agreed.exchange()
    agreed.world.judge.waiting.waits.clear()
    assert len(agreed.world.story.steps) == 1 and agreed.game.journal == []
    agreed.day(agreed.world.story.next_step_day)
    lines, new_memories = since_last_step(agreed.world.writer.prompts[-1])
    assert len(agreed.world.story.steps) == 2 and lines == [] and list(new_memories) == [ANNA] and "did not show up" not in agreed.world.memories(ANNA)


def test_the_player_keeps_the_agreed_day_without_a_summary(agreed: BothSides):
    """A chat before the hour doesn't count. Afterwards, the next step and the question before it know that they have met"""
    met = f"{ANNA} waited for {PLAYER} at The Bannered Mare, and they met and talked on Day 12."
    agree_on(agreed, 12, 20)
    agreed.day(11)
    agreed.day(12)
    assert agreed.game.talk(agreed.people[ANNA]) == []
    agreed.exchange()
    agreed.world.talk_without_summary(ANNA)
    agreed.game.end_talk()
    assert len(agreed.game.journal) == 1 and met not in steps_text(agreed.world.story.steps, PLAYER)
    agreed.game.wait(20.5)
    agreed.game.go(INN)
    assert "meet here now" in agreed.game.talk(agreed.people[ANNA])[0]
    agreed.exchange()
    agreed.world.talk_without_summary(ANNA)
    agreed.game.end_talk()
    agreed.world.judge.waiting.waits.clear()
    agreed.day(agreed.world.story.next_step_day)
    assert len(agreed.world.story.steps) == 2 and all(met in prompt for prompt in (agreed.world.questions[-1], agreed.world.writer.prompts[-1]))


@pytest.mark.parametrize("hour, over", [(20, 23), (None, 24), (24, 27)])
def test_the_player_misses_the_agreed_day(agreed: BothSides, hour, over):
    agree_on(agreed, 12, hour)
    agreed.day(11)
    agreed.day(12)
    agreed.game.wait(over + 0.1)
    assert agreed.game.notes[-1] == f"{ANNA} waited for you at The Bannered Mare."
    agreed.exchange()
    assert len(agreed.world.story.steps) == 2 and f"{ANNA} waited for {PLAYER} at The Bannered Mare, but {PLAYER} did not show up." in agreed.world.memories(ANNA)
    assert agreed.world.memories(ANNA).count("did not show up") == 1 and [step for step in agreed.world.entries_in_files()[ANNA]] == [(1, 1), (1, 1, 1), (1, 2)]


@pytest.mark.parametrize("comes_to", [ANNA, BJORN, ""])
def test_two_meetings_one_after_the_other(agreed: BothSides, comes_to):
    agree_on(agreed, 12, 8)
    agree_on(agreed, 13, 12, BJORN, "Dragonsreach")
    agreed.world.game.places.take([f"{INN}|The Bannered Mare|Whiterun Hold|Whiterun", f"{JORRVASKR}|Dragonsreach|Whiterun Hold|Whiterun"], {"whiterun_hold": "Whiterun Hold"})
    places = {ANNA: INN, BJORN: JORRVASKR}
    for day, name, hour in ((11, None, 0), (12, ANNA, 8.5), (13, BJORN, 12.5)):
        agreed.day(day)
        assert len(agreed.world.story.steps) == 1
        if not name:
            continue
        assert agreed.game.notes[-1].startswith(f"{name} will meet you at ") and len(agreed.game.journal) == 1
        agreed.game.wait(hour)
        if comes_to == name:
            agreed.game.go(places[name])
            assert agreed.people[name].cell == places[name] and "meet here now" in agreed.game.talk(agreed.people[name])[0]
            agreed.game.end_talk()
            agreed.game.go("Whiterun")
        else:
            agreed.game.wait(3)
        del agreed.world.judge.waiting.waits[name] # The language model reads in the memories that it is settled
        agreed.exchange()
    agreed.day(agreed.world.story.next_step_day)
    assert len(agreed.world.story.steps) >= 2
    missed = [name for name in (ANNA, BJORN) if "did not show up" in agreed.world.memories(name)]
    assert missed == [name for name in (ANNA, BJORN) if name != comes_to] and all(f"{name} waited for {PLAYER}" in agreed.world.writer.prompts[1] for name in missed)


def test_an_agreed_day_without_a_place_and_somebody_outside(agreed: BothSides):
    agree_on(agreed, 12, 20, place="")
    agreed.day(11)
    agreed.day(12)
    assert agreed.world.shown == [f"{ANNA} will meet you in Whiterun today at 8 PM."] and len(agreed.game.journal) == 1 and agreed.game.notes == []
    agreed.game.wait(22.9)
    agreed.exchange()
    assert len(agreed.world.story.steps) == 1
    agreed.game.wait(0.2)
    agreed.exchange()
    assert len(agreed.world.story.steps) == 2 and agreed.game.journal == [] and f"waited for {PLAYER} in Whiterun, but" in agreed.world.memories(ANNA)


def test_an_agreed_day_without_a_place_and_somebody_in_a_building(agreed: BothSides):
    """The place where they are becomes the place of the meeting"""
    agreed.people[ANNA].cell = JORRVASKR
    agreed.world.game.places.take([f"{JORRVASKR}|Jorrvaskr|Whiterun Hold|Whiterun"], {"whiterun_hold": "Whiterun Hold"})
    agree_on(agreed, 12, 20, place="")
    agreed.day(11)
    agreed.day(12)
    assert agreed.game.notes == [f"{ANNA} will meet you at Jorrvaskr today at 8 PM."] and agreed.world.shown == [] and len(agreed.game.journal) == 1


def test_a_save_from_before_the_agreed_day(agreed: BothSides):
    agree_on(agreed, 12, 20)
    agreed.day(11)
    agreed.day(12)
    before, agreed.game = agreed.game, Game()
    agreed.game.known, agreed.game.now, agreed.news_id = before.known, 11.5, ""
    agreed.world.load_save(11)
    agreed.exchange()
    assert agreed.game.journal == [] and len(agreed.world.story.steps) == 1
    agreed.day(12)
    assert len(agreed.game.journal) == 1 and len(agreed.game.notes) == 1


def test_meet_at_with_somebody_who_has_an_agreed_day(agreed: BothSides):
    """The new agreement takes the place of the old one"""
    agree_on(agreed, 13)
    agreed.day(11)
    agreed.game.agree(agreed.people[ANNA], days_from_now=1, hour=None, place="Jorrvaskr", place_id=JORRVASKR)
    agreed.exchange()
    agreed.world.judge.waiting.waits.clear()
    for day in (12, 13):
        agreed.day(day)
    agreed.game.wait(0.1) # The whole of Day 12 is over
    agreed.exchange()
    assert agreed.game.journal == [] and len(agreed.world.questions) == 1 and len(agreed.world.story.steps) == 2
    assert f"{ANNA} waited for {PLAYER} at Jorrvaskr, but {PLAYER} did not show up." in section(agreed.world.writer.prompts[-1], SINCE)


def meeting_tonight(both: BothSides) -> None:
    """Day 12, on which Anna has agreed to meet the player at 8 PM. The game has made a meeting of it"""
    agree_on(both, 12, 20)
    both.day(11)
    both.day(12)
    both.world.judge.waiting.waits.clear()
    assert len(both.game.journal) == 1 and both.world.waiting == []


def turn_off(both: BothSides, setting: str) -> None:
    setattr(both.world.config, setting, False)
    both.world.stories.settings_changed()


@pytest.mark.parametrize("change", [
    lambda both: both.world.stories.delete_story(WORLD_ID, 1),
    lambda both: both.world.stories.write_step_again(WORLD_ID, 1, 1),
    lambda both: both.world.stories.write_next_step(WORLD_ID, 1),
    lambda both: turn_off(both, "world_stories_enabled")], ids=["deleted", "written again", "next step", "turned off"])
def test_the_agreed_meeting_is_called_off_with_its_story(agreed: BothSides, change):
    """The line in the journal disappears, and nobody waits because of the old step any more"""
    meeting_tonight(agreed)
    agreed.exchange()
    assert len(agreed.game.journal) == 1 # Not by itself
    change(agreed)
    agreed.world.work()
    agreed.exchange()
    assert agreed.game.journal == [] and agreed.game.agreed == [] and not agreed.game.meetings.IsStoryExpectingPlayer()
    agreed.game.wait(20.5)
    agreed.game.go(INN)
    assert not agreed.stands(ANNA) and agreed.game.talk(agreed.people[ANNA]) == []
    assert not any("waited for you" in note for note in agreed.game.notes)


def test_the_agreed_meeting_is_called_off_by_rewinding(agreed: BothSides):
    """It came of the second step, which is deleted"""
    agreed.world.config.world_stories_days_longest = 1
    agreed.day(11)
    assert len(agreed.world.story.steps) == 2
    agree_on(agreed, 12, 20)
    agreed.day(12)
    agreed.world.judge.waiting.waits.clear()
    assert len(agreed.game.journal) == 1 and len(agreed.world.story.steps) == 2
    agreed.world.stories.rewind(WORLD_ID, 1, 1)
    agreed.exchange()
    assert agreed.game.journal == [] and agreed.game.agreed == []


def test_somebody_is_at_the_place_when_their_story_is_deleted(agreed: BothSides):
    """She stays until the player leaves, as after every meeting"""
    meeting_tonight(agreed)
    agreed.game.wait(20.5)
    agreed.game.go(INN)
    assert agreed.stands(ANNA)
    agreed.world.stories.delete_story(WORLD_ID, 1)
    agreed.exchange()
    assert agreed.stands(ANNA) and agreed.game.journal == [] and agreed.game.talk(agreed.people[ANNA]) == []
    agreed.game.end_talk()
    agreed.game.go("Whiterun")
    assert not agreed.stands(ANNA) and agreed.people[ANNA].position == (5.0, 6.0, 7.0)


@pytest.mark.parametrize("is_deleted", [False, True])
def test_a_missed_agreed_meeting_and_the_next_talk(agreed: BothSides, is_deleted):
    """Anna says that she waited, also after the next step was written, but not after her story was deleted"""
    meeting_tonight(agreed)
    agreed.game.wait(23.5)
    agreed.exchange()
    assert len(agreed.world.story.steps) == 2
    if is_deleted:
        agreed.world.stories.delete_story(WORLD_ID, 1)
        agreed.exchange()
    told = agreed.game.talk(agreed.people[ANNA])
    assert told == [] if is_deleted else told[0].startswith(f"{ANNA} waited for {PLAYER} at The Bannered Mare, as they had agreed")
    agreed.game.end_talk()
    agreed.exchange()
    assert agreed.world.stories.news(WORLD_ID).story_meetings == ()


def test_other_meetings_stay_when_a_story_is_deleted(agreed: BothSides):
    """Those from MeetAt are the player's own, also with somebody from the story"""
    meeting_tonight(agreed)
    agreed.game.agree(agreed.people[BJORN], days_from_now=1)
    agreed.exchange()
    assert len(agreed.game.journal) == 2
    agreed.world.stories.delete_story(WORLD_ID, 1)
    agreed.exchange()
    assert len(agreed.game.journal) == 1 and BJORN in agreed.game.journal[0]


def test_the_agreed_meeting_after_loading_a_save(agreed: BothSides):
    """The game asks anew, and the meeting still counts"""
    meeting_tonight(agreed)
    agreed.world.load_save(12)
    agreed.news_id = ""
    agreed.game.meetings.OnGameLoaded()
    agreed.exchange()
    assert len(agreed.game.journal) == 1 and len(agreed.world.story.steps) == 1


def test_a_meeting_after_the_limit_does_not_stop_the_story(agreed: BothSides):
    agreed.game.agree(agreed.people[ANNA], days_from_now=9)
    agreed.exchange()
    agreed.day(11)
    assert len(agreed.world.story.steps) == 2 and len(agreed.game.journal) == 1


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
    assert [step.day for step in both.world.story.steps] == [10, 11] and both.world.questions == [] # At once
    assert f"{ANNA} waited for {PLAYER} at The Bannered Mare, but {PLAYER} did not show up." in section(both.world.writer.prompts[-1], SINCE)


@pytest.mark.parametrize("days", [1, 5])
def test_somebody_who_waits_agrees_on_another_meeting(both: BothSides, days):
    """The new one counts, also if it is after the days the story waits"""
    both.begin(ANNA)
    both.world.config.world_stories_days_longest = 5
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
