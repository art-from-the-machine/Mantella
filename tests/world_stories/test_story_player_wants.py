"""Somebody in a story wants to talk to the player: who the judge names, what becomes of it when time goes on, when an older save is
loaded or with the buttons, and what a conversation is told about it"""
import json

import pytest

from src.world_stories.story import Story, StoryStep
from tests.world_events.event_world import WorldWithBoth
from tests.world_stories.story_world import PLAYER, WORLD_ID, World, section, since_last_step

ANNA, BJORN, CARLA, DAGNY, KARI = "Anna Longhair", "Bjorn Oakhand", "Carla Swift", "Dagny Bluecloak", "Kari Hook"
WHY = "Anna hopes that Dova knows who did it"
FIELD = "wants_to_talk_to_player"
SINCE = "## Since the Last Step"


def answer_with(value):
    """Changes the next answer of the judge"""
    def change(data):
        data[FIELD] = value
    return change


def saved(world: World, step: int = 0) -> list[tuple[str, str]]:
    """Who wants to talk after a step, as it is saved. By default, after the newest one"""
    return [(wants.person.name, wants.reason) for wants in world.story.steps[step - 1].wants_to_talk]


def is_story_with_wish(world: World, steps: int = 1, wants=None) -> Story:
    """A story about Anna with Bjorn and Carla. After its newest step, Anna wants to talk to the player"""
    if steps > 1:
        world.with_story(steps - 1)
        world.judge.wants = {ANNA: WHY} if wants is None else wants
        world.day(9 + steps)
    else:
        world.judge.wants = {ANNA: WHY} if wants is None else wants
        world.with_story()
    world.judge.wants = {}
    return world.story


# --- How the answer is read ---

NOBODY = [None, "", [], {}, "null", "none", "empty", "nobody", "None", [""], [None], ["null"], ["Nobody"], [{}], [{"name": ""}], [{"name": None, "reason": None}],
          [{"name": "", "reason": "a reason without a name"}], [{"name": "null", "reason": "null"}], [{"name": "empty", "reason": ""}], {"name": ""}, 5, [[]], [5],
          "usually empty", [{"name": "Ulfric Stormcloak", "reason": "He is not in the story"}], [{"name": PLAYER, "reason": "The player"}]]


@pytest.mark.parametrize("value", NOBODY, ids=lambda value: json.dumps(value)[:40])
def test_every_way_to_say_nobody(world: World, value):
    """None of them makes the answer unusable"""
    world.judge.answer_next(answer_with(value))
    world.with_story()
    assert saved(world) == [] and world.wanting == [] and world.shown == []
    assert len(world.judge.prompts) == 1


def test_an_answer_without_the_field(world: World):
    world.judge.answer_next(lambda data: data.pop(FIELD) and None)
    world.with_story()
    assert saved(world) == [] and len(world.judge.prompts) == 1


@pytest.mark.parametrize("value,expected", [
    ([{"name": ANNA, "reason": WHY}], [(ANNA, WHY)]),
    ({"name": ANNA, "reason": WHY}, [(ANNA, WHY)]), # One entry without a list
    ([ANNA], [(ANNA, "")]), (ANNA, [(ANNA, "")]), # A name as plain text
    ([{"name": ANNA}], [(ANNA, "")]), ([{"name": ANNA, "reason": None}], [(ANNA, "")]), ([{"name": ANNA, "reason": "null"}], [(ANNA, "")]),
    ([{"name": "anna longhair", "reason": " Two\n lines "}], [(ANNA, "Two lines")]),
    ([{"name": "Anna", "reason": WHY}], [(ANNA, WHY)]), # Only one of them has this first name
    ([{"name": ANNA, "reason": WHY}, {"name": ANNA, "reason": "again"}], [(ANNA, WHY)]),
    ([{"name": "Ulfric Stormcloak", "reason": "unknown"}, {"name": BJORN, "reason": "known"}], [(BJORN, "known")]), # Only the unknown one is dropped
    ([{"name": BJORN, "reason": "b"}, {"name": ANNA, "reason": "a"}], [(BJORN, "b"), (ANNA, "a")])])
