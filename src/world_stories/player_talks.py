"""Who in a story wants to talk to the player now, what a conversation with them says about it, and when they have talked.

The judge decides who wants to, and it is saved with the step (WantsToTalk in story.py). Here it is only used.
"""
import threading
from dataclasses import dataclass
from typing import Callable, Iterable

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_stories.current_conversation import is_person_in_game
from src.world_stories.story import MemoryEntry, PersonRef, clean_name
from src.world_stories.story_context import StoryContext
from src.world_stories.story_keeper import StoryKeeper
from src.world_stories.story_people import Problem, StoryPeople
from src.world_stories.story_store import Record, StoryStore

log = get_topic_logger(LogTopic.WORLD_STORIES)

NOT_THERE = (Problem.DEAD, Problem.NOT_IN_GAME)


@dataclass(frozen=True)
class Wish:
    """Somebody who wants to talk to the player because of a step"""
    person: PersonRef
    reason: str # '' if the judge gave none
    story: int
    step: int
    what_happened: str # The text of the step. Another one can take its place under the same number
    day: int


def wishes(record: Record) -> list[Wish]:
    """Everybody who wants to talk to the player now, whoever has wanted to for the longest time first"""
    found = [Wish(wants.person, wants.reason, story.number, newest[0], newest[1].what_happens, newest[1].day)
             for story in record.stories if (newest := story.newest_step()) for wants in story.who_wants_to_talk()]
    return sorted(found, key=lambda wish: (wish.day, wish.story)) # In the order of the judge's answer within a step


def wishes_of_those_there(record: Record, people: StoryPeople) -> list[Wish]:
    """Without anybody who has died, is not in the game any more, or was left out of stories by the player since then"""
    return [wish for wish in wishes(record) if people.problem_in_game(wish.person) not in NOT_THERE and not people.is_left_out(wish.person)]


def wish_events(name: str, reason: str, memory: str, player_name: str) -> list[str]:
    """What the conversation says about it. The memory says which of the many things somebody remembers is meant"""
    return [f"{name} wants to talk to {player_name}." + (f" Reason: {reason}" if reason else "")] + ([f"What {name} remembers of it: {memory}"] if memory else [])


class PlayerTalks:
    """Remembers whom the running conversation has been told about, so everybody brings something up once, and only those who did have talked
    about it afterwards"""

    def __init__(self, get_context: Callable[[], StoryContext], keeper: StoryKeeper):
        self.__get_context = get_context
        self.__keeper = keeper
        self.__lock = threading.Lock()
        self.__told: list[tuple[StoryStore, str, Wish]] = [] # With what the game calls the person
        self.__looked_at: set[PersonRef] = set() # Their stories stay as they are during the conversation, so looking once is enough

    def forget(self) -> None:
        """Another conversation begins, or the one before is not part of the loaded save"""
        with self.__lock:
            self.__told, self.__looked_at = [], set()

    def tell(self, store: StoryStore, in_conversation: Iterable[PersonRef]) -> list[str]:
        """What the conversation has to know about the people in it. Each of them is only told about once

        Args:
            in_conversation: as the game names them, without the player
        """
        with self.__lock:
            in_conversation = [person for person in in_conversation if person not in self.__looked_at]
            self.__looked_at.update(in_conversation)
        if not in_conversation:
            return []
        with store.reading() as record:
            if not wishes(record):
                return [] # Mostly. So a conversation starts as fast as without stories
            people, player_name = self.__get_context().people_for(record, store), record.player_name
            events: list[str] = []
            with self.__lock:
                already_told = {name for _, name, _ in self.__told}
                for wish in wishes_of_those_there(record, people):
                    person = next((person for person in in_conversation if is_person_in_game(wish.person, people.name_in_game(wish.person), person)), None)
                    if person is None or clean_name(person.name) in already_told:
                        continue
                    self.__told.append((store, clean_name(person.name), wish))
                    events += wish_events(person.name, wish.reason, self.__memory_of(store, record, people, wish), player_name)
                    log.info(f"{person.name} wants to talk to {player_name}" + (f": {wish.reason}" if wish.reason else ""))
        return events

    def __memory_of(self, store: StoryStore, record: Record, people: StoryPeople, wish: Wish) -> str:
        """What this person remembers of the step. '' if they had no part in it, or no longer remember it"""
        story = record.story(wish.story)
        entry: MemoryEntry | None = story.steps[wish.step - 1].entry_of(wish.person) if story else None
        return (self.__keeper.text_in_file(store, people, story, wish.step, entry) or "").strip() if story and entry else ""

    def conversation_ended(self, remembered_by: Iterable[str]) -> None:
        """Whoever remembers the conversation has talked to the player. After one that was too short to be remembered, they still want to

        Args:
            remembered_by: for whom a summary of it was saved, as the game names them
        """
        names = {clean_name(name) for name in remembered_by}
        with self.__lock:
            told, self.__told = self.__told, []
        for store, name, wish in told:
            if name in names:
                self.__have_talked(store, wish)

    @staticmethod
    def __have_talked(store: StoryStore, wish: Wish) -> None:
        with store.changing() as record:
            story = record.story(wish.story)
            step = story.steps[wish.step - 1] if story and len(story.steps) >= wish.step else None
            if story is None or step is None or step.is_waiting or step.what_happens != wish.what_happened:
                return # It was deleted or written again meanwhile, or an older save was loaded in which it hasn't happened yet
            for wants in step.wants_to_talk:
                if wants.person.is_same(wish.person) and wants.talked_day is None:
                    wants.talked_day = record.current_day or 0
                    log.info(f"{wish.person.name} has talked to {record.player_name} about {story.title}")
