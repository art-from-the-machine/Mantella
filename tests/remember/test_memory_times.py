"""When memories happened in the game: the day stamp is always saved with a summary, and Enable In-Game Date in Memory,
Include Day Count and Date on Latest Memory Only decide what is sent"""
import os
from types import SimpleNamespace
from unittest.mock import MagicMock

from src import utils
from src.characters_manager import Characters
from src.conversation.npc_event import event_prompt_values
from src.llm.message_thread import message_thread
from src.llm.messages import UserMessage, join_message
from src.remember.summaries import Summaries, parse_summary_blocks, shape_day_stamps


def _switches(show=True, count_days=True, latest_only=False):
    return SimpleNamespace(memory_times=show, memory_times_count_days=count_days, memory_times_latest_only=latest_only)


class TestFormatDayStamp:
    def test_night(self):
        assert utils.format_day_stamp(256, 22) == "[Day 256, 10 at night]"

    def test_morning(self):
        assert utils.format_day_stamp(3, 9) == "[Day 3, 9 in the morning]"

    def test_first_day_is_day_one(self):
        assert utils.format_day_stamp(0, 8) == "[Day 1, 8 in the morning]"


class TestDaySuffix:
    def test_on(self):
        assert utils.day_suffix(_switches(), 260) == " on Day 260"

    def test_off(self):
        assert utils.day_suffix(_switches(show=False), 260) == ""

    def test_without_day_count(self):
        assert utils.day_suffix(_switches(count_days=False), 260) == ""

    def test_no_day_sent(self):
        assert utils.day_suffix(_switches(), None) == ""

    def test_not_set_up(self):
        assert utils.day_suffix(MagicMock(), 260) == ""

    def test_event_prompts_get_it(self):
        config = SimpleNamespace(npc_event_max_participants=3, **vars(_switches()))
        assert event_prompt_values(config, "Dragonborn", ["Hulda"], "Whiterun", 22, "", "", 260)["time_group"] == "at night on Day 260"
        assert event_prompt_values(config, "Dragonborn", ["Hulda"], "Whiterun", 22, "", "")["time_group"] == "at night"


FILE = ("- An old memory.\n\n"
        "ts=100\n[Day 3, 9 in the morning]\n- Met Lydia.\n\n"
        "ts=200\n- Saved before the days were.\n\n"
        "ts=300\n[Day 7, 10 at night]\n- Fought a dragon.\n\n")


class TestShapeDayStamps:
    def _shaped(self, **switches):
        legacy, timestamped = shape_day_stamps(*parse_summary_blocks(FILE), **switches)
        return legacy, dict(timestamped)

    def test_shown(self):
        legacy, timestamped = self._shaped(show=True)
        assert legacy == ["- An old memory."]
        assert timestamped == {100: "[Day 3, 9 in the morning]\n- Met Lydia.", 200: "- Saved before the days were.",
                               300: "[Day 7, 10 at night]\n- Fought a dragon."}

    def test_off_removes_them(self):
        _, timestamped = self._shaped(show=False)
        assert timestamped == {100: "- Met Lydia.", 200: "- Saved before the days were.", 300: "- Fought a dragon."}

    def test_without_day_count(self):
        _, timestamped = self._shaped(show=True, count_days=False)
        assert timestamped[100] == "[9 in the morning]\n- Met Lydia."
        assert timestamped[300] == "[10 at night]\n- Fought a dragon."

    def test_latest_memory_only(self):
        _, timestamped = self._shaped(show=True, latest_only=True)
        assert timestamped[100] == "- Met Lydia."
        assert timestamped[300] == "[Day 7, 10 at night]\n- Fought a dragon."

    def test_latest_memory_only_without_day_count(self):
        _, timestamped = self._shaped(show=True, count_days=False, latest_only=True)
        assert timestamped[100] == "- Met Lydia."
        assert timestamped[300] == "[10 at night]\n- Fought a dragon."

    def test_text_like_a_stamp_inside_a_line_is_kept(self):
        _, timestamped = shape_day_stamps([], [(1, "- She said [Day 3, 9 in the morning] was the day.")], show=False)
        assert timestamped == [(1, "- She said [Day 3, 9 in the morning] was the day.")]



def _summary_path(skyrim, npc, world_id):
    return os.path.join(skyrim.conversation_folder_path, world_id, f"{npc.name} - {npc.ref_id}", f"{npc.name}_summary_1.txt")


def _rememberer(skyrim, default_config, llm_client, language, monkeypatch, responses):
    monkeypatch.setattr("src.remember.summaries.time.sleep", lambda *_args, **_kwargs: None)
    mock_client = MagicMock()
    mock_client.request_call.side_effect = responses
    mock_client.token_limit = 4096
    mock_client.get_count_tokens.return_value = 1
    mock_client.is_too_long.return_value = False
    return mock_client, Summaries(skyrim, default_config, llm_client, language, summary_client=mock_client)


