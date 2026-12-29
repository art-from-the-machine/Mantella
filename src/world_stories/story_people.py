"""Who can be in a story, in which hold they live, and the raffle that draws them"""
import random
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Iterable, Protocol, Sequence

import pandas as pd

from src.bio_template_manager import effective_tags, split_tags
from src.world_stories.editable_list import ChangeRefused
from src.world_stories.names_in_game import NamesInGame
from src.world_stories.story import PersonRef, Story, clean_id, clean_name, is_among
from src.world_stories.story_tables import HIDDEN_AT_START, HOLD_TAGS, UNDER_EIGHTEEN, StoryTables

# The game's identifier of each hold (its last six digits) -> the tag of the hold
HOLDS_BY_ID = {
    "016772": "whiterun_hold", "016769": "the_reach", "01676C": "the_rift", "01676A": "eastmarch", "016770": "haafingar",
    "01676F": "falkreath_hold", "01676E": "hjaalmarch", "01676D": "the_pale", "01676B": "winterhold_hold", "016E2A": "solstheim",
}
HOLD_NAMES = {
    "whiterun_hold": "Whiterun Hold", "the_reach": "The Reach", "the_rift": "The Rift", "eastmarch": "Eastmarch", "haafingar": "Haafingar",
    "falkreath_hold": "Falkreath Hold", "hjaalmarch": "Hjaalmarch", "the_pale": "The Pale", "winterhold_hold": "Winterhold", "solstheim": "Solstheim",
}

TICKETS = 1
TICKETS_AFTER_A_STORY = 3 # An ending often leaves something behind
DAYS_WITH_MORE_TICKETS = 60
DAYS_WITHOUT_TICKETS = 30 # After having been the main person
DAYS_UNTIL_ASKED_AGAIN = 10 # Somebody the game doesn't have, or hides, is not drawn again before this

_SPECIES = {"", "nan", "human", "elf", "khajiit", "argonian"}
_NO_PERSON_RACES = {"dragon", "daedra", "daedric", "dremora", "beast", "canine", "skeleton", "hagraven", "spriggan", "riekling", "dwemer automaton", "chronographer"}
# A name that ends with one of these is a crowd ("Whiterun Guard", "Bandit Reaver Mage"), unless it is what somebody is called ("Laelette the Vampire")
_CROWD_WORDS = {
    "guard", "guards", "guardsman", "soldier", "bandit", "reaver", "thief", "vampire", "horker", "initiate", "mercenary", "cattle", "miner", "farmer", "citizen", "hunter",
    "pilgrim", "bard", "merchant", "dockworker", "prisoner", "commoner", "nobleman", "noblewoman", "noble", "archer", "assassin", "warrior", "mage", "highwayman",
    "beggar", "courier", "marauder", "forsworn", "general", "servant", "legionnaire", "vigilant", "cultist", "ghost", "draugr", "lieutenant", "outlaw", "patron", "refugee", "addict",
}
_CROWD_STARTS = {"bandit", "imperial", "stormcloak", "traveling", "thalmor"}
# The bio Mantella makes for somebody without one: "You are a female Breton Aveline."
_MADE_UP_BIO_RE = re.compile(r"^\s*You are a (?:male|female)\b[^\n]*\.\s*(?:\n|$)")

_RELATIVES = r"(?:\s+(?:\w+\s+)?(?:son|sons|daughter|daughters|child|children|kid|kids|brother|brothers|sister|sisters|nephew|niece|cousin|years|twins)\b)"
_NUMBER_WORDS = "five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen"
_UNDER_EIGHTEEN_RE = re.compile(
    rf"\b(?:teen(?:ager|aged?)?|adolescent|under[- ]?age[d]?|under eighteen|under 18)\b(?!{_RELATIVES})"
    rf"|\b(?:[1-9]|1[0-7]|{_NUMBER_WORDS})[- ]years?[- ]old\b(?!{_RELATIVES})"
    rf"|\bage[d]?\s*[:=]?\s*(?:is\s+)?(?:[1-9]|1[0-7]|{_NUMBER_WORDS})\b(?![\d-])", re.IGNORECASE)
_LONG_AGO_RE = re.compile(r"\b(?:when|since|until|as|before|after|while|was|were|at)\s+(?:\w+\s+){0,4}$", re.IGNORECASE)


