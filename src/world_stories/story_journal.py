"""The stories in the player's journal: what the game needs for them. Each story is a quest there, with a text and a line for each of its people.
The script MantellaStoryJournal.psc of the game does the rest.
"""
import hashlib
import re
from dataclasses import dataclass

from src.world_stories.story import PersonRef, Story, StoryStep, clean_name
from src.world_stories.story_people import StoryPeople
from src.world_stories.story_store import Record

# As in Mantella.esp
MOST_STORIES = 50
MOST_PEOPLE = 8

DAYS_AFTER_THE_END = 30 # So long the game is told that a story has ended. It can hear of it late, such as after World Stories was off for a while
FOR_THE_GAME = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...", "<": "(", ">": ")"}) # The game can't show some of them, and replaces what is in <>


@dataclass(frozen=True)
class JournalStory:
    number: int
    step_id: str # Another one with each new step. With the same one, only the texts or the names have changed
    title: str
    text: str
    people: tuple[PersonRef, ...] = () # The main person first. Nobody once it has ended
    has_ended: bool = False


def make_journal(record: Record, people: StoryPeople) -> tuple[tuple[JournalStory, ...], int]:
    """Every running story, and those that have ended lately. The game removes whatever it has that is missing here.

    Returns:
        the stories, and how many running ones are left out because the journal has no room for them
    """
    has_happened = [story for story in record.stories if story.newest_step()]
    running = sorted((story for story in has_happened if not story.is_over()), key=lambda story: story.number)
    today = record.current_day or 0
    ended = sorted((story for story in has_happened if story.is_over() and _end_day(story) >= today - DAYS_AFTER_THE_END), key=lambda story: (_end_day(story), story.number))
    stories = [*running[:MOST_STORIES], *ended[-MOST_STORIES:]]
    return tuple(_for_journal(story, people) for story in stories), max(0, len(running) - MOST_STORIES)


def _end_day(story: Story) -> int:
    return story.end_day() or 0


def _for_journal(story: Story, people: StoryPeople) -> JournalStory:
    newest = story.newest_step()
    assert newest
    number, step = newest
    text = story.just_happened if number == 1 else step.why_now
    has_ended = story.is_over()
    return JournalStory(story.number, _step_id(story, number, step), _for_game(story.title), _for_game(text), () if has_ended else _people_of(story, number, step, people), has_ended)


def _step_id(story: Story, number: int, step: StoryStep) -> str:
    """The player can change the text of the first step on the World tab, but not the one of a later step"""
    return f"1|{story.created_at}" if number == 1 else f"{number}|{hashlib.sha256(step.why_now.encode()).hexdigest()[:8]}"


def _people_of(story: Story, number: int, step: StoryStep, people: StoryPeople) -> tuple[PersonRef, ...]:
    """The main person, and everybody who took part in this step or heard of it, as the game names them"""
    others = [other.person for other in story.others] if number == 1 else [entry.person for entry in step.memories]
    found: list[PersonRef] = []
    for person in [story.main, *others]:
        in_game = PersonRef(people.name_in_game(person) or person.name, person.base_id, people.ref_id_in_game(person))
        if not any(clean_name(in_game.name) == clean_name(other.name) and in_game.base_id == other.base_id for other in found):
            found.append(in_game)
    return tuple(found[:MOST_PEOPLE])


def _for_game(text: str) -> str:
    return re.sub(r"\s+", " ", text.translate(FOR_THE_GAME)).strip()
