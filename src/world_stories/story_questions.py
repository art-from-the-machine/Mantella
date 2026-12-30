"""Which people the game is asked about before a check. Mantella can't call the game, so its questions go in the replies to the game's
messages, round after round, until everybody who could be needed is known.
"""
import random
from dataclasses import dataclass, field

from src.world_stories.story import PersonRef, Story, without_repeats
from src.world_stories.story_context import StorySettings
from src.world_stories.story_people import Character, StoryPeople
from src.world_stories.story_store import Record

MAINS_ASKED = 10 # Possible main persons for each new story
SPARES = 5 # How many more people are asked about than needed, in case somebody is dead or missing
MOST_ROUNDS = 6


def is_due(record: Record, story: Story, day: int, most_days: int) -> bool:
    """Whether the next step has to be written now. Not while written steps still wait for their day, while somebody waits for the player, or
    while somebody has agreed to meet them soon enough. On a day on which somebody has agreed to meet the player, Mantella first asks again

    Args:
        most_days: Longest Time Between Steps
    """
    return _can_go_on(story) and story.next_step_day <= day and not story.open_waitings() and record.meeting_before_next_step(story, most_days) is None


def is_agreed_day(story: Story, day: int) -> bool:
    """Whether Mantella has to ask again who waits for the player, also while somebody else still does"""
    return _can_go_on(story) and story.steps[-1].has_agreed_day(day)


def _can_go_on(story: Story) -> bool:
    return not story.is_fully_written() and not story.waiting_steps() and not story.steps[-1].has_hidden_waiting


def counted_as_running(record: Record, people: StoryPeople) -> list[Story]:
    """The stories that take up a place. One whose main person travels with the player waits, and takes up none"""
    from src.world_stories.story_keeper import is_main_traveling
    return [story for story in record.running() if not is_main_traveling(story, people)]


def new_stories_wanted(record: Record, people: StoryPeople, settings: StorySettings, day: int, hold: str, stories_about_to_end: int = 0, is_rest: bool = False) -> int:
    """How many stories Mantella starts by itself in this check, in the hold where the player is. For the rest of a check that was already
    made (is_rest), no additional one"""
    if not hold:
        return 0
    may_add = not is_rest and record.last_check_hold == hold
    return new_ones_wanted(Places(settings.stories_at_once, settings.additional_in_new_hold, settings.most_new_per_day), [story.hold for story in counted_as_running(record, people)],
                           hold, may_add, record.new_stories if record.new_stories_day == day else 0, stories_about_to_end)


@dataclass(frozen=True)
class Places:
    """The settings that say how many stories or events there can be"""
    at_once: int
    additional_in_new_hold: int
    most_new_per_day: int | None # None for no limit


def new_ones_wanted(places: Places, taken: list[str], hold: str, may_add: bool, new_today: int, about_to_be_free: int = 0) -> int:
    """How many can begin in this hold.

    Args:
        taken: the hold of each one that takes up a place
        may_add: whether one can begin although all places are taken, if the player has moved to a hold without any
        new_today: how many have begun by themselves today
    """
    wanted = places.at_once - len(taken) + about_to_be_free
    if wanted <= 0 and may_add and hold not in taken and len(taken) < places.at_once + places.additional_in_new_hold:
        wanted = 1 # The player has moved here, and would find nothing for many days
    if places.most_new_per_day is not None:
        wanted = min(wanted, places.most_new_per_day - new_today)
    return max(0, wanted)


@dataclass
class DrawnPeople:
    """Who was drawn for a check, in the order of the raffle, while the game was being asked about them. The check uses the same order"""
    day: int
    hold: str
    mains: list[Character] = field(default_factory=list)
    others: dict[str, tuple[str, list[Character]]] = field(default_factory=dict) # The key of a main person -> the tag, and who has it
    for_steps: dict[int, list[Character]] = field(default_factory=dict) # The number of a story -> who could join its next step


