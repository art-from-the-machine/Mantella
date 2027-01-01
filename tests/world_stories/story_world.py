"""A small Skyrim for the tests of World Stories: a few made-up people, a game that answers questions about them, and two language models
that answer at once. Nothing here sends a request to a service."""
import json
import os
import random
import re
from collections import deque
from dataclasses import replace
from typing import Any, Callable, Sequence

import pandas as pd

from src.config.config_loader import ConfigLoader
from src.llm.reply_end import ReplyEnd
from src.quest_tags import history
from src.quest_tags.conditions import CheckList
from src.remember.summaries import Summaries
from src.world_stories import game_messages
from src.world_stories.daily_work import DailyWork
from src.world_stories.game_news import BROUGHT, GameNews, NewsRequest
from src.world_stories.places import Places
from src.world_stories.story import Meeting, PersonRef, Story
from src.world_stories.story_context import StoryContext
from src.world_stories.story_dice import StepResults
from src.world_stories.story_drives import StoryDrives
from src.world_stories.story_editor import StoryEditor
from src.world_stories.story_mark import read_mark
from src.world_stories.story_people import Answer, HOLD_NAMES, HOLDS_BY_ID
from src.world_stories.story_tables import StoryTables, TableFolders
from src.world_stories.story_texts import NEW_MEMORIES
from src.world_stories.world_stories import GameReply, Job, WorldStories

WORLD_ID = "Dova1"
PLAYER = "Dova"
HOLD_IDS = {hold: hold_id for hold_id, hold in HOLDS_BY_ID.items()}
SHIPPED_LISTS = os.path.join(os.path.dirname(__file__), "..", "..", "data", "Skyrim", "world_stories")

# name, tags. The number of the line makes the identifiers: Anna is 00A001 and 00B001
WHITERUN = [("Anna Longhair", "whiterun,bannered_mare"), ("Bjorn Oakhand", "whiterun,bannered_mare"), ("Carla Swift", "whiterun,bannered_mare"),
            ("Dagny Bluecloak", "whiterun,dragonsreach"), ("Einar Frost", "whiterun,dragonsreach"), ("Freya Stone", "whiterun,the_companions"),
            ("Gunnar Ash", "whiterun,the_companions"), ("Hilde Marsh", "whiterun"), ("Ivar Reed", "whiterun"), ("Jorunn Vale", "whiterun")]
RIFTEN = [("Kari Hook", "riften,ragged_flagon"), ("Leif Barrel", "riften,ragged_flagon"), ("Mjoll Rook", "riften"), ("Nils Harbor", "riften")]


# As the game sends them: ID, name, hold, town
MARE, FLAGON = "Skyrim.esm:01605E", "Skyrim.esm:016BD8"
PLACES = [f"{MARE}|The Bannered Mare|Whiterun Hold|Whiterun", "Skyrim.esm:0165A3|Dragonsreach|Whiterun Hold|Whiterun", "Skyrim.esm:016778|Hall of the Dead|Whiterun Hold|Whiterun",
          "Skyrim.esm:0133C6|Sleeping Giant Inn|Whiterun Hold|Riverwood", f"{FLAGON}|The Ragged Flagon|The Rift|Riften", "Skyrim.esm:016DF1|Hall of the Dead|The Reach|Markarth",
          "Skyrim.esm:016BD9|The Bee and Barb|The Rift|Riften"]


def person_row(number: int, name: str, tags: str, **values: Any) -> dict[str, Any]:
    return {"name": name, "base_id": f"00A{number:03X}", "ref_id": f"00B{number:03X}", "race": "Nord", "species": "human", "voice_model": "FemaleNord", "advanced_voice_model": "",
            "skyrim_voice_folder": "", "tags": tags, "tags_overwrite": "", "author": "Bethesda", "bio": f"{name} is an adult who lives in Skyrim. This is the bio of {name}.", **values}


