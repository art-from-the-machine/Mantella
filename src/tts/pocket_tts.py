"""Pocket TTS, Kyutai's small voice program that copies a voice from a clip and runs on the processor.

Mantella downloads Kyutai's Windows program (one fixed version, checked against its published checksum) into
voice_programs/pocket-tts/ next to config.ini and starts it itself, in the language of the Language setting.
The program downloads Kyutai's model itself. The model that copies voices is behind a Hugging Face sign-in:
the player's token from HUGGINGFACE_SECRET_KEY.txt is handed to the program. Without access it only has its built-in voices,
and Mantella says why (the TTS page, the log and once in game).
Each clip is turned into a saved voice once (export-voice) and handed to the program through Mantella's own web address,
because the program won't read a voice from a file on this PC.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile
from typing import Any, Callable

import requests

from src import utils
from src.config.config_loader import ConfigLoader
from src.config.definitions.tts_definitions import KYUTAI_TEMPERATURE, POCKET_TTS_TEMPERATURE
from src.tts.clip_service import ClipVoiceService, clip_hash, clips_hash
from src.tts.model_catalog import live_value, with_model_limits
from src.tts.online_service import joined_clips
from src.tts.registry import VoiceServiceInfo
from src.tts.voice_notices import add_notice
from src.tts.voice_picker import BUILT_IN, VoicePick, VoiceSpeaker
from src.tts.voice_setups import key_saves, read_key_file
from src.voice_clips.preparing import in_background
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

voices_log = get_topic_logger(LogTopic.VOICES)

NAME = "Pocket TTS"
PROGRAM_VERSION = "v4.0.1" # Kyutai's release. Its program is 3.3.0, and pins the model of each language
ARCHIVE = "pocket-tts-3.3.0-x86_64-pc-windows-msvc.zip"
ARCHIVE_SHA256 = "98753041f2e65744b989776f87bccb93f1f574a08afe1890c5427ec94cd6309c" # from the release's SHA256SUMS
DOWNLOAD_URL = f"https://github.com/kyutai-labs/pocket-tts/releases/download/{PROGRAM_VERSION}/{ARCHIVE}"
EXE = "pocket-tts.exe"
PORT = 8030 # not 8000 (its own default) or 8020 (XTTS)
KEY_FILE = "HUGGINGFACE_SECRET_KEY.txt"
MODEL_PAGE = "https://huggingface.co/kyutai/pocket-tts"
TOKEN_PAGE = "https://huggingface.co/settings/tokens"

# Mantella's language code -> Kyutai's language, and where the model that copies voices is (pinned by the program version above)
LANGUAGES = {"en": "english", "fr": "french", "de": "german", "it": "italian", "pt": "portuguese", "es": "spanish", "nl": "dutch"}
_REVISION = "3e82814a68665eec246ff649b14c71331f955c06"
MODEL_REVISIONS = {"english": "db04f0e653473e5c7333c69686ac92b7460b0c1d", **{lang: _REVISION for lang in LANGUAGES.values() if lang != "english"}}
BUILT_IN_VOICES = {"alba", "marius", "javert", "jean", "fantine", "cosette", "eponine", "azelma", "charles", "george", "michael",
                   "bill_boerst", "peter_yearsley", "stuart_bell", "caro_davy", "giovanni", "lola", "juergen", "rafael", "daan", "estelle",
                   "anna", "eve", "jane", "mary", "paul", "vera"}
MALE_VOICE = {"italian": "giovanni", "german": "juergen", "portuguese": "rafael", "dutch": "daan"}
FEMALE_VOICE = {"spanish": "lola", "french": "estelle"}
# A built-in voice, as the program finds it itself when started with its language (defaults.rs, get_predefined_voice). Started with a
# model config instead (another Temperature), the program only takes it by this address
BUILT_IN_ADDRESS = ("hf://kyutai/pocket-tts-without-voice-cloning/languages/{language}/embeddings/{name}.safetensors"
                    "@a3055dcb533cf2ec90458008a01e7cef550bae2a")

# Whether the player's sign-in reaches the model that copies voices
ACCESS_OK = "ok"
ACCESS_NO_TOKEN = "no token"
ACCESS_BAD_TOKEN = "bad token"
ACCESS_NO_TERMS = "terms not accepted"
ACCESS_UNKNOWN = "unknown" # no internet, or Hugging Face didn't answer: tried anyway

ACCESS_MESSAGES = {
    ACCESS_NO_TOKEN: f"Pocket TTS can't clone voices: {KEY_FILE} is missing or empty, so every NPC uses a built-in voice. See 'Turn on voice cloning' under Pocket TTS on the Text-to-Speech page.",
    ACCESS_BAD_TOKEN: f"Pocket TTS can't clone voices: Hugging Face doesn't accept the token in {KEY_FILE}, so every NPC uses a built-in voice. Make a new read token at {TOKEN_PAGE}.",
    ACCESS_NO_TERMS: f"Pocket TTS can't clone voices: your Hugging Face account hasn't accepted Kyutai's terms, so every NPC uses a built-in voice. Accept them at {MODEL_PAGE}.",
}
CLONING_REFUSED = "could not download the weights for the model with voice cloning" # what Kyutai's program says without access


def kyutai_language(language: str | None) -> str:
    return LANGUAGES.get((language or "en").lower()[:2], "english")


def program_folder(save_folder: str) -> str:
    return os.path.join(save_folder, "voice_programs", "pocket-tts")


def voices_folder(save_folder: str, language: str) -> str:
    """Saved voices only work with the model they were made from, so they are kept per program version and language"""
    return os.path.join(program_folder(save_folder), "voices", PROGRAM_VERSION, language)


def temperature_config(save_folder: str, language: str, temperature: Any) -> str | None:
    """The model config the program is started with for another Temperature than Kyutai's: Kyutai's own config of the language
    (data/pocket_tts, the same as in the program) with that temperature. None for Kyutai's own temperature, or when there is no
    config: the program is then started with its language, as before"""
    try:
        temperature = round(float(temperature), 2)
    except (TypeError, ValueError):
        return None
    if abs(temperature - KYUTAI_TEMPERATURE) < 0.005:
        return None
    path = os.path.join(program_folder(save_folder), PROGRAM_VERSION, "configs", f"{language}-temperature-{temperature:g}.yaml")
    if os.path.exists(path):
        return path
    try:
        with open(os.path.join(utils.resolve_path(), "data", "pocket_tts", f"{language}.yaml"), encoding="utf-8") as file:
            kyutai = file.read()
    except OSError as e:
        voices_log.warning(f"Pocket TTS: can't use Temperature {temperature:g}, so it speaks with Kyutai's own: {e}")
        return None
    line = f"default_temperature: {temperature:g}"
    config, found = re.subn(r"(?m)^default_temperature:.*$", line, kyutai)
    if not found:
        config = f"{line}\n{kyutai}"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    part = f"{path}.{os.getpid()}-{threading.get_ident()}.part" # two lines at once each write their own, then the same file
    with open(part, "w", encoding="utf-8") as file:
        file.write(config)
    os.replace(part, path)
    return path


def has_avx2() -> bool:
    try:
        return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40)) # PF_AVX2_INSTRUCTIONS_AVAILABLE
    except Exception:
        return True


def check_access(token: str, language: str, timeout: float = 10.0) -> str:
    """Asks Hugging Face whether this token can download the model that copies voices"""
    if not token:
        return ACCESS_NO_TOKEN
    url = f"https://huggingface.co/kyutai/pocket-tts/resolve/{MODEL_REVISIONS.get(language, _REVISION)}/languages/{language}/model.safetensors"
    try:
        answer = requests.head(url, headers={"Authorization": f"Bearer {token}"}, timeout=timeout, allow_redirects=False)
    except requests.RequestException as e:
        voices_log.debug(f"Pocket TTS: could not reach Hugging Face to check the sign-in: {e}")
        return ACCESS_UNKNOWN
    if answer.status_code in (200, 302, 307):
        return ACCESS_OK
    if answer.status_code == 401:
        return ACCESS_BAD_TOKEN
    if answer.status_code == 403:
        return ACCESS_NO_TERMS
    return ACCESS_UNKNOWN


def install(save_folder: str) -> str:
    """Downloads Kyutai's program the first time, checks it is complete, and returns the path to pocket-tts.exe"""
    folder = os.path.join(program_folder(save_folder), PROGRAM_VERSION)
    exe = _find_exe(folder)
    if exe:
        return exe
    os.makedirs(folder, exist_ok=True)
    archive = os.path.join(folder, ARCHIVE)
    voices_log.info( f"Pocket TTS: downloading Kyutai's program ({PROGRAM_VERSION}, about 8 MB)...")
    with requests.get(DOWNLOAD_URL, stream=True, timeout=60) as answer:
        answer.raise_for_status()
        digest = hashlib.sha256()
        with open(archive + ".part", "wb") as file:
            for chunk in answer.iter_content(1 << 16):
                file.write(chunk)
                digest.update(chunk)
    if digest.hexdigest() != ARCHIVE_SHA256:
        os.remove(archive + ".part")
        raise RuntimeError("The Pocket TTS download is damaged or not Kyutai's (its checksum doesn't match). Try again later.")
    os.replace(archive + ".part", archive)
    with zipfile.ZipFile(archive) as zipped:
        zipped.extractall(folder)
    os.remove(archive)
    exe = _find_exe(folder)
    if not exe:
        raise RuntimeError(f"Kyutai's download has no {EXE} in it")
    voices_log.info( "Pocket TTS: program ready")
    return exe


