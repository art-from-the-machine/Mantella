"""Builds the World tab and drives its handlers the way the UI would"""
import time
from html import escape
from types import SimpleNamespace

import gradio as gr
import pandas as pd
import pytest

from src.config.definitions.game_definitions import GameEnum
from src.ui import settings_ui_constructor, world_stories_page
from src.ui import world_reading as reading
from src.ui import world_stories_rows as rows
from src.ui.npc_labels import build_labels_and_map
from src.ui.world_editing import Changed, Editable, button_id
from src.ui.world_stories_page import NOTHING_YET, OTHER_PLAYTHROUGH, HomesSection, ListSection, OpenItem, StartMessages, StoriesSection, build_drives, build_homes, build_results, build_world_stories_page, start_story_messages
from src.world_stories.story import MAIN_DIED, Meeting, Story
from src.world_stories.story_dice import StepResults
from src.world_stories.story_drives import StoryDrives
from src.world_stories.story_editor import StoryEditor
from src.world_stories.story_people import HOLD_NAMES, HoldTags
from src.world_stories.story_tables import StoryTables, TableFolders
from src.world_stories.world_stories import WorldStories
from tests.only_this_pc import only_this_pc # noqa: F401 (no test here may reach a language model)
from tests.ui.world_edits import fields_in, questions_in, sent, texts_in
from tests.world_stories.story_world import HOLD_IDS, WORLD_ID, World

ANNA = "Anna Longhair"
# WITHOUT_ME: the button Go On Without Me
(STATUS, STORIES, HINT, MESSAGE, NUMBER, OVERVIEW, FOR_YOU, STORY_BOX, HEADER, WITHOUT_ME, NEXT_STEP, TO_THE_END, STORY_MESSAGE, READING, ABOUT, NUMBERS) = range(16)
UNCHANGED = gr.update()


def click_row(section: StoriesSection, row: int, page: list | None = None) -> list:
    """page: the one the player clicks on. None for one that is up to date"""
    return section.on_story((page or section.show())[NUMBERS], OpenItem(), SimpleNamespace(index=[row, 0]))


def shown(value):
    return value["value"] if isinstance(value, dict) else value


def steps_on(page: list) -> int:
    return page[READING].count('<section class="world-passage">')


def draw_alone(draw) -> None:
    """Without the switch and the settings around it"""
    draw()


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
            build_world_stories_page(world.config, draw_alone, tab)
            build_homes(world.config, tab)
    names = {block_fn.fn.__name__ for block_fn in blocks.fns if block_fn.fn}
    assert {"start", "next_step", "to_the_end", "step_again", "go_on_without_me", "save_edit"} <= names
    assert {button_id("story"), button_id("story", is_written=True)} <= {block.elem_id for block in blocks.blocks.values()} # The browser presses them
    arguments = {"refresh": (0, OpenItem()), "save_edit": (sent(1, ("step", 1), "text"), OpenItem())}
    for block_fn in blocks.fns: # Every handler returns as many values as it has outputs
        if block_fn.fn and block_fn.fn.__name__ in arguments and len(block_fn.inputs) == 2: # The fields for a new story also have a refresh()
            assert len(block_fn.fn(*arguments[block_fn.fn.__name__])) == len(block_fn.outputs), block_fn.fn.__name__


def test_the_page_while_mantella_is_loading_and_for_fallout(world: World, monkeypatch):
    monkeypatch.setattr(settings_ui_constructor, "_game_manager_ref", None)
    section = StoriesSection(world.config)
    assert "still loading" in section.show()[STATUS]
    assert "still loading" in last(section.start(0))[MESSAGE]
    assert "still loading" in section.save_edit(sent(1, ("delete",)))[MESSAGE] and "still loading" in last(section.step_again(sent(1, ("again", 1))))[MESSAGE]
    assert last(start_story_messages(world.config, tag="whiterun")) == world_stories_page.STILL_LOADING
    assert "open this tab again" in HomesSection.people_without_home() # It has no button for it
    world.config.game = GameEnum.FALLOUT4
    with gr.Blocks() as blocks:
        with gr.Tab("World") as tab:
            build_world_stories_page(world.config, draw_alone, tab)
            build_homes(world.config, tab)
            build_drives(world.config)
    assert not blocks.fns


# --- The stories ---

