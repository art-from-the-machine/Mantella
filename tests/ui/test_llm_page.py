"""The Large Language Model page: four parts at the top with one line for each job a model does, instead of Basic Settings with two boxes
for each. A line's gear opens its parameters and token count, and a line without a model of its own shows only its name and switch"""
import gradio as gr
import pytest

from src.config.config_loader import ConfigLoader
from src.config.definitions.game_definitions import GameEnum
from src.llm.llm_services import llm_services
from src.ui.start_ui import StartUI
from tests.ui.test_conversation_page import handlers_of
from tests.ui.test_tts_page import tab_of

PARTS = {
    "Basic": ["llm_api", "multi_npc_llm_api", "game_master_llm_api", "game_master_decision_service", "summary_llm_api", "fallback_llm_api"],
    "Thoughts and Reflections": ["thoughts_llm_api", "reflection_llm_api"],
    "World Stories and Events": ["world_stories_writer_llm_api", "world_stories_judge_llm_api", "world_events_writer_llm_api", "world_events_judge_llm_api"],
    "Others": ["npc_event_llm_api", "advanced_actions_llm_api", "proofread_llm_api"],
}
# (the switch on the line, the service it shows, what the switch says while the service shows)
SWITCHED = [("game_master_use_decision_model", "game_master_decision_service", True), ("fallback_llm_enabled", "fallback_llm_api", True),
            ("advanced_actions_own_model", "advanced_actions_llm_api", True), ("thoughts_use_summary_model", "thoughts_llm_api", False),
            ("reflection_use_summary_model", "reflection_llm_api", False)]
QUALITY_OF_LIFE_LINES = [
    ["multi_npc_bios_only", "save_bios_for_new_npcs"],
    ["memory_times", "memory_times_count_days", "memory_times_latest_only"],
    ["sonnet_prompt_caching_enabled"],
    ["drop_last_sentences_single", "replace_braille_blank"],
    ["enable_decensor_bypass", "decensor_assistant_placement"],
    ["random_llm_one_on_one_enabled", "random_llm_one_on_one_per_request_enabled", "llm_pool_one_on_one"],
    ["random_llm_multi_npc_enabled", "random_llm_multi_npc_per_request_enabled", "llm_pool_multi_npc"],
]


@pytest.fixture(scope="module")
def config(tmp_path_factory) -> ConfigLoader:
    """The default settings. One for all tests here, like the page: building it takes a few seconds"""
    folder = tmp_path_factory.mktemp("llm_page")
    config = ConfigLoader(mygame_folder_path=str(folder), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(folder / "prompt_profiles.json"))
    llm_services.use(config)
    config.auto_launch_ui = False
    return config


@pytest.fixture(scope="module")
def page(config: ConfigLoader):
    ui = StartUI(config)
    blocks = ui.create_main_block()
    shown = ui._StartUI__constructor._SettingsUIConstructor__config_value_to_ui_element
    return blocks, {config_value.identifier: component for config_value, component in shown.items()}


def above(component, elem_class: str):
    """The closest block around the component with this class"""
    block = component.parent
    while block is not None and elem_class not in (getattr(block, "elem_classes", None) or []):
        block = block.parent
    return block


def fold_of(component) -> str | None:
    block = component.parent
    while block is not None and not isinstance(block, gr.Accordion):
        block = block.parent
    return block.label if block is not None else None


def inside(block) -> list:
    return [b for child in getattr(block, "children", []) for b in [child, *inside(child)]]


def test_the_page_starts_with_the_four_parts_all_folded(page):
    blocks, _ = page
    folds = [b for b in blocks.blocks.values() if isinstance(b, gr.Accordion) and tab_of(b) == "Large Language Model"]
    labels = [b.label for b in folds]
    assert labels[:4] == list(PARTS)
    assert not any(b.open for b in folds)
    assert "Basic Settings" not in labels
    assert len(labels) == len(set(labels))


