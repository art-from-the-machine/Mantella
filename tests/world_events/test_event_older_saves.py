"""What an older save does to events and to people's memories: later events wait for their day, come back without a request, or are deleted"""
import json
import logging

import pytest

from src.quest_tags.conditions import CheckList
from src.quest_tags.history import write_json
from src.ui.world_events_rows import status_text
from src.world_stories.story import WAITING, WRITTEN
from tests.world_events.event_world import ANNA, BJORN, CARLA, KARI, LEIF, WHITERUN_NAMES, WORLD_ID, EventWorld, names_of


def waiting(world: EventWorld) -> dict[int, bool]:
    return {event.number: event.is_waiting for event in world.all}


def in_event_of(world: EventWorld, name: str, day: int) -> str:
    """An event on this day. Returns somebody who is in it besides the main person"""
    return world.with_event(name, day).others[0].person.name


# --- Going back and forward ---

def test_going_back_removes_exactly_the_later_entries_and_no_event(world: EventWorld):
    world.only_buttons()
    world.day(9)
    world.conversation(ANNA, text="An old conversation.")
    world.with_event(day=10)
    early = world.all_memories()
    world.with_events((11, ANNA), (12, KARI), (13, BJORN))
    world.day(10)
    assert world.all_memories() == early and waiting(world) == {1: False, 2: True, 3: True, 4: True}


def test_going_back_and_forward_gives_the_same_memories_without_a_request(world: EventWorld):
    world.with_events((10, ANNA), (11, ANNA), (12, KARI), (13, BJORN))
    late, requests, before = world.all_memories(), world.requests, [event.what_happens for event in world.all]
    world.day(10)
    for day in (11, 12, 13):
        world.day(day)
        assert waiting(world) == {number: number > day - 9 for number in (1, 2, 3, 4)}
    assert world.all_memories() == late and world.requests == requests
    world.day(9)
    assert not world.all_memories()
    world.day(13) # All at once
    assert world.all_memories() == late and world.requests == requests and [event.what_happens for event in world.all] == before


def test_the_log_says_what_has_happened_again(world: EventWorld, caplog):
    caplog.set_level(logging.INFO, logger="mantella.world_events")
    event = world.with_event(day=12)
    world.day(10)
    assert "An older save was loaded, so it is Day 10 again. 1 later event waits until its day comes again" in caplog.text
    world.day(12)
    assert f"World Events: {event.title} has happened again" in caplog.text


def test_an_event_that_waits_keeps_its_place(world: EventWorld):
    """Otherwise, the player would have to pay for a second one on a day that had one already"""
    world.config.world_events_additional = 0
    world.day(10)
    requests = world.requests
    world.day(7)
    world.day(8)
    world.day(9)
    assert world.requests == requests
    world.day(10)
    assert world.requests == requests and waiting(world) == {1: False}
    world.day(11)
    assert [event.day for event in world.all] == [10, 11]


def test_an_event_that_waits_does_not_keep_its_people_from_an_earlier_day(world: EventWorld):
    world.with_event(ANNA, 12)
    world.day(10)
    assert not world.start(ANNA).has_failed
    world.day(12)
    assert sorted(world.events_in_memory(ANNA)) == [1, 2] and waiting(world) == {1: False, 2: False}


def test_somebody_in_an_event_that_waits_is_busy_on_its_day(world: EventWorld):
    """It has to wait for the end of a conversation, but its day has come"""
    other = in_event_of(world, ANNA, 11)
    world.day(10)
    world.talk_to(ANNA)
    world.day(11)
    assert "is already in an event on this day" in world.start(other).message


def test_loading_two_older_saves_one_after_the_other(world: EventWorld):
    world.with_events((10, ANNA), (12, ANNA), (14, ANNA))
    late, requests = world.all_memories(), world.requests
    for day in (13, 11, 10):
        world.day(day)
    assert world.events_in_memory(ANNA) == [1] and all(entry.state == WAITING for entry in world.all[2].memories)
    world.day(14)
    assert world.all_memories() == late and world.requests == requests