def test_the_way_through_the_page(world: World, section: StoriesSection):
    empty = section.show()
    assert empty[HINT] == world_stories_page.NO_STORIES and not empty[STORIES]["visible"] and WORLD_ID in empty[STATUS]
    all_values = list(section.start(0))
    assert "Inventing a story" in all_values[0][MESSAGE] and "has begun" in all_values[-1][MESSAGE]
    assert all_values[-1][HINT] == world_stories_page.CLICK_A_STORY

    opened = click_row(section, 0)
    main = world.story.main.name
    assert opened[NUMBER] == 1 and opened[STORY_BOX]["visible"] and main in opened[HEADER]
    assert "<h4>Step 1 · The beginning <span>Day 10 (today)</span></h4>" in opened[READING] and steps_on(opened) == 1
    assert opened[NEXT_STEP]["visible"] and opened[TO_THE_END]["visible"] and list(questions_in(opened[HEADER])) == [("end",), ("delete",)]
    assert steps_on(last(section.next_step(1))) == 2

    after = last(section.to_the_end(1))
    assert steps_on(after) == 6 and after[READING].count(", has not happened yet</span>") == 4 and "<h4>Step 6 · The ending " in after[READING]
    assert not after[NEXT_STEP]["visible"] and not after[TO_THE_END]["visible"] and ("end",) not in questions_in(after[HEADER]) # Everything is written

    rewound = section.save_edit(sent(1, ("rewind", 2)))
    assert steps_on(rewound) == 2 and "is back at step 2" in rewound[MESSAGE] and escape(rewound[MESSAGE]) in rewound[READING]
    ended = section.save_edit(sent(1, ("end",)))
    assert "ending with step 3" in ended[MESSAGE] and list(questions_in(ended[HEADER])) == [("delete",)] # It ends already
    assert "as the ending" in shown(section.show(1)[STORIES]).loc[0, "Where it stands"]
    assert steps_on(last(section.step_again(sent(1, ("again", 1))))) == 1
    assert section.save_edit(sent(1, ("delete",)))[HINT] == world_stories_page.NO_STORIES


def test_what_the_buttons_of_a_story_ask(world: World, section: StoriesSection):
    """Each stands at what it is about, and its question says what will be gone"""
    last(section.start(0))
    last(section.to_the_end(1))
    questions = questions_in(section.show(1)[READING])
    assert list(questions) == [*((kind, number) for number in range(1, 6) for kind in ("rewind", "again")), ("again", 6)] # Nothing comes after the last step
    assert questions[("again", 1)] == "Write a whole new story for the same people? This deletes steps 2 to 6."
    assert questions[("again", 5)] == "Write a different version of step 5? This deletes step 6." and questions[("again", 6)] == "Write a different version of step 6?"
    assert questions[("rewind", 2)] == "Delete steps 3 to 6, and go on from step 2? They can't be brought back."
    assert questions[("again", 4)].endswith("This deletes steps 5 and 6.")
    assert questions[("rewind", 5)] == "Delete step 6, and go on from step 5? It can't be brought back."
    story = world.story
    story.idea = "An idea"
    assert "for the same people, from the same idea?" in questions_in(rows.story_text(story, 10, world.results(), Editable("story", 1)))[("again", 1)]


def test_a_button_in_a_step_says_there_how_it_went(world: World, section: StoriesSection):
    last(section.start(0))
    last(section.next_step(1))
    pages = list(section.step_again(sent(1, ("again", 2))))
    assert "Writing step 2 again" in pages[0][READING] and all(page[STORY_MESSAGE] == "" and page[READING].count("world-edit-note") == 1 for page in pages)
    assert "world-edit-failed" not in pages[-1][READING]
    world.writer.answer_next(ConnectionError("no credit"))
    failed = last(section.step_again(sent(1, ("again", 2))))
    assert "no credit" in failed[READING] and "world-edit-failed" in failed[READING] and steps_on(failed) == 2
    open_item = OpenItem()
    writing = section.step_again(sent(1, ("again", 2)), open_item)
    next(writing)
    OpenItem.remember(open_item, 0) # Back to All Stories
    page = last(writing)
    assert page[NUMBER] == 0 and "Step 2 of" in page[MESSAGE]


def test_changing_texts(world: World, section: StoriesSection):
    list(section.start(0))
    story = world.story
    page = section.show(1)
    assert texts_in(page[HEADER]) == {("text", "title", ""): story.title} and texts_in(page[ABOUT])[("text", "goal", "")] == story.goal
    assert [("text", *key) for key in rows.text_keys(story)] == [*texts_in(page[HEADER]), *texts_in(page[ABOUT])] # Each is there once
    for position, what in enumerate([*texts_in(page[HEADER]), *texts_in(page[ABOUT])]):
        saved = section.save_edit(sent(1, what, f"new {position}"))
        assert saved[MESSAGE] == "Saved." and {**texts_in(saved[HEADER]), **texts_in(saved[ABOUT])}[what] == f"new {position}"
        assert "world-edit-note" in saved[HEADER if what[1] == "title" else ABOUT] and "world-edit-note" not in saved[READING] # Next to the text
    assert world.story.title == "new 0" and world.story.others[-1].part_in_story == f"new {position}"
    refused = section.save_edit(sent(1, what, ""))
    assert "can't be empty" in refused[MESSAGE] and 'data-failed="1"' in refused[ABOUT] and texts_in(refused[ABOUT])[what] == f"new {position}"

    changed = section.save_edit(sent(1, ("step", 1), "A new step."))
    assert world.story.steps[0].what_happens == "A new step." and "<p>A new step.</p>" in changed[READING]
    main = story.main
    memory = ("memory", 1, main.key)
    assert "remembers" in texts_in(changed[READING])[memory]
    changed = section.save_edit(sent(1, memory, "A new memory."))
    assert texts_in(changed[READING])[memory] == "A new memory." and "- A new memory." in world.memories(main.name)

    refused = section.save_edit(sent(1, ("add", 1), "text", name="Nobody Known"))
    assert "nobody with this name" in refused[MESSAGE] and "nobody with this name" in refused[READING] and 'data-failed="1"' in refused[READING] # What was typed stays
    added = section.save_edit(sent(1, ("add", 1), "Kari saw it.", name="Kari Hook"))
    assert "Kari Hook is part of step 1 now." == added[MESSAGE] and added[MESSAGE] in added[READING] and 'data-failed' not in added[READING]
    kari = next(what for what, text in texts_in(added[READING]).items() if text == "Kari saw it.")
    removed = section.save_edit(sent(1, kari, is_removed=True))
    assert removed[MESSAGE] == "Kari Hook remembers nothing of step 1 any more." and removed[MESSAGE] in removed[READING] and not world.memories("Kari Hook") and kari not in texts_in(removed[READING])


