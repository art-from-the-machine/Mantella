"""What an older save does to the stories and to people's memories"""
import json

import pytest

from src.quest_tags.conditions import CheckList
from src.quest_tags.history import write_json
from src.ui import world_stories_rows as rows
from src.world_stories.story import MAIN_DIED, MAIN_GONE, WAITING
from tests.world_stories.story_world import WORLD_ID, World


def test_going_back_removes_exactly_the_later_entries_and_no_step(world: World):
    world.config.world_stories_at_once = 0
    world.day(9)
    world.conversation("Anna Longhair", text="An old conversation.")
    world.with_story(steps=1)
    early = world.all_memories()
    for day in (11, 12, 13):
        world.day(day)
    world.day(10)
    assert world.all_memories() == early
    assert len(world.story.steps) == 4
    assert [step.is_waiting for step in world.story.steps] == [False, True, True, True]


def test_going_back_and_forward_gives_the_same_memories_without_a_request(world: World):
    world.with_story(steps=5)
    late, requests = world.all_memories(), world.requests
    world.day(11)
    for day in (12, 13, 14):
        world.day(day)
    assert world.all_memories() == late
    assert world.requests == requests
    world.day(12)
    world.day(14) # All at once
    assert world.all_memories() == late and world.requests == requests
    world.day(15)
    assert len(world.story.steps) == 6


def test_going_back_before_the_beginning_of_a_story(world: World):
    world.with_story(steps=2)
    late = world.all_memories()
    world.day(5)
    assert not world.all_memories()
    assert not world.story.is_over()
    world.day(11)
    assert world.all_memories() == late


def test_a_changed_entry_comes_back_with_the_changed_text(world: World):
    world.with_story(steps=3)
    with open(world.memory_path("Anna Longhair"), encoding="utf-8", newline="") as f:
        text = f.read()
    with open(world.memory_path("Anna Longhair"), "w", encoding="utf-8", newline="") as f:
        f.write(text.replace("Anna Longhair remembers 3.", "The player wrote this."))
    late = world.memories("Anna Longhair")
    world.day(10)
    assert "The player wrote this." not in world.memories("Anna Longhair")
    world.day(12)
    assert world.memories("Anna Longhair") == late


def test_an_entry_the_player_deleted_does_not_come_back(world: World):
    world.with_story(steps=2)
    path = world.memory_path("Anna Longhair")
    blocks = world.memories("Anna Longhair").replace("\r\n", "\n").strip().split("\n\n")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(blocks[0] + "\n\n")
    world.day(10)
    world.day(11)
    assert world.steps_in_memory("Anna Longhair") == [1]


def test_a_conversation_after_going_back_removes_the_later_steps(world: World):
    world.with_story(steps=4)
    world.day(11)
    world.conversation("Anna Longhair")
    world.day(12)
    story = world.story
    assert [step.day for step in story.steps] == [10, 11, 12]
    assert len(world.writer.prompts) == 5 # Step 3 was written anew
    assert "They talked about the weather." in world.writer.prompts[-1]


def test_a_conversation_with_somebody_else_changes_nothing(world: World):
    story = world.with_story(steps=3)
    stranger = "Kari Hook"
    assert stranger not in {person.name for person in story.people()}
    requests = world.requests
    world.day(10)
    world.conversation(stranger)
    world.day(12)
    assert world.requests == requests and len(world.story.steps) == 3


def test_a_conversation_before_going_back_does_not_count(world: World):
    world.with_story(steps=3)
    world.conversation("Anna Longhair")
    requests = world.requests
    world.day(10)
    world.day(12)
    assert world.requests == requests


def test_a_later_story_that_shares_somebody_is_deleted_too(world: World):
    world.config.world_stories_most_steps = 2
    world.with_story(steps=2)
    assert world.story.is_over()
    world.day(12)
    world.start("Anna Longhair")
    world.start("Kari Hook") # Somebody from another hold, so nobody is shared
    assert len(world.all) == 3
    world.day(10)
    world.conversation("Anna Longhair")
    world.day(11)
    assert [story.main.name for story in world.all] == ["Anna Longhair", "Kari Hook"]
    assert not world.steps_in_memory("Anna Longhair", story=2)