def test_each_part_has_a_line_for_each_of_its_jobs(page):
    _, components = page
    for part, services in PARTS.items():
        lines = [above(components[service], "model-line") for service in services]
        assert all(line is not None for line in lines), part
        assert len({line._id for line in lines}) == len(services)
        job_lines = [b for b in lines[0].parent.children if isinstance(b, gr.Row) and any(isinstance(c, gr.Dropdown) for c in inside(b))]
        assert [line._id for line in lines] == [b._id for b in job_lines] # in this order, and no others
        for service in services:
            model = service.replace("_llm_api", "_model").replace("_service", "_model") if service != "llm_api" else "model"
            assert above(components[model], "model-line") is above(components[service], "model-line"), service
            assert fold_of(components[service]) == part


def test_every_setting_of_the_page_is_still_on_it(config: ConfigLoader, page):
    _, components = page
    group = next(g for g in config.definitions.base_groups if g.identifier == "LLM")
    identifiers = [value.identifier for value in group.value]
    assert len(identifiers) == len(set(identifiers))
    assert [i for i in identifiers if i not in components] == []


def test_the_gear_opens_the_parameters_and_the_token_count(page):
    blocks, components = page
    for service, params, token_count in (("llm_api", "llm_params", "custom_token_count"),
                                         ("game_master_llm_api", "game_master_llm_params", "game_master_custom_token_count"),
                                         ("proofread_llm_api", "proofread_llm_params", "proofread_custom_token_count")):
        line = above(components[service], "model-line")
        gear = next(b for b in inside(line) if isinstance(b, gr.Button) and b.value == "⚙")
        handler = next(fn for fn in blocks.fns if any(target == (gear._id, "click") for target in fn.targets))
        details = handler.outputs[1]
        assert details.visible is False
        assert {components[params]._id, components[token_count]._id} <= {b._id for b in inside(details)}
        is_open, update = handler.fn(False)
        assert is_open is True and update["visible"] is True
        is_open, update = handler.fn(True)
        assert is_open is False and update["visible"] is False


@pytest.mark.parametrize("switch, service, shown_while", SWITCHED)
def test_a_service_and_model_only_show_while_the_line_uses_them(config: ConfigLoader, page, switch, service, shown_while):
    blocks, components = page
    assert above(components[switch], "model-line") is above(components[service], "model-line")
    boxes = above(components[service], "model-line-boxes")
    value = config.definitions.get_config_value_definition(switch).value
    assert boxes.visible is (value == shown_while)
    handler = next(h for h in handlers_of(blocks, components[switch], "change") if [o._id for o in h.outputs] == [boxes._id])
    assert handler.fn(shown_while)["visible"] is True
    assert handler.fn(not shown_while)["visible"] is False


def test_only_the_game_master_line_has_a_note_which_shows_while_the_decision_model_is_on(page):
    """The other lines don't say whether their feature is on"""
    blocks, components = page
    notes = [b for b in blocks.blocks.values() if isinstance(b, gr.Markdown) and "model-line-note" in (b.elem_classes or [])]
    assert len(notes) == 1 and above(notes[0], "model-line") is above(components["game_master_llm_api"], "model-line")
    assert notes[0].visible is True # the decision model is on by default
    assert above(components["game_master_llm_api"], "model-line-boxes").visible is True # its token count is still used
    handler = next(h for h in handlers_of(blocks, components["game_master_use_decision_model"], "change") if [o._id for o in h.outputs] == [notes[0]._id])
    assert handler.fn(True)["visible"] is True and handler.fn(False)["visible"] is False


