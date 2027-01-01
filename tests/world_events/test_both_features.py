"""World Stories and World Events side by side: they share the game's messages, the memories and the turn to write, and nothing else"""
import threading
import time

import pytest

from src.world_events.event_store import FILE_NAME as EVENTS_FILE
from src.world_stories.daily_work import DailyWork, GameReply
from src.world_stories.game_messages import merge_replies
from src.world_stories.story import PersonRef
from src.world_stories.story_drives import StoryDrives
from src.world_stories.story_store import FILE_NAME as STORIES_FILE
from src.world_stories.story_tables import StoryTables
from tests.world_events.event_world import ANNA, KARI, WHITERUN_NAMES, WORLD_ID, WorldWithBoth, names_of, section
from tests.world_stories.story_world import since_last_step


def no_new_ones(both: WorldWithBoth) -> None:
    both.only_buttons()


def with_anna_in_both(both: WorldWithBoth, steps: int = 3) -> None:
    """A story about Anna from Day 10 on, with one step a day, and an event about Anna on the last of these days"""
    no_new_ones(both)
    both.with_story(steps)
    job = both.start_event(ANNA)
    assert not job.has_failed, job.message


# --- The same day for both ---

def test_both_write_on_the_same_day(both: WorldWithBoth):
    both.day(10)
    assert len(both.all) == len(both.all_events) == 1
    both.day(11)
    assert len(both.all[0].steps) == 2 and [event.day for event in both.all_events] == [10, 11]
    assert "step 2 of" in both.message and "has happened, an event about" in both.event_message


def test_nobody_is_asked_about_twice_and_both_get_every_answer(both: WorldWithBoth):
    reply = both.send_day(10)
    keys = [person.key for person in reply.people]
    assert len(keys) == len(set(keys)) and reply.wants_quest_checks
    while reply.people:
        reply = both.send_answers([both.answer(person) for person in reply.people])
        assert len({person.key for person in reply.people}) == len(reply.people)
    with both.store.reading() as stories, both.events.store(WORLD_ID).reading() as events:
        assert set(stories.answers) == set(events.answers) == {both.person(name).key for name in set(both.asked)}


def test_an_answer_that_only_one_of_them_asked_for(both: WorldWithBoth):
    both.config.world_stories_at_once = 0
    for name in WHITERUN_NAMES - {ANNA, "Hilde Marsh"}:
        both.is_like(name, dead=True)
    both.day(10)
    assert names_of(both.all_events[0]) == {ANNA, "Hilde Marsh"}
    assert "is dead" in both.start(min(WHITERUN_NAMES - {ANNA, "Hilde Marsh"})).message # The other feature knows it as well


def test_merging_the_questions():
    anna, bjorn = PersonRef("Anna", "00A001", "00B001"), PersonRef("Bjorn", "00A002", "00B002")
    merged = merge_replies([GameReply([anna, bjorn]), GameReply([PersonRef("Anna", "00A001", "00B001")], wants_quest_checks=True)])
    assert merged.people == [anna, bjorn] and merged.wants_quest_checks
    assert merge_replies([]) == GameReply() == merge_replies([GameReply(), GameReply()])


def test_different_questions_are_answered_at_the_same_time(both: WorldWithBoth):
    """Two different holds would be asked about, for example, as one feature has not heard of the hold"""
    both.only_buttons()
    both.day(10)
    both.start(ANNA)
    both.start_event(KARI)
    both.day(9)
    both.asked.clear()
    reply = both.send_day(10)
    assert {ANNA, KARI} <= {person.name for person in reply.people}
    both.answer_questions(reply)
    both.work()
    assert both.steps_in_memory(ANNA) == [1] and both.events_in_memory(KARI) == [1]


# --- One person in both ---

def test_somebody_can_be_in_a_story_and_an_event_on_the_same_day(both: WorldWithBoth):
    with_anna_in_both(both)
    assert both.steps_in_memory(ANNA) == [1, 2, 3] and both.events_in_memory(ANNA) == [1]
    assert not both.step().has_failed and len(both.story.steps) == 4


def test_each_reads_what_the_other_has_added(both: WorldWithBoth):
    with_anna_in_both(both)
    main = section(both.event_writer.prompts[-1], "## The Main Person")
    assert all(f"{ANNA} remembers {number}." in main for number in (1, 2, 3))
    both.day(13)
    for prompt in (both.writer.prompts[-1], both.judge.prompts[-1]):
        assert since_last_step(prompt) == ([], {ANNA: f"[Day 12]\n- {ANNA} remembers event 1."}) and prompt.count(f"{ANNA} remembers event 1.") == 1


