"""Player2: a desktop app players sign in to, which answers mods on the player's PC with AI replies and speech-to-text, paid for with the
player's Player2 joules or the free model. Mantella reaches it at http://127.0.0.1:<port>/v1.

Player2 asks two things of every mod, or the player's usage isn't counted, the free model isn't free for them, and the mod can be taken down:
- every request carries Mantella's Game Client Id in the player2-game-key header
- the mod checks in at /v1/health about once a minute while it uses Player2 (HealthCheckIn), from which Player2 counts the minutes the
  mod is used

Each request also names the Mantella feature it is for (player2-resource), so the player can pick a model per feature in the Player2 app, and
the model picked in Mantella's Model list goes along as Mantella's suggestion (player2-suggested-model)"""
from __future__ import annotations

import os
import threading
import weakref
from pathlib import Path
from typing import Any, Callable

import requests

from src.llm.llm_model_list import LLMModelList
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

log = get_topic_logger(LogTopic.AI_REPLIES)

SERVICE_NAME = "Player2"
# Mantella's Game Client Id, from the "My creations" page of Player2's developer site. Public by design: every player's requests carry it
GAME_CLIENT_ID = "01a24d30-6bf7-7b9b-ad1b-115853d32f79"
DEFAULT_PORT = 4315
CHECK_IN_SECONDS = 60
TIMEOUT_SECONDS = 10

# The Model list's first entry: the model the player picked for the feature in the Player2 app, else the player's default (the free model
# for players who aren't Player2 supporters). Sent as the model name, which Player2 ignores, and never as a suggestion
APP_CHOICE = "player2"
APP_CHOICE_LABEL = "Picked in the Player2 app"
SUPPORTERS_ONLY = " (Player2 supporters)"

# The features Mantella names in player2-resource. Player2 registers them for Mantella: never rename one once released
CONVERSATION = "conversation"
GROUP_CONVERSATION = "group-conversation"
VISION = "vision"
SUMMARIES = "summaries"
THOUGHTS = "thoughts"
REFLECTIONS = "reflections"
GAME_MASTER = "game-master"
NPC_EVENTS = "npc-events"
FALLBACK = "fallback"
ACTIONS = "actions"
BIO_EDITOR = "bio-editor"
PROOFREAD = "proofreading" # Proofread What You Said
WORLD_STORIES = "world-stories" # The Writer and the Judge
WORLD_EVENTS = "world-events" # The same two of World Events
FEATURES = (CONVERSATION, GROUP_CONVERSATION, VISION, SUMMARIES, THOUGHTS, REFLECTIONS, GAME_MASTER, NPC_EVENTS, FALLBACK, ACTIONS, BIO_EDITOR, PROOFREAD,
            WORLD_STORIES, WORLD_EVENTS)

# The Game Master's decision models: TypeSafe's Jev, asked at /v1/decisions in the format OpenRouter's decision models take. Player2's
# model list leaves them out, so they are named here, its own default first
DECISIONS_PATH = "/decisions"
DECISION_MODELS = ("jev-1.14.0", "jev-1.13.0", "jev-latest")
DECISION_TOKEN_LIMIT = 32000 # Player2 takes 64k tokens per request but 32k per question, and every question is asked about the whole scene

# Speech-to-text: Player2's Whisper-style address, and its one model
STT_PATH = "/stt/whisper/audio/transcriptions"
STT_MODEL = "whisper-1"

# What the player is told when Player2 answers with an error code, or doesn't answer
NOT_RUNNING = "Player2 didn't answer. Start the Player2 app and sign in."
PROBLEMS = {
    401: "Player2 says you're not signed in. Sign in to the Player2 app.",
    402: "You're out of Player2 joules. Top up in the Player2 app, or pick a model there that costs less.",
    429: "Player2 is busy. Try again in a moment.",
    503: "Player2 is busy. Try again in a moment.",
}
# The same for a decision request, where the advice differs: the Player2 app has no decision models to pick
DECISION_PROBLEMS = {
    **PROBLEMS,
    402: "You're out of Player2 joules. Top up in the Player2 app, or use the free model: turn off Use Decision Model for Game Master and "
         "set Game Master LLM Service to Player2.",
}


def is_player2(service: Any) -> bool:
    return str(service or "").strip().lower().replace(" ", "") == "player2"


def port_file() -> Path:
    """The file the Player2 app writes its port to while it runs, and removes when it closes"""
    return Path(os.environ.get("APPDATA", "")) / "game.player2.client" / "api.port"


