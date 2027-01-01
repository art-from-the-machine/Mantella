"""The stories in the player's journal, with both sides together: Mantella's World Stories, and the real scripts of the game. They only hear of each
other through the messages between them. The language models and the rest of the game are made up"""
import random

import pytest

from src.http.communication_constants import communication_constants as comm_consts
from src.world_stories import game_messages
from tests.world_stories.journal_game import JournalGame
from tests.world_stories.story_world import PLAYER, WORLD_ID, World
from tests.world_stories.test_story_meetings import INN

ANNA, BJORN, CARLA, DAGNY, FREYA = "Anna Longhair", "Bjorn Oakhand", "Carla Swift", "Dagny Bluecloak", "Freya Stone"
NEWS = comm_consts.KEY_REQUESTTYPE_WORLDSTORIES_NEWS


class BothSides:
    def __init__(self, world: World):
        self.world, self.game = world, JournalGame()
        self.game.player.name = PLAYER
        self.game.listener.repository.worldID = WORLD_ID.removeprefix(PLAYER)
        for name in world.game.character_df["name"]:
            person = self.game.add(name)
            person.ids = tuple(int(form_id, 16) for form_id in (world.person(name).base_id, world.person(name).ref_id))

    def exchange(self) -> None:
        """What happens after the daily message: the game asks for news, until Mantella has nothing new"""
        self.game.listener.AskForStoryNews(self.game.consts)
        self.answer()

    def answer(self) -> None:
        for _ in range(12):
            self.game.settle()
            request = [message for message in self.game.sent if message[comm_consts.KEY_REQUESTTYPE] == NEWS][-1]
            self.world.stories.request_for_news(WORLD_ID, game_messages.read_news_request(request))
            self.world.work()
            reply = game_messages.write_news(request, self.world.stories.news(WORLD_ID))
            if reply[comm_consts.KEY_WORLDSTORIES_NEWSID] == game_messages.read_news_id(request):
                self.check()
                return
            self.game.take(reply)
            if not reply[comm_consts.KEY_WORLDSTORIES_ASKNEWS]:
                return
        raise AssertionError("The two sides never agree")

    def check(self) -> None:
        """The journal has every running story as Mantella knows it, with a line for everybody who is there, also while the player is about to meet them"""
        stories = [story for story in self.world.stories.news(WORLD_ID).journal if not story.has_ended]
        if self.game.repository.hideStoryQuests:
            assert self.game.stories_shown == {}
            return
        there = {name for name, person in self.game.known.items() if not person.is_dead}
        shown = {title: (text, [line.removesuffix(" +") for line in people]) for title, (text, people) in self.game.stories_shown.items()}
        assert shown == {story.title: (story.text or " ", [person.name for person in story.people if person.name in there]) for story in stories}

    def day(self, day: int) -> None:
        self.game.wait(max(0.0, (day - self.game.now) * 24))
        self.game.settle()
        self.world.day(day)
        self.exchange()

    def begin(self, day: int = 10) -> None:
        self.game.now = float(day)
        self.world.with_story()
        self.exchange()

    def talk(self, *names: str) -> None:
        self.game.talk(*(self.game.known[name] for name in names))
        self.world.talk(*names)
        self.game.end_talk()
        self.exchange()

    def load(self, saved, day: int) -> None:
        self.game.load(saved)
        self.world.load_save(day)
        self.exchange()

    @property
    def lines(self) -> list[str]:
        """Of the only story"""
        (_, people), = self.game.stories_shown.values()
        return people


@pytest.fixture
def both(world: World) -> BothSides:
    return BothSides(world)


def test_a_story_from_its_first_step_to_its_last(both: BothSides):
    both.begin()
    title = both.world.story.title
    assert both.game.stories_shown == {title: (both.world.story.just_happened, both.lines)} and both.lines[0] == ANNA and len(both.lines) == 3
    both.day(11)
    assert both.game.stories_shown[title][0] == both.world.story.steps[1].why_now
    both.talk(BJORN)
    assert f"{BJORN} +" in both.lines
    both.day(12)
    assert f"{BJORN} +" not in both.lines and BJORN in both.lines
    both.world.writer.status = "ends"
    both.day(13)
    assert both.game.stories_shown == {} and both.game.completed == {title: both.world.story.steps[3].why_now}
    both.day(14)
    assert list(both.game.completed) == [title]


