"""Player2: AI replies, the Model list, speech-to-text and the once-a-minute check-in, each sent to a pretend Player2 app on this PC.
Every request must carry Mantella's Game Client Id, or Player2 doesn't count the player's usage and the free model isn't free"""
import asyncio
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import parse_qsl, urlsplit

import numpy as np
import pytest

from src.config.config_loader import ConfigLoader
from src.conversation.npc_initiative import InitiativeCandidate, choose_initiator
from src.game_manager import GameStateManager
from src.llm import player2
from src.llm.client_base import ClientBase
from src.llm.llm_client import LLMClient
from src.llm.llm_services import BUILT_IN_SERVICES, llm_services
from src.llm.messages import UserMessage
from src.llm.service_provider import Player2ServiceProvider, llm_service_factory
from src.llm.summary_client import SummaryLLMCLient
from src.stt_backends import build_backend, chosen
from src.stt_backends.base import KEY_REFUSED, UNREACHABLE, SpeechError
from src.stt_backends.presets import STTChoice, find
from src.ui.stt_ui import PLAYER2_PLACEHOLDER, placeholder_for
from tests.stt.fake_stt_server import form_fields
from tests.test_game_master_decisions import config as game_master_config, game_master, npc
from tests.test_npc_initiative import config as initiative_config

GAME_KEY = "test-game-client-id"
CHAT_KEY_FILE = "GPT_SECRET_KEY.txt"
IMAGE_KEY_FILE = "IMAGE_SECRET_KEY.txt"
CATALOG = {"object": "list", "data": [
    {"id": "gemini_3_flash", "object": "model", "kind": "llm", "name": "Gemini 3 Flash", "patron_only": False},
    {"id": "claude-sonnet-5", "object": "model", "kind": "llm", "name": "Claude Sonnet 5", "patron_only": True},
]}


