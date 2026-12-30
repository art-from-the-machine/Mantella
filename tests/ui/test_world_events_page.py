"""Builds the World Events section of the World tab and drives its handlers the way the UI would. Also the buttons in the two editors"""
from types import SimpleNamespace

import gradio as gr
import pandas as pd
import pytest

from src.config.definitions.game_definitions import GameEnum
from src.llm.client_base import ClientBase
from src.ui import settings_ui_constructor, start_ui, tag_editor_page, world_events_page, world_stories_page
from src.ui import world_events_rows as rows
from src.ui.npc_labels import build_labels_and_map
from src.ui.start_ui import StartUI
from src.ui.world_events_page import EventsSection, build_world_events_page, start_event_messages
from src.ui.world_stories_page import ListSection
from src.ui.world_stories_rows import DRIVE_HEADERS, NOT_TICKED, drive_rows
from src.world_events.event import Event
from src.world_events.event_context import EventDrives
from src.world_events.world_events import WorldEvents
from src.world_stories.story import GONE
from src.world_stories.story_drives import StoryDrives
from src.world_stories.story_tables import StoryTables
from tests.only_this_pc import only_this_pc # noqa: F401 (no test here may reach a language model)
from tests.world_events.event_world import ANNA, KARI, WORLD_ID, EventWorld

(STATUS, EVENTS, HINT, MESSAGE, NUMBER, TEXT_KEY, MEMORY_KEY, EVENT_BOX, HEADER, WHAT_HAPPENS, TEXTS, TEXT_EDITOR, MEMORIES, MEMORY_EDITOR, CONFIRM, NEW_PERSON,
 NEW_MEMORY) = range(17)


def shown(value):
    return value["value"] if isinstance(value, dict) else value


def last(values):
    return list(values)[-1]


@pytest.fixture
def world(tmp_path, default_config, monkeypatch) -> EventWorld:
    """With the background thread, as the page waits for it. The settings are typed into the page"""
    world = EventWorld(str(tmp_path), default_config)
    for name, value in {"enabled": True, "at_once": 0, "additional": 0, "days_shortest": 1, "days_longest": 1}.items():
        default_config.definitions.get_config_value_definition(f"world_events_{name}").value = value
    default_config.sync_world_events_settings_from_definitions()
    world.stories = WorldEvents(world.make_context())
    monkeypatch.setattr(settings_ui_constructor, "_game_manager_ref", SimpleNamespace(world_events=world.stories, world_stories=None))
    monkeypatch.setattr(world_stories_page, "SECONDS_BETWEEN_LOOKS", 0.01)
    return world


@pytest.fixture
def section(world: EventWorld) -> EventsSection:
    world.answer_questions(world.send_day(10))
    assert world.world_events.wait_until_idle()
    return EventsSection(world.config)


# --- Building ---

def test_the_section_can_be_built(world: EventWorld):
    with gr.Blocks() as blocks:
        with gr.Tab("World") as tab:
            build_world_events_page(world.config, tab)
    names = {block_fn.fn.__name__ for block_fn in blocks.fns if block_fn.fn}
    assert {"show", "on_event", "on_text", "on_memory", "start_event", "event_again", "ask_delete_event", "delete_event", "save_event_text", "save_what_happens", "save_event_memory",
            "remove_from_event", "add_to_event"} <= names
    for block_fn in blocks.fns: # Every handler returns as many values as it has outputs
        if block_fn.fn and block_fn.fn.__name__ == "show":
            assert len(block_fn.fn()) == len(block_fn.outputs)


def test_the_section_while_mantella_is_loading_and_for_fallout(world: EventWorld, monkeypatch):
    monkeypatch.setattr(settings_ui_constructor, "_game_manager_ref", None)
    section = EventsSection(world.config)
    assert "still loading" in section.show()[STATUS] and "still loading" in last(section.start_event(0))[MESSAGE] and "still loading" in section.delete_event(1)[MESSAGE]
    assert last(start_event_messages(world.config, tag="whiterun")) == world_stories_page.STILL_LOADING
    world.config.game = GameEnum.FALLOUT4
    with gr.Blocks() as blocks:
        with gr.Tab("World") as tab:
            build_world_events_page(world.config, tab)
    assert not blocks.fns


