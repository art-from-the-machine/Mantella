"""Who in a story wants to talk to the player or waits for them now, what a conversation with them says about it, and when they have talked.

The judge decides who wants to talk (WantsToTalk in story.py), and the question before a step decides who waits (WaitsForPlayer, asked in
story_waiting.py). Both are saved with the step. Here they are only used.
"""
import threading
from dataclasses import dataclass
from typing import Callable, Iterable

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_stories.current_conversation import is_person_in_game
from src.world_stories.story import MISSED, TALKED, TRAVELS, Meeting, MemoryEntry, PersonRef, Story, StoryStep, Waiter, WaitsForPlayer, clean_name
from src.world_stories.story_context import StoryContext
from src.world_stories.story_keeper import StoryKeeper
from src.world_stories.story_people import Problem, StoryPeople
from src.world_stories.story_store import Record, StoryStore
from src.world_stories.story_texts import names_text

log = get_topic_logger(LogTopic.WORLD_STORIES)

NOT_THERE = (Problem.DEAD, Problem.NOT_IN_GAME)
LONGEST_START = 120 # Seconds in real time from the end of a meeting in the game until Mantella hears of the conversation. It can wait for a summary


def is_still_there(person: PersonRef, people: StoryPeople) -> bool:
    """Not after they have died, are not in the game any more, or were left out of stories by the player"""
    return people.problem_in_game(person) not in NOT_THERE and not people.is_left_out(person)


def is_with_player(person: PersonRef, people: StoryPeople) -> bool:
    """They travel with the player and can talk to them at any time, so they neither come nor wait anywhere"""
    return people.problem_in_game(person) == Problem.FOLLOWER


def how_waiting_ends(waits: WaitsForPlayer, people: StoryPeople, how: str) -> str:
    """Nobody waits in vain while they travel with the player. Notes who does, so it is not said of them

    Returns:
        TRAVELS if that is everybody who is still there, otherwise how
    """
    for waiter in waits.people:
        waiter.was_with_player = is_with_player(waiter.person, people)
    there = [waiter for waiter in waits.people if is_still_there(waiter.person, people)]
    return TRAVELS if how in MISSED and there and all(waiter.was_with_player for waiter in there) else how


@dataclass(frozen=True)
class Wish:
    """Somebody who wants to talk to the player because of a step"""
    person: PersonRef
    reason: str # '' if the judge gave none
    story: int
    step: int
    what_happened: str # The text of the step. Another one can take its place under the same number
    day: int


@dataclass(frozen=True)
class Waiting:
    """People who wait for the player because of a step"""
    waits: WaitsForPlayer
    present: tuple[Waiter, ...] # Without anybody who is not there any more. Never empty
    at_place: tuple[Waiter, ...] # Also without those who travel with the player: they only want to talk. Can be empty
    story: int
    step: int
    what_happened: str
    day: int

    def is_here(self, place_here: str) -> bool:
        """Whether a conversation takes place where they wait. Without a building, they wait wherever they are

        Args:
            place_here: the ID of the building the player is in, if somebody waits for them there
        """
        return not self.waits.place_id or self.waits.place_id == place_here


def wishes(record: Record) -> list[Wish]:
    """Everybody who wants to talk to the player now, whoever has wanted to for the longest time first"""
    found = [Wish(wants.person, wants.reason, story.number, newest[0], newest[1].what_happens, newest[1].day)
             for story in record.stories if (newest := story.newest_step()) for wants in story.who_wants_to_talk()]
    return sorted(found, key=lambda wish: (wish.day, wish.story)) # In the order of the judge's answer within a step


def wishes_of_those_there(record: Record, people: StoryPeople) -> list[Wish]:
    return [wish for wish in wishes(record) if is_still_there(wish.person, people)]


def waitings_of_those_there(record: Record, people: StoryPeople) -> list[Waiting]:
    """Everybody who waits for the player now, those who began first come first"""
    found: list[Waiting] = []
    for story in record.stories:
        newest = story.newest_step()
        for waits in story.open_waitings():
            present = tuple(waiter for waiter in waits.people if is_still_there(waiter.person, people))
            if newest and present:
                at_place = tuple(waiter for waiter in present if not is_with_player(waiter.person, people))
                found.append(Waiting(waits, present, at_place, story.number, newest[0], newest[1].what_happens, waits.day))
    return sorted(found, key=lambda waiting: (waiting.day, waiting.story))


def does_anybody_need_player(record: Record) -> bool:
    """Mostly not. So a conversation starts as fast as without stories"""
    return bool(wishes(record)) or any(story.open_waitings() for story in record.stories)


# --- What a conversation is told ---

def _with_reason(sentence: str, reason: str, begin: str = "Reason") -> str:
    return sentence + (f" {begin}: {reason}" if reason else "")


def wish_event(name: str, reason: str, player_name: str) -> str:
    return _with_reason(f"{name} wants to talk to {player_name}.", reason)