class FakePlayer2:
    """A stand-in Player2 app: answers chat (streamed or not), the model catalogue, speech-to-text and the check-in, and records each
    request's path, headers and body"""

    def __init__(self, status: int = 200):
        self.status = status # what every request is answered with, when not 200
        self.requests: list[dict] = []
        app = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send_json(self, body: dict, code: int = 200):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                app.requests.append({"path": self.path, "headers": dict(self.headers)})
                if app.status != 200:
                    return self.send_json({"message": "no"}, app.status)
                path = urlsplit(self.path).path
                if path == "/v1/health":
                    return self.send_json({"client_version": "test"})
                if path == "/v1/catalog/models":
                    return self.send_json(CATALOG)
                self.send_json({}, 404)

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                path = urlsplit(self.path).path
                record = {"path": self.path, "headers": dict(self.headers)}
                app.requests.append(record)
                if app.status != 200 and path == "/v1/decisions":
                    return self.send_json({"message": "said by Player2"}, app.status)
                if app.status != 200:
                    return self.send_json({"error": {"message": "no"}}, app.status)
                if path == "/v1/stt/whisper/audio/transcriptions":
                    record["fields"] = dict(form_fields(self.headers.get("Content-Type", ""), body))
                    return self.send_json({"text": "Have you seen Proventus?"})
                request = json.loads(body)
                record["json"] = request
                if path == "/v1/decisions":
                    return self.send_json({"model": request["model"], "usage": {"input_tokens": 100, "output_tokens": 1},
                                           "answers": {name: app.decide(question) for name, question in request["questions"].items()}})
                if not request.get("stream"):
                    return self.send_json({"id": "1", "object": "chat.completion", "created": 0, "model": "gemini3-flash",
                                           "choices": [{"index": 0, "finish_reason": "stop",
                                                        "message": {"role": "assistant", "content": "I am sworn to carry your burdens."}}]})
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for piece in ("I am sworn ", "to carry your burdens."):
                    chunk = {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "gemini3-flash",
                             "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]}
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_address[1]
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    @staticmethod
    def decide(question: dict) -> dict:
        """As Player2's decision models answer: a choice question picks its first option, a yes/no question is a likely yes"""
        if question["type"] == "noul":
            return {"type": "noul", "noul": 0.9}
        options = list(question["criteria"])
        return {"type": "choice", "choice": options[0], "confidence": 0.9,
                "probabilities": {option: 0.9 if option == options[0] else 0.1 for option in options}}

    def close(self):
        self._httpd.shutdown()
        self._httpd.server_close()

    def paths(self) -> list[str]:
        return [urlsplit(r["path"]).path for r in self.requests]


@pytest.fixture
def app_folder(tmp_path: Path, monkeypatch) -> Path:
    """Where the Player2 app writes its port: %APPDATA%/game.player2.client/api.port, in a folder of the test's own"""
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    monkeypatch.setattr(player2, "GAME_CLIENT_ID", GAME_KEY)
    folder = tmp_path / "AppData" / "game.player2.client"
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def app(app_folder: Path):
    """The pretend Player2 app, running, with its port written where Mantella looks"""
    fake = FakePlayer2()
    (app_folder / "api.port").write_text(str(fake.port))
    yield fake
    fake.close()


@pytest.fixture
def keys_folder(tmp_path: Path, monkeypatch) -> Path:
    mantella_folder = tmp_path / "a" / "b" / "c"
    mantella_folder.mkdir(parents=True)
    monkeypatch.setattr("src.utils.resolve_path", lambda: mantella_folder)
    monkeypatch.chdir(tmp_path)
    (tmp_path / CHAT_KEY_FILE).write_text("sk-openrouter")
    return tmp_path


def ask(client: ClientBase, config: ConfigLoader) -> str:
    async def collect():
        return "".join([piece async for piece in client.streaming_call(UserMessage(config, "Are you ready to travel?"), False)])
    return asyncio.run(collect())


# ---- where the app is ----

def test_the_port_is_read_from_the_apps_file(app_folder: Path):
    assert not player2.app_running()
    assert player2.address() == "http://127.0.0.1:4315/v1" # the app's usual port, while it isn't running
    (app_folder / "api.port").write_text("4320\n")
    assert player2.app_running()
    assert player2.address() == "http://127.0.0.1:4320/v1" # 4315 was in use, so the app took another
    (app_folder / "api.port").write_text("garbled")
    assert player2.port() == 4315


def test_every_request_carries_the_game_key_and_a_chat_request_its_feature_and_suggestion(app_folder: Path):
    assert player2.headers() == {"player2-game-key": GAME_KEY}
    assert player2.headers(player2.SUMMARIES, "gemini_3_flash") == {
        "player2-game-key": GAME_KEY, "player2-resource": "summaries", "player2-suggested-model": "gemini_3_flash"}
    # "Picked in the Player2 app" is never a suggestion: the player's pick in the app, or the free model, answers
    assert player2.headers(player2.CONVERSATION, player2.APP_CHOICE) == {"player2-game-key": GAME_KEY, "player2-resource": "conversation"}
    assert "player2-suggested-model" not in player2.headers(player2.CONVERSATION, "Custom model")


def test_the_feature_names_never_change():
    """Player2 registers them for Mantella: a renamed one would lose every player's model picks for that feature"""
    assert player2.FEATURES == ("conversation", "group-conversation", "vision", "summaries", "thoughts", "reflections", "game-master",
                                "npc-events", "fallback", "actions", "bio-editor", "proofreading", "world-stories", "world-events")


# ---- AI replies ----

def test_npc_replies_go_to_the_app_with_the_game_key_and_no_key_of_the_players(default_config: ConfigLoader, keys_folder: Path, app: FakePlayer2):
    default_config.llm_api = "Player2"
    default_config.llm = player2.APP_CHOICE
    client = LLMClient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)
    assert client._base_url == f"http://127.0.0.1:{app.port}/v1"
    assert ask(client, default_config) == "I am sworn to carry your burdens."
    request = app.requests[-1]
    assert urlsplit(request["path"]).path == "/v1/chat/completions"
    assert request["json"]["stream"] is True
    assert request["headers"]["player2-game-key"] == GAME_KEY
    assert request["headers"]["player2-resource"] == "conversation"
    assert "player2-suggested-model" not in request["headers"]
    assert "sk-openrouter" not in request["headers"].get("Authorization", "") # the OpenRouter key never goes to Player2