def test_going_back_works_while_the_feature_is_off(world: EventWorld):
    world.with_events((10, ANNA), (11, ANNA), (12, ANNA))
    late = world.all_memories()
    world.config.world_events_enabled = False
    world.day(11)
    assert world.events_in_memory(ANNA) == [1, 2]
    world.day(12)
    assert world.all_memories() == late


def test_going_back_after_mantella_was_closed(world: EventWorld):
    world.with_events((10, ANNA), (11, ANNA))
    late, requests = world.all_memories(), world.requests
    world.start_again()
    world.day(10)
    assert world.events_in_memory(ANNA) == [1]
    world.start_again()
    world.day(11)
    assert world.all_memories() == late and world.requests == requests


def test_going_back_is_noticed_at_the_start_of_a_conversation(world: EventWorld):
    world.with_events((10, ANNA), (11, ANNA))
    world.time += 100
    world.talk_to(ANNA, day=10) # The message of the game was lost
    assert world.events_in_memory(ANNA) == [1]


def test_an_older_save_drops_a_check_that_has_not_started(world: EventWorld):
    world.config.world_events_additional = 0
    world.day(10)
    requests = world.requests
    world.answer_questions(world.send_day(11))
    world.answer_questions(world.send_day(10)) # Before anything was written
    world.work()
    assert world.requests == requests and len(world.all) == 1


def test_a_button_whose_answer_comes_after_an_older_save(world: EventWorld):
    world.only_buttons()
    world.day(10)

    def load_save():
        world.judge.while_asking = None
        world.answer_questions(world.send_day(8))
    world.judge.while_asking = load_save
    job = world.start(ANNA)
    assert job.has_failed and not world.all and not world.all_memories()


# --- Texts that were changed ---

def test_a_changed_entry_comes_back_with_the_changed_text(world: EventWorld):
    world.with_events((10, KARI), (11, ANNA))
    with open(world.memory_path(ANNA), encoding="utf-8", newline="") as f:
        text = f.read()
    with open(world.memory_path(ANNA), "w", encoding="utf-8", newline="") as f:
        f.write(text.replace(f"{ANNA} remembers 2.", "The player wrote this."))
    late = world.memories(ANNA)
    world.day(10)
    assert "The player wrote this." not in world.memories(ANNA)
    world.day(11)
    assert world.memories(ANNA) == late


def test_an_entry_the_player_deleted_does_not_come_back(world: EventWorld):
    other = in_event_of(world, ANNA, 11)
    with open(world.memory_path(ANNA), "w", encoding="utf-8") as f:
        f.write("")
    world.day(10)
    world.day(11)
    assert world.events_in_memory(ANNA) == [] and world.events_in_memory(other) == [1]


def test_an_entry_in_shortened_memories_is_not_added_again(world: EventWorld):
    world.with_event(day=11)
    path = world.memory_path(ANNA)
    with open(path.replace("_1.txt", "_2.txt"), "w", encoding="utf-8") as f:
        f.write("Everything in short.\n\n")
    world.day(10)
    world.day(11)
    with open(path.replace("_1.txt", "_2.txt"), encoding="utf-8") as f:
        assert f.read() == "Everything in short.\n\n"


# --- When an event doesn't come back ---

def test_a_conversation_after_going_back_deletes_the_event(world: EventWorld, caplog):
    caplog.set_level(logging.INFO, logger="mantella.world_events")
    first, second = world.with_events((10, ANNA), (12, ANNA))
    world.day(11)
    world.conversation(ANNA)
    world.day(12)
    assert world.numbers == [1] and world.events_in_memory(ANNA) == [1]
    assert f"{second.title} doesn't come back: Somebody from it has had a conversation since the older save was loaded." in caplog.text


@pytest.mark.parametrize("position", [0, 1])
def test_a_conversation_with_one_of_the_others_counts_as_well(world: EventWorld, position):
    event = world.with_event(day=12)
    world.day(11)
    world.conversation(event.others[position].person.name)
    world.day(12)
    assert not world.all and not world.events_in_memory(ANNA)


