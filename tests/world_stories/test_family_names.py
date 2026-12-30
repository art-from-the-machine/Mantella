"""A language model adds a family name to somebody who has only one name in the character list: "Tiffany Battle-Born" for Tiffany"""
import pytest

from src.world_stories.story import has_added_family_name
from src.world_stories.story_checker import name_reader, read_names_with_reasons
from src.world_stories.story_people import Character, Problem
from src.world_stories.story_waiting import read_waiting
from tests.world_events.event_world import EventWorld
from tests.world_stories.story_world import World

ANNA, TIFFANY, WITH_FAMILY = "Anna Longhair", "Tiffany", "Tiffany Battle-Born"
OTHER_FAMILY = "Tiffany Gray-Mane"


@pytest.fixture
def events(tmp_path, default_config) -> EventWorld:
    return EventWorld(str(tmp_path), default_config)


def characters(world: World, *names: str) -> list[Character]:
    people = world.stories.context.people(world.store)
    return [character for character in map(people.find, map(world.person, names)) if character]


def with_people(world: World, *names: str) -> World:
    """No story begins by itself, and everybody with the tag is suggested for one about Anna"""
    world.config.world_stories_at_once = world.config.world_stories_additional = world.config.world_events_at_once = world.config.world_events_additional = 0
    world.config.world_stories_people_new = world.config.world_events_people = 10
    for name in names:
        world.game.add(name, "whiterun,bannered_mare")
    world.day(10)
    return world


# --- The rule ---

@pytest.mark.parametrize("written,name,is_meant", [
    ("Tiffany Battle-Born", "Tiffany", True), ("tiffany Battle-Born", "Tiffany", True), ("  Tiffany   Battle-Born ", "Tiffany", True), ("Tiffany Of Whiterun", "Tiffany", True),
    ("Tiffany and Cole", "Tiffany", False), ("Tiffany the singer", "Tiffany", False), ("Tiffany", "Tiffany", False), ("Tiffany's Mother", "Tiffany", False),
    ("Tiffany-Anne Battle-Born", "Tiffany", False), ("Tiffany Battle-Born", "Tiffany Gray-Mane", False), ("Old Tiffany", "Tiffany", False),
    ("J’zargo Of Winterhold", "J'zargo", True), ("", "Tiffany", False), (None, "Tiffany", False), ("Tiffany (Battle-Born)", "Tiffany", False)])
def test_an_added_family_name(written, name, is_meant):
    assert has_added_family_name(written, name) == is_meant


# --- The people in the writer's answer ---

@pytest.mark.parametrize("in_list,asked_about,expected", [
    ([TIFFANY], [TIFFANY], TIFFANY),
    ([TIFFANY, WITH_FAMILY], [TIFFANY], WITH_FAMILY), # The exact name comes first, also if the bio was not sent
    ([TIFFANY, WITH_FAMILY], [TIFFANY, WITH_FAMILY], WITH_FAMILY),
    ([OTHER_FAMILY], [OTHER_FAMILY], Problem.UNKNOWN), # Somebody else could be meant
    ([TIFFANY, OTHER_FAMILY], [TIFFANY, OTHER_FAMILY], TIFFANY),
    ([TIFFANY], [], Problem.UNKNOWN), # Their bio was not in the request
])
def test_whom_the_writer_means(world: World, in_list, asked_about, expected):
    with_people(world, *in_list)
    found = world.stories.context.people(world.store).find_by_name(WITH_FAMILY, characters(world, *asked_about))
    assert (found.name if isinstance(found, Character) else found) == expected


def test_two_people_with_the_same_only_name(world: World):
    with_people(world, TIFFANY, TIFFANY)
    people = world.stories.context.people(world.store)
    both = [character for character in people.characters if character.name == TIFFANY]
    assert len(both) == 2 and people.find_by_name(WITH_FAMILY, both) == Problem.SEVERAL


# --- The names in the judge's answers ---

@pytest.mark.parametrize("names,expected", [([TIFFANY, ANNA], TIFFANY), ([TIFFANY, WITH_FAMILY], WITH_FAMILY), ([OTHER_FAMILY], None), ([TIFFANY, TIFFANY], None), ([ANNA], None)])
def test_whom_the_judge_means(names, expected):
    assert name_reader(names)(WITH_FAMILY) == expected
    assert read_names_with_reasons([{"name": WITH_FAMILY, "reason": "Why"}], names) == ({expected: "Why"} if expected else {})
    answer, problems = read_waiting({"waits_for_player": [{"name": WITH_FAMILY, "reason": "Why"}]}, names, "Dova")
    assert ({name: entry.reason for name, entry in answer.items()} == {expected: "Why"} and not problems) if answer and expected else (expected is None and problems)