def test_each_feature_names_itself_and_suggests_the_model_picked_for_it(default_config: ConfigLoader, keys_folder: Path, app: FakePlayer2):
    default_config.summary_llm_api = "Player2"
    default_config.summary_llm = "claude-sonnet-5"
    summary = SummaryLLMCLient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)
    assert summary.request_call(UserMessage(default_config, "Summarise.")) == "I am sworn to carry your burdens."
    headers = app.requests[-1]["headers"]
    assert headers["player2-resource"] == "summaries"
    assert headers["player2-suggested-model"] == "claude-sonnet-5"
    assert app.requests[-1]["json"]["model"] == "claude-sonnet-5"


def test_switching_to_player2_during_play_brings_its_headers(default_config: ConfigLoader, keys_folder: Path, app: FakePlayer2):
    default_config.llm_api = "OpenRouter"
    client = LLMClient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)
    assert "player2-game-key" not in client._header
    default_config.llm_api = "Player2"
    default_config.llm = player2.APP_CHOICE
    client.hot_swap_settings(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)
    assert client._header["player2-game-key"] == GAME_KEY
    assert client._base_url == f"http://127.0.0.1:{app.port}/v1"
    assert client._api_key == "abc123"


def test_a_closed_app_is_named_plainly(default_config: ConfigLoader, keys_folder: Path, app_folder: Path, caplog):
    (app_folder / "api.port").write_text("1") # nothing answers there
    default_config.llm_api = "Player2"
    client = LLMClient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)
    with caplog.at_level(logging.ERROR):
        try:
            ask(client, default_config)
        except Exception:
            pass
    assert player2.NOT_RUNNING in caplog.text


@pytest.mark.parametrize("status, words", [(401, "Sign in to the Player2 app"), (402, "out of Player2 joules")])
def test_player2s_refusals_are_named_plainly(default_config: ConfigLoader, keys_folder: Path, app: FakePlayer2, caplog, status, words):
    app.status = status
    default_config.llm_api = "Player2"
    client = LLMClient(default_config, CHAT_KEY_FILE, IMAGE_KEY_FILE)
    with caplog.at_level(logging.ERROR):
        try:
            ask(client, default_config)
        except Exception:
            pass
    assert words in caplog.text


def test_a_character_can_name_player2(default_config: ConfigLoader, keys_folder: Path, app: FakePlayer2):
    provider = llm_service_factory.get_provider("Player2")
    assert isinstance(provider, Player2ServiceProvider)
    client = provider.create_client("gemini_3_flash", default_config)
    assert client._base_url == f"http://127.0.0.1:{app.port}/v1" and client._api_key == "abc123"
    assert client._header["player2-suggested-model"] == "gemini_3_flash"


def test_player2_is_in_every_llm_service_list_and_cant_be_a_saved_services_name(default_config: ConfigLoader, keys_folder: Path):
    assert "Player2" in BUILT_IN_SERVICES
    assert llm_services.is_built_in("player2")
    for setting in ("llm_api", "summary_llm_api", "multi_npc_llm_api", "game_master_llm_api", "thoughts_llm_api", "vision_llm_api", "bio_llm_api",
                    "game_master_decision_service"):
        assert "Player2" in default_config.definitions.get_config_value_definition(setting).options


# ---- the Game Master's decision models ----

@pytest.fixture
def decision_client(default_config: ConfigLoader, keys_folder: Path, app: FakePlayer2) -> ClientBase:
    """The Game Master's client, made from the settings with Game Master Decision Service on Player2"""
    default_config.multi_npc_game_master_mode = True
    default_config.game_master_use_decision_model = True
    default_config.game_master_decision_service = "Player2"
    default_config.game_master_decision_model = "jev-1.14.0"
    client = GameStateManager.create_game_master_client(default_config, CHAT_KEY_FILE)
    assert client is not None
    return client


def assert_is_a_decision_request(request: dict) -> None:
    assert urlsplit(request["path"]).path == "/v1/decisions"
    assert request["json"]["model"] == "jev-1.14.0"
    assert request["headers"]["player2-game-key"] == GAME_KEY
    assert request["headers"]["player2-resource"] == "game-master"
    assert "player2-suggested-model" not in request["headers"]
    assert "sk-openrouter" not in request["headers"].get("Authorization", "") # the OpenRouter key never goes to Player2


