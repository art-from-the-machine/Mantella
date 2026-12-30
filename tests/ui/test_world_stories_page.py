"""Builds the World tab and drives its handlers the way the UI would"""
import time
from types import SimpleNamespace

import gradio as gr
import pandas as pd
import pytest

from src.config.definitions.game_definitions import GameEnum
from src.ui import settings_ui_constructor, world_stories_page
from src.ui import world_stories_rows as rows
from src.ui.world_stories_page import HomesSection, ListSection, StoriesSection, build_world_stories_page, start_story_messages
from src.world_stories.story import Meeting, Story
from src.world_stories.story_dice import StepResults
from src.world_stories.story_drives import StoryDrives
from src.world_stories.story_tables import StoryTables
from src.world_stories.world_stories import WorldStories
from tests.only_this_pc import only_this_pc # noqa: F401 (no test here may reach a language model)
from tests.world_stories.story_world import WORLD_ID, World

ANNA = "Anna Longhair"
STATUS, STORIES, HINT, MESSAGE, NUMBER, STEP, TEXT_KEY, MEMORY_KEY, STORY_BOX, HEADER, TEXTS, TEXT_EDITOR, STEPS, STEP_BOX, STEP_TITLE, STEP_TEXT, MEMORIES = range(17)


def shown(value):
    return value["value"] if isinstance(value, dict) else value


@pytest.fixture
def world(tmp_path, default_config, monkeypatch) -> World:
    """With the background thread, as the page waits for it. The settings are typed into the page"""
    world = World(str(tmp_path), default_config)
    for name, value in {"enabled": True, "at_once": 0, "additional": 0, "days_shortest": 1, "days_longest": 1}.items():
        default_config.definitions.get_config_value_definition(f"world_stories_{name}").value = value
    default_config.sync_world_stories_settings_from_definitions()
    world.stories = WorldStories(world.make_context())
    monkeypatch.setattr(settings_ui_constructor, "_game_manager_ref", SimpleNamespace(world_stories=world.stories))
    monkeypatch.setattr(world_stories_page, "SECONDS_BETWEEN_LOOKS", 0.01)
    return world


@pytest.fixture
def section(world: World) -> StoriesSection:
    world.answer_questions(world.send_day(10))
    assert world.stories.wait_until_idle()
    return StoriesSection(world.config)


def last(values):
    return list(values)[-1]


# --- Building ---

def test_the_page_can_be_built(world: World):
    with gr.Blocks() as blocks:
        with gr.Tab("World") as tab:
            build_world_stories_page(world.config, tab)
    names = {block_fn.fn.__name__ for block_fn in blocks.fns if block_fn.fn}
    assert {"start", "next_step", "to_the_end", "end", "delete", "rewind", "step_again", "go_on_without_me", "save_text", "save_step", "save_memory", "remove_person", "add_person"} <= names
    for block_fn in blocks.fns: # Every handler returns as many values as it has outputs
        if block_fn.fn and block_fn.fn.__name__ == "show":
            assert len(block_fn.fn()) == len(block_fn.outputs)


def test_the_page_while_mantella_is_loading_and_for_fallout(world: World, monkeypatch):
    monkeypatch.setattr(settings_ui_constructor, "_game_manager_ref", None)
    section = StoriesSection(world.config)
    assert "still loading" in section.show()[STATUS]
    assert "still loading" in last(section.start(0, 0))[MESSAGE]
    assert "still loading" in section.delete(1)[MESSAGE]
    assert last(start_story_messages(world.config, tag="whiterun")) == world_stories_page.STILL_LOADING
    assert "Refresh" in HomesSection.people_without_home()
    world.config.game = GameEnum.FALLOUT4
    with gr.Blocks() as blocks:
        with gr.Tab("World") as tab:
            build_world_stories_page(world.config, tab)
    assert not blocks.fns


# --- The stories ---

