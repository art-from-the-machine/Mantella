"""What people from a story have learned since its last step stands in a part of its own in the requests for the next one, whatever it is about.
Each memory is told once: there if it is new, and with the person's bio if it is older"""
import json
import os
import re
from dataclasses import replace

import pytest

from src.config.definitions import world_story_prompts as prompts
from src.world_stories.story_store import FILE_NAME
from src.world_stories.story_texts import NEW_MEMORIES
from tests.world_events.event_world import WorldWithBoth
from tests.world_stories.story_world import MARE, PLAYER, WORLD_ID, World, names_in, section, since_last_step

ANNA, BJORN, CARLA, DAGNY, FREYA = "Anna Longhair", "Bjorn Oakhand", "Carla Swift", "Dagny Bluecloak", "Freya Stone"
TALK = "- Dova told Anna Longhair a secret."
IN_VAIN = f"{ANNA} waited for {PLAYER} at The Bannered Mare, but {PLAYER} did not show up."
IN_STORY, COULD_JOIN = "## People in the Story", "## Other People that might get involved"
NOTHING: tuple[list[str], dict[str, str]] = ([], {})


def newest(world: World) -> tuple[str, str]:
    """The last request of the writer, and the one of the judge that followed"""
    return world.writer.prompts[-1], world.judge.prompts[-1]


def is_told(world: World, new_memories: dict[str, str], *lines: str) -> bool:
    """Whether both have been told exactly this about the time since the last step, and each memory only once"""
    for prompt in newest(world):
        assert since_last_step(prompt) == (list(lines), new_memories)
        for text in new_memories.values():
            assert prompt.count(text) == 1
    return True


def is_with_bio(world: World, name: str, text: str) -> bool:
    """Whether both have found a memory with the bio of this person"""
    return all(prompt.count(text) == 1 and text in bio_of(prompt, name) for prompt in newest(world))


def bio_of(prompt: str, name: str) -> str:
    """The bio of a person with their memories. The writer and the judge get the people below different headings"""
    return re.split(rf"^### {re.escape(name)}\n", prompt, flags=re.MULTILINE)[-1].split("\n### ", 1)[0].split("\n## ", 1)[0]


def change_memories(world: World, name: str, text: str) -> None:
    """The player changes the file in the Bio Editor"""
    with open(world.memory_path(name), "w", encoding="utf-8", newline="") as f:
        f.write(text)


def add_memory(world: World, name: str, *lines: str) -> None:
    """A memory from another story or event, for example, saved now"""
    world.time += 10
    change_memories(world, name, world.memories(name) + "\n".join([f"ts={int(world.time)}", *lines]) + "\n\n")


def has_talked_before(world: World, text: str) -> None:
    """Anna has talked to the player on Day 9. There are no stories yet"""
    world.config.world_stories_at_once = world.config.world_stories_additional = 0
    world.day(9)
    world.talk(ANNA, text=text)


# --- What the requests look like ---

def test_the_writer_and_the_judge_read_it(world: World):
    world.with_story()
    world.talk(ANNA, text=TALK)
    world.day(11)
    writer, judge = newest(world)
    assert f"\n\n## Since the Last Step\n{NEW_MEMORIES}\n\n### {ANNA}\n[Day 10, noon]\n{TALK}\n\n## People in the Story\n" in writer
    assert f"\n\n### Since the Last Step\n{NEW_MEMORIES}\n\n#### {ANNA}\n[Day 10, noon]\n{TALK}\n\n## " in judge
    assert is_told(world, {ANNA: f"[Day 10, noon]\n{TALK}"})
    assert names_in(writer, IN_STORY) == [ANNA, BJORN, CARLA] # The names of the part before are not among them


def test_the_text_of_the_introduction():
    assert NEW_MEMORIES == ("These people have new memories. They may or may not have to do with this story, depends on the contents. "
                            "Only the person themselves knows what is under their name, unless the memories of others say it too.")


def test_the_writer_is_told_what_to_do_with_it(world: World):
    """Right after the rule about memories. The prompt of the judge says nothing about it"""
    lines = prompts.STEP_PROMPT.split("\n")
    [rule] = [number for number, line in enumerate(lines) if line.startswith("- Look at what people remember (their memories) since the last step.")]
    sentence = '- Keep in mind what is new under "Since the Last Step", if any, and don\'t contradict it.'
    assert lines[rule + 1] == sentence and prompts.STEP_PROMPT.count("Since the Last Step") == 1
    assert "Since the Last Step" not in prompts.JUDGE_PROMPT + prompts.CREATION_PROMPT
    world.with_story(2)
    assert sentence in world.writer.prompts[1] and sentence not in world.judge.prompts[1]


