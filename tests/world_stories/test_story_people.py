"""Who can be in a story, and the raffle that draws them"""
import csv
import os
import random
from collections import Counter

import pytest

from src.world_stories.editable_list import ChangeRefused
from src.world_stories.story import PersonRef
from src.world_stories.story_people import Problem, bio_says_under_eighteen, is_crowd_name
from tests.world_stories.story_world import SHIPPED_LISTS, WHITERUN, WORLD_ID, World

ANNA = "Anna Longhair"


def people_of(world: World):
    return world.stories.context.people(world.store)


def problem(world: World, name: str) -> Problem | None:
    people = people_of(world)
    character = people.find(world.person(name))
    return people.problem_with(character) if character else Problem.NO_BIO


def tell(world: World, name: str, **state) -> None:
    """The game says how somebody is"""
    world.is_like(name, **state)
    world.stories.on_answers(WORLD_ID, world.today, [world.answer(world.person(name))])


@pytest.fixture
def quiet(world: World) -> World:
    """It is Day 10, and no story begins by itself"""
    world.config.world_stories_at_once = 0
    world.day(10)
    return world


# --- Who can be in a story ---

def test_what_the_game_says_about_somebody(quiet: World):
    assert problem(quiet, ANNA) is None
    for state, expected in (({"dead": True}, Problem.DEAD), ({"dead": False, "follower": True}, Problem.FOLLOWER), ({"follower": False, "exists": False}, Problem.NOT_IN_GAME),
                            ({"exists": True, "child": True}, Problem.UNDER_EIGHTEEN), ({"child": False, "hidden": True}, Problem.HIDDEN), ({"hidden": False}, None)):
        tell(quiet, ANNA, **state)
        assert problem(quiet, ANNA) == expected, state


@pytest.mark.parametrize("values", [{"voice_model": "FemaleChild"}, {"advanced_voice_model": "MaleChild"}, {"skyrim_voice_folder": "femalechild"}, {"race": "NordRaceChild"}])
def test_a_child_by_its_voice_or_race(quiet: World, values):
    quiet.game.add("Tim Young", **values)
    assert problem(quiet, "Tim Young") == Problem.UNDER_EIGHTEEN
    assert "is under eighteen" in quiet.start("Tim Young").message


def test_the_fixed_list_and_the_bio_of_the_player(quiet: World):
    with open(os.path.join(SHIPPED_LISTS, "under_eighteen.csv"), encoding="utf-8") as f:
        row = next(row for row in csv.DictReader(f) if row["base_id"])
    quiet.game.add(row["name"], base_id=row["base_id"])
    quiet.game.add("Rita Bold", bio="Rita is sixteen years old.")
    quiet.game.add("Sven Bold", bio="Sven has a sixteen years old daughter.")
    quiet.game.with_bio_from_player = {"Rita Bold", "Sven Bold"}
    assert problem(quiet, row["name"]) == Problem.UNDER_EIGHTEEN
    assert problem(quiet, "Rita Bold") == Problem.UNDER_EIGHTEEN
    assert problem(quiet, "Sven Bold") is None


@pytest.mark.parametrize("bio,expected", [("She is a teenager.", True), ("A 15-year-old girl.", True), ("Age: 17", True), ("aged 16, he works", True), ("He is 18 years old.", False),
                                          ("When she was a teenager, she left.", False), ("She is a teenage girl.", True), ("Their teenage son works here.", False), ("Aged 45", False), ("He has lived here for ten years.", False)])
def test_bios_that_say_somebody_is_under_eighteen(bio, expected):
    assert bio_says_under_eighteen(bio) == expected


@pytest.mark.parametrize("name,expected", [("Whiterun Guard", True), ("Bandit Reaver Mage", True), ("Stormcloak Soldier", True), ("Jarl Ulfric Stormcloak", False),
                                           ("Laelette the Vampire", False), ("Njordunn the Fox, Whiterun Guard", False), ("Ysolda", False), ("", True), ("123", True)])
def test_crowds(name, expected):
    assert is_crowd_name(name) == expected


def test_who_is_never_drawn(quiet: World):
    quiet.game.add("Whiterun Guard")
    quiet.game.add("Old Dog", species="dog")
    quiet.game.add("Pia Blank", bio="You are a female Nord Pia Blank.")
    quiet.game.add("Quinn Empty", bio="")
    quiet.game.add("Rolf Mod", author="Somebody") # From a mod, and the game was never asked
    names = {character.name for character in people_of(quiet).who_can(people_of(quiet).of_hold("whiterun_hold"))}
    assert names == {name for name, _ in WHITERUN}


