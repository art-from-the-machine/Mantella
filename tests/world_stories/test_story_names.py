"""People whom the game calls by another name than Mantella's character list: in a game that is not in English, or because of a mod that
renames them. The files with their memories are named after what the game calls them"""
import pytest

from src.world_stories.names_in_game import NamesInGame
from src.world_stories.story import GONE, WRITTEN, PersonRef
from tests.world_stories.story_world import WORLD_ID, World, section

ANNA, IN_GAME = "Anna Longhair", "Anna Langhaar"
KARI, KARI_IN_GAME = "Kari Hook", "Kari Haken" # From another hold, so the game is not asked about them before a step


def joins(name: str):
    """In the answer with the next step, somebody nobody had suggested takes part as well"""
    def change(answer):
        for version in answer["versions"]:
            version["people"].append(name)
    return change


def with_kari(world: World) -> None:
    """Kari takes part in step 2, and Mantella doesn't know yet what the game calls them"""
    world.with_story(steps=1)
    world.is_like(KARI, game_name=KARI_IN_GAME)
    world.writer.answer_next(joins(KARI))
    world.day(11)
    assert KARI in {person.name for person in world.story.people()} and KARI not in world.asked


def of_story(world: World, name: str) -> list[int]:
    return [step for _, step in world.entries_in_files().get(name, [])]


# --- Older saves and buttons ---

@pytest.mark.parametrize("is_restarted", [False, True])
def test_an_older_save_takes_the_later_steps_out_of_the_right_file(world: World, is_restarted):
    world.is_like(ANNA, game_name=IN_GAME)
    world.with_story(steps=4)
    assert of_story(world, IN_GAME) == [1, 2, 3, 4]
    if is_restarted:
        world.start_again()
    world.day(10)
    assert of_story(world, IN_GAME) == [1] and ANNA not in world.entries_in_files()
    world.day(13)
    assert of_story(world, IN_GAME) == [1, 2, 3, 4] and ANNA not in world.entries_in_files()
    assert all(entry.state == WRITTEN for step in world.story.steps for entry in step.memories)


def test_an_older_save_does_not_make_mantella_forget_a_name(world: World):
    world.is_like(ANNA, game_name=IN_GAME)
    world.with_story(steps=2)
    world.day(10)
    world.send_day(11) # The game doesn't answer the questions about people any more
    world.time += 100
    world.work()
    assert of_story(world, IN_GAME) == [1, 2] and ANNA not in world.entries_in_files()


def test_rewind_and_delete_after_an_older_save(world: World):
    world.is_like(ANNA, game_name=IN_GAME)
    world.with_story(steps=4)
    world.day(12)
    world.stories.rewind(WORLD_ID, 1, 1)
    assert of_story(world, IN_GAME) == [1]
    world.day(11)
    world.stories.delete_story(WORLD_ID, 1)
    assert not world.entries_in_files()


def test_a_conversation_after_an_older_save_is_found_under_the_name_in_the_game(world: World):
    world.is_like(ANNA, game_name=IN_GAME)
    world.with_story(steps=3)
    world.day(10)
    world.conversation(ANNA)
    world.day(11)
    assert len(world.story.steps) == 2 and of_story(world, IN_GAME) == [1, 2]


# --- A name that Mantella learns later ---

def test_the_entries_move_when_the_game_says_another_name(world: World):
    with_kari(world)
    assert of_story(world, KARI) == [2] and KARI_IN_GAME not in world.entries_in_files()
    world.day(12)
    assert of_story(world, KARI_IN_GAME) == [2, 3] and KARI not in world.entries_in_files()
    about_kari = section(world.writer.prompts[-1], f"### {KARI}")
    assert "Kari Hook remembers 2." in about_kari # What step 2 was for them
    world.day(10)
    assert KARI_IN_GAME not in world.entries_in_files() and KARI not in world.entries_in_files()
    world.day(12)
    assert of_story(world, KARI_IN_GAME) == [2, 3] and KARI not in world.entries_in_files()


@pytest.mark.parametrize("is_joining", [False, True])
def test_the_entries_move_before_a_conversation_reads_the_memories(world: World, is_joining):
    with_kari(world)
    if is_joining:
        world.talk_to("Leif Barrel")
        world.stories.joined_conversation([world.in_game(KARI)])
    else:
        world.talk_to(KARI)
    assert of_story(world, KARI_IN_GAME) == [2] and KARI not in world.entries_in_files()
    world.end_talk(KARI)
    world.day(12)
    assert of_story(world, KARI_IN_GAME) == [2, 3]