class Problem(Enum):
    """Why somebody can't be in a story: (what the language model is told, what the player is told)"""
    UNKNOWN = ("nobody with this name exists in the game", "nobody with this name has a bio")
    SEVERAL = ("several people have this name", "several characters have this name")
    NO_BIO = ("nobody with this name exists in the game", "has no bio of their own")
    UNDER_EIGHTEEN = ("they are a child", "is under eighteen")
    LEFT_OUT = ("they cannot take part", "is on the list People to Leave Out")
    NOT_IN_GAME = ("nobody with this name exists in the game", "is not in your game, as far as Mantella knows")
    HIDDEN = ("nobody with this name exists in the game", "has not appeared in your game yet")
    DEAD = ("they are dead", "is dead")
    FOLLOWER = ("they are traveling with the player", "is traveling with you")
    IN_CONVERSATION = ("they cannot take part right now", "is in a conversation right now")
    IN_A_STORY = ("they are part of another story", "is already in a story")
    # World Events
    LEFT_OUT_OF_EVENTS = ("they cannot take part", "is on the list People to Leave Out of Events")
    IN_AN_EVENT = ("they are part of another event on the same day", "is already in an event on this day")

    def for_model(self, name: str) -> str:
        return f"{name} takes part, but {self.value[0]}. Use somebody else."

    def for_player(self, name: str, detail: str = "") -> str:
        return f"{name}: {self.value[1]}{detail}." if self in (Problem.UNKNOWN, Problem.SEVERAL) else f"{name} {self.value[1]}{detail}."


@dataclass
class Answer:
    """What the game said about somebody the last time it was asked"""
    person: PersonRef
    day: int
    exists: bool = True
    is_dead: bool = False
    is_child: bool = False
    is_follower: bool = False
    is_hidden: bool | None = None # None: only known while the person is near the player
    has_appeared: bool = False # The game has reported them as present at least once
    game_name: str = "" # In a game that is not in English, it differs from the name in the character list
    game_ref_id: str = ""

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Answer":
        hidden = data.get("is_hidden")
        return Answer(PersonRef.from_dict(data["person"]), int(data["day"]), bool(data.get("exists", True)), bool(data.get("is_dead", False)),
                      bool(data.get("is_child", False)), bool(data.get("is_follower", False)), None if hidden is None else bool(hidden),
                      bool(data.get("has_appeared", False)), str(data.get("game_name", "")), str(data.get("game_ref_id", "")))


@dataclass(frozen=True)
class Character:
    """Somebody with a bio of their own"""
    person: PersonRef
    bio: str
    tags: tuple[str, ...]
    holds: tuple[str, ...]
    is_from_original_game: bool = False
    has_bio_from_player: bool = False
    is_under_eighteen: bool = False # By their voice, the fixed list, or the bio the player wrote. The game can add another sign
    is_hidden_at_start: bool = False
    race: str = ""

    @property
    def name(self) -> str:
        return self.person.name

    @property
    def key(self) -> str:
        return self.person.key

    @property
    def first_name(self) -> str:
        return clean_name(self.name).split(" ")[0]


class CharacterSource(Protocol):
    """The part of the game class that World Stories needs"""
    @property
    def character_df(self) -> pd.DataFrame: ...
    def is_from_original_game(self, row: Any) -> bool: ...
    def has_bio_from_player(self, row: Any) -> bool: ...


