"""How much of the AI model's room each part of a conversation may take: the four settings on the Large Language Model tab, and the
values that don't work together being corrected. In a config.ini of the test's own (never the player's)"""
from pathlib import Path
from unittest.mock import MagicMock

from src.config.config_loader import ConfigLoader
from src.config.conversation_room import ConversationRoom, fit_conversation_room
from src.config.definitions.game_definitions import GameEnum
from src.conversation.context import context as Context


def load(folder: Path) -> ConfigLoader:
    return ConfigLoader(mygame_folder_path=str(folder), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(folder / "prompt_profiles.json"))


def test_a_new_install_keeps_the_old_shares(tmp_path: Path):
    assert load(tmp_path).conversation_room == ConversationRoom(0.45, 0.9, 0.1, 0.3)


def test_the_players_values_are_used(tmp_path: Path):
    (tmp_path / "config.ini").write_text("[LanguageModel]\nbios_and_memories_room = 30\nsummarize_conversation_at = 60\n"
                                         "lines_kept_after_summarizing = 5\nshorten_memories_at = 20\n", encoding="utf-8")
    assert load(tmp_path).conversation_room == ConversationRoom(0.3, 0.6, 0.05, 0.2)


def test_values_that_work_together_are_not_changed():
    room, corrections = fit_conversation_room(45, 90, 10, 30)
    assert room == ConversationRoom(0.45, 0.9, 0.1, 0.3) and corrections == []


def test_bios_and_memories_give_way_so_a_summarized_conversation_has_room_to_go_on():
    # 40 + 10 would leave no room under 60: the conversation would be summarized again after every reply
    room, corrections = fit_conversation_room(40, 60, 10, 30)
    assert room == ConversationRoom(0.35, 0.6, 0.1, 0.3)
    assert len(corrections) == 1 and "Using 35% and 10% instead" in corrections[0]


def test_fewer_lines_are_kept_when_bios_and_memories_cant_give_more():
    room, corrections = fit_conversation_room(70, 50, 30, 10)
    assert room == ConversationRoom(0.2, 0.5, 0.15, 0.1)
    assert len(corrections) == 1


def test_the_lowest_summarize_the_conversation_at_still_fits():
    room, corrections = fit_conversation_room(45, 40, 10, 30)
    assert room == ConversationRoom(0.2, 0.4, 0.05, 0.2)
    assert len(corrections) == 2 # Bios and memories and Lines kept, then Shorten memories under the new Bios and memories


def test_memories_are_shortened_before_they_outgrow_bios_and_memories():
    room, corrections = fit_conversation_room(30, 90, 10, 50)
    assert room == ConversationRoom(0.3, 0.9, 0.1, 0.3)
    assert len(corrections) == 1 and "'Shorten memories at' (50%)" in corrections[0]


def test_after_every_correction_a_summarized_conversation_has_room_to_go_on():
    for bios in range(20, 71, 5):
        for summarize_at in range(40, 96, 5):
            for kept in range(2, 31, 4):
                for shorten in range(10, 71, 10):
                    room, _ = fit_conversation_room(bios, summarize_at, kept, shorten)
                    assert room.bios_and_memories + room.lines_kept <= room.summarize_at - 0.15 + 1e-9
                    assert room.shorten_memories <= room.bios_and_memories


def test_the_start_of_a_conversation_may_take_the_players_bios_and_memories_share(default_config, english_language_info):
    default_config.conversation_room = ConversationRoom(0.3, 0.9, 0.1, 0.3)
    client = MagicMock()
    client.token_limit = 1000
    client.get_count_tokens.return_value = 10
    client.is_too_long.return_value = False
    Context("1", default_config, client, MagicMock(), english_language_info).generate_system_message("Hello", [])
    assert {call.args[1] for call in client.is_too_long.call_args_list} == {0.3}