def test_the_answer_stands_next_to_the_text(world: World, section: StoriesSection):
    """And only there"""
    list(section.start(0))
    first, second = (section.save_edit(sent(1, ("step", 1), text)) for text in ("One.", "Two."))
    assert first[STORY_MESSAGE] == second[STORY_MESSAGE] == "" and first[READING].count("world-edit-note") == 1 and ">Saved.</div>" in first[READING]
    assert "world-edit-note" not in section.show(1)[READING]
    editable = Editable("story", 1, Changed(("step", 1), "Saved.", False))
    assert editable.text(("step", 1), "One.") != editable.text(("step", 1), "One.") # Gradio only draws a page that is different


def test_clicks_on_something_that_is_gone(world: World, section: StoriesSection):
    list(section.start(0))
    assert click_row(section, 9)[NUMBER] == click_row(section, -1)[NUMBER] == 0
    assert section.show(7)[NUMBER] == 0
    main = world.story.main.key
    assert "no longer exists" in last(section.next_step(7))[MESSAGE] and "no longer exists" in last(section.step_again(sent(1, ("again", 9))))[STORY_MESSAGE]
    for number, what in ((7, ("text", "goal", "")), (7, ("step", 1)), (1, ("step", 9)), (7, ("rewind", 1)), (7, ("delete",)), (7, ("end",))):
        assert "no longer exists" in section.save_edit(sent(number, what, "text"))[MESSAGE], what
    for what in (("text", "wants", "nobody"), ("memory", 1, "nobody"), ("memory", 9, main)):
        refused = section.save_edit(sent(1, what, "text"))
        assert "no longer part" in refused[MESSAGE] == refused[STORY_MESSAGE], what # There is no text it could stand next to
    refused = section.save_edit(sent(1, ("memory", 1, "nobody"), is_removed=True))
    assert "no longer part" in refused[MESSAGE] and refused[NUMBER] == 1


def test_a_failed_request_says_why(world: World, section: StoriesSection):
    world.writer.answer_next(ConnectionError("no credit"))
    assert "no credit" in last(section.start(0))[MESSAGE]


def test_settings_on_the_page_count_at_once(world: World, section: StoriesSection):
    world.config.definitions.get_config_value_definition("world_stories_most_steps").value = 9
    last(section.start(0))
    assert world.story.last_step == 9


def test_starting_a_story_on_the_page_while_the_feature_is_off(world: World, section: StoriesSection):
    world.config.definitions.get_config_value_definition("world_stories_enabled").value = False
    before = len(world.all)
    message = last(section.start(0))[MESSAGE]
    assert len(world.all) == before + 1, message


# --- The buttons in the two editors ---

def test_the_buttons_in_the_editors(world: World, section: StoriesSection):
    assert "a story about Anna Longhair" in last(start_story_messages(world.config, about=world.person(ANNA)))
    assert "already in a story" in last(start_story_messages(world.config, about=world.person(ANNA)))
    all_messages = list(start_story_messages(world.config, tag="ragged_flagon"))
    assert "with the tag ragged_flagon" in all_messages[0] and "has begun" in all_messages[-1]


def test_two_stories_started_in_an_editor_each_have_their_line():
    messages = StartMessages()
    anna, erik = messages.follow("anna", iter(["inventing Anna", "Anna is done"])), messages.follow("erik", iter(["inventing Erik", "Erik is done"]))
    assert next(anna) == "inventing Anna"
    assert next(erik) == "inventing Anna\n\ninventing Erik"
    assert list(anna) == ["Anna is done\n\ninventing Erik"]
    assert list(erik) == ["Anna is done\n\nErik is done"]
    assert list(messages.follow("", iter(["Pick an NPC first."]))) == ["Pick an NPC first."] # What is finished goes at the next click


def test_a_click_without_an_npc_leaves_the_line_of_a_running_story():
    messages = StartMessages()
    anna = messages.follow("anna", iter(["inventing Anna", "Anna is done"]))
    next(anna)
    assert last(messages.follow("", iter(["Pick an NPC first."]))) == "inventing Anna\n\nPick an NPC first."


def test_a_double_click_in_an_editor_starts_one_story(world: World, section: StoriesSection):
    messages, anna = StartMessages(), world.person(ANNA)
    world.writer.while_asking = lambda: time.sleep(0.1)
    before = len(world.all)
    first = messages.follow(anna.key, start_story_messages(world.config, about=anna))
    shown = next(first)
    assert list(messages.follow(anna.key, start_story_messages(world.config, about=anna))) == [shown]
    assert "has begun" in last(first) and len(world.all) == before + 1
    assert "already in a story" in last(messages.follow(anna.key, start_story_messages(world.config, about=anna))) # Now it is a new click