def test_somebody_waits_meanwhile(both: BothSides):
    both.begin()
    both.world.judge.waiting.waits, both.world.judge.waiting.place = {BJORN: "He knows more"}, "The Bannered Mare"
    both.day(11)
    assert BJORN in both.lines and both.game.journal == [f"Meet {BJORN} at The Bannered Mare"] and both.lines[0] == ANNA
    both.world.judge.waiting.waits = {}
    both.game.go(INN)
    both.talk(BJORN)
    assert f"{BJORN} +" in both.lines and both.game.journal == []


def test_an_agreed_day_and_nobody_comes(both: BothSides):
    """While the meeting is ahead, Anna has a line for it as well"""
    waiting = both.world.judge.waiting
    both.world.config.world_stories_days_longest = 3
    both.begin()
    waiting.waits, waiting.place, waiting.days[ANNA], waiting.hours[ANNA] = {ANNA: "Dova agreed"}, "The Bannered Mare", 12, 20
    both.day(11)
    assert both.lines[0] == ANNA and both.game.journal == []
    both.day(12)
    waiting.waits = {}
    assert both.lines[0] == ANNA and len(both.game.journal) == 1
    both.game.wait(23.5)
    both.exchange()
    assert both.game.journal == [] and both.lines[0] == ANNA and len(both.world.story.steps) == 2


def test_a_reply_without_news(both: BothSides):
    """Such as after an error in Mantella. Everything stays as it is, also the ticks and what the player has selected"""
    both.begin()
    both.talk(BJORN)
    quest = next(quest for quest in both.game.quests if quest.has_text)
    quest.is_active = True
    shown = both.game.stories_shown
    both.game.take(game_messages.write_news({}, None))
    assert both.game.stories_shown == shown and quest.is_active and f"{BJORN} +" in both.lines
    both.exchange()
    assert both.game.stories_shown == shown and quest.is_active


def test_summaries_are_off(both: BothSides):
    """Nothing changes: she still wants to talk to the player"""
    both.world.judge.wants = {ANNA: "She needs help"}
    both.begin()
    shown = both.game.stories_shown
    assert both.game.listener._storyMessages
    both.world.config.conversation_summary_enabled = False
    both.world.stories.settings_changed()
    both.exchange()
    assert both.game.stories_shown == shown and both.game.listener._storyMessages


def test_world_stories_is_turned_off_and_on(both: BothSides):
    both.begin()
    shown = both.game.stories_shown
    both.world.config.world_stories_enabled = False
    both.answer()
    assert both.game.stories_shown == {} and both.game.completed == {}
    both.world.config.world_stories_enabled = True
    both.exchange()
    assert both.game.stories_shown == shown


def test_the_player_does_not_want_stories_in_the_journal(both: BothSides):
    both.game.switch(False)
    both.begin()
    both.day(11)
    assert both.game.stories_shown == {} and both.game.notices == []
    both.game.switch(True)
    both.exchange()
    assert both.lines[0] == ANNA


def test_the_buttons_of_the_world_tab(both: BothSides):
    """Start a Story, Write to the End, Go Back to This Step, Write This Step Again, and Delete This Story"""
    both.begin()
    both.world.start(FREYA)
    both.exchange()
    assert len(both.game.stories_shown) == 2
    both.world.press(both.world.stories.write_to_the_end(WORLD_ID, 1))
    both.exchange()
    first = both.world.all[0]
    assert both.game.stories_shown[first.title][0] == first.just_happened # The other steps wait for their days
    both.day(first.steps[1].day)
    both.world.stories.rewind(WORLD_ID, 1, 1)
    both.exchange()
    assert both.game.stories_shown[first.title][0] == first.just_happened
    both.world.press(both.world.stories.write_step_again(WORLD_ID, 1, 1))
    both.exchange()
    assert first.title not in both.game.stories_shown and len(both.game.stories_shown) == 2
    both.world.stories.delete_story(WORLD_ID, 2)
    both.exchange()
    assert len(both.game.stories_shown) == 1 and both.game.completed == {}