def test_a_name_from_an_earlier_conversation_counts_for_the_first_entry(world: World):
    world.day(9)
    world.is_like(KARI, game_name=KARI_IN_GAME)
    world.conversation(KARI)
    world.stories.delete_story(WORLD_ID, 1)
    with_kari(world)
    assert of_story(world, KARI_IN_GAME) == [2] and KARI not in world.entries_in_files()


def test_a_name_that_becomes_known_while_an_older_save_hides_the_step(world: World):
    with_kari(world)
    world.day(10)
    world.talk_to(KARI) # Doesn't count as a conversation yet, as it isn't saved
    world.stories.conversation_ended()
    world.day(11)
    assert of_story(world, KARI_IN_GAME) == [2] and KARI not in world.entries_in_files()


def test_a_mod_that_renames_somebody_in_the_middle_of_a_story(world: World):
    world.with_story(steps=2)
    path = world.memory_path(ANNA)
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace("Anna Longhair remembers 2.", "Changed by the player.") + "ts=1\nSomething else.\n\n")
    world.is_like(ANNA, game_name=IN_GAME)
    world.day(12)
    assert of_story(world, IN_GAME) == [1, 2, 3] and ANNA not in world.entries_in_files()
    assert "Changed by the player." in world.memories(ANNA)
    assert world.all_memories()["Anna Longhair_summary_1.txt"].strip() == "ts=1\nSomething else." # Everything else stays where it was


def test_an_entry_that_is_not_there_any_more_does_not_move(world: World):
    world.with_story(steps=2)
    path = world.memory_path(ANNA)
    with open(path, "w", encoding="utf-8") as f:
        f.write("ts=1\nEverything in short.\n\n")
    world.is_like(ANNA, game_name=IN_GAME)
    world.day(12)
    assert of_story(world, IN_GAME) == [3]
    assert [world.story.steps[step].entry_of(world.person(ANNA)).state for step in range(3)] == [GONE, GONE, WRITTEN]


def test_a_move_that_fails_is_tried_again(world: World, monkeypatch):
    world.with_story(steps=1)
    world.is_like(ANNA, game_name=IN_GAME)

    def fails(*_, **__):
        raise PermissionError("in use")
    monkeypatch.setattr("src.world_stories.story_memories.MemoryFile.add", fails)
    world.day(11)
    monkeypatch.undo()
    world.day(12)
    assert of_story(world, IN_GAME) == [1, 2, 3] and ANNA not in world.entries_in_files()


def test_a_deleted_story_leaves_the_file_of_the_old_name(world: World):
    """It was deleted during a conversation, so its entries go when that is over, and by then somebody has another name"""
    world.with_story(steps=2)
    world.talk_to(ANNA)
    world.stories.delete_story(WORLD_ID, 1)
    assert of_story(world, ANNA) == [1, 2]
    world.is_like(ANNA, game_name=IN_GAME)
    world.talk_to(ANNA) # Mantella has missed the end of the first one
    world.stories.conversation_ended()
    world.work()
    assert not world.entries_in_files()


# --- Which name counts ---

def test_the_name_from_nearby_counts_more_than_the_one_from_far_away_and_a_conversation_the_most():
    names, anna, in_game = NamesInGame(), PersonRef("Anna", "00A001", "00B001"), "Anna the Bold"
    assert names.name_of(anna) == "" and names.ref_id_of(anna) == "00B001"
    names.learn_from_answer(anna, "Anna", "", is_nearby=False)
    names.learn_from_answer(anna, in_game, "00B001", is_nearby=True)
    names.learn_from_answer(anna, "Anna", "", is_nearby=False)
    names.learn_from_answer(anna, "", "", is_nearby=False) # The game doesn't know them now
    assert names.name_of(anna) == in_game
    talking = [PersonRef("Anna the Old 2", "00A001", "00B001")]
    assert names.is_news(talking)
    names.learn_from_conversation(talking)
    assert not names.is_news(talking)
    names.learn_from_answer(anna, in_game, "00B001", is_nearby=True)
    assert names.name_of(anna) == "Anna the Old" # Without the number for several people of the same name, like the memory file
    assert names.name_of(PersonRef("Bella", "00A001", "00B009")) == "" # A character of another mod can have the same base identifier


def test_somebody_without_both_identifiers_teaches_no_name():
    names = NamesInGame()
    assert not names.is_news([PersonRef("Anna", "00A001"), PersonRef("Anna", "", "00B001")])


def test_a_reference_identifier_from_the_game_finds_the_name_from_a_conversation():
    names, anna = NamesInGame(), PersonRef("Anna", "00A001")
    names.learn_from_conversation([PersonRef("Anna Rot", "00A001", "00B001")])
    assert names.name_of(anna) == ""
    names.learn_from_answer(anna, "Anna", "00B001", is_nearby=False)
    assert names.name_of(anna) == "Anna Rot" and names.ref_id_of(anna) == "00B001"