# --- The events ---

def test_the_way_through_the_page(world: EventWorld, section: EventsSection):
    empty = section.show()
    assert empty[HINT] == world_events_page.NO_EVENTS and not empty[EVENTS]["visible"] and WORLD_ID in empty[STATUS]
    all_values = list(section.start_event(0))
    assert "Inventing an event" in all_values[0][MESSAGE] and "has happened" in all_values[-1][MESSAGE]
    assert all_values[-1][HINT] == world_events_page.CLICK_AN_EVENT

    opened = section.on_event(SimpleNamespace(index=[0, 2]))
    event = world.event
    assert opened[NUMBER] == 1 and opened[EVENT_BOX]["visible"] and event.main.name in opened[HEADER] and "Day 10: Has happened" in opened[HEADER]
    assert opened[WHAT_HAPPENS] == event.what_happens and opened[HINT] == ""
    assert opened[MEMORIES]["Person"].tolist() == [entry.person.name for entry in event.memories]
    assert all(not opened[box]["visible"] for box in (TEXT_EDITOR, MEMORY_EDITOR, CONFIRM))

    again = last(section.event_again(1))
    assert "has happened" in again[MESSAGE] and again[NUMBER] == 1 and again[WHAT_HAPPENS] == world.event.what_happens != event.what_happens

    button, question = section.ask_delete_event()
    assert button["visible"] and question == "Delete this event, and everybody's memories of it? It can't be brought back."
    deleted = section.delete_event(1)
    assert deleted[HINT] == world_events_page.NO_EVENTS and deleted[NUMBER] == 0 and not deleted[EVENT_BOX]["visible"] and "was deleted" in deleted[MESSAGE]
    assert not world.all_memories()