def test_the_names_and_reasons(world: World, value, expected):
    world.judge.answer_next(answer_with(value))
    world.with_story()
    assert saved(world) == expected
    assert len(world.judge.prompts) == 1


def test_only_people_of_the_story_can_want_to_talk(world: World):
    """After the first step: those the picked version uses. After a later one: also somebody who had no part in that step"""
    world.writer.change = lambda data: [version.update(others=version["others"][:1]) for version in data.get("stories", [])] and None
    world.judge.wants = {ANNA: "a", BJORN: "b", CARLA: "c", KARI: "k"}
    world.with_story()
    in_story = [person.name for person in world.story.people()]
    assert len(in_story) == 2 and [name for name, _ in saved(world)] == [name for name in (ANNA, BJORN, CARLA, KARI) if name in in_story]
    other = in_story[1]
    world.writer.change = lambda data: [version.update(people=[ANNA]) for version in data.get("versions", [])] and None
    world.day(11)
    assert [entry.person.name for entry in world.story.steps[1].memories] == [ANNA]
    assert [name for name, _ in saved(world)] == [name for name in (ANNA, BJORN, CARLA) if name in (ANNA, other)]


# --- The requests ---

def test_the_judge_is_told_the_name_of_the_player(world: World):
    is_story_with_wish(world, 2)
    for prompt in world.judge.prompts:
        assert f'"what this person wants to tell or ask {PLAYER}, and why. Leave it empty if the name above is empty"' in prompt and "{player_name}" not in prompt


def test_the_requests_of_world_events_say_nothing_about_it(tmp_path, default_config):
    world = WorldWithBoth(str(tmp_path), default_config)
    world.judge.wants = world.event_judge.wants = {name: "a reason" for name in (ANNA, BJORN, CARLA)}
    world.day(10)
    world.day(11)
    assert world.event_judge.prompts and world.event_writer.prompts and world.judge.prompts
    for prompt in world.event_judge.prompts + world.event_writer.prompts:
        assert FIELD not in prompt and SINCE not in prompt
    assert "wants_to_talk" not in json.dumps([event.to_dict() for event in world.all_events])


def test_a_prompt_the_player_has_changed(world: World):
    """The heading is part of {changes}, so an own version of the prompt shows it too"""
    world.config.world_stories_judge_prompt = "a new story about {main_person}\n## My Own Judge\n{task}\n{story_so_far}\n{versions}\n{people}".replace("{main_person}", ANNA)
    is_story_with_wish(world)
    assert saved(world) == [(ANNA, WHY)]
    world.day(11)
    assert "## My Own Judge" in world.judge.prompts[1] and "Since the Last Step" in world.judge.prompts[1]


# --- If they have not met before the next step ---

def test_the_next_request_says_who_could_not_find_the_player(world: World):
    is_story_with_wish(world)
    world.day(11)
    line = f"- {ANNA} wanted to talk to {PLAYER}, but could not find {PLAYER}."
    assert section(world.writer.prompts[1], SINCE).strip() == line == section(world.judge.prompts[1], "#" + SINCE).strip()
    assert world.wanting == [] and world.shown == [] # The judge says anew who wants to
    world.day(12)
    assert all("wanted to talk to" not in prompt for prompt in (world.writer.prompts[2], world.judge.prompts[2])) # Only once


def test_nothing_is_said_if_nobody_wanted_to_or_everybody_has_talked(world: World):
    is_story_with_wish(world)
    world.talk(ANNA)
    world.day(11)
    world.day(12)
    assert all("could not find" not in prompt for prompt in world.writer.prompts + world.judge.prompts)
    assert list(since_last_step(world.writer.prompts[1])[1]) == [ANNA] and since_last_step(world.writer.prompts[2]) == ([], {})


def test_only_one_of_several_has_talked(world: World):
    is_story_with_wish(world, wants={ANNA: "a", BJORN: "b", CARLA: "c"})
    assert world.wanting == [ANNA, BJORN, CARLA]
    world.talk(BJORN)
    assert world.wanting == [ANNA, CARLA] and world.shown == [f"{ANNA} and {CARLA} want to talk to you."]
    world.day(11)
    assert f"{ANNA} and {CARLA} wanted to talk to {PLAYER}, but" in world.writer.prompts[1]