class FakeGame:
    """The parts of the game class that World Stories and the memories use"""
    game_name_in_filepath = "skyrim"

    def __init__(self, folder: str, rows: list[dict[str, Any]]):
        self.conversation_folder_path = os.path.join(folder, "conversations").replace(os.sep, "/")
        self.character_df = pd.DataFrame(rows)
        self.quest_check_list = CheckList({})
        self.events_by_tag: dict[str, str] = {} # Quest tag -> what people with it know once it has an outcome
        self.with_bio_from_player: set[str] = set()
        self.places = Places()
        self.places.take(PLACES, HOLD_NAMES)

    def is_from_original_game(self, row: Any) -> bool:
        return self.character_df.loc[row, "author"] == "Bethesda"

    def has_bio_from_player(self, row: Any) -> bool:
        return self.character_df.loc[row, "name"] in self.with_bio_from_player

    def add(self, name: str, tags: str = "whiterun", **values: Any) -> None:
        row = person_row(len(self.character_df) + 1, name, tags, **values)
        self.character_df = pd.concat([self.character_df, pd.DataFrame([row])], ignore_index=True)

    def set(self, name: str, column: str, value: Any) -> None:
        self.character_df.loc[self.character_df["name"] == name, column] = value

    def expand_bio_with_tags(self, bio: str, tags: str, outcomes: Any = None) -> str:
        return bio

    def extract_dynamic_events(self, tags: str, outcomes: Any = None) -> list[tuple[int, str]]:
        return [(outcomes[tag][1], text) for tag, text in self.events_by_tag.items() if tag in tags.split(",") and tag in (outcomes or {})]


def is_nobody_expected(news: GameNews) -> bool:
    """Nobody wants to talk to the player or waits for them. Only the journal may have stories"""
    return replace(news, journal=()) == GameNews()


class FakeModel:
    """A language model that answers at once. By default, its answer is a good one. A test can change the next answers, or what happens
    while the request is on its way"""

    def __init__(self) -> None:
        self.prompts: list[str] = [] # The whole text of each request
        self.next_answers: deque[Any] = deque() # A text, an exception, a function that changes the good answer, or None for the good answer
        self.change: Callable[[dict[str, Any]], Any] | None = None # Changes every good answer
        self.while_asking: Callable[[], None] | None = None
        self.token_limit = 1_000_000
        self.reply_end: ReplyEnd | None = None

    def get_count_tokens(self, text: Any) -> int:
        return len(str(text).split())

    def request_call(self, messages: Any, topic_log: Any = None) -> str | None:
        texts = [str(message["content"]) for message in messages.get_openai_messages()]
        self.prompts.append("\n\n".join(texts))
        if self.while_asking:
            self.while_asking()
        answer = self.next_answers.popleft() if self.next_answers else None
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, str):
            return answer
        data = self.good_answer(texts[0])
        for change in (self.change, answer):
            if change:
                changed = change(data)
                data = data if changed is None else changed
        return data if isinstance(data, str) else json.dumps(data)

    def good_answer(self, prompt: str) -> dict[str, Any]:
        raise NotImplementedError

    def answer_next(self, *answers: Any) -> None:
        self.next_answers.extend(answers)


def section(prompt: str, heading: str) -> str:
    """The text below a heading of a prompt, up to the next one of the same size"""
    match = re.search(rf"^{re.escape(heading)}\n(.*?)(?=^#{{1,{heading.count('#')}}} |\Z)", prompt, re.MULTILINE | re.DOTALL)
    assert match, f"{heading} is not in the request:\n{prompt[:3000]}"
    return match.group(1)


def names_in(prompt: str, heading: str) -> list[str]:
    return re.findall(r"^### (.+)$", section(prompt, heading), re.MULTILINE)


