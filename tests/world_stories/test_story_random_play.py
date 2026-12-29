"""Random play: days, older saves, conversations, buttons and failures in any order, also while a request is on its way. After every action,
the stories and the memory files have to fit together. The same number always gives the same game, so a failure can be repeated"""
import random

import pytest

from src.world_stories import story_keeper, world_stories
from src.world_stories.editable_list import ChangeRefused
from src.world_stories.names_in_game import NamesInGame
from src.world_stories.player_talks import wishes
from src.world_stories.story import WAITING, WRITTEN, Story
from tests.world_stories.story_world import RIFTEN, WHITERUN, WORLD_ID, World

NAMES = [name for name, _ in WHITERUN + RIFTEN]
NO_SERVICE = "no service" # The only error that may be in the log


class RandomPlayer:
    """Does something the player could do. The names of the methods in ACTIONS are drawn, those that are there twice more often"""

    ACTIONS = ["next_day"] * 5 + ["skip_days", "older_save", "older_save", "same_day", "load_save", "load_save", "start_talk", "start_talk", "start_talk", "join_talk",
                                  "end_talk", "next_step", "to_the_end", "rewind", "write_again", "start_story", "delete", "end_story", "service_fails", "change_step",
                                  "change_memory", "restart", "somebody_dies", "somebody_follows", "somebody_is_renamed", "somebody_wants_to_talk", "somebody_wants_to_talk"]
    DURING_A_REQUEST = ["next_day", "older_save", "load_save", "start_talk", "join_talk", "end_talk", "rewind", "delete", "end_story", "change_step", "change_memory"]

    def __init__(self, world: World, seed: int):
        self.world = world
        self.rng = random.Random(seed)
        self.day = 10
        self.talking: list[str] = []
        self.told: set[tuple[str, str]] = set() # Whom the running conversation was told about, and the text of the step
        self.done: list[str] = [] # For the message of a test that fails
        world.rng.seed(seed)
        world.config.world_stories_at_once = self.rng.choice([1, 2, 3])
        world.config.world_stories_additional = self.rng.choice([0, 1])
        world.config.world_stories_days_shortest = self.rng.choice([0, 1])
        world.config.world_stories_days_longest = self.rng.choice([1, 2, 3])
        world.config.world_stories_most_steps = self.rng.choice([2, 4, 6])
        for name in self.rng.sample(NAMES, 4):
            self.rename(name)
        world.day(self.day)

    def act(self) -> None:
        self.world.time += self.rng.choice([1, 50])
        action = self.rng.choice(self.ACTIONS)
        self.world.writer.while_asking = self.world.judge.while_asking = self.interrupt if self.rng.random() < 0.35 else None
        self.do(action)
        self.world.work()
        self.world.writer.while_asking = self.world.judge.while_asking = None

    def interrupt(self) -> None:
        """Once, while a request is on its way"""
        self.world.writer.while_asking = self.world.judge.while_asking = None
        self.do(self.rng.choice(self.DURING_A_REQUEST), "during a request: ")

    def do(self, action: str, when: str = "") -> None:
        self.done.append(f"{when}{action} (Day {self.day}, in a conversation: {self.talking})")
        try:
            getattr(self, action)()
        except ChangeRefused:
            pass

    def story(self) -> Story | None:
        return self.rng.choice(self.world.all or [None])

    def number_and_step(self) -> tuple[int, int]:
        story = self.story()
        return (story.number, self.rng.randint(1, len(story.steps))) if story else (1, 1)

    # --- Days and saves ---

    def go_to(self, day: int, is_without_conversation: bool = False) -> None:
        self.day = max(5, day)
        self.world.answer_questions(self.world.send_day(self.day, self.rng.choice([None, None, "the_rift", "whiterun_hold"]), is_without_conversation))

    def next_day(self) -> None:
        self.go_to(self.day + 1)

    def skip_days(self) -> None:
        self.go_to(self.day + self.rng.randint(2, 9))

    def older_save(self) -> None:
        self.go_to(self.day - self.rng.randint(1, 5))

    def same_day(self) -> None:
        self.go_to(self.day)

    def load_save(self) -> None:
        """One without a conversation, also in the middle of one"""
        self.talking, self.told = [], set()
        self.go_to(self.day - self.rng.randint(0, 4), is_without_conversation=True)

    def restart(self) -> None:
        if not self.talking:
            self.world.start_again()

    # --- Conversations ---

    def start_talk(self) -> None:
        if not self.talking:
            self.talking = self.rng.sample(NAMES, self.rng.randint(1, 3))
            if self.world.wanting and self.rng.random() < 0.7: # They come to the player
                self.talking = [self.name_of(self.world.wanting[0])]
            self.told = set()
            self.world.talk_to(*self.talking)
            self.tell()

    def name_of(self, name_in_game: str) -> str:
        """Everybody has a first name of their own"""
        return next(name for name in NAMES if name.split(" ")[0] == name_in_game.split(" ")[0])

    def tell(self) -> None:
        """What the conversation is told about the people in it: each of them once, and everything they want now. That can be two things at
        once, because of a story that is over and because of the next one"""
        already_told = {name for name, _ in self.told}
        names = [self.name_of(event) for event in self.world.tell(*self.talking) if " wants to talk to " in event]
        assert not already_told & set(names) and set(names) <= set(self.talking), f"{names} {self.told}"
        wanted = [(name, text) for name, _, text in wishes_now(self.world) if name in names]
        assert sorted(names) == sorted(name for name, _ in wanted)
        self.told |= set(wanted)

    def join_talk(self) -> None:
        if self.talking:
            name = self.rng.choice([name for name in NAMES if name not in self.talking])
            self.talking.append(name)
            self.world.join_talk(name)
            self.tell()

    def end_talk(self) -> None:
        """Whoever was told about and remembers it has talked to the player. Everybody else still wants to"""
        if self.talking:
            talking, self.talking = self.talking, []
            before = wishes_now(self.world)
            remembered = talking if self.rng.random() < 0.7 else []
            self.world.save_talk(*remembered)
            have_talked = {(name, text) for name, text in self.told if name in remembered}
            assert wishes_now(self.world) == [wish for wish in before if (wish[0], wish[2]) not in have_talked], f"{before} {self.told} {remembered}"
            self.told = set()

    def somebody_wants_to_talk(self) -> None:
        """After every step from now on, or nobody any more"""
        self.world.judge.wants = {name: "a reason" for name in self.rng.sample(NAMES, self.rng.choice([0, 5, 14]))}

    # --- Buttons ---

    def start_story(self) -> None:
        self.world.stories.start_story(WORLD_ID, self.world.person(self.rng.choice(NAMES)))

    def next_step(self) -> None:
        self.world.stories.write_next_step(WORLD_ID, self.number_and_step()[0])

    def to_the_end(self) -> None:
        self.world.stories.write_to_the_end(WORLD_ID, self.number_and_step()[0])

    def write_again(self) -> None:
        self.world.stories.write_step_again(WORLD_ID, *self.number_and_step())

    def rewind(self) -> None:
        self.world.stories.rewind(WORLD_ID, *self.number_and_step())

    def end_story(self) -> None:
        self.world.stories.end_story(WORLD_ID, self.number_and_step()[0])

    def delete(self) -> None:
        if self.rng.random() < 0.4:
            self.world.stories.delete_story(WORLD_ID, self.number_and_step()[0])

    def change_step(self) -> None:
        self.world.editor.change_step(WORLD_ID, *self.number_and_step(), "changed")

    def change_memory(self) -> None:
        if story := self.story():
            step = self.rng.randint(1, len(story.steps))
            self.world.editor.change_memory(WORLD_ID, story.number, step, story.steps[step - 1].memories[0].person, f"changed {self.rng.random()}")

    # --- What happens in the game, and to the service ---

    def service_fails(self) -> None:
        self.rng.choice([self.world.writer, self.world.judge]).answer_next(ConnectionError(NO_SERVICE))

    def somebody_dies(self) -> None:
        self.world.is_like(self.rng.choice(NAMES), dead=self.rng.random() < 0.3) # Or is alive again

    def somebody_follows(self) -> None:
        self.world.is_like(self.rng.choice(NAMES), follower=self.rng.random() < 0.5)

    def somebody_is_renamed(self) -> None:
        name = self.rng.choice(NAMES)
        if name not in self.talking:
            self.rename(name)

    def rename(self, name: str) -> None:
        self.world.is_like(name, game_name=f"{name.split(' ')[0]} {self.rng.choice(['Rot', 'Blau', 'Weiss'])}")