def test_no_mark_is_in_any_request(both: WorldWithBoth):
    with_anna_in_both(both)
    for day in (13, 14, 15):
        both.day(day)
        both.start_event(ANNA)
    assert both.memories(ANNA).count("[Event ") == 4 and "[Story 1, Step 4]" in both.memories(ANNA)
    assert not any("[Event " in prompt or "[Story " in prompt or "ts=" in prompt for prompt in both.every_prompt)


def test_a_story_does_not_make_somebody_more_likely_to_be_in_an_event(both: WorldWithBoth):
    both.config.world_stories_most_steps = 2
    no_new_ones(both)
    both.with_story(2)
    with both.events.store(WORLD_ID).reading() as record:
        people = both.events.context.people_for(record, both.events.store(WORLD_ID))
    assert people.tickets(people.find(both.person(ANNA))) == 1 and people.problem_with(people.find(both.person(ANNA))) is None


# --- Older saves ---

def test_an_event_deletes_no_steps_of_a_story(both: WorldWithBoth):
    """After an older save was loaded, only a real conversation does"""
    with_anna_in_both(both, steps=4)
    both.day(10)
    both.start_event(ANNA)
    requests = both.requests
    both.day(13)
    assert [step.is_waiting for step in both.story.steps] == [False] * 4 and both.requests == requests
    assert both.steps_in_memory(ANNA) == [1, 2, 3, 4] and sorted(both.events_in_memory(ANNA)) == [1, 2]


def test_a_step_of_a_story_deletes_no_event(both: WorldWithBoth):
    no_new_ones(both)
    both.day(12)
    both.start_event(ANNA)
    both.day(10)
    both.start(ANNA)
    both.day(11)
    both.day(12)
    assert both.steps_in_memory(ANNA) == [1, 2, 3] and both.events_in_memory(ANNA) == [1] and not both.all_events[0].is_waiting


def test_a_conversation_after_an_older_save_counts_for_both(both: WorldWithBoth):
    with_anna_in_both(both, steps=4)
    both.day(10)
    both.conversation(ANNA)
    assert not both.all_events and len(both.story.steps) == 1
    both.day(11)
    assert both.steps_in_memory(ANNA) == [1, 2] and both.events_in_memory(ANNA) == []


def test_going_back_and_forward_with_both(both: WorldWithBoth):
    for day in range(10, 15):
        both.day(day)
    late, prompts = both.all_memories(), len(both.every_prompt)
    both.day(11)
    assert both.all_memories() != late
    both.day(14)
    assert both.all_memories() == late and len(both.every_prompt) == prompts


# --- Conversations ---

def test_both_wait_for_the_end_of_a_conversation(both: WorldWithBoth):
    no_new_ones(both)
    both.day(11)
    both.start_event(ANNA)
    both.day(10)
    both.start(ANNA)
    both.talk_to(ANNA)
    both.day(11)
    assert len(both.story.steps) == 1 and both.all_events[0].is_waiting
    for feature in both.features:
        feature.conversation_ended()
    both.work()
    assert both.steps_in_memory(ANNA) == [1, 2] and both.events_in_memory(ANNA) == [1]


def test_each_knows_by_itself_who_is_in_a_conversation(both: WorldWithBoth):
    """The end of a conversation is only reported once, so one can't look it up at the other"""
    both.talk_to(ANNA)
    both.join_talk(KARI)
    assert both.stories.context.conversation is not both.events.context.conversation
    assert all(feature.context.conversation.has(both.person(name), name) for feature in both.features for name in (ANNA, KARI))
    both.end_talk(ANNA)
    assert not any(feature.context.conversation.is_running for feature in both.features)


# --- Nothing one does reaches the other ---

def test_each_works_alone(both: WorldWithBoth):
    both.config.world_stories_enabled = False
    both.day(10)
    assert not both.stories.has_file(WORLD_ID) and len(both.all_events) == 1
    both.config.world_stories_enabled, both.config.world_events_enabled = True, False
    both.day(11)
    assert len(both.all) == 1 and len(both.all_events) == 1


