"""Voice checks (src/games/voice_checks.py): with the Voices log at Full, where each NPC line's voice file is written and what the game
found about it, for finding out why NPCs are silent while their subtitles race by"""
import logging
import os
import shutil

import pytest

from src.character_manager import Character
from src.config.config_loader import ConfigLoader
from src.games import voice_checks
from src.games.skyrim import Skyrim
from src.http.communication_constants import communication_constants as comm_consts
from src.llm.sentence import Sentence
from src.llm.sentence_content import SentenceContent, SentenceTypeEnum

VOICES = "mantella.voices"
READY_WAV = "data/mantella_ready.wav" # A real wav shipped with Mantella


@pytest.fixture(autouse=True)
def forget_warnings():
    voice_checks._warned_missing.clear()
    yield
    voice_checks._warned_missing.clear()


def voice_folder(root) -> str:
    return os.path.join(root, "Sound", "Voice", "Mantella.esp", Skyrim.MANTELLA_VOICE_FOLDER)


def ship_placeholders(folder: str) -> None:
    """Mantella-Spell's own copies of the files each line is written over"""
    os.makedirs(folder, exist_ok=True)
    for name in (Skyrim.DIALOGUELINE1_FILENAME, Skyrim.DIALOGUELINE2_FILENAME):
        shutil.copyfile(READY_WAV, os.path.join(folder, name + ".wav"))


def test_describe_file_gives_size_time_and_wav_length(tmp_path):
    path = tmp_path / "line.wav"
    shutil.copyfile(READY_WAV, path)
    text = voice_checks.describe_file(str(path))
    assert f"{os.path.getsize(path)} bytes" in text
    assert "changed at " in text
    assert " s, " in text and " Hz" in text and " channel(s)" in text


def test_describe_file_says_missing(tmp_path):
    assert voice_checks.describe_file(str(tmp_path / "nothing.wav")) == "missing"


def test_startup_warns_once_when_the_shipped_voice_files_are_missing(tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger=VOICES)
    mod_path = os.path.join(tmp_path, "Sound", "Voice", "Mantella.esp")
    names = [Skyrim.DIALOGUELINE1_FILENAME, Skyrim.DIALOGUELINE2_FILENAME]
    voice_checks.log_voice_folder(mod_path, str(tmp_path), Skyrim.MANTELLA_VOICE_FOLDER, names, True)
    voice_checks.log_voice_folder(mod_path, str(tmp_path), Skyrim.MANTELLA_VOICE_FOLDER, names, True) # The settings were saved: no second warning
    warnings = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert Skyrim.DIALOGUELINE1_FILENAME + ".wav" in warnings[0].getMessage()
    assert "restart the game" in warnings[0].getMessage()
    assert "install the latest Mantella Remake again" in warnings[0].getMessage()


def test_startup_at_full_lists_the_folder(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=VOICES)
    mod_path = os.path.join(tmp_path, "Sound", "Voice", "Mantella.esp")
    ship_placeholders(voice_folder(tmp_path))
    (tmp_path / "Mantella.esp").write_bytes(b"")
    voice_checks.log_voice_folder(mod_path, str(tmp_path), Skyrim.MANTELLA_VOICE_FOLDER, [Skyrim.DIALOGUELINE1_FILENAME], True)
    assert not [record for record in caplog.records if record.levelno == logging.WARNING]
    text = caplog.text
    assert "Mantella writes NPC lines into" in text
    assert "Mantella.esp in" in text and ": yes" in text
    assert f"{Skyrim.DIALOGUELINE1_FILENAME}.wav: {os.path.getsize(READY_WAV)} bytes" in text
    assert f"{Skyrim.DIALOGUELINE1_FILENAME}.fuz: missing" in text
    assert "Mantella plugins in that Data folder: Mantella.esp" in text


def test_startup_at_short_says_nothing_when_all_is_in_place(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger=VOICES)
    mod_path = os.path.join(tmp_path, "Sound", "Voice", "Mantella.esp")
    ship_placeholders(voice_folder(tmp_path))
    voice_checks.log_voice_folder(mod_path, str(tmp_path), Skyrim.MANTELLA_VOICE_FOLDER, [Skyrim.DIALOGUELINE1_FILENAME], True)
    assert caplog.text == ""


def test_the_game_s_checks_are_logged(caplog):
    caplog.set_level(logging.DEBUG, logger=VOICES)
    voice_checks.log_game_voice_checks({comm_consts.KEY_GAME_VOICE_CHECKS: ["Game script: Line 1 by Balgruuf", "MantellaSubtitles.dll: Line by Balgruuf"]})
    assert "Voice checks from the game:" in caplog.text
    assert "Game script: Line 1 by Balgruuf" in caplog.text
    assert "MantellaSubtitles.dll: Line by Balgruuf" in caplog.text


