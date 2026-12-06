"""Custom Token Count: 64000 when the player hasn't set one. Someone updating has their counts still at the old default of 4096 raised once,
in a config.ini of the test's own (never the player's)"""
from pathlib import Path

from src.config.config_loader import ConfigLoader, TOKEN_COUNT_SETTINGS
from src.config.definitions.game_definitions import GameEnum


def load(folder: Path) -> ConfigLoader:
    return ConfigLoader(mygame_folder_path=str(folder), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(folder / "prompt_profiles.json"))


def test_a_new_install_gets_64000_everywhere(tmp_path: Path):
    config = load(tmp_path)
    for identifier in TOKEN_COUNT_SETTINGS:
        assert config.definitions.get_config_value_definition(identifier).value == 64000, identifier
    assert config.custom_token_count == 64000


def test_counts_at_the_old_default_are_raised_once_and_the_players_own_are_kept(tmp_path: Path):
    (tmp_path / "config.ini").write_text("[LanguageModel]\ncustom_token_count = 4096\nsummary_custom_token_count = 32000\n"
                                         "game_master_custom_token_count = 4096\n", encoding="utf-8")
    config = load(tmp_path)
    assert config.custom_token_count == 64000
    assert config.game_master_custom_token_count == 64000
    assert config.summary_custom_token_count == 32000 # set by the player
    written = (tmp_path / "config.ini").read_text(encoding="utf-8")
    assert "custom_token_count = 64000" in written and "token_counts_raised = True" in written

    # Later the player sets 4096 again on purpose: it stays
    (tmp_path / "config.ini").write_text(written.replace("\ncustom_token_count = 64000", "\ncustom_token_count = 4096"), encoding="utf-8")
    assert load(tmp_path).custom_token_count == 4096