def check_stories(stories: list[Story], today: int, is_talking: bool) -> None:
    for story in stories:
        days = [step.day for step in story.steps]
        assert days == sorted(days), f"The days of story {story.number} are out of order: {days}"
        assert sum(step.result_id == "plot_twist" for step in story.steps) <= 2, f"Story {story.number} has too many plot twists"
        if not is_talking: # Otherwise, a story can wait for the end of the conversation
            assert [step.is_waiting for step in story.steps] == [day > today for day in days], f"Story {story.number} doesn't fit Day {today}: {days}"
    unfinished = [story for story in stories if not story.is_over() and not story.is_fully_written() and not story.steps[0].is_waiting]
    people = [person.name for story in unfinished for person in story.people()]
    assert len(people) == len(set(people)), f"Somebody is in two stories: {[(story.number, [person.name for person in story.people()]) for story in unfinished]}"


def wishes_now(world: World) -> list[tuple[str, int, str]]:
    """Who wants to talk to the player: name, number of the story, and the text of the step"""
    with world.store.reading() as record:
        return [(wish.person.name, wish.story, wish.what_happened) for wish in wishes(record)]


def check_wishes(world: World, today: int) -> None:
    """Only the newest step of a story counts, nothing comes from a day the loaded save does not know, and the game hears exactly this"""
    expected: list[str] = []
    for story in world.all:
        happened = [step for step in story.steps if step.day <= today]
        for step in story.steps:
            assert all(wants.talked_day is None or wants.talked_day <= today for wants in step.wants_to_talk), f"Somebody in story {story.number} has talked in the future"
            assert not (step.is_written_ahead and step.wants_to_talk)
        if happened and not any(step.is_written_ahead for step in story.steps if step not in happened):
            expected += [wants.person.name for wants in happened[-1].wants_to_talk if wants.talked_day is None]
    assert sorted(name for name, _, _ in wishes_now(world)) == sorted(expected)
    news = world.stories.news(WORLD_ID)
    assert {person.name.split(" ")[0] for person in news.can_come} <= {name.split(" ")[0] for name in expected}
    assert len(news.can_come) == len(set(news.can_come)) and len(news.messages) <= 1 and (news.messages or not news.can_come)


