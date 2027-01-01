"""Your LLM services on the settings page: the form on the Game page, every LLM Service list offering the saved services, and each
list keeping its model for every service. The services' model lists are pretend answers: no test reaches the internet"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import gradio as gr
import pytest
import requests

from src.config.config_loader import ConfigLoader
from src.llm.client_base import ClientBase
from src.llm.llm_model_list import LLMModelList
from src.llm.llm_services import RememberedModels, llm_services
from src.ui.start_ui import StartUI

DEEPSEEK = "https://api.deepseek.com/v1"


class FakeAnswer:
    status_code = 200

    def __init__(self, models: list[str]):
        self.__models = models

    def json(self):
        return {"data": [{"id": m} for m in self.__models]}


@pytest.fixture
def page(default_config: ConfigLoader, tmp_path: Path, monkeypatch):
    """The whole settings page, with DeepSeek saved and listing two models"""
    mantella_folder = tmp_path / "a" / "b" / "c"
    mantella_folder.mkdir(parents=True)
    monkeypatch.setattr("src.utils.resolve_path", lambda: mantella_folder)
    (tmp_path / "GPT_SECRET_KEY.txt").write_text("sk-openrouter")
    fake_get = lambda url, headers=None, timeout=None: FakeAnswer(["deepseek-chat", "deepseek-reasoner"] if "deepseek" in url else [])
    monkeypatch.setattr("src.llm.llm_services.requests", SimpleNamespace(get=fake_get, RequestException=requests.RequestException))
    real_model_list = ClientBase.get_model_list
    openrouter = LLMModelList([("openrouter/free", "openrouter/free"), ("google/gemini-2.5-flash", "google/gemini-2.5-flash")],
                              "openrouter/free", allows_manual_model_input=False)
    monkeypatch.setattr(ClientBase, "get_model_list",
                        staticmethod(lambda service, *args, **kwargs: openrouter if service == "OpenRouter" else real_model_list(service, *args, **kwargs)))
    llm_services.add("DeepSeek", DEEPSEEK, "sk-deepseek")
    default_config.auto_launch_ui = False
    ui = StartUI(default_config)
    blocks = ui.create_main_block()
    return default_config, ui, blocks


def shown(ui: StartUI) -> dict[str, object]:
    by_setting = ui._StartUI__constructor._SettingsUIConstructor__config_value_to_ui_element
    return {config_value.identifier: component for config_value, component in by_setting.items()}


def choice_values(dropdown) -> list[str]:
    return [value for _, value in dropdown.choices]


def handler_of(blocks: gr.Blocks, trigger, first_output):
    """The function an event of *trigger* runs whose first output is *first_output*"""
    for fn in blocks.fns:
        if [block._id for block in fn.inputs] == [trigger._id] and fn.outputs and fn.outputs[0]._id == first_output._id:
            return fn.fn
    raise AssertionError("no such handler")


def test_the_game_page_has_your_llm_services_under_your_keys(page):
    _, _, blocks = page
    labels = [block.label for block in blocks.blocks.values() if isinstance(block, gr.Accordion)]
    assert labels.index("Your LLM services") == labels.index("Your keys") + 2 # after Your keys and its How to get a key
    edit = next(b for b in blocks.blocks.values() if isinstance(b, gr.Dropdown) and b.label == "Service to edit")
    assert choice_values(edit) == ["New service", "DeepSeek"]
    assert not any(isinstance(b, gr.Textbox) and b.label == "Other LLM service key" for b in blocks.blocks.values())


def test_every_llm_service_list_offers_the_saved_service(page):
    _, ui, blocks = page
    components = shown(ui)
    for identifier in ("llm_api", "multi_npc_llm_api", "summary_llm_api", "thoughts_llm_api", "vision_llm_api"):
        assert "DeepSeek" in choice_values(components[identifier]), identifier
    assert "DeepSeek" not in choice_values(components["game_master_decision_service"])
    bio = next(b for b in blocks.blocks.values() if isinstance(b, gr.Dropdown) and b.label == "LLM Service")
    assert "DeepSeek" in choice_values(bio)
    profiles = next(b for b in blocks.blocks.values() if isinstance(b, gr.Dropdown) and b.label == "Service")
    assert choice_values(profiles) == ["OpenRouter", "OpenAI", "NanoGPT", "DeepSeek"]


def test_switching_a_list_brings_back_the_model_used_with_that_service(page):
    config, ui, blocks = page
    components = shown(ui)
    on_service = handler_of(blocks, components["summary_llm_api"], components["summary_model"])
    summary_model = config.definitions.get_config_value_definition("summary_model")
    summary_model.value = "google/gemini-2.5-flash" # on OpenRouter

    model_update = on_service("DeepSeek")[0]
    assert [v for _, v in model_update["choices"]] == ["deepseek-chat", "deepseek-reasoner"]
    assert model_update["value"] == "deepseek-chat" # never OpenRouter's model
    summary_model.value = "deepseek-reasoner"
    RememberedModels(config).keep("summary_model", "DeepSeek", "deepseek-reasoner") # what picking it in the Model list does

    assert on_service("OpenRouter")[0]["value"] == "google/gemini-2.5-flash"
    assert on_service("DeepSeek")[0]["value"] == "deepseek-reasoner"


def test_switching_the_decision_service_to_player2_and_back_picks_a_model_it_has(page, monkeypatch):
    config, ui, blocks = page
    components = shown(ui)
    openrouters = MagicMock()
    openrouters.json.return_value = {"data": [{"id": "perplexity/pplx-decider-v1.2"}]}
    monkeypatch.setattr("src.llm.client_base.requests.get", lambda *args, **kwargs: openrouters)
    assert "Player2" in choice_values(components["game_master_decision_service"])
    on_service = handler_of(blocks, components["game_master_decision_service"], components["game_master_decision_model"])
    model = config.definitions.get_config_value_definition("game_master_decision_model")

    update = on_service("Player2")
    assert [v for _, v in update["choices"]] == ["jev-1.14.0", "jev-1.13.0", "jev-latest"]
    assert update["value"] == model.value == "jev-1.14.0" # never OpenRouter's model
    assert on_service("OpenRouter")["value"] == model.value == "perplexity/pplx-decider-v1.2"


def test_a_model_the_service_dropped_gives_way_to_its_default(page):
    config, ui, blocks = page
    components = shown(ui)
    on_service = handler_of(blocks, components["summary_llm_api"], components["summary_model"])
    RememberedModels(config).keep("summary_model", "DeepSeek", "deepseek-old") # no longer listed
    assert on_service("DeepSeek")[0]["value"] == "deepseek-chat"


def test_a_model_name_the_service_never_listed_survives_switching_away_and_back(page):
    config, ui, blocks = page
    components = shown(ui)
    on_service = handler_of(blocks, components["summary_llm_api"], components["summary_model"])
    summary_model = config.definitions.get_config_value_definition("summary_model")
    on_service("DeepSeek")
    summary_model.value = "deepseek-v4-preview" # typed in before Your LLM services existed: never kept under Your models
    on_service("OpenRouter")
    assert on_service("DeepSeek")[0]["value"] == "deepseek-v4-preview"
    assert "deepseek-v4-preview" in llm_services.find("DeepSeek").models


def test_update_asks_a_saved_service_again(page, monkeypatch):
    config, ui, blocks = page
    components = shown(ui)
    on_service = handler_of(blocks, components["summary_llm_api"], components["summary_model"])
    on_service("DeepSeek")
    asked = []
    real_ask = llm_services.ask
    monkeypatch.setattr(llm_services, "ask", lambda service: asked.append(service.name) or real_ask(service))
    update = next(fn.fn for fn in blocks.fns if fn.fn is not None and fn.fn.__name__ == "update_model_list" and not fn.inputs
                  and fn.outputs and fn.outputs[0]._id == components["summary_model"]._id)
    update()
    assert asked == ["DeepSeek"] # not the list kept from a moment ago


def test_the_same_service_again_changes_nothing(page):
    config, ui, blocks = page
    components = shown(ui)
    on_service = handler_of(blocks, components["llm_api"], components["model"])
    config.definitions.get_config_value_definition("model").value = "openrouter/free"
    updates = on_service(config.definitions.get_string_value("llm_api"))
    assert all(update == gr.update() for update in updates)


def test_an_address_typed_in_a_list_is_saved_and_shown_by_name(page, monkeypatch):
    config, ui, blocks = page
    components = shown(ui)
    monkeypatch.setattr(gr, "Info", lambda message: None)
    on_service = handler_of(blocks, components["llm_api"], components["model"])
    updates = on_service("https://api.groq.com/openai/v1")
    assert config.definitions.get_string_value("llm_api") == "api.groq.com"
    list_index = 1 + [d._id for d in ui._StartUI__constructor.llm_service_lists.dropdowns].index(components["llm_api"]._id)
    assert updates[list_index]["value"] == "api.groq.com" and "api.groq.com" in updates[list_index]["choices"]