def test_the_place_of_a_deleted_event_is_free_again(world: EventWorld):
    world.config.world_events_additional = 0
    world.day(10)
    main = world.event.main.name
    world.day(9)
    world.conversation(main)
    world.day(10)
    assert [(event.number, event.day) for event in world.all] == [(2, 10)] and world.requests == 4


def test_a_conversation_with_somebody_else_changes_nothing(world: EventWorld):
    event = world.with_event(day=12)
    world.day(10)
    requests = world.requests
    world.conversation(KARI)
    world.day(12)
    assert world.requests == requests and waiting(world) == {1: False} and KARI not in names_of(event)


def test_a_conversation_before_going_back_does_not_count(world: EventWorld):
    world.with_event(day=12)
    world.conversation(ANNA)
    world.day(10)
    world.day(12)
    assert waiting(world) == {1: False} and world.events_in_memory(ANNA) == [1]


def test_the_entry_of_another_event_is_no_conversation(world: EventWorld):
    """An event on an earlier day with the same person doesn't delete the later one"""
    world.with_event(ANNA, 12)
    world.day(10)
    world.start(ANNA)
    world.day(12)
    assert waiting(world) == {1: False, 2: False}


@pytest.mark.parametrize("state", [{"dead": True}, {"exists": False}, {"follower": True}])
def test_an_event_with_somebody_who_cannot_be_in_it_now(world: EventWorld, state):
    other = in_event_of(world, ANNA, 12)
    world.day(10)
    world.is_like(other, **state)
    world.day(12)
    assert not world.all and not world.all_memories() and world.requests == 2


def test_an_event_with_somebody_who_was_left_out_since(world: EventWorld):
    other = in_event_of(world, ANNA, 12)
    world.day(10)
    world.config.world_events_leave_out = other
    world.day(12)
    assert not world.all


def test_an_event_with_somebody_who_has_no_bio_any_more(world: EventWorld):
    other = in_event_of(world, ANNA, 12)
    world.day(10)
    world.game.character_df = world.game.character_df[world.game.character_df["name"] != other].reset_index(drop=True)
    world.changed_characters()
    world.day(12)
    assert not world.all


def test_an_event_does_not_come_back_with_another_quest_outcome(world: EventWorld):
    world.game.quest_check_list = CheckList({"dragonsreach": {1: "getstage MQ101 = 10", 2: "getstage MQ101 = 20"}})
    world.game.set(ANNA, "tags", "whiterun,bannered_mare,dragonsreach")
    world.quest("dragonsreach", 1)
    world.with_event(day=12)
    world.day(10)
    world.day(12)
    assert waiting(world) == {1: False} # The same as before
    world.day(10)
    world.quest("dragonsreach", 2)
    world.day(12)
    assert not world.all


def test_a_quest_nobody_in_the_event_knows_about_does_not_matter(world: EventWorld):
    world.game.quest_check_list = CheckList({"some_quest": {1: "getstage MQ101 = 10", 2: "getstage MQ101 = 20"}})
    world.quest("some_quest", 1)
    world.with_event(day=12)
    world.day(10)
    world.quest("some_quest", 2)
    world.day(12)
    assert waiting(world) == {1: False}


def test_what_changes_after_an_event_has_happened_does_not_matter(world: EventWorld):
    """Only an older save can take it back"""
    other = in_event_of(world, ANNA, 10)
    world.is_like(other, dead=True)
    world.day(11)
    world.conversation(ANNA)
    world.day(12)
    assert waiting(world) == {1: False} and world.events_in_memory(other) == [1]


# --- Later events that may build on one that is gone ---