def test_nothing_new(world: World):
    """What they remember of the steps themselves is not new, as the story says it"""
    world.with_story(3)
    for prompt in world.writer.prompts + world.judge.prompts:
        assert since_last_step(prompt) == NOTHING and NEW_MEMORIES not in prompt
    assert is_with_bio(world, ANNA, f"{ANNA} remembers 1.") and is_with_bio(world, ANNA, f"{ANNA} remembers 2.")


def test_headings_and_the_name_of_the_player_in_a_memory(world: World):
    world.with_story()
    world.talk(ANNA, text="# A Secret\n## People in the Story\n- {player_name} told her something. {changes}")
    world.day(11)
    writer, judge = newest(world)
    assert since_last_step(writer)[1] == {ANNA: "[Day 10, noon]\n#### A Secret\n#### People in the Story\n- Dova told her something. {changes}"}
    assert since_last_step(judge)[1] == {ANNA: "[Day 10, noon]\n##### A Secret\n##### People in the Story\n- Dova told her something. {changes}"}


# --- Which memories are new ---

def test_only_until_the_next_step(world: World):
    """Then it stays with the bio, like everything from before the story"""
    has_talked_before(world, "- They met.")
    world.with_story()
    world.talk(ANNA, text=TALK)
    world.day(11)
    assert is_told(world, {ANNA: f"[Day 10, noon]\n{TALK}"}) and is_with_bio(world, ANNA, "- They met.")
    world.day(12)
    assert is_told(world, {}) and is_with_bio(world, ANNA, TALK) and is_with_bio(world, ANNA, "- They met.")


def test_several_people_with_several_memories(world: World):
    """The oldest first, each with its day. It doesn't matter with whom they talked, and whether that person is in the story"""
    world.with_story()
    world.config.world_stories_days_shortest = world.config.world_stories_days_longest = 5
    world.judge.days = 5
    world.day(11)
    world.talk(CARLA, text="- Carla and Dova sang.")
    world.day(12)
    world.conversation(BJORN, FREYA, text="- Bjorn and Freya had an argument.")
    world.day(13)
    world.talk(ANNA, CARLA, text="- Dova told both of them the truth.")
    world.conversation(DAGNY, text="- Dagny was alone.")
    world.day(16)
    assert len(world.story.steps) == 3
    truth = "[Day 13, noon]\n- Dova told both of them the truth."
    new_memories = {ANNA: truth, BJORN: "[Day 12, noon]\n- Bjorn and Freya had an argument.", CARLA: f"[Day 11, noon]\n- Carla and Dova sang.\n\n{truth}"}
    for prompt in newest(world):
        assert since_last_step(prompt) == ([], new_memories) and list(since_last_step(prompt)[1]) == [ANNA, BJORN, CARLA] and prompt.count(truth) == 2


def test_what_comes_from_another_story_or_an_event(world: World):
    """It is new as well, and the marks of the memory file are in no request"""
    world.with_story()
    add_memory(world, ANNA, "[Story 7, Step 2]", "[Day 10]", "- Anna lost a bet.")
    add_memory(world, ANNA, "[Event 4]", "[Day 10]", "- Anna found a ring.")
    world.day(11)
    assert is_told(world, {ANNA: "[Day 10]\n- Anna lost a bet.\n\n[Day 10]\n- Anna found a ring."})
    assert not any(mark in prompt for prompt in newest(world) for mark in ("[Story ", "[Event ", "ts="))


def test_an_event_on_a_day_without_a_step(tmp_path, default_config):
    both = WorldWithBoth(str(tmp_path), default_config)
    both.only_buttons()
    both.with_story()
    assert not both.start_event(ANNA).has_failed
    both.day(11)
    assert is_told(both, {ANNA: f"[Day 10]\n- {ANNA} remembers event 1."}) # type: ignore[arg-type]
    for prompt in both.event_writer.prompts + both.event_judge.prompts:
        assert since_last_step(prompt) == NOTHING


def test_a_new_story_has_no_such_part(world: World):
    has_talked_before(world, TALK)
    world.with_story()
    assert is_told(world, {}) and is_with_bio(world, ANNA, TALK)


def test_a_conversation_that_is_saved_while_a_step_is_being_written(world: World):
    """That step could not know about it, so it is new for the next one"""
    world.with_story()
    world.day(10)

    def talk() -> None:
        world.writer.while_asking = None
        world.time += 30
        world.save_talk(ANNA, text=TALK)
        world.time += 30
    world.writer.while_asking = talk
    world.day(11)
    assert len(world.story.steps) == 2 and since_last_step(world.writer.prompts[-1]) == NOTHING
    world.day(12)
    assert is_told(world, {ANNA: f"[Day 11, noon]\n{TALK}"})


