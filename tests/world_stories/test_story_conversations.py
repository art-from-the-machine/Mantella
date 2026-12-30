"""Stories go on while the player is in a conversation. Only those with somebody from the conversation wait for its end"""
import threading

import pytest

from src.remember.memory_files_lock import memory_files_lock
from src.world_stories.current_conversation import CurrentConversation
from src.world_stories.story import WAITING, WRITTEN, PersonRef
from tests.world_stories.story_world import RIFTEN, WHITERUN, WORLD_ID, World, names_in, since_last_step

ANNA = "Anna Longhair"


def two_stories(world: World) -> tuple[str, str]:
    """Two stories with one step each on Day 10. Returns somebody from the first and somebody from the second"""
    world.config.world_stories_at_once = 2
    world.config.world_stories_additional = 0
    world.day(10)
    assert [len(story.steps) for story in world.all] == [1, 1], world.message
    return world.all[0].main.name, world.all[1].main.name


def steps(world: World) -> list[int]:
    return [len(story.steps) for story in world.all]


def in_first_steps(world: World, story: int) -> set[str]:
    return {entry.person.name for entry in world.all[story].steps[0].memories}


# --- Which stories go on ---

def test_other_stories_go_on_and_are_remembered_at_once(world: World):
    talking, other = two_stories(world)
    world.talk_to(talking)
    world.day(11)
    assert steps(world) == [1, 2]
    assert world.steps_in_memory(other, 2) == [1, 2]
    assert f"goes on after the conversation with {talking}" in world.message and f"step 2 of {world.all[1].title} was written" in world.message
    world.end_talk(talking)
    assert steps(world) == [2, 2] and world.steps_in_memory(talking, 1) == [1, 2]
    assert "goes on after" not in world.message


def test_the_step_after_the_conversation_knows_what_was_said(world: World):
    world.with_story()
    world.talk_to(ANNA)
    world.day(11)
    assert len(world.story.steps) == 1
    world.end_talk(ANNA, text="Dova told Anna Longhair the truth.")
    assert [step.day for step in world.story.steps] == [10, 11]
    [memories] = since_last_step(world.writer.prompts[-1])[1].values()
    assert "Dova told Anna Longhair the truth." in memories


def test_several_days_in_one_conversation(world: World):
    talking, _ = two_stories(world)
    world.talk_to(talking)
    for day in (11, 12, 13):
        world.day(day)
    assert steps(world) == [1, 4]
    world.end_talk(talking)
    assert steps(world) == [2, 4] and world.all[0].steps[1].day == 13


def test_somebody_who_was_only_in_an_earlier_step_counts_as_well(world: World):
    world.with_story()
    other = next(person.name for person in world.story.people() if person.name != ANNA)
    world.talk_to(other)
    world.day(11)
    assert len(world.story.steps) == 1 and f"after the conversation with {other}" in world.message


def test_somebody_who_joins_later_and_somebody_who_has_left(world: World):
    talking, other = two_stories(world)
    stranger = next(name for name, _ in RIFTEN)
    world.talk_to(stranger)
    world.stories.joined_conversation([world.person(stranger), world.person(talking)])
    world.stories.joined_conversation([world.person(stranger)]) # They have left, but their memories are saved at the end
    world.day(11)
    assert steps(world) == [1, 2]
    world.end_talk(talking, stranger)
    assert steps(world) == [2, 2]


def test_everybody_is_in_the_conversation(world: World):
    first, second = two_stories(world)
    requests = world.requests
    world.talk_to(first, second)
    world.day(11)
    assert steps(world) == [1, 1] and world.requests == requests
    world.end_talk(first, second)
    assert steps(world) == [2, 2]


def test_a_conversation_without_anybody_from_a_story_changes_nothing(world: World):
    world.with_story()
    world.talk_to(RIFTEN[0][0])
    world.day(11)
    requests = world.requests
    assert len(world.story.steps) == 2
    world.end_talk(RIFTEN[0][0])
    assert world.requests == requests