@pytest.mark.parametrize("written", ["Tiffany and Cole", "Tiffany the singer"])
def test_what_is_no_family_name(written):
    assert name_reader([TIFFANY])(written) is None


# --- From the answer to the memories ---

def rename_others(list_name: str, name: str):
    """In every version, this person is the only other one"""
    def change(data):
        for version in data[list_name]:
            version["others"] = [{"name": name, "wants": "a wish", "part_in_story": "a part"}]
    return change


def judge_writes(old: str, new: str, **more):
    """The judge calls somebody by another name in the memories, and adds more fields"""
    def change(data):
        for entry in data["memories"]:
            entry["name"] = new if entry["name"] == old else entry["name"]
        data.update(more)
    return change


FIX = {"fixed_version": {"others": [{"name": WITH_FAMILY, "wants": "a better wish"}]}}


def test_a_new_story_saves_the_name_from_the_list(world: World):
    with_people(world, TIFFANY)
    world.writer.answer_next(rename_others("stories", WITH_FAMILY))
    world.judge.answer_next(judge_writes(TIFFANY, WITH_FAMILY, **FIX, wants_to_talk_to_player=[{"name": WITH_FAMILY, "reason": "Why"}]))
    assert not world.start(ANNA).has_failed and world.requests == 2 # No answer was refused
    assert [(other.person.name, other.wants) for other in world.story.others] == [(TIFFANY, "a better wish")]
    assert [wants.person.name for wants in world.story.steps[0].wants_to_talk] == [TIFFANY]
    assert world.steps_in_memory(TIFFANY) == [1] and "Battle-Born" not in str(world.story.to_dict())


def test_an_event_saves_the_name_from_the_list(events: EventWorld):
    with_people(events, TIFFANY)
    events.writer.answer_next(rename_others("events", WITH_FAMILY))
    events.judge.answer_next(judge_writes(TIFFANY, WITH_FAMILY, **FIX))
    assert not events.start(ANNA).has_failed and events.requests == 2
    assert [(other.person.name, other.wants) for other in events.event.others] == [(TIFFANY, "a better wish")]
    assert events.events_in_memory(TIFFANY) == [1] and "Battle-Born" not in str(events.event.to_dict())


def test_the_next_step(world: World):
    with_people(world, TIFFANY)
    world.writer.answer_next(rename_others("stories", TIFFANY))
    world.start(ANNA)

    def with_family(data):
        for version in data["versions"]:
            version["people"] = [ANNA, WITH_FAMILY]
    world.writer.answer_next(with_family)
    world.judge.answer_next(judge_writes(TIFFANY, WITH_FAMILY, fixed_version={"people": [WITH_FAMILY, "Anna"], "what_happens": "This is fixed."}))
    world.day(11)
    assert world.requests == 4 and world.story.steps[1].what_happens == "This is fixed."
    assert world.steps_in_memory(TIFFANY) == [1, 2]


def test_the_main_person(world: World):
    """Among the others, in the memories, and in the people of a step"""
    with_people(world, TIFFANY)

    def also_main(data):
        for version in data["stories"]:
            version["others"].append({"name": WITH_FAMILY, "wants": "", "part_in_story": ""})
    world.writer.answer_next(also_main)
    world.judge.answer_next(judge_writes(TIFFANY, WITH_FAMILY))
    assert not world.start(TIFFANY).has_failed and world.requests == 2
    assert world.story.main.name == TIFFANY and TIFFANY not in [other.person.name for other in world.story.others]
    assert world.steps_in_memory(TIFFANY) == [1]


@pytest.mark.parametrize("name", ["Tiffany and Cole", "Tiffany the singer", "Leif Of Riften"])
def test_nobody_is_meant(world: World, name):
    with_people(world, TIFFANY)
    world.writer.answer_next(rename_others("stories", name))
    world.start(ANNA)
    assert f"{name} takes part, but nobody with this name exists" in world.writer.prompts[-1] and len(world.writer.prompts) == 2


# --- A first name in the corrections of the judge ---

def test_the_judge_shortens_a_name_in_its_corrections(world: World):
    with_people(world)
    world.judge.answer_next(lambda data: data.update(fixed_version={"others": [{"name": entry["name"].split(" ")[0], "wants": "a better wish"} for entry in data["memories"][1:]]}))
    assert not world.start(ANNA).has_failed and world.requests == 2
    assert world.story.others and all(other.wants == "a better wish" and " " in other.person.name for other in world.story.others)


@pytest.mark.parametrize("others", [[], [{"name": "Kari"}], [{"wants": "a wish"}], ["Bjorn"]])
def test_other_people_in_the_corrections_are_still_refused(world: World, others):
    with_people(world)
    world.judge.answer_next(lambda data: data.update(fixed_version={"others": others}))
    world.start(ANNA)
    assert "The others must stay the same people in fixed_version." in world.judge.prompts[-1]