def test_the_way_through_the_page(world: World, section: StoriesSection):
    empty = section.show()
    assert empty[HINT] == world_stories_page.NO_STORIES and not empty[STORIES]["visible"] and WORLD_ID in empty[STATUS]
    all_values = list(section.start(0, 0))
    assert "Inventing a story" in all_values[0][MESSAGE] and "has begun" in all_values[-1][MESSAGE]
    assert all_values[-1][HINT] == world_stories_page.CLICK_A_STORY

    opened = section.open_story(0)
    main = world.story.main.name
    assert opened[NUMBER] == 1 and opened[STORY_BOX]["visible"] and main in opened[HEADER]
    assert opened[STEPS].iloc[0].tolist()[:3] == ["1", "Day 10", "The beginning"]
    assert len(last(section.next_step(1, 0))[STEPS]) == 2

    step = section.on_step(1, SimpleNamespace(index=[1, 0]))
    assert step[STEP] == 2 and step[STEP_BOX]["visible"] and step[STEP_TEXT] == world.story.steps[1].what_happens
    assert main in step[MEMORIES]["Person"].tolist()

    after = last(section.to_the_end(1, 0))
    assert len(after[STEPS]) == 6 and "(has not happened yet)" in after[STEPS].iloc[3, 1] and after[STEPS].iloc[5, 2] == "The ending"

    question = section.ask_rewind(1, 2)
    assert question[0]["visible"] and question[1] == "Delete steps 3 to 6? They can't be brought back."
    assert "step 6? It can't" in section.ask_rewind(1, 5)[1]
    assert len(section.rewind(1, 2)[STEPS]) == 2
    assert "ending with step 3" in section.end(1, 0)[MESSAGE]
    assert "as the ending" in shown(section.show(1)[STORIES]).loc[0, "Where it stands"]
    assert len(last(section.step_again(1, 1))[STEPS]) == 1
    assert section.ask_delete()[0]["visible"]
    assert section.delete(1)[HINT] == world_stories_page.NO_STORIES


def test_changing_texts(world: World, section: StoriesSection):
    list(section.start(0, 0))
    story = world.story
    main = story.main
    labels = rows.text_rows(story)
    row = next(position for position, (label, _) in enumerate(labels) if label == "Goal")
    key, box, text = section.open_text(1, row)
    assert box["visible"] and text["value"] == story.goal and text["label"] == "Goal"
    assert section.save_text(1, 0, key, "a new goal")[MESSAGE] == "Saved." and world.story.goal == "a new goal"
    key = section.open_text(1, len(labels) - 1)[0]
    section.save_text(1, 0, key, "a new part")
    assert world.story.others[-1].part_in_story == "a new part"
    section.save_text(1, 0, section.open_text(1, 0)[0], "New Title")
    assert world.story.title == "New Title"
    assert "can't be empty" in section.save_text(1, 0, key, "")[MESSAGE]

    assert section.save_step(1, 1, "A new step.")[STEP_TEXT] == "A new step."
    key, box, text = section.open_memory(1, 1, 0)
    assert "remembers" in text["value"]
    assert section.save_memory(1, 1, key, "A new memory.")[MEMORIES].iloc[0, 1] == "A new memory."
    assert "- A new memory." in world.memories(main.name)

    refused = section.add_person(1, 1, "Nobody Known", "text")
    assert "nobody with this name" in refused[MESSAGE] and "value" not in refused[-1] # What was typed stays
    added = section.add_person(1, 1, "Kari Hook", "Kari saw it.")
    assert "Kari Hook is part of step 1 now." == added[MESSAGE] and added[-1]["value"] == ""
    row = added[MEMORIES]["Person"].tolist().index("Kari Hook")
    removed = section.remove_person(1, 1, section.open_memory(1, 1, row)[0])
    assert "remembers nothing of step 1" in removed[MESSAGE] and not world.memories("Kari Hook")


def test_clicks_on_something_that_is_gone(world: World, section: StoriesSection):
    list(section.start(0, 0))
    assert section.open_story(9)[NUMBER] == 0
    assert section.show(7, 3)[NUMBER] == 0
    assert section.open_text(7, 0)[0] == "" and section.open_text(1, 99)[0] == ""
    assert section.open_memory(1, 9, 0)[0] == "" and section.open_memory(1, 1, 99)[0] == ""
    assert "no longer exists" in section.rewind(7, 1)[MESSAGE]
    assert "no longer exists" in last(section.next_step(7, 0))[MESSAGE]
    assert "no longer part" in section.remove_person(1, 1, "nobody")[MESSAGE]


