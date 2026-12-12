"""Voices made ahead: an NPC who joins a conversation gets their voice made as soon as their clips arrive"""
import json
import os
import shutil
from types import SimpleNamespace

import pytest

from src.tts.voice_picker import BUILT_IN, VOICE_TYPE_CLIP, VoicePick, VoiceSpeaker
from src.voice_clips import preparing
from src.voice_clips.clip_store import VOICE_TYPES, ClipStore
from src.voice_clips.preparing import VoicePreparation
from src.voice_clips.requests import RESULT_FILE, ClipRequests

GAME_LINE = os.path.join(os.path.dirname(__file__), "data", "dialoguesolitude__000dd60f_1.fuz")


@pytest.fixture
def store(tmp_path):
    return ClipStore(str(tmp_path / "voice_clips"))


@pytest.fixture
def requests(store):
    return ClipRequests(store)


@pytest.fixture
def preparation(store, requests, monkeypatch):
    found = VoicePreparation(store, requests)
    monkeypatch.setattr(found, "_VoicePreparation__start", lambda: None) # the tests make voices themselves, without the thread
    return found


class FakeService:
    """A service that copies voices: a voice is 'made' once prepared_voice ran for it"""
    def __init__(self, store: ClipStore, runs_online: bool = False, ready: bool = True) -> None:
        self.info = SimpleNamespace(name="Fake", runs_online=runs_online)
        self.store = store
        self.ready = ready
        self.made: list[str] = []
        self.in_background: list[bool] = []
        self.fail = False
        self.can_copy_voices = True

    def pick_voice(self, speaker, named_voice=None):
        clip = self.store.voice_type_clip(speaker.voice_type)
        return VoicePick(VOICE_TYPE_CLIP, speaker.voice_type.lower(), clip) if clip else VoicePick(BUILT_IN, "alba")

    def voice_ready(self, pick):
        return pick.key in self.made

    def is_ready(self):
        return self.ready

    def prepared_voice(self, pick):
        self.in_background.append(preparing.in_background())
        if self.fail:
            raise RuntimeError("no")
        self.made.append(pick.key)


def sent_requests(requests: ClipRequests) -> list[dict]:
    return [json.loads(r) for r in requests.requests_for_reply()]


def deliver(request: dict, voice_type: str | None = None, voice_types: list[str] | None = None) -> None:
    """What MantellaVoiceClips.dll does: a clip for a voice type, or the list of voice types"""
    os.makedirs(request["dest"], exist_ok=True)
    result = {"id": request["id"], "status": "ok", "clips": [], "missing": []}
    if voice_types is not None:
        result["voice_types"] = [{"name": v, "npcs": 1} for v in voice_types]
    if voice_type:
        shutil.copyfile(GAME_LINE, os.path.join(request["dest"], "1.fuz"))
        result["clips"] = [{"file": "1.fuz", "for": "voice_type", "path": f"sound\\voice\\skyrim.esm\\{voice_type.lower()}\\a__000dd60f_1.fuz",
                            "plugin": "Skyrim.esm", "info": "000DD60F", "size": 1, "source": "loose", "seconds": 4.6}]
    with open(os.path.join(request["dest"], RESULT_FILE), "w", encoding="utf-8") as file:
        json.dump(result, file)


def test_nothing_is_asked_for_until_an_npc_speaks(preparation, requests, store):
    preparation.add_service(FakeService(store))
    assert requests.requests_for_reply() == [] # Prepare all voices is gone: nobody asks for every voice type


def test_a_list_of_voice_types_an_older_mantella_asked_for_is_ignored(requests, store):
    """Prepare all voices pressed before the update: the game's answer comes back after it"""
    from src.voice_clips.requests import LIST, REQUEST_FILE
    dest = os.path.join(requests.incoming_folder, "vc1_1")
    os.makedirs(dest)
    with open(os.path.join(dest, REQUEST_FILE), "w", encoding="utf-8") as file:
        json.dump({"id": "vc1_1", "why": LIST}, file)
    deliver({"id": "vc1_1", "dest": dest}, voice_types=["MaleNord", "FemaleNord"])
    assert requests.collect() == 0
    assert requests.requests_for_reply() == [] and not os.path.exists(dest) # no clips asked for, and the answer is cleared away


