"""The in-game test of the player in World Stories (tests/ingame/story_player) is only run by hand, in the game. These check the parts of it that
can go wrong without the game, so a run isn't wasted. Above all, a rehearsal: a small made-up game plays the same story, over the real web
server of MantellaSoftware, with the settings, the AI service and the voice of the test, and every check has to pass"""
import json
import os
import re
import threading
import time
from types import SimpleNamespace
from typing import Any, Callable

import httpx
import pytest
import uvicorn

from src.config.config_loader import ConfigLoader
from src.games.skyrim import Skyrim
from src.http.communication_constants import communication_constants as comm_consts
from src.http.http_server import http_server
from src.http.routes.mantella_route import mantella_route
from tests.ingame.silent_voice import start_silent_voice
from tests.ingame.story_player import story_player_ingame as driver
from tests.ingame.story_player.game_link import NOTE_TYPE, start_game_link
from tests.ingame.story_player.story_stand_in import GAME, JUDGE, MODEL, NOTE, NPC, WISHES, WRITER, Entry, Recording, start_story_stand_in
from tests.ingame.talk_settings.talk_settings_ingame import write_settings
from tests.test_conversation_events_flow import HULDA, MIKAEL, FakeGame, Person
from tests.test_conversation_events_flow import PLAYER as PLAYER_PERSON
from tests.world_stories.conftest import only_this_pc # noqa: F401 (nothing here may reach anything outside of this PC)
from tests.world_stories.test_story_messages import answers_message, day_message

SPELL_PATH = os.environ.get("MANTELLA_SPELL_PATH", os.path.join(os.path.dirname(__file__), "..", "..", "Mantella-Spell"))
FARENGAR = Person("Farengar Secret-Fire", 0x013BBB, 0x01A67E, 3)
PLAYER = PLAYER_PERSON.name
WORLD = PLAYER + str(driver.WORLD_ID)
ALL_THREE = f"Hulda, Mikael and {FARENGAR.name} want to talk to you."


def script(name: str) -> str:
    path = os.path.join(SPELL_PATH, "Scripts", "Source", f"{name}.psc")
    if not os.path.exists(path):
        pytest.skip(f"{path} not found")
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


# --- The settings ---

@pytest.fixture
def config_folder(tmp_path) -> str:
    """A Mantella folder with the test's settings, which are all there"""
    folder = str(tmp_path / "Mantella") + os.sep
    os.makedirs(folder)
    ConfigLoader(folder) # Writes a config.ini with every setting
    assert write_settings(os.path.join(folder, "config.ini"), driver.settings_for_test()) == []
    return folder


def test_no_model_is_left_out(config_folder):
    """A real AI service would cost money, and answer something else"""
    with open(os.path.join(config_folder, "config.ini"), encoding="utf-8") as f:
        settings = dict(re.findall(r"^(\w+) = (.*)$", f.read(), re.MULTILINE))
    services = {key: value for key, value in settings.items() if key.endswith("llm_api")}
    assert len(services) > 10 and set(services.values()) == {f"http://127.0.0.1:{driver.STAND_IN_PORT}/v1"}
    profiles = {key: value for key, value in settings.items() if "apply_profile" in key}
    assert len(profiles) > 10 and set(profiles.values()) == {"False"}
    assert settings["port"] == str(driver.MANTELLA_PORT) and settings["game_master_use_decision_model"] == settings["proofread"] == "False"


# --- The same names on both sides ---

def test_the_script_in_the_game_uses_the_same_names():
    text = script("MantellaStoryTest")
    ids = set(re.findall(r'"(?:PASS|FAIL|SKIP) ([a-z-]+) ', text)) | set(re.findall(r'^\s*Check\(conversation, repository, .*?, "([a-z-]+)", "', text, re.MULTILINE))
    assert ids == set(driver.CHECKS)
    numbers = {name: int(value, 0) for name, value in re.findall(r"^int Function (\w+)\(\) global.*\n\s*return (\w+)", text, re.MULTILINE)}
    assert numbers["TEST_PORT"] == driver.GAME_PORT and numbers["TEST_WORLD"] == driver.WORLD_ID
    for person, name in ((driver.HULDA, "HULDA"), (driver.MIKAEL, "MIKAEL"), (driver.FARENGAR, "FARENGAR")):
        assert numbers[name] == int(person.ref_id, 16) and f'"{person.base_id}"' in text
    assert f'return "{driver.MIDDLE_SAVE}"' in text and f"(bat {driver.BATCH})" in text and f'"{NOTE_TYPE}"' in text
    for note in ("quiet: begins", "quiet: ends", "initiative: Riverwood", "initiative: the inn", "initiative: ends"):
        assert f'repository, "{note}")' in text
    assert ALL_THREE in text and "storyTestRun" in script("MantellaRepository") and driver.BATCH_LINES[-1].split()[2] == "storyTestRun"


