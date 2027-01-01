"""Random play: days, older saves, conversations, buttons and failures in any order, also while a request is on its way. After every action,
the stories and the memory files have to fit together. The same number always gives the same game, so a failure can be repeated"""
import random
from dataclasses import replace
from typing import Any, Callable

import pytest

from src.world_stories import story_keeper, world_stories
from src.world_stories.editable_list import ChangeRefused
from src.world_stories.game_news import BROUGHT, IS_AT, MISSING, OVER, NewsRequest
from src.world_stories.names_in_game import NamesInGame
from src.world_stories.player_talks import waitings_of_those_there, wishes
from src.world_stories.story import WAITING, WRITTEN, Meeting, PersonRef, Story, StoryStep, WaitingEnd
from tests.world_stories.story_world import MARE, PLAYERS_IDEA, RIFTEN, WHITERUN, WORLD_ID, World, names_in

NAMES = [name for name, _ in WHITERUN + RIFTEN]
NO_SERVICE = "no service" # The only error that may be in the log
IDEA = "Two of them want the same {lute}."


class RandomPlayer:
    """Does something the player could do. The names of the methods in ACTIONS are drawn, those that are there twice more often"""

    ACTIONS = ["next_day"] * 5 + ["skip_days", "older_save", "older_save", "same_day", "load_save", "load_save", "start_talk", "start_talk", "start_talk", "join_talk",
                                  "end_talk", "next_step", "to_the_end", "rewind", "write_again", "start_story", "delete", "end_story", "service_fails", "change_step",
                                  "change_memory", "restart", "somebody_dies", "somebody_follows", "somebody_is_renamed", "somebody_wants_to_talk", "somebody_wants_to_talk",
                                  "somebody_waits", "somebody_waits", "game_hears", "game_hears", "game_hears", "go_on_without_me", "agree_to_meet", "start_with_idea", "start_with_idea"]
    DURING_A_REQUEST = ["next_day", "older_save", "load_save", "start_talk", "join_talk", "end_talk", "rewind", "delete", "end_story", "change_step", "change_memory",
                        "game_hears", "game_hears", "agree_to_meet"]

    def __init__(self, world: World, seed: int):
        self.world = world
        self.rng = random.Random(seed)
        self.day = 10
        self.talking: list[str] = []
        self.told: set[tuple[str, str]] = set() # Whom the running conversation was told about, and the text of the step
        self.told_waiting: set[tuple[str, int, str]] = set() # Who has told the player that they wait: name, number of the story, and the text of the step
        self.waiting_ones: list[str] = [] # Who can wait the next time Mantella asks
        self.meetings: list[Meeting] = [] # Agreed on with MeetAt
        self.done: list[str] = [] # For the message of a test that fails
        self.are_summaries_on = seed % 2 == 0 # Enable Conversation Summaries
        world.judge.waiting.good_answer = self.who_waits # type: ignore[method-assign]
        world.judge.change = lambda data: data.update(days_until_next_step=self.rng.choice([0, 1, 1, 2, 3, "2", 99, -1, "", None]))
        world.config.world_stories_days_waits = self.rng.choice([0, 1, 2, 3])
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
        self.interrupt_with(self.interrupt if self.rng.random() < 0.35 else None)
        self.do(action)
        self.world.work()
        self.interrupt_with(None)

    def interrupt_with(self, action: Callable[[], None] | None) -> None:
        for model in (self.world.writer, self.world.judge, self.world.judge.waiting):
            model.while_asking = action

    def interrupt(self) -> None:
        """Once, while a request is on its way"""
        self.interrupt_with(None)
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
        self.talking, self.told, self.told_waiting = [], set(), set()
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
            elif self.world.waiting and self.rng.random() < 0.7: # The player goes there
                self.talking = [self.name_of(self.rng.choice(self.world.waiting))]
            self.told, self.told_waiting = set(), set()
            self.world.talk_to(*self.talking)
            self.tell()

    def name_of(self, name_in_game: str) -> str:
        """Everybody has a first name of their own"""
        return next(name for name in NAMES if name.split(" ")[0] == name_in_game.split(" ")[0])

    def tell(self) -> None:
        """What the conversation is told about the people in it: each of them once, and everything they want now. That can be two things at
        once, because of a story that is over and because of the next one"""
        already_told = {name for name, _ in self.told} | {name for name, _, _ in self.told_waiting}
        place = self.rng.choice(["", MARE])
        events = self.world.tell(*self.talking, at=place)
        names = [self.name_of(event) for event in events if " wants to talk to " in event]
        waiting = [self.name_of(event) for event in events if " waiting " in event]
        assert not already_told & set(names + waiting) and set(names + waiting) <= set(self.talking), f"{names} {waiting} {self.told}"
        wanted = [(name, text) for name, _, text in wishes_now(self.world) if name in names]
        # Whoever travels with the player waits nowhere, and only wants to talk
        with_player = [(name, story, text) for story, text, _, _, travel in waitings_now(self.world) for name in travel if name in names]
        assert sorted(names) == sorted([name for name, _ in wanted] + [name for name, _, _ in with_player])
        self.told |= set(wanted)
        self.told_waiting |= set(with_player)
        for story, text, people, place_id, travel in waitings_now(self.world):
            for name in (set(waiting) & set(people)) - set(travel):
                if (name, text) not in self.told or place_id in ("", place): # Otherwise, they still wait after this conversation
                    self.told_waiting.add((name, story, text))

    def join_talk(self) -> None:
        if self.talking:
            name = self.rng.choice([name for name in NAMES if name not in self.talking])
            self.talking.append(name)
            self.world.join_talk(name)
            self.tell()

    def end_talk(self) -> None:
        """Whoever was told about and was in it for long enough has talked to the player, with and without a summary. Everybody else still wants to"""
        if self.talking:
            talking, self.talking = self.talking, []
            before, waited = wishes_now(self.world), waitings_now(self.world)
            remembered = talking if self.rng.random() < 0.7 else []
            if self.are_summaries_on:
                self.world.save_talk(*remembered)
            else:
                for feature in self.world.features:
                    feature.conversation_ended([self.world.in_game(name).name for name in remembered])
            have_talked = {(name, text) for name, text in self.told if name in remembered}
            # One of them is enough for all who wait at the same place and time
            met = [waiting for waiting in waited if any(name in remembered and waiting[:2] == (story, text) and name in waiting[2] for name, story, text in self.told_waiting)]
            assert waitings_now(self.world) == [waiting for waiting in waited if waiting not in met], f"{waited} {self.told_waiting} {remembered}"
            # Whoever has waited doesn't want to talk about it any more either
            have_talked |= {(name, text) for _, text, people, _, _ in met for name in people}
            assert wishes_now(self.world) == [wish for wish in before if (wish[0], wish[2]) not in have_talked], f"{before} {self.told} {remembered}"
            self.told, self.told_waiting = set(), set()

    def somebody_wants_to_talk(self) -> None:
        """After every step from now on, or nobody any more"""
        self.world.judge.wants = {name: "a reason" for name in self.rng.sample(NAMES, self.rng.choice([0, 5, 14]))}

    # --- Waiting for the player ---

    def somebody_waits(self) -> None:
        """Whenever Mantella asks from now on, or nobody any more"""
        self.waiting_ones = self.rng.sample(NAMES, self.rng.choice([0, 7, 14]))

    def who_waits(self, prompt: str) -> dict[str, Any]:
        people = [name for name in names_in(prompt, "## People in the Story") if name in self.waiting_ones]
        days = [None, None, self.day, self.day, self.day + 1, f"Day {self.day + 2}", self.day + 3, self.day + 30, self.day - 1, "soon"]
        return {"waits_for_player": [{"name": name, "reason": "a reason", "how_the_day_was_counted": self.rng.choice([None, "It was counted"]), "meeting_day": self.rng.choice(days),
                                      "meeting_hour": self.rng.choice([None, 8, "20:00", 99]), "waiting_place": self.rng.choice(["The Bannered Mare", "Dragonsreach", "Nowhere", None])}
                                     for name in people]}

    def game_hears(self) -> None:
        """The game's next request for news, sometimes after older news. It can't bring everybody. An agreed day becomes a meeting there"""
        news = self.world.stories.news(WORLD_ID)
        answers = tuple((waits.person, self.rng.choice([BROUGHT, BROUGHT, MISSING, OVER, IS_AT, IS_AT + "Dragonsreach", IS_AT + "Whiterun"])) for waits in news.waiting)
        with_meeting = {meeting.person for meeting in self.meetings}
        self.meetings += [Meeting(waits.person, waits.place_name, waits.reason, day=waits.day) for waits in news.waiting
                          if waits.day is not None and waits.place_id and waits.person not in with_meeting and self.rng.random() < 0.8]
        self.world.stories.request_for_news(WORLD_ID, NewsRequest(self.rng.choice([news.id, news.id, "old"]), answers, tuple(self.meetings)))
        with self.world.store.reading() as record: # A meeting takes the place of the waiting
            for story in record.stories:
                assert not any(record.meeting_with([waiter.person for waiter in waits.people]) for waits in story.open_waitings())

    def agree_to_meet(self) -> None:
        """With MeetAt. Or the player misses a meeting, or everything is over"""
        what = self.rng.choice(["agree", "miss", "over"])
        if what == "agree":
            person = self.world.in_game(self.rng.choice(NAMES))
            self.meetings = [meeting for meeting in self.meetings if meeting.person != person] # The game has one for each person
            self.meetings.append(Meeting(person, "Dragonsreach", "a reason", day=self.rng.choice([None, self.day, self.day + 1, self.day + 4, self.day + 30])))
        elif what == "miss":
            self.meetings = [replace(meeting, was_missed=True) for meeting in self.meetings]
        else:
            self.meetings = []

    def go_on_without_me(self) -> None:
        waiting = [story.number for story in self.world.all if story.open_waitings()]
        self.world.stories.go_on_without_me(WORLD_ID, self.rng.choice(waiting or [1]))

    # --- Buttons ---

    def start_story(self) -> None:
        self.world.stories.start_story(WORLD_ID, self.world.person(self.rng.choice(NAMES)))

    def choice(self) -> tuple[PersonRef, str, list[PersonRef], str]:
        """Main person, tag, other people and idea, as the player can select them on the World tab"""
        main, *others = self.rng.sample(NAMES, self.rng.randint(1, 4))
        return (self.world.person(main), self.rng.choice(["", "", "bannered_mare", "ragged_flagon", "no_such_tag"]), [self.world.person(name) for name in others],
                self.rng.choice(["", IDEA, IDEA]))

    def start_with_idea(self) -> None:
        self.world.stories.start_story(WORLD_ID, *self.choice())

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
        self.rng.choice([self.world.writer, self.world.judge, self.world.judge.waiting]).answer_next(ConnectionError(NO_SERVICE))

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
    for story in stories:
        others, selected = {other.person.name for other in story.others}, {person.name for person in story.selected}
        assert selected <= others and (story.may_others_join or others == selected), f"Story {story.number} has the wrong people: {others}, and the player selected {selected}"
        assert story.idea in ("", IDEA) and bool(story.idea) == (not story.drive.name) == (not story.drives_drawn), f"Story {story.number} needs a drive or an idea"
    for story in stories:
        for number, step in enumerate(story.steps, start=1):
            is_newest = story.step_about_player() == (number, step)
            assert is_newest or not step.open_waitings or story.waiting_steps(), f"Somebody still waits because of step {number} of story {story.number}, although it has gone on"
            marks = [waiting.end.key(story.number, number) for waiting in step.waitings if waiting.end and waiting.end.memories]
            assert len(marks) == len(set(marks)), f"Two memories of having waited after step {number} of story {story.number} have the same mark: {marks}"
            waiting_now = [waiter.person.name for waiting in step.open_waitings for waiter in waiting.people]
            assert len(waiting_now) == len(set(waiting_now)), f"Somebody waits twice because of story {story.number}: {waiting_now}"
            if is_newest and not step.is_ending and (agreed_day := step.next_agreed_day(today)) is not None:
                assert story.next_step_day <= agreed_day, f"Story {story.number} goes on after Day {agreed_day}, on which somebody has agreed to meet the player"
            assert step.moved_day is None or step.is_waiting or step.moved_day <= today, f"The next step of story {story.number} was moved in the future"
            for waiting in step.waitings:
                assert waiting.over_day is None or waiting.over_day <= today, f"The time of a waiting of story {story.number} is over in the future"
                assert waiting.received_day is None or waiting.received_day <= today, f"The game has heard of a waiting of story {story.number} in the future"
                assert waiting.is_hidden or step.is_waiting or waiting.day <= today, f"Somebody in story {story.number} waits in the future"
                assert waiting.end is None or waiting.end.is_waiting or waiting.is_hidden or waiting.end.day <= today, f"A waiting of story {story.number} ended in the future"
    waiting_people = [waiter.person.name for story in stories if story.is_over() for waits in story.open_waitings() for waiter in waits.people]
    assert len(waiting_people + people) == len(set(waiting_people + people)), f"Somebody waits, and is in another story: {waiting_people} {people}"