def waiting_event(name: str, reason: str, others: list[str], absent: list[str], player_name: str) -> str:
    """At the place where they wait

    Args:
        others: who else waits there
        absent: who wanted to be there too, but the game could not bring them
    """
    sentence = f"{names_text([name, *others])} {'are' if others else 'is'} waiting here for {player_name}." + (f" {names_text(absent)} did not come." if absent else "")
    return _with_reason(sentence, reason, f"The reason of {name}" if others else "Reason")


def waiting_elsewhere_event(name: str, reason: str, where: str, player_name: str) -> str:
    """The player meets them before going to the place where they wait"""
    return _with_reason(f"{name} is waiting for {player_name} {where}.", reason)


def memory_event(name: str, memory: str) -> str:
    """Which of the many things somebody remembers is meant"""
    return f"What {name} remembers of it: {memory}"


@dataclass(frozen=True)
class Told:
    """What the running conversation was told about somebody in it, and what is over once they have really talked"""
    store: StoryStore
    name: str # What the game calls them, for comparing
    person: PersonRef
    story: int
    step: int
    what_happened: str
    ends_wish: bool
    ends_waiting: bool


class PlayerTalks:
    """Remembers whom the running conversation has been told about, so everybody brings something up once, and only those who did have talked
    about it afterwards"""

    def __init__(self, get_context: Callable[[], StoryContext], keeper: StoryKeeper):
        self.__get_context = get_context
        self.__keeper = keeper
        self.__lock = threading.Lock()
        self.__told: list[Told] = []
        self.__looked_at: set[PersonRef] = set() # Their stories stay as they are during the conversation, so looking once is enough
        self.__kept: list[tuple[Meeting, float]] = [] # Meetings that have ended in the game without the player missing them, and when, in real time

    def forget(self) -> None:
        """Another conversation begins. The game says that a meeting was kept while it gets the start of the conversation ready, so mostly just before
        Mantella hears of it. What ended longer ago has nothing to do with this conversation"""
        with self.__lock:
            self.__told, self.__looked_at = [], set()
            now = self.__get_context().clock()
            self.__kept = [(meeting, at) for meeting, at in self.__kept if now - at <= LONGEST_START]

    def save_was_loaded(self) -> None:
        """No meeting has been kept yet in this save. A conversation from before it can still be open here, and ends when the next one starts"""
        with self.__lock:
            self.__kept = []

    def meetings_changed(self, before: list[Meeting], now: list[Meeting]) -> None:
        """The game ends a meeting as soon as the two talk at the place and time they have agreed on. An ordinary talk before that doesn't end it"""
        with self.__lock:
            at = self.__get_context().clock()
            self.__kept += [(meeting, at) for meeting in before if not meeting.was_missed
                            and not any(other.person == meeting.person for other in now)] # Otherwise, they missed it, or have agreed on another one instead

    def tell(self, store: StoryStore, in_conversation: Iterable[PersonRef], place_here: str = "") -> list[str]:
        """What the conversation has to know about the people in it. Each of them is only told about once

        Args:
            in_conversation: as the game names them, without the player
            place_here: the ID of the building the player is in, if somebody waits for them there
        """
        with self.__lock:
            in_conversation = [person for person in in_conversation if person not in self.__looked_at]
            self.__looked_at.update(in_conversation)
        if not in_conversation:
            return []
        with store.reading() as record:
            if not does_anybody_need_player(record):
                return []
            people = self.__get_context().people_for(record, store)
            all_wishes, all_waitings = wishes_of_those_there(record, people), waitings_of_those_there(record, people)
            events: list[str] = []
            with self.__lock:
                for in_game in in_conversation:
                    if any(told.name == clean_name(in_game.name) for told in self.__told):
                        continue

                    def is_them(person: PersonRef) -> bool:
                        return is_person_in_game(person, people.name_in_game(person), in_game)
                    by_story: dict[int, tuple[PersonRef, Wish | None, Waiting | None]] = {} # Two if one of the stories is over
                    for wish in all_wishes:
                        if is_them(wish.person):
                            by_story[wish.story] = wish.person, wish, None
                    for waiting in all_waitings:
                        if waiter := next((waiter for waiter in waiting.present if is_them(waiter.person)), None):
                            by_story[waiting.story] = waiter.person, by_story[waiting.story][1] if waiting.story in by_story else None, waiting
                    for person, wants, waits in by_story.values():
                        events += self.__tell_about(store, record, people, in_game.name, person, wants, waits, place_here)
        return events

    def __tell_about(self, store: StoryStore, record: Record, people: StoryPeople, name: str, person: PersonRef, wish: Wish | None, waiting: Waiting | None, place_here: str) -> list[str]:
        """What one person wants because of one story, and what they remember of it. At least one of wish and waiting is given"""
        about = wish or waiting
        assert about is not None
        is_here = waiting is not None and (waiting.is_here(place_here) or is_with_player(person, people))
        # Whoever wants to talk to the player and also waits for them still waits after a conversation somewhere else
        self.__told.append(Told(store, clean_name(name), person, about.story, about.step, about.what_happened,
                                ends_wish=wish is not None, ends_waiting=waiting is not None and (is_here or wish is None)))
        lines = [wish_event(name, wish.reason, record.player_name)] if wish else []
        lines += [self.__waiting_line(waiting, person, name, is_here, people, record.player_name)] if waiting else []
        for line in lines:
            log.info(f"The conversation is told: {line}")
        memory = self.__memory_of(store, record, people, about, person)
        return lines + ([memory_event(name, memory)] if memory else [])

    @staticmethod
    def __waiting_line(waiting: Waiting, person: PersonRef, name: str, is_here: bool, people: StoryPeople, player_name: str) -> str:
        reason = next(waiter.reason for waiter in waiting.present if waiter.person.is_same(person))
        if is_with_player(person, people):
            return wish_event(name, reason, player_name)
        if not is_here:
            return waiting_elsewhere_event(name, reason, waiting.waits.where, player_name)
        others = [(people.name_in_game(waiter.person) or waiter.person.name, waiter.is_missing) for waiter in waiting.at_place if not waiter.person.is_same(person)]
        return waiting_event(name, reason, [other for other, is_missing in others if not is_missing], [other for other, is_missing in others if is_missing], player_name)

    def __memory_of(self, store: StoryStore, record: Record, people: StoryPeople, about: Wish | Waiting, person: PersonRef) -> str:
        """What this person remembers of the step. '' if they had no part in it, or no longer remember it"""
        story = record.story(about.story)
        entry: MemoryEntry | None = story.steps[about.step - 1].entry_of(person) if story else None
        return (self.__keeper.text_in_file(store, people, story, about.step, entry) or "").strip() if story and entry else ""

    # --- Afterwards ---

    def conversation_ended(self, store: StoryStore | None, talked_with: Iterable[str]) -> None:
        """Whoever wanted to talk to the player or waited for them has done so, whether or not a summary was saved. After a conversation that was too
        short for one, nothing has changed

        Args:
            store: of the playthrough. None if there is none yet
            talked_with: who was in it for long enough, as the game names them
        """
        names = {clean_name(name) for name in talked_with}
        with self.__lock:
            all_told, self.__told = self.__told, []
            kept = [meeting for meeting, _ in self.__kept if clean_name(meeting.person.name) in names]
            self.__kept = [(meeting, at) for meeting, at in self.__kept if meeting not in kept] # The others can be about a conversation that is just starting
        for told in all_told:
            if told.name in names:
                self.__have_talked(told)
        if store and kept:
            self.__have_met(store, kept)

    def __have_met(self, store: StoryStore, kept: list[Meeting]) -> None:
        """At the place and time they had agreed on. The game takes care of these meetings, so nobody waits here any more"""
        with store.changing() as record:
            # One for a later day was called off. Only asked now, as the game says what day it is a few minutes after midnight
            kept = [meeting for meeting in kept if meeting.day is None or meeting.day <= (record.current_day or 0)]
            for story in list(record.stories):
                if story not in record.stories or story.is_over(): # Deleted with an earlier one, or nothing is written about it any more
                    continue
                for place in dict.fromkeys(meeting.place for meeting in kept):
                    met = [Waiter(person, meeting.reason) for meeting in kept if meeting.place == place for person in story.people() if record.is_meeting_of(person, meeting)]
                    if met:
                        self.__keeper.has_talked(record, story)
                        record.note_meeting(story, met, place, TALKED)
                        log.info(f"{names_text([waiter.person.name for waiter in met])} met {record.player_name} at {place}, as agreed. This counts for {story.title}")

    def __have_talked(self, told: Told) -> None:
        context = self.__get_context()
        with told.store.changing() as record:
            story = record.story(told.story)
            step = story.steps[told.step - 1] if story and len(story.steps) >= told.step else None
            if story is None or step is None or step.is_waiting or step.what_happens != told.what_happened:
                return # It was deleted or written again meanwhile, or an older save was loaded in which it hasn't happened yet
            self.__keeper.has_talked(record, story)
            if told.ends_wish:
                self.__end_wish(record, story, step, told.person)
            newest = story.step_about_player()
            ended = [waiting for waiting in story.open_waitings() if waiting.has(told.person)] if told.ends_waiting and newest and newest[1] is step else []
            for waiting in ended:
                # On the day of the next step, Mantella asks again: they may have agreed on something else
                record.end_waiting(story, waiting, TALKED, context.dice.days_until_next(context.settings.shortest, context.settings.longest))
            if told.ends_waiting: # The first one in the conversation has ended it for everybody
                for waiting in step.waitings:
                    if waiting.end and waiting.how_it_ended == TALKED and waiting.end.day == record.current_day:
                        for waiter in waiting.people:
                            waiter.has_talked = waiter.has_talked or waiter.person.is_same(told.person)

    @staticmethod
    def __end_wish(record: Record, story: Story, step: StoryStep, person: PersonRef) -> None:
        for wants in step.wants_to_talk:
            if wants.person.is_same(person) and wants.talked_day is None:
                wants.talked_day = record.current_day or 0
                log.info(f"{person.name} has talked to {record.player_name} about {story.title}")
