"""Your LLM services: saved once on the Game page with a name, an address, their own key and the player's models, then picked by name in
every LLM Service list. No test reaches the internet: the services' model lists are pretend answers"""
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from src.config.config_loader import ConfigLoader
from src.llm.client_base import ClientBase
from src.llm.key_file_resolver import OTHER_SERVICE_KEY_FILE, key_file_resolver
from src.llm.llm_client import LLMClient
from src.config.definitions.game_definitions import GameEnum
from src.llm import service_users
from src.llm.llm_services import Answer, RememberedModels, carry_over_typed_addresses, llm_services
from src.llm.service_provider import SavedServiceProvider, llm_service_factory
from src.llm.summary_client import SummaryLLMCLient
from src.ui.chat_keys_ui import CHAT_KEY_SERVICES, HOW_TO
from src.ui.llm_services_ui import NEW_SERVICE, LLMServiceLists, LLMServicesUI

CHAT_KEY_FILE = "GPT_SECRET_KEY.txt"
IMAGE_KEY_FILE = "IMAGE_SECRET_KEY.txt"
DEEPSEEK = "https://api.deepseek.com/v1"


@pytest.fixture
def keys_folder(tmp_path: Path, monkeypatch) -> Path:
    """The mod folder, holding the OpenRouter key. Saved services' keys go next to it. Key files in Mantella's own folder,
    where the tests run, are out of reach"""
    mantella_folder = tmp_path / "a" / "b" / "c"
    mantella_folder.mkdir(parents=True)
    monkeypatch.setattr("src.utils.resolve_path", lambda: mantella_folder)
    monkeypatch.chdir(tmp_path)
    (tmp_path / CHAT_KEY_FILE).write_text("sk-openrouter")
    return tmp_path


class FakeAnswer:
    def __init__(self, status: int, body=None, not_json: bool = False):
        self.status_code = status
        self.__body = body
        self.__not_json = not_json

    def json(self):
        if self.__not_json:
            raise ValueError("not JSON")
        return self.__body


@pytest.fixture
def service_answers(monkeypatch):
    """What each address says when asked for its models, and what Mantella sent: {url: FakeAnswer or an exception}"""
    answers: dict[str, object] = {}
    asked: list[tuple[str, dict]] = []

    def fake_get(url, headers=None, timeout=None):
        asked.append((url, headers or {}))
        answer = answers.get(url, FakeAnswer(404))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("src.llm.llm_services.requests", SimpleNamespace(get=fake_get, RequestException=requests.RequestException))
    fake_get.answers = answers
    fake_get.asked = asked
    return fake_get


def deepseek_lists(service_answers, *models: str):
    service_answers.answers[DEEPSEEK + "/models"] = FakeAnswer(200, {"object": "list", "data": [{"id": m} for m in models]})


# ---- saving ----

def test_a_saved_service_gets_its_own_key_file_and_shows_in_every_list(default_config: ConfigLoader, keys_folder: Path):
    service, message = llm_services.add("DeepSeek", DEEPSEEK, "sk-deepseek")
    assert service is not None and message == "Saved DeepSeek."
    assert service.key_file == "LLM_DEEPSEEK_SECRET_KEY.txt"
    assert (keys_folder / service.key_file).read_text().strip() == "sk-deepseek"
    assert LLMServiceLists.choices() == ["OpenRouter", "OpenAI", "NanoGPT", "Player2", "KoboldCpp", "textgenwebui", "DeepSeek"]
    # Kept in config.ini, never with the key
    stored = default_config.definitions.get_config_value_definition("llm_services").value
    assert "DeepSeek" in stored and "sk-deepseek" not in stored