def test_the_sentence_limits_share_the_last_line_of_basic(page):
    _, components = page
    single, multi = components["max_response_sentences_single"], components["max_response_sentences_multi"]
    line = above(single, "model-line")
    assert fold_of(single) == "Basic" and line is above(multi, "model-line")
    assert line is [b for b in line.parent.children if isinstance(b, gr.Row)][-1]
    texts = [b.value for b in inside(line) if isinstance(b, gr.HTML)]
    assert "Max Sentences per Response" in texts[0] and "tooltip-icon" not in texts[0] # nothing of its own to explain
    assert "Single NPC" in texts[1] and "Default: 4" in texts[1]
    assert "Multi NPC" in texts[2] and "Default: 12" in texts[2]


@pytest.mark.parametrize("identifier, default", [
    ("read_thoughts_after_sentence_cap", "On"), ("game_master_include_turn_thoughts", "Off"), ("turn_thoughts_to_keep", "1"),
    ("inner_monologue_load_count", "1"), ("personal_reflection_load_mode", "Latest"), ("max_response_sentences_multi", "12"),
    ("save_bios_for_new_npcs", "On"), ("drop_last_sentences_single", "0"), ("decensor_assistant_placement", "After system prompt"),
    ("random_llm_multi_npc_enabled", "Off"), ("llm_pool_one_on_one", "[]")])
def test_each_small_box_has_its_own_question_mark(config: ConfigLoader, page, identifier, default):
    _, components = page
    setting = config.definitions.get_config_value_definition(identifier)
    helps = [b.value for b in inside(above(components[identifier], "model-line-box")) if isinstance(b, gr.HTML) and "tooltip-icon" in b.value]
    assert len(helps) == 1 and f"<b>{setting.name}</b>" in helps[0] and f"Default: {default}</p>" in helps[0]
    heading = next(b.value for b in inside(above(components[identifier], "model-line")) if isinstance(b, gr.HTML))
    assert f"<b>{setting.name}</b>" not in heading # not explained twice


def test_a_line_saves_what_is_picked_on_it(config: ConfigLoader, page):
    blocks, components = page
    for identifier, picked in (("fallback_llm_enabled", True), ("summary_model", "some/model"), ("max_response_sentences_multi", 7)):
        setting = config.definitions.get_config_value_definition(identifier)
        before = setting.value
        assert before != picked
        for handler in handlers_of(blocks, components[identifier], "change"):
            handler.fn(picked)
        assert setting.value == picked, identifier
        setting.value = before # the page is shared by the tests here


@pytest.mark.parametrize("sending, service", [("inner_monologue_load_count", "thoughts_llm_api"), ("personal_reflection_load_mode", "reflection_llm_api")])
def test_what_is_sent_is_on_the_line_of_its_model_and_always_shows(page, sending, service):
    _, components = page
    box = components[sending]
    assert above(box, "model-line") is above(components[service], "model-line")
    assert above(box, "model-line-boxes") is None # what Use Summary Model hides
    assert above(box, "model-line-right").visible is True


def test_turn_thoughts_is_one_line_and_its_settings_only_show_while_it_is_on(page):
    blocks, components = page
    settings = ["read_thoughts_after_sentence_cap", "game_master_include_turn_thoughts", "turn_thoughts_to_keep"]
    line = above(components["turn_thoughts"], "model-line")
    assert fold_of(components["turn_thoughts"]) == "Thoughts and Reflections"
    assert all(above(components[s], "model-line") is line for s in settings)
    right = above(components[settings[0]], "model-line-right")
    assert right.visible is True and all(above(components[s], "model-line-right") is right for s in settings)
    handler = next(h for h in handlers_of(blocks, components["turn_thoughts"], "change") if [o._id for o in h.outputs] == [right._id])
    assert handler.fn(False)["visible"] is False and handler.fn(True)["visible"] is True