def test_a_finished_later_story_is_deleted_too(world: World):
    """It began because the first one was over. That ending may not come again"""
    world.config.world_stories_most_steps = 2
    world.with_story(steps=2)
    world.day(12)
    world.start("Anna Longhair")
    world.day(13)
    assert [story.is_over() for story in world.all] == [True, True] and world.steps_in_memory("Anna Longhair", story=2) == [1, 2]
    first, second = ({person.name for person in story.people()} for story in world.all)
    world.day(10)
    world.conversation(min(first - second)) # Only the first story changes by itself
    world.day(14)
    assert [story.number for story in world.all] == [1] and not world.steps_in_memory("Anna Longhair", story=2)


def test_an_older_save_drops_a_check_that_has_not_started(world: World):
    world.with_story(steps=2)
    requests = world.requests
    world.answer_questions(world.send_day(12))
    world.answer_questions(world.send_day(11)) # Before anything was written
    world.work()
    assert world.requests == requests and len(world.story.steps) == 2
    world.day(12)
    assert [step.day for step in world.story.steps] == [10, 11, 12]


def test_a_later_story_still_takes_up_a_place(world: World):
    world.config.world_stories_additional = 0
    world.day(10)
    world.day(8)
    world.day(9)
    assert len(world.all) == 1


def test_a_step_with_somebody_who_is_dead_now_is_written_anew(world: World):
    story = world.with_story(steps=3)
    other = story.others[0].person.name
    world.day(10)
    world.is_like(other, dead=True)
    world.day(11)
    assert [step.day for step in world.story.steps] == [10, 11]
    assert len(world.writer.prompts) == 4
    assert f"- {other} has died." in world.writer.prompts[-1]
    assert world.steps_in_memory(other) == [1]


def test_a_step_does_not_come_back_with_another_quest_outcome(world: World):
    world.game.quest_check_list = CheckList({"dragonsreach": {1: "getstage MQ101 = 10", 2: "getstage MQ101 = 20"}})
    world.game.set("Anna Longhair", "tags", "whiterun,bannered_mare,dragonsreach")
    world.quest("dragonsreach", 1)
    world.with_story(steps=2)
    requests = world.requests
    world.day(10)
    world.day(11)
    assert world.requests == requests # The same as before
    world.day(10)
    world.quest("dragonsreach", 2)
    world.day(11)
    assert world.requests == requests + 2


def test_a_step_with_somebody_who_is_not_in_the_game_any_more(world: World):
    story = world.with_story(steps=2)
    other = story.others[0].person.name
    world.day(10)
    world.is_like(other, exists=False)
    world.day(11)
    assert world.steps_in_memory(other) == [1]


def test_an_entry_in_shortened_memories_is_not_added_again(world: World):
    world.with_story(steps=2)
    path = world.memory_path("Anna Longhair")
    with open(path.replace("_1.txt", "_2.txt"), "w", encoding="utf-8") as f:
        f.write("Everything in short.\n\n")
    world.day(10)
    world.day(11)
    with open(path.replace("_1.txt", "_2.txt"), encoding="utf-8") as f:
        assert f.read() == "Everything in short.\n\n"
    assert world.steps_in_memory("Anna Longhair") == [1, 2] # The old file is left alone


def test_going_back_works_while_the_feature_is_off(world: World):
    world.with_story(steps=3)
    late = world.all_memories()
    world.config.world_stories_enabled = False
    world.day(11)
    assert world.steps_in_memory("Anna Longhair") == [1, 2]
    world.day(12)
    assert world.all_memories() == late


def test_going_back_is_noticed_at_the_start_of_a_conversation(world: World):
    world.with_story(steps=3)
    world.time += 100
    world.stories.conversation_starts(WORLD_ID, 10) # The message of the game was lost
    assert world.steps_in_memory("Anna Longhair") == [1]


def test_a_later_day_at_the_start_of_a_conversation_writes_nothing(world: World):
    world.with_story(steps=1)
    requests = world.requests
    world.conversation("Anna Longhair", day=11)
    assert world.requests == requests
    world.day(11)
    assert len(world.story.steps) == 2