def port() -> int:
    try:
        return int(port_file().read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return DEFAULT_PORT


def app_running() -> bool:
    return port_file().is_file()


def address() -> str:
    """Where the Player2 app answers. Read each time: the app takes another port when 4315 is in use"""
    return f"http://127.0.0.1:{port()}/v1"


def decisions_url() -> str:
    """Where the Player2 app answers decision requests"""
    return address() + DECISIONS_PATH


def suggestion(model: Any) -> str | None:
    """The model to suggest to Player2 for a feature: the one picked in Mantella's Model list, none for "Picked in the Player2 app" """
    model = str(model or "").strip()
    if not model or model == APP_CHOICE or model.lower() in ("custom model", "custommodel"):
        return None
    return model


def headers(feature: str | None = None, model: Any = None) -> dict[str, str]:
    """The headers every request to Player2 carries: Mantella's Game Client Id, and for a chat request the feature it is for and the
    model Mantella suggests for it"""
    result = {"player2-game-key": GAME_CLIENT_ID}
    if feature:
        result["player2-resource"] = feature
    suggested = suggestion(model)
    if feature and suggested:
        result["player2-suggested-model"] = suggested
    return result


def problem(status: int | None, problems: dict[int, str] = PROBLEMS) -> str:
    """What to tell the player about an error code from Player2. *problems*: DECISION_PROBLEMS for a decision request"""
    if status is None:
        return NOT_RUNNING
    return problems.get(status, f"Player2 answered with error {status}.")


def model_list() -> LLMModelList:
    """The Model list of a box set to Player2: "Picked in the Player2 app", then the chat models Player2 offers"""
    options: list[tuple[str, str]] = [(APP_CHOICE_LABEL, APP_CHOICE)]
    try:
        answer = requests.get(f"{address()}/catalog/models", params={"kind": "llm"}, headers=headers(), timeout=TIMEOUT_SECONDS)
        if answer.status_code == 200:
            for model in answer.json().get("data", []):
                if model.get("kind", "llm") != "llm" or not model.get("id"):
                    continue
                name = model.get("name") or model["id"]
                options.append((f"{name}{SUPPORTERS_ONLY if model.get('patron_only') else ''}", model["id"]))
        else:
            log.warning(f"Player2's model list: {problem(answer.status_code)}")
    except (requests.RequestException, ValueError) as e:
        log.info(f"Player2's model list: {NOT_RUNNING} ({e})")
    return LLMModelList(options, APP_CHOICE, allows_manual_model_input=True)


def decision_model_list() -> LLMModelList:
    """The Game Master Decision Model list while its service is Player2. Only these: Player2 refuses any other name"""
    return LLMModelList([(model, model) for model in DECISION_MODELS], DECISION_MODELS[0], allows_manual_model_input=False)


# ---- the check-in ----

# What uses Player2 right now: each LLM client and speech-to-text backend set up for it registers itself, and drops out when Mantella lets
# go of it. A client switched to another service during play stops counting (its uses_player2 is then False)
_users: "weakref.WeakSet[Any]" = weakref.WeakSet()
_users_lock = threading.Lock()


def register(user: Any) -> None:
    """*user* (with a uses_player2 property) sends its requests to Player2: the check-in runs while it does"""
    with _users_lock:
        _users.add(user)


def in_use() -> bool:
    """Whether Mantella has an LLM client or a speech-to-text backend set up for Player2: for a conversation list, a character file, a
    model pool, the Fallback model, Advanced Actions, speech-to-text… Not a list set to Player2 that nothing uses (Fallback turned off)"""
    with _users_lock:
        users = list(_users)
    return any(getattr(user, "uses_player2", False) for user in users)


class HealthCheckIn:
    """Checks in with Player2 once a minute for as long as Mantella runs, while Mantella uses Player2 (in_use): Player2 counts Mantella's
    usage minutes from it. Says once when the app isn't running, and goes on quietly"""

    def __init__(self, uses_player2: Callable[[], bool] = in_use, every_seconds: float = CHECK_IN_SECONDS) -> None:
        self.__uses_player2 = uses_player2
        self.__every = every_seconds
        self.__stop = threading.Event()
        self.__thread: threading.Thread | None = None
        self.__told_not_running = False
        self.checked_in = 0 # times Player2 answered

    def start(self) -> None:
        if self.__thread is None:
            self.__thread = threading.Thread(target=self.__run, name="Player2 check-in", daemon=True)
            self.__thread.start()

    def stop(self) -> None:
        self.__stop.set()

    def __run(self) -> None:
        while not self.__stop.is_set():
            try:
                self.check_in()
            except Exception as e: # never let the check-in end Mantella's own work
                log.debug(f"Player2 check-in failed: {e}")
            self.__stop.wait(self.__every)

    def check_in(self) -> bool:
        """Checks in once, if Mantella uses Player2. True when Player2 answered"""
        if not self.__uses_player2():
            return False
        try:
            answer = requests.get(f"{address()}/health", headers=headers(), timeout=TIMEOUT_SECONDS)
        except requests.RequestException:
            if not self.__told_not_running:
                log.warning(NOT_RUNNING)
                self.__told_not_running = True
            return False
        if answer.status_code != 200:
            if not self.__told_not_running:
                log.warning(problem(answer.status_code))
                self.__told_not_running = True
            return False
        if self.__told_not_running:
            log.info("Player2 answers again.")
        self.__told_not_running = False
        self.checked_in += 1
        return True


_check_in: HealthCheckIn | None = None


def start_check_in() -> HealthCheckIn:
    """Starts the once-a-minute check-in when Mantella starts. It checks in only while Mantella uses Player2"""
    global _check_in
    if _check_in is None:
        _check_in = HealthCheckIn()
        _check_in.start()
    return _check_in
