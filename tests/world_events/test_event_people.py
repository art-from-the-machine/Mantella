"""Who can be in an event: once a day, not again as the main person for 30 days, never a child, and nobody who can't be there"""
import os
import random

import pytest

from src.world_stories.story_people import Problem
from tests.world_events.event_world import ANNA, BJORN, CARLA, KARI, LEIF, RIFTEN_NAMES, WHITERUN_NAMES, WORLD_ID, EventWorld, names_in, names_of


def people_of(world: EventWorld, day: int | None = None):
    with world.store.reading() as record:
        return world.world_events.context.people_for(record, world.store, day=day)


def problem(world: EventWorld, name: str, day: int | None = None) -> Problem | None:
    people = people_of(world, day)
    return people.problem_with(people.find(world.person(name)))


def mains(world: EventWorld) -> set[str]:
    people = people_of(world)
    return {character.name for character in people.draw_mains(people.of_hold("whiterun_hold"), random.Random(1))}


def test_nobody_is_in_two_events_on_the_same_day(world: EventWorld):
    event = world.with_event()
    for name in names_of(event):
        assert problem(world, name) == Problem.IN_AN_EVENT
        assert f"{name} is already in an event on this day: {event.title}." == world.start(name).message
    world.day(11)
    for name in names_of(event):
        assert problem(world, name) is None and problem(world, name, day=10) == Problem.IN_AN_EVENT


def test_somebody_can_be_in_an_event_every_day(world: EventWorld):
    world.with_events(*[(day, ANNA) for day in range(10, 15)])
    assert world.events_in_memory(ANNA) == [1, 2, 3, 4, 5]


def test_a_main_person_rests_for_thirty_days(world: EventWorld):
    world.with_event()
    for day, is_drawn in ((11, False), (39, False), (40, True)):
        world.day(day)
        assert (ANNA in mains(world)) == is_drawn, day


def test_somebody_who_was_not_the_main_person_does_not_rest(world: EventWorld):
    event = world.with_event()
    world.day(11)
    assert {other.person.name for other in event.others} <= mains(world)


def test_if_everybody_rests_the_one_from_the_longest_time_ago_comes_first(world: EventWorld):
    world.with_events((10, "Hilde Marsh"), (11, ANNA), (12, "Ivar Reed"))
    world.day(13)
    people = people_of(world)
    three = [people.find(world.person(name)) for name in ("Ivar Reed", ANNA, "Hilde Marsh")]
    assert [character.name for character in people.draw_mains(three, random.Random(1))] == ["Hilde Marsh", ANNA, "Ivar Reed"]


def test_events_go_on_where_only_a_few_people_live(world: EventWorld):
    """After four events, everybody has been the main person in the last thirty days"""
    world.config.world_events_additional = 0
    for day in range(10, 30):
        world.day(day, "the_rift")
    events = world.all
    assert [event.day for event in events] == list(range(10, 30)) and {event.main.name for event in events[:4]} == RIFTEN_NAMES
    assert all(event.main.name != later.main.name for event, later in zip(events, events[1:]))


def test_nobody_gets_more_tickets_because_of_an_event(world: EventWorld):
    """Unlike in World Stories, where people who were in a story are more likely to be in the next one"""
    event = world.with_event()
    world.day(11)
    people = people_of(world)
    assert {people.tickets(people.find(world.person(name))) for name in names_of(event) | {KARI}} == {1}


def test_people_to_prefer_and_to_leave_out(world: EventWorld):
    world.config.world_events_want = "Hilde Marsh, Nobody Known"
    left_out = {ANNA, BJORN, CARLA, "Dagny Bluecloak"}
    world.config.world_events_leave_out = "\n".join(left_out)
    world.day(10)
    assert world.event.main.name == "Hilde Marsh" and not names_of(world.event) & left_out
    message = world.start(ANNA).message
    assert message == f"{ANNA} is on the list People to Leave Out of Events."


def test_somebody_on_the_list_is_left_out_of_an_answer_too(world: EventWorld):
    world.config.world_events_leave_out = KARI

    def with_kari(data):
        for event in data["events"][:2]:
            event["others"].append({"name": KARI, "wants": "a", "part_in_story": "b"})
    world.writer.answer_next(with_kari)
    assert KARI not in names_of(world.with_event()) and "### Version 2" not in world.judge.prompts[0]