@pytest.mark.parametrize("name, problem", [
    ("", "Give the service a name"),
    ("OpenRouter", "one of Mantella's own services"),
    ("koboldcpp", "one of Mantella's own services"),
    ("or", "one of Mantella's own services"), # the short name characters and model profiles use for OpenRouter
    ("https://api.deepseek.com", "can't be an address"),
    ("None", "their files read it as no service"), # a character set to it would quietly use the normal service
    ("NA", "their files read it as no service"),
    ("null", "their files read it as no service"),
])
def test_names_that_cant_be_used(default_config: ConfigLoader, name: str, problem: str):
    service, message = llm_services.add(name, DEEPSEEK)
    assert service is None and problem in message


def test_a_name_is_used_once_whatever_its_spelling(default_config: ConfigLoader, keys_folder: Path):
    llm_services.add("DeepSeek", DEEPSEEK)
    service, message = llm_services.add("deep seek", "https://other.example.com/v1")
    assert service is None and message == "You already have a service called DeepSeek."


def test_the_address_must_be_one(default_config: ConfigLoader):
    service, message = llm_services.add("DeepSeek", "api.deepseek.com")
    assert service is None and "starts with https://" in message


def test_two_services_never_share_a_key_file(default_config: ConfigLoader, keys_folder: Path):
    first, _ = llm_services.add("Deep Seek", DEEPSEEK)
    second, _ = llm_services.add("Deep-Seek!", "https://other.example.com/v1")
    assert first.key_file != second.key_file


def test_a_new_address_and_key_but_never_a_new_name(default_config: ConfigLoader, keys_folder: Path):
    llm_services.add("DeepSeek", DEEPSEEK, "sk-old")
    service, _ = llm_services.change("DeepSeek", "https://api.deepseek.com/beta", "")
    assert service.address == "https://api.deepseek.com/beta"
    assert llm_services.find("DeepSeek").key == "sk-old" # an empty key box keeps the saved key
    llm_services.change("DeepSeek", None, "sk-new")
    assert llm_services.find("DeepSeek").key == "sk-new"


# ---- requests: the address and the key ----

def test_npc_replies_through_a_saved_service_use_its_address_and_only_its_key(default_config: ConfigLoader, keys_folder: Path):
    llm_services.add("DeepSeek", DEEPSEEK, "sk-deepseek")
    default_config.llm_api = "DeepSeek"
    client = LLMClient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)
    assert client._base_url == DEEPSEEK
    assert client._api_key == "sk-deepseek"
    client.hot_swap_settings(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)
    assert client._base_url == DEEPSEEK and client._api_key == "sk-deepseek"


def test_two_saved_services_at_once_each_with_its_own_key(default_config: ConfigLoader, keys_folder: Path):
    llm_services.add("DeepSeek", DEEPSEEK, "sk-deepseek")
    llm_services.add("Groq", "https://api.groq.com/openai/v1", "sk-groq")
    default_config.llm_api = "DeepSeek"
    default_config.summary_llm_api = "Groq"
    assert LLMClient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)._api_key == "sk-deepseek"
    summary = SummaryLLMCLient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)
    assert summary._api_key == "sk-groq" and summary._base_url == "https://api.groq.com/openai/v1"


def test_a_saved_service_without_a_key_is_never_sent_the_openrouter_key(default_config: ConfigLoader, keys_folder: Path):
    llm_services.add("DeepSeek", DEEPSEEK)
    assert key_file_resolver.get_key_files_for_service("DeepSeek", CHAT_KEY_FILE) == ["LLM_DEEPSEEK_SECRET_KEY.txt"]
    default_config.llm_api = "DeepSeek"
    assert LLMClient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)._api_key == "abc123"


def test_a_program_on_the_pc_gets_its_key_only_when_one_is_saved(default_config: ConfigLoader, keys_folder: Path):
    llm_services.add("LM Studio", "http://localhost:1234/v1")
    default_config.llm_api = "LM Studio"
    client = LLMClient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)
    assert client.is_local and client._api_key == "abc123"
    llm_services.add("Home server", "http://localhost:8080/v1", "sk-home")
    default_config.llm_api = "Home server"
    assert LLMClient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)._api_key == "sk-home"


