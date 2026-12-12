"""Voices made ahead: the voice of an NPC who joins a conversation is made as soon as the game delivers their clips (make_soon), so
their first line needn't wait for it. Only for the NPCs in the conversation, whose lines are coming.

A voice service that copies voices needs a clip from the game, then (for Pocket TTS) a saved voice made from it, which takes a few
seconds. In a group, a voice is made at a lower priority, as that NPC may not speak soon.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

from src.tts.voice_picker import STAND_INS, VoiceSpeaker
from src.voice_clips.clip_store import ClipStore
from src.voice_clips.requests import ClipRequests
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

log = get_topic_logger(LogTopic.VOICE_CLIPS)

LOOK_AGAIN_SECONDS = 2.0
SOON_GIVE_UP_SECONDS = 120 # an NPC's voice whose clips haven't come by then is made by their first line instead

_background = threading.local()


def in_background() -> bool:
    """Whether the voice being made is for an NPC in a group who may not speak soon (the program can then run at a lower priority)"""
    return getattr(_background, "on", False)


@dataclass
class Soon:
    """An NPC in the conversation whose voice is made once their clips arrive"""
    service: Any
    speaker: VoiceSpeaker
    named_voice: str | None
    since: float
    background: bool = False # made at the lower priority, as in a group the NPC may not speak soon


class VoicePreparation:
    def __init__(self, store: ClipStore, requests: ClipRequests) -> None:
        self.__requests = requests
        self.__lock = threading.RLock()
        self.__wake = threading.Event()
        self.__services: list[Any] = [] # every service that copies voices, alive now
        self.__thread: threading.Thread | None = None
        self.__soon: list[Soon] = [] # NPCs in the conversation, whose voices are made ahead
        requests.on_arrival = self.__wake.set

    # ---- services ----

    def add_service(self, service: Any) -> None:
        with self.__lock:
            if service not in self.__services:
                self.__services.append(service)

    def remove_service(self, service: Any) -> None:
        with self.__lock:
            if service in self.__services:
                self.__services.remove(service)

    def services_in_use(self) -> list[Any]:
        """What each service that copies voices and has spoken a line in game this run is (its VoiceServiceInfo). A service only
        heard with a button on the page doesn't count"""
        with self.__lock:
            return [s.info for s in self.__services if getattr(s, "info", None) is not None and getattr(s, "spoke_in_game", False)]

    # ---- the NPCs in the conversation ----

    def make_soon(self, service: Any, speaker: VoiceSpeaker, named_voice: str | None = None, background: bool = False) -> None:
        """An NPC joined the conversation: their voice is made as soon as the game delivers their clips. At once if they have them already.
        *background*: at a lower priority, for an NPC in a group who may not speak soon"""
        with self.__lock:
            self.__soon = [s for s in self.__soon if not (s.service is service and s.speaker == speaker)]
            self.__soon.append(Soon(service, speaker, named_voice, time.time(), background))
        self.__start()

    def __make_soon(self) -> bool:
        """Makes at most one voice of an NPC in the conversation. True when one was tried"""
        with self.__lock:
            soon, services = list(self.__soon), list(self.__services)
        now = time.time()
        for item in soon:
            service = item.service
            done = service not in services # stopped (the settings changed)
            pick = None
            if not done:
                pick = service.pick_voice(item.speaker, item.named_voice)
                if pick.kind in STAND_INS and not self.__requests.voice_type_settled(item.speaker.voice_type):
                    done = now - item.since > SOON_GIVE_UP_SECONDS # their own clips are still on the way
                    if not done:
                        continue
                done = done or not pick.clip_path or service.voice_ready(pick)
            if not done and not service.is_ready():
                continue # the program is starting or downloading its model
            with self.__lock:
                if item in self.__soon:
                    self.__soon.remove(item)
            if done:
                continue
            _background.on = item.background
            try:
                service.prepared_voice(pick)
            except Exception as e:
                log.debug(f"{service.info.name}: could not make the voice '{pick.label}' ahead: {e}. Their first line makes it")
            finally:
                _background.on = False
            return True
        return False

    # ---- the thread that makes them ----

    def __start(self) -> None:
        with self.__lock:
            if self.__thread is None or not self.__thread.is_alive():
                self.__thread = threading.Thread(target=self.__run, name="Voice preparation", daemon=True)
                self.__thread.start()
        self.__wake.set()

    def __run(self) -> None:
        while True:
            self.__wake.wait(LOOK_AGAIN_SECONDS)
            self.__wake.clear()
            try:
                self.__requests.collect()
                if self.__make_soon():
                    self.__wake.set() # look again at once: there may be more
            except Exception as e:
                log.warning(f"Voice clips: could not get a voice ready ahead: {e}")
                time.sleep(LOOK_AGAIN_SECONDS)


_shared: dict[str, VoicePreparation] = {}
_shared_lock = threading.Lock()


def preparation_for(store: ClipStore, requests: ClipRequests) -> VoicePreparation:
    """One per voice clips folder, shared by the services, the page and the replies to the game"""
    with _shared_lock:
        found = _shared.get(store.folder)
        if found is None:
            found = VoicePreparation(store, requests)
            _shared[store.folder] = found
        return found