@pytest.mark.parametrize("values", [{"voice_model": "MaleChild"}, {"race": "NordRaceChild"}, {"bio": "Tim Young is a 10-year-old boy."}])
def test_a_child_is_never_in_an_event(world: EventWorld, values):
    world.game.add("Tim Young", tags="whiterun,bannered_mare", **values)
    world.game.with_bio_from_player = {"Tim Young"}
    world.config.world_events_want = "Tim Young"
    world.config.world_events_additional = 0
    for day in range(10, 20):
        world.day(day)
    assert len(world.all) == 10 and not any("Tim Young" in names_of(event) for event in world.all)
    assert not any("This is the bio of Tim Young." in prompt or "### Tim Young" in prompt for prompt in world.writer.prompts + world.judge.prompts)
    assert "is under eighteen" in world.start("Tim Young").message


@pytest.mark.parametrize("state", [{"dead": True}, {"follower": True}, {"exists": False}, {"hidden": True}, {"child": True}])
def test_somebody_who_cannot_is_replaced_by_the_next_one(world: EventWorld, state):
    for name in WHITERUN_NAMES - {ANNA, "Hilde Marsh"}:
        world.is_like(name, **state)
    world.day(10)
    assert names_of(world.event) == {ANNA, "Hilde Marsh"}


def test_if_nobody_can_nothing_is_sent(world: EventWorld):
    for name in WHITERUN_NAMES:
        world.is_like(name, follower=True)
    world.day(10)
    assert world.requests == 0 and "nobody who was drawn in Whiterun Hold can be in a new event today" in world.message


def test_the_others_share_a_tag_with_the_main_person(world: EventWorld):
    world.config.world_events_additional = 0
    tags = world.game.character_df.set_index("name")["tags"]
    for day in range(10, 25):
        world.day(day)
    for event in world.all:
        assert event.tag and all(event.tag in tags[person.name].split(",") for person in [event.main, *event.suggested])


def test_somebody_who_is_far_away_and_unknown_stays_out(world: EventWorld):
    """People from other mods need an answer of the game"""
    world.game.add("Olga Modded", author="Somebody")
    world.only_buttons()
    world.day(10)
    assert "is not in your game" in world.start("Olga Modded").message
    world.world_events.on_answers(WORLD_ID, 10, [world.answer(world.person("Olga Modded"))])
    assert not world.start("Olga Modded").has_failed


def test_the_characters_are_read_again_after_a_reload(world: EventWorld):
    world.only_buttons()
    world.day(10)
    world.game.add("Olga New")
    world.changed_characters()
    assert not world.start("Olga New").has_failed


# --- People whom the game calls by another name ---

IN_GAME = "Anna Langhaar"


def test_the_entries_are_in_the_file_of_the_name_in_the_game(world: EventWorld):
    world.is_like(ANNA, game_name=IN_GAME, game_ref_id="0ABCDE")
    world.only_buttons()
    world.day(10)
    world.world_events.on_answers(WORLD_ID, 10, [world.answer(world.person(ANNA))])
    world.start(ANNA)
    assert world.entries_in_files()[IN_GAME] == [1] and ANNA not in world.entries_in_files()
    assert f"{IN_GAME} - 0ABCDE" in os.listdir(os.path.join(world.game.conversation_folder_path, WORLD_ID))


@pytest.mark.parametrize("is_restarted", [False, True])
def test_an_older_save_takes_the_entries_out_of_the_right_file(world: EventWorld, is_restarted):
    world.with_event(day=10)
    world.is_like(ANNA, game_name=IN_GAME)
    world.with_event(day=11)
    world.world_events.on_answers(WORLD_ID, 11, [world.answer(world.person(ANNA))])
    world.day(11)
    assert world.entries_in_files()[IN_GAME] == [1, 2] and ANNA not in world.entries_in_files() # The first one has moved
    if is_restarted:
        world.start_again()
    world.day(10)
    assert world.entries_in_files()[IN_GAME] == [1]
    world.day(11)
    assert world.entries_in_files()[IN_GAME] == [1, 2] and ANNA not in world.entries_in_files()
    world.delete(1)
    world.delete(2)
    assert not world.entries_in_files()


def test_the_entries_move_before_a_conversation_reads_the_memories(world: EventWorld):
    world.with_event()
    world.is_like(ANNA, game_name=IN_GAME)
    world.talk_to(ANNA)
    assert world.entries_in_files()[IN_GAME] == [1] and ANNA not in world.entries_in_files()


def test_a_name_with_both_people_of_a_tag(world: EventWorld):
    """Only two people have this tag, so each event has the same two"""
    world.only_buttons()
    world.day(10)
    world.start(tag="ragged_flagon")
    assert names_of(world.event) == {KARI, LEIF}
    assert names_in(world.writer.prompts[-1], "## Other People that might get involved") == [({KARI, LEIF} - {world.event.main.name}).pop()]