def test_a_story_whose_step_is_not_due_does_not_wait(world: World):
    world.config.world_stories_days_shortest = world.config.world_stories_days_longest = 5
    world.with_story()
    world.talk_to(ANNA)
    world.day(11)
    assert "goes on after" not in world.message
    requests = world.requests
    world.end_talk(ANNA)
    assert world.requests == requests and len(world.story.steps) == 1


def test_the_conversation_ends_while_another_story_is_written(world: World):
    talking, _ = two_stories(world)
    world.talk_to(talking)

    def end():
        world.writer.while_asking = None
        world.stories.conversation_ended()
    world.writer.while_asking = end
    world.day(11)
    assert steps(world) == [2, 2]


def test_a_conversation_that_starts_between_the_message_and_the_check(world: World):
    world.with_story()
    world.time += 1000
    world.answer_questions(world.send_day(11))
    world.talk_to(ANNA)
    world.work()
    assert len(world.story.steps) == 1
    world.end_talk(ANNA)
    assert len(world.story.steps) == 2


def test_a_second_conversation_right_after_the_first(world: World):
    world.with_story()
    world.talk_to(ANNA)
    world.day(11)
    world.stories.conversation_ended()
    world.talk_to(ANNA) # Before the background thread had its turn
    world.work()
    assert len(world.story.steps) == 1
    world.end_talk(ANNA)
    assert len(world.story.steps) == 2


def test_the_next_day_during_the_conversation_replaces_the_one_before(world: World):
    world.with_story()
    world.talk_to(ANNA)
    world.day(11)
    world.answer_questions(world.send_day(12))
    world.end_talk(ANNA)
    assert [step.day for step in world.story.steps] == [10, 12]
    requests = world.requests
    world.day(12)
    assert world.requests == requests


def test_an_old_check_does_not_come_back_after_a_newer_one(world: World):
    """The story waited on Day 13, but not any more on Day 14, as it was rewound and its next step is due later"""
    world.with_story(steps=3)
    world.talk_to(ANNA)
    world.day(13)
    assert "goes on after the conversation" in world.message
    world.stories.rewind(WORLD_ID, 1, 1)
    with world.store.changing() as record:
        record.stories[0].next_step_day = 20
    world.day(14)
    requests = world.requests
    world.end_talk(ANNA)
    with world.store.reading() as record:
        assert record.last_checked_day == 14 and record.last_message.startswith("Day 14:")
    world.day(14)
    assert world.requests == requests


def test_the_same_day_is_not_checked_again_after_the_conversation(world: World):
    world.with_story()
    world.talk_to(ANNA)
    world.day(11)
    world.end_talk(ANNA)
    requests = world.requests
    world.day(11)
    assert world.requests == requests and len(world.story.steps) == 2


def test_mantella_is_closed_before_the_conversation_is_over(world: World):
    world.with_story()
    world.talk_to(ANNA)
    world.day(11)
    world.start_again()
    world.day(11)
    assert len(world.story.steps) == 2


def test_the_feature_is_turned_off_during_the_conversation(world: World):
    world.with_story()
    world.talk_to(ANNA)
    world.day(11)
    world.config.world_stories_enabled = False
    world.end_talk(ANNA)
    assert len(world.story.steps) == 1


def test_the_settings_are_loaded_again_during_the_conversation(world: World):
    world.with_story()
    world.talk_to(ANNA)
    world.changed_characters()
    world.day(11)
    assert len(world.story.steps) == 1
    world.end_talk(ANNA)
    assert len(world.story.steps) == 2


def test_the_pause_does_not_delay_the_stories_that_waited(world: World):
    talking, _ = two_stories(world)
    world.config.world_stories_pause_minutes = 60
    world.time += 3600
    world.talk_to(talking)
    world.day(11)
    assert steps(world) == [1, 2]
    world.end_talk(talking)
    assert steps(world) == [2, 2]