def _find_exe(folder: str) -> str | None:
    if not os.path.isdir(folder):
        return None
    for root, _, files in os.walk(folder):
        if EXE in files:
            return os.path.join(root, EXE)
    return None


def _remove_other_versions(save_folder: str) -> None:
    """Programs and saved voices of older versions: their model is gone, so are they"""
    for parent in (program_folder(save_folder), os.path.join(program_folder(save_folder), "voices")):
        if not os.path.isdir(parent):
            continue
        for name in os.listdir(parent):
            if re.fullmatch(r"v\d[\d.]*", name) and name != PROGRAM_VERSION and os.path.isdir(os.path.join(parent, name)):
                shutil.rmtree(os.path.join(parent, name), ignore_errors=True)


def _language_folders(save_folder: str) -> list[str]:
    parent = os.path.join(program_folder(save_folder), "voices", PROGRAM_VERSION)
    if not os.path.isdir(parent):
        return []
    return [os.path.join(parent, name) for name in os.listdir(parent) if os.path.isdir(os.path.join(parent, name))]


def move_saved_voice(save_folder: str, from_key: str, to_key: str, clip_path: str) -> None:
    """A clip moved from one voice to another (an NPC's own voice used for their whole voice type): its saved voice moves with it,
    so the same clip isn't cloned again. Only a voice made from this very sound moves"""
    try:
        name = f"-{clip_hash(clip_path)}.safetensors"
    except OSError:
        return
    for folder in _language_folders(save_folder):
        source = os.path.join(folder, from_key + name)
        if not os.path.exists(source):
            continue
        try:
            for old in os.listdir(folder):
                if old.startswith(to_key + "-"):
                    os.remove(os.path.join(folder, old))
            os.replace(source, os.path.join(folder, to_key + name))
        except OSError as e:
            voices_log.warning(f"Could not reuse the saved voice, so it will be cloned again: {e}")