def test_people_from_mods_need_an_answer_of_the_game(quiet: World):
    quiet.game.add("Rolf Mod", author="Somebody")
    assert problem(quiet, "Rolf Mod") == Problem.NOT_IN_GAME
    tell(quiet, "Rolf Mod")
    assert problem(quiet, "Rolf Mod") is None
    quiet.game.add("Sara Own", author="")
    quiet.game.with_bio_from_player.add("Sara Own")
    assert problem(quiet, "Sara Own") is None # The player wrote their bio, so they know them


def test_people_who_are_hidden_at_the_beginning(quiet: World):
    with open(os.path.join(SHIPPED_LISTS, "hidden_at_start.csv"), encoding="utf-8") as f:
        row = next(csv.DictReader(f))
    name = row["name"]
    quiet.game.add(name, base_id=row["base_id"])
    assert problem(quiet, name) == Problem.HIDDEN
    tell(quiet, name) # The game only knows that they exist, as they are far away
    assert problem(quiet, name) == Problem.HIDDEN
    tell(quiet, name, hidden=False)
    assert problem(quiet, name) is None
    tell(quiet, name, hidden=None)
    assert problem(quiet, name) is None # They have appeared once


def test_two_people_with_the_same_identifier(quiet: World):
    quiet.game.add("Rolf Twin", base_id="00A001") # The same as Anna
    tell(quiet, "Rolf Twin", dead=True)
    assert problem(quiet, "Rolf Twin") == Problem.DEAD and problem(quiet, ANNA) is None


def test_two_people_with_the_same_name(quiet: World):
    quiet.game.add(ANNA, base_id="00C001", ref_id="", tags="riften")
    people = people_of(quiet)
    assert people.find_by_name(ANNA, []) == Problem.SEVERAL
    second = people.find(PersonRef.of(ANNA, "00C001"))
    assert second and people.problem_with(second) == Problem.SEVERAL # Their memories could end up with the other one
    assert people.problem_with(people.find(PersonRef.of(ANNA, "00A001"))) is None


def test_names_the_language_model_shortens(quiet: World):
    people = people_of(quiet)
    anna, bjorn = people.find(quiet.person(ANNA)), people.find(quiet.person("Bjorn Oakhand"))
    assert people.find_by_name("anna", [anna, bjorn]) is anna
    assert people.find_by_name("Anna", []) == Problem.UNKNOWN # Only among the people whose bios were sent
    assert people.find_by_name("  ANNA   longhair ", []) is anna
    quiet.game.add("Anna Short")
    people = people_of(quiet)
    both = [people.find(quiet.person(name)) for name in (ANNA, "Anna Short")]
    assert people.find_by_name("Anna", both) == Problem.SEVERAL


def test_people_the_story_mentions_are_offered(world: World):
    world.config.world_stories_people_step = 0
    world.config.world_stories_people_new = 1
    world.judge.answer_next(lambda data: data.update(fixed_version={"obstacle": "Jorunn's dog and Dagny Bluecloak are in the way, and so is Kari Hook. Ivar is not a person here: Ivarstead."}))
    world.with_story(steps=1)
    in_story = {person.name for person in world.story.people()}
    world.day(11)
    from tests.world_stories.story_world import names_in
    offered = names_in(world.writer.prompts[-1], "## Other People that might get involved")
    assert set(offered) == {"Jorunn Vale", "Dagny Bluecloak", "Kari Hook"} - in_story | ({"Ivar Reed"} - in_story) # "Ivar" is a first name only one person has


def test_an_answer_that_is_newer_counts(quiet: World):
    tell(quiet, ANNA, dead=True)
    quiet.day(9)
    assert problem(quiet, ANNA) is None # Alive again in the older save


def test_the_names_the_game_uses(quiet: World):
    """A game that isn't in English"""
    tell(quiet, ANNA, game_name="Anna Langhaar", game_ref_id="0ABCDE")
    assert not quiet.start(ANNA).has_failed
    assert any("Anna Langhaar_summary_1.txt" == file for file in quiet.all_memories())
    folder = os.path.join(quiet.game.conversation_folder_path, WORLD_ID)
    assert "Anna Langhaar - 0ABCDE" in os.listdir(folder)


