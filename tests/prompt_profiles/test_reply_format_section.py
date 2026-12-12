"""Mantella's own shared section {reply_format}: always listed, follows Mantella's text until the player edits it, Default puts it back,
and it can't be renamed or deleted"""
import pytest

from src.config.definitions.prompt_definitions import PromptDefinitions
from src.config.config_value_constraint import ConfigValueConstraintResult
from src.config.prompt_texts import IPromptTexts
from src.prompt_profile_manager import PromptProfileManager

REPLY_FORMAT = "reply_format"
BUILT_IN = PromptDefinitions.built_in_sections()[REPLY_FORMAT]


def manager(tmp_path) -> PromptProfileManager:
    return PromptProfileManager(str(tmp_path / "prompt_profiles.json"))


def test_it_is_listed_with_mantellas_text_and_nothing_is_saved(tmp_path):
    profiles = manager(tmp_path)
    assert REPLY_FORMAT in profiles.get_section_names()
    assert profiles.get_section_text(REPLY_FORMAT) == BUILT_IN
    assert profiles.is_built_in_section(REPLY_FORMAT) and not profiles.is_built_in_section("my_rules")
    assert not (tmp_path / "prompt_profiles.json").exists()


def test_it_expands_in_profiles_and_prompts_tab_text(tmp_path):
    profiles = manager(tmp_path)
    assert profiles.expand_sections("Before\n{reply_format}\nAfter") == f"Before\n{BUILT_IN}\nAfter"
    resolved = profiles.resolve_prompt("skyrim_prompt", "You are {name}.\n{reply_format}")
    assert "### Voice tags" in resolved


def test_the_players_edited_text_wins_and_is_kept(tmp_path):
    profiles = manager(tmp_path)
    ok, msg, _created = profiles.save_section_from_editor(REPLY_FORMAT, REPLY_FORMAT, "Keep it short, {name}.")
    assert ok, msg
    assert "no longer reach you" in msg
    assert manager(tmp_path).get_section_text(REPLY_FORMAT) == "Keep it short, {name}."
    assert manager(tmp_path).expand_sections("{reply_format}") == "Keep it short, {name}."


def test_default_and_saving_mantellas_text_follow_mantellas_updates_again(tmp_path):
    profiles = manager(tmp_path)
    profiles.save_section(REPLY_FORMAT, "Mine.")
    ok, msg = profiles.reset_section(REPLY_FORMAT)
    assert ok, msg
    assert manager(tmp_path).get_section_text(REPLY_FORMAT) == BUILT_IN
    profiles.save_section(REPLY_FORMAT, "Mine again.")
    ok, _msg, _created = profiles.save_section(REPLY_FORMAT, BUILT_IN)
    assert ok
    assert REPLY_FORMAT not in manager(tmp_path)._sections # Not saved: the next update of Mantella's text reaches the player


def test_it_cant_be_renamed_or_deleted(tmp_path):
    profiles = manager(tmp_path)
    ok, msg = profiles.rename_section(REPLY_FORMAT, "my_format")
    assert not ok and "can't be renamed" in msg
    ok, msg = profiles.delete_section(REPLY_FORMAT)
    assert not ok and "can't be deleted" in msg
    assert REPLY_FORMAT in profiles.get_section_names()


def test_its_name_cant_be_taken(tmp_path):
    profiles = manager(tmp_path)
    ok, msg, _created = profiles.save_section_from_editor(None, REPLY_FORMAT, "Other text.")
    assert not ok and "already exists" in msg
    assert profiles.save_section("my_rules", "Be brief.")[0]
    ok, msg = profiles.rename_section("my_rules", REPLY_FORMAT)
    assert not ok and "already exists" in msg


def test_a_copy_under_another_name_is_the_players_own(tmp_path):
    profiles = manager(tmp_path)
    ok, _msg, created = profiles.save_section_from_editor(REPLY_FORMAT, "my_format", BUILT_IN)
    assert ok and created
    assert not profiles.is_built_in_section("my_format")
    assert profiles.delete_section("my_format")[0]


def test_default_is_only_for_mantellas_sections(tmp_path):
    profiles = manager(tmp_path)
    profiles.save_section("my_rules", "Be brief.")
    ok, msg = profiles.reset_section("my_rules")
    assert not ok and "have a default" in msg


def test_a_default_prompt_passes_its_checks_without_the_prompt_profiles():
    for prompt_type in ("skyrim_prompt", "skyrim_radiant_prompt", "skyrim_game_master_npc_prompt"):
        value = getattr(PromptDefinitions, f"get_{prompt_type}_config_value")()
        assert value.does_value_cause_error(value.default_value).is_success, prompt_type