@pytest.mark.parametrize("state,is_news", [({"dead": True}, True), ({"follower": True}, True), ({"exists": False}, False)])
def test_somebody_who_wanted_to_talk_dies_disappears_or_comes_along(world: World, state, is_news):
    """Then they did not look for the player all the time"""
    is_story_with_wish(world, wants={BJORN: "b"})
    world.is_like(BJORN, **state)
    world.day(11)
    assert "wanted to talk to" not in world.writer.prompts[1]
    assert (BJORN in world.writer.prompts[1].split("## Your Task")[-1]) or not is_news


@pytest.mark.parametrize("wants,expected", [({ANNA: "still"}, [ANNA]), ({BJORN: "somebody else"}, [BJORN]), ({}, [])])
def test_only_the_newest_step_counts(world: World, wants, expected):
    is_story_with_wish(world)
    world.judge.wants = wants
    world.day(11)
    assert world.wanting == expected


def test_it_stays_after_the_last_step(world: World):
    world.with_story(3)
    world.writer.status = "ends"
    world.judge.wants = {ANNA: WHY}
    world.day(13)
    assert world.story.is_over() and world.wanting == [ANNA]
    world.day(40)
    assert world.wanting == [ANNA] and len(world.story.steps) == 4
    assert WHY in world.talk(ANNA)[0]
    assert world.wanting == []


# --- Older saves ---

def test_an_older_save_from_before_the_step(world: World):
    is_story_with_wish(world, 2)
    requests = world.requests
    world.load_save(10)
    assert world.wanting == [] and world.shown == []
    world.day(11)
    assert world.wanting == [ANNA] and world.requests == requests


def test_an_older_save_from_before_the_talk(world: World):
    world.config.world_stories_days_shortest = world.config.world_stories_days_longest = 9
    is_story_with_wish(world)
    world.day(12)
    world.talk(ANNA)
    assert world.wanting == []
    world.day(14)
    world.load_save(13)
    assert world.wanting == [] # They had talked already
    world.load_save(11)
    assert world.wanting == [ANNA]
    world.talk(ANNA)
    assert world.wanting == []


def test_an_older_save_in_which_the_step_before_is_the_newest_one(world: World):
    """What Anna wanted then counts again, and what Bjorn wants now does not"""
    is_story_with_wish(world)
    world.judge.wants = {BJORN: "b"}
    world.day(11)
    assert world.wanting == [BJORN]
    world.load_save(10)
    assert world.wanting == [ANNA]
    world.day(11)
    assert world.wanting == [BJORN]


def test_a_save_is_loaded_in_the_middle_of_the_conversation(world: World):
    """It is saved later as a memory, but the player has not talked to anybody in the loaded save"""
    is_story_with_wish(world)
    world.talk_to(ANNA)
    assert world.tell(ANNA)
    world.load_save(10)
    world.save_talk(ANNA)
    assert world.wanting == [ANNA]


# --- The buttons ---

def test_rewind_write_again_and_delete(world: World):
    is_story_with_wish(world, 2)
    world.stories.rewind(WORLD_ID, 1, 1)
    assert world.wanting == []
    world.judge.wants = {ANNA: "again"}
    world.step()
    assert world.wanting == [ANNA]
    world.judge.wants = {BJORN: "instead"}
    world.press(world.stories.write_step_again(WORLD_ID, 1, 2))
    assert world.wanting == [BJORN] and len(world.story.steps) == 2
    world.stories.delete_story(WORLD_ID, 1)
    assert world.wanting == [] and world.shown == []


def test_writing_the_newest_step_again_says_nothing_about_what_somebody_wanted_after_it(world: World):
    is_story_with_wish(world, 2)
    world.press(world.stories.write_step_again(WORLD_ID, 1, 2))
    assert "wanted to talk to" not in world.writer.prompts[-1]


def test_nobody_wants_to_in_a_story_that_is_written_ahead(world: World):
    is_story_with_wish(world)
    world.judge.wants = {ANNA: "ahead"}
    world.press(world.stories.write_to_the_end(WORLD_ID, 1))
    assert world.wanting == [] and all(not step.wants_to_talk for step in world.story.steps[1:])
    for day in range(11, 18):
        world.day(day)
        assert world.wanting == []