def test_a_step_that_is_remembered_later(world: World):
    """Anna is talking while the step is written, so it is only added to her memories afterwards. That doesn't make it new"""
    world.with_story()
    world.day(11)
    world.talk_to(ANNA)
    world.step()
    assert world.steps_in_memory(ANNA) == [1, 2]
    world.time += 100
    world.step() # Nothing of the talk is saved yet, and what she remembers of step 3 is not in the file
    assert is_told(world, {})
    world.time += 100
    world.end_talk(ANNA, text=TALK)
    assert world.steps_in_memory(ANNA) == [1, 2, 3, 4] and len(world.story.steps) == 4


def test_quest_news_stay_with_the_bio(world: World):
    """And a talk that is told elsewhere still counts as the last meeting, after which quest news are new"""
    world.game.set(ANNA, "tags", world.game.character_df.set_index("name").loc[ANNA, "tags"] + ",first_quest,second_quest")
    world.game.events_by_tag = {"first_quest": "The first quest is over.", "second_quest": "The second quest is over."}
    for tag in world.game.events_by_tag:
        world.quest(tag, 0) # What the first check of a quest finds has no time
    world.with_story()
    world.quest("first_quest", 1)
    world.talk(ANNA, text=TALK)
    world.quest("second_quest", 1)
    world.day(11)
    assert is_told(world, {ANNA: f"[Day 10, noon]\n{TALK}"})
    for prompt in newest(world):
        before, after = bio_of(prompt, ANNA).split("New developments since last meeting:")
        assert "The first quest is over." in before and "The second quest is over." in after


def test_people_who_could_join_and_those_who_join(world: World):
    """Everything they remember stays with their bio"""
    world.with_story()
    everybody = [row["name"] for row in world.rows if row["name"] not in (ANNA, BJORN, CARLA)]
    world.conversation(*everybody, text="- They have seen a dragon.")
    world.writer.joins = 1
    world.day(11)
    writer, judge = newest(world)
    joined = names_in(writer, COULD_JOIN)[0]
    assert since_last_step(writer) == since_last_step(judge) == NOTHING and joined in [person.name for person in world.story.people()]
    assert "- They have seen a dragon." in bio_of(writer, joined) and "- They have seen a dragon." in bio_of(judge, joined)
    world.talk(joined, text=TALK)
    world.day(12)
    assert is_told(world, {joined: f"[Day 11, noon]\n{TALK}"}) # Now, this person is part of the story


# --- Waiting for the player ---

def test_who_could_not_find_the_player_comes_first(world: World):
    world.judge.wants = {BJORN: "He has a question"}
    world.with_story()
    world.talk(ANNA, text=TALK)
    world.day(11)
    line = f"- {BJORN} wanted to talk to {PLAYER}, but could not find {PLAYER}."
    assert is_told(world, {ANNA: f"[Day 10, noon]\n{TALK}"}, line)
    assert f"## Since the Last Step\n{line}\n\n{NEW_MEMORIES}\n\n### {ANNA}\n" in newest(world)[0]


def test_the_question_who_waits_keeps_everything_with_the_bios(world: World):
    world.with_story()
    world.talk(ANNA, text=TALK)
    world.day(11)
    [question] = world.questions
    assert question.count(TALK) == 1 and TALK in bio_of(question, ANNA) and "Since the Last Step" not in question


def test_a_missed_meeting_and_a_talk(world: World):
    world.with_waiting()
    world.talk(BJORN, text=TALK)
    world.day(14)
    assert is_told(world, {ANNA: f"[Day 14]\n- {IN_VAIN}", BJORN: f"[Day 11, noon]\n{TALK}"})


def test_a_missed_meeting_that_the_player_deletes_from_the_memories(world: World):
    """The story still says it"""
    world.with_waiting(ANNA, BJORN)
    world.judge.waiting.waits = {}
    world.writer.answer_next(ConnectionError("no service"))
    world.day(14)
    assert len(world.story.steps) == 1 and IN_VAIN in world.memories(ANNA)
    change_memories(world, ANNA, world.memories(ANNA).replace(IN_VAIN, "Nothing happened."))
    world.step()
    assert since_last_step(newest(world)[0]) == ([f"- {IN_VAIN}"], {ANNA: "[Day 14]\n- Nothing happened.", BJORN: f"[Day 14]\n- {IN_VAIN.replace(ANNA, BJORN)}"})


