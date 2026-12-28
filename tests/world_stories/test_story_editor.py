"""Changing a story by hand"""
import pytest

from src.world_stories.editable_list import ChangeRefused
from src.world_stories.story import GONE
from tests.world_stories.story_world import WORLD_ID, World, names_in, section

ANNA = "Anna Longhair"


def test_changed_texts_are_in_every_later_request(world: World):
    story = world.with_story(steps=2)
    other = story.others[0].person
    editor = world.editor
    editor.change_title(WORLD_ID, 1, "  My\n Title ")
    editor.change_form(WORLD_ID, 1, "goal", "to find the lost sword")
    editor.change_other(WORLD_ID, 1, other, "wants", "to sell the lost sword")
    editor.change_step(WORLD_ID, 1, 2, "Anna went to the lake.")
    editor.change_memory(WORLD_ID, 1, 2, world.person(ANNA), "Anna saw the lake.")
    world.day(12)
    prompt = world.writer.prompts[-1]
    assert "Goal: to find the lost sword" in prompt and "- What they want: to sell the lost sword" in prompt
    assert "What happened: Anna went to the lake." in section(prompt, "## What Has Happened So Far")
    assert "- Anna saw the lake." in section(prompt, "## People in the Story")
    assert world.story.title == "My Title"


def test_a_changed_entry_changes_nothing_else_in_the_memories(world: World):
    world.with_story(steps=1)
    world.conversation(ANNA)
    world.day(11)
    before = world.memories(ANNA)
    assert world.editor.change_memory(WORLD_ID, 1, 1, world.person(ANNA), "New\n\ntext.") == ""
    assert world.memories(ANNA) == before.replace(f"- {ANNA} remembers 1.", "- New text.")


def test_an_entry_the_player_changed_in_the_bio_editor_is_shown(world: World):
    world.with_story(steps=1)
    with open(world.memory_path(ANNA), "w", encoding="utf-8") as f:
        f.write("ts=5\n[Day 10]\n[Story 1, Step 1]\n- Written in the Bio Editor.\n\n")
    assert world.editor.story(WORLD_ID, 1).steps[0].memories[0].text == "Written in the Bio Editor."
    with open(world.memory_path(ANNA), "w", encoding="utf-8") as f:
        f.write("All gone.\n\n")
    assert world.editor.story(WORLD_ID, 1).steps[0].memories[0].state == GONE
    assert "have been shortened" in world.editor.change_memory(WORLD_ID, 1, 1, world.person(ANNA), "Too late.")
    assert world.memories(ANNA).strip() == "All gone."


def test_changing_an_entry_during_a_conversation(world: World):
    world.with_story(steps=1)
    world.talk_to(ANNA)
    assert "as soon as the conversation is over" in world.editor.change_memory(WORLD_ID, 1, 1, world.person(ANNA), "Changed.")
    assert "Changed." not in world.memories(ANNA)
    assert world.editor.story(WORLD_ID, 1).steps[0].memories[0].text == "Changed."
    world.stories.conversation_ended()
    world.work()
    assert "- Changed." in world.memories(ANNA)


def test_a_change_of_a_step_that_waits(world: World):
    world.with_story(steps=3)
    world.day(10)
    world.editor.change_memory(WORLD_ID, 1, 3, world.person(ANNA), "Changed while it was hidden.")
    assert world.steps_in_memory(ANNA) == [1]
    world.day(12)
    assert "- Changed while it was hidden." in world.memories(ANNA)


def test_add_somebody_to_a_step(world: World):
    world.with_story(steps=2)
    assert world.editor.add_person(WORLD_ID, 1, 2, " kari HOOK ", "Kari saw it all.") == "Kari Hook"
    assert "- Kari saw it all." in world.memories("Kari Hook")
    world.day(12)
    assert "Kari Hook" in names_in(world.writer.prompts[-1], "## People in the Story")
    assert "is already in a story" in world.start("Kari Hook").message


def test_who_cannot_be_added(world: World):
    world.with_story(steps=1)
    world.start("Kari Hook")
    other_story_person = world.all[1].others[0].person.name
    world.game.add("Tim Young", voice_model="MaleChild")
    for name, reason in ((ANNA, "already part of this step"), (other_story_person, "already in a story"), ("Tim Young", "under eighteen"), ("Nobody", "nobody with this name"), ("", "nobody")):
        with pytest.raises(ChangeRefused, match=reason):
            world.editor.add_person(WORLD_ID, 1, 1, name, "text")
    with pytest.raises(ChangeRefused, match="can't be empty"):
        world.editor.add_person(WORLD_ID, 1, 1, "Leif Barrel", "  ")


def test_remove_somebody_from_a_step(world: World):
    story = world.with_story(steps=2)
    other = story.others[0].person
    world.editor.remove_person(WORLD_ID, 1, 2, other)
    assert world.steps_in_memory(other.name) == [1] and world.steps_in_memory(ANNA) == [1, 2]
    with pytest.raises(ChangeRefused, match="no longer part of this step"):
        world.editor.remove_person(WORLD_ID, 1, 2, other)


def test_empty_texts_are_refused(world: World):
    before = world.with_story(steps=1).to_dict()
    editor = world.editor
    for change in (lambda: editor.change_title(WORLD_ID, 1, " "), lambda: editor.change_form(WORLD_ID, 1, "goal", ""), lambda: editor.change_step(WORLD_ID, 1, 1, "\n"),
                   lambda: editor.change_memory(WORLD_ID, 1, 1, world.person(ANNA), "")):
        with pytest.raises(ChangeRefused, match="can't be empty"):
            change()
    assert world.story.to_dict() == before


def test_changes_of_something_that_is_gone(world: World):
    world.with_story(steps=1)
    with pytest.raises(ChangeRefused, match="step no longer exists"):
        world.editor.change_step(WORLD_ID, 1, 4, "text")
    with pytest.raises(ChangeRefused, match="story no longer exists"):
        world.editor.change_title(WORLD_ID, 8, "text")
    assert world.editor.story(WORLD_ID, 8) is None


def test_the_list_of_stories(world: World):
    assert world.editor.stories(WORLD_ID) == [] and world.editor.last_message(WORLD_ID) == ""
    world.with_story(steps=1)
    world.start("Kari Hook")
    assert [story.number for story in world.editor.stories(WORLD_ID)] == [2, 1]
    world.editor.stories(WORLD_ID)[0].title = "changed copy"
    assert world.all[1].title != "changed copy"