def test_the_game_master_picks_the_next_speaker_through_player2(decision_client: ClientBase, app: FakePlayer2):
    cfg, lydia, ulfric = game_master_config(), npc("Lydia"), npc("Ulfric")
    history = [UserMessage(cfg, "Are you ready to travel?", "Dragonborn", False)]
    assert game_master(cfg, [lydia, ulfric], decision_client).choose_next_speaker(MagicMock(), history, True) is lydia
    assert_is_a_decision_request(app.requests[-1])


def test_npc_initiative_asks_player2_too(decision_client: ClientBase, app: FakePlayer2):
    chosen = choose_initiator(initiative_config(), decision_client, [InitiativeCandidate("Hulda", 1)], "Dragonborn", "Whiterun", 20, "")
    assert chosen is not None and chosen.name == "Hulda"
    assert_is_a_decision_request(app.requests[-1])


def test_a_game_master_on_player2_counts_as_use(no_users, decision_client: ClientBase, app: FakePlayer2):
    assert player2.HealthCheckIn().check_in()
    assert app.paths() == ["/v1/health"]


def test_the_decision_models_are_player2s_own_and_keep_to_its_token_limit(decision_client: ClientBase, app: FakePlayer2):
    models = ClientBase.get_decision_model_list("Player2", CHAT_KEY_FILE)
    assert [model for _, model in models.available_models] == ["jev-1.14.0", "jev-1.13.0", "jev-latest"]
    assert models.default_model == "jev-1.14.0"
    # Switching the service from OpenRouter must not keep OpenRouter's model: Player2 refuses names it doesn't know
    assert not models.is_model_in_list("perplexity/pplx-decider-v1.2")
    assert decision_client.token_limit == 32000
    assert app.requests == []


@pytest.mark.parametrize("status, words", [(401, "Sign in to the Player2 app"),
                                           (402, "or use the free model: turn off Use Decision Model for Game Master"), # the app has no decision models to pick
                                           (429, "Player2 is busy"),
                                           (503, "Player2 is busy"), (None, player2.NOT_RUNNING)])
def test_decision_problems_are_named_plainly(decision_client: ClientBase, app: FakePlayer2, app_folder: Path, caplog, status, words):
    if status is None:
        (app_folder / "api.port").write_text("1") # the app is closed: nothing answers there
    else:
        app.status = status
    with caplog.at_level(logging.ERROR):
        assert game_master(game_master_config(), [npc("Lydia")], decision_client).choose_next_speaker(MagicMock(), [], False) is None
        assert choose_initiator(initiative_config(), decision_client, [InitiativeCandidate("Hulda", 1)], "Dragonborn", "Whiterun", 20, "") is None
    told = [record.getMessage() for record in caplog.records if words in record.getMessage()]
    assert len(told) == 2 and told[0].startswith("Game Master") and told[1].startswith("NPC Initiative")
    if status is not None:
        assert all("(said by Player2)" in message for message in told) # what Player2 itself said comes along


# ---- the Model list ----

def test_the_model_list_starts_with_the_apps_pick_then_player2s_models(app: FakePlayer2):
    models = ClientBase.get_model_list("Player2", CHAT_KEY_FILE)
    assert models.available_models == [(player2.APP_CHOICE_LABEL, player2.APP_CHOICE), ("Gemini 3 Flash", "gemini_3_flash"),
                                       ("Claude Sonnet 5 (Player2 supporters)", "claude-sonnet-5")]
    assert models.default_model == player2.APP_CHOICE
    request = app.requests[-1]
    assert dict(parse_qsl(urlsplit(request["path"]).query)) == {"kind": "llm"}
    assert request["headers"]["player2-game-key"] == GAME_KEY


def test_without_the_app_the_model_list_still_offers_its_pick(app_folder: Path):
    (app_folder / "api.port").write_text("1")
    models = ClientBase.get_model_list("Player2", CHAT_KEY_FILE)
    assert models.available_models == [(player2.APP_CHOICE_LABEL, player2.APP_CHOICE)]


# ---- the check-in ----

def uses_player2(answer: bool = True):
    return lambda: answer


@pytest.fixture
def no_users(monkeypatch):
    """Nothing set up for Player2 yet: clients from other tests don't count"""
    import weakref
    monkeypatch.setattr(player2, "_users", weakref.WeakSet())