def remove_saved_voices(save_folder: str, key: str) -> None:
    """A voice that is gone (an NPC's own voice removed): its saved voice (about 4 MB) goes too"""
    for folder in _language_folders(save_folder):
        for name in os.listdir(folder):
            if name.startswith(key + "-"):
                try:
                    os.remove(os.path.join(folder, name))
                except OSError:
                    pass


def _remove_old_tries(save_folder: str) -> None:
    """Saved voices an earlier Mantella made to try a clip on the Voice Clips page (try_<voice>-<hash>.safetensors, about 4 MB each)"""
    for folder in _language_folders(save_folder):
        for name in os.listdir(folder):
            if name.startswith("try_"):
                try:
                    os.remove(os.path.join(folder, name))
                except OSError:
                    pass


def _clean_download_cache(days: int = 30) -> None:
    """Kyutai's program keeps every voice it fetched from a web address in ~/.cache/pocket_tts and never removes them.
    Each swapped clip has a new address, so old ones pile up"""
    folder = os.path.join(os.path.expanduser("~"), ".cache", "pocket_tts")
    if not os.path.isdir(folder):
        return
    cutoff = time.time() - days * 86400
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        try:
            if name.endswith(".safetensors") and os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            pass


def _model_on_pc(language: str, with_cloning: bool) -> bool:
    """Whether Kyutai's program already downloaded its model for this language. It keeps it in Hugging Face's download folder:
    the model that copies voices with a sign-in, the one with built-in voices only without"""
    hub = os.environ.get("HF_HUB_CACHE") or (os.path.join(os.environ["HF_HOME"], "hub") if os.environ.get("HF_HOME")
                                             else os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub"))
    repository = "models--kyutai--pocket-tts" if with_cloning else "models--kyutai--pocket-tts-without-voice-cloning"
    snapshots = os.path.join(hub, repository, "snapshots")
    try:
        return any(os.path.isfile(os.path.join(snapshots, snapshot, "languages", language, "model.safetensors"))
                   for snapshot in os.listdir(snapshots))
    except OSError:
        return False


READY_LINE = b"Server running" # what Kyutai's program prints once its model is loaded and it answers


def _follow_output(process: subprocess.Popen, log_path: str, started: float, downloading: bool) -> None:
    """Copies the program's output into pocket-tts.log, and says in Mantella's log when it can speak. Reads each line as the
    program writes it, so nothing is checked on a timer"""
    said_ready = False
    log = None
    try:
        log = open(log_path, "ab")
    except OSError as e:
        voices_log.debug(f"Pocket TTS: can't write the program's output into {log_path}: {e}")
    try:
        # Read to the end even when the log file can't be written: a program whose output isn't read stops once the pipe is full
        for line in iter(process.stdout.readline, b""):
            if log is not None:
                try:
                    log.write(line)
                    log.flush()
                except OSError:
                    pass
            if not said_ready and READY_LINE in line:
                said_ready = True
                took = f"{time.monotonic() - started:.0f} s" + (", with the download" if downloading else "")
                voices_log.info(f"Pocket TTS: ready, NPCs can speak with it (took {took})")
    except (OSError, ValueError):
        pass # the program stopped
    finally:
        if log is not None:
            log.close()


def _answers() -> bool:
    try:
        return requests.get(f"http://127.0.0.1:{PORT}/health", timeout=1).status_code == 200
    except requests.RequestException:
        return False


class _Program:
    """Kyutai's program, one for all of Mantella. Every settings change makes a new Pocket TTS service; it keeps using the running program,
    since starting it again reloads the model and the backup voice would speak meanwhile. It stops when no service uses it any more"""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.process: subprocess.Popen | None = None
        self.external = False # another copy of the program already answered on the port: it is used as it is
        self.settings: tuple[str, str, str, str] | None = None # (program, language, token, model config) it was started with
        self.users = 0
        self.job = None

    def is_running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def add_user(self) -> None:
        with self.lock:
            self.users += 1

    def remove_user(self) -> None:
        with self.lock:
            self.users = max(0, self.users - 1)
            if self.users == 0:
                self.stop()

    def stop(self) -> None:
        with self.lock:
            process, self.process, self.external, self.settings = self.process, None, False, None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()

    def launch(self, exe: str, language: str, token: str, log_path: str, environment: dict[str, str], config: str = "") -> None:
        """Starts the program, unless it already runs with the same language, sign-in and Temperature. *config*: the model config
        for another Temperature (temperature_config), empty for Kyutai's own"""
        with self.lock:
            settings = (exe, language, token, config)
            if self.is_running():
                if self.settings == settings:
                    return
                voices_log.info("Pocket TTS: the language, the sign-in or the Temperature changed, so the program starts again")
                self.stop()
            elif _answers():
                voices_log.info(f"Pocket TTS: a program already answers on port {PORT}, using it")
                self.external, self.settings = True, settings
                return
            command = [exe, "serve", "--host", "127.0.0.1", "--port", str(PORT)]
            if config: # the language's model with another temperature: its built-in voice by its address, as it has no language then
                default_voice = MALE_VOICE.get(language) or FEMALE_VOICE.get(language, "alba")
                command += ["--config", config, "--default-voice", BUILT_IN_ADDRESS.format(language=language, name=default_voice)]
            else:
                command += ["--language", language]
            voices_log.info( f"Pocket TTS: starting ({language}" + (f", Temperature {_temperature_of(config)})" if config else ")"))
            downloading = not _model_on_pc(language, with_cloning=bool(token))
            if downloading:
                voices_log.warning(f"Pocket TTS: downloading Kyutai's voice model for {language} (about 220 MB). This happens once. "
                                   "Don't talk to NPCs until 'Pocket TTS: ready' shows here, or their lines fail.")
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            self.process = subprocess.Popen(command, cwd=os.path.dirname(exe), env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            creationflags=subprocess.CREATE_NO_WINDOW)
            threading.Thread(target=_follow_output, args=(self.process, log_path, time.monotonic(), downloading),
                             name="Pocket TTS output", daemon=True).start()
            self.external, self.settings = False, settings
            self.__tie_to_mantella(self.process)

    def __tie_to_mantella(self, process: subprocess.Popen) -> None:
        """The program closes when Mantella closes, however Mantella ends"""
        try:
            import win32api
            import win32con
            import win32job
            if self.job is None:
                self.job = win32job.CreateJobObject(None, "")
                limits = win32job.QueryInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation)
                limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, limits)
            handle = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, process.pid)
            win32job.AssignProcessToJobObject(self.job, handle)
        except Exception as e:
            voices_log.debug(f"Pocket TTS: could not tie the program to Mantella ({e}); it is stopped when the voice service changes")