def test_a_failed_request_says_why(world: World, section: StoriesSection):
    world.writer.answer_next(ConnectionError("no credit"))
    assert "no credit" in last(section.start(0, 0))[MESSAGE]


def test_settings_on_the_page_count_at_once(world: World, section: StoriesSection):
    world.config.definitions.get_config_value_definition("world_stories_most_steps").value = 9
    last(section.start(0, 0))
    assert world.story.last_step == 9


def test_starting_a_story_on_the_page_while_the_feature_is_off(world: World, section: StoriesSection):
    world.config.definitions.get_config_value_definition("world_stories_enabled").value = False
    before = len(world.all)
    message = last(section.start(0, 0))[MESSAGE]
    assert len(world.all) == before + 1, message


# --- The buttons in the two editors ---

def test_the_buttons_in_the_editors(world: World, section: StoriesSection):
    assert "a story about Anna Longhair" in last(start_story_messages(world.config, about=world.person(ANNA)))
    assert "already in a story" in last(start_story_messages(world.config, about=world.person(ANNA)))
    assert "has begun" in last(start_story_messages(world.config, tag="ragged_flagon"))


def test_the_list_shows_the_others_the_drive_and_the_tag(world: World, section: StoriesSection):
    last(section.start(0, 0))
    [story] = world.all
    [row] = shown(section.show()[STORIES]).to_dict("records")
    assert list(row) == rows.STORY_HEADERS
    assert row["Other people"] == ", ".join(other.person.name for other in story.others) and story.others
    assert row["Drive"] == story.drive.name and row["Tag"] == story.tag
    assert all(story.tag in tags.split(",") for tags in world.game.character_df.set_index("name").loc[[person.name for person in story.suggested], "tags"])


def test_the_list_without_others_or_a_tag(world: World, section: StoriesSection):
    last(section.start(0, 0))
    [story] = world.all
    story.others = []
    for step in story.steps:
        step.memories = []
    story.tag = ""
    assert rows.story_rows([story], 10)[0][2:5] == ["Nobody", story.drive.name, "whiterun_hold (whole hold)"]
    old = story.to_dict()
    del old["tag"] # From before the tag was saved
    assert rows.story_rows([Story.from_dict(old)], 10)[0][4] == "Not known"
    assert Story.from_dict(story.to_dict()).tag == ""


def test_where_a_story_stands(world: World, section: StoriesSection):
    list(section.start(0, 0))
    story = world.story
    assert rows.state_text(story, 10) == "Running. Step 2 is due on Day 11"
    assert rows.state_text(story, 11) == "Running. Step 2 is due now"
    story.cut_short_day, story.cut_short_reason = 12, "main_died"
    assert "12" in rows.state_text(story, 12)


# --- The lists ---

@pytest.fixture
def tables(world: World) -> StoryTables:
    return StoryTables(world.folders)


def test_the_table_of_drives(tables: StoryTables):
    section = ListSection(StoryDrives(tables), rows.DRIVE_HEADERS, rows.drive_rows, "Drive")
    values = section.show()
    assert len(values[0]) == 28 and not values[2]["visible"]
    values = section.click("", 0, 0) # The tick
    assert values[0].iloc[0, 0] == rows.NOT_TICKED
    values = section.click("", 0, 2) # A text
    assert values[1] and values[2]["visible"] and not values[5]["visible"] and not values[6]["visible"]
    values = section.save(values[1], "Gold", "They want gold.")
    assert values[0].iloc[0].tolist() == [rows.NOT_TICKED, "Gold", "They want gold."] and values[5]["visible"]
    assert section.restore(values[1])[3] == "Money"
    values = section.add("Cheese", "They love cheese.")
    assert len(values[0]) == 29 and values[-2:] == ["", ""] and values[0].iloc[28, 1] == "Cheese (added by you)"
    assert "already a drive called" in section.add("cheese", "Again.")[7]
    opened = section.click("", 28, 1)
    assert opened[6]["visible"]
    assert len(section.delete(opened[1])[0]) == 28
    assert section.click("", 99, 0)[1] == ""