def test_mantellas_own_services_keep_their_keys(default_config: ConfigLoader, keys_folder: Path):
    llm_services.add("DeepSeek", DEEPSEEK, "sk-deepseek")
    assert key_file_resolver.get_key_files_for_service("OpenRouter", CHAT_KEY_FILE) == [CHAT_KEY_FILE]
    assert key_file_resolver.get_key_files_for_service("NanoGPT", CHAT_KEY_FILE) == ["NANOGPT_SECRET_KEY.txt", CHAT_KEY_FILE]
    default_config.llm_api = "OpenRouter"
    assert LLMClient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)._api_key == "sk-openrouter"


def test_a_character_can_name_a_saved_service(default_config: ConfigLoader, keys_folder: Path):
    llm_services.add("DeepSeek", DEEPSEEK, "sk-deepseek")
    provider = llm_service_factory.get_provider("deepseek")
    assert isinstance(provider, SavedServiceProvider) and provider.get_display_name() == "DeepSeek"
    client = provider.create_client("deepseek-chat", default_config)
    assert client._base_url == DEEPSEEK and client._api_key == "sk-deepseek" and client.model_name == "deepseek-chat"
    assert llm_service_factory.get_provider("or").get_display_name() == "OpenRouter"
    assert llm_service_factory.get_provider("Nobody") is None


# ---- the model list ----

def test_the_model_list_asks_the_service_with_its_key_then_adds_the_players_models(default_config: ConfigLoader, keys_folder: Path,
                                                                                    service_answers):
    llm_services.add("DeepSeek", DEEPSEEK, "sk-deepseek")
    llm_services.add_model("DeepSeek", "deepseek-v4-flash")
    deepseek_lists(service_answers, "deepseek-chat", "deepseek-reasoner")
    models = ClientBase.get_model_list("DeepSeek", "LLM_DEEPSEEK_SECRET_KEY.txt")
    assert [model_id for _, model_id in models.available_models] == ["deepseek-chat", "deepseek-reasoner", "deepseek-v4-flash"]
    assert models.default_model == "deepseek-v4-flash" # the player's own come first as the default
    assert models.allows_manual_model_input
    assert service_answers.asked[-1] == (DEEPSEEK + "/models", {"Authorization": "Bearer sk-deepseek"})


def test_the_answer_is_kept_for_a_while(default_config: ConfigLoader, keys_folder: Path, service_answers):
    llm_services.add("DeepSeek", DEEPSEEK)
    deepseek_lists(service_answers, "deepseek-chat")
    ClientBase.get_model_list("DeepSeek", "")
    ClientBase.get_model_list("DeepSeek", "")
    assert len(service_answers.asked) == 1


def test_a_service_that_lists_nothing_still_takes_typed_models(default_config: ConfigLoader, keys_folder: Path, service_answers):
    llm_services.add("DeepSeek", DEEPSEEK)
    models = ClientBase.get_model_list("DeepSeek", "")
    assert models.available_models == [("Custom model", "Custom model")] and models.allows_manual_model_input
    assert llm_services.keep_typed_model("DeepSeek", "deepseek-chat")
    assert not llm_services.keep_typed_model("DeepSeek", "Custom model") # the placeholder is not a model
    assert [model_id for _, model_id in ClientBase.get_model_list("DeepSeek", "").available_models] == ["deepseek-chat"]


@pytest.mark.parametrize("answer, kind, words", [
    (FakeAnswer(200, {"data": [{"id": "a"}, {"id": "b"}]}), Answer.LISTED, "DeepSeek answered with 2 models"),
    (FakeAnswer(200, [{"id": "a"}]), Answer.LISTED, "answered with 1 model."), # some services send a bare list
    (FakeAnswer(401), Answer.KEY_REFUSED, "DeepSeek refused the key"),
    (FakeAnswer(404), Answer.NO_LIST, "doesn't list its models"),
    (FakeAnswer(200, not_json=True), Answer.NO_LIST, "doesn't list its models"),
    (requests.ConnectionError("refused"), Answer.NO_ANSWER, "Nothing answered at https://api.deepseek.com/v1"),
])
def test_what_the_page_says_after_asking(default_config: ConfigLoader, keys_folder: Path, service_answers, answer, kind, words):
    service, _ = llm_services.add("DeepSeek", DEEPSEEK, "sk-deepseek")
    service_answers.answers[DEEPSEEK + "/models"] = answer
    said = llm_services.ask(service)
    assert said.answer == kind and words in said.message(service)


