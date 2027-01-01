"""Main Person, Other People, Your Idea and Tag on the World tab, for stories and for events, driven the way the page would"""
from html import escape
from types import SimpleNamespace
from typing import Any

import gradio as gr
import pandas as pd
import pytest

from src.config.definitions.game_definitions import GameEnum
from src.ui import settings_ui_constructor, world_events_page, world_stories_page
from src.ui.npc_labels import build_labels_and_map, people_by_label, tags_in_use
from src.ui.world_events_page import EventsSection, build_world_events_page
from src.ui.world_start_fields import HINT_FOR_IDEA, NO_TAG, NOBODY_SELECTED, StartFields
from src.ui.world_stories_page import StoriesSection, build_world_stories_page
from src.world_events.world_events import WorldEvents
from src.world_stories.world_stories import WorldStories
from tests.only_this_pc import only_this_pc # noqa: F401 (no test here may reach a language model)
from tests.world_events.event_world import EventWorld
from tests.world_stories.story_world import World

IDEA = "Everybody wants the same lute."
ANNA, BJORN, CARLA, DAGNY = "Anna Longhair (00A001) — Nord", "Bjorn Oakhand (00A002) — Nord", "Carla Swift (00A003) — Nord", "Dagny Bluecloak (00A004) — Nord"
MESSAGE = 3


class Page:
    """The section of one feature, with the same names for both"""

    def __init__(self, world: World):
        self.world = world
        self.is_event = isinstance(world, EventWorld)
        self.section: Any = (EventsSection if self.is_event else StoriesSection)(world.config)
        self.find = world_events_page.find_world_events if self.is_event else world_stories_page.find_world_stories
        self.fields = StartFields("event" if self.is_event else "story", self.find)
        self.build = build_world_events_page if self.is_event else build_world_stories_page
        self.header, self.about = (7, 10) if self.is_event else (8, 14) # Where they are in what show() returns

    def start(self, *fields: Any) -> list[list[Any]]:
        return list(self.section.start_event(0, *fields) if self.is_event else self.section.start(0, *fields))

    def show(self, number: int) -> list[Any]:
        return self.section.show(number)


@pytest.fixture(params=[World, EventWorld], ids=["stories", "events"])
def page(request, tmp_path, default_config, monkeypatch) -> Page:
    """With the background thread, as the page waits for it"""
    world = request.param(str(tmp_path), default_config)
    is_event = isinstance(world, EventWorld)
    name = "events" if is_event else "stories"
    for setting, value in {"enabled": True, "at_once": 0, "additional": 0}.items():
        default_config.definitions.get_config_value_definition(f"world_{name}_{setting}").value = value
    getattr(default_config, f"sync_world_{name}_settings_from_definitions")()
    world.stories = (WorldEvents if is_event else WorldStories)(world.make_context())
    monkeypatch.setattr(settings_ui_constructor, "_game_manager_ref", SimpleNamespace(world_events=world.stories if is_event else None, world_stories=None if is_event else world.stories))
    monkeypatch.setattr(world_stories_page, "SECONDS_BETWEEN_LOOKS", 0.01)
    world.answer_questions(world.send_day(10))
    assert world.stories.wait_until_idle()
    return Page(world)


# --- The labels ---

def test_the_labels_are_those_of_the_bio_editor():
    df = pd.DataFrame([{"name": "Ysolda", "base_id": "01A69A", "race": "Nord", "ref_id": "01A6A0"}, {"name": "Bandit", "base_id": None, "race": float("nan"), "ref_id": None},
                       {"name": "Ysolda", "base_id": "01A69A", "race": "Nord", "ref_id": "999999"}])
    labels, keys, labels_of_keys = build_labels_and_map(df)
    assert labels == ["Ysolda (01A69A) — Nord", "Bandit (None) — nan", "Ysolda (01A69A) — Nord"]
    assert keys[labels[0]] == "Ysolda§01A69A§Nord" and labels_of_keys["Ysolda§01A69A§Nord"] == labels[0]
    people = people_by_label(df)
    assert [(people[label].name, people[label].base_id, people[label].ref_id) for label in labels[:2]] == [("Ysolda", "01A69A", "01A6A0"), ("Bandit", "", "")]