def chain(world: EventWorld) -> None:
    """Anna and Kari on Day 11, Kari and Leif on Day 12, Leif and Mjoll on Day 13, and two people from Whiterun on Day 13"""
    def only_with(name):
        def change(data):
            for event in data["events"]:
                event["others"] = [{"name": name, "wants": "a", "part_in_story": "b"}]
        return change
    for day, main, other in ((11, ANNA, KARI), (12, KARI, LEIF), (13, LEIF, "Mjoll Rook"), (13, "Freya Stone", "Gunnar Ash")):
        world.writer.answer_next(only_with(other))
        assert names_of(world.with_event(main, day)) == {main, other}


def test_everything_that_may_build_on_a_deleted_event_is_deleted_too(world: EventWorld):
    chain(world)
    world.day(10)
    world.conversation(ANNA) # Only in the first one
    world.day(13)
    assert world.numbers == [4] and set(world.entries_in_files()) == {"Freya Stone", "Gunnar Ash"}


def test_an_earlier_event_stays_if_a_later_one_is_deleted(world: EventWorld):
    chain(world)
    world.day(10)
    world.conversation("Mjoll Rook") # Only in the third one
    world.day(13)
    assert world.numbers == [1, 2, 4]


def test_a_later_event_that_has_happened_again_already_stays(world: EventWorld):
    """Only events that still wait are deleted with another one"""
    chain(world)
    world.day(10)
    world.day(12)
    world.is_like(LEIF, dead=True)
    world.day(13)
    assert world.numbers == [1, 2, 4]


def test_a_death_deletes_the_later_ones_as_well(world: EventWorld):
    chain(world)
    world.day(10)
    world.is_like(ANNA, dead=True)
    world.day(13)
    assert world.numbers == [4]


# --- During a conversation ---

def test_an_event_waits_until_the_conversation_is_over(world: EventWorld):
    event = world.with_event(day=12)
    other = event.others[0].person.name
    world.day(10)
    world.talk_to(ANNA)
    world.day(12)
    assert waiting(world) == {1: True} and not world.events_in_memory(other)
    assert f"{event.title} happens again after the conversation with {ANNA}" in world.message
    world.world_events.conversation_ended() # Nothing was said that is worth saving
    world.work()
    assert waiting(world) == {1: False} and world.events_in_memory(other) == world.events_in_memory(ANNA) == [1]
    assert f"{event.title} has happened again" in world.message and world.requests == 2


def test_what_was_said_in_the_conversation_deletes_the_event(world: EventWorld):
    world.with_event(day=12)
    world.day(10)
    world.talk_to(ANNA)
    world.day(12)
    world.end_talk(ANNA)
    assert not world.all and world.requests == 2


def test_a_later_event_waits_with_an_earlier_one(world: EventWorld):
    chain(world)
    world.day(10)
    world.talk_to(ANNA)
    world.day(13)
    assert waiting(world) == {1: True, 2: True, 3: True, 4: False}
    world.end_talk(ANNA)
    assert world.numbers == [4]


def test_the_day_is_checked_again_after_the_conversation(world: EventWorld):
    """The place of an event that didn't come back is free on the same day"""
    world.config.world_events_additional = 0
    world.day(12)
    main = world.event.main.name
    world.day(10)
    world.talk_to(main)
    world.day(12)
    assert world.numbers == [1] and world.requests == 2
    world.end_talk(main)
    events = world.all
    assert [(event.number, event.day) for event in events] == [(2, 12)] and world.requests == 4


def test_an_event_that_waits_for_a_conversation_keeps_its_place_after_its_time(world: EventWorld):
    """Its place would be free again on Day 11, but it hasn't happened yet"""
    world.config.world_events_additional = 0
    world.day(10)
    main = world.event.main.name
    world.day(9)
    world.talk_to(main)
    world.day(12)
    assert waiting(world) == {1: True} and world.requests == 2
    world.world_events.conversation_ended() # Nothing was said that is worth saving
    world.work()
    assert waiting(world)[1] is False and [event.day for event in world.all] == [10, 12]


def test_mantella_is_closed_before_the_conversation_is_over(world: EventWorld):
    world.with_event(day=12)
    world.day(10)
    world.talk_to(ANNA)
    world.day(12)
    world.start_again()
    world.day(12)
    assert waiting(world) == {1: False} and world.requests == 2