def test_the_player_changes_the_title_and_the_text(both: BothSides):
    both.begin()
    with both.world.store.changing() as record:
        record.stories[0].title, record.stories[0].just_happened = "The Lute", "Anna’s lute is gone."
    both.exchange()
    assert both.game.stories_shown["The Lute"][0] == "Anna's lute is gone."


def test_an_older_save(both: BothSides):
    both.begin()
    saved, shown = both.game.save(), both.game.stories_shown
    both.day(11)
    later = both.game.save()
    both.world.writer.status = "ends"
    both.day(12)
    assert both.game.completed
    both.load(saved, 10)
    assert both.game.stories_shown == shown and both.game.completed == {}
    both.day(11)
    both.day(12)
    assert len(both.game.completed) == 1 and both.game.stories_shown == {}
    both.load(later, 11)
    assert both.game.completed == {} and len(both.game.stories_shown) == 1


def test_a_save_from_before_the_story_and_from_before_the_journal(both: BothSides):
    saved = both.game.save()
    both.begin()
    both.load(saved, 9)
    assert both.game.stories_shown == {}
    both.day(10)
    assert both.lines[0] == ANNA


def test_somebody_dies(both: BothSides):
    both.begin()
    both.game.known[CARLA].is_dead = True
    both.world.is_like(CARLA, dead=True)
    both.day(11)
    assert CARLA not in both.lines
    both.game.known[ANNA].is_dead = True
    both.world.is_like(ANNA, dead=True)
    both.day(12)
    both.day(13)
    assert both.world.story.is_over() and both.game.stories_shown == {} and len(both.game.completed) == 1


@pytest.mark.parametrize("seed", range(12))
def test_random_play(world: World, seed: int):
    """After everything that happens, the journal has what Mantella knows (BothSides.check)"""
    both, rng = BothSides(world), random.Random(seed)
    names = [ANNA, BJORN, CARLA, DAGNY, FREYA]
    world.config.world_stories_days_longest = 3
    both.begin()
    world.config.world_stories_at_once, world.config.world_stories_additional, world.config.world_stories_new_per_day = 3, 2, 1
    world.config.world_stories_days_waits = 1
    saves = [(both.game.save(), 10)]
    today = 10
    waiting = world.judge.waiting
    for _ in range(25):
        waiting.place = rng.choice(["The Bannered Mare", "Somewhere", None])
        waiting.waits = {name: "They talked" for name in rng.sample(names, rng.choice([0, 0, 1, 2]))}
        waiting.days = {name: today + rng.randint(0, 3) for name in waiting.waits if rng.random() < 0.5}
        waiting.hours = {name: rng.randint(0, 24) for name in waiting.days if rng.random() < 0.7}
        world.writer.status = rng.choice(["goes on", "goes on", "ends"])
        action = rng.choice(["day", "day", "day", "day", "talk", "meet", "switch", "select", "save", "load", "off", "same", "go"])
        if action == "day":
            today += 1
            both.day(today)
        elif action == "talk":
            both.talk(*rng.sample(names, rng.choice([1, 2])))
        elif action == "meet":
            both.game.agree(both.game.known[rng.choice(names)], days_from_now=rng.randint(0, 2), hour=rng.choice([None, 23]))
            both.exchange()
        elif action == "switch":
            both.game.switch(both.game.repository.hideStoryQuests)
            both.check()
        elif action == "select" and both.game.stories_shown:
            title = rng.choice(list(both.game.stories_shown))
            quest = next(quest for quest in both.game.quests if quest.name == title and quest.has_text)
            quest.is_active = True
            both.exchange()
            assert quest.is_active
        elif action == "save":
            saves.append((both.game.save(), today))
        elif action == "load":
            saved, today = rng.choice(saves)
            is_hidden = both.game.repository.hideStoryQuests
            both.load(saved, today)
            assert both.game.repository.hideStoryQuests is is_hidden
        elif action == "off":
            world.config.world_stories_enabled = False
            both.exchange()
            assert both.game.stories_shown == {}
            world.config.world_stories_enabled = True
            both.exchange()
        elif action == "go":
            both.game.go(rng.choice([INN, "Whiterun"]))
            both.exchange()
        else:
            both.exchange()