def test_a_service_that_fails_after_the_conversation(world: World):
    world.with_story()
    world.talk_to(ANNA)
    world.day(11)
    world.writer.answer_next(ConnectionError("no service"))
    world.end_talk(ANNA)
    assert len(world.story.steps) == 1 and "no service" in world.message
    world.day(12)
    assert len(world.story.steps) == 2


def test_the_main_person_dies_during_the_conversation(world: World):
    world.with_story()
    world.talk_to(ANNA)
    world.is_like(ANNA, dead=True)
    requests = world.requests
    world.day(11)
    world.end_talk(ANNA)
    assert world.requests == requests and "has died" in world.message


# --- New stories ---

def test_nobody_from_the_conversation_is_in_a_new_story(world: World):
    talking = [name for name, _ in WHITERUN[:3]]
    world.talk_to(*talking)
    world.day(10)
    assert len(world.all) == 1
    assert not {person.name for person in world.story.people()} & set(talking)
    assert not set(names_in(world.writer.prompts[0], "## Other People that might get involved")) & set(talking)
    assert all(name in world.writer.prompts[0] for name in talking) # Named as somebody who can't take part


def test_a_version_with_somebody_from_the_conversation_is_left_out(world: World):
    world.talk_to(ANNA)

    def use_anna(data):
        for other in data["stories"][0]["others"][:1]:
            other["name"] = ANNA
    world.writer.answer_next(use_anna)
    world.day(10)
    assert len(world.all) == 1 and ANNA not in {person.name for person in world.story.people()}
    assert "### Version 3" not in world.judge.prompts[0]


def test_only_people_from_the_conversation_live_in_the_hold(world: World):
    everybody = [name for name, _ in WHITERUN]
    world.talk_to(*everybody)
    world.day(10)
    assert not world.all and not world.requests
    world.stories.conversation_ended()
    world.day(11)
    assert len(world.all) == 1


def test_somebody_who_joins_while_a_new_story_is_written_stays_in_it(world: World):
    def join():
        world.judge.while_asking = None
        world.talk_to(*[name for name, _ in WHITERUN])
    world.judge.while_asking = join
    world.day(10)
    assert len(world.all) == 1
    assert {entry.state for entry in world.story.steps[0].memories} == {WAITING}
    world.stories.conversation_ended()
    world.work()
    assert {entry.state for entry in world.story.steps[0].memories} == {WRITTEN}


def test_nobody_from_the_conversation_joins_the_step_of_another_story(world: World):
    world.with_story()
    in_story = {person.name for person in world.story.people()}
    talking = [name for name, _ in WHITERUN if name not in in_story]
    world.talk_to(*talking)
    world.day(11)
    assert len(world.story.steps) == 2
    assert not set(names_in(world.writer.prompts[-1], "## Other People that might get involved")) & set(talking)
    assert {person.name for person in world.story.people()} == in_story


def test_no_additional_story_begins_because_of_the_second_part_of_a_check(world: World):
    """One in a new hold begins after two checks there. The one after the conversation is still the same check"""
    world.with_story()
    world.config.world_stories_at_once = world.config.world_stories_additional = 1
    world.talk_to(ANNA)
    world.day(11, "the_rift")
    assert len(world.all) == 1
    world.end_talk(ANNA)
    assert len(world.all) == 1 and len(world.story.steps) == 2
    world.day(12)
    assert len(world.all) == 2


def test_a_story_that_ends_after_the_conversation_makes_room_for_a_new_one(world: World):
    world.config.world_stories_most_steps = 2
    world.with_story()
    world.config.world_stories_at_once = 1
    world.talk_to(ANNA)
    world.day(11)
    assert len(world.all) == 1
    world.end_talk(ANNA)
    assert world.all[0].is_over() and len(world.all) == 2


def test_the_buttons_can_use_somebody_from_the_conversation(world: World):
    world.config.world_stories_at_once = 0
    world.day(10)
    world.talk_to(ANNA)
    assert not world.start(ANNA).has_failed
    assert world.story.main.name == ANNA and world.steps_in_memory(ANNA) == []
    world.end_talk(ANNA)
    assert world.steps_in_memory(ANNA) == [1]