def test_the_table_of_results(tables: StoryTables):
    section = ListSection(StepResults(tables), rows.RESULT_HEADERS, rows.result_rows, "Result")
    values = section.show()
    assert values[0].iloc[2].tolist()[3:] == ["20", "2"] and "50 Success" in values[-1]
    opened = section.click("", 2, 1)
    assert opened[9] == "2"
    assert section.save(opened[1], "Surprise", "What?", 40, "9")[0].iloc[2].tolist()[1:] == ["Surprise", "What?", "40", "9"]
    emptied = section.save(opened[1], "Surprise", "What?", 40, "")
    assert emptied[0].iloc[2, 4] == "No limit" and emptied[9] == ""
    assert section.restore(opened[1])[0].iloc[2].tolist()[3:] == ["20", "2"]
    section.click("", 1, 0)
    assert "At least one result without a limit" in section.click("", 0, 0)[7]
    assert "number from 0 to 100" in section.save("success", "Success", "Yes.", 500, "")[7]
    values = section.add("Rain", "It rains.", 10, "1")
    assert values[0].iloc[3].tolist() == [rows.TICKED, "Rain (added by you)", "It rains.", "10", "1"] and values[-2:] == [20, ""]


def test_the_tags_of_the_holds(world: World, tables: StoryTables):
    from src.world_stories.story_people import HOLD_NAMES, HoldTags
    section = HomesSection(tables)
    texts = ["my_village, other_place" if hold == "the_rift" else "" for hold in HOLD_NAMES]
    assert section.save(*texts) == "Saved."
    assert HoldTags(tables).own_tags_of("the_rift") == ["my_village", "other_place"]
    assert "only belong to one" in section.save(*["same"] * len(HOLD_NAMES))
    world.answer_questions(world.send_day(10))
    assert HomesSection.people_without_home().startswith("Nobody")
    world.game.add("Olga Nowhere", tags="")
    world.game.with_bio_from_player.add("Olga Nowhere")
    assert "**1:** Olga Nowhere" in HomesSection.people_without_home()


# --- Who wants to talk to the player ---

def test_who_wants_to_talk_to_you(world: World, section: StoriesSection):
    world.judge.wants = {ANNA: "Anna hopes that you know who did it"}
    list(section.start(0, 0))
    main = world.story.main.name
    world.judge.wants = {main: "They need a good lie"}
    header = last(section.next_step(1, 0))[HEADER]
    assert f"**{main} wants to talk to you.** They need a good lie" in header
    world.judge.wants = {main: ""}
    assert f"**{main} wants to talk to you.**\n\n**Main person:**" in last(section.next_step(1, 0))[HEADER]
    world.talk_to(main)
    world.tell(main)
    world.save_talk(main)
    assert "wants to talk to you" not in section.show(1)[HEADER]


def test_why_nobody_comes_to_talk(world: World, section: StoriesSection):
    list(section.start(0, 0))
    main = world.story.main.name
    world.judge.wants = {main: "a reason"}
    list(section.next_step(1, 0))
    assert "Nobody in a story comes" not in section.show(1)[STATUS] and main in section.show(1)[HEADER].split("**Main person:**")[0]
    for name, value, expected in (("world_stories_talks_are_remembered", False, "Enable Conversation Summaries"), ("world_stories_enabled", False, "World Stories is turned off")):
        before = getattr(world.config, name)
        setattr(world.config, name, value)
        shown_now = section.show(1)
        assert expected in shown_now[STATUS] and "wants to talk to you" not in shown_now[HEADER]
        setattr(world.config, name, before)
    world.is_add_on_new = False
    world.answer_questions(world.send_day(11))
    assert world.stories.wait_until_idle() and "add-on in your game is too old" in section.show(1)[STATUS]


WITHOUT_ME = -3 # The button Go On Without Me


