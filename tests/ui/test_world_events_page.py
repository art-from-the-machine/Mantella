"""Builds the World Events section of the World tab and drives its handlers the way the UI would. Also the buttons in the two editors"""
import time
from html import escape
from types import SimpleNamespace

import gradio as gr
import pandas as pd
import pytest
from gradio.state_holder import SessionState

from src.config.definitions.game_definitions import GameEnum
from src.config.definitions.world_definitions import WorldDefinitions, WorldEventsDefinitions
from src.llm.client_base import ClientBase
from src.ui import settings_ui_constructor, start_ui, tag_editor_page, world_events_page, world_stories_page
from src.ui import world_events_rows as rows
from src.ui import world_reading as reading
from src.ui.npc_labels import build_labels_and_map
from src.ui.start_ui import StartUI
from src.ui.world_editing import Editable, button_id
from src.ui.world_events_page import EventsSection, build_world_events_page, start_event_messages
from src.ui.world_stories_page import ListSection, OpenItem, StartMessages
from src.ui.world_stories_rows import DRIVE_HEADERS, NOT_TICKED, drive_rows
from src.world_events.event import Event
from src.world_events.event_context import EventDrives
from src.world_events.event_editor import EventEditor
from src.world_events.world_events import WorldEvents
from src.world_stories.story_drives import StoryDrives
from src.world_stories.story_tables import StoryTables
from tests.only_this_pc import only_this_pc # noqa: F401 (no test here may reach a language model)
from tests.ui.world_edits import fields_in, questions_in, sent, texts_in
from tests.world_events.event_world import ANNA, KARI, WORLD_ID, EventWorld
from tests.world_stories.story_world import HOLD_IDS

(STATUS, EVENTS, HINT, MESSAGE, NUMBER, OVERVIEW, EVENT_BOX, HEADER, EVENT_MESSAGE, READING, ABOUT, NUMBERS) = range(12)


def click_row(section: EventsSection, row: int, page: list | None = None) -> list:
    """page: the one the player clicks on. None for one that is up to date"""
    return section.on_event((page or section.show())[NUMBERS], OpenItem(), SimpleNamespace(index=[row, 2]))


def shown(value):
    return value["value"] if isinstance(value, dict) else value


def draw_alone(draw) -> None:
    """Without the switch and the settings around it"""
    draw()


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
            build_world_events_page(world.config, draw_alone, tab)
    names = {block_fn.fn.__name__ for block_fn in blocks.fns if block_fn.fn}
    assert {"refresh", "on_event", "start_event", "event_again", "save_event_edit"} <= names
    assert {button_id("event"), button_id("event", is_written=True)} <= {block.elem_id for block in blocks.blocks.values()} # The browser presses them
    arguments = {"refresh": (0, OpenItem()), "save_event_edit": (sent(1, ("step", 1), "text"), OpenItem())}
    for block_fn in blocks.fns: # Every handler returns as many values as it has outputs
        if block_fn.fn and block_fn.fn.__name__ in arguments and len(block_fn.inputs) == 2: # The fields for a new event also have a refresh()
            assert len(block_fn.fn(*arguments[block_fn.fn.__name__])) == len(block_fn.outputs), block_fn.fn.__name__


def test_the_section_while_mantella_is_loading_and_for_fallout(world: EventWorld, monkeypatch):
    monkeypatch.setattr(settings_ui_constructor, "_game_manager_ref", None)
    section = EventsSection(world.config)
    assert "still loading" in section.show()[STATUS] and "still loading" in last(section.start_event(0))[MESSAGE] and "still loading" in section.save_event_edit(sent(1, ("delete",)))[MESSAGE]
    assert last(start_event_messages(world.config, tag="whiterun")) == world_stories_page.STILL_LOADING
    world.config.game = GameEnum.FALLOUT4
    with gr.Blocks() as blocks:
        with gr.Tab("World") as tab:
            build_world_events_page(world.config, draw_alone, tab)
    assert not blocks.fns


# --- The events ---