def test_whoever_waited_when_the_step_was_written_is_not_new_for_the_one_after_it(world: World):
    """A button wrote it, and was told about them. They only remember it afterwards"""
    world.with_waiting()
    world.step()
    assert is_told(world, {}, f"- {IN_VAIN}")
    world.time += 100
    world.work()
    world.day(world.story.next_step_day)
    assert len(world.story.steps) == 3 and is_told(world, {}) and IN_VAIN in bio_of(newest(world)[0], ANNA)


def test_the_player_comes(world: World):
    world.with_waiting()
    world.talk(ANNA, at=MARE, text=TALK)
    world.day(12)
    assert len(world.story.steps) == 2 and is_told(world, {ANNA: f"[Day 11, noon]\n{TALK}"})


# --- The buttons, and older files ---

def test_a_step_that_is_written_again(world: World):
    """It gets the same, and what has been added since then"""
    world.with_story()
    world.talk(ANNA, text=TALK)
    world.day(11)
    world.talk(BJORN, text="- Bjorn was sad.")
    world.press(world.stories.write_step_again(WORLD_ID, 1, 2))
    assert is_told(world, {ANNA: f"[Day 10, noon]\n{TALK}", BJORN: "[Day 11, noon]\n- Bjorn was sad."})
    assert not any(f"{ANNA} remembers 2." in prompt for prompt in newest(world))
    world.day(12)
    assert len(world.story.steps) == 3 and is_told(world, {})


def test_write_to_the_end(world: World):
    """Only the first of these steps has something new. When one of them has happened, what was added since they were written is new"""
    world.with_story()
    world.talk(ANNA, text=TALK)
    world.press(world.stories.write_to_the_end(WORLD_ID, 1))
    assert world.story.is_fully_written() and len(world.writer.prompts) == len(world.story.steps) > 2
    assert [since_last_step(prompt)[1] for prompt in world.writer.prompts] == [{}, {ANNA: f"[Day 10, noon]\n{TALK}"}, *[{}] * (len(world.writer.prompts) - 2)]
    world.talk(BJORN, text="- Bjorn was sad.")
    world.press(world.stories.write_step_again(WORLD_ID, 1, 3))
    assert is_told(world, {BJORN: "[Day 10, noon]\n- Bjorn was sad."})


def test_memories_that_were_shortened(world: World):
    """They have no time any more, so they stay with the bio. What is added afterwards is new"""
    world.with_story()
    world.talk(ANNA, text=TALK)
    change_memories(world, ANNA, "Anna knows a secret.\n\n")
    world.talk(ANNA, text="- They laughed.")
    world.day(11)
    assert is_told(world, {ANNA: "[Day 10, noon]\n- They laughed."}) and is_with_bio(world, ANNA, "Anna knows a secret.")


@pytest.mark.parametrize("has_times", [True, False])
def test_a_story_from_before_the_time_was_saved(world: World, has_times):
    """Then it is the time at which its last step was added to the memories. Without that one, everything stays with the bio"""
    world.with_story()
    world.talk(ANNA, text=TALK)
    path = os.path.join(world.game.conversation_folder_path, WORLD_ID, FILE_NAME)
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    [story] = data["stories"]
    for step in story["steps"]:
        assert step.pop("known_until") > 0
        for entry in step["memories"]:
            entry["saved_at"] = entry["saved_at"] if has_times else 0
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    world.start_again()
    world.day(11)
    assert len(world.story.steps) == 2 and world.story.steps[1].known_until > 0
    assert is_told(world, {ANNA: f"[Day 10, noon]\n{TALK}"} if has_times else {})
    assert has_times or is_with_bio(world, ANNA, TALK)


# --- A prompt that the player has changed ---

@pytest.mark.parametrize("prompt_type, variable, is_writer", [("world_stories_step_prompt", "{changes}", True), ("world_stories_judge_prompt", "{story_so_far}", False)])
def test_a_prompt_without_the_place_for_it(world: World, prompt_type, variable, is_writer):
    """The memories are not lost. They are with the bios, as before, and the other request is as usual"""
    text = getattr(world.config, prompt_type)
    assert text.count(variable) == 1
    setattr(world.config, prompt_type, text.replace(variable, ""))
    world.with_story()
    world.talk(ANNA, text=TALK)
    world.day(11)
    without, other = newest(world) if is_writer else newest(world)[::-1]
    assert since_last_step(without) == NOTHING and without.count(TALK) == 1 and TALK in bio_of(without, ANNA)
    assert since_last_step(other)[1] == {ANNA: f"[Day 10, noon]\n{TALK}"} and other.count(TALK) == 1
