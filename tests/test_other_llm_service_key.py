"""The old Other LLM service key: an address typed in but not saved as one of Your LLM services (tests/llm/test_llm_services.py) reads
it first, the named services keep theirs"""
import pytest

from src.config.config_loader import ConfigLoader
from src.llm.key_file_resolver import OTHER_SERVICE_KEY_FILE, key_file_resolver
from src.llm.llm_client import LLMClient
from src.llm.summary_client import SummaryLLMCLient

CHAT_KEY_FILE = "GPT_SECRET_KEY.txt"
IMAGE_KEY_FILE = "IMAGE_SECRET_KEY.txt"
TYPED_ADDRESS = "https://api.example.com/v1"


@pytest.fixture
def both_keys_saved(tmp_path, monkeypatch):
    """A mod folder holding the OpenRouter key and the Other LLM service key"""
    mantella_folder = tmp_path / "a" / "b" / "c"
    mantella_folder.mkdir(parents=True)
    monkeypatch.setattr("src.utils.resolve_path", lambda: mantella_folder)
    (tmp_path / CHAT_KEY_FILE).write_text("sk-openrouter")
    (tmp_path / OTHER_SERVICE_KEY_FILE).write_text("sk-other")


def test_a_typed_in_address_reads_the_other_service_key_then_the_chat_key():
    assert key_file_resolver.get_key_files_for_service(TYPED_ADDRESS, CHAT_KEY_FILE) == [OTHER_SERVICE_KEY_FILE, CHAT_KEY_FILE]


def test_named_services_never_read_the_other_service_key():
    assert key_file_resolver.get_key_files_for_service("OpenRouter", CHAT_KEY_FILE) == [CHAT_KEY_FILE]
    assert key_file_resolver.get_key_files_for_service("OpenAI", CHAT_KEY_FILE) == [CHAT_KEY_FILE]
    assert key_file_resolver.get_key_files_for_service("NanoGPT", CHAT_KEY_FILE) == ["NANOGPT_SECRET_KEY.txt", CHAT_KEY_FILE]


def test_npc_replies_at_a_typed_in_address_send_the_other_service_key(default_config: ConfigLoader, both_keys_saved):
    default_config.llm_api = TYPED_ADDRESS
    client = LLMClient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)
    assert client._api_key == "sk-other"
    # Changing a setting mid-game rebuilds the client: it keeps the same key
    client.hot_swap_settings(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)
    assert client._api_key == "sk-other"


def test_npc_replies_on_openrouter_still_send_the_openrouter_key(default_config: ConfigLoader, both_keys_saved):
    default_config.llm_api = "OpenRouter"
    assert LLMClient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)._api_key == "sk-openrouter"


def test_summaries_at_a_typed_in_address_send_the_other_service_key(default_config: ConfigLoader, both_keys_saved):
    default_config.summary_llm_api = TYPED_ADDRESS
    assert SummaryLLMCLient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)._api_key == "sk-other"


def test_a_typed_in_address_without_its_own_key_still_sends_the_chat_key(default_config: ConfigLoader, tmp_path, monkeypatch):
    mantella_folder = tmp_path / "a" / "b" / "c"
    mantella_folder.mkdir(parents=True)
    monkeypatch.setattr("src.utils.resolve_path", lambda: mantella_folder)
    monkeypatch.chdir(tmp_path) # key files in Mantella's own folder, where the tests run, are out of reach
    (tmp_path / CHAT_KEY_FILE).write_text("sk-openrouter")
    default_config.llm_api = TYPED_ADDRESS
    assert LLMClient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)._api_key == "sk-openrouter"