def test_deleting_one_leaves_the_other(both: WorldWithBoth):
    with_anna_in_both(both)
    story = both.story.to_dict()
    both.events.delete_event(WORLD_ID, 1)
    assert both.story.to_dict() == story and both.steps_in_memory(ANNA) == [1, 2, 3] and both.events_in_memory(ANNA) == []
    both.start_event(ANNA)
    both.stories.delete_story(WORLD_ID, 1)
    assert both.events_in_memory(ANNA) == [2] and both.steps_in_memory(ANNA) == [] and len(both.all_events) == 1


def test_the_lists_of_people_to_leave_out_are_separate(both: WorldWithBoth):
    no_new_ones(both)
    both.day(10)
    both.config.world_events_leave_out, both.config.world_stories_leave_out = ANNA, KARI
    assert "People to Leave Out of Events" in both.start_event(ANNA).message and not both.start(ANNA).has_failed
    assert not both.start_event(KARI).has_failed and both.start(KARI).message == f"{KARI} is on the list People to Leave Out."


def test_the_player_changes_the_drives_for_both_at_once(both: WorldWithBoth):
    """Stories and events are only drawn from what the player left ticked, without loading anything again"""
    no_new_ones(both)
    both.day(10)
    drives = StoryDrives(StoryTables(both.folders))
    shipped = [drive.id for drive in drives.items()]
    added = [drives.add(name, f"They love {name}.") for name in ("Cheese", "Bread")]
    drives.change(shipped[0], name="Gold", sentence="They want gold.")
    for drive_id in shipped[1:]:
        drives.set_used(drive_id, False)
    assert not both.start(ANNA).has_failed and not both.start_event(KARI).has_failed
    with both.store.reading() as stories, both.events.store(WORLD_ID).reading() as events:
        for item in (stories.stories[-1], events.events[-1]):
            assert {(drive.id, drive.name) for drive in item.drives_drawn} == {(shipped[0], "Gold"), *((drive.id, drive.name) for drive in added)}


def test_a_drive_of_an_event_can_be_used_by_a_story_at_once(both: WorldWithBoth):
    both.day(10)
    with both.store.reading() as stories, both.events.store(WORLD_ID).reading() as events:
        assert len(stories.drives_used) == len(events.drives_used) == 1


def test_the_prompts_and_numbers_are_separate(both: WorldWithBoth):
    both.config.world_events_creation_prompt = both.config.world_events_creation_prompt.replace("## Core Task", "## My Events")
    both.config.world_stories_creation_prompt = both.config.world_stories_creation_prompt.replace("## Core Task", "## My Stories")
    both.config.world_events_people, both.config.world_stories_people_new = 1, 6
    both.day(10)
    assert "## My Events" in both.event_writer.prompts[0] and "## My Stories" not in both.event_writer.prompts[0] and "are up to 1 people" in both.event_writer.prompts[0]
    assert "## My Stories" in both.writer.prompts[0] and "## My Events" not in both.writer.prompts[0] and "are up to 6 people" in both.writer.prompts[0]


def test_the_pause_of_one_does_not_hold_up_the_other(both: WorldWithBoth):
    both.config.world_stories_pause_minutes, both.config.world_events_pause_minutes = 60, 0
    for day in (10, 11, 12):
        both.day(day)
    assert len(both.all[0].steps) == 1 and [event.day for event in both.all_events] == [10, 11, 12]


def test_a_broken_file_of_one_does_not_reach_the_other(both: WorldWithBoth):
    with_anna_in_both(both)
    path = both.events.store(WORLD_ID).path
    assert path.endswith(EVENTS_FILE) and both.store.path.endswith(STORIES_FILE)
    with open(path, "w", encoding="utf-8") as f:
        f.write("{")
    both.start_again()
    both.day(13)
    assert not both.all_events and len(both.story.steps) == 4
    both.start_event(KARI)
    assert [event.number for event in both.all_events] == [2]


# --- What goes wrong in one of them ---

@pytest.mark.parametrize("answer", [ConnectionError("down"), "", "nonsense"])
def test_the_service_of_one_fails(both: WorldWithBoth, answer):
    both.writer.answer_next(answer, answer)
    both.day(10)
    assert not both.all and len(both.all_events) == 1
    both.writer.next_answers.clear() # A service that is down is asked only once
    both.event_writer.answer_next(answer, answer)
    both.day(11)
    assert len(both.all) == 1 and len(both.all_events) == 1


def test_an_error_inside_one_does_not_stop_the_other(both: WorldWithBoth, monkeypatch):
    monkeypatch.setattr(type(both.stories), "_go_on", lambda *_: 1 / 0)
    both.day(10)
    assert not both.all and len(both.all_events) == 1


# --- Taking turns ---