@pytest.mark.parametrize("text,expected", [
    ("Dagny Bluecloak lied.", ["Dagny Bluecloak"]),
    ("Dagny's lie, and nobody else’s.", ["Dagny Bluecloak"]),
    ("Nobody saw Bertilson or the bluecloak.", []), # Only part of a name
    ("dagny is no name here", []),
    ("Bertil came home.", ["Bertil Snow"]),
    ("Olga came home.", []), # Two people in this hold have this first name
    ("Olga Reed came home.", ["Olga Reed"]),
    ("Bo came home.", []), # Too short, it could be a word
    ("Bo Hill came home.", ["Bo Hill"]),
    ("Kari came home.", []), # Lives in another hold
    ("Kari Hook came home.", ["Kari Hook"]),
    ("Anna Longhair came home.", []), # Is in the story already
    ("Anna came home.", []), # Means the one in the story
    ("Anna Frost came home.", ["Anna Frost"]),
    ("Mjoll came home.", []), # Means the one in the story, who is from another hold
    ("Leif came home.", []), # The same, though it is somebody's whole name
    ("O’Dell spoke of Dagny and of Bertil Snow.", ["Dagny Bluecloak", "Bertil Snow", "O’Dell"]),
    ("Jon Twin came home.", []), # Two people have this name, and nobody knows which one is meant
])
def test_who_is_mentioned_in_a_story(quiet: World, text, expected):
    for name in ("Bertil Snow", "Olga Reed", "Olga Ash", "Bo Hill", "Anna Frost", "O’Dell", "Jon Twin", "Jon Twin", "Mjoll Ash", "Leif"):
        quiet.game.add(name)
    found = people_of(quiet).mentioned_in([text], "whiterun_hold", [quiet.person(name) for name in (ANNA, "Mjoll Rook", "Leif Barrel")])
    assert sorted(character.name for character in found) == sorted(expected)


# --- The raffle ---

def test_somebody_who_cannot_is_replaced_by_the_next_one(world: World):
    for name in (name for name, _ in WHITERUN[1:]):
        world.is_like(name, dead=True)
    world.is_like("Hilde Marsh", dead=False)
    world.day(10)
    assert {person.name for person in world.story.people()} == {ANNA, "Hilde Marsh"}


def test_if_nobody_can_nothing_is_sent(world: World):
    for name, _ in WHITERUN:
        world.is_like(name, follower=True)
    world.day(10)
    assert world.requests == 0 and "nobody who was drawn in Whiterun Hold can be in a new story today" in world.message


def test_the_others_share_a_tag_of_the_hold(quiet: World):
    for name, tag in ((ANNA, "bannered_mare"), ("Dagny Bluecloak", "dragonsreach"), ("Freya Stone", "the_companions")):
        people = people_of(quiet)
        seen = set()
        for seed in range(30):
            tag_drawn, others = people.draw_others(people.find(quiet.person(name)), "whiterun_hold", random.Random(seed))
            seen.add(tag_drawn)
            assert all(tag_drawn in other.tags for other in others)
            assert name not in {other.name for other in others}
        assert seen == {"whiterun", tag}


def test_a_tag_nobody_else_has_is_skipped_and_without_a_tag_the_whole_hold_counts(quiet: World):
    quiet.game.set(ANNA, "tags", "riverwood")
    people = people_of(quiet)
    tag, others = people.draw_others(people.find(quiet.person(ANNA)), "whiterun_hold", random.Random(1))
    assert tag == "" and len(others) == len(WHITERUN) - 1


def test_a_quest_tag_is_never_picked_for_the_others(quiet: World):
    for name, _ in WHITERUN:
        quiet.game.set(name, "tags", "whiterun_hold,main_quest")
    people = people_of(quiet)
    assert {people.draw_others(people.find(quiet.person(ANNA)), "whiterun_hold", random.Random(seed))[0] for seed in range(20)} == {""}


def test_who_was_in_a_story_has_three_tickets_for_sixty_days(world: World):
    world.config.world_stories_most_steps = 2
    story = world.with_story(steps=2)
    other = story.others[0].person.name
    for day, expected in ((12, 3), (71, 3), (72, 1)):
        world.day(day)
        people = people_of(world)
        assert people.tickets(people.find(world.person(other))) == expected
        assert people.tickets(people.find(world.person("Kari Hook"))) == 1


def test_three_tickets_mean_three_times_as_likely(quiet: World):
    people = people_of(quiet)
    chosen = people.of_hold("whiterun_hold")[:3]
    people.tickets = lambda character: 3 if character.name == ANNA else 1
    rng = random.Random(5)
    first = Counter(people.raffle(chosen, rng)[0].name for _ in range(5000))
    assert 0.55 < first[ANNA] / 5000 < 0.65


def test_a_main_person_rests_for_thirty_days(world: World):
    world.config.world_stories_most_steps = 2
    world.with_story(steps=2)
    for day, is_drawn in ((12, False), (40, False), (41, True)):
        world.day(day)
        people = people_of(world)
        mains = {character.name for character in people.draw_mains(people.of_hold("whiterun_hold"), random.Random(1))}
        assert (ANNA in mains) == is_drawn, day
    people = people_of(world)
    assert [c.name for c in people.draw_mains([people.find(world.person(ANNA))], random.Random(1))] == [ANNA]