def wishes_now(world: World) -> list[tuple[str, int, str]]:
    """Who wants to talk to the player: name, number of the story, and the text of the step"""
    with world.store.reading() as record:
        return [(wish.person.name, wish.story, wish.what_happened) for wish in wishes(record)]


def waitings_now(world: World) -> list[tuple[int, str, list[str], str, list[str]]]:
    """Who waits for the player: number of the story, the text of the step, the names of those who are still there, the ID of the place, and who
    of them travels with the player"""
    with world.store.reading() as record:
        waitings = waitings_of_those_there(record, world.stories.context.people_for(record, world.store))
        return [(waiting.story, waiting.what_happened, [waiter.person.name for waiter in waiting.present], waiting.waits.place_id,
                 [waiter.person.name for waiter in waiting.present if waiter not in waiting.at_place]) for waiting in waitings]


def check_wishes(world: World, today: int) -> None:
    """Only the newest step of a story counts, nothing comes from a day the loaded save does not know, and the game hears exactly this"""
    expected: list[str] = []
    for story in world.all:
        happened = [step for step in story.steps if step.day <= today]
        for step in story.steps:
            assert all(wants.talked_day is None or wants.talked_day <= today for wants in step.wants_to_talk), f"Somebody in story {story.number} has talked in the future"
            assert not (step.is_written_ahead and step.wants_to_talk)
        if happened and not any(step.is_written_ahead for step in story.steps if step not in happened):
            step = happened[-1]
            waited = [waiter.person.name for waiting in step.waitings if not waiting.is_hidden and not (waiting.is_open and step.is_ending) for waiter in waiting.people]
            expected += [wants.person.name for wants in step.wants_to_talk if wants.talked_day is None and wants.person.name not in waited]
    assert sorted(name for name, _, _ in wishes_now(world)) == sorted(expected)
    news = world.stories.news(WORLD_ID)
    assert {person.name.split(" ")[0] for person in news.can_come} <= {name.split(" ")[0] for name in expected}
    assert len(news.can_come) == len(set(news.can_come)) and (news.messages or not news.can_come)
    assert [waits.person.name for waits in news.waiting] == [name for _, _, people, _, travel in waitings_now(world) for name in people if name not in travel]
    about_waiting = [message for message in news.messages if " waiting for you" in message or " will meet you" in message]
    assert len(news.messages) - len(about_waiting) <= 1 and bool(about_waiting) == bool(news.waiting) and len(set(news.messages)) == len(news.messages)