@pytest.mark.parametrize("df", [None, pd.DataFrame(), pd.DataFrame(columns=["name", "base_id", "race"])])
def test_an_empty_list_of_npcs(df):
    assert build_labels_and_map(df) == ([], {}, {}) and people_by_label(df) == {} and tags_in_use(df) == []


def test_a_list_without_some_columns():
    df = pd.DataFrame([{"name": "Ysolda"}])
    assert build_labels_and_map(df)[0] == ["Ysolda () — "] == list(people_by_label(df)) and tags_in_use(df) == []


def test_the_tags_somebody_has():
    df = pd.DataFrame([{"tags": "whiterun, merchant", "tags_overwrite": None}, {"tags": "hidden_one", "tags_overwrite": "Bards,whiterun"}, {"tags": float("nan"), "tags_overwrite": ""}])
    assert tags_in_use(df) == ["Bards", "merchant", "whiterun"]


# --- The lists on the page ---

def test_the_lists_are_only_sent_if_they_have_changed(page: Page):
    main, others, tag, shown = page.fields.refresh(None)
    assert main["choices"][0] == NOBODY_SELECTED and main["choices"][1:] == others["choices"] and ANNA in others["choices"] and len(others["choices"]) == 14
    assert tag["choices"][0] == NO_TAG and "bannered_mare" in tag["choices"]
    assert "value" not in main and "value" not in others and "value" not in tag # What is selected stays
    again = page.fields.refresh(shown)
    assert again[-1] == shown and not any("choices" in update for update in again[:3])
    page.world.game.set("Anna Longhair", "tags", "whiterun,a_new_tag")
    assert "a_new_tag" in page.fields.refresh(shown)[2]["choices"]
    page.world.game.add("Zoe New")
    assert page.fields.refresh(shown)[-1] != shown


def test_the_lists_while_mantella_is_loading(page: Page, monkeypatch):
    monkeypatch.setattr(settings_ui_constructor, "_game_manager_ref", None)
    assert page.fields.refresh("shown")[-1] == "shown" and not any("choices" in update for update in page.fields.refresh(None)[:3])
    last = page.start(ANNA, [BJORN], IDEA, None)[-1]
    assert "still loading" in last[MESSAGE] and last[-1] is None


def test_the_fields_are_on_the_page(page: Page):
    with gr.Blocks() as blocks:
        with gr.Tab("World") as tab:
            page.build(page.world.config, lambda draw: draw(), tab)
    found = {block.label: block for block in blocks.blocks.values() if isinstance(block, (gr.Dropdown, gr.Text))}
    assert {"Main Person", "Other People", "Your Idea", "Tag (optional)"} <= set(found)
    assert found["Other People"].multiselect and not found["Main Person"].multiselect and found["Your Idea"].placeholder == HINT_FOR_IDEA
    for block_fn in blocks.fns: # Every handler returns as many values as it has outputs, and gets as many as it takes
        if block_fn.fn and block_fn.fn.__name__ == "refresh" and len(block_fn.inputs) == 1: # The list of stories or events also has one
            assert len(block_fn.fn(None)) == len(block_fn.outputs) == 4
        if block_fn.fn and block_fn.fn.__name__ == "empty":
            assert len(block_fn.fn(None, None, None, "", None)) == len(block_fn.outputs) == 4 and len(block_fn.inputs) == 5
        if block_fn.fn and block_fn.fn.__name__ in ("start", "start_event"):
            assert len(list(block_fn.fn(0))[-1]) == len(block_fn.outputs) and len(block_fn.inputs) == 6