@pytest.fixture
def waiting(world: World, section: StoriesSection) -> str:
    """The main person of the only story waits for the player, and the game has heard of it. Returns their name"""
    list(section.start(0, 0))
    assert not section.show(1)[WITHOUT_ME]["visible"]
    main = world.story.main.name
    world.judge.waiting.waits, world.judge.waiting.place = {main: "You have agreed to come along"}, "Dragonsreach"
    world.answer_questions(world.send_day(11))
    assert world.stories.wait_until_idle()
    world.judge.waiting.waits = {}
    return main


def test_who_waits_for_you(world: World, section: StoriesSection, waiting: str):
    page = section.show(1)
    assert page[WITHOUT_ME]["visible"] and f"{waiting} is waiting for you at Dragonsreach because of" in page[STATUS]
    before = page[HEADER].split("**Main person:**")[0]
    assert f"**{waiting} is waiting for you at Dragonsreach.**\n\n{waiting}: You have agreed to come along\n\n" in before
    assert "the story goes on without you 1 day after your game has heard of it." in before and "**Running. Waits for you**" in before
    world.hear()
    page = section.show(1)
    assert "If you don't come, the story goes on without you on Day 12." in page[HEADER]
    assert shown(page[STORIES]).loc[0, "Where it stands"] == "Running. Waits for you until Day 12"
    assert not section.show()[WITHOUT_ME]["visible"] # No story is open
    world.config.definitions.get_config_value_definition("world_stories_days_waits").value = 0
    world.config.sync_world_stories_settings_from_definitions()
    page = section.show(1)
    assert "The story waits until you come." in page[HEADER] and shown(page[STORIES]).loc[0, "Where it stands"] == "Running. Waits for you"
    world.config.world_stories_enabled = False
    assert not section.show(1)[WITHOUT_ME]["visible"] and "waiting for you" not in section.show(1)[HEADER]


def test_go_on_without_me(world: World, section: StoriesSection, waiting: str):
    page = last(section.go_on_without_me(1, 0))
    assert page[MESSAGE].startswith("Step 2 of") and len(page[STEPS]) == 2 and not page[WITHOUT_ME]["visible"]
    assert "Nobody waits for you" in last(section.go_on_without_me(1, 0))[MESSAGE]


def test_how_a_story_that_is_over_is_shown(world: World):
    """It says that it is over, but not whether the goal was reached"""
    world.config.world_stories_most_steps = 6
    world.with_story(steps=2)
    world.writer.status = "ends"
    world.day(12)
    story, results = world.story, world.results()
    name = next(result.name for result in results.items() if result.id == story.steps[2].result_id)
    assert rows.state_text(story, 12) == "Ended on Day 12" and "**Ended on Day 12**" in rows.story_header(story, 12)
    assert [row[2] for row in rows.step_rows(story, results)] == ["The beginning", rows.result_name(2, story.steps[1], results), f"{name} (the ending)"]
    assert "(the ending)" not in rows.result_name(2, story.steps[1], results)


def test_the_text_about_time_between_steps(world: World):
    setting = world.config.definitions.get_config_value_definition
    assert (setting("world_stories_days_shortest").default_value, setting("world_stories_days_longest").default_value) == (1, 5)
    assert "World Stories Judge picks the day" in setting("world_stories_days_shortest").description


def test_who_waits_with_several_people(world: World):
    world.with_waiting(ANNA, "Bjorn Oakhand", "Carla Swift", reason="")
    world.hear(Bjorn="missing")
    story, [waits] = world.story, world.stories.who_waits(WORLD_ID, 1)
    assert rows.waiting_lines(story, waits, 1) == [f"**{ANNA} and Carla Swift are waiting for you at The Bannered Mare.**", "Your game could not find Bjorn Oakhand, so they may not be there.",
                                                   "If you don't come, the story goes on without you on Day 12."]
    story.steps[0].status = "ends"
    assert rows.waiting_lines(story, waits, 1)[-1] == "If you don't come, they stop waiting on Day 12."
    assert rows.waiting_lines(story, waits, 0)[-1] == "They wait until you come."
    waits.waits.received_day = None
    assert "stop waiting 1 day after your game" in rows.waiting_lines(story, waits, 1)[-1]