def check_memories(stories: list[Story], files: dict[str, list[tuple[int, ...]]], names: NamesInGame, is_talking: bool) -> None:
    """Every entry is in the file of the right person exactly once, and nothing else is"""
    expected: dict[str, list[tuple[int, ...]]] = {}
    for story in stories:
        # Whoever has waited in vain has an entry of that too
        happenings: list[tuple[tuple[int, ...], StoryStep | WaitingEnd]] = [((story.number, number), step) for number, step in enumerate(story.steps, start=1)]
        happenings += [(waiting.end.key(story.number, number), waiting.end) for number, step in enumerate(story.steps, start=1) for waiting in step.waitings if waiting.end]
        for key, step in happenings:
            for entry in step.memories:
                if entry.state == WRITTEN:
                    expected.setdefault(entry.name_in_file, []).append(key)
                if not is_talking:
                    assert step.is_waiting or entry.state != WAITING, f"{entry.person.name} has no entry of {key}"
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
    check_ideas_in(world.writer.prompts)


def check_ideas_in(prompts: list[str]) -> None:
    """Only the request for something new has the idea, and it has it in place of the drives"""
    for prompt in prompts:
        is_new = "three different" in prompt.split("\n", 2)[1]
        assert (IDEA in prompt) == (PLAYERS_IDEA in prompt) and (is_new or IDEA not in prompt) and (not is_new or (IDEA in prompt) != ("## Possible Drives" in prompt))


@pytest.mark.parametrize("seed", range(6))
def test_random_play(world: World, seed, monkeypatch):
    play(world, seed, monkeypatch)