# "With your current settings" in the preview: a prompt reads as the AI gets it in that prompt, whatever the settings make true elsewhere
WITHOUT_PLAYER_TEXT = "{if director or radiant}Without the player.{else}With the player.{end if}"


@pytest.mark.parametrize("prompt_type, current, includes_player", [
    ("skyrim_prompt", {"director", "turn_thoughts"}, True), # Director Mode on: the one-on-one prompt still has the player in it
    ("skyrim_multi_npc_director_prompt", {"turn_thoughts"}, False), # Only ever sent in Director Mode, also previewed with it off
    ("skyrim_radiant_prompt", {"turn_thoughts"}, False), # Always without the player
    ("skyrim_game_master_npc_prompt", {"director", "turn_thoughts"}, False), # Director Mode on: true here
    ("skyrim_game_master_npc_prompt", {"turn_thoughts"}, True),
])
def test_the_current_settings_preview_reads_as_the_ai_gets_it(tmp_path, prompt_type, current, includes_player):
    profiles = manager(tmp_path)
    assert PromptProfileManager.CURRENT_SETTINGS_LABEL in PromptProfileManager.preview_situation_labels(prompt_type)
    preview = profiles.preview_text(prompt_type, WITHOUT_PLAYER_TEXT, PromptProfileManager.CURRENT_SETTINGS_LABEL, current=frozenset(current))
    assert preview.strip() == ("With the player." if includes_player else "Without the player.")


@pytest.mark.parametrize("prompt_type", PromptDefinitions.REPLY_FORMAT_PROMPTS)
def test_the_thought_line_never_names_the_player(tmp_path, prompt_type):
    """NPCs think about the people involved in what just happened, not always about the player: naming the player made NPCs in a
    Nearby Event they had no part in turn to the player"""
    profiles = manager(tmp_path)
    text = getattr(PromptDefinitions, f"get_{prompt_type}_config_value")().default_value
    preview = profiles.preview_text(prompt_type, text, PromptProfileManager.CURRENT_SETTINGS_LABEL, current=frozenset({"turn_thoughts"}))
    thought_line = next(line for line in preview.splitlines() if line.startswith("<<thought Full Name>>"))
    assert thought_line.endswith("about the people involved.")


class PromptsTab(IPromptTexts):
    """The deprecated Prompts tab: Mantella's text, except for the prompts given"""

    def __init__(self, saved: dict[str, str] | None = None):
        self.__saved = saved or {}

    def saved_text(self, prompt_type: str) -> str:
        return self.__saved.get(prompt_type, self.built_in_text(prompt_type))

    def built_in_text(self, prompt_type: str) -> str:
        return getattr(PromptDefinitions, f"get_{prompt_type}_config_value")().default_value

    def save_text(self, prompt_type: str, text: str) -> ConfigValueConstraintResult:
        self.__saved[prompt_type] = text
        return ConfigValueConstraintResult()


def test_turning_on_voice_tags_names_the_prompts_in_use_without_them(tmp_path):
    """The reminder shown when Audio tags or Directions is turned on (settings_ui_constructor.py)"""
    profiles = PromptProfileManager(str(tmp_path / "prompt_profiles.json"), PromptsTab({"skyrim_prompt": "You are {name}."}))
    assert profiles.prompts_without_voice_tags() == ["Skyrim Prompt"]
    profiles.save_profile("skyrim_prompt", "Mine", "You are {name}.\n{reply_format}")
    assert profiles.set_active("skyrim_prompt", "Mine")[0]
    assert profiles.prompts_without_voice_tags() == []
    profiles.save_section(REPLY_FORMAT, "Keep it short.") # The player's own reply_format, without the voice tags part: every prompt lacks it
    assert len(profiles.prompts_without_voice_tags()) == len(PromptDefinitions.REPLY_FORMAT_PROMPTS)


def test_the_voice_tag_switches_point_to_reply_format():
    from src.config.definitions.tts_definitions import TTSDefinitions
    from src.config.mantella_config_value_definitions_new import MantellaConfigValueDefinitionsNew
    values = MantellaConfigValueDefinitionsNew.get_config_values(True, [], lambda *args: None)
    switches = [values.get_config_value_definition(identifier) for identifier in sorted(TTSDefinitions.VOICE_TAG_SWITCHES)]
    assert {"inworld_audio_tags", "inworld_directions", "iodine_directions"} <= TTSDefinitions.VOICE_TAG_SWITCHES
    assert all("{reply_format}" in switch.description for switch in switches)