def test_the_button_for_the_next_step(world: World):
    is_story_with_wish(world)
    world.step()
    assert f"{ANNA} wanted to talk to {PLAYER}" in world.writer.prompts[1]


# --- Turned off ---

def test_nobody_wants_to_talk_without_conversation_summaries(world: World):
    """They would not remember what the player says"""
    world.config.world_stories_talks_are_remembered = False
    is_story_with_wish(world)
    assert saved(world) == [] and "Enable Conversation Summaries" in world.stories.why_nobody_comes(WORLD_ID)
    world.config.world_stories_talks_are_remembered = True
    assert world.wanting == [] and world.stories.why_nobody_comes(WORLD_ID) == ""


def test_conversation_summaries_are_turned_off_later(world: World):
    is_story_with_wish(world)
    world.config.world_stories_talks_are_remembered = False
    assert world.wanting == [] and world.shown == [] and world.short_talk(ANNA) == []
    world.day(11)
    assert "wanted to talk to" not in world.writer.prompts[1]


def test_an_older_add_on(world: World):
    """It can't let anybody come, so nobody wants to"""
    world.is_add_on_new = False
    is_story_with_wish(world)
    assert saved(world) == [] and "too old" in world.stories.why_nobody_comes(WORLD_ID)
    world.is_add_on_new = True
    world.judge.wants = {ANNA: WHY}
    world.day(11)
    assert world.wanting == [ANNA] and world.stories.why_nobody_comes(WORLD_ID) == ""
    world.start_again()
    assert world.wanting == [ANNA]
    world.is_add_on_new = False
    world.day(11)
    world.start_again() # Known before the game has sent anything
    assert world.wanting == [] and "too old" in world.stories.why_nobody_comes(WORLD_ID)


def test_world_stories_is_turned_off(world: World):
    is_story_with_wish(world)
    world.config.world_stories_enabled = False
    assert world.wanting == [] and world.shown == [] and world.stories.news(WORLD_ID).is_over and world.short_talk(ANNA) == []
    assert "turned off" in world.stories.why_nobody_comes(WORLD_ID)
    world.config.world_stories_enabled = True
    assert world.wanting == [ANNA]


def test_files_from_before(world: World):
    is_story_with_wish(world)
    data = world.story.to_dict()
    assert Story.from_dict(data).who_wants_to_talk()[0].reason == WHY
    for step in data["steps"]:
        del step["wants_to_talk"]
    assert Story.from_dict(data).who_wants_to_talk() == []
    assert StoryStep.from_dict({"day": 3}).wants_to_talk == []


# --- Conversations ---

def test_what_the_conversation_is_told(world: World):
    is_story_with_wish(world)
    memory = next(entry.text for entry in world.story.steps[0].memories if entry.person.name == ANNA)
    assert world.talk(ANNA) == [f"{ANNA} wants to talk to {PLAYER}. Reason: {WHY}", f"What {ANNA} remembers of it: {memory}"]
    assert world.wanting == [] and world.shown == []
    assert world.talk(ANNA) == []


def test_without_a_reason_or_a_memory(world: World):
    world.judge.skips = {BJORN}
    is_story_with_wish(world, wants={ANNA: "", BJORN: "b"})
    told = world.short_talk(ANNA, BJORN)
    assert told[0] == f"{ANNA} wants to talk to {PLAYER}." and told[2:] == [f"{BJORN} wants to talk to {PLAYER}. Reason: b"]


def test_the_memory_as_the_player_has_changed_it(world: World):
    is_story_with_wish(world)
    world.editor.change_memory(WORLD_ID, 1, 1, world.person(ANNA), "Something else.")
    assert world.short_talk(ANNA)[1] == f"What {ANNA} remembers of it: Something else."
    with open(world.memory_path(ANNA), encoding="utf-8", newline="") as f:
        text = f.read()
    with open(world.memory_path(ANNA), "w", encoding="utf-8", newline="") as f:
        f.write(text.replace("Something else.", "Changed in the Bio Editor."))
    assert world.short_talk(ANNA)[1] == f"What {ANNA} remembers of it: Changed in the Bio Editor."