def test_quality_of_life_is_drawn_as_lines_below_the_regular_settings(page):
    blocks, components = page
    lines = [above(components[line[0]], "model-line") for line in QUALITY_OF_LIFE_LINES]
    for line, settings in zip(lines, QUALITY_OF_LIFE_LINES):
        assert all(above(components[s], "model-line") is line and fold_of(components[s]) == "Quality of Life" for s in settings), settings
    assert [b._id for b in lines[0].parent.children] == [line._id for line in lines] # in this order, without the titles LLM Service and Model
    folds = [b.label for b in blocks.blocks.values() if isinstance(b, gr.Accordion) and tab_of(b) == "Large Language Model"]
    assert folds[4:8] == ["Quality of Life", "Feature Toggles", "Narrations", "Advanced"]
    page_order = [b._id for b in inside(blocks)]
    assert page_order.index(components["conversation_summary_enabled"]._id) < page_order.index(lines[0]._id)


@pytest.mark.parametrize("switch, hidden", [("memory_times", ["memory_times_count_days", "memory_times_latest_only"]),
                                            ("enable_decensor_bypass", ["decensor_assistant_placement"])])
def test_what_belongs_to_a_quality_of_life_switch_hides_with_it(config: ConfigLoader, page, switch, hidden):
    blocks, components = page
    right = above(components[hidden[0]], "model-line-right")
    assert right.visible is config.definitions.get_config_value_definition(switch).value
    assert {components[s]._id for s in hidden} <= {b._id for b in inside(right)}
    handler = next(h for h in handlers_of(blocks, components[switch], "change") if [o._id for o in h.outputs] == [right._id])
    assert handler.fn(False)["visible"] is False and handler.fn(True)["visible"] is True


def test_the_llm_pools_always_show_and_take_the_whole_width(config: ConfigLoader, page):
    """A pool is filled before its switches are turned on"""
    blocks, components = page
    for pool in ("llm_pool_one_on_one", "llm_pool_multi_npc"):
        assert "model-line-text" in above(components[pool], "model-line-box").elem_classes
        assert above(components[pool], "model-line-right").visible is True and components[pool].lines == 6
        setting = config.definitions.get_config_value_definition(pool)
        filled = '[{"service": "OpenRouter", "model": "some/model"}]'
        for event in ("change", "submit", "blur"):
            for handler in handlers_of(blocks, components[pool], event):
                handler.fn(filled)
        assert setting.value == filled
        setting.value = "[]" # the page is shared by the tests here


@pytest.mark.parametrize("kind", ["one_on_one", "multi_npc"])
def test_the_two_random_llm_switches_are_side_by_side(page, kind):
    _, components = page
    boxes = above(components[f"random_llm_{kind}_enabled"], "model-line-small")
    assert boxes is above(components[f"random_llm_{kind}_per_request_enabled"], "model-line-small")
    assert "model-line-stacked" not in boxes.elem_classes


@pytest.mark.parametrize("kind, line_name", [("one_on_one", "One-on-One"), ("multi_npc", "Multi-NPC")])
def test_only_the_name_of_a_random_llm_line_says_which_conversations_it_is_for(config: ConfigLoader, page, kind, line_name):
    """The settings keep their full names elsewhere: a message like "still used in LLM Pool (Multi-NPC)" needs them"""
    _, components = page
    switches = [components[f"random_llm_{kind}_enabled"], components[f"random_llm_{kind}_per_request_enabled"]]
    assert [s.get_config()["label"] for s in switches] == ["Enable Per-Conversation Random LLM Selection", "Enable Per-Request Random LLM"]
    texts = [b.value for b in inside(above(switches[0], "model-line")) if isinstance(b, gr.HTML)]
    assert f"<span>Random LLM ({line_name})</span>" in texts[0]
    assert any("<span>LLM Pool</span>" in text for text in texts)
    assert config.definitions.get_config_value_definition(f"llm_pool_{kind}").name == f"LLM Pool ({line_name})"


def test_a_list_with_long_choices_gets_a_wider_box(page):
    _, components = page
    assert "model-line-wide-list" in above(components["decensor_assistant_placement"], "model-line-box").elem_classes
    assert "model-line-list" in above(components["personal_reflection_load_mode"], "model-line-box").elem_classes