def test_the_list_of_events(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    event = world.event
    [row] = shown(section.show()[EVENTS]).to_dict("records")
    assert list(row) == rows.EVENT_HEADERS
    assert list(row.values()) == [event.title, "Day 10", event.main.name, ", ".join(other.person.name for other in event.others), event.drive.name, event.tag, "Whiterun Hold", "Has happened"]


def test_the_newest_event_comes_first_and_one_that_waits_says_so(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    world.answer_questions(world.send_day(12))
    assert world.world_events.wait_until_idle()
    last(section.start_event(0))
    world.answer_questions(world.send_day(10))
    assert world.world_events.wait_until_idle()
    table = shown(section.show()[EVENTS])
    assert table["Day"].tolist() == ["Day 12", "Day 10"] and table["Status"].tolist() == ["Has not happened yet", "Has happened"]
    assert section.open_event(0)[NUMBER] == 2 and section.open_event(1)[NUMBER] == 1


def test_the_rows_without_others_or_a_tag(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    event = world.event
    event.others, event.memories, event.tag, event.hold = [], [], "", "whiterun_hold"
    assert rows.event_rows([event])[0][3:7] == ["Nobody", event.drive.name, "whiterun_hold (whole hold)", "Whiterun Hold"]
    old = event.to_dict()
    del old["tag"]
    old["hold"] = ""
    assert rows.event_rows([Event.from_dict(old)])[0][5:7] == ["Not known", "Not known"]


# --- Changing ---

def test_changing_texts(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    event = world.event
    labels = [label for label, _ in rows.text_rows(event)]
    assert labels[:7] == list(rows.FORM_LABELS.values()) and len(labels) == 7 + 2 * len(event.others)
    key, box, text = section.on_text(1, SimpleNamespace(index=[labels.index("Goal"), 1]))
    assert box["visible"] and text["value"] == event.goal and text["label"] == "Goal"
    assert section.save_event_text(1, key, "a new goal")[MESSAGE] == "Saved." and world.event.goal == "a new goal"
    for position, label in enumerate(labels): # Every row leads to the text it shows
        key, _, text = section.open_text(1, position)
        assert text["label"] == label
        assert section.save_event_text(1, key, f"new {position}")[MESSAGE] == "Saved."
    assert [text for _, text in rows.text_rows(world.event)] == [f"new {position}" for position in range(len(labels))]
    assert "can't be empty" in section.save_event_text(1, key, "")[MESSAGE]
    assert section.save_what_happens(1, "All is new.")[WHAT_HAPPENS] == "All is new." and world.event.what_happens == "All is new."


def test_changing_memories(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    main = world.event.main.name
    key, box, text = section.on_memory(1, SimpleNamespace(index=[0, 1]))
    assert box["visible"] and text["label"] == f"What {main} remembers" and "remembers" in text["value"]
    assert section.save_event_memory(1, key, "A new memory.")[MEMORIES].iloc[0, 1] == "A new memory."
    assert "- A new memory." in world.memories(main)
    refused = section.add_to_event(1, "Nobody Known", "text")
    assert "nobody with this name" in refused[MESSAGE] and "value" not in refused[NEW_PERSON] and "value" not in refused[NEW_MEMORY] # What was typed stays
    added = section.add_to_event(1, KARI, "Kari saw it.")
    assert added[MESSAGE] == "Kari Hook is part of this event now." and added[NEW_PERSON]["value"] == added[NEW_MEMORY]["value"] == ""
    row = added[MEMORIES]["Person"].tolist().index(KARI)
    removed = section.remove_from_event(1, section.open_memory(1, row)[0])
    assert removed[MESSAGE] == "Kari Hook remembers nothing of this event any more." and not world.memories(KARI)


def test_a_memory_that_is_gone(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    main = world.event.main.name
    with open(world.memory_path(main), "w", encoding="utf-8") as f:
        f.write("All gone.\n\n")
    assert section.show(1)[MEMORIES]["Person"].tolist()[0] == f"{main} (no longer in their memories)"
    assert "have been shortened" in section.save_event_memory(1, section.open_memory(1, 0)[0], "Too late.")[MESSAGE]
    event = world.event
    event.memories[0].state = GONE
    assert rows.memory_rows(event)[0][0].endswith("(no longer in their memories)")


def test_clicks_on_something_that_is_gone(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    assert section.open_event(9)[NUMBER] == section.open_event(-1)[NUMBER] == section.show(7)[NUMBER] == 0
    assert section.open_text(7, 0)[0] == section.open_text(1, 99)[0] == section.open_memory(7, 0)[0] == section.open_memory(1, 99)[0] == ""
    assert "no longer exists" in last(section.event_again(7))[MESSAGE] and "no longer exists" in section.delete_event(7)[MESSAGE]
    assert "no longer part" in section.remove_from_event(1, "nobody")[MESSAGE] and "no longer part" in section.save_event_text(1, "wants\nnobody", "text")[MESSAGE]
    key = section.open_text(1, 7)[0]
    section.delete_event(1)
    assert "no longer part" in section.save_event_text(1, key, "text")[MESSAGE] and "no longer exists" in section.save_what_happens(1, "text")[MESSAGE]


def test_a_failed_request_says_why(world: EventWorld, section: EventsSection):
    world.writer.answer_next(ConnectionError("no credit"))
    assert "no credit" in last(section.start_event(0))[MESSAGE]


def test_settings_on_the_page_count_at_once(world: EventWorld, section: EventsSection):
    definitions = world.config.definitions
    definitions.get_config_value_definition("world_events_people").value = 1
    definitions.get_config_value_definition("world_events_enabled").value = False # The buttons work anyway
    message = last(section.start_event(0))[MESSAGE]
    assert len(world.event.suggested) == 1, message


# --- The drives ---

def test_the_drives_for_events_do_not_reach_the_stories(world: EventWorld):
    tables = StoryTables(world.folders)
    section = ListSection(EventDrives(tables), DRIVE_HEADERS, drive_rows, "Drive")
    before = [drive.name for drive in StoryDrives(tables).items()]
    assert section.show()[0].iloc[:, 1].tolist() == before
    assert section.click("", 0, 0)[0].iloc[0, 0] == NOT_TICKED
    values = section.add("Cheese", "They love cheese.")
    assert len(values[0]) == len(before) + 1
    assert [drive.name for drive in StoryDrives(tables).items()] == before and all(drive.is_used for drive in StoryDrives(tables).items())


# --- The buttons in the two editors, and the whole page ---

def test_the_messages_of_the_buttons_in_the_editors(world: EventWorld, section: EventsSection):
    assert "an event about Anna Longhair" in last(start_event_messages(world.config, about=world.person(ANNA)))
    assert "already in an event on this day" in last(start_event_messages(world.config, about=world.person(ANNA)))
    assert "has happened" in last(start_event_messages(world.config, tag="ragged_flagon"))


@pytest.fixture
def whole_page(world: EventWorld, monkeypatch) -> gr.Blocks:
    """Without the model lists of the services. No test may ask for them, and every try would only be repeated after a pause"""
    monkeypatch.setattr(ClientBase, "get_model_list", staticmethod(lambda *args, **kwargs: ClientBase.custom_model_list()))
    return StartUI(world.config).create_main_block()


def handler(blocks: gr.Blocks, name: str, inputs: int):
    """The handler with this name and number of inputs. The Bio Editor and the Tag Editor use the same names"""
    [found] = [block_fn.fn for block_fn in blocks.fns if block_fn.fn and block_fn.fn.__name__ == name and len(block_fn.inputs) == inputs]
    return found


def test_the_world_tab_shows_stories_and_then_events(whole_page: gr.Blocks):
    headings = [str(block.value).strip().split("\n")[0] for block in whole_page.blocks.values() if isinstance(block, gr.Markdown)]
    order = ["# World Stories", "## Stories", "# World Events", "## Events"]
    assert [heading for heading in headings if heading in order] == order
    buttons = [block.value for block in whole_page.blocks.values() if isinstance(block, gr.Button)]
    for name in ("Start a Story", "Start an Event", "Start an Event About This NPC", "Start an Event with This Tag", "Write This Event Again", "Delete This Event"):
        assert buttons.count(name) == 1, name
    texts = [str(block.value) for block in whole_page.blocks.values() if isinstance(block, gr.Markdown)]
    assert sum("New stories and events begin in the hold where you are" in text for text in texts) == 1


def test_the_button_in_the_bio_editor(whole_page: gr.Blocks, monkeypatch):
    asked = []
    monkeypatch.setattr(start_ui, "start_event_messages", lambda config, about=None, tag="": iter([asked.append(about) or "an event"]))
    monkeypatch.setattr(start_ui, "start_story_messages", lambda config, about=None, tag="": iter([asked.append(about) or "a story"]))
    df = pd.DataFrame([{"name": ANNA, "base_id": "00A001", "race": "Nord", "ref_id": "00B001"}, {"name": KARI, "base_id": "00A00B", "race": "Nord", "ref_id": None}])
    labels = build_labels_and_map(df)[0]
    assert labels == [f"{ANNA} (00A001) — Nord", f"{KARI} (00A00B) — Nord"]
    for name, answer in (("on_start_event", "an event"), ("on_start_story", "a story")):
        start = handler(whole_page, name, inputs=2)
        assert last(start(labels[0], df)) == last(start(labels[1], df)) == answer
        assert [(person.name, person.base_id, person.ref_id) for person in asked] == [(ANNA, "00A001", "00B001"), (KARI, "00A00B", "")]
        assert last(start(None, df)) == "Pick an NPC first." and len(asked) == 2
        asked.clear()


def test_the_button_in_the_tag_editor(whole_page: gr.Blocks, monkeypatch):
    monkeypatch.setattr(tag_editor_page, "start_event_messages", lambda config, about=None, tag="": iter([f"an event with {tag}"]))
    start = handler(whole_page, "on_start_event", inputs=1)
    assert last(start({"tag": "ragged_flagon"})) == "an event with ragged_flagon" and last(start({})) == "Open a tag first."