# --- Setting up and putting back ---

def test_everything_is_put_back_and_nothing_is_deleted(tmp_path, monkeypatch, capsys):
    mantella, game, saves, old = (str(tmp_path / name) for name in ("Mantella", "Skyrim", "Saves", "old"))
    for folder in (mantella, game, saves, old):
        os.makedirs(folder)
    ConfigLoader(mantella + os.sep)
    config_path = os.path.join(mantella, "config.ini")
    with open(config_path, "a", encoding="utf-8") as f:
        f.write("; my own\n")
    with open(config_path, "rb") as f:
        mine = f.read()
    monkeypatch.setattr(driver, "wait_for_mantella_to_stop", lambda folder: None)
    assert driver.setup(game, mantella) == ""
    with open(config_path, "rb") as f:
        assert f.read() != mine
    assert "not put away" in driver.setup(game, mantella) # A second time, it would save the test's settings as yours
    driver.begin_story(mantella, {**day_message(5), comm_consts.KEY_STARTCONVERSATION_WORLDID: WORLD})
    other = os.path.join(driver.conversations_folder(mantella), "Prisoner12", "world_stories.json")
    os.makedirs(os.path.dirname(other))
    for path in (other, os.path.join(saves, "mps_middle.ess"), os.path.join(saves, "mps_middle.skse"), os.path.join(saves, "Save 12.ess"), os.path.join(mantella, driver.RECORDING_FILE)):
        with open(path, "w", encoding="utf-8") as f:
            f.write(path)

    driver.cleanup(game, mantella, saves, old)
    with open(config_path, "rb") as f:
        assert f.read() == mine
    assert not os.path.exists(os.path.join(mantella, driver.BACKUP_FILE)) and not driver.playthroughs_of_test(mantella) and os.listdir(game) == []
    assert os.path.exists(other) and os.listdir(saves) == ["Save 12.ess"]
    moved = {file for _, _, files in os.walk(old) for file in files}
    assert {"mps_middle.ess", "mps_middle.skse", "world_stories.json", "mps.txt", "config.ini", driver.BACKUP_FILE, driver.RECORDING_FILE, "log.txt"} <= moved
    with open(os.path.join(old, "log.txt"), encoding="utf-8") as f:
        assert len(f.readlines()) == 7
    driver.cleanup(game, mantella, saves, old) # Nothing left to do
    assert os.path.exists(config_path)


def test_a_playthrough_of_the_player_is_never_touched(tmp_path):
    with pytest.raises(ValueError):
        driver.begin_story(str(tmp_path), {**day_message(5), comm_consts.KEY_STARTCONVERSATION_WORLDID: "Prisoner12"})
    message = {**day_message(5), comm_consts.KEY_STARTCONVERSATION_WORLDID: WORLD}
    driver.begin_story(str(tmp_path), message)
    with pytest.raises(ValueError):
        driver.begin_story(str(tmp_path), message)


# --- The rehearsal ---