def _thread(config, npc):
    thread = message_thread(config, None)
    thread.add_message(join_message(npc, config))
    for i in range(5):
        thread.add_message(UserMessage(config, f"Player line number {i} with extra words."))
    return thread


def test_day_stamp_is_saved_with_the_switches_off(skyrim, default_config, llm_client, english_language_info, example_skyrim_npc_character, monkeypatch):
    default_config.memory_times = False
    npc = example_skyrim_npc_character
    _, rememberer = _rememberer(skyrim, default_config, llm_client, english_language_info["language"], monkeypatch, ["Talked about the war."])
    characters = Characters()
    characters.add_or_update_character(npc)
    rememberer.save_conversation_state(_thread(default_config, npc), characters, "memory-times-save", save_timestamp=1234,
                                       save_thoughts=False, save_reflections=False, day_stamp="[Day 256, 10 at night]")
    with open(_summary_path(skyrim, npc, "memory-times-save"), encoding="utf-8") as f:
        assert f.read() == "ts=1234\n[Day 256, 10 at night]\n- Talked about the war.\n\n"
    assert "[Day 256" not in rememberer.get_character_summary(npc, "memory-times-save")


def test_no_day_stamp_without_a_day(skyrim, default_config, llm_client, english_language_info, example_skyrim_npc_character, monkeypatch):
    npc = example_skyrim_npc_character
    _, rememberer = _rememberer(skyrim, default_config, llm_client, english_language_info["language"], monkeypatch, ["Talked about the war."])
    characters = Characters()
    characters.add_or_update_character(npc)
    rememberer.save_conversation_state(_thread(default_config, npc), characters, "memory-times-none", save_timestamp=1234,
                                       save_thoughts=False, save_reflections=False)
    with open(_summary_path(skyrim, npc, "memory-times-none"), encoding="utf-8") as f:
        assert f.read() == "ts=1234\n- Talked about the war.\n\n"


def test_shortening_memories_keeps_the_dates_with_the_switches_off(skyrim, default_config, llm_client, english_language_info,
                                                                  example_skyrim_npc_character, monkeypatch):
    """Shortening is saving: the AI that shortens the memories sees their dates, so it can keep them"""
    default_config.memory_times = False
    npc = example_skyrim_npc_character
    world_id = "memory-times-shorten"
    os.makedirs(os.path.dirname(_summary_path(skyrim, npc, world_id)), exist_ok=True)
    with open(_summary_path(skyrim, npc, world_id), "w", encoding="utf-8") as f:
        f.write(FILE)
    mock_client, rememberer = _rememberer(skyrim, default_config, llm_client, english_language_info["language"], monkeypatch,
                                          ["Talked about the war.", "Shortened."])
    mock_client.get_count_tokens.return_value = 10 ** 9 # Always too long: the memories are shortened
    characters = Characters()
    characters.add_or_update_character(npc)
    rememberer.save_conversation_state(_thread(default_config, npc), characters, world_id, save_timestamp=1234,
                                       save_thoughts=False, save_reflections=False, day_stamp="[Day 256, 10 at night]")
    summary_prompt, shorten_prompt = ("\n".join(str(m["content"]) for m in call[0][0].get_openai_messages())
                                      for call in mock_client.request_call.call_args_list)
    assert "[Day 3, 9 in the morning]" not in summary_prompt # Writing the summary follows the switches
    assert "[Day 3, 9 in the morning]" in shorten_prompt and "[Day 256, 10 at night]" in shorten_prompt
    assert "ts=" not in shorten_prompt


def test_memory_sent_follows_the_switches(skyrim, default_config, llm_client, english_language_info, example_skyrim_npc_character, monkeypatch):
    npc = example_skyrim_npc_character
    world_id = "memory-times-read"
    os.makedirs(os.path.dirname(_summary_path(skyrim, npc, world_id)), exist_ok=True)
    with open(_summary_path(skyrim, npc, world_id), "w", encoding="utf-8") as f:
        f.write(FILE)
    _, rememberer = _rememberer(skyrim, default_config, llm_client, english_language_info["language"], monkeypatch, [])

    default_config.memory_times = True
    default_config.memory_times_count_days = True
    default_config.memory_times_latest_only = False
    shown = rememberer.get_character_summary(npc, world_id)
    assert "[Day 3, 9 in the morning]\n- Met Lydia." in shown and "[Day 7, 10 at night]\n- Fought a dragon." in shown

    default_config.memory_times_count_days = False
    default_config.memory_times_latest_only = True
    shown = rememberer.get_character_summary(npc, world_id)
    assert "[9 in the morning]" not in shown and "[10 at night]\n- Fought a dragon." in shown

    default_config.memory_times = False
    shown = rememberer.get_character_summary(npc, world_id)
    assert "[" not in shown and "- Met Lydia." in shown
