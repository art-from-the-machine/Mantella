import os
from types import SimpleNamespace

import pytest

from src.config.definitions.game_definitions import started_inside_game_folder
from src.config.definitions.other_definitions import OtherDefinitions
from src.setup import WRONG_START_MESSAGE, settings_problem_message, wrong_start_message


def make_folders(root, *parts, esp: bool = True) -> str:
    """Makes <root>/<parts...>/Plugins/MantellaSoftware, with the mod's Sound/Voice/Mantella.esp in the Data folder when esp, and returns
    the exe folder. Mantella.esp there is a folder, as the mod has it: the NPCs' lines go in it"""
    data = os.path.join(root, *parts)
    exe_folder = os.path.join(data, "SKSE", "Plugins", "MantellaSoftware")
    os.makedirs(exe_folder)
    if esp:
        os.makedirs(os.path.join(data, "Sound", "Voice", "Mantella.esp", "MantellaVoice00"))
    return exe_folder


def test_inside_a_game_folder(tmp_path):
    # where the game starts it, and where Mod Organizer 2 shows it to a program it starts (a lower-case data folder too)
    assert started_inside_game_folder(make_folders(str(tmp_path), "Skyrim Special Edition", "data"))


def test_not_without_the_mod(tmp_path):
    assert not started_inside_game_folder(make_folders(str(tmp_path), "Skyrim Special Edition", "Data", esp=False))


def test_not_in_a_mod_managers_own_folder(tmp_path):
    # Mod Organizer 2's real mod folder: the mod is there, but no game folder is above it, so the game can't be worked out
    assert not started_inside_game_folder(make_folders(str(tmp_path), "mods", "Mantella"))


def test_not_somewhere_else(tmp_path):
    assert not started_inside_game_folder(str(tmp_path))


@pytest.mark.parametrize("script_extender, is_shown", [("SKSE", False), ("F4SE", True)])
def test_the_character_folder_setting_shows_only_for_fallout_4(monkeypatch, script_extender, is_shown):
    # Skyrim ignores it, and turning it on used to silence every NPC
    exe_folder = os.path.join("C:\\", "Games", "Some Game", "Data", script_extender, "Plugins", "MantellaSoftware")
    monkeypatch.setattr("src.utils.resolve_path", lambda: exe_folder)
    assert OtherDefinitions.get_save_audio_data_to_character_folder_config_value().is_hidden != is_shown


def fake_config(violations: dict[str, list[str]]):
    names = {"skyrimvr_mod_folder": "Skyrim VR: Path to Mantella Spell Mod", "xvasynth_folder": "xVASynth Folder"}

    def definition(identifier):
        return SimpleNamespace(name=names[identifier])

    definitions = SimpleNamespace(constraint_violations=violations, get_config_value_definition=definition)
    return SimpleNamespace(definitions=definitions, port=4999)


@pytest.mark.parametrize("identifier, says_game_tab", [("skyrimvr_mod_folder", True), ("xvasynth_folder", False)])
def test_problem_message_names_the_setting(identifier, says_game_tab):
    message = settings_problem_message(fake_config({identifier: ["\nThere's no Sound\\Voice\\Mantella.esp in C:\\Mods\n  More help: here"]}))
    assert "Mantella can't start until these settings are fixed:" in message
    name = "Skyrim VR: Path to Mantella Spell Mod" if says_game_tab else "xVASynth Folder"
    assert f"- {name}: There's no Sound\\Voice\\Mantella.esp in C:\\Mods\n    More help: here" in message
    assert ("Game tab: http://localhost:4999/ui" in message) == says_game_tab


def test_exe_started_by_the_game_runs(tmp_path):
    assert wrong_start_message(True, ["Mantella.exe", "--integrated"], str(tmp_path)) is None


def test_exe_inside_a_game_folder_runs(tmp_path):
    # e.g. started from Mod Organizer 2, which shows it inside the game's Data folder
    assert wrong_start_message(True, ["Mantella.exe"], make_folders(str(tmp_path), "Skyrim Special Edition", "Data")) is None


def test_exe_double_clicked_in_a_mod_folder_stops(tmp_path):
    # the player's report: started from Mod Organizer 2's own mod folder, it wrote NPCs' lines into the original Mantella's folder
    message = wrong_start_message(True, ["Mantella.exe"], make_folders(str(tmp_path), "mods", "Mantella Remake - Program"))
    assert message == WRONG_START_MESSAGE
    assert "Restart Mantella.exe" in message


def test_source_code_runs_anywhere(tmp_path):
    assert wrong_start_message(False, ["main.py"], str(tmp_path)) is None
