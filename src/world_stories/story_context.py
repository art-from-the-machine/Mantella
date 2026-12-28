"""What every part of World Stories needs from the rest of Mantella: the settings, the game's characters, and what people remember"""
import random
import time
from dataclasses import dataclass
from typing import Any, Callable

from src import utils
from src.bio_section_filter import apply_bio_section_filter
from src.config.config_loader import ConfigLoader
from src.quest_tags.conditions import Atom, CheckList, Expression
from src.quest_tags.tracker import QuestTagTracker
from src.world_stories.current_conversation import CurrentConversation
from src.world_stories.story import WAITING, WRITTEN, MemoryEntry, PersonRef, Story, clean_id
from src.world_stories.story_checker import Finder
from src.world_stories.story_dice import StepResults, StoryDice
from src.world_stories.story_drives import StoryDrives
from src.world_stories.story_mark import read_mark
from src.world_stories.story_memories import MemoryFile, StoryMemories
from src.world_stories.story_people import Character, Problem, StoryFacts, StoryPeople, split_names
from src.world_stories.story_requests import StoryClient
from src.world_stories.story_store import Record, Removal, StoryStore
from src.world_stories.story_tables import StoryTables, TableFolders
from src.world_stories.story_texts import person_text

Outcomes = dict[str, tuple[int, int]] # Quest tag -> (outcome, when it was first seen)

FEWEST_STEPS = 2


@dataclass(frozen=True)
class StorySettings:
    """The settings on the World tab, within their limits"""
    is_enabled: bool
    stories_at_once: int
    additional_in_new_hold: int
    most_new_per_day: int | None # None for no limit
    people_for_new_story: int
    people_for_step: int
    most_steps: int
    shortest: int
    longest: int
    pause_minutes: int
    want: list[str]
    leave_out: list[str]

    @staticmethod
    def from_config(config: ConfigLoader) -> "StorySettings":
        shortest = max(0, config.world_stories_days_shortest)
        return StorySettings(
            is_enabled=bool(config.world_stories_enabled), stories_at_once=max(0, config.world_stories_at_once),
            additional_in_new_hold=max(0, config.world_stories_additional), most_new_per_day=config.world_stories_new_per_day if config.world_stories_new_per_day > 0 else None,
            people_for_new_story=max(1, config.world_stories_people_new), people_for_step=max(0, config.world_stories_people_step),
            most_steps=max(FEWEST_STEPS, config.world_stories_most_steps), shortest=shortest, longest=max(shortest, config.world_stories_days_longest),
            pause_minutes=max(0, config.world_stories_pause_minutes), want=split_names(config.world_stories_want), leave_out=split_names(config.world_stories_leave_out))


def people_dead_by_quest_tags(check_list: CheckList, outcomes: Outcomes) -> set[str]:
    """The base identifiers of everybody whose death is what a quest tag's current outcome says"""

    def dead_in(expression: Expression) -> set[str]:
        if isinstance(expression, Atom):
            says_dead = expression.is_death and expression.check.param1 and expression.op == "=" and expression.value == 1
            return {clean_id(expression.check.param1.split("|")[-1])} if says_dead else set()
        return {base_id for part in expression.parts for base_id in dead_in(part)} if expression.is_and else set()

    return {base_id for tag, (outcome, _) in outcomes.items() if tag in check_list.tags and outcome in check_list.tags[tag].outcomes
            for base_id in dead_in(check_list.tags[tag].outcomes[outcome])}