def since_last_step(prompt: str) -> tuple[list[str], dict[str, str]]:
    """What the writer or the judge is told about the time since the last step: the lines about the player at the beginning, and the new memories
    below the name of each person. Both are empty if the request has no such part"""
    match = re.search(r"^(##+) Since the Last Step$", prompt, re.MULTILINE)
    if not match:
        return [], {}
    text = section(prompt, match.group(0))
    lines, _, news = text.partition(NEW_MEMORIES) if NEW_MEMORIES in text else (text, "", "")
    parts = re.split(rf"^{match.group(1)}# (.+)\n", news, flags=re.MULTILINE)
    assert not parts[0].strip() and (parts[1:] or not news), text
    return [line for line in lines.split("\n") if line], {name: memories.strip() for name, memories in zip(parts[1::2], parts[2::2])}


OTHER_PEOPLE, SUGGESTED_PEOPLE = "## Other People", "## Other People that might get involved"
PLAYERS_IDEA = "## The Player's Idea"


def new_ones_wanted(prompt: str) -> tuple[list[dict[str, str]], list[str]]:
    """What a request for new stories or events asks for: the drive of each of the three, or no drive if the player had an idea, and who takes
    part: everybody who was selected, then the first of those who are suggested, two people at least"""
    drives = [{}] * 3 if PLAYERS_IDEA in prompt else [{"drive": name} for name in re.findall(r"^- (.+?):", section(prompt, "## Possible Drives"), re.MULTILINE)]
    selected = re.search(r"^- All of these people take part in (?:the first step|the event)(, and nobody else)?: (.+)\.$", prompt, re.MULTILINE)
    names = selected.group(2).split(", ")[1:] if selected else [] # Without the main person
    if not (selected and selected.group(1)):
        names += [name for name in names_in(prompt, SUGGESTED_PEOPLE) if name not in names][:max(0, 2 - len(names))]
    return drives, names


class FakeWriter(FakeModel):
    """Everybody it is told about takes part. A step goes on until it is the last possible one"""

    def __init__(self) -> None:
        super().__init__()
        self.status = "goes on"
        self.joins = 0 # How many of the possible new people take part in a step

    def good_answer(self, prompt: str) -> dict[str, Any]:
        number = len(self.prompts)
        if "## Possible Drives" in prompt or PLAYERS_IDEA in prompt:
            drives, others = new_ones_wanted(prompt)
            return {"stories": [{
                **drive, "just_happened": f"just happened {number}{letter}", "goal": f"goal {number}{letter}", "reason": f"reason {number}{letter}",
                "loses_if_fails": f"loses {number}{letter}", "obstacle": f"obstacle {number}{letter}", "why_no_easy_way_out": f"no way out {number}{letter}",
                "others": [{"name": name, "wants": f"wants {number}{letter}", "part_in_story": f"part {number}{letter}"} for name in others],
                "first_step": f"first step {number}{letter}", "title": f"Title {number}{letter}"} for drive, letter in zip(drives, "abc")]}
        people = names_in(prompt, "## People in the Story")
        cannot = re.search(r"These people cannot take part: (.+)\.$", prompt, re.MULTILINE)
        people = [name for name in people if not cannot or name not in cannot.group(1).split(", ")]
        people += names_in(prompt, "## Other People that might get involved")[:self.joins]
        is_last = "What happens in this step: Nothing is decided in advance." in prompt
        status = "ends" if is_last else self.status
        return {"versions": [{"why_now": f"why {number}{letter}", "what_happens": f"happens {number}{letter}", "story_status": status, "people": people} for letter in "abc"]}