def test_the_list_is_short_and_the_open_story_shows_the_rest(world: World, section: StoriesSection):
    last(section.start(0))
    [story] = world.all
    [row] = shown(section.show()[STORIES]).to_dict("records")
    assert list(row) == rows.STORY_HEADERS
    assert list(row.values()) == [story.title, story.main.name, "Whiterun Hold", "Step 2 is due on Day 11 (tomorrow)"]
    page = section.show(1)
    others = ", ".join(other.person.name for other in story.others)
    assert story.others and f">{escape(story.title)}</h2>" in page[HEADER] and "world-call" not in page[HEADER]
    assert fields_in(page[HEADER]) == {"Main person": story.main.name, "Also in it": others, "Hold": "Whiterun Hold", "Where it stands": "Step 2 is due on Day 11 (tomorrow)"}
    assert f"<dt>Drive</dt><dd><p>{escape(story.drive.name)}: " in page[ABOUT] and f"<dt>Tag</dt><dd><p>{story.tag}</p></dd>" in page[ABOUT] and "<dt>Title</dt>" not in page[ABOUT]
    assert all(story.tag in tags.split(",") for tags in world.game.character_df.set_index("name").loc[[person.name for person in story.suggested], "tags"])


def test_an_open_story_takes_the_place_of_the_list(world: World, section: StoriesSection):
    listed = last(section.start(0))
    assert listed[OVERVIEW]["visible"] and not listed[STORY_BOX]["visible"]
    opened = click_row(section, 0)
    assert not opened[OVERVIEW]["visible"] and opened[STORY_BOX]["visible"]
    assert not section.save_edit(sent(1, ("step", 1), "A new step."))[OVERVIEW]["visible"]
    written = last(section.next_step(1))
    assert "Step 2 of" in written[STORY_MESSAGE] and written[STORY_MESSAGE] == written[MESSAGE] and not written[OVERVIEW]["visible"]
    back = section.show()
    assert back[OVERVIEW]["visible"] and not back[STORY_BOX]["visible"]
    deleted = section.save_edit(sent(1, ("delete",)))
    assert deleted[OVERVIEW]["visible"] and "deleted" in deleted[MESSAGE]


def test_what_the_player_opens_while_something_is_written_stays_open(world: World, section: StoriesSection):
    """Whoever goes back to the list, or opens a story, isn't pulled away from it when the text is there"""
    last(section.start(0))
    open_item = OpenItem()
    writing = section.next_step(1, open_item)
    assert next(writing)[NUMBER] == 1
    OpenItem.remember(open_item, 0) # Back to All Stories
    page = last(writing)
    assert page[NUMBER] == 0 and page[OVERVIEW]["visible"] and "Step 2 of" in page[MESSAGE]

    writing = section.start(0, open_item=open_item)
    assert next(writing)[NUMBER] == 0
    OpenItem.remember(open_item, 1) # Click the first story
    pages = list(writing) # Nothing until it is there, and then only the message. The second one also empties the fields
    assert len(pages) == 2
    for page in pages:
        assert "has begun" in page[STORY_MESSAGE] and page[STORY_MESSAGE] == page[MESSAGE]
        assert [value for place, value in enumerate(page[:16]) if place not in (MESSAGE, STORY_MESSAGE)] == [UNCHANGED] * 14


def test_a_click_opens_the_story_the_row_shows(world: World, section: StoriesSection):
    """Also if another one has begun since the list was drawn, as while the player was in the game"""
    listed = last(section.start(0, main=label_of(world, "Kari Hook")))
    last(section.start(0, main=label_of(world, ANNA)))
    assert [story.main.name for story in world.all] == ["Kari Hook", ANNA]
    assert "Kari Hook" in click_row(section, 0, listed)[HEADER] and ANNA in click_row(section, 0)[HEADER]
    section.save_edit(sent(1, ("delete",)))
    gone = click_row(section, 0, listed)
    assert gone[NUMBER] == 0 and gone[OVERVIEW]["visible"] and gone[NUMBERS] == [2]


def label_of(world: World, name: str) -> str:
    """As in the list Main Person"""
    return next(label for label in build_labels_and_map(world.game.character_df)[0] if label.startswith(name))


def test_two_stories_can_wait_for_their_next_step(world: World, section: StoriesSection):
    for name in (ANNA, "Kari Hook"):
        last(section.start(0, main=label_of(world, name)))
    world.writer.while_asking = lambda: time.sleep(0.1)
    open_item = OpenItem()
    first = section.next_step(1, open_item)
    assert "Writing the next step" in next(first)[STORY_MESSAGE]
    second = section.next_step(2, open_item) # The player has opened the other one
    assert "Writing the next step" in next(second)[STORY_MESSAGE]
    [page] = list(first)
    assert "Step 2 of" in page[STORY_MESSAGE] and page[READING] == UNCHANGED # The second one stays open
    assert steps_on(last(second)) == 2 and [len(story.steps) for story in world.all] == [2, 2]


