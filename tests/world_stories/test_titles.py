"""A language model writes a title that the character list doesn't have, or leaves one out: "Jarl Balgruuf" for Balgruuf the Greater"""
import pytest

from src.world_stories.story import is_jarl_by_first_name, without_title
from src.world_stories.story_checker import name_reader
from src.world_stories.story_people import Character, Problem
from tests.world_stories.story_world import World
from tests.world_stories.test_family_names import ANNA, characters, judge_writes, rename_others, with_people

BALGRUUF, ULFRIC, CAIUS = "Balgruuf the Greater", "Jarl Ulfric Stormcloak", "Commander Caius"


@pytest.mark.parametrize("name,expected", [
    ("Jarl Balgruuf the Greater", BALGRUUF), ("  jarl  Balgruuf", "Balgruuf"), ("High King Torygg", "Torygg"), ("Court Wizard Farengar", "Farengar"),
    (BALGRUUF, BALGRUUF), ("Jarl", "Jarl"), ("Jarlson Hammer", "Jarlson Hammer"), ("Old King Olaf", "Old King Olaf"), ("", ""), (None, "")])
def test_a_name_without_its_title(name, expected):
    assert without_title(name) == expected


@pytest.mark.parametrize("written,expected", [("Jarl Balgruuf", True), (" jarl balgruuf ", True), ("Jarl Balgruuf the Greater", False), ("Captain Hjalmar", False), ("Balgruuf", False), ("Jarl", False), (None, False)])
def test_a_jarl_by_first_name(written, expected):
    assert is_jarl_by_first_name(written) == expected


@pytest.mark.parametrize("written,in_list,asked_about,expected", [
    ("Jarl Balgruuf the Greater", [BALGRUUF], [], BALGRUUF), # Also if the bio was not in the request
    ("Jarl Balgruuf", [BALGRUUF], [], BALGRUUF),
    ("Ulfric Stormcloak", [ULFRIC], [], ULFRIC), # The title is missing
    ("High King Ulfric Stormcloak", [ULFRIC], [], ULFRIC), # Another title
    ("Jarl Ulfric", [ULFRIC], [], ULFRIC),
    ("Ulfric", [ULFRIC], [ULFRIC], ULFRIC),
    ("Ulfric", [ULFRIC], [], Problem.UNKNOWN), # Only a first name, and the bio was not in the request
    (CAIUS, [CAIUS, "Caius"], ["Caius"], CAIUS), # The exact name comes first
    ("Caius", [CAIUS, "Caius"], [CAIUS], "Caius"),
    ("Captain Tiffany", ["Tiffany"], [], "Tiffany"),
    ("Captain Tiffany Battle-Born", ["Tiffany"], ["Tiffany"], "Tiffany"), # A title and a family name
    ("Captain Hjalmar", ["Hjalmar Stone-Arm"], [], Problem.UNKNOWN), # This captain could be made up
    ("Captain Hjalmar", ["Hjalmar Stone-Arm"], ["Hjalmar Stone-Arm"], "Hjalmar Stone-Arm"),
    ("Jarl Idgrod", ["Idgrod Ravencrone", "Idgrod the Younger"], [], Problem.SEVERAL),
    ("Jarl Somebody", [BALGRUUF], [], Problem.UNKNOWN), ("Jarl", [ULFRIC, BALGRUUF], [], Problem.UNKNOWN),
])
def test_whom_the_writer_means(world: World, written, in_list, asked_about, expected):
    with_people(world, *in_list)
    found = world.stories.context.people(world.store).find_by_name(written, characters(world, *asked_about))
    assert (found.name if isinstance(found, Character) else found) == expected


@pytest.mark.parametrize("written,names,expected", [
    ("Jarl Balgruuf the Greater", [BALGRUUF, ANNA], BALGRUUF), ("Jarl Balgruuf", [BALGRUUF, ANNA], BALGRUUF), ("Balgruuf", [BALGRUUF], BALGRUUF),
    ("Ulfric Stormcloak", [ULFRIC, BALGRUUF], ULFRIC), ("Ulfric", [ULFRIC, BALGRUUF], ULFRIC), ("Caius", [CAIUS, "Caius"], "Caius"),
    ("Captain Tiffany Battle-Born", ["Tiffany"], "Tiffany"), ("Jarl Idgrod", ["Idgrod Ravencrone", "Idgrod the Younger"], None),
    ("Jarl Somebody", [BALGRUUF], None), ("", [BALGRUUF], None), (None, [BALGRUUF], None)])
def test_whom_the_judge_means(written, names, expected):
    assert name_reader(names)(written) == expected


def test_a_new_story_saves_the_name_from_the_list(world: World):
    with_people(world, BALGRUUF)
    world.writer.answer_next(rename_others("stories", "Jarl Balgruuf"))
    world.judge.answer_next(judge_writes(BALGRUUF, "Jarl Balgruuf the Greater"))
    assert not world.start(ANNA).has_failed and world.requests == 2 # No answer was refused
    assert [other.person.name for other in world.story.others] == [BALGRUUF]
    assert world.steps_in_memory(BALGRUUF) == [1]


def test_a_jarl_who_cannot_take_part_is_still_refused(world: World):
    with_people(world, BALGRUUF)
    world.config.world_stories_leave_out = BALGRUUF
    world.writer.answer_next(rename_others("stories", "Jarl Balgruuf"))
    assert not world.start(ANNA).has_failed
    assert len(world.writer.prompts) == 2 and f"{BALGRUUF} takes part, but they cannot take part. Use somebody else." in world.writer.prompts[1]
    assert BALGRUUF not in [other.person.name for other in world.story.others]