def test_a_program_on_the_pc_that_doesnt_answer_is_asked_if_its_running(default_config: ConfigLoader, keys_folder: Path, service_answers):
    service, _ = llm_services.add("LM Studio", "http://localhost:1234/v1")
    service_answers.answers["http://localhost:1234/v1/models"] = requests.ConnectionError("refused")
    assert "Is the program running" in llm_services.ask(service).message(service)
    assert service_answers.asked[-1][1] == {} # no key saved: none sent


# ---- removing ----

def test_a_service_in_use_cant_be_removed(default_config: ConfigLoader, keys_folder: Path):
    llm_services.add("DeepSeek", DEEPSEEK, "sk-deepseek")
    for identifier in ("summary_llm_api", "thoughts_llm_api"):
        default_config.definitions.get_config_value_definition(identifier).value = "DeepSeek"
    ui = LLMServicesUI(default_config, character_files=lambda: [])
    removed, message = ui.on_remove("DeepSeek")
    assert not removed
    assert message.startswith("DeepSeek is still used in ") and message.endswith(". Pick another service there first.")
    assert "Summary LLM Service" in message and llm_services.find("DeepSeek") is not None


def test_removing_a_service_deletes_its_key(default_config: ConfigLoader, keys_folder: Path):
    llm_services.add("DeepSeek", DEEPSEEK, "sk-deepseek")
    removed, message = LLMServicesUI(default_config, character_files=lambda: []).on_remove("DeepSeek")
    assert removed and message == "Removed DeepSeek and its key."
    assert llm_services.find("DeepSeek") is None and not (keys_folder / "LLM_DEEPSEEK_SECRET_KEY.txt").exists()
    assert "DeepSeek" not in LLMServiceLists.choices()


def test_a_service_in_an_llm_pool_cant_be_removed(default_config: ConfigLoader, keys_folder: Path):
    llm_services.add("DeepSeek", DEEPSEEK, "sk-deepseek")
    default_config.definitions.get_config_value_definition("sequential_llm_pool_multi_npc").value = (
        '[{"service": "OpenRouter", "model": "a"}, {"service": "deepseek", "model": "deepseek-chat"}]')
    removed, message = LLMServicesUI(default_config, character_files=lambda: []).on_remove("DeepSeek")
    assert not removed and message == "DeepSeek is still used in Sequential LLM Pool (Multi-NPC). Pick another service there first."
    assert llm_services.find("DeepSeek") is not None


def test_a_service_a_character_uses_cant_be_removed(default_config: ConfigLoader, keys_folder: Path):
    llm_services.add("DeepSeek", DEEPSEEK, "sk-deepseek")
    table = keys_folder / "characters.csv"
    table.write_text("name,llm_service,model\nLydia,DeepSeek,deepseek-chat\nSerana,or,some-model\n", encoding="utf-8")
    override = keys_folder / "override.json"
    override.write_text('[{"name": "Hulda", "llm_service": "deepseek"}, {"name": "Lydia", "llm_service": "DeepSeek"}]', encoding="utf-8")
    broken = keys_folder / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    ui = LLMServicesUI(default_config, character_files=lambda: [str(table), str(broken), str(override), str(keys_folder / "missing.csv")])
    removed, message = ui.on_remove("DeepSeek")
    assert not removed and message == "DeepSeek is still used in the character files of Lydia and Hulda. Pick another service there first."