@pytest.fixture
def threaded(both: WorldWithBoth) -> WorldWithBoth:
    """Each on a background thread of its own, as in the game"""
    both.runs_in_background = True
    both.start_again()
    return both


def wait_for(condition, seconds: float = 10) -> bool:
    end = time.time() + seconds
    while not condition() and time.time() < end:
        time.sleep(0.01)
    return condition()


def idle(both: WorldWithBoth) -> bool:
    return all(feature.wait_until_idle(20) for feature in both.features)


def test_only_one_writes_at_a_time_and_the_second_knows_what_the_first_wrote(threaded: WorldWithBoth):
    both = threaded
    both.only_buttons()
    both.answer_questions(both.send_day(10))
    assert idle(both)
    is_writing, go_on = threading.Event(), threading.Event()

    def wait():
        both.writer.while_asking = None
        is_writing.set()
        go_on.wait(10)
    both.writer.while_asking = wait
    both.stories.start_story(WORLD_ID, both.person(ANNA))
    assert is_writing.wait(10)
    job = both.events.start_event(WORLD_ID, both.person(ANNA))
    assert wait_for(lambda: both.events.activity == "Waiting until something else has been written")
    assert not both.event_writer.prompts and not job.is_done
    go_on.set()
    assert idle(both) and not job.has_failed
    assert f"{ANNA} remembers 1." in both.event_writer.prompts[0]


def test_the_messages_of_the_game_never_wait_for_the_turn(threaded: WorldWithBoth):
    both = threaded
    is_writing, go_on = threading.Event(), threading.Event()

    def wait():
        both.event_writer.while_asking = None
        is_writing.set()
        go_on.wait(20)
    both.config.world_stories_enabled = False
    both.event_writer.while_asking = wait
    both.answer_questions(both.send_day(10))
    assert is_writing.wait(10)
    both.config.world_stories_enabled = True
    started_at = time.time()
    both.answer_questions(both.send_day(11))
    both.talk_to(ANNA)
    both.save_talk(ANNA)
    both.answer_questions(both.send_day(10))
    assert time.time() - started_at < 3
    go_on.set()
    assert idle(both)


def test_many_things_at_once(threaded: WorldWithBoth):
    """Days, older saves, conversations, buttons and changes from several threads: nobody waits forever, and the memories fit in the end"""
    both = threaded
    both.config.world_stories_most_steps = 60
    both.config.world_events_at_once = 2
    both.config.world_stories_pause_minutes = both.config.world_events_pause_minutes = 0
    both.answer_questions(both.send_day(10))
    assert idle(both)
    errors: list[Exception] = []

    def run(work):
        try:
            for number in range(12):
                work(number)
                time.sleep(0.01)
        except Exception as e:
            errors.append(e)

    def days(number):
        both.answer_questions(both.send_day([11, 12, 13, 11, 12, 13, 14, 15, 12, 16, 17, 18][number]))

    def talks(_):
        both.talk_to(ANNA)
        both.join_talk("Bjorn Oakhand")
        time.sleep(0.01)
        for feature in both.features:
            feature.conversation_ended()

    def buttons(number):
        both.events.start_event(WORLD_ID, both.person([KARI, "Freya Stone", "Hilde Marsh"][number % 3]))
        if number % 4 == 0:
            both.events.write_event_again(WORLD_ID, 1)

    def changes(_):
        both.event_editor.events(WORLD_ID)
        both.editor.stories(WORLD_ID)
    threads = [threading.Thread(target=run, args=(work,)) for work in (days, talks, buttons, changes)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(40)
        assert not thread.is_alive()
    assert not errors and idle(both)
    for event in both.all_events:
        for person in event.people():
            assert (event.number in both.events_in_memory(person.name)) != event.is_waiting
    for story in both.all:
        for person in story.people():
            assert both.steps_in_memory(person.name, story.number) == [number for number, step in enumerate(story.steps, start=1) if step.entry_of(person) and not step.is_waiting]


def test_a_shared_parent_and_no_knowledge_of_each_other():
    """What only one of them can do is in no shared part"""
    from src.world_events.world_events import WorldEvents
    from src.world_stories.world_stories import WorldStories
    assert issubclass(WorldEvents, DailyWork) and issubclass(WorldStories, DailyWork) and not issubclass(WorldEvents, WorldStories)
    assert not hasattr(DailyWork, "write_next_step") and not hasattr(DailyWork, "start_event") and not hasattr(WorldEvents, "write_next_step")