def test_the_buttons_take_a_click_while_another_story_is_written(world: World):
    """Otherwise, Gradio ignores it without a word"""
    with gr.Blocks() as blocks:
        with gr.Tab("World") as tab:
            build_world_stories_page(world.config, draw_alone, tab)
    modes = {block_fn.fn.__name__: block_fn.trigger_mode for block_fn in blocks.fns if block_fn.fn}
    assert {modes[name] for name in ("start", "next_step", "to_the_end", "go_on_without_me", "step_again")} == {"multiple"}


def test_a_double_click_writes_one_step(world: World, section: StoriesSection):
    last(section.start(0))
    world.writer.while_asking = lambda: time.sleep(0.1)
    writing = section.next_step(1)
    next(writing)
    for again in (section.next_step(1), section.to_the_end(1), section.step_again(sent(1, ("again", 1)))):
        assert "This story is being written already" in last(again)[MESSAGE]
    last(writing)
    assert len(world.story.steps) == 2
    assert steps_on(last(section.next_step(1))) == 3 # Afterwards, it can be used again


def test_a_story_that_is_deleted_while_it_is_written(world: World, section: StoriesSection):
    """The page keeps saying that it was deleted"""
    last(section.start(0))
    world.writer.while_asking = lambda: time.sleep(0.1)
    open_item = OpenItem()
    writing = section.next_step(1, open_item)
    next(writing)
    deleted = section.save_edit(sent(1, ("delete",)), open_item)
    assert "was deleted" in deleted[MESSAGE] and deleted[OVERVIEW]["visible"]
    assert list(writing) == [[UNCHANGED] * 16] # At the end, Gradio sends the last page again. Without this one, the deleted story would come back
    assert world.stories.wait_until_idle() and not world.all


def test_the_player_goes_somewhere_else_while_the_page_is_drawn():
    """They aren't pulled back"""
    open_item, drawn = OpenItem(), []

    def draw(number: int) -> list:
        drawn.append(number)
        if len(drawn) == 1:
            open_item.remember(0) # Back to All Stories
        return [number, "message"]
    open_item.remember(1)
    assert open_item.page_about("", 1, draw, "message", (1,), 2) == [0, "message"] and drawn == [1, 0]
    open_item.remember(2)
    assert open_item.page_about("", 1, draw, "message", (1,), 2) == [UNCHANGED, "message"] and len(drawn) == 2


# --- A save of another character is loaded while the page is open. Its stories have the same numbers ---

OTHER_WORLD = "Bob2"


def click_with(section: StoriesSection, page: list, now: OpenItem) -> list:
    """On the first story in the list"""
    return section.on_story(page[NUMBERS], now, SimpleNamespace(index=[0, 0]))


def load_other_save(world: World) -> None:
    world.stories.on_day(OTHER_WORLD, "Bob", 5, HOLD_IDS[world.hold], True)


def stories_of_other(world: World) -> list[tuple]:
    return [(story.number, story.title, [step.what_happens for step in story.steps]) for story in StoryEditor(world.stories).stories(OTHER_WORLD)]


@pytest.fixture
def two_playthroughs(world: World, section: StoriesSection) -> list[tuple]:
    """One story in each, both with the number 1. The first playthrough is the one that was played last. Returns the stories of the other one"""
    last(section.start(0))
    load_other_save(world)
    last(section.start(0))
    others = stories_of_other(world)
    world.send_day(10)
    assert world.stories.wait_until_idle() and [number for number, *_ in others] == [story.number for story in world.all] == [1]
    return others


@pytest.mark.parametrize("click", [
    lambda section, page, now: click_with(section, page, now),
    lambda section, page, now: section.go_back(now),
    lambda section, page, now: section.refresh(1, now),
    lambda section, page, now: last(section.start(0, open_item=now)),
    lambda section, page, now: last(section.next_step(1, now)),
    lambda section, page, now: last(section.to_the_end(1, now)),
    lambda section, page, now: last(section.go_on_without_me(1, now)),
    lambda section, page, now: last(section.step_again(sent(1, ("again", 1)), now)),
    lambda section, page, now: section.save_edit(sent(1, ("step", 1), "A text for the first playthrough"), now),
    lambda section, page, now: section.save_edit(sent(1, ("end",)), now),
    lambda section, page, now: section.save_edit(sent(1, ("delete",)), now),
], ids=["list", "back", "refresh", "start", "next_step", "to_the_end", "without_me", "step_again", "text", "end", "delete"])
def test_a_click_after_another_save_was_loaded_changes_nothing(world: World, section: StoriesSection, two_playthroughs: list[tuple], click):
    now = OpenItem()
    page = section.refresh(0, now)
    click_with(section, page, now)
    before, requests = repr(world.all), world.requests
    load_other_save(world)
    page = click(section, page, now)
    assert page[MESSAGE] == OTHER_PLAYTHROUGH and page[NUMBER] == 0 and page[OVERVIEW]["visible"] and OTHER_WORLD in page[STATUS]
    assert page[NUMBERS] == [1] and shown(page[STORIES]).iloc[0, 0] == two_playthroughs[0][1] # The list of the save that was loaded
    assert stories_of_other(world) == two_playthroughs and repr(world.all) == before and world.requests == requests
    page = click_with(section, page, now) # From now on, everything is about the other playthrough
    assert page[NUMBER] == 1 and page[MESSAGE] == "" and two_playthroughs[0][1] in page[HEADER]
    section.save_edit(sent(1, ("step", 1), "A text for the other playthrough"), now)
    assert stories_of_other(world)[0][2] == ["A text for the other playthrough"]