_program = _Program()


def _temperature_of(config: str) -> str:
    found = re.search(r"-temperature-([\d.]+)\.yaml$", config)
    return found.group(1) if found else "?"


class PocketTTS(ClipVoiceService):
    request_timeout = 60.0 # a long line on a slow processor
    SETUP_WAIT_SECONDS = 5.0 # for the first line, while the setup checks the sign-in. Longer, and the backup service speaks
    START_WAIT_SECONDS = 20.0 # for the program to answer after it is started again (its model is downloaded by then)
    DOWNLOAD_WAIT_SECONDS = 600.0 # with no Backup Voice Service: how long a line waits for the first download at most
    WAIT_STEP_SECONDS = 1.0 # how often a waiting line checks whether Pocket TTS is ready

    def __init__(self, config: ConfigLoader, info: VoiceServiceInfo) -> None:
        self.__hashes: dict[tuple, str] = {} # set first: the shared part may ask whether a voice is ready as soon as it is set up
        super().__init__(config, info)
        self.__save_folder = config.save_folder
        self.__mantella_port = int(config.port)
        self.__kyutai_language = kyutai_language(config.language)
        self.__exe: str | None = None
        self.__stopped = False
        self.__setup_error: str | None = None
        self.__said_waiting = False # a line waited for the first download, and the log said why
        self.__access = ACCESS_UNKNOWN
        self.__token = ""
        self.__token_saves = key_saves(KEY_FILE) # set again when the setup reads the token
        self.__token_lock = threading.Lock()
        self.__ready = threading.Event() # the program is installed and the sign-in checked
        _program.add_user() # now, not in the setup: the service this one replaces may be stopped before the setup is done
        threading.Thread(target=self.__set_up, name="Pocket TTS setup", daemon=True).start()

    # ---- what the shared part asks ----

    def built_in_voice(self, gender: int | None) -> str:
        if gender == 1:
            return FEMALE_VOICE.get(self.__kyutai_language, "alba")
        return MALE_VOICE.get(self.__kyutai_language, "jean")

    def has_voice(self, name: str) -> bool:
        return name.lower() in BUILT_IN_VOICES

    @property
    def can_copy_voices(self) -> bool:
        return self.__access in (ACCESS_OK, ACCESS_UNKNOWN)

    @property
    def access(self) -> str:
        return self.__access

    def pick_voice(self, speaker: VoiceSpeaker | None, named_voice: str | None = None) -> VoicePick:
        self.__use_saved_token()
        pick = super().pick_voice(speaker, named_voice)
        if pick.clip_path and not self.can_copy_voices:
            return VoicePick(BUILT_IN, self.built_in_voice(speaker.gender if speaker else None), None)
        return pick

    def is_ready(self) -> bool:
        return (_program.external or _program.is_running()) and self.__answers()

    def __started_as_set(self) -> bool:
        """The program runs with the Temperature set on the page now (one already running on the port is used as it is)"""
        return _program.external or _program.settings == self.__settings()

    def start(self) -> None:
        """With a Backup Voice Service, a line that comes while Pocket TTS gets ready (the first start downloads Kyutai's model) goes to
        the backup at once. With none, the line waits for it instead, up to DOWNLOAD_WAIT_SECONDS: failing would end the conversation"""
        waits = self.__waits_for_download()
        if not self.__ready.is_set():
            self.__say_line_waits(waits)
            if not self.__wait_until(self.__ready.is_set, self.DOWNLOAD_WAIT_SECONDS if waits else self.SETUP_WAIT_SECONDS):
                raise RuntimeError("Pocket TTS is still being set up")
        if self.__setup_error:
            raise RuntimeError(self.__setup_error)
        restarting = False # running with another Temperature or sign-in: its model is on the PC already, nothing downloads
        with _program.lock:
            if self.is_ready() and self.__started_as_set():
                return
            if _program.is_running() and _program.settings == self.__settings():
                # Started and not answering yet: the first start downloads Kyutai's model
                if not waits:
                    raise RuntimeError("Pocket TTS is still getting ready (the first start downloads Kyutai's model, about 220 MB)")
            else:
                if _program.process is not None and not _program.is_running():
                    voices_log.warning(f"Pocket TTS stopped (exit code {_program.process.returncode}), starting it again. See {self.__log_path()}")
                _program.external = False
                restarting = _program.is_running()
                self.__launch()
                if _program.external or _program.process is None:
                    return
            process = _program.process
        if not restarting:
            self.__say_line_waits(waits)
        if self.__wait_until(lambda: process.poll() is not None or self.__answers(), self.DOWNLOAD_WAIT_SECONDS if waits else self.START_WAIT_SECONDS):
            if process.poll() is not None:
                raise RuntimeError(f"Pocket TTS stopped while starting. See {self.__log_path()}")
            return
        if restarting:
            raise RuntimeError("Pocket TTS is still starting again with the new settings")
        raise RuntimeError("Pocket TTS is still starting (the first start downloads Kyutai's model, about 220 MB)")

    def __waits_for_download(self) -> bool:
        """No Backup Voice Service picked: nobody else can speak the line"""
        from src.tts.registry import voice_services
        return voice_services.find(getattr(self._config, "tts_backup_service_name", None)) is None

    def __say_line_waits(self, waits: bool) -> None:
        """Once per service, in Mantella's log: why the NPC is silent for now"""
        if waits and not self.__said_waiting:
            self.__said_waiting = True
            voices_log.warning("Pocket TTS isn't ready yet (the first start downloads Kyutai's voice model, about 220 MB), and no Backup Voice "
                               "Service is picked, so the NPC's line waits for it. 'Pocket TTS: ready' shows here when it can speak.")

    def __wait_until(self, done: Callable[[], bool], seconds: float) -> bool:
        """Waits for *done*, checking about once a second. Gives up when the time is up or Mantella stops the reply (the player
        interrupts, the conversation ends). True when *done*"""
        deadline = time.monotonic() + seconds
        stopped = getattr(self, "stop_waiting", None) or (lambda: False)
        while True:
            if done():
                return True
            if time.monotonic() >= deadline or stopped():
                return False
            time.sleep(min(self.WAIT_STEP_SECONDS, max(0.0, deadline - time.monotonic())))

    def stop(self) -> None:
        """This service is done. The program stops once no Pocket TTS service uses it"""
        super().stop()
        if not self.__stopped:
            self.__stopped = True
            _program.remove_user()

    def _limits(self):
        """As much of a voice's clips as Seconds of speech to clone says, as set on the page now"""
        return with_model_limits(self._config, self._info)

    def prepare_voice(self, pick: VoicePick) -> Any:
        """A voice's clips become a saved voice once, handed to the program through Mantella's own web address. Several clips are
        joined into one sound first: Kyutai's program clones from one file"""
        if not pick.clip_path:
            return pick.key
        if not self.is_ready():
            # Making a voice loads the model, which the program downloads on its first start: only once that is done
            raise RuntimeError(self.__setup_error or "Pocket TTS is still getting ready")
        clip_hash = self.__clip_hash(pick)
        folder = voices_folder(self.__save_folder, self.__kyutai_language)
        os.makedirs(folder, exist_ok=True)
        file_name = f"{pick.key}-{clip_hash}.safetensors"
        saved = os.path.join(folder, file_name)
        if not os.path.exists(saved):
            for old in os.listdir(folder): # the voice from a clip that was swapped
                if old.startswith(pick.key + "-"):
                    os.remove(os.path.join(folder, old))
            clips = self.clips_for(pick)
            if len(clips) <= 1:
                self.__export_voice(pick.clip_path, saved)
            else:
                # A file of its own, outside the voices folder: a voice made for a line and the same one made ahead at once never
                # share it, and the clean-up of a voice's old saved voices above can't remove it while it is read
                handle, joined = tempfile.mkstemp(prefix=f"mantella-{pick.key}-", suffix=".joined.wav")
                try:
                    with os.fdopen(handle, "wb") as file:
                        file.write(joined_clips(clips))
                    self.__export_voice(joined, saved)
                finally:
                    try:
                        os.remove(joined)
                    except OSError:
                        pass
        return f"http://127.0.0.1:{self.__mantella_port}/voices/{self.__kyutai_language}/{file_name}?v={clip_hash}"

    def voice_ready(self, pick: VoicePick) -> bool:
        """A saved voice on disk, from an earlier run too"""
        if not pick.clip_path:
            return True
        try:
            clip_hash = self.__clip_hash(pick)
        except OSError:
            return False
        return os.path.exists(os.path.join(voices_folder(self.__save_folder, self.__kyutai_language), f"{pick.key}-{clip_hash}.safetensors"))

    def __clip_hash(self, pick: VoicePick) -> str:
        """The clips' hash names its saved voice: one clip's is its own, so a voice made from the top clip only keeps its name. Kept
        while the clip files are unchanged, so checking a voice doesn't read the clips each time"""
        version = (pick.clip_path, self._clip_version(pick))
        found = self.__hashes.get(version)
        if found is None:
            found = clips_hash(self.clips_for(pick))
            self.__hashes[version] = found
        return found

    def speak(self, text: str, voice: Any, out_path: str) -> None:
        if not self.__started_as_set():
            self.start() # another Temperature was set on the page: the program starts again with it
        if isinstance(voice, str) and self.has_voice(voice) and not _program.external and _program.settings and _program.settings[3]:
            voice = BUILT_IN_ADDRESS.format(language=self.__kyutai_language, name=voice.lower()) # started with a model config: no names
        answer = requests.post(f"http://127.0.0.1:{PORT}/tts", data={"text": text, "voice_url": voice}, timeout=self.request_timeout)
        if answer.status_code != 200:
            raise RuntimeError(f"Pocket TTS answered {answer.status_code}: {answer.text[:300]}")
        if not answer.content:
            raise RuntimeError("Pocket TTS sent back no sound")
        with open(out_path, "wb") as file:
            file.write(answer.content)

    # ---- inside ----

    def __set_up(self) -> None:
        try:
            if not has_avx2():
                raise RuntimeError("Pocket TTS needs a processor with AVX2 (most from 2013 on). This one doesn't have it, so the backup voice service speaks.")
            _remove_other_versions(self.__save_folder)
            _remove_old_tries(self.__save_folder)
            _clean_download_cache()
            with self.__token_lock:
                self.__token_saves = key_saves(KEY_FILE)
                self.__token = read_key_file(KEY_FILE)
            self.__access = check_access(self.__token, self.__kyutai_language)
            if self.__access in ACCESS_MESSAGES:
                self.__say_no_copying(ACCESS_MESSAGES[self.__access])
            self.__exe = install(self.__save_folder)
            if not self.__stopped:
                self.__launch() # started now, so the model downloads while you play rather than when the first line is due
        except Exception as e:
            self.__setup_error = str(e)
            utils.play_error_sound()
            voices_log.error(f"Pocket TTS: {e}")
            add_notice(f"Pocket TTS: {e}")
        finally:
            self.__ready.set()

    def __use_saved_token(self) -> None:
        """A token saved under 'Turn on voice cloning' while the service runs is used from the next line on, and by Hear it, without
        waiting for the game to start the voice services again. Whether Hugging Face takes it is checked when a voice is next made"""
        if not self.__ready.is_set() or key_saves(KEY_FILE) == self.__token_saves:
            return
        with self.__token_lock:
            saves = key_saves(KEY_FILE)
            if saves == self.__token_saves:
                return
            self.__token_saves = saves
            self.__token = read_key_file(KEY_FILE)
            self.__access = ACCESS_UNKNOWN if self.__token else ACCESS_NO_TOKEN
            voices_log.info("Pocket TTS: a new Hugging Face token was saved, so it is used from now on")
            if self.__exe and not self.__stopped and _program.is_running():
                self.__launch() # the program was started with the old sign-in: it starts again with the new one

    def __say_no_copying(self, message: str) -> None:
        voices_log.warning(message)
        add_notice("Pocket TTS can't clone voices, so NPCs use built-in voices. See Mantella's Text-to-Speech page.")

    def __environment(self) -> dict[str, str]:
        environment = dict(os.environ)
        if self.__token:
            environment["HF_TOKEN"] = self.__token # read by Kyutai's program for the gated download
        return environment

    def __log_path(self) -> str:
        return os.path.join(program_folder(self.__save_folder), "pocket-tts.log")

    def __settings(self) -> tuple[str, str, str, str]:
        return (self.__exe or "", self.__kyutai_language, self.__token, self.__config())

    def __config(self) -> str:
        """The model config for the Temperature set on the page now, empty for Kyutai's own"""
        try:
            return temperature_config(self.__save_folder, self.__kyutai_language,
                                      live_value(self._config, POCKET_TTS_TEMPERATURE, KYUTAI_TEMPERATURE)) or ""
        except OSError as e:
            voices_log.warning(f"Pocket TTS: can't use the Temperature setting, so it speaks with Kyutai's own: {e}")
            return ""

    def __launch(self) -> None:
        _program.launch(self.__exe, self.__kyutai_language, self.__token, self.__log_path(), self.__environment(), self.__config())

    def __answers(self) -> bool:
        return _answers()

    def __export_voice(self, clip_path: str, saved: str) -> None:
        command = [self.__exe, "export-voice", clip_path, saved, "--language", self.__kyutai_language, "-q"]
        # A voice made ahead runs below normal priority, so the game and the lines being spoken come first
        priority = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0) if in_background() else 0
        done = subprocess.run(command, cwd=os.path.dirname(self.__exe), env=self.__environment(), capture_output=True, text=True,
                              timeout=300, creationflags=subprocess.CREATE_NO_WINDOW | priority)
        if done.returncode != 0 or not os.path.exists(saved):
            output = (done.stderr or done.stdout or "").strip()
            if CLONING_REFUSED in output.lower():
                # Kyutai's program says this for any failed download, a network hiccup too: ask Hugging Face why
                access = check_access(self.__token, self.__kyutai_language)
                if access in ACCESS_MESSAGES:
                    self.__access = access
                    self.__say_no_copying(ACCESS_MESSAGES[access])
                else:
                    voices_log.warning("Pocket TTS could not download Kyutai's voice cloning model this time. "
                                    "Your sign-in is fine, so it tries again with the next line.")
            raise RuntimeError(f"Pocket TTS could not make a voice from {os.path.basename(clip_path)}: {output[-300:]}")