def test_an_answer_from_before_an_older_save_is_thrown_away(world: World):
    world.with_story(steps=2)

    def load_save():
        world.writer.while_asking = None
        world.answer_questions(world.send_day(10))
    world.writer.while_asking = load_save
    world.day(12)
    assert [step.day for step in world.story.steps] == [10, 11]
    assert world.steps_in_memory("Anna Longhair") == [1]
    world.day(11)
    assert world.steps_in_memory("Anna Longhair") == [1, 2]


def test_going_back_to_the_day_of_a_waiting_check_during_a_conversation(world: World):
    world.with_story(steps=3)
    world.talk_to("Anna Longhair")
    world.answer_questions(world.send_day(10))
    assert world.steps_in_memory("Anna Longhair") == [1, 2, 3] # The memories of somebody in a conversation don't change
    world.stories.conversation_ended()
    world.work()
    assert world.steps_in_memory("Anna Longhair") == [1]


def test_the_death_of_the_main_person_ends_a_story_until_an_older_save(world: World):
    world.with_story(steps=2)
    world.is_like("Anna Longhair", dead=True)
    requests = world.requests
    world.day(12)
    story = world.story
    assert story.is_over() and story.cut_short_reason == MAIN_DIED and story.end_day() == 12
    assert "Anna Longhair has died" in world.message and world.requests == requests
    world.is_like("Anna Longhair", dead=False)
    world.day(11)
    assert not world.story.is_over()
    world.day(12)
    assert len(world.story.steps) == 3


def test_a_main_person_who_left_the_game_ends_a_story(world: World):
    world.with_story(steps=1)
    world.is_like("Anna Longhair", exists=False)
    world.day(11)
    assert world.story.cut_short_reason == MAIN_GONE


def test_loading_two_older_saves_one_after_the_other(world: World):
    world.with_story(steps=5)
    late, requests = world.all_memories(), world.requests
    world.day(13)
    world.day(11)
    world.day(10)
    assert world.steps_in_memory("Anna Longhair") == [1]
    for entry in world.story.steps[4].memories:
        assert entry.state == WAITING
    world.day(14)
    assert world.all_memories() == late and world.requests == requests


def test_an_older_save_after_the_ending(world: World):
    world.config.world_stories_most_steps = 3
    world.with_story(steps=3)
    assert world.story.is_over()
    world.day(11)
    assert not world.story.is_over()
    requests = world.requests
    world.day(12)
    assert world.story.is_over() and world.requests == requests


@pytest.mark.parametrize("status", ["goal reached", "goal not reached"])
def test_a_story_that_was_saved_with_one_of_the_old_endings(world: World, status):
    """Until there was only one ending, it also said whether the goal was reached"""
    world.config.world_stories_most_steps = 3
    world.with_story(steps=3)
    with open(world.store.path, encoding="utf-8") as f:
        data = json.load(f)
    data["stories"][0]["steps"][2]["status"] = status
    write_json(world.store.path, data)
    world.start_again()
    assert world.story.is_over() and world.story.steps[2].status == status
    assert rows.state_text(world.story, 12) == "Ended on Day 12 (today)"
    assert rows.result_name(3, world.story.steps[2], world.results()) == "The ending"
    requests, memories = world.requests, world.all_memories()
    world.day(20)
    assert world.requests == requests and len(world.story.steps) == 3
    world.day(11)
    assert not world.story.is_over()
    world.day(12)
    assert world.story.is_over() and world.requests == requests and world.all_memories() == memories


def test_plot_twists_after_an_older_save(world: World):
    """Only the steps that stay are counted, and there are never more than the limit allows"""
    results = world.results()
    results.set_used("failure", False)
    world.config.world_stories_most_steps = 12
    world.with_story(steps=1)
    for round_ in range(3):
        for day in range(11, 20):
            world.day(day)
        assert [step.result_id for step in world.story.steps].count("plot_twist") <= 2
        world.day(12)
        world.conversation("Anna Longhair")