def test_a_talk_that_is_too_short_does_not_count(world: World):
    is_story_with_wish(world)
    assert len(world.short_talk(ANNA)) == 2 and world.wanting == [ANNA]
    assert len(world.talk(ANNA)) == 2 and world.wanting == [] # Brought up again


def test_a_conversation_with_somebody_else(world: World):
    is_story_with_wish(world)
    assert world.talk(BJORN, DAGNY) == [] and world.wanting == [ANNA]


def test_everybody_is_told_about_once(world: World):
    is_story_with_wish(world, wants={ANNA: "a", BJORN: "b"})
    world.talk_to(ANNA)
    assert len(world.tell(ANNA)) == 2 and world.tell(ANNA) == []
    world.join_talk(BJORN)
    joined = world.tell(ANNA, BJORN)
    assert len(joined) == 2 and joined[0].startswith(BJORN) and world.tell(ANNA, BJORN) == []
    world.end_talk(ANNA, BJORN)
    assert world.wanting == []


def test_only_whoever_remembers_the_conversation_has_talked(world: World):
    """Bjorn was only there for a moment"""
    is_story_with_wish(world, wants={ANNA: "a", BJORN: "b"})
    world.talk_to(ANNA, BJORN)
    world.tell(ANNA, BJORN)
    world.end_talk(ANNA)
    assert world.wanting == [BJORN]


def test_a_conversation_without_the_player(world: World):
    """It is never told anything (see game_manager.py), so nobody has talked to the player afterwards"""
    is_story_with_wish(world)
    world.conversation(ANNA, BJORN)
    assert world.wanting == [ANNA]


def test_a_game_that_is_not_in_english(world: World):
    world.is_like(ANNA, game_name="Anna Langhaar")
    is_story_with_wish(world, 2) # The game says what it calls her once it is asked about the people in the story
    assert world.shown == ["Anna Langhaar wants to talk to you."]
    assert world.talk(ANNA)[0] == f"Anna Langhaar wants to talk to {PLAYER}. Reason: {WHY}" and world.wanting == []


def test_the_step_is_deleted_or_written_again_during_the_conversation(world: World):
    is_story_with_wish(world, 2)
    world.talk_to(ANNA)
    world.tell(ANNA)
    world.stories.rewind(WORLD_ID, 1, 1)
    world.judge.wants = {ANNA: "something new"}
    world.press(world.stories.write_next_step(WORLD_ID, 1))
    world.end_talk(ANNA)
    if len(world.story.steps) < 2: # It waited for the end of the conversation
        world.step()
    assert world.wanting == [ANNA] # Not about the new step


def test_the_next_step_waits_for_the_conversation_and_follows_from_it(world: World):
    is_story_with_wish(world)
    world.talk_to(ANNA)
    world.tell(ANNA)
    world.day(11)
    assert len(world.story.steps) == 1
    world.end_talk(ANNA, text="Dova said no.")
    assert len(world.story.steps) == 2
    assert "Dova said no." in world.writer.prompts[1] and "wanted to talk to" not in world.writer.prompts[1]


def test_a_longer_talk_with_somebody_who_died_or_left_the_story(world: World):
    is_story_with_wish(world, wants={BJORN: "b"})
    world.is_like(BJORN, dead=True)
    world.answer_questions(world.send_day(10))
    world.config.world_stories_days_shortest = world.config.world_stories_days_longest = 9
    world.config.world_stories_leave_out = BJORN
    assert world.wanting == [] and world.shown == [] and world.short_talk(BJORN) == []


def test_somebody_with_two_reasons_from_two_stories(world: World):
    """Anna still wants to talk because of a story that is over, and then because of her next one. One conversation is enough for both"""
    world.config.world_stories_days_shortest = world.config.world_stories_days_longest = 9
    world.judge.wants = {ANNA: "the old one"}
    world.with_story()
    world.stories.end_story(WORLD_ID, 1)
    world.writer.status = "ends"
    world.day(19)
    assert world.story.is_over()
    world.judge.wants = {ANNA: "the new one"}
    world.start(ANNA)
    assert world.wanting == [ANNA] and world.shown == [f"{ANNA} wants to talk to you."]
    told = world.talk(ANNA)
    assert "the old one" in told[0] and "the new one" in told[2] and len(told) == 4
    assert world.wanting == []
