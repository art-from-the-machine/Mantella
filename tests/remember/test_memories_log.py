"""The Memories log topic: at Prompt and replies (its default), each summary, private thought and personal reflection
shows the prompt sent to the LLM and the text that came back, as they did before the Log part replaced Debug Mode"""
import logging
from unittest.mock import MagicMock

import pytest

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_prompt_logger, get_topic_logger
from src.remember.inner_monologue import InnerMonologue
from src.remember.personal_reflection import PersonalReflection
from src.remember.summaries import Summaries


class _Lines(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[tuple[str, str]] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append((record.name, record.getMessage()))


@pytest.fixture
def prompt_lines():
    """The lines written to the Memories prompt logger, with it shown as at Prompt and replies"""
    logger = get_prompt_logger(LogTopic.MEMORIES)
    level = logger.level
    handler = _Lines()
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    yield handler.lines
    logger.removeHandler(handler)
    logger.setLevel(level)


@pytest.fixture
def summary_client(monkeypatch):
    for module in ("summaries", "inner_monologue", "personal_reflection"):
        monkeypatch.setattr(f"src.remember.{module}.time.sleep", lambda *_args, **_kwargs: None)
    client = MagicMock()
    client.request_call.return_value = "  The user asked Lydia about the Jarl.  "
    return client


def _messages(lines: list[tuple[str, str]]) -> list[str]:
    prompt_logger = get_prompt_logger(LogTopic.MEMORIES).name
    assert all(name == prompt_logger for name, _ in lines)
    return [message for _, message in lines]


def test_memories_show_the_prompt_by_default():
    from src.logs.log_detail import LogDetail
    assert LogTopic.MEMORIES.default == LogDetail.WITH_PROMPT
    assert LogDetail.WITH_PROMPT in LogTopic.MEMORIES.details


def test_summary_shows_its_prompt_and_the_summary(skyrim, default_config, llm_client, english_language_info, summary_client, prompt_lines):
    summaries = Summaries(skyrim, default_config, llm_client, english_language_info["language"], summary_client=summary_client)
    summaries.summarize_conversation("Player: Who rules here?\nLydia: Jarl Balgruuf.", "Summarize this conversation.")
    assert _messages(prompt_lines) == ["Summary prompt sent to LLM: Summarize this conversation.",
                                       "Conversation summary: The player asked Lydia about the Jarl."]


def test_shortening_memories_says_so(skyrim, default_config, llm_client, english_language_info, summary_client, prompt_lines):
    summaries = Summaries(skyrim, default_config, llm_client, english_language_info["language"], summary_client=summary_client)
    summaries.summarize_conversation("Many old summaries.", "Shorten these memories.", "Shortening memories", "Shortened memories")
    assert _messages(prompt_lines) == ["Shortening memories prompt sent to LLM: Shorten these memories.",
                                       "Shortened memories: The player asked Lydia about the Jarl."]


def test_private_thought_shows_its_prompt_and_the_thought(skyrim, default_config, llm_client, english_language_info, summary_client, prompt_lines):
    inner = InnerMonologue(skyrim, default_config, llm_client, english_language_info["language"], summary_client)
    inner._InnerMonologue__request_thought("Player: Who rules here?\nLydia: Jarl Balgruuf.", "Write Lydia's private thought.")
    assert _messages(prompt_lines) == ["Private thought prompt sent to LLM: Write Lydia's private thought.",
                                       "Private thought: The user asked Lydia about the Jarl."]


def test_personal_reflection_shows_its_prompt_and_the_reflection(skyrim, default_config, llm_client, english_language_info, summary_client,
                                                                 prompt_lines):
    reflection = PersonalReflection(skyrim, default_config, llm_client, english_language_info["language"], summary_client)
    reflection._PersonalReflection__request_reflection("Write Lydia's personal reflection.")
    assert _messages(prompt_lines) == ["Personal reflection prompt sent to LLM: Write Lydia's personal reflection.",
                                       "Personal reflection: The user asked Lydia about the Jarl."]


def test_the_lines_stay_hidden_at_short(skyrim, default_config, llm_client, english_language_info, summary_client):
    """At Short the prompt logger only lets warnings through, and the topic logger gets no copy of the text"""
    prompt_logger = get_prompt_logger(LogTopic.MEMORIES)
    topic_logger = get_topic_logger(LogTopic.MEMORIES)
    levels = (prompt_logger.level, topic_logger.level)
    seen = _Lines()
    prompt_logger.setLevel(logging.WARNING)
    topic_logger.setLevel(logging.INFO)
    topic_logger.addHandler(seen)
    try:
        summaries = Summaries(skyrim, default_config, llm_client, english_language_info["language"], summary_client=summary_client)
        summaries.summarize_conversation("Player: Who rules here?\nLydia: Jarl Balgruuf.", "Summarize this conversation.")
    finally:
        topic_logger.removeHandler(seen)
        prompt_logger.setLevel(levels[0])
        topic_logger.setLevel(levels[1])
    assert [message for _, message in seen.lines] == ["Conversation summary saved"]