def test_a_stopped_service_makes_no_more_voices(preparation, requests, store):
    service = FakeService(store)
    preparation.add_service(service)
    preparation.make_soon(service, VoiceSpeaker(voice_type="MaleNord"))
    preparation.remove_service(service) # the settings changed
    requests.ask_for("MaleNord")
    deliver(sent_requests(requests)[0], voice_type="MaleNord")
    requests.collect()
    assert not make_soon(preparation) and service.made == [] and preparation._VoicePreparation__soon == []


def test_a_first_clip_for_someone_speaking_still_brings_lines_to_hear(requests):
    requests.ask_for("FemaleEvenToned")
    assert json.loads(requests.requests_for_reply()[0])["count"] == 4


# ---- an NPC who joins a conversation ----

def make_soon(preparation) -> bool:
    return preparation._VoicePreparation__make_soon()


def test_a_new_voices_request_is_on_the_way_from_when_it_is_handed_to_the_game_until_it_is_delivered(requests):
    requests.ask_for("MaleNord")
    requests.ask_for("FemaleNord")
    assert requests.on_the_way(["voice_types/malenord"]) == [] # still waiting for a reply to ride on
    male, female = sent_requests(requests)
    assert requests.on_the_way(["voice_types/malenord", "voice_types/femalenord"]) == [male["id"], female["id"]]

    deliver(male, voice_type="MaleNord")
    requests.collect()
    assert requests.on_the_way(["voice_types/malenord"]) == []
    requests.waited_for([female["id"]])
    assert requests.on_the_way(["voice_types/femalenord"]) == [] # a line waited for it once already


def test_an_npc_who_joins_gets_their_voice_made_as_soon_as_their_clips_arrive(preparation, requests, store):
    service = FakeService(store)
    preparation.add_service(service)
    preparation.make_soon(service, VoiceSpeaker(voice_type="MaleNord"))
    requests.ask_for("MaleNord")
    request = sent_requests(requests)[0]
    assert not make_soon(preparation) and service.made == [] # not the stand-in while their clips are on the way

    deliver(request, voice_type="MaleNord")
    requests.collect()
    assert make_soon(preparation)
    assert service.made == ["malenord"] and service.in_background == [False] # needed now: not at the lower priority
    assert not make_soon(preparation) # done


def test_in_a_group_an_npcs_voice_is_made_at_the_lower_priority(preparation, requests, store):
    """Everyone nearby joins a group conversation: making all their voices at once mustn't slow the lines being spoken"""
    service = FakeService(store)
    preparation.add_service(service)
    requests.ask_for("MaleNord")
    deliver(sent_requests(requests)[0], voice_type="MaleNord")
    requests.collect()
    preparation.make_soon(service, VoiceSpeaker(voice_type="MaleNord"), background=True)
    assert make_soon(preparation)
    assert service.made == ["malenord"] and service.in_background == [True]
    assert not preparing.in_background() # the thread goes back to normal afterwards


def test_an_npc_whose_clips_never_come_is_left_to_their_first_line(preparation, requests, store, monkeypatch):
    service = FakeService(store)
    preparation.add_service(service)
    preparation.make_soon(service, VoiceSpeaker(voice_type="MaleNord"))
    monkeypatch.setattr(preparing, "SOON_GIVE_UP_SECONDS", -1)
    assert not make_soon(preparation)
    assert service.made == [] and preparation._VoicePreparation__soon == []


def test_a_voice_program_still_starting_makes_the_voice_once_it_is_ready(preparation, requests, store):
    service = FakeService(store, ready=False)
    preparation.add_service(service)
    preparation.make_soon(service, VoiceSpeaker(voice_type="MaleNord"))
    requests.ask_for("MaleNord")
    deliver(sent_requests(requests)[0], voice_type="MaleNord")
    requests.collect()
    assert not make_soon(preparation) and service.made == [] # the program is still starting: tried again later
    service.ready = True
    assert make_soon(preparation) and service.made == ["malenord"]