def test_the_way_through_the_page(world: EventWorld, section: EventsSection):
    empty = section.show()
    assert empty[HINT] == world_events_page.NO_EVENTS and not empty[EVENTS]["visible"] and WORLD_ID in empty[STATUS]
    assert fields_in(empty[STATUS])["Today in your game"] == "Day 10"
    assert "What happened last" not in empty[STATUS] # The check of day 10 had nothing to do, which is not news
    with world.stories.store(WORLD_ID).changing() as record:
        record.last_message = ""
    assert world_stories_page.NOTHING_YET in section.show()[STATUS]
    all_values = list(section.start_event(0))
    assert "Inventing an event" in all_values[0][MESSAGE] and "has happened" in all_values[-1][MESSAGE]
    assert all_values[-1][HINT] == world_events_page.CLICK_AN_EVENT

    opened = click_row(section, 0)
    event = world.event
    assert opened[NUMBER] == 1 and opened[EVENT_BOX]["visible"] and fields_in(opened[HEADER])["Day"] == "Day 10 (today)"
    assert not opened[OVERVIEW]["visible"] and all_values[-1][OVERVIEW]["visible"]
    assert texts_in(opened[READING]) == {("step", 1): event.what_happens, **{("memory", 1, entry.person.key): entry.text for entry in event.memories}}
    assert "What everybody remembers" in opened[READING] and "Remove From This Event" in opened[READING]

    questions = questions_in(opened[HEADER])
    assert questions == {("again",): f"Write a different event with {event.main.name} and the same drives? It replaces this one, also in everybody's memories.",
                         ("delete",): "Delete this event, and everybody's memories of it? It can't be brought back."}
    again = last(section.event_again(sent(1, ("again",))))
    assert "has happened" in again[MESSAGE] and escape(again[MESSAGE]) in again[HEADER] and again[EVENT_MESSAGE] == "" and again[NUMBER] == 1
    assert texts_in(again[READING])[("step", 1)] == world.event.what_happens != event.what_happens
    deleted = section.save_event_edit(sent(1, ("delete",)))
    assert deleted[HINT] == world_events_page.NO_EVENTS and deleted[NUMBER] == 0 and not deleted[EVENT_BOX]["visible"] and "was deleted" in deleted[MESSAGE]
    assert not world.all_memories()