class FakeJudge(FakeModel):
    """Picks the first version, and fixes nothing"""
    MAIN_PERSON = r"a new story about (.+?), each with its first step"

    def __init__(self) -> None:
        super().__init__()
        self.best = 1
        self.skips: set[str] = set() # Who gets no entry
        self.wants: dict[str, str] = {} # Who wants to talk to the player after every step -> why
        self.days: Any = 1 # When the next step happens. None: the answer doesn't say it
        self.waiting = FakeWaiting() # The same model is asked who waits for the player. Its requests and answers are kept apart here

    def request_call(self, messages: Any, topic_log: Any = None) -> str | None:
        is_waiting_question = '"waits_for_player"' in str(messages.get_openai_messages()[1]["content"]) # The answer format
        return self.waiting.request_call(messages, topic_log) if is_waiting_question else super().request_call(messages, topic_log)

    def good_answer(self, prompt: str) -> dict[str, Any]:
        number = len(self.prompts)
        version = re.search(rf"^### Version {self.best}\n(.*?)(?=^### |\Z|^## )", prompt, re.MULTILINE | re.DOTALL)
        assert version, prompt[:3000]
        people = re.search(r"^people: (.+)$", version.group(1), re.MULTILINE)
        if people:
            names = people.group(1).split(", ")
        else:
            main = re.search(self.MAIN_PERSON, prompt)
            assert main
            names = [main.group(1), *re.findall(r"^- name: (.+)$", version.group(1), re.MULTILINE)]
        return {"pros_and_cons": [{"version": "1", "pros": "good", "cons": "bad"}], "why_best": "it is better", "best": str(self.best), "problems": [], "fixed_version": {},
                "memories": [{"name": name, "text": f"{name} remembers {number}."} for name in names if name not in self.skips],
                **({} if self.days is None else {"days_until_next_step": self.days}),
                "wants_to_talk_to_player": [{"name": name, "reason": reason} for name, reason in self.wants.items()] or [{"name": "", "reason": ""}]}


class FakeWaiting(FakeModel):
    """Answers the question who waits for the player. Nobody does, unless a test says so"""

    def __init__(self) -> None:
        super().__init__()
        self.waits: dict[str, str] = {} # Who waits whenever Mantella asks -> why
        self.place: str | None = None
        self.places: dict[str, str] = {} # Whoever waits somewhere else
        self.days: dict[str, Any] = {} # Who has agreed to meet the player on which day
        self.hours: dict[str, Any] = {}

    def good_answer(self, prompt: str) -> dict[str, Any]:
        return {"waits_for_player": [self.__entry(name, reason) for name, reason in self.waits.items()] or [self.__entry("", "")]}

    def __entry(self, name: str, reason: str) -> dict[str, Any]:
        day = self.days.get(name)
        return {"name": name, "reason": reason, "how_the_day_was_counted": None if day is None else f"They agreed on Day {day}", "meeting_day": day,
                "meeting_hour": self.hours.get(name), "waiting_place": self.places.get(name, self.place)}


class SummaryModel(FakeModel):
    def good_answer(self, prompt: str) -> Any:
        return "Everything in short."