def test_fallout_has_no_fields(page: Page):
    page.world.config.game = GameEnum.FALLOUT4
    with gr.Blocks() as blocks:
        with gr.Tab("World") as tab:
            page.build(page.world.config, lambda draw: draw(), tab)
    assert not [block for block in blocks.blocks.values() if isinstance(block, gr.Dropdown)]


# --- Starting ---

def test_starting_with_all_four_fields(page: Page):
    pages = page.start(ANNA, [DAGNY], f"  {IDEA}\n", "bannered_mare")
    assert all(values[-1] is None for values in pages[:-1]) and pages[-1][-1] == (ANNA, (DAGNY,), f"  {IDEA}\n", "bannered_mare")
    [item] = page.world.all
    assert (item.main.name, item.idea, item.tag, [person.name for person in item.selected], item.may_others_join) == ("Anna Longhair", IDEA, "bannered_mare", ["Dagny Bluecloak"], True)
    about = page.show(1)[page.about]
    assert f"<dt>Your Idea</dt><dd><p>{IDEA}</p></dd>" in about and "<dt>Drive</dt>" not in about and "<dt>Tag</dt><dd><p>bannered_mare</p></dd>" in about


def test_exactly_the_selected_people(page: Page):
    page.start(ANNA, [BJORN, CARLA], "", "")
    [item] = page.world.all
    header, about = page.show(1)[page.header], page.show(1)[page.about]
    assert '<span class="world-name">Bjorn Oakhand</span><span class="world-name">Carla Swift</span>' in header and "<dt>Tag</dt><dd><p>None</p></dd>" in about
    assert item.drive.name and f"<dt>Drive</dt><dd><p>{escape(f'{item.drive.name}: {item.drive.sentence}')}</p></dd>" in about


@pytest.mark.parametrize("fields", [(), (None, [], "", None), ("", None, None, "")])
def test_empty_fields_start_something_as_before(page: Page, fields):
    assert page.start(*fields)[-1][-1] == ("", (), "", "")
    [item] = page.world.all
    assert item.drive.name and not item.selected and item.may_others_join


def test_a_mistake_or_a_failure_keeps_the_fields(page: Page):
    def is_kept(last: list[Any], *entered: Any) -> bool:
        return last[-1] is None and all(update == gr.update() for update in page.fields.empty(last[-1], *entered))
    last = page.start(None, [BJORN], IDEA, None)[-1]
    assert "Select a Main Person first" in last[MESSAGE] and is_kept(last, None, [BJORN], IDEA, None)
    last = page.start("Nobody (123456) — Nord", [], IDEA, None)[-1]
    assert "is no longer in the list of NPCs" in last[MESSAGE] and is_kept(last, "Nobody (123456) — Nord", [], IDEA, None)
    page.world.writer.answer_next(ConnectionError("no credit"))
    last = page.start(ANNA, [BJORN], IDEA, None)[-1]
    assert "no credit" in last[MESSAGE] and is_kept(last, ANNA, [BJORN], IDEA, None) and not page.world.all


def test_the_fields_are_emptied_after_it_was_written(page: Page):
    entered = (ANNA, [BJORN], IDEA, None)
    used = page.start(*entered)[-1][-1]
    assert page.fields.empty(used, *entered) == [None, [], "", None]
    # What the player has entered in the meantime stays
    for changed in ((CARLA, [BJORN], IDEA, None), (ANNA, [], IDEA, None), (ANNA, [BJORN], IDEA + " Or do they?", None), (ANNA, [BJORN], IDEA, "whiterun")):
        assert all(update == gr.update() for update in page.fields.empty(used, *changed))


def test_a_long_idea_is_shown_as_it_was_typed(page: Page):
    page.start(ANNA, [BJORN], "First this.\n\n# Then that.", None)
    assert "<dt>Your Idea</dt><dd><p>First this.</p><p># Then that.</p></dd>" in page.show(1)[page.about]
    assert page.world.all[0].idea == "First this.\n\n# Then that."