def test_another_save_is_loaded_while_a_step_is_written(world: World, section: StoriesSection, two_playthroughs: list[tuple]):
    """The step still goes to its own story. The page stays with that story until the player clicks something, and then says nothing more about it"""
    now = OpenItem()
    click_with(section, section.refresh(0, now), now)
    world.writer.while_asking = lambda: time.sleep(0.1)
    writing = section.next_step(1, now)
    next(writing)
    load_other_save(world)
    page = last(writing)
    assert steps_on(page) == 2 and world.story.title in page[HEADER] and WORLD_ID in page[STATUS]

    writing = section.next_step(1, now)
    assert next(writing)[MESSAGE] == OTHER_PLAYTHROUGH and not list(writing)
    assert len(world.story.steps) == 2 and stories_of_other(world) == two_playthroughs


def test_the_page_has_moved_to_another_save_while_a_step_is_written(world: World, section: StoriesSection, two_playthroughs: list[tuple]):
    now = OpenItem()
    click_with(section, section.refresh(0, now), now)
    world.writer.while_asking = lambda: time.sleep(0.1)
    writing = section.next_step(1, now)
    next(writing)
    load_other_save(world)
    click_with(section, section.refresh(1, now), now) # The other story with the number 1
    assert list(writing)[-1] == [UNCHANGED] * 16
    assert world.stories.wait_until_idle() and len(world.story.steps) == 2 and stories_of_other(world) == two_playthroughs


def test_the_list_without_others_or_a_tag(world: World, section: StoriesSection):
    last(section.start(0))
    [story] = world.all
    story.others = []
    for step in story.steps:
        step.memories = []
    story.tag = ""
    assert "Also in it" not in fields_in(rows.story_header(story, 10, Editable("story", 1)))
    assert reading.beginning(story)[1] == ("Tag", "whiterun_hold (whole hold)")
    old = story.to_dict()
    del old["tag"] # From before the tag was saved
    assert reading.beginning(Story.from_dict(old))[1] == ("Tag", "Not known")
    assert Story.from_dict(story.to_dict()).tag == ""


def test_where_a_story_stands(world: World, section: StoriesSection):
    list(section.start(0))
    story = world.story
    assert rows.state_text(story, 10) == "Step 2 is due on Day 11 (tomorrow)" and rows.state_text(story, 8) == "Step 2 is due on Day 11 (in 3 days)"
    assert rows.state_text(story, 11) == "Step 2 is due now" and rows.state_text(story) == "Step 2 is due on Day 11"
    story.cut_short_day, story.cut_short_reason = 12, MAIN_DIED
    assert rows.state_text(story, 14) == f"Ended on Day 12 (2 days ago): {story.main.name} has died"


def test_texts_are_shown_as_they_are():
    """The language models and the player write them, so nothing in them may change the page"""
    entry = SimpleNamespace(person=SimpleNamespace(name="A<b", key='A"<b§'), text='</details><script>"', state="")
    editable, what_happens = Editable("story", 1), "First & last.\nA line.\n\n\n\n<b>Then</b> that."
    text = reading.passage(editable, 1, "One <i>", "Day 1", what_happens, [entry])
    assert "<p>First &amp; last.<br>A line.</p><p>&lt;b&gt;Then&lt;/b&gt; that.</p>" in text and "One &lt;i&gt;" in text
    assert "<dt>A&lt;b</dt>" in text and "<p>&lt;/details&gt;&lt;script&gt;&quot;</p>" in text and "<script>" not in text
    assert texts_in(text) == {("step", 1): what_happens, ("memory", 1, 'A"<b§'): '</details><script>"'} # And come back from the box as they were
    assert "<h4>" not in (alone := reading.passage(editable, 1, "", "", "Alone.", [])) and "<dl" not in alone and "+ Add somebody" in alone
    assert "&lt;i&gt;</h2>" in editable.title("<i>") and texts_in(editable.title("<i>")) == {("text", "title", ""): "<i>"}
    assert "<script>" not in Editable("story", 1, Changed(("step", 1), "<script>", True)).text(("step", 1), "One.")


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


@pytest.mark.parametrize("build, change, expected", [
    (build_drives, lambda tables: StoryDrives(tables).set_used("money", False), [rows.NOT_TICKED, "Money"]),
    (build_results, lambda tables: StepResults(tables).change("success", chance=70), [rows.TICKED, "Success", "70"]),
])
def test_a_page_that_is_opened_again_shows_what_was_changed(world: World, build, change, expected):
    """The page is only built once, when Mantella starts"""
    with gr.Blocks() as blocks:
        build(world.config)
    [load] = [block_fn for block_fn in blocks.fns if any(event == "load" for _, event in block_fn.targets)]
    change(StoryTables(TableFolders.from_config(world.config)))
    values = load.fn()
    assert len(values) == len(load.outputs) and isinstance(load.outputs[0], gr.Dataframe)
    first = values[0].iloc[0].tolist()
    assert [first[0], first[1], *first[3:4]] == expected