class Questions:
    """The questions for one check: about everybody who is needed in any case, and about those who are drawn for what is new"""

    def __init__(self, people: StoryPeople, people_suggested: int, day: int, hold: str, rng: random.Random, first: list[PersonRef], wanted: int):
        """
        Args:
            people_suggested: how many people are suggested besides each main person
            first: who is asked about in any case
            wanted: how many new stories or events could begin in this check
        """
        self.drawn = DrawnPeople(day, hold)
        self.__people_suggested = people_suggested
        self.__rng = rng
        self.__asked: list[PersonRef] = []
        self.__rounds = 0
        self.__skipped_tags: dict[str, list[str]] = {}
        self.__first = list(first)
        self.__wanted = wanted
        if wanted:
            self.drawn.mains = people.draw_mains(people.of_hold(hold), rng)[:MAINS_ASKED * wanted]
            self.__first += [character.person for character in self.drawn.mains]

    @property
    def is_anything_needed(self) -> bool:
        """Whether this check has anything to do, so the game is also asked about its quests"""
        return bool(self.__first) or self.__wanted > 0

    def next_round(self, people: StoryPeople) -> list[PersonRef]:
        """Whom to ask about now. Empty once everybody who could be needed is known"""
        self.__rounds += 1
        if self.__rounds > MOST_ROUNDS:
            return []
        if self.__rounds == 1:
            questions = without_repeats(self.__first)
        else:
            questions = self.__others(people)
        questions = [person for person in questions if not any(person.is_same(asked) for asked in self.__asked)]
        self.__asked += questions
        return questions

    def __others(self, people: StoryPeople) -> list[PersonRef]:
        """The people for the main persons that were found. If nobody with a tag can take part, the next tag is drawn"""
        questions: list[PersonRef] = []
        for main in people.who_can(self.drawn.mains, self.__wanted):
            chosen = self.drawn.others.get(main.key)
            if chosen and (not chosen[0] or people.who_can(chosen[1], 1)):
                continue
            if chosen:
                self.__skipped_tags.setdefault(main.key, []).append(chosen[0])
            tag, others = people.draw_others(main, self.drawn.hold, self.__rng, self.__skipped_tags.get(main.key, []))
            others = others[:self.__people_suggested + SPARES]
            self.drawn.others[main.key] = (tag, others)
            questions += [character.person for character in others]
        return without_repeats(questions)


class StoryQuestions(Questions):
    """Also about everybody in the stories that go on today, and those who could join them"""

    def __init__(self, record: Record, people: StoryPeople, settings: StorySettings, day: int, hold: str, rng: random.Random):
        about_to_end = len([story for story in record.running() if is_due(record, story, day, settings.longest)])
        # While somebody waits for the player, the answers can show that they no longer can, and then the step is written
        due = [story for story in record.running() if is_due(record, story, day, settings.longest) or story.open_waitings()]
        first: list[PersonRef] = [person for story in record.running() if story in due or any(step.day <= day for step in story.waiting_steps()) for person in story.people()]
        # Whoever travels with the player may have stopped, so their story can go on
        first += [story.main for story in record.running() if story not in due]
        # Whoever wants to talk to the player or waits for them, also in a story that is over: the game says so for as long as they live
        first += [wants.person for story in record.stories for wants in story.who_wants_to_talk()]
        first += [person for story in record.stories if story.is_over() for person in (story.people() if story.has_question_after_last_step() else story.busy_people())]
        for_steps: dict[int, list[Character]] = {}
        for story in due:
            mentioned = people.mentioned_in(story.texts(), story.hold, story.people())
            drawn = people.draw_for_step(story, mentioned, rng)[:settings.people_for_step + SPARES] if settings.people_for_step else []
            for_steps[story.number] = drawn
            first += [character.person for character in [*mentioned, *drawn]]
        super().__init__(people, settings.people_for_new_story, day, hold, rng, first, new_stories_wanted(record, people, settings, day, hold, stories_about_to_end=about_to_end))
        self.drawn.for_steps = for_steps