def test_a_request_without_checks_logs_nothing(caplog):
    caplog.set_level(logging.DEBUG, logger=VOICES)
    voice_checks.log_game_voice_checks({comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION})
    voice_checks.log_game_voice_checks(None)
    assert caplog.text == ""


def test_voice_checks_follow_the_voices_log(caplog):
    caplog.set_level(logging.INFO, logger=VOICES)
    assert not voice_checks.is_voice_checks_on()
    caplog.set_level(logging.DEBUG, logger=VOICES)
    assert voice_checks.is_voice_checks_on()


def make_sentence(tmp_path, character: Character) -> Sentence:
    audio = os.path.join(tmp_path, "line.wav")
    shutil.copyfile(READY_WAV, audio)
    content = SentenceContent(speaker=character, text="Hello there.", sentence_type=SentenceTypeEnum.SPEECH)
    return Sentence(content=content, voice_file=audio, voice_line_duration=1.0, error_message=None)


def test_each_line_written_is_logged_with_before_and_after(tmp_path, caplog, skyrim: Skyrim, default_config: ConfigLoader, example_skyrim_npc_character: Character):
    default_config.save_audio_data_to_character_folder = False
    default_config.fast_response_mode = False
    default_config.mod_path = os.path.join(tmp_path, "Sound", "Voice", "Mantella.esp")
    folder = voice_folder(tmp_path)
    os.makedirs(folder, exist_ok=True)
    placeholder = os.path.join(folder, Skyrim.DIALOGUELINE2_FILENAME + ".wav")
    with open(placeholder, "wb") as f:
        f.write(b"x" * 10) # Not the line: its size tells before from after
    caplog.set_level(logging.DEBUG, logger=VOICES)

    skyrim.prepare_sentence_for_game(make_sentence(tmp_path, example_skyrim_npc_character), None, default_config, 2, False)

    text = caplog.text
    assert f"Voice check: {example_skyrim_npc_character.name}'s line (topic 2) written at" in text
    assert f"over: {placeholder}" in text
    assert "before: 10 bytes" in text
    assert f"after: {os.path.getsize(READY_WAV)} bytes" in text
    assert "lip file: none made for this line" in text
    assert not [record for record in caplog.records if record.levelno == logging.WARNING]


def test_writing_where_no_shipped_file_was_warns_once(tmp_path, caplog, skyrim: Skyrim, default_config: ConfigLoader, example_skyrim_npc_character: Character):
    default_config.save_audio_data_to_character_folder = False
    default_config.fast_response_mode = False
    default_config.mod_path = os.path.join(tmp_path, "Sound", "Voice", "Mantella.esp")
    caplog.set_level(logging.WARNING, logger=VOICES)

    skyrim.prepare_sentence_for_game(make_sentence(tmp_path, example_skyrim_npc_character), None, default_config, 1, False)
    skyrim.prepare_sentence_for_game(make_sentence(tmp_path, example_skyrim_npc_character), None, default_config, 1, False)

    warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING and "before Mantella wrote" in record.getMessage()]
    assert len(warnings) == 1
    assert Skyrim.DIALOGUELINE1_FILENAME + ".wav" in warnings[0]


def test_lines_written_at_short_log_no_checks(tmp_path, caplog, skyrim: Skyrim, default_config: ConfigLoader, example_skyrim_npc_character: Character):
    default_config.save_audio_data_to_character_folder = False
    default_config.fast_response_mode = False
    default_config.mod_path = os.path.join(tmp_path, "Sound", "Voice", "Mantella.esp")
    ship_placeholders(voice_folder(tmp_path))
    caplog.set_level(logging.INFO, logger=VOICES)

    skyrim.prepare_sentence_for_game(make_sentence(tmp_path, example_skyrim_npc_character), None, default_config, 1, False)

    assert "Voice check" not in caplog.text


def test_a_line_with_no_voice_file_is_noted(tmp_path, caplog, skyrim: Skyrim, default_config: ConfigLoader, example_skyrim_npc_character: Character):
    default_config.save_audio_data_to_character_folder = False
    default_config.mod_path = os.path.join(tmp_path, "Sound", "Voice", "Mantella.esp")
    sentence = make_sentence(tmp_path, example_skyrim_npc_character)
    os.remove(sentence.voice_file)
    caplog.set_level(logging.DEBUG, logger=VOICES)

    skyrim.prepare_sentence_for_game(sentence, None, default_config, 1, False)

    assert f"Voice check: {example_skyrim_npc_character.name}'s line (topic 1) has no voice file" in caplog.text
    assert "it plays the file already there" in caplog.text