def test_saving_on_a_page_that_is_opened_again_keeps_the_tags_from_before(world: World):
    with gr.Blocks() as blocks:
        with gr.Tab("World") as tab:
            build_homes(world.config, tab)
    [load] = [block_fn for block_fn in blocks.fns if any(event == "load" for _, event in block_fn.targets)]
    [save] = [block_fn for block_fn in blocks.fns if block_fn.fn and block_fn.fn.__name__ == "save"]
    assert load.outputs == save.inputs and [box.label for box in load.outputs] == list(HOLD_NAMES.values())
    first, second = list(HOLD_NAMES)[:2]
    assert save.fn("my_village, my_farm", *[""] * (len(HOLD_NAMES) - 1)) == "Saved."
    boxes = load.fn() # The player opens the page again, and adds a tag for another hold
    boxes[1] = "other_place"
    assert save.fn(*boxes) == "Saved."
    tags = HoldTags(StoryTables(TableFolders.from_config(world.config)))
    assert tags.own_tags_of(first) == ["my_village", "my_farm"] and tags.own_tags_of(second) == ["other_place"]


def test_the_tags_of_the_holds(world: World, tables: StoryTables):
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
    assert not last(section.start(0))[FOR_YOU]["visible"]
    main = world.story.main.name
    world.judge.wants = {main: "They need a good lie"}
    page = last(section.next_step(1))
    assert f"<strong>{main} wants to talk to you.</strong> They need a good lie" in page[HEADER]
    assert page[FOR_YOU]["visible"] and f"- **{main} wants to talk to you.** *{world.story.title}*" in page[FOR_YOU]["value"]
    world.judge.wants = {main: ""}
    assert last(section.next_step(1))[HEADER].endswith(f"<div><strong>{main} wants to talk to you.</strong></div></div>")
    world.talk_to(main)
    world.tell(main)
    world.save_talk(main)
    assert "wants to talk to you" not in section.show(1)[HEADER]


def test_why_nobody_comes_to_talk(world: World, section: StoriesSection):
    list(section.start(0))
    main = world.story.main.name
    world.judge.wants = {main: "a reason"}
    list(section.next_step(1))
    assert "Nobody in a story comes" not in section.show(1)[STATUS] and f"<strong>{main} wants to talk to you.</strong>" in section.show(1)[HEADER]
    world.config.world_stories_enabled = False
    shown_now = section.show(1)
    assert "World Stories is turned off" in shown_now[STATUS] and "world-notice-warning" in shown_now[STATUS] and "wants to talk to you" not in shown_now[HEADER]
    world.config.world_stories_enabled = True
    world.is_add_on_new = False
    world.answer_questions(world.send_day(11))
    assert world.stories.wait_until_idle() and "add-on in your game is too old" in section.show(1)[STATUS]


@pytest.fixture
def waiting(world: World, section: StoriesSection) -> str:
    """The main person of the only story waits for the player, and the game has heard of it. Returns their name"""
    list(section.start(0))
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
    before = page[HEADER]
    assert f"<div><strong>{waiting} is waiting for you at Dragonsreach.</strong></div><div>{waiting}: You have agreed to come along</div>" in before
    assert "the story goes on without you 1 day after your game has heard of it." in before and fields_in(before)["Where it stands"] == "Waits for you"
    world.hear()
    page = section.show(1)
    assert escape("If you don't come, the story goes on without you on Day 12 (tomorrow).") in page[HEADER]
    assert shown(page[STORIES]).loc[0, "Where it stands"] == "Waits for you until Day 12 (tomorrow)"
    assert page[FOR_YOU]["visible"] and page[FOR_YOU]["value"] == f"### For You\n\n- **{waiting} is waiting for you at Dragonsreach.** Until Day 12 (tomorrow). *{world.story.title}*"
    assert not section.show()[WITHOUT_ME]["visible"] # No story is open
    world.config.definitions.get_config_value_definition("world_stories_days_waits").value = 0
    world.config.sync_world_stories_settings_from_definitions()
    page = section.show(1)
    assert "The story waits until you come." in page[HEADER] and shown(page[STORIES]).loc[0, "Where it stands"] == "Waits for you"
    assert f"at Dragonsreach.** *{world.story.title}*" in page[FOR_YOU]["value"] # No day
    world.config.world_stories_enabled = False
    assert not section.show(1)[FOR_YOU]["visible"] and not section.show(1)[WITHOUT_ME]["visible"] and "waiting for you" not in section.show(1)[HEADER]


def test_go_on_without_me(world: World, section: StoriesSection, waiting: str):
    page = last(section.go_on_without_me(1))
    assert page[MESSAGE].startswith("Step 2 of") and steps_on(page) == 2 and not page[WITHOUT_ME]["visible"]
    assert "Nobody waits for you" in last(section.go_on_without_me(1))[MESSAGE]


