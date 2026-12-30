"""The entries of events inside a memory file, and what the rest of Mantella makes of them"""
from dataclasses import replace

import pytest

from src.remember.summaries import build_memory_text, get_new_events, parse_summary_blocks
from src.world_events.event_context import EventMemoryFile
from src.world_stories.story_mark import event_mark_line, has_story_mark, is_mark, read_event_mark, read_mark, strip_story_marks
from src.world_stories.story_memories import MemoryFile
from tests.world_events.event_world import ANNA, EventWorld
from tests.world_stories.test_story_memory_file import path, read  # noqa: F401 (fixture)


def test_add_and_remove_leave_every_other_byte_alone(path):  # noqa: F811
    before = read(path)
    file = EventMemoryFile(path)
    file.add(12, day=2, saved_at=200, text="In the middle.")
    line_end = "\r\n" if "\r\n" in before else "\n"
    assert read(path) == before.replace("ts=300", line_end.join(["ts=200", "[Day 2]", "[Event 12]", "- In the middle.", "", "ts=300"]))
    file.add(12, day=2, saved_at=200, text="Not twice.")
    assert "Not twice." not in read(path)
    assert file.has(12) and not file.has(1) and file.text_of(12) == "In the middle." and file.text_of(2) is None
    assert file.change(12, text="- New\ntext.") and not file.change(3, text="Nobody.") and "- New text." in read(path)
    assert EventMemoryFile(path).remove(12) == "New text." and EventMemoryFile(path).remove(12) is None
    assert read(path) == before


def test_stories_and_events_with_the_same_number_are_not_mixed_up(path):  # noqa: F811
    before = read(path)
    EventMemoryFile(path).add(7, day=2, saved_at=200, text="The event.")
    stories = MemoryFile(path)
    stories.add(7, 1, day=2, saved_at=210, text="The story.")
    assert EventMemoryFile(path).text_of(7) == "The event." and stories.text_of(7, 1) == "The story."
    assert EventMemoryFile(path).remove(7) == "The event." and MemoryFile(path).text_of(7, 1) == "The story."
    MemoryFile(path).remove(7, 1)
    assert read(path) == before


def test_neither_is_a_conversation(path):  # noqa: F811
    EventMemoryFile(path).add(1, day=9, saved_at=900, text="Later.")
    MemoryFile(path).add(1, 1, day=9, saved_at=950, text="Later still.")
    assert EventMemoryFile(path).newest_conversation() == MemoryFile(path).newest_conversation() == 300


def test_the_mark():
    assert read_event_mark(event_mark_line(12)) == 12 and read_event_mark(" [Event 7] ") == 7
    for text in ("[Event]", "x [Event 7]", "[Event 7] x", "[event 7]", "[Event 7, Step 1]", "[Story 7, Step 2]"):
        assert read_event_mark(text) is None
    assert is_mark("[Event 7]") and is_mark("[Story 7, Step 2]") and read_mark("[Event 7]") is None
    text = "[Day 2]\n[Event 7]\n- She said [Event 7] aloud.\n\n[Day 3]\n[Story 1, Step 2]\n- More."
    assert strip_story_marks(text) == "[Day 2]\n- She said [Event 7] aloud.\n\n[Day 3]\n- More."
    assert has_story_mark("[Day 2]\n[Event 7]\n- Text.")


def test_an_event_is_no_meeting():
    """The updates of quests since the last meeting"""
    events = [(150, "Something happened.")]
    assert get_new_events([(100, "They met."), (200, "[Day 2]\n[Event 7]\n- Text.")], events) == events


def test_the_memory_text_for_a_conversation_has_no_mark():
    legacy, timed = parse_summary_blocks("ts=200\n[Day 2]\n[Event 7]\n- Text.\n\n")
    text = build_memory_text(legacy, timed, [], dedupe_legacy=True)
    assert "- Text." in text and "[Event" not in text and "ts=" not in text


def test_memories_that_are_too_long_are_shortened_after_an_event(world: EventWorld):
    world.with_event()
    world.summary_model.token_limit = 1000
    world.config.conversation_room = replace(world.config.conversation_room, shorten_memories=12 / 1000)
    world.with_event(day=11)
    files = {name: text for name, text in world.all_memories().items() if ANNA in name}
    assert set(files) == {f"{ANNA}_summary_1.txt", f"{ANNA}_summary_2.txt"} and "Everything in short." in files[f"{ANNA}_summary_2.txt"]
    assert world.summary_model.prompts and not any("[Event " in prompt or "ts=" in prompt for prompt in world.summary_model.prompts)
    world.config.conversation_room = replace(world.config.conversation_room, shorten_memories=900 / 1000)
    world.with_event(day=12)
    second = world.all_memories()[f"{ANNA}_summary_2.txt"]
    assert "Everything in short." in second and "[Event 3]" in second
    world.delete(3)
    assert "[Event" not in world.all_memories()[f"{ANNA}_summary_2.txt"]


def test_shortening_waits_for_the_people_in_the_conversation(world: EventWorld):
    world.only_buttons()
    world.day(10)
    shortened: list[tuple[str, bool]] = []
    world.rememberer.shorten_memories_if_too_long = lambda name, path, may_save: shortened.append((name, may_save()))
    world.talk_to(ANNA)
    world.start(ANNA)
    assert shortened and all(name != ANNA and may_save for name, may_save in shortened)
    world.end_talk(ANNA)
    assert (ANNA, True) in shortened


@pytest.mark.parametrize("counts_days", [True, False])
def test_every_memory_shows_its_day_whatever_is_set_for_conversations(world: EventWorld, counts_days):
    world.config.memory_times_count_days = counts_days
    world.with_events((10, ANNA), (11, ANNA))
    assert "[Day 10]" in world.writer.prompts[-1]