class StoryContext:
    """Replaced as a whole when the settings or the characters are loaded again"""

    def __init__(self, config: ConfigLoader, game: Any, language: str, rememberer: Callable[[], Any], writer_client: Callable[[], StoryClient | None],
                 judge_client: Callable[[], StoryClient | None], rng: random.Random | None = None, clock: Callable[[], float] = time.time, folders: TableFolders | None = None):
        """
        Args:
            rememberer: the Summaries in use, which reads and shortens people's memories
            writer_client, judge_client: create the client of each model when it is needed for the first time
            folders: where the lists are. From the settings if not given
        """
        self.config = config
        self.game = game
        self.language = language
        self.rememberer = rememberer
        self.writer_client = writer_client
        self.judge_client = judge_client
        self.rng = rng or random.Random()
        self.clock = clock
        self.tables = StoryTables(folders or TableFolders.from_config(config))
        self.drives = StoryDrives(self.tables)
        self.results = StepResults(self.tables)
        self.dice = StoryDice(self.results, self.rng)
        self.memories = StoryMemories(game.conversation_folder_path)
        self.conversation = CurrentConversation() # Handed on to the next context
        self.__quest_tags = QuestTagTracker()

    @property
    def settings(self) -> StorySettings:
        return StorySettings.from_config(self.config)

    def now(self) -> int:
        return int(self.clock())

    def quest_outcomes(self, store: StoryStore) -> Outcomes:
        return self.__quest_tags.get_outcomes(self.game, store.world_id)

    def people(self, store: StoryStore, is_by_itself: bool = False) -> StoryPeople:
        """Everybody who has a bio, with what is known about them now. See people_for"""
        with store.reading() as record:
            return self.people_for(record, store, is_by_itself)

    def people_for(self, record: Record, store: StoryStore, is_by_itself: bool = False) -> StoryPeople:
        """
        Args:
            is_by_itself: for a story that begins or goes on without a button. Whoever is in a conversation at this moment stays out of it.
                Whoever joins the conversation later does not, so what is being written is not thrown away
        """
        settings = self.settings
        in_conversation = CurrentConversation()
        in_conversation.starts(self.conversation.people if is_by_itself else [])
        return StoryPeople(self.game, self.tables, StoryFacts(record.current_day or 0, dict(record.answers), list(record.stories), settings.leave_out, settings.want,
                                                              people_dead_by_quest_tags(self.game.quest_check_list, self.quest_outcomes(store)), in_conversation.has, record.names.copy()))

    def is_in_conversation(self, people: StoryPeople, person: PersonRef) -> bool:
        """Whether somebody is in the conversation that is running now, or was"""
        return self.conversation.has(person, people.name_in_game(person))

    def who_is_in_conversation(self, people: StoryPeople, story: Story) -> str:
        """The first person of a story who is in the conversation that is running now. '' if nobody is"""
        return next((person.name for person in story.people() if self.is_in_conversation(people, person)), "")

    def outcomes_of(self, character: Character | None, outcomes: Outcomes) -> dict[str, int]:
        """The quest outcomes that are part of what this person knows"""
        return {tag: outcomes[tag][0] for tag in character.tags if tag in outcomes} if character else {}

    @staticmethod
    def name_and_ref_id(people: StoryPeople, person: PersonRef) -> tuple[str, str]:
        """What the game calls somebody. The folder of their memories is named after this"""
        return people.name_in_game(person) or person.name, people.ref_id_in_game(person)

    def memory_file(self, store: StoryStore, people: StoryPeople, person: PersonRef, written: MemoryEntry | Removal | None = None) -> MemoryFile:
        """
        Args:
            written: an entry that is in the file already. The person may have had another name in the game then
        """
        name, ref_id = self.name_and_ref_id(people, person)
        return self.memories.file_of(store.world_id, name, ref_id, written.folder if written else "", written.name_in_file if written else "")

    def finder_for(self, people: StoryPeople, except_story: int | None) -> Callable[[list[Character]], Finder]:
        """How names in an answer are read: whom they mean, and whether that person can take part.

        Args:
            except_story: the number of the story the answer is about. Being part of it is no obstacle
        """
        def with_asked_about(asked_about: list[Character]) -> Finder:
            def find(name: str) -> Character | tuple[str, Problem]:
                found = people.find_by_name(name, asked_about)
                if isinstance(found, Problem):
                    return name, found
                problem = people.problem_with(found, except_story)
                return (found.name, problem) if problem else found
            return find
        return with_asked_about


class StoryBios:
    """What the requests say about a person: the whole bio, and everything they remember. The same text as in a conversation, except for
    the size of the headings, and for the days of the memories, which are always there. Made for one job, and remembers each person"""

    def __init__(self, context: StoryContext, store: StoryStore, people: StoryPeople, story: Story | None = None, steps_kept: int = 0):
        """
        Args:
            story: the story that is being written, None for a new one
            steps_kept: its later steps are being written again, so nobody remembers them in the request
        """
        self.__context = context
        self.__store = store
        self.__people = people
        self.__story = story
        self.__steps_kept = steps_kept
        self.__outcomes = context.quest_outcomes(store)
        self.__texts: dict[str, str] = {}

    def describe(self, character: Character) -> str:
        if character.key not in self.__texts:
            self.__texts[character.key] = self.__make(character)
        return self.__texts[character.key]

    def __make(self, character: Character) -> str:
        context, tags = self.__context, ",".join(character.tags)
        with self.__store.reading() as record:
            player_name = record.player_name
        bio = context.game.expand_bio_with_tags(character.bio, tags, self.__outcomes)
        bio = apply_bio_section_filter(bio, character.name, context.config, enabled=bool(getattr(context.config, "enable_bio_section_filter", False)))
        entries, replaced_marks = self.__entries_not_in_file(character.person)
        name, ref_id = context.name_and_ref_id(self.__people, character.person)
        memories = context.rememberer().get_memories_for_story(name, ref_id, self.__store.world_id, context.game.extract_dynamic_events(tags, self.__outcomes), entries,
                                                               lambda block: self.__is_left_out(block, replaced_marks))
        return person_text(character.name, utils.resolve_player_name_placeholder(bio, player_name) or "", utils.resolve_player_name_placeholder(memories, player_name) or "")

    def __is_left_out(self, block: str, replaced_marks: set[tuple[int, int]]) -> bool:
        mark = next((mark for line in block.split("\n") if (mark := read_mark(line))), None)
        if not mark:
            return False
        return mark in replaced_marks or (self.__story is not None and mark[0] == self.__story.number and mark[1] > self.__steps_kept)

    def __entries_not_in_file(self, person: PersonRef) -> tuple[list[tuple[int, str]], set[tuple[int, int]]]:
        """Entries that belong into this person's memories, but are not in the file yet: those of steps that were written ahead in this
        story, those that wait for the end of a conversation, and texts the player has just changed"""
        entries: list[tuple[int, str]] = []
        replaced: set[tuple[int, int]] = set()
        now = self.__context.now()
        with self.__store.reading() as record:
            for story in record.stories:
                is_this_story = self.__story is not None and story.number == self.__story.number
                for number, step in enumerate(story.steps, start=1):
                    entry = step.entry_of(person)
                    if entry is None or (is_this_story and number > self.__steps_kept) or (step.is_waiting and not is_this_story):
                        continue
                    if entry.state == WAITING or (entry.state == WRITTEN and entry.is_changed):
                        entries.append((entry.saved_at or now, f"[Day {step.day}]\n- {entry.text}"))
                        replaced.add((story.number, number))
        return entries, replaced