def test_how_a_story_that_is_over_is_shown(world: World):
    """It says that it is over, but not whether the goal was reached"""
    world.config.world_stories_most_steps = 6
    world.with_story(steps=2)
    world.writer.status = "ends"
    world.day(12)
    story, results = world.story, world.results()
    name = next(result.name for result in results.items() if result.id == story.steps[2].result_id)
    assert rows.state_text(story, 13) == "Ended on Day 12 (yesterday)" and fields_in(rows.story_header(story, 13, Editable("story", 1)))["Where it stands"] == "Ended on Day 12 (yesterday)"
    text = rows.story_text(story, 13, results, Editable("story", 1))
    assert all(f"<h4>Step {number} · {escape(result)} <span>" in text for number, result in enumerate(["The beginning", rows.result_name(2, story.steps[1], results), f"{name} (the ending)"], start=1))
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
    today = world.today
    thirteenth, fourteenth = reading.day_text(13, today), reading.day_text(14, today)
    assert shown(page[STORIES]).loc[0, "Where it stands"] == f"Waits until {thirteenth}, when {ANNA} will meet you"
    title = f"*{world.story.title}*"
    assert page[FOR_YOU]["value"].split("\n- ")[1:] == [f"**{ANNA} has agreed to meet you on {thirteenth}.** {title}", f"**Bjorn Oakhand has agreed to meet you on {fourteenth}.** {title}"]
    assert f"<strong>{ANNA} has agreed to meet you on {thirteenth}.</strong>" in page[HEADER] and f"<strong>Bjorn Oakhand has agreed to meet you on {fourteenth}.</strong>" in page[HEADER]
    assert not page[WITHOUT_ME]["visible"]
    world.day(13)
    page = section.show(1)
    assert f"<strong>{ANNA} will meet you at The Bannered Mare on Day 13 (today) at 8 PM.</strong>" in page[HEADER] and escape("If you don't come within 3 hours, the story goes on without you.") in page[HEADER]
    assert shown(page[STORIES]).loc[0, "Where it stands"] == "Waits for you until Day 13 (today)" and page[WITHOUT_ME]["visible"]
    assert f"- **{ANNA} will meet you at The Bannered Mare on Day 13 (today) at 8 PM.** {title}" in page[FOR_YOU]["value"] # Its day is not said twice


def test_a_whole_day_and_somebody_else_who_waits_now(world: World):
    world.with_story()
    agree(world, {ANNA: 11, "Bjorn Oakhand": None}) # type: ignore[dict-item]
    world.day(11)
    story, waiting = world.story, world.stories.who_waits(WORLD_ID, 1)
    header = rows.story_header(story, 11, Editable("story", 1), waiting=waiting, days_waits=1)
    assert "will meet you at The Bannered Mare on Day 11 (today).</strong>" in header and header.count("world-call") == 2 and escape("If you don't come that day, they stop waiting.") in header
    assert "Bjorn Oakhand is waiting for you at The Bannered Mare." in header and "they stop waiting 1 day after your game has heard of it." in header


def test_a_meeting_from_the_game_on_the_page(world: World, section: StoriesSection):
    world.with_story()
    world.hear(Meeting(world.in_game(ANNA), "Dragonsreach", "a reason", day=11))
    assert shown(section.show(1)[STORIES]).loc[0, "Where it stands"] == f"Waits until {ANNA} has met you at Dragonsreach on Day 11 (tomorrow)"
    assert f"- **{ANNA} will meet you at Dragonsreach on Day 11 (tomorrow).** *{world.story.title}*" in section.show()[FOR_YOU]["value"]
    world.hear(Meeting(world.in_game(ANNA), "Dragonsreach", "a reason")) # An older add-on doesn't say the day
    assert shown(section.show(1)[STORIES]).loc[0, "Where it stands"] == f"Waits until {ANNA} has met you at Dragonsreach"
    world.hear(Meeting(world.in_game(ANNA), "Dragonsreach", "a reason", day=40)) # Too far away, so the story doesn't wait
    assert "Step 2 is due" in shown(section.show(1)[STORIES]).loc[0, "Where it stands"]


def test_the_top_of_the_page_says_what_a_day_is(world: World, section: StoriesSection):
    status = section.show()[STATUS]
    assert f'<div class="world-status-value">{WORLD_ID}</div>' in status and "world-notice" not in status
    assert fields_in(status)["Today in your game"] == "Day 10"
    message = reading.status_panel("Ado1", 12, "Day 10: step 2 of <A Debt> was written.", "It is off.", "Writing step 2")
    assert '<div class="world-status-news">2 days ago: step 2 of &lt;A Debt&gt; was written.</div>' in message
    assert '<div class="world-notice world-notice-warning">It is off.</div><div class="world-notice">Writing step 2...</div>' in message
    early = reading.status_panel("Ado1", None, NOTHING_YET) # The game has not said the day either
    assert "Today in your game" not in early and f">{NOTHING_YET}<" in early


def test_a_day_with_nothing_to_write_is_not_news(world: World, section: StoriesSection):
    def status_after(message: str) -> str:
        with world.stories.store(WORLD_ID).changing() as record:
            record.last_message = message
        return section.show()[STATUS]
    assert "What happened last" not in section.show()[STATUS] # The check of day 10 had nothing to do
    assert ">Yesterday: A Debt has begun, a story about Anna.<" in status_after("Day 9: A Debt has begun, a story about Anna.")
    assert NOTHING_YET in status_after("")


def test_nothing_is_said_about_it_without_stories(world: World, section: StoriesSection):
    world.config.world_stories_enabled = False
    assert "turned off" not in section.show()[STATUS]