def test_how_remove_service_names_the_characters():
    assert service_users.characters_text(["Lydia"]) == "Lydia's character file"
    assert service_users.characters_text(["Lydia", "Serana", "Hulda"]) == "the character files of Lydia, Serana and Hulda"
    assert service_users.characters_text(["A", "B", "C", "D", "E"]) == "the character files of A, B, C and 2 more"


def test_the_character_files_are_the_games_list_then_both_override_folders(tmp_path: Path):
    mod, save = tmp_path / "mod", tmp_path / "save"
    for base, parts in ((mod, ("SKSE", "Plugins", "MantellaSoftware")), (save, ())):
        folder = base.joinpath(*parts, "data", "Skyrim", "character_overrides")
        folder.mkdir(parents=True)
        (folder / "b.json").write_text("[]")
        (folder / "a.csv").write_text("name")
    config = SimpleNamespace(game=GameEnum.SKYRIM, mod_path_base=str(mod), save_folder=str(save))
    files = [Path(file) for file in service_users.character_files(config)]
    assert files[0] == Path("data/Skyrim/skyrim_characters.csv")
    overrides = "data/Skyrim/character_overrides"
    assert [file.relative_to(tmp_path).as_posix() for file in files[1:]] == [f"mod/SKSE/Plugins/MantellaSoftware/{overrides}/a.csv", f"mod/SKSE/Plugins/MantellaSoftware/{overrides}/b.json",
                                                                             f"save/{overrides}/a.csv", f"save/{overrides}/b.json"]


def test_add_service_on_the_page_saves_then_says_what_the_service_answered(default_config: ConfigLoader, keys_folder: Path, service_answers):
    deepseek_lists(service_answers, "deepseek-chat", "deepseek-reasoner")
    service, message = LLMServicesUI(default_config).on_save(NEW_SERVICE, "DeepSeek", DEEPSEEK, "sk-deepseek")
    assert service is not None
    assert message == "Saved DeepSeek. DeepSeek answered with 2 models. It's in every LLM Service list now."


# ---- typed addresses ----

def test_an_address_typed_in_a_list_is_saved_under_the_sites_name(default_config: ConfigLoader, keys_folder: Path):
    assert llm_services.name_for(DEEPSEEK) == "api.deepseek.com"
    assert llm_services.name_for(DEEPSEEK + "/") == "api.deepseek.com" # the same address again: the same service
    assert llm_services.name_for("http://localhost:1234/v1") == "localhost:1234"
    assert llm_services.name_for("OpenRouter") == "OpenRouter"
    assert llm_services.name_for("https://") == "https://" # not a whole address yet: nothing saved
    assert llm_services.names() == ["api.deepseek.com", "localhost:1234"]


def test_typed_addresses_move_over_with_the_key_they_were_using(default_config: ConfigLoader, keys_folder: Path):
    (keys_folder / OTHER_SERVICE_KEY_FILE).write_text("sk-deepseek")
    for identifier in ("llm_api", "summary_llm_api"):
        default_config.definitions.get_config_value_definition(identifier).value = DEEPSEEK
    default_config.definitions.get_config_value_definition("multi_npc_llm_api").value = "http://localhost:11434/v1"
    moved = carry_over_typed_addresses(default_config, llm_services, [OTHER_SERVICE_KEY_FILE, CHAT_KEY_FILE])
    assert len(moved) == 3
    assert default_config.definitions.get_string_value("llm_api") == "api.deepseek.com"
    assert default_config.definitions.get_string_value("summary_llm_api") == "api.deepseek.com" # one service for both lists
    assert llm_services.find("api.deepseek.com").key == "sk-deepseek"
    assert not llm_services.find("localhost:11434").has_key # a program on the PC was never sent a key