def test_who_waits_and_travels_with_the_player(world: World):
    world.config.world_stories_days_waits = 3
    world.with_waiting(ANNA, "Bjorn Oakhand", reason="")
    world.is_like("Bjorn Oakhand", follower=True)
    world.day(12)
    story, [waits] = world.story, world.stories.who_waits(WORLD_ID, 1)
    assert rows.waiting_lines(story, waits, 3) == [f"**{ANNA} is waiting for you at The Bannered Mare.**", "**Bjorn Oakhand travels with you and wants to talk to you.**",
                                                   "If you don't come, the story goes on without you on Day 14."]
    world.is_like(ANNA, follower=True)
    world.day(13)
    [waits] = world.stories.who_waits(WORLD_ID, 1)
    assert rows.waiting_lines(story, waits, 0) == [f"**{ANNA} and Bjorn Oakhand travel with you and want to talk to you.**", "The story waits until you talk to them."]


def agree(world: World, days: dict[str, int], hours: dict[str, int] | None = None) -> None:
    """On the next days, these people have agreed to meet the player on these days"""
    answer = world.judge.waiting
    answer.waits, answer.place, answer.days, answer.hours = {name: "They agreed on it" for name in days}, "The Bannered Mare", days, hours or {}


def test_an_agreed_day_on_the_page(world: World, section: StoriesSection):
    world.config.world_stories_days_longest = 5
    world.with_story()
    agree(world, {ANNA: 13, "Bjorn Oakhand": 14}, {ANNA: 20})
    world.day(world.story.next_step_day)
    page = section.show(1)
    assert shown(page[STORIES]).loc[0, "Where it stands"] == f"Running. Waits until Day 13, when {ANNA} will meet you"
    assert f"**{ANNA} has agreed to meet you on Day 13.**" in page[HEADER] and "**Bjorn Oakhand has agreed to meet you on Day 14.**" in page[HEADER]
    assert not page[WITHOUT_ME]["visible"]
    world.day(13)
    page = section.show(1)
    assert f"**{ANNA} will meet you at The Bannered Mare on Day 13 at 8 PM.**" in page[HEADER] and "If you don't come within 3 hours, the story goes on without you." in page[HEADER]
    assert shown(page[STORIES]).loc[0, "Where it stands"] == "Running. Waits for you until Day 13" and page[WITHOUT_ME]["visible"]


def test_a_whole_day_and_somebody_else_who_waits_now(world: World):
    world.with_story()
    agree(world, {ANNA: 11, "Bjorn Oakhand": None}) # type: ignore[dict-item]
    world.day(11)
    story, waiting = world.story, world.stories.who_waits(WORLD_ID, 1)
    header = rows.story_header(story, 11, waiting=waiting, days_waits=1)
    assert "will meet you at The Bannered Mare on Day 11.**" in header and "If you don't come that day, they stop waiting." in header
    assert "Bjorn Oakhand is waiting for you at The Bannered Mare." in header and "they stop waiting 1 day after your game has heard of it." in header


def test_a_meeting_from_the_game_on_the_page(world: World, section: StoriesSection):
    world.with_story()
    world.hear(Meeting(world.in_game(ANNA), "Dragonsreach", "a reason", day=11))
    assert shown(section.show(1)[STORIES]).loc[0, "Where it stands"] == f"Running. Waits until {ANNA} has met you at Dragonsreach on Day 11"
    world.hear(Meeting(world.in_game(ANNA), "Dragonsreach", "a reason")) # An older add-on doesn't say the day
    assert shown(section.show(1)[STORIES]).loc[0, "Where it stands"] == f"Running. Waits until {ANNA} has met you at Dragonsreach"
    world.hear(Meeting(world.in_game(ANNA), "Dragonsreach", "a reason", day=40)) # Too far away, so the story doesn't wait
    assert "Step 2 is due" in shown(section.show(1)[STORIES]).loc[0, "Where it stands"]


def test_nothing_is_said_about_it_without_stories(world: World, section: StoriesSection):
    world.config.world_stories_enabled = False
    assert "turned off" not in section.show()[STATUS]
