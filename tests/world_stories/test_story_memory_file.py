"""The entries of stories inside a memory file, and what the rest of Mantella makes of them"""
from dataclasses import replace

import pytest

from src.remember.npc_folder import NpcFolder
from src.remember.summaries import build_memory_text, get_new_events, parse_summary_blocks
from src.world_stories.story_mark import has_story_mark, mark_line, read_mark, strip_story_marks
from src.world_stories.story_memories import MemoryFile, StoryMemories
from tests.world_stories.story_world import WORLD_ID, World

ANNA = "Anna Longhair"
OLD = "An old memory without a time.\n\nts=100\n[Day 1, noon]\nThey met.\n- A list with a line.\n\nts=300\n[Day 3, noon]\nThey met again.\n\n"


@pytest.fixture(params=["\n", "\r\n"], ids=["LF", "CRLF"])
def path(request, tmp_path) -> str:
    path = str(tmp_path / "Anna_summary_1.txt")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(OLD.replace("\n", request.param))
    return path


def read(path: str) -> str:
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def test_add_and_remove_leave_every_other_byte_alone(path):
    before = read(path)
    file = MemoryFile(path)
    file.add(7, 2, day=2, saved_at=200, text="In the middle.")
    line_end = "\r\n" if "\r\n" in before else "\n"
    assert read(path) == before.replace("ts=300", line_end.join(["ts=200", "[Day 2]", "[Story 7, Step 2]", "- In the middle.", "", "ts=300"]))
    file.add(7, 3, day=4, saved_at=400, text="At the end.")
    assert read(path).endswith(f"- At the end.{line_end}{line_end}")
    file.add(7, 3, day=4, saved_at=400, text="Not twice.")
    assert "Not twice." not in read(path)
    assert MemoryFile(path).remove(7, 2) == "In the middle." and MemoryFile(path).remove(7, 3) == "At the end."
    assert read(path) == before
    assert MemoryFile(path).remove(7, 3) is None


def test_change_an_entry(path):
    before = read(path)
    file = MemoryFile(path)
    file.add(7, 2, day=2, saved_at=200, text="Old text.")
    with_entry = read(path)
    assert file.change(7, 2, text="- New\ntext.") and read(path) == with_entry.replace("Old text.", "New text.")
    assert file.text_of(7, 2) == "New text."
    assert not file.change(8, 1, text="Nobody.")
    file.remove(7, 2)
    assert read(path) == before


def test_having_waited_in_vain_after_a_step_is_an_entry_of_its_own(path):
    """More than once after the same step. The next step has its own as well"""
    before = read(path)
    file = MemoryFile(path)
    file.add(7, 2, day=2, saved_at=200, text="The step.")
    file.add(7, 2, 1, day=3, saved_at=400, text="Once.")
    file.add(7, 2, 2, day=4, saved_at=500, text="Twice.")
    file.add(7, 3, day=5, saved_at=600, text="The next step.")
    assert [file.text_of(*numbers) for numbers in ((7, 2), (7, 2, 1), (7, 2, 2), (7, 3), (7, 3, 1))] == ["The step.", "Once.", "Twice.", "The next step.", None]
    assert "[Story 7, Step 2, Waiting 1]" in read(path) and file.newest_conversation() == 300
    file.change(7, 2, 1, text="Changed.")
    assert file.remove(7, 2) == "The step." and file.text_of(7, 2, 1) == "Changed." and file.text_of(7, 2, 2) == "Twice."
    for numbers in ((7, 2, 1), (7, 2, 2), (7, 3)):
        file.remove(*numbers)
    assert read(path) == before


def test_an_entry_the_player_changed_is_still_found(path):
    before = read(path)
    MemoryFile(path).add(7, 2, day=2, saved_at=200, text="Old text.")
    with open(path, "w", encoding="utf-8", newline="") as f:
        text = before.replace("ts=300", "ts=200\n[Day 2]\n[Story 7, Step 2]\nTwo lines\nof the player.\n\nts=300")
        f.write(text)
    assert MemoryFile(path).remove(7, 2) == "Two lines\nof the player."
    assert read(path) == before


def test_a_file_without_an_empty_line_at_the_end(tmp_path):
    path = str(tmp_path / "Anna_summary_1.txt")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write("ts=5\nNo end")
    MemoryFile(path).add(1, 1, day=1, saved_at=10, text="Text.")
    assert read(path) == "ts=5\nNo end\n\nts=10\n[Day 1]\n[Story 1, Step 1]\n- Text.\n\n"


def test_the_newest_conversation_ignores_stories(path):
    file = MemoryFile(path)
    file.add(1, 1, day=9, saved_at=900, text="Later.")
    assert file.newest_conversation() == 300
    assert MemoryFile(path + "x").newest_conversation() == 0