def check_memories(stories: list[Story], files: dict[str, list[tuple[int, int]]], names: NamesInGame, is_talking: bool) -> None:
    """Every entry is in the file of the right person exactly once, and nothing else is"""
    expected: dict[str, list[tuple[int, int]]] = {}
    for story in stories:
        for number, step in enumerate(story.steps, start=1):
            for entry in step.memories:
                if entry.state == WRITTEN:
                    expected.setdefault(entry.name_in_file, []).append((story.number, number))
                if not is_talking:
                    assert step.is_waiting or entry.state != WAITING, f"{entry.person.name} has no entry of step {number} of story {story.number}"
                    assert entry.state != WRITTEN or entry.name_in_file == (names.name_of(entry.person) or entry.person.name), f"The entry of {entry.person.name} is in the wrong file"
    if not is_talking: # The memories of the people in a conversation stay as they are until it is over
        assert {name: sorted(entries) for name, entries in files.items()} == {name: sorted(entries) for name, entries in expected.items()}


def play(world: World, seed: int, monkeypatch: pytest.MonkeyPatch, actions: int = 45) -> None:
    errors: list[str] = []
    for module in (world_stories, story_keeper):
        monkeypatch.setattr(module.log, "error", lambda message, *_, **__: errors.append(str(message)))
    player = RandomPlayer(world, seed)
    for _ in range(actions):
        player.act()
        last = "Last actions:\n" + "\n".join(player.done[-10:])
        assert all(error.endswith(NO_SERVICE) for error in errors), f"{errors}\n{last}"
        with world.store.reading() as record:
            names = record.names.copy()
        try:
            check_stories(world.all, player.day, bool(player.talking))
            if not player.talking: # Otherwise, a story can wait for the end of the conversation
                check_wishes(world, player.day)
            check_memories(world.all, world.entries_in_files(), names, bool(player.talking))
        except AssertionError as e:
            raise AssertionError(f"{e}\n{last}") from e


@pytest.mark.parametrize("seed", range(6))
def test_random_play(world: World, seed, monkeypatch):
    play(world, seed, monkeypatch)