class SmallGame(FakeGame):
    """Does what MantellaStoryTest and MantellaListenerScript do in the game, and sends the same messages to the same place"""

    def __init__(self, port: int, config: ConfigLoader):
        super().__init__(SimpleNamespace(_GameStateManager__config=config)) # type: ignore[arg-type]
        self.__client = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60)
        self.names: list[str] = [] # Who wants to come
        self.message = "" # What it shows
        self.is_closed = False
        self.__news_id = ""
        self.__number = 0

    def post(self, message: dict[str, Any]) -> dict[str, Any]:
        response = self.__client.post("/mantella", json=message)
        assert response.status_code == 200, response.text
        return response.json()

    def send(self, request: dict[str, Any]) -> dict[str, Any]:
        if request[comm_consts.KEY_REQUESTTYPE] == driver.START:
            request = {**request, comm_consts.KEY_STARTCONVERSATION_WORLDID: WORLD, comm_consts.KEY_STARTCONVERSATION_NPCINITIATIVE: True}
        return self.post(request)

    def note(self, text: str) -> None:
        assert self.post({comm_consts.KEY_REQUESTTYPE: NOTE_TYPE, "at": time.time(), "note": text})[comm_consts.KEY_WORLDSTORIES_ASKNEWS] is False

    def passed(self, *ids: str) -> None:
        for check_id in ids:
            assert check_id in driver.CHECKS
            self.note(f"PASS {check_id} rehearsed")

    def day(self, day: int, is_loaded: bool = False) -> None:
        """A day begins, or a save from this day is loaded"""
        if is_loaded:
            self.names, self.message, self.__news_id, self.__number = [], "", "", self.__number + 100
        reply = self.post({**day_message(day), comm_consts.KEY_STARTCONVERSATION_WORLDID: WORLD, comm_consts.KEY_WORLDSTORIES_PLAYERNAME: PLAYER,
                           comm_consts.KEY_WORLDSTORIES_CANCOME: True, comm_consts.KEY_WORLDSTORIES_NOCONVERSATION: is_loaded})
        assert reply[comm_consts.KEY_WORLDSTORIES_ASKNEWS] is True
        self.__ask()
        while reply.get(comm_consts.KEY_WORLDSTORIES_NAMES) or reply[comm_consts.KEY_WORLDSTORIES_ASKQUESTS]:
            reply = self.post({**answers_message(reply, day), comm_consts.KEY_STARTCONVERSATION_WORLDID: WORLD})

    def __ask(self) -> None:
        """AskForStoryNews, and TakeStoryNews once the answer has come"""
        self.__number += 1
        number = self.__number

        def wait() -> None:
            try:
                news = self.post({comm_consts.KEY_REQUESTTYPE: driver.NEWS, comm_consts.KEY_STARTCONVERSATION_WORLDID: WORLD,
                                  comm_consts.KEY_WORLDSTORIES_NEWSID: self.__news_id, comm_consts.KEY_WORLDSTORIES_NEWSNUMBER: number})
            except Exception:
                if self.is_closed:
                    return # The last request is still open when everything is closed
                raise
            if news.get(comm_consts.KEY_WORLDSTORIES_NEWSNUMBER) != self.__number:
                return
            self.names = news.get(comm_consts.KEY_WORLDSTORIES_NAMES, [])
            self.message = " ".join(news.get(comm_consts.KEY_WORLDSTORIES_MESSAGES, []))
            self.__news_id = news[comm_consts.KEY_WORLDSTORIES_NEWSID]
            if news[comm_consts.KEY_WORLDSTORIES_ASKNEWS]:
                self.__ask()
        threading.Thread(target=wait, daemon=True).start()

    def until(self, names: list[str], message: str) -> None:
        wait_until(lambda: self.names == names and self.message == message, lambda: f"{self.names}: {self.message}")

    def visit(self, person: Person, lines: int = 0) -> None:
        """Somebody from the story comes and talks to the player"""
        assert person.name in self.names
        self.start(person)
        for _ in range(lines):
            self.say("Tell me more about it.")
        assert self.is_running and len(self.lines) > lines
        self.lines = []
        self.end()

    def initiative_check(self) -> None:
        self.post({comm_consts.KEY_REQUESTTYPE: driver.INITIATIVE, comm_consts.KEY_STARTCONVERSATION_WORLDID: WORLD, comm_consts.KEY_ACTORS: [PLAYER_PERSON.actor(), MIKAEL.actor()],
                   comm_consts.KEY_CONTEXT: self.context()})


def wait_until(is_true: Callable[[], bool], describe: Callable[[], str], seconds: float = 20) -> None:
    ends = time.time() + seconds
    while not is_true():
        assert time.time() < ends, describe()
        time.sleep(0.05)


@pytest.fixture
def rehearsal(config_folder, tmp_path, english_language_info, monkeypatch):
    """The game, and everything that has happened so far. Every part listens on a free port"""
    monkeypatch.setenv("TMP", str(tmp_path)) # Where MantellaSoftware writes the voiced lines
    monkeypatch.setattr(Skyrim, "prepare_sentence_for_game", lambda *args, **kwargs: None) # There is no game to copy them into
    recording = Recording(str(tmp_path / "recording.jsonl"))
    stand_in, voice = start_story_stand_in(0, recording), start_silent_voice(0)
    config_path = os.path.join(config_folder, "config.ini")
    assert write_settings(config_path, {**driver.settings_for_test(stand_in.server_address[1]), "xtts_url": f"http://127.0.0.1:{voice.server_address[1]}"}) == []
    key_file = str(tmp_path / "key.txt")
    with open(key_file, "w", encoding="utf-8") as f:
        f.write("no-real-key")
    config = ConfigLoader(config_folder, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    route = mantella_route(config=config, stt_secret_key_file=key_file, image_secret_key_file=key_file, secret_key_file=key_file, language_info=english_language_info)
    server = http_server()
    server._setup_routes([route])
    mantella = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=mantella.run, daemon=True)
    thread.start()
    wait_until(lambda: mantella.started, lambda: "Mantella didn't start")
    port = mantella.servers[0].sockets[0].getsockname()[1]
    link = start_game_link(0, port, recording, lambda message: driver.begin_story(config_folder, message))
    game = SmallGame(link.server_address[1], config)
    yield game, recording
    game.is_closed = True
    mantella.should_exit = mantella.force_exit = True
    for running in (link, stand_in, voice):
        running.shutdown()
    thread.join(10)