def test_the_mark():
    assert read_mark(mark_line(7, 12)) == (7, 12) and read_mark(" [Story 7, Step 2] ") == (7, 2)
    for text in ("[Story 7]", "x [Story 7, Step 2]", "[Story 7, Step 2] x", "[story 7, step 2]"):
        assert read_mark(text) is None
    text = "[Day 2]\n[Story 7, Step 2]\n- She said [Story 7, Step 2] aloud."
    assert strip_story_marks(text) == "[Day 2]\n- She said [Story 7, Step 2] aloud."
    assert has_story_mark(text) and not has_story_mark("[Day 2]\n- Nothing.")
    assert strip_story_marks("nothing here\n\n") == "nothing here\n\n"


def test_an_entry_is_no_meeting():
    """The updates of quests since the last meeting"""
    events = [(150, "Something happened.")]
    assert get_new_events([(100, "They met."), (200, "[Day 2]\n[Story 7, Step 2]\n- Text.")], events) == events
    assert get_new_events([(100, "They met."), (200, "[Day 2]\n- They met again.")], events) == []


def test_the_memory_text_has_no_mark():
    legacy, timed = parse_summary_blocks("ts=200\n[Day 2]\n[Story 7, Step 2]\n- Text.\n\n")
    text = build_memory_text(legacy, timed, [], dedupe_legacy=True)
    assert "- Text." in text and "[Story" not in text and "ts=" not in text


def test_the_folder_of_somebody_the_player_has_never_met(tmp_path):
    folder = NpcFolder(str(tmp_path))
    assert folder.path("W1", "Anna", "").endswith("/W1/Anna")
    (tmp_path / "W1" / "Anna - 00B001").mkdir(parents=True)
    assert folder.path("W1", "Anna", "").endswith("/W1/Anna - 00B001")
    (tmp_path / "W1" / "Anna - 00B002").mkdir()
    assert folder.path("W1", "Anna", "").endswith("/W1/Anna") # Nobody can say which one
    assert folder.path("W1", "Anna", "00B002").endswith("/W1/Anna - 00B002")


def test_the_newest_file_and_the_folder_of_an_entry(tmp_path):
    folder = tmp_path / "W1" / "Anna - 00B001"
    folder.mkdir(parents=True)
    (folder / "Anna_summary_1.txt").write_text("a")
    (folder / "Anna_summary_10.txt").write_text("b")
    (folder / "Anna_summary_9.txt").write_text("c")
    memories = StoryMemories(str(tmp_path))
    assert memories.file_of("W1", "Anna", "00B001").path.endswith("Anna_summary_10.txt")
    assert "Anna - 00B001" in memories.file_of("W1", "Anna", "00B009", "Anna - 00B001").path


# --- Memories that become too long ---

def shorten_at(world: World, words: int) -> None:
    world.summary_model.token_limit = 1000
    world.config.conversation_room = replace(world.config.conversation_room, shorten_memories=words / 1000)


def test_memories_that_are_too_long_are_shortened_after_an_entry(world: World):
    world.with_story(steps=1)
    shorten_at(world, 20)
    world.day(11)
    files = {name: text for name, text in world.all_memories().items() if ANNA in name}
    assert set(files) == {f"{ANNA}_summary_1.txt", f"{ANNA}_summary_2.txt"}
    assert "Everything in short." in files[f"{ANNA}_summary_2.txt"]
    assert not any("[Story " in prompt or "ts=" in prompt for prompt in world.summary_model.prompts)
    shorten_at(world, 900)
    world.day(12)
    second = world.all_memories()[f"{ANNA}_summary_2.txt"]
    assert "Everything in short." in second and "[Story 1, Step 3]" in second
    world.stories.delete_story(WORLD_ID, 1)
    assert "[Story" not in world.all_memories()[f"{ANNA}_summary_2.txt"]


def test_a_shorter_text_that_is_empty_loses_nothing(world: World):
    world.with_story(steps=1)
    shorten_at(world, 20)
    world.summary_model.change = lambda data: "   "
    before = world.memories(ANNA)
    world.day(11)
    assert set(name for name in world.all_memories() if ANNA in name) == {f"{ANNA}_summary_1.txt"}
    assert world.memories(ANNA).startswith(before)


def test_memories_that_change_while_they_are_shortened(world: World):
    world.with_story(steps=1)
    shorten_at(world, 20)

    def talk():
        world.summary_model.while_asking = None
        with open(world.memory_path(ANNA), "a", encoding="utf-8") as f:
            f.write("ts=9999999999\nJust now.\n\n")
    world.summary_model.while_asking = talk
    world.day(11)
    assert f"{ANNA}_summary_2.txt" not in world.all_memories()
    assert "Just now." in world.memories(ANNA)