# --- Memories and older saves ---

def test_only_the_memories_of_the_people_in_the_conversation_wait(world: World):
    world.with_story()
    others = in_first_steps(world, 0) - {ANNA}
    assert others
    world.talk_to(ANNA)
    assert not world.step().has_failed
    second = {entry.person.name: entry.state for entry in world.story.steps[1].memories}
    assert second.pop(ANNA) == WAITING and set(second.values()) == {WRITTEN}
    world.end_talk(ANNA)
    assert world.steps_in_memory(ANNA) == [1, 2]


def test_a_deleted_story_leaves_the_memories_of_the_conversation_afterwards(world: World):
    world.with_story()
    other = next(iter(in_first_steps(world, 0) - {ANNA}))
    world.talk_to(ANNA)
    world.stories.delete_story(WORLD_ID, 1)
    assert world.steps_in_memory(ANNA) == [1] and world.steps_in_memory(other) == []
    world.end_talk(ANNA)
    assert world.steps_in_memory(ANNA) == []


def test_steps_written_ahead_wait_too(world: World):
    world.with_story()
    assert not world.press(world.stories.write_to_the_end(WORLD_ID, 1)).has_failed
    world.talk_to(ANNA)
    world.day(11)
    assert world.story.steps[1].is_waiting and "goes on after" in world.message
    requests = world.requests
    world.end_talk(ANNA)
    assert not world.story.steps[1].is_waiting and world.steps_in_memory(ANNA) == [1, 2]
    assert world.requests == requests


def test_a_step_from_an_older_save_does_not_come_back_during_a_conversation(world: World):
    world.with_story(steps=2)
    old = world.story.steps[1].what_happens
    world.day(10)
    world.talk_to(ANNA)
    world.day(11)
    assert world.steps_in_memory(ANNA) == [1]
    world.end_talk(ANNA) # Something is different this time, so the step is written anew, on the same day
    assert len(world.story.steps) == 2 and world.story.steps[1].what_happens != old
    assert world.story.steps[1].day == 11 and world.steps_in_memory(ANNA) == [1, 2]


def test_an_older_save_during_the_conversation_drops_the_check_that_waits(world: World):
    world.with_story()
    world.talk_to(ANNA)
    world.day(11)
    requests = world.requests
    world.answer_questions(world.send_day(10))
    world.end_talk(ANNA)
    assert world.requests == requests and len(world.story.steps) == 1


def test_a_save_from_before_the_conversation_is_loaded(world: World):
    """The game doesn't end a conversation that isn't in the save, so only this message says that it is over"""
    world.with_story(steps=2)
    world.talk_to(ANNA)
    world.load_save(10)
    assert not world.stories.context.conversation.is_running
    assert world.steps_in_memory(ANNA) == [1]
    world.day(11)
    assert world.steps_in_memory(ANNA) == [1, 2]
    world.day(12)
    assert [step.day for step in world.story.steps] == [10, 11, 12] and world.steps_in_memory(ANNA) == [1, 2, 3]


def test_a_save_from_the_same_day_is_loaded_during_the_conversation(world: World):
    world.with_story()
    world.talk_to(ANNA)
    world.day(11)
    assert len(world.story.steps) == 1
    world.load_save(11)
    assert [step.day for step in world.story.steps] == [10, 11] and world.steps_in_memory(ANNA) == [1, 2]
    requests = world.requests
    world.load_save(11)
    assert world.requests == requests


def test_a_check_that_waits_is_dropped_by_an_older_save_without_the_conversation(world: World):
    world.with_story()
    world.talk_to(ANNA)
    world.day(11)
    requests = world.requests
    world.load_save(10)
    assert world.requests == requests and len(world.story.steps) == 1


def test_a_save_is_loaded_while_the_feature_was_never_used(world: World):
    world.config.world_stories_enabled = False
    world.talk_to(ANNA)
    world.load_save(10)
    assert not world.stories.context.conversation.is_running and not world.stories.has_stories(WORLD_ID)