def test_if_everybody_rests_the_one_from_the_longest_time_ago_comes_first(world: World):
    world.config.world_stories_most_steps = 2
    world.with_story(steps=2)
    world.day(15)
    world.start("Hilde Marsh")
    world.day(16)
    assert all(story.is_over() for story in world.all)
    people = people_of(world)
    both = [people.find(world.person(name)) for name in ("Hilde Marsh", ANNA)]
    assert [character.name for character in people.draw_mains(both, random.Random(1))] == [ANNA, "Hilde Marsh"]


def test_people_to_prefer_and_to_leave_out(world: World):
    world.config.world_stories_want = "Hilde Marsh, Nobody Known"
    world.config.world_stories_leave_out = "\n".join(name for name, _ in WHITERUN[:4])
    world.day(10)
    assert world.story.main.name == "Hilde Marsh"
    assert not {person.name for person in world.story.people()} & {name for name, _ in WHITERUN[:4]}


def test_a_main_person_who_was_put_on_the_list_ends_the_story(world: World):
    world.with_story(steps=1)
    world.config.world_stories_leave_out = ANNA
    world.day(11)
    assert world.story.is_over() and "is not part of stories any more" in world.message


def test_whoever_the_game_does_not_have_is_not_asked_about_every_day(world: World):
    world.is_like(ANNA, exists=False)
    for day in range(10, 25):
        world.day(day)
    asked = Counter(world.asked)
    assert asked[ANNA] <= 2


# --- Holds ---

def test_every_tag_in_the_list_exists_and_belongs_to_one_hold():
    """In its own tag file, or it is the tag of somebody"""
    with open(os.path.join(SHIPPED_LISTS, "hold_tags.csv"), encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    tags = [row["tag"] for row in rows]
    assert len(tags) == len(set(tags))
    folder = os.path.join(SHIPPED_LISTS, "..", "bio_templates")
    known = set()
    for file in os.listdir(folder):
        if file.endswith(".csv"):
            with open(os.path.join(folder, file), encoding="utf-8-sig", errors="replace") as f:
                known |= {(row.get("tag_name") or row.get("tag") or "").strip() for row in csv.DictReader(f)}
    assert not {tag for tag in tags if tag not in known}


def test_tags_the_player_added_to_a_hold(quiet: World):
    quiet.game.add("Olga Nowhere", tags="my_village")
    quiet.game.add("Pelle Nowhere", tags="my_village")
    quiet.game.with_bio_from_player = {"Olga Nowhere", "Pelle Nowhere"}
    people = people_of(quiet)
    assert {character.name for character in people.without_home_tag()} == {"Olga Nowhere", "Pelle Nowhere"}
    people.hold_tags.save_own({"the_rift": "my_village, riverwood"})
    people = people_of(quiet)
    assert people.find(quiet.person("Olga Nowhere")).holds == ("the_rift",) and not people.without_home_tag()
    assert people.draw_others(people.find(quiet.person("Olga Nowhere")), "the_rift", random.Random(1))[0] == "my_village"
    assert people.hold_tags.holds_of(["riverwood"]) == ("the_rift",) # The player's choice counts
    assert "riverwood" not in people.hold_tags.tags_of("whiterun_hold")


def test_a_tag_in_two_holds_is_refused(quiet: World):
    with pytest.raises(ChangeRefused, match="It can only belong to one of them"):
        people_of(quiet).hold_tags.save_own({"the_rift": "my_village", "the_reach": "my_village"})


def test_the_characters_are_read_again_after_a_reload(quiet: World):
    quiet.game.add("Olga New")
    quiet.changed_characters()
    assert not quiet.start("Olga New").has_failed


def test_the_real_character_list(skyrim, world: World):
    """The list that comes with Mantella: enough people in every hold, and nobody who must not be there"""
    from src.world_stories.story_people import HOLD_NAMES, StoryFacts, StoryPeople
    from src.world_stories.story_tables import StoryTables
    people = StoryPeople(skyrim, StoryTables(world.folders), StoryFacts(1, {}, []))
    can = people.who_can(people.characters)
    names = {character.name for character in can}
    assert {"Ysolda", "Hulda"} <= names
    assert not {"Braith", "Lars Battle-Born", "Whiterun Guard", "Alduin"} & names
    for hold in HOLD_NAMES:
        assert len([character for character in can if hold in character.holds]) >= 10, hold