def test_the_check_in_runs_only_while_mantella_uses_player2(default_config: ConfigLoader, keys_folder: Path, app: FakePlayer2, no_users):
    check_in = player2.HealthCheckIn()
    # Fallback set to Player2 but turned off, so nothing is set up for it: no check-in
    default_config.fallback_llm_api = "Player2"
    assert not check_in.check_in()
    assert app.requests == []
    # NPCs talk through OpenRouter, and one character's file names Player2: its client counts
    client = llm_service_factory.get_provider("player2").create_client("gemini_3_flash", default_config)
    assert check_in.check_in()
    assert app.paths() == ["/v1/health"]
    assert app.requests[-1]["headers"]["player2-game-key"] == GAME_KEY
    # Switched to another service during play: it no longer counts
    client.hot_swap_settings("OpenRouter", "openrouter/free", None, 64000, [CHAT_KEY_FILE])
    assert not check_in.check_in()
    client.hot_swap_settings("Player2", player2.APP_CHOICE, None, 64000, [])
    assert check_in.check_in()
    del client
    import gc
    gc.collect()
    assert not check_in.check_in() # let go of: no longer in use


def test_speech_to_text_through_player2_counts_as_use(app: FakePlayer2, keys_folder: Path, no_users):
    backend = player2_speech()
    assert player2.in_use()
    del backend
    import gc
    gc.collect()
    assert not player2.in_use()


def test_the_check_in_carries_on_quietly_while_the_app_is_closed(app_folder: Path, caplog):
    (app_folder / "api.port").write_text("1")
    check_in = player2.HealthCheckIn(uses_player2())
    with caplog.at_level(logging.WARNING):
        assert not check_in.check_in()
        assert not check_in.check_in()
    assert caplog.text.count(player2.NOT_RUNNING) == 1 # said once, not every minute
    fake = FakePlayer2()
    try:
        (app_folder / "api.port").write_text(str(fake.port)) # the app is started, on a port of its own
        assert check_in.check_in()
        assert fake.paths() == ["/v1/health"]
    finally:
        fake.close()


def test_the_check_in_runs_every_minute_on_its_own_thread(app: FakePlayer2):
    check_in = player2.HealthCheckIn(uses_player2(), every_seconds=0.05)
    check_in.start()
    try:
        started = time.monotonic()
        while check_in.checked_in < 3 and time.monotonic() - started < 2.0:
            time.sleep(0.02)
    finally:
        check_in.stop()
    assert check_in.checked_in >= 3


# ---- speech-to-text ----

def player2_speech():
    preset = find("Player2")
    return build_backend(STTChoice(preset, preset.default_model), SimpleNamespace(llm_api="OpenRouter"))


def test_speech_goes_to_the_app_with_the_game_key_and_no_key(app: FakePlayer2, keys_folder: Path):
    text = player2_speech().transcribe(np.zeros(16000, dtype=np.float32), "Names: Proventus.", ["Proventus"], "en")
    assert text == "Have you seen Proventus?"
    request = app.requests[-1]
    assert urlsplit(request["path"]).path == "/v1/stt/whisper/audio/transcriptions"
    assert request["headers"]["player2-game-key"] == GAME_KEY
    assert "Authorization" not in request["headers"]
    assert request["fields"]["model"] == b"whisper-1" and request["fields"]["language"] == b"en"


def test_speech_problems_are_named_plainly(app: FakePlayer2, app_folder: Path, keys_folder: Path):
    app.status = 401
    with pytest.raises(SpeechError) as refused:
        player2_speech().transcribe(np.zeros(16000, dtype=np.float32), "", [], "en")
    assert refused.value.kind == KEY_REFUSED and "Sign in to the Player2 app" in refused.value.message
    (app_folder / "api.port").write_text("1")
    with pytest.raises(SpeechError) as closed:
        player2_speech().transcribe(np.zeros(16000, dtype=np.float32), "", [], "en")
    assert closed.value.kind == UNREACHABLE and player2.NOT_RUNNING in closed.value.message


def test_the_key_box_says_player2_needs_no_key(keys_folder: Path):
    assert placeholder_for("Player2", False) == PLAYER2_PLACEHOLDER
    picked = chosen(SimpleNamespace(stt_service="Online Service", stt_online_service="Player2", stt_models={}))
    assert picked.preset.player2 and picked.model == "whisper-1"