def play(game: SmallGame) -> None:
    """The whole test, without the parts only the real game can do"""
    game.note("starting")
    game.passed(*(check_id for check_id in driver.CHECKS if check_id.startswith("plugin-")))
    game.note("quiet: begins")
    game.day(10, is_loaded=True)
    game.until([], "")
    time.sleep(0.5)
    game.passed("nobody-yet")
    game.note("quiet: ends")

    game.day(11)
    game.until(["Hulda"], "Hulda wants to talk to you.")
    game.passed("message", "message-repeats", "sneaking", "comes", "walks-up", "message-pauses")
    game.visit(HULDA)
    time.sleep(0.5)
    game.until(["Hulda"], "Hulda wants to talk to you.")
    game.passed("too-short", "once-a-day", "messages-off", "other-town")
    game.day(12)
    game.passed("next-day")
    game.visit(HULDA, lines=3)
    game.until([], "")
    game.passed("talked")

    game.day(13)
    game.until(["Hulda", "Mikael", FARENGAR.name], ALL_THREE)
    game.passed("three-people")
    game.day(14)
    game.note("initiative: Riverwood")
    game.initiative_check()
    game.note("initiative: the inn")
    game.visit(HULDA, lines=3)
    game.note("initiative: ends")
    game.until(["Mikael", FARENGAR.name], f"Mikael and {FARENGAR.name} want to talk to you.")
    game.passed("one-at-a-time", "one-is-done", "one-per-arrival", "not-free")
    game.visit(FARENGAR)
    game.passed("from-afar", "fight")

    game.day(13, is_loaded=True)
    game.until(["Hulda", "Mikael", FARENGAR.name], ALL_THREE)
    game.passed("older-save")
    game.day(14)
    game.passed("older-save-comes")
    game.visit(HULDA, lines=3)
    game.until(["Mikael", FARENGAR.name], f"Mikael and {FARENGAR.name} want to talk to you.")
    game.passed("older-save-talked")
    game.day(15)
    game.until([], "")
    game.passed("next-step")


def test_the_whole_test_in_a_rehearsal(rehearsal, capsys):
    game, recording = rehearsal
    play(game)
    report = driver.check(recording.entries)
    assert report.passed, capsys.readouterr().out
    with open(recording._Recording__path, encoding="utf-8") as f:
        assert len([json.loads(line) for line in f]) == len(recording.entries)

    # Each check finds what it is there for
    entries = recording.entries
    visit = next(i for i, entry in enumerate(entries) if entry.kind == GAME and entry.what == driver.START)
    told = next(i for i, entry in enumerate(entries) if i > visit and entry.kind == MODEL and entry.what == NPC)
    quiet = driver.noted(entries, "quiet: ends")
    inn = driver.noted(entries, "initiative: the inn")
    last = max(i for i, entry in enumerate(entries) if entry.kind == MODEL and entry.what == WRITER)
    check = Entry(GAME, driver.INITIATIVE, {})
    for changed in (
        [entry for entry in entries if not entry.what.startswith("PASS fight")],
        [*entries, Entry(NOTE, "FAIL fight somebody came", {})],
        [*entries[:quiet], check, *entries[quiet:]],
        [*entries[:inn + 1], check, *entries[inn + 1:]],
        [entry for entry in entries if entry.what != driver.INITIATIVE],
        [*entries[:told], Entry(MODEL, NPC, {"text": "Hello", "answer": ""}), *entries[told + 1:]],
        [*entries[:last], Entry(MODEL, WRITER, {**entries[last].data, "text": entries[last].data["text"].replace("Mikael and Farengar", "Farengar")}), *entries[last + 1:]],
    ):
        assert not driver.check(changed).passed


def test_a_skipped_check_does_not_fail(capsys):
    report = driver.Report()
    driver.check_notes([Entry(NOTE, f"{'SKIP' if check_id == 'fight' else 'pass'} {check_id} text", {}) for check_id in driver.CHECKS], report) # The game can change the case
    assert report.passed and "INFO fight: not checked, text" in capsys.readouterr().out


def test_the_stand_in_says_so_if_it_does_not_understand_a_request(tmp_path):
    recording = Recording(str(tmp_path / "recording.jsonl"))
    server = start_story_stand_in(0, recording)
    try:
        response = httpx.post(f"http://127.0.0.1:{server.server_address[1]}/v1/chat/completions", json={"model": JUDGE, "messages": [{"role": "user", "content": "?"}]})
        assert response.status_code == 400 and recording.entries[0].data["error"]
    finally:
        server.shutdown()
    assert set(WISHES[3]) == {driver.HULDA.name, driver.MIKAEL.name, driver.FARENGAR.name}