def two_stories_one_after_the_other(world: World) -> str:
    """Story 1 is over on Day 12, and story 2 with the same main person begins on Day 13. Returns somebody who is only in story 1"""
    world.with_story(steps=2)
    world.day(12)
    world.stories.end_story(WORLD_ID, 1)
    world.step()
    only_in_first = next(person.name for person in world.story.people() if person.name != ANNA)
    world.day(13)
    world.start(ANNA)
    with world.store.changing() as record:
        story = record.story(2)
        story.others = [other for other in story.others if other.person.name != only_in_first]
        for step in story.steps:
            step.memories = [entry for entry in step.memories if entry.person.name != only_in_first]
    assert [[step.day for step in story.steps] for story in world.all] == [[10, 11, 12, 12], [13]]
    return only_in_first


def test_a_later_story_waits_for_an_earlier_one_with_the_same_person(world: World):
    """After an older save, both come back on the same day. The player talks to somebody who is only in the first"""
    only_in_first = two_stories_one_after_the_other(world)
    world.day(10)
    world.talk_to(only_in_first)
    requests = world.requests
    world.day(15)
    assert [step.is_waiting for story in world.all for step in story.steps] == [False, True, True, True, True]
    assert world.requests == requests and ANNA not in world.message
    world.end_talk(only_in_first) # Story 1 goes on differently, so what began after its old ending never happens
    assert [story.number for story in world.all] == [1] and [step.day for step in world.story.steps] == [10, 15]
    for day in (16, 17):
        world.day(day)
        assert "was not written" not in world.message
    assert [step.day for step in world.story.steps] == [10, 15, 16, 17]


@pytest.mark.parametrize("who_is_dead", ["only in the first", "main person"])
def test_a_later_story_is_deleted_if_the_earlier_one_changes_without_a_conversation(world: World, who_is_dead):
    """Somebody is dead in the older save, so the first story does not happen as it was written"""
    only_in_first = two_stories_one_after_the_other(world)
    world.day(10)
    world.is_like(ANNA if who_is_dead == "main person" else only_in_first, dead=True)
    world.day(14)
    assert [story.number for story in world.all] == [1]
    if who_is_dead == "main person":
        assert world.story.is_over() and [step.day for step in world.story.steps] == [10]
    else:
        assert [step.day for step in world.story.steps] == [10, 14]
        world.day(15)
        assert [step.day for step in world.story.steps] == [10, 14, 15]
    assert world.steps_in_memory(ANNA, 2) == []


def died_and_then_another_story(world: World) -> str:
    """The main person of story 1 dies on Day 11, and somebody else from it is the main person of story 2 from Day 12 on"""
    world.with_story()
    other = next(person.name for person in world.story.people() if person.name != ANNA)
    world.is_like(ANNA, dead=True)
    world.day(11)
    assert world.story.is_over()
    world.day(12)
    world.start(other)
    assert [story.main.name for story in world.all] == [ANNA, other]
    return other


def test_the_main_person_is_alive_again_in_the_older_save(world: World):
    other = died_and_then_another_story(world)
    world.is_like(ANNA, dead=False)
    world.day(10)
    assert [story.is_over() for story in world.all] == [False, False]
    for day in (11, 12, 13):
        world.day(day)
        assert "was not written" not in world.message
    assert [story.number for story in world.all] == [1] and [step.day for step in world.story.steps] == [10, 11, 12, 13]
    assert world.steps_in_memory(other, 2) == []


def test_only_a_short_look_at_an_older_save_loses_no_story(world: World):
    other = died_and_then_another_story(world)
    world.is_like(ANNA, dead=False)
    world.day(10)
    world.is_like(ANNA, dead=True) # The newest save again
    world.day(12)
    assert [story.is_over() for story in world.all] == [True, False] and world.steps_in_memory(other, 2) == [1]