def test_a_typed_address_without_the_other_key_keeps_the_openrouter_files_key(default_config: ConfigLoader, keys_folder: Path):
    """Before the Other LLM service key, players put their DeepSeek key in GPT_SECRET_KEY.txt, and typed addresses were sent it"""
    default_config.definitions.get_config_value_definition("llm_api").value = DEEPSEEK
    carry_over_typed_addresses(default_config, llm_services, [OTHER_SERVICE_KEY_FILE, CHAT_KEY_FILE])
    assert llm_services.find("api.deepseek.com").key == "sk-openrouter"


def test_loading_a_config_with_a_typed_address_moves_it_over_once(tmp_path: Path, keys_folder: Path):
    (tmp_path / "games").mkdir()
    ConfigLoader(mygame_folder_path=str(tmp_path / "games"))
    config_file = tmp_path / "games" / "config.ini"
    text = config_file.read_text(encoding="utf-8")
    assert "\nllm_api = OpenRouter\n" in text
    config_file.write_text(text.replace("\nllm_api = OpenRouter\n", f"\nllm_api = {DEEPSEEK}\n"), encoding="utf-8")
    loaded = ConfigLoader(mygame_folder_path=str(tmp_path / "games"))
    assert loaded.llm_api == "api.deepseek.com"
    assert llm_services.find("api.deepseek.com").address == DEEPSEEK
    assert "\nllm_api = api.deepseek.com\n" in config_file.read_text(encoding="utf-8")
    assert ConfigLoader(mygame_folder_path=str(tmp_path / "games")).llm_api == "api.deepseek.com"
    assert llm_services.names() == ["api.deepseek.com"]


# ---- remembered models ----

def test_each_list_remembers_its_model_for_each_service(default_config: ConfigLoader):
    remembered = RememberedModels(default_config)
    remembered.keep("summary_model", "OpenRouter", "google/gemini-2.5-flash")
    remembered.keep("summary_model", "Groq", "llama-3.3-70b-versatile")
    remembered.keep("model", "OpenRouter", "openrouter/free")
    remembered.keep("summary_model", "Groq", "Custom model") # a placeholder is never remembered
    assert remembered.get("summary_model", "openrouter") == "google/gemini-2.5-flash"
    assert remembered.get("summary_model", "Groq") == "llama-3.3-70b-versatile"
    assert remembered.get("model", "OpenRouter") == "openrouter/free"
    assert remembered.get("model", "Groq") is None


def test_a_remembered_model_the_service_dropped_isnt_picked_again(default_config: ConfigLoader, keys_folder: Path, service_answers):
    llm_services.add("DeepSeek", DEEPSEEK, "sk-deepseek")
    llm_services.add_model("DeepSeek", "my-finetune")
    deepseek_lists(service_answers, "deepseek-chat")
    model_list = llm_services.model_list("DeepSeek", ask_again=True)
    assert llm_services.can_pick("DeepSeek", "deepseek-chat", model_list)
    assert llm_services.can_pick("DeepSeek", "my-finetune", model_list) # one the player added
    assert not llm_services.can_pick("DeepSeek", "deepseek-old", model_list) # dropped by the service
    service_answers.answers[DEEPSEEK + "/models"] = requests.ConnectionError("offline")
    model_list = llm_services.model_list("DeepSeek", ask_again=True)
    assert llm_services.can_pick("DeepSeek", "deepseek-old", model_list) # no list: keep what was used


def test_mantellas_own_services_check_their_model_list(default_config: ConfigLoader):
    from src.llm.llm_model_list import LLMModelList
    openrouter = LLMModelList([("openrouter/free", "openrouter/free")], "openrouter/free", allows_manual_model_input=False)
    assert llm_services.can_pick("OpenRouter", "openrouter/free", openrouter)
    assert not llm_services.can_pick("OpenRouter", "gone/model", openrouter)


# ---- Your keys ----

def test_your_keys_no_longer_has_the_shared_other_service_box():
    assert [service.name for service in CHAT_KEY_SERVICES] == ["OpenRouter", "NanoGPT"]
    assert "Your LLM services" in HOW_TO