def test_the_list_is_short_and_the_open_event_shows_the_rest(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    event = world.event
    [row] = shown(section.show()[EVENTS]).to_dict("records")
    assert list(row) == rows.EVENT_HEADERS
    assert list(row.values()) == [event.title, event.main.name, "Whiterun Hold", "Day 10 (today)"]
    page = section.show(1)
    others = ", ".join(other.person.name for other in event.others)
    assert f">{escape(event.title)}</h2>" in page[HEADER] and "world-call" not in page[HEADER]
    assert fields_in(page[HEADER]) == {"Main person": event.main.name, "Also in it": others, "Hold": "Whiterun Hold", "Day": "Day 10 (today)"}
    assert f"<dt>Drive</dt><dd><p>{escape(event.drive.name)}: " in page[ABOUT] and f"<dt>Tag</dt><dd><p>{event.tag}</p></dd>" in page[ABOUT] and "<dt>Title</dt>" not in page[ABOUT]


def test_what_the_player_opens_while_an_event_is_written_stays_open(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    open_item = OpenItem()
    writing = section.event_again(sent(1, ("again",)), open_item)
    assert next(writing)[NUMBER] == 1
    OpenItem.remember(open_item, 0) # Back to All Events
    page = last(writing)
    assert page[NUMBER] == 0 and page[OVERVIEW]["visible"] and "has happened" in page[MESSAGE]


def test_two_events_can_be_written_again_and_one_can_be_deleted_meanwhile(world: EventWorld, section: EventsSection):
    for _ in range(2):
        last(section.start_event(0))
    world.writer.while_asking = lambda: time.sleep(0.1)
    before, open_item = [event.what_happens for event in world.all], OpenItem()
    first = section.event_again(sent(1, ("again",)), open_item)
    next(first)
    assert "This event is being written already" in last(section.event_again(sent(1, ("again",)), open_item))[MESSAGE]
    second = section.event_again(sent(2, ("again",)), open_item) # The player has opened the other one
    next(second)
    [page] = list(first)
    assert "has happened" in page[EVENT_MESSAGE] and page[READING] == gr.update()
    assert last(second)[NUMBER] == 2 and not set(before) & {event.what_happens for event in world.all}

    writing = section.event_again(sent(1, ("again",)), open_item)
    next(writing)
    assert "was deleted" in section.save_event_edit(sent(1, ("delete",)), open_item)[MESSAGE]
    assert list(writing) == [[gr.update()] * 12] # The page keeps saying so
    assert world.world_events.wait_until_idle() and world.event.number == 2


OTHER_WORLD = "Bob2"


def click_with(section: EventsSection, page: list, now: OpenItem) -> list:
    """On the first event in the list"""
    return section.on_event(page[NUMBERS], now, SimpleNamespace(index=[0, 0]))


def load_other_save(world: EventWorld) -> None:
    world.world_events.on_day(OTHER_WORLD, "Bob", 5, HOLD_IDS[world.hold], True)


@pytest.mark.parametrize("click", [
    click_with,
    lambda section, page, now: section.go_back(now),
    lambda section, page, now: section.refresh(1, now),
    lambda section, page, now: last(section.start_event(0, open_item=now)),
    lambda section, page, now: last(section.event_again(sent(1, ("again",)), now)),
    lambda section, page, now: section.save_event_edit(sent(1, ("step", 1), "A text for the first playthrough"), now),
    lambda section, page, now: section.save_event_edit(sent(1, ("delete",)), now),
], ids=["list", "back", "refresh", "start", "again", "text", "delete"])
def test_a_click_after_another_save_was_loaded_changes_nothing(world: EventWorld, section: EventsSection, click):
    """The events of both playthroughs have the same numbers"""
    def events_of_other() -> list[Event]:
        return EventEditor(world.world_events).events(OTHER_WORLD)
    last(section.start_event(0))
    load_other_save(world)
    last(section.start_event(0))
    [other] = events_of_other()
    world.send_day(10)
    assert world.world_events.wait_until_idle() and world.event.number == other.number == 1

    now = OpenItem()
    page = section.refresh(0, now)
    assert world.event.title in click_with(section, page, now)[HEADER]
    before, requests = repr(world.all), world.requests
    load_other_save(world)
    page = click(section, page, now)
    assert page[MESSAGE] == world_stories_page.OTHER_PLAYTHROUGH and page[NUMBER] == 0 and page[OVERVIEW]["visible"] and OTHER_WORLD in page[STATUS]
    assert events_of_other() == [other] and repr(world.all) == before and world.requests == requests
    page = click_with(section, page, now) # From now on, everything is about the other playthrough
    assert page[NUMBER] == 1 and page[MESSAGE] == "" and other.title in page[HEADER]


def test_another_save_is_loaded_while_an_event_is_written_again(world: EventWorld, section: EventsSection):
    """It still belongs to its own playthrough"""
    last(section.start_event(0))
    now, before = OpenItem(), world.event.what_happens
    world.writer.while_asking = lambda: time.sleep(0.1)
    writing = section.event_again(sent(1, ("again",)), now)
    next(writing)
    load_other_save(world)
    page = last(writing)
    assert world.event.what_happens != before and world.event.title in page[HEADER] and WORLD_ID in page[STATUS]
    assert not EventEditor(world.world_events).events(OTHER_WORLD)


def test_a_click_opens_the_event_the_row_shows(world: EventWorld, section: EventsSection):
    """Also if another one has happened since the list was drawn"""
    listed = last(section.start_event(0))
    last(section.start_event(0))
    assert click_row(section, 0, listed)[NUMBER] == 1 and click_row(section, 0)[NUMBER] == 2


def test_the_newest_event_comes_first_and_one_that_waits_says_so(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    world.answer_questions(world.send_day(12))
    assert world.world_events.wait_until_idle()
    last(section.start_event(0))
    world.answer_questions(world.send_day(10))
    assert world.world_events.wait_until_idle()
    table = shown(section.show()[EVENTS])
    assert table["Day"].tolist() == ["Day 12 (in 2 days), has not happened yet", "Day 10 (today)"]
    assert click_row(section, 0)[NUMBER] == 2 and click_row(section, 1)[NUMBER] == 1


def test_the_header_without_others_or_a_tag(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    event = world.event
    event.others, event.memories, event.tag, event.hold = [], [], "", "whiterun_hold"
    assert fields_in(rows.event_header(event, 10, Editable("event", 1))) == {"Main person": event.main.name, "Hold": "Whiterun Hold", "Day": "Day 10 (today)"}
    assert reading.beginning(event)[1] == ("Tag", "whiterun_hold (whole hold)")
    old = event.to_dict()
    del old["tag"]
    old["hold"] = ""
    old_event = Event.from_dict(old)
    assert fields_in(rows.event_header(old_event, None, Editable("event", 1))) == {"Main person": event.main.name, "Hold": "Not known", "Day": "Day 10"} and reading.beginning(old_event)[1] == ("Tag", "Not known")
    assert rows.event_rows([old_event], None)[0][2:] == ["Not known", "Day 10"]


# --- Changing ---

def test_changing_texts(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    event = world.event
    page = section.show(1)
    texts = {**texts_in(page[HEADER]), **texts_in(page[ABOUT])}
    assert list(texts) == [("text", *key) for key in rows.text_keys(event)] and len(texts) == 7 + 2 * len(event.others)
    assert texts[("text", "title", "")] == event.title and texts[("text", "goal", "")] == event.goal
    for position, what in enumerate(texts):
        saved = section.save_event_edit(sent(1, what, f"new {position}"))
        assert saved[MESSAGE] == "Saved." and {**texts_in(saved[HEADER]), **texts_in(saved[ABOUT])}[what] == f"new {position}" == rows.text_of(world.event, *what[1:])[1]
        assert "world-edit-note" in saved[HEADER if what[1] == "title" else ABOUT] and saved[EVENT_MESSAGE] == ""
    refused = section.save_event_edit(sent(1, ("text", "goal", ""), ""))
    assert "can't be empty" in refused[MESSAGE] and 'data-failed="1"' in refused[ABOUT]
    changed = section.save_event_edit(sent(1, ("step", 1), "All is new."))
    assert world.event.what_happens == "All is new." and "<p>All is new.</p>" in changed[READING] and ">Saved.</div>" in changed[READING]


def test_changing_memories(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    main = world.event.main
    memory = ("memory", 1, main.key)
    assert "remembers" in texts_in(section.show(1)[READING])[memory]
    assert texts_in(section.save_event_edit(sent(1, memory, "A new memory."))[READING])[memory] == "A new memory."
    assert "- A new memory." in world.memories(main.name)
    refused = section.save_event_edit(sent(1, ("add", 1), "text", name="Nobody Known"))
    assert "nobody with this name" in refused[MESSAGE] and "nobody with this name" in refused[READING] and 'data-failed="1"' in refused[READING] # What was typed stays
    added = section.save_event_edit(sent(1, ("add", 1), "Kari saw it.", name=KARI))
    assert added[MESSAGE] == "Kari Hook is part of this event now." and added[MESSAGE] in added[READING]
    kari = next(what for what, text in texts_in(added[READING]).items() if text == "Kari saw it.")
    removed = section.save_event_edit(sent(1, kari, is_removed=True))
    assert removed[MESSAGE] == "Kari Hook remembers nothing of this event any more." and removed[MESSAGE] in removed[READING] and not world.memories(KARI) and kari not in texts_in(removed[READING])


def test_a_memory_that_is_gone(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    main = world.event.main
    with open(world.memory_path(main.name), "w", encoding="utf-8") as f:
        f.write("All gone.\n\n")
    assert f"<dt>{main.name} (no longer in their memories)</dt>" in section.show(1)[READING]
    saved = section.save_event_edit(sent(1, ("memory", 1, main.key), "Too late."))
    assert "have been shortened" in saved[MESSAGE] and "have been shortened" in saved[READING]


def test_clicks_on_something_that_is_gone(world: EventWorld, section: EventsSection):
    last(section.start_event(0))
    assert click_row(section, 9)[NUMBER] == click_row(section, -1)[NUMBER] == section.show(7)[NUMBER] == 0
    assert "no longer exists" in last(section.event_again(sent(7, ("again",))))[MESSAGE] and "no longer exists" in section.save_event_edit(sent(7, ("delete",)))[MESSAGE]

    def save(*what: object, is_removed: bool = False) -> str:
        return section.save_event_edit(sent(1, what, "text", is_removed))[MESSAGE]
    assert "no longer part" in save("memory", 1, "nobody", is_removed=True) and "no longer part" in save("text", "wants", "nobody")
    other = world.event.others[0].person.key
    section.save_event_edit(sent(1, ("delete",)))
    assert "no longer part" in save("text", "wants", other) and "no longer exists" in save("step", 1)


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


def blocks_in(block) -> list:
    """Everything inside it, in the order of the page"""
    return [found for child in getattr(block, "children", []) for found in [child, *blocks_in(child)]]


def names_before(inside: list, label: str) -> int:
    """How many blocks come before the one with this label"""
    return next(position for position, block in enumerate(inside) if getattr(block, "label", None) == label)


def test_the_world_tab_has_three_tabs_with_the_list_before_the_folds(whole_page: gr.Blocks):
    [world_tab] = [block for block in whole_page.blocks.values() if isinstance(block, gr.Tab) and block.label == "World"]
    tabs = [block for block in blocks_in(world_tab) if isinstance(block, gr.Tab)]
    assert [tab.label for tab in tabs] == ["Stories", "Events", "Where People Live"]
    own_folds = {"Stories": ["Drives: Why Somebody Acts", "How a Step Can Turn Out"], "Events": ["Drives for Events: Why Somebody Acts"]}
    for tab, switch, fold, start in ((tabs[0], "Enable World Stories", "Start a story yourself", "Start a Story"), (tabs[1], "Enable World Events", "Start an event yourself", "Start an Event")):
        inside = blocks_in(tab)
        names = [getattr(block, "label", None) or getattr(block, "value", None) for block in inside]
        names = [name for name in names if isinstance(name, str)]
        [description] = [name for name in names if name in (WorldDefinitions.PAGE_DESCRIPTION, WorldEventsDefinitions.PAGE_DESCRIPTION)]
        assert not any(isinstance(block, gr.Markdown) and block.value for block in inside[:names_before(inside, switch)]) # The switch comes first
        [what_it_does] = [block for block in inside if isinstance(block, gr.Accordion) and block.label == "What it does"]
        assert [block.value for block in blocks_in(what_it_does)] == [description] and "help-fold" in what_it_does.elem_classes
        order = [switch, "What it does", description, "Refresh", tab.label, fold, start, "Settings", *own_folds[tab.label]] # tab.label: the list
        assert [names.index(name) for name in order] == sorted(names.index(name) for name in order)
        assert not any(block.open for block in inside if isinstance(block, gr.Accordion))
        [table] = [block for block in inside if isinstance(block, gr.Dataframe) and block.label == tab.label]
        assert table.height == world_stories_page.LIST_HEIGHT # It scrolls, however many there are
        # The switch, the list and everything folded are hidden together while a story or an event is open
        whole = set(names)
        overview, opened = [{name for block in blocks_in(column) if isinstance(name := getattr(block, "label", None) or getattr(block, "value", None), str)}
                            for column in tab.children if isinstance(column, gr.Column)]
        assert set(order) <= overview and not {*order} & opened and f"← Back to All {tab.label}" in opened and overview | opened <= whole


def test_every_setting_of_the_world_tab_is_in_its_place(world: EventWorld, monkeypatch):
    monkeypatch.setattr(ClientBase, "get_model_list", staticmethod(lambda *args, **kwargs: ClientBase.custom_model_list()))
    ui = StartUI(world.config)
    ui.create_main_block()
    drawn = {setting.identifier: component for setting, component in ui._StartUI__constructor._SettingsUIConstructor__config_value_to_ui_element.items()} # type: ignore[attr-defined]

    def around(component) -> list:
        return [component.parent, *around(component.parent)] if component.parent is not None else []
    for group_name, tab_name in (("World", "Stories"), ("World Events", "Events")):
        group = next(group for group in world.config.definitions.base_groups if group.identifier == group_name)
        for setting in group.value:
            parents = around(drawn[setting.identifier])
            assert next(block.label for block in parents if isinstance(block, gr.Tab)) == tab_name, setting.identifier
            fold = next((block.label for block in parents if isinstance(block, gr.Accordion)), None)
            assert fold == (None if setting.identifier.endswith("_enabled") else "Settings"), setting.identifier


def test_a_running_handler_sees_where_the_player_went(world: EventWorld):
    """Gradio gives every handler the same object of a gr.State, also while another one is still running"""
    with gr.Blocks() as blocks:
        state = gr.State(OpenItem())
    session = SessionState(blocks)
    running, clicked = session[state._id], session[state._id]
    OpenItem.remember(clicked, 3)
    assert running.number == 3
    assert SessionState(blocks)[state._id].number == 0 # Another browser window


def test_each_button_is_on_the_page_once(whole_page: gr.Blocks):
    buttons = [block.value for block in whole_page.blocks.values() if isinstance(block, gr.Button)]
    for name in ("Start a Story", "Start an Event", "Start an Event About This NPC", "Start an Event with This Tag"):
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
        start, messages = handler(whole_page, name, inputs=3), StartMessages()
        assert last(start(labels[0], df, messages)) == last(start(labels[1], df, messages)) == answer
        assert [(person.name, person.base_id, person.ref_id) for person in asked] == [(ANNA, "00A001", "00B001"), (KARI, "00A00B", "")]
        assert last(start(None, df, messages)) == "Pick an NPC first." and len(asked) == 2
        first, second = start(labels[0], df, messages), start(labels[1], df, messages)
        assert next(first) == answer and next(second) == f"{answer}\n\n{answer}" # The first one is not done yet
        asked.clear()


def test_the_button_in_the_tag_editor(whole_page: gr.Blocks, monkeypatch):
    monkeypatch.setattr(tag_editor_page, "start_event_messages", lambda config, about=None, tag="": iter([f"an event with {tag}"]))
    monkeypatch.setattr(tag_editor_page, "start_story_messages", lambda config, about=None, tag="": iter([f"a story with {tag}"]))
    for name, answer in (("on_start_event", "an event"), ("on_start_story", "a story")):
        start, messages = handler(whole_page, name, inputs=2), StartMessages()
        assert last(start({"tag": "ragged_flagon"}, messages)) == f"{answer} with ragged_flagon" and last(start({}, messages)) == "Open a tag first."
        first, second = start({"tag": "ragged_flagon"}, messages), start({"tag": "bannered_mare"}, messages)
        assert next(first) == f"{answer} with ragged_flagon" and next(second) == f"{answer} with ragged_flagon\n\n{answer} with bannered_mare"


def test_the_buttons_in_the_editors_take_a_click_while_an_earlier_one_is_written(whole_page: gr.Blocks):
    """Otherwise, Gradio ignores it without a word. Each button has its own messages"""
    buttons = [block_fn for block_fn in whole_page.fns if block_fn.fn and block_fn.fn.__name__ in ("on_start_story", "on_start_event")]
    assert len(buttons) == 4 and {button.trigger_mode for button in buttons} == {"multiple"}
    states = {getattr(button.inputs[-1], "_id", button.inputs[-1]) for button in buttons}
    assert len(states) == 4