def test_an_older_save_during_a_conversation(world: EventWorld):
    """The memories of the people in it stay as they are until it is over"""
    event = world.with_event(day=12)
    world.talk_to(ANNA)
    world.answer_questions(world.send_day(10))
    assert world.events_in_memory(ANNA) == [1] and not world.events_in_memory(event.others[0].person.name)
    world.world_events.conversation_ended()
    world.work()
    assert world.events_in_memory(ANNA) == []


def test_a_save_from_before_the_conversation_is_loaded(world: EventWorld):
    """The game says that no conversation is running, so the one Mantella knows about is over"""
    world.with_event(day=12)
    world.day(10)
    world.talk_to(ANNA)
    world.day(12)
    world.load_save(12)
    assert waiting(world) == {1: False} and world.events_in_memory(ANNA) == [1]


# --- The buttons and events that wait ---

def test_an_event_that_waits_can_be_deleted_and_changed(world: EventWorld):
    world.with_events((11, KARI), (12, ANNA))
    world.day(10)
    world.editor.change_memory(WORLD_ID, 2, world.person(ANNA), "Changed while it was hidden.")
    assert world.delete(1) and world.events_in_memory(ANNA) == []
    world.day(12)
    assert world.numbers == [2] and "- Changed while it was hidden." in world.memories(ANNA)


def test_an_event_that_waits_is_written_again_for_its_day(world: EventWorld):
    world.with_event(day=12)
    world.day(10)
    job = world.again()
    event = world.event
    assert not job.has_failed and "It happens on Day 12" in job.message
    assert event.is_waiting and event.day == 12 and event.title.startswith("Event 2") and not world.all_memories()
    assert "remembers 1." not in world.writer.prompts[-1]
    world.day(11)
    assert not world.all_memories()
    world.day(12)
    assert waiting(world) == {1: False} and f"{ANNA} remembers 2." in world.memories(ANNA) and "[Day 12]" in world.memories(ANNA) and world.requests == 4


def test_a_conversation_after_an_event_that_waits_was_written_again(world: EventWorld):
    """It counts like one after the older save was loaded: the event doesn't know about it"""
    world.with_event(day=12)
    world.day(10)
    world.again()
    world.conversation(ANNA)
    world.day(12)
    assert not world.all


def test_a_conversation_deletes_an_event_that_waits_as_soon_as_it_is_over(world: EventWorld):
    """So it can't be written again"""
    world.with_event(day=12)
    world.day(10)
    world.conversation(ANNA)
    assert not world.all
    assert world.again().message == "This event no longer exists."


def test_the_number_of_a_deleted_event_is_never_used_again(world: EventWorld):
    world.with_event(day=12)
    world.day(10)
    world.conversation(ANNA)
    world.day(12)
    world.start(CARLA)
    assert world.numbers == [2]


@pytest.mark.parametrize("status", ["goal reached", "goal not reached"])
def test_an_event_that_was_saved_with_its_old_ending(world: EventWorld, status):
    """Until there was only one ending, an event also said whether the goal was reached"""
    event = world.with_event()
    with open(world.store.path, encoding="utf-8") as f:
        data = json.load(f)
    data["events"][0]["status"] = status
    write_json(world.store.path, data)
    world.start_again()
    assert world.event.to_dict() == event.to_dict() and status_text(world.event) == "Has happened"
    world.day(9)
    assert world.event.is_waiting and status_text(world.event) == "Has not happened yet" and not world.all_memories()
    world.day(10)
    assert world.events_in_memory(ANNA) == [1] and world.requests == 2


def test_every_entry_is_written_after_going_forward(world: EventWorld):
    world.with_events(*[(day, name) for day, name in zip(range(10, 20), sorted(WHITERUN_NAMES))])
    world.day(9)
    world.day(19)
    assert all(entry.state == WRITTEN and not event.is_waiting for event in world.all for entry in event.memories)
