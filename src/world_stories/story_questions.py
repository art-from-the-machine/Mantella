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


def is_due(story: Story, day: int) -> bool:
    """Whether the next step has to be written now. Not while written steps still wait for their day"""
    return not story.is_fully_written() and not story.waiting_steps() and story.next_step_day <= day


def counted_as_running(record: Record, people: StoryPeople) -> list[Story]:
    """The stories that take up a place. One whose main person travels with the player waits, and takes up none"""
    from src.world_stories.story_keeper import is_main_traveling
    return [story for story in record.running() if not is_main_traveling(story, people)]


def new_stories_wanted(record: Record, people: StoryPeople, settings: StorySettings, day: int, hold: str, stories_about_to_end: int = 0, is_rest: bool = False) -> int:
    """How many stories Mantella starts by itself in this check, in the hold where the player is. For the rest of a check that was already
    made (is_rest), no additional one"""
    if not hold:
        return 0
    running = counted_as_running(record, people)
    wanted = settings.stories_at_once - len(running) + stories_about_to_end
    if wanted <= 0 and not is_rest and record.last_check_hold == hold and not any(story.hold == hold for story in running) \
            and len(running) < settings.stories_at_once + settings.additional_in_new_hold:
        wanted = 1 # The player has moved here, and would find nothing for many days
    if settings.most_new_per_day is not None:
        wanted = min(wanted, settings.most_new_per_day - (record.new_stories if record.new_stories_day == day else 0))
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
    """The questions for one check"""

    def __init__(self, record: Record, people: StoryPeople, settings: StorySettings, day: int, hold: str, rng: random.Random):
        self.drawn = DrawnPeople(day, hold)
        self.__settings = settings
        self.__rng = rng
        self.__asked: list[PersonRef] = []
        self.__rounds = 0
        self.__skipped_tags: dict[str, list[str]] = {}
        due = [story for story in record.running() if is_due(story, day)]
        self.__first: list[PersonRef] = [person for story in record.running() if story in due or any(step.day <= day for step in story.waiting_steps()) for person in story.people()]
        # Whoever travels with the player may have stopped, so their story can go on
        self.__first += [story.main for story in record.running() if story not in due]
        for story in due:
            mentioned = people.mentioned_in(story.texts(), story.hold, story.people())
            drawn = people.draw_for_step(story, mentioned, rng)[:settings.people_for_step + SPARES] if settings.people_for_step else []
            self.drawn.for_steps[story.number] = drawn
            self.__first += [character.person for character in [*mentioned, *drawn]]
        self.__new_stories = new_stories_wanted(record, people, settings, day, hold, stories_about_to_end=len(due))
        if self.__new_stories:
            self.drawn.mains = people.draw_mains(people.of_hold(hold), rng)[:MAINS_ASKED * self.__new_stories]
            self.__first += [character.person for character in self.drawn.mains]

    @property
    def is_anything_needed(self) -> bool:
        """Whether this check has anything to do, so the game is also asked about its quests"""
        return bool(self.__first) or self.__new_stories > 0

    def next_round(self, people: StoryPeople) -> list[PersonRef]:
        """Whom to ask about now. Empty once everybody who could be needed is known"""
        self.__rounds += 1
        if self.__rounds > MOST_ROUNDS:
            return []
        if self.__rounds == 1:
            questions = without_repeats(self.__first)
        else:
            questions = self.__others_of_new_stories(people)
        questions = [person for person in questions if not any(person.is_same(asked) for asked in self.__asked)]
        self.__asked += questions
        return questions

    def __others_of_new_stories(self, people: StoryPeople) -> list[PersonRef]:
        """The people for the main persons that were found. If nobody with a tag can take part, the next tag is drawn"""
        questions: list[PersonRef] = []
        for main in people.who_can(self.drawn.mains, self.__new_stories):
            chosen = self.drawn.others.get(main.key)
            if chosen and (not chosen[0] or people.who_can(chosen[1], 1)):
                continue
            if chosen:
                self.__skipped_tags.setdefault(main.key, []).append(chosen[0])
            tag, others = people.draw_others(main, self.drawn.hold, self.__rng, self.__skipped_tags.get(main.key, []))
            others = others[:self.__settings.people_for_new_story + SPARES]
            self.drawn.others[main.key] = (tag, others)
            questions += [character.person for character in others]
        return without_repeats(questions)