class World:
    """One playthrough. Days are sent like the add-on does it, and everything is written before day() returns"""

    def __init__(self, folder: str, config: ConfigLoader, seed: int = 1):
        self.folder = folder
        self.config = config
        config.save_folder = folder.replace(os.sep, "/") + "/"
        config.world_stories_enabled = True
        config.world_stories_at_once = 1
        config.world_stories_additional = 1
        config.world_stories_new_per_day = 0
        config.world_stories_days_shortest = 1
        config.world_stories_days_longest = 1
        config.world_stories_days_waits = 2 # Without word from the game, they stop waiting on the third day after it has heard of it
        self.rows = [person_row(number, name, tags) for number, (name, tags) in enumerate(WHITERUN + RIFTEN, start=1)]
        self.game = FakeGame(folder, self.rows)
        self.time = 1_800_000_000.0
        self.writer, self.judge, self.summary_model = FakeWriter(), FakeJudge(), SummaryModel()
        self.rng = random.Random(seed)
        self.people_in_game: dict[str, dict[str, Any]] = {} # What is not as usual about somebody
        self.asked: list[str] = [] # Everybody the game was asked about
        self.folders = TableFolders((SHIPPED_LISTS,), os.path.join(folder, "lists"))
        self.hold = "whiterun_hold"
        self.today = 0
        self.is_add_on_new = True # Whether the add-on can let people come to the player
        self.stories = WorldStories(self.make_context(), runs_in_background=False)
        self.editor = StoryEditor(self.stories)

    def make_context(self) -> StoryContext:
        self.rememberer = Summaries(self.game, self.config, self.summary_model, "English") # type: ignore[arg-type]
        return StoryContext(self.config, self.game, "English", lambda: self.rememberer, lambda: self.writer, lambda: self.judge, self.rng, lambda: self.time, self.folders)

    def start_again(self) -> None:
        """Mantella is closed and opened"""
        self.stories = WorldStories(self.make_context(), runs_in_background=False)
        self.editor = StoryEditor(self.stories)

    def changed_characters(self) -> None:
        self.stories.replace_context(self.make_context())

    @property
    def features(self) -> list[DailyWork]:
        """Everything that gets the messages of the game"""
        return [self.stories]

    # --- The game ---

    def is_like(self, name: str, **values: Any) -> None:
        """exists, dead, follower, hidden (None: they are far away), game_name, game_ref_id"""
        self.people_in_game.setdefault(name, {}).update(values)

    def answer(self, person: PersonRef) -> Answer:
        self.asked.append(person.name)
        state = self.people_in_game.get(person.name, {})
        if not state.get("exists", True):
            return Answer(person, self.today, exists=False)
        return Answer(person, self.today, True, state.get("dead", False), state.get("follower", False), state.get("hidden"),
                      game_name=state.get("game_name", person.name), game_ref_id=state.get("game_ref_id", person.ref_id))

    def send_day(self, day: int, hold: str | None = None, is_without_conversation: bool = False) -> GameReply:
        self.hold = self.hold if hold is None else hold
        self.today = day
        return game_messages.merge_replies([feature.on_day(WORLD_ID, PLAYER, day, HOLD_IDS.get(self.hold, ""), is_without_conversation, self.is_add_on_new)
                                            for feature in self.features])

    def answer_questions(self, reply: GameReply) -> int:
        """Returns the number of rounds"""
        rounds = 0
        while reply.people:
            rounds += 1
            assert rounds < 20, "The questions never end"
            reply = self.send_answers([self.answer(person) for person in reply.people])
        if reply.wants_quest_checks and not rounds:
            self.send_answers([])
        return rounds

    def send_answers(self, answers: list[Answer]) -> GameReply:
        return game_messages.merge_replies([feature.on_answers(WORLD_ID, self.today, answers) for feature in self.features])

    def day(self, day: int, hold: str | None = None) -> None:
        """The day begins, or a save from this day is loaded"""
        self.time += 1000
        self.answer_questions(self.send_day(day, hold))
        self.work()

    def load_save(self, day: int) -> None:
        """A save from this day is loaded in which no conversation is running"""
        self.time += 1000
        self.answer_questions(self.send_day(day, is_without_conversation=True))
        self.work()

    def work(self) -> None:
        for feature in self.features:
            feature.run_waiting_work()

    def conversation(self, *names: str, day: int | None = None, text: str = "They talked about the weather.") -> None:
        """A conversation with these people, which is saved like any other"""
        self.time += 1000
        self.talk_to(*names, day=day)
        self.end_talk(*names, text=text)

    def talk_to(self, *names: str, day: int | None = None) -> None:
        """A conversation with these people starts, and is not over yet"""
        for feature in self.features:
            feature.conversation_starts(WORLD_ID, self.today if day is None else day, [self.in_game(name) for name in names])

    def join_talk(self, name: str) -> None:
        for feature in self.features:
            feature.joined_conversation([self.in_game(name)])

    def end_talk(self, *names: str, text: str = "They talked about the weather.") -> None:
        """It ends, and is saved for these people. Then the waiting work is done"""
        self.save_talk(*names, text=text)
        self.work()

    def save_talk(self, *names: str, text: str = "They talked about the weather.") -> None:
        for name in names:
            path = self.memory_path(name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8", newline="") as f:
                f.write(f"ts={int(self.time)}\n[Day {self.today}, noon]\n{text}\n\n")
        self.time += 10
        for feature in self.features:
            feature.conversation_ended([self.in_game(name).name for name in names])

    def talk_without_summary(self, *names: str, at: str = "") -> list[str]:
        """A conversation that is long enough, with conversation summaries turned off. Returns what it was told about the people in it"""
        self.talk_to(*names)
        events = self.tell(*names, at=at)
        self.time += 1000 # The game says just before it, or during it, that a meeting was kept
        for feature in self.features:
            feature.conversation_ended([self.in_game(name).name for name in names])
        self.work()
        return events

    def short_talk(self, *names: str, at: str = "") -> list[str]:
        """A conversation that is too short to count. Returns what it was told about the people in it"""
        self.talk_to(*names)
        events = self.tell(*names, at=at)
        for feature in self.features:
            feature.conversation_ended()
        self.work()
        return events

    def tell(self, *names: str, at: str = "") -> list[str]:
        """What the conversation with these people is told about who wants to talk to the player or waits for them

        Args:
            at: the ID of the place where it takes place, if somebody waits there
        """
        return self.stories.tell_conversation([self.in_game(name) for name in names], at)

    def talk(self, *names: str, at: str = "", text: str = "They talked about the weather.") -> list[str]:
        """A conversation with the player that is remembered. Returns what it was told about the people in it"""
        self.time += 1000
        self.talk_to(*names)
        events = self.tell(*names, at=at)
        self.end_talk(*names, text=text)
        return events

    @property
    def wanting(self) -> list[str]:
        """Who wants to talk to the player now, whoever has wanted to for the longest time first"""
        return [person.name for person in self.stories.news(WORLD_ID).can_come]

    @property
    def shown(self) -> list[str]:
        """The messages in the game"""
        return list(self.stories.news(WORLD_ID).messages)

    @property
    def waiting(self) -> list[str]:
        """Who waits for the player now, as the game hears it"""
        return [waits.person.name for waits in self.stories.news(WORLD_ID).waiting]

    @property
    def questions(self) -> list[str]:
        """The requests in which Mantella asked who waits for the player"""
        return self.judge.waiting.prompts

    def hear(self, *meetings: Meeting, **answers: str) -> GameNews:
        """The game has received the news, and asks again. It goes on until there is nothing new, as over the open request

        Args:
            meetings: everything that was agreed on with MeetAt
            answers: what the game could do about the people who wait, by their first names. By default, they are brought to the place
        """
        for _ in range(5):
            news = self.stories.news(WORLD_ID)
            if self.ask_for_news(*meetings, **answers) == news:
                return news
        raise AssertionError("The news never stay the same")

    def ask_for_news(self, *meetings: Meeting, **answers: str) -> GameNews:
        """One request of the game, after it has received the news. Returns the ones it gets now"""
        news = self.stories.news(WORLD_ID)
        self.stories.request_for_news(WORLD_ID, NewsRequest(news.id, tuple((waits.person, answers.get(waits.person.name.split(" ")[0], BROUGHT)) for waits in news.waiting), meetings))
        return self.stories.news(WORLD_ID)

    def with_waiting(self, *names: str, reason: str = "They have agreed on it", place: str | None = "The Bannered Mare", steps: int = 1, **values: Any) -> Story:
        """A story about Anna with Bjorn and Carla that has had this many steps. On the next day, these people begin to wait for the player, and
        the game has heard of it"""
        self.with_story(steps, **values)
        self.judge.waiting.waits, self.judge.waiting.place = {name: reason for name in names or ("Anna Longhair",)}, place
        self.day(10 + steps)
        self.judge.waiting.waits, self.judge.waiting.place = {}, None
        assert len(self.story.steps) == steps and self.waiting, self.message
        self.hear()
        return self.story

    def go_on_without_me(self) -> Job:
        return self.press(self.stories.go_on_without_me(WORLD_ID, 1))

    def quest(self, tag: str, outcome: int) -> None:
        """A quest reaches a new point"""
        self.time += 10
        history.update(history.record_path(self.game.conversation_folder_path, WORLD_ID), {tag: outcome}, int(self.time))

    # --- What is there now ---

    @property
    def store(self):
        return self.stories.store(WORLD_ID)

    @property
    def all(self) -> list[Story]:
        """Copies of all stories, the oldest first"""
        with self.store.reading() as record:
            return [Story.from_dict(story.to_dict()) for story in record.stories]

    @property
    def story(self) -> Story:
        """The only story"""
        stories = self.all
        assert len(stories) == 1, [story.title for story in stories]
        return stories[0]

    @property
    def message(self) -> str:
        with self.store.reading() as record:
            return record.last_message

    @property
    def requests(self) -> int:
        return len(self.writer.prompts) + len(self.judge.prompts)

    def person(self, name: str) -> PersonRef:
        row = self.game.character_df[self.game.character_df["name"] == name].iloc[0]
        return PersonRef.of(name, row["base_id"], row["ref_id"])

    def in_game(self, name: str) -> PersonRef:
        """The same person as the game names them"""
        person, state = self.person(name), self.people_in_game.get(name, {})
        return PersonRef(state.get("game_name", name), person.base_id, state.get("game_ref_id", person.ref_id))

    def memory_path(self, name: str) -> str:
        """The file in which their conversations are saved, so it is named after what the game calls them"""
        person = self.in_game(name)
        folder = os.path.join(self.game.conversation_folder_path, WORLD_ID)
        with_ref = os.path.join(folder, f"{person.name} - {person.ref_id}")
        return os.path.join(with_ref, f"{person.name}_summary_1.txt")

    def memories(self, name: str) -> str:
        path = self.memory_path(name)
        if not os.path.exists(path):
            return ""
        with open(path, encoding="utf-8", newline="") as f:
            return f.read()

    def entries_in_files(self) -> dict[str, list[tuple[int, ...]]]:
        """In whose file which entries are: name in the game -> story and step of each, and a third number for having waited in vain after a step"""
        found = {file.split("_summary_")[0]: [mark for line in text.splitlines() if (mark := read_mark(line))] for file, text in self.all_memories().items()}
        return {name: entries for name, entries in found.items() if entries}

    def all_memories(self, world_id: str = WORLD_ID) -> dict[str, str]:
        """Every memory file with its text. An empty file counts as none"""
        found: dict[str, str] = {}
        for folder, _, files in os.walk(os.path.join(self.game.conversation_folder_path, world_id)):
            for file in files:
                if file.endswith(".txt"):
                    with open(os.path.join(folder, file), encoding="utf-8", newline="") as f:
                        text = f.read()
                    if text:
                        found[file] = text
        return found

    def steps_in_memory(self, name: str, story: int = 1) -> list[int]:
        return [int(step) for number, step in re.findall(r"^\[Story (\d+), Step (\d+)\]\r?$", self.memories(name), re.MULTILINE) if int(number) == story]

    # --- The buttons ---

    def press(self, job: Job) -> Job:
        """Waits until the button has done its work"""
        self.time += 10
        self.work()
        assert job.is_done
        return job

    def start(self, name: str = "", tag: str = "", others: Sequence[str] = (), idea: str = "") -> Job:
        return self.press(self.stories.start_story(WORLD_ID, self.person(name) if name else None, tag, [self.person(other) for other in others], idea))

    def with_story(self, steps: int = 1, name: str = "Anna Longhair") -> Story:
        """A story that has had this many steps, one a day from Day 10 on"""
        self.config.world_stories_at_once = 0
        self.config.world_stories_additional = 0
        self.day(10)
        job = self.start(name)
        assert not job.has_failed, job.message
        for day in range(11, 10 + steps):
            self.day(day)
        assert len(self.story.steps) == steps, self.message
        return self.story

    def step(self) -> Job:
        return self.press(self.stories.write_next_step(WORLD_ID, 1))

    def drives(self) -> StoryDrives:
        return StoryDrives(StoryTables(self.folders))

    def results(self) -> StepResults:
        return StepResults(StoryTables(self.folders))


__all__ = ["World", "is_nobody_expected", "WORLD_ID", "PLAYER", "HOLD_IDS", "WHITERUN", "RIFTEN", "FakeModel", "FakeWriter", "FakeJudge", "FakeGame", "section", "names_in", "person_row", "game_messages"]