def _text(value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    text = str(value).strip()
    return "" if text.lower() == "nan" else text


def split_names(text: str) -> list[str]:
    """The names in a setting: separated by commas, semicolons or lines"""
    return [name.strip() for name in re.split(r"[,;\n]", text or "") if name.strip()]


def is_crowd_name(name: str) -> bool:
    words = re.findall(r"[^\W\d_][\w'’-]*", name.casefold())
    if not words:
        return True
    if "," in name: # "Njordunn the Fox, Whiterun Guard": one person
        return False
    if words[-1] in _CROWD_WORDS:
        return len(words) < 2 or words[-2] != "the"
    return words[0] in _CROWD_STARTS and all(word in _CROWD_WORDS or word in _CROWD_STARTS for word in words)


def bio_says_under_eighteen(bio: str) -> bool:
    """Looks for words such as "teenager", or an age under eighteen. Somebody else's age ("their teenage son") and the past ("when she
    was a teenager") don't count"""
    return any(not _LONG_AGO_RE.search(bio[max(0, match.start() - 60):match.start()]) for match in _UNDER_EIGHTEEN_RE.finditer(bio))


class HoldTags:
    """Which tags belong to which hold: the list that comes with Mantella, and what the player added"""

    def __init__(self, tables: StoryTables):
        self.__tables = tables
        self.__own = self.__read(tables.personal(HOLD_TAGS))
        self.__shipped = self.__read(tables.shipped(HOLD_TAGS))

    @staticmethod
    def __read(rows: list[dict[str, str]]) -> dict[str, str]:
        return {tag: row["hold"] for row in rows for tag in split_tags(row.get("tag", "")) if row.get("hold") in HOLD_NAMES}

    def tags_of(self, hold: str) -> set[str]:
        """The tags in the list of a hold, without the hold's own tag. The player's choice counts if a tag is in two lists"""
        return {tag for tag, belongs_to in {**self.__shipped, **self.__own}.items() if belongs_to == hold}

    def shipped_tags_of(self, hold: str) -> list[str]:
        return [tag for tag, belongs_to in self.__shipped.items() if belongs_to == hold]

    def own_tags_of(self, hold: str) -> list[str]:
        return [tag for tag, belongs_to in self.__own.items() if belongs_to == hold]

    def holds_of(self, tags: Iterable[str]) -> tuple[str, ...]:
        """Where somebody with these tags lives. What the player decided counts before everything else, then the tag of a hold itself"""
        tags = list(tags)
        for found in ([self.__own[tag] for tag in tags if tag in self.__own], [tag for tag in tags if tag in HOLD_NAMES],
                      [self.__shipped[tag] for tag in tags if tag in self.__shipped]):
            if found:
                return tuple(dict.fromkeys(found))
        return ()

    def save_own(self, tags_by_hold: dict[str, str]) -> None:
        """Saves what the player typed: hold -> tags, separated by commas. A tag can only belong to one hold"""
        rows: list[dict[str, str]] = []
        seen: dict[str, str] = {}
        for hold, text in tags_by_hold.items():
            if hold not in HOLD_NAMES:
                continue
            for tag in split_tags(text):
                if tag in seen:
                    raise ChangeRefused(f"The tag {tag} is in the lists of {HOLD_NAMES[seen[tag]]} and {HOLD_NAMES[hold]}. It can only belong to one of them.")
                seen[tag] = hold
                rows.append({"tag": tag, "hold": hold})
        self.__tables.save_personal(HOLD_TAGS, ["tag", "hold"], rows)
        self.__own = seen


class _PeopleList:
    """A fixed list of people: name and base identifier. Without an identifier, the name is enough"""

    def __init__(self, rows: list[dict[str, str]]):
        self.__ids_by_name: dict[str, set[str]] = {}
        for row in rows:
            if row.get("name"):
                self.__ids_by_name.setdefault(clean_name(row["name"]), set()).add(clean_id(row.get("base_id", "")))

    def __contains__(self, person: PersonRef) -> bool:
        ids = self.__ids_by_name.get(clean_name(person.name))
        return ids is not None and ("" in ids or not person.base_id or person.base_id in ids)


class TakesPart(Protocol):
    """A story, or an event as World Events sees it: who is in it, and whether they are busy with it"""
    @property
    def number(self) -> int: ...
    @property
    def title(self) -> str: ...
    @property
    def main(self) -> PersonRef: ...
    def people(self) -> list[PersonRef]: ...
    def busy_people(self) -> list[PersonRef]: ...
    def end_day(self) -> int | None: ...


@dataclass
class StoryFacts:
    """What the raffle has to know about the playthrough. Read each time, so it is never out of date"""
    day: int
    answers: dict[str, Answer]
    stories: Sequence[TakesPart]
    leave_out: list[str] = field(default_factory=list)
    want: list[str] = field(default_factory=list)
    dead_by_quest_tags: set[str] = field(default_factory=set) # Base identifiers
    in_conversation: Callable[[PersonRef, str], bool] | None = None # (person, name in the game) -> whether they stay out, as they are in the conversation that is running
    names: NamesInGame = field(default_factory=NamesInGame)
    busy: Problem = Problem.IN_A_STORY # What is wrong with somebody who is part of a running story
    left_out: Problem = Problem.LEFT_OUT
    has_more_tickets: bool = True # Whether those from a story that has ended are more likely to be drawn


class StoryPeople:
    """A look at all characters, made anew for each check and each button, as bios and tags can be edited at any time"""

    def __init__(self, game: CharacterSource, tables: StoryTables, facts: StoryFacts):
        self.__facts = facts
        self.hold_tags = HoldTags(tables)
        self.__left_out = {clean_name(name) for name in facts.leave_out}
        self.__wanted = {clean_name(name) for name in facts.want}
        self.__without_story_bio: dict[str, PersonRef] = {} # Those with a row but no bio of their own, for the message in the Bio Editor
        self.__characters: list[Character] = self.__read_characters(game, _PeopleList(tables.shipped(UNDER_EIGHTEEN) + tables.personal(UNDER_EIGHTEEN)),
                                                                   _PeopleList(tables.shipped(HIDDEN_AT_START)))
        self.__by_name: dict[str, list[Character]] = {}
        for character in self.__characters:
            self.__by_name.setdefault(clean_name(character.name), []).append(character)

    # --- Reading the characters ---

    def __read_characters(self, game: CharacterSource, under_eighteen: _PeopleList, hidden_at_start: _PeopleList) -> list[Character]:
        df = game.character_df
        columns = ["name", "base_id", "ref_id", "race", "bio", "species", "voice_model", "advanced_voice_model", "skyrim_voice_folder", "tags", "tags_overwrite"]
        data = [df[column].tolist() if column in df.columns else [""] * len(df) for column in columns]
        found: dict[str, Character] = {}
        for label, *cells in zip(df.index.tolist(), *data):
            name, base_id, ref_id, race, bio, species, voice, advanced_voice, voice_folder, tags_cell, overwrite = (_text(cell) for cell in cells)
            if not name:
                continue
            person = PersonRef.of(name, base_id, ref_id)
            if species.lower() not in _SPECIES or race.lower() in _NO_PERSON_RACES or is_crowd_name(name) or not bio or _MADE_UP_BIO_RE.match(bio):
                self.__without_story_bio.setdefault(person.key, person)
                continue
            from_player = game.has_bio_from_player(label)
            tags = tuple(split_tags(effective_tags(tags_cell, overwrite)))
            has_childs_voice = "child" in f"{voice} {advanced_voice} {voice_folder} {race}".lower()
            character = Character(person, bio, tags, self.hold_tags.holds_of(tags), game.is_from_original_game(label), from_player,
                                  has_childs_voice or person in under_eighteen or (from_player and bio_says_under_eighteen(bio)), person in hidden_at_start, race)
            found[person.key] = character # A later row with the same name and identifier is the newer one
        return list(found.values())

    @property
    def characters(self) -> list[Character]:
        return self.__characters

    # --- Finding somebody ---

    def find(self, person: PersonRef) -> Character | None:
        return next((character for character in self.__by_name.get(clean_name(person.name), []) if character.person.is_same(person)), None)

    def has_no_story_bio(self, person: PersonRef) -> bool:
        return any(person.is_same(other) for other in self.__without_story_bio.values())

    def find_by_name(self, name: str, asked_about: list[Character]) -> "Character | Problem":
        """Whom the language model means. Names it shortens are first looked up among the people whose bios it was sent"""
        wanted = clean_name(name)
        if not wanted:
            return Problem.UNKNOWN
        for candidates in ([c for c in asked_about if clean_name(c.name) == wanted], [c for c in asked_about if c.first_name == wanted]):
            if len(candidates) == 1:
                return candidates[0]
            if candidates:
                return Problem.SEVERAL
        found = self.__by_name.get(wanted, [])
        if len(found) == 1:
            return found[0]
        return Problem.SEVERAL if found else Problem.UNKNOWN

    def mentioned_in(self, texts: Iterable[str], hold: str, already_in: list[PersonRef]) -> list[Character]:
        """People a story mentions: by their full name, or by a first name that only one person in this hold has"""
        text = "\n".join(texts).replace("’", "'")
        words = set(re.findall(r"[^\W\d_][\w'-]*", text))
        words |= {word[:-2] for word in words if word.endswith("'s")}
        first_names_in_story = {clean_name(person.name).split(" ")[0] for person in already_in}
        people_by_first_name: dict[str, list[Character]] = {}
        for character in self.of_hold(hold):
            people_by_first_name.setdefault(character.first_name, []).append(character)
        found: list[Character] = []
        for character in self.__characters:
            if is_among(character.person, already_in):
                continue
            name = character.name.replace("’", "'")
            first = name.split(" ")[0]
            if first not in words:
                continue
            has_only_one_name = " " not in name
            is_full_name = len(self.__by_name[clean_name(character.name)]) == 1 and bool(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text))
            is_first_name = len(first) > 2 and people_by_first_name.get(character.first_name) == [character] and character.first_name not in first_names_in_story
            if (is_full_name and not (has_only_one_name and character.first_name in first_names_in_story)) or is_first_name:
                found.append(character)
        return found

    def of_hold(self, hold: str) -> list[Character]:
        return [character for character in self.__characters if hold and hold in character.holds]

    def without_home_tag(self) -> list[Character]:
        """Those whose bio the player wrote and whose home is not known"""
        return [character for character in self.__characters if character.has_bio_from_player and not character.holds]

    # --- Who can be in a story ---

    def answer(self, person: PersonRef) -> Answer | None:
        answer = self.__facts.answers.get(person.key)
        return answer if answer is not None else next((a for a in self.__facts.answers.values() if a.person.is_same(person)), None)

    def is_under_eighteen(self, character: Character) -> bool:
        """One sign is enough, and nothing overrules it"""
        answer = self.answer(character.person)
        return character.is_under_eighteen or bool(answer and answer.is_child)

    @property
    def left_out_problem(self) -> Problem:
        return self.__facts.left_out

    def is_left_out(self, person: PersonRef) -> bool:
        return clean_name(person.name) in self.__left_out

    def story_of(self, person: PersonRef, except_story: int | None = None) -> TakesPart | None:
        """The running story this person is part of. One whose steps are waiting for their day counts as running, and so does one that is over
        for whoever still waits for the player because of it"""
        return next((story for story in self.__facts.stories if story.number != except_story and is_among(person, story.busy_people())), None)

    def problem_in_game(self, person: PersonRef) -> Problem | None:
        """What the last answer of the game says against this person: dead, not there, or traveling with the player"""
        answer = self.answer(person)
        if answer is None:
            return Problem.DEAD if person.base_id and person.base_id in self.__facts.dead_by_quest_tags else None
        if not answer.exists:
            return Problem.NOT_IN_GAME
        if answer.is_dead:
            return Problem.DEAD
        return Problem.FOLLOWER if answer.is_follower else None

    def problem_with(self, character: Character, except_story: int | None = None) -> Problem | None:
        """Why this person can't be in a story. None if they can

        Args:
            except_story: the number of a story they may be part of already
        """
        if self.is_under_eighteen(character):
            return Problem.UNDER_EIGHTEEN
        if self.is_left_out(character.person):
            return self.left_out_problem
        if self.story_of(character.person, except_story):
            return self.__facts.busy
        problem = self.problem_in_game(character.person)
        if problem:
            return problem
        if self.__is_kept_out_by_conversation(character.person, except_story):
            return Problem.IN_CONVERSATION
        answer = self.answer(character.person)
        if len(self.__by_name[clean_name(character.name)]) > 1 and not self.ref_id_in_game(character.person):
            return Problem.SEVERAL # Their memories could end up with somebody else of the same name
        if answer is None:
            if character.is_hidden_at_start:
                return Problem.HIDDEN
            return None if character.is_from_original_game or character.has_bio_from_player else Problem.NOT_IN_GAME
        if answer.is_hidden or (character.is_hidden_at_start and not answer.has_appeared):
            return Problem.HIDDEN
        return None

    def __is_kept_out_by_conversation(self, person: PersonRef, except_story: int | None) -> bool:
        """Not somebody who is part of the story already: they have joined the conversation while its step was being written, and the step counts"""
        if self.__facts.in_conversation is None or not self.__facts.in_conversation(person, self.name_in_game(person)):
            return False
        return not any(story.number == except_story and is_among(person, story.people()) for story in self.__facts.stories)

    def name_in_game(self, person: PersonRef) -> str:
        """In a game that is not in English, it differs from the name in the character list. '' if it isn't known"""
        return self.__facts.names.name_of(person)

    def ref_id_in_game(self, person: PersonRef) -> str:
        """'' if it isn't known"""
        return self.__facts.names.ref_id_of(person)

    def explain(self, character: Character, problem: Problem, except_story: int | None = None) -> str:
        """For the player: "Ysolda is already in a story: The Silver Bowl." """
        story = self.story_of(character.person, except_story) if problem == self.__facts.busy else None
        return problem.for_player(character.name, f": {story.title}" if story else "")

    def is_worth_asking(self, character: Character) -> bool:
        """Whether somebody goes into the raffle before the game is asked about them. Whoever it said is dead stays out, and whoever is
        not in the game is not asked about every day"""
        problem = self.problem_with(character)
        if problem in (None, Problem.FOLLOWER):
            return True
        if problem in (Problem.NOT_IN_GAME, Problem.HIDDEN, Problem.SEVERAL):
            answer = self.answer(character.person)
            return answer is None or self.__facts.day - answer.day >= DAYS_UNTIL_ASKED_AGAIN
        return False

    # --- The raffle ---

    def tickets(self, character: Character) -> int:
        if not self.__facts.has_more_tickets:
            return TICKETS
        ended = [story.end_day() for story in self.__facts.stories if is_among(character.person, story.people())]
        return TICKETS_AFTER_A_STORY if any(day is not None and self.__facts.day - day <= DAYS_WITH_MORE_TICKETS for day in ended) else TICKETS

    def last_day_as_main(self, character: Character) -> int | None:
        days = [day for story in self.__facts.stories if story.main.is_same(character.person) and (day := story.end_day()) is not None]
        return max(days, default=None)

    def raffle(self, characters: Iterable[Character], rng: random.Random) -> list[Character]:
        """All of them, in the order in which they are drawn. Somebody with three tickets is three times as likely to come first"""
        # A random number to the power of 1 / tickets, sorted, draws without putting anybody back
        order = [(rng.random() ** (1 / self.tickets(character)), character) for character in characters]
        return [character for _, character in sorted(order, key=lambda entry: entry[0], reverse=True)]

    def draw_mains(self, characters: list[Character], rng: random.Random, uses_wishes: bool = True) -> list[Character]:
        """The possible main persons, in the order in which they are drawn"""
        possible = [character for character in characters if self.is_worth_asking(character)]
        rested = [character for character in possible if not self.__was_main_recently(character)]
        if uses_wishes:
            wished = [character for character in rested if clean_name(character.name) in self.__wanted]
            if wished:
                return self.raffle(wished, rng)
        if rested:
            return self.raffle(rested, rng)
        return sorted(possible, key=lambda character: self.last_day_as_main(character) or 0) # Nobody else is left: the longest time ago first

    def __was_main_recently(self, character: Character) -> bool:
        day = self.last_day_as_main(character)
        return day is not None and self.__facts.day - day < DAYS_WITHOUT_TICKETS

    def draw_others(self, main: Character, hold: str, rng: random.Random, skipped_tags: Iterable[str] = ()) -> tuple[str, list[Character]]:
        """The people who are suggested for a new story, in the order in which they are drawn, and the tag they share with the main person.
        '' and the whole hold if the main person has no tag in the list of the hold, or only tags nobody else has

        Args:
            skipped_tags: tags whose people have turned out to be dead or missing
        """
        others = [character for character in self.of_hold(hold) if not character.person.is_same(main.person) and self.is_worth_asking(character)]
        in_list = self.hold_tags.tags_of(hold)
        tags = [tag for tag in main.tags if tag in in_list and tag not in set(skipped_tags)]
        rng.shuffle(tags)
        for tag in tags:
            with_tag = [character for character in others if tag in character.tags]
            if with_tag:
                return tag, self.raffle(with_tag, rng)
        return "", self.raffle(others, rng)

    def with_tag(self, tag: str) -> list[Character]:
        return [character for character in self.__characters if tag in character.tags]

    def draw_for_step(self, story: Story, already_offered: list[Character], rng: random.Random) -> list[Character]:
        """People from the hold of the story who could join its next step"""
        offered = [character.person for character in already_offered] + story.people()
        return self.raffle([character for character in self.of_hold(story.hold) if self.is_worth_asking(character) and not is_among(character.person, offered)], rng)

    def who_can(self, characters: Iterable[Character], most: int | None = None, except_story: int | None = None) -> list[Character]:
        """Those who can be in a story, in the same order, at most this many"""
        found: list[Character] = []
        for character in characters:
            if most is not None and len(found) >= most:
                break
            if self.problem_with(character, except_story) is None:
                found.append(character)
        return found

    def unavailable_names(self, hold: str, except_story: int | None = None) -> list[str]:
        """Who can't take part, for the prompt: everybody traveling or talking with the player or in another running story, and from this hold the
        dead, the children, and those on the list People to Leave Out"""
        names: list[str] = []
        for character in self.__characters:
            problem = self.problem_with(character, except_story)
            if problem in (Problem.FOLLOWER, self.__facts.busy, Problem.IN_CONVERSATION) or (problem in (Problem.DEAD, Problem.UNDER_EIGHTEEN, self.__facts.left_out) and hold in character.holds):
                names.append(character.name)
        in_other_stories = [person.name for story in self.__facts.stories if story.number != except_story for person in story.busy_people()]
        return list(dict.fromkeys(names + in_other_stories))