def test_a_later_story_comes_back_after_a_conversation_that_was_not_saved(world: World):
    only_in_first = two_stories_one_after_the_other(world)
    world.day(10)
    world.talk_to(only_in_first)
    world.day(13)
    assert world.all[1].steps[0].is_waiting
    world.stories.conversation_ended() # Too short for a summary
    world.work()
    assert not any(step.is_waiting for story in world.all for step in story.steps)
    assert world.steps_in_memory(ANNA, 1) == [1, 2, 3, 4] and world.steps_in_memory(ANNA, 2) == [1]


def test_a_later_story_with_other_people_does_not_wait(world: World):
    talking, _ = two_stories(world)
    world.day(11)
    world.day(9)
    world.talk_to(talking)
    world.day(11)
    assert [[step.is_waiting for step in story.steps] for story in world.all] == [[True, True], [False, False]]


def test_shortening_waits_for_the_people_in_the_conversation(world: World):
    world.with_story()
    shortened = []
    world.rememberer.shorten_memories_if_too_long = lambda name, path, may_save: shortened.append((name, may_save()))
    world.talk_to(ANNA)
    world.step()
    assert shortened and all(name != ANNA and may_save for name, may_save in shortened)
    world.end_talk(ANNA)
    assert (ANNA, True) in shortened


def test_a_conversation_is_saved_only_when_nobody_else_writes_the_file(world: World):
    """Sharing a conversation adds to the memories of somebody who was not in it, while their story may go on"""
    world.with_story()
    person = world.person(ANNA)
    add = getattr(world.rememberer, "_Summaries__append_new_conversation_summary")
    with memory_files_lock:
        thread = threading.Thread(target=lambda: add("Bjorn told her something.", person, WORLD_ID))
        thread.start()
        thread.join(0.2)
        assert thread.is_alive() and "Bjorn told her" not in world.memories(ANNA)
    thread.join(5)
    assert "Bjorn told her something." in world.memories(ANNA) and world.steps_in_memory(ANNA) == [1]


# --- The quest checks ---

def test_the_game_is_not_asked_about_quests_during_a_conversation(world: World):
    world.with_story()
    world.talk_to(RIFTEN[0][0])
    reply = world.send_day(11)
    assert reply.people and not reply.wants_quest_checks
    world.answer_questions(reply)
    world.work()
    assert len(world.story.steps) == 2
    world.stories.conversation_ended()
    assert world.send_day(12).wants_quest_checks


def test_a_check_without_any_question_does_not_wait_for_an_answer(world: World):
    """Only the quests would be asked about, and those are not during a conversation"""
    world.talk_to(*[name for name, _ in WHITERUN])
    reply = world.send_day(10)
    assert not reply.people and not reply.wants_quest_checks
    world.work()
    assert world.message.startswith("Day 10: ")


# --- Who is in it ---

ANNA_REF = PersonRef("Anna", "00A001", "00B001")


@pytest.mark.parametrize("person,name_in_game,expected", [
    (ANNA_REF, "", True),
    (PersonRef("anna", "00A001"), "", True),
    (PersonRef("Anna", "00A009", "00B009"), "", False), # Somebody else of the same name
    (PersonRef("Ania", "00A001", "00B001"), "", True), # A game that is not in English, which was never asked about her
    (PersonRef("Ania", "00A001"), "Anna", True),
    (PersonRef("Ania", "00A001"), "", False), # Mods share identifiers
    (PersonRef("Bjorn", "", ""), "", False),
])
def test_who_is_in_a_conversation(person, name_in_game, expected):
    conversation = CurrentConversation()
    assert not conversation.has(person, name_in_game) and not conversation.is_running
    conversation.starts([ANNA_REF])
    assert conversation.is_running and bool(conversation.has(person, name_in_game)) is expected
    assert conversation.ended() and not conversation.has(person, name_in_game) and not conversation.ended()


def test_joining():
    conversation = CurrentConversation()
    assert not conversation.joined([ANNA_REF]) and not conversation.people # No conversation is running
    conversation.starts([])
    assert conversation.joined([ANNA_REF]) and not conversation.joined([ANNA_REF])
    conversation.starts([PersonRef("Bjorn")])
    assert conversation.people == [PersonRef("Bjorn")]
