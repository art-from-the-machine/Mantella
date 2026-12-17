"""Proofread What You Said (src/proofread.py): what the proofreader sends, when the player's words are kept, building the prompt ahead,
and the background job a spoken line's echo takes. The model is made up: no AI is called"""
import logging
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from src.character_manager import Character
from src.config.config_loader import ConfigLoader
from src.conversation.context import context as Context
from src.games.equipment import Equipment
from src.llm.message_thread import message_thread
from src.llm.messages import UserMessage, join_message
from src.proofread import (NOTHING_SAID_YET, LlmLineProofreader, NoLineProofreader, ProofreadSituation, clean_answer, is_too_different,
                           recent_lines)


def character(name: str, ref_id: str, is_player: bool = False) -> Character:
    return Character(base_id=ref_id, ref_id=ref_id, name=name, gender=1, race="Nord", is_player_character=is_player,
                     bio=f"{name} is a person of Whiterun.", is_in_combat=False, is_enemy=False, relationship_rank=0,
                     is_generic_npc=False, ingame_voice_model="FemaleEvenToned", tts_voice_model="FemaleEvenToned",
                     csv_in_game_voice_model="FemaleEvenToned", advanced_voice_model="FemaleEvenToned", voice_accent="en",
                     equipment=Equipment({}), custom_character_values={})


PLAYER = character("Dragonborn", "000014", is_player=True)
LYDIA = character("Lydia", "000200")


class FakeClient:
    """Stands in for the Proofreading model: answers with its replies in order, and remembers every request"""
    model_name = "fake-model"
    token_limit = 100_000

    def __init__(self, *replies: str | None, delay: float = 0, error: Exception | None = None):
        self.replies = list(replies)
        self.delay = delay
        self.error = error
        self.requests: list[list[dict]] = []
        self.warmed = threading.Event()

    def request_call(self, messages: message_thread, topic_log=None) -> str | None:
        self.requests.append(messages.get_openai_messages())
        if self.delay:
            time.sleep(self.delay)
        if self.error:
            raise self.error
        return self.replies.pop(0) if self.replies else None

    def warm_up(self):
        self.warmed.set()

    def seconds_since_used(self) -> float:
        return 1000.0

    def get_count_tokens(self, text) -> int:
        return len(str(text)) // 4

    def is_too_long(self, messages, token_limit_percent) -> bool:
        return False


@pytest.fixture
def config(default_config: ConfigLoader) -> ConfigLoader:
    default_config.proofread = True
    default_config.proofread_lines = 6
    default_config.proofread_timeout = 10
    default_config.multi_conversation_director_mode = False
    return default_config


@pytest.fixture
def context(config: ConfigLoader, llm_client, default_rememberer, english_language_info) -> Context:
    result = Context("1", config, llm_client, default_rememberer, english_language_info)
    result._context__lorebook_manager = SimpleNamespace(render_lorebook_entries=lambda texts: "")
    result.location = "Whiterun"
    result.npcs_in_conversation.add_or_update_character(PLAYER)
    result.npcs_in_conversation.add_or_update_character(LYDIA)
    return result


def thread_with(config: ConfigLoader, *player_lines: str) -> message_thread:
    thread = message_thread(config, None)
    for line in player_lines:
        thread.add_message(UserMessage(config, line, PLAYER.name, False))
    return thread


def situation(context: Context, messages: message_thread, director: bool = False) -> ProofreadSituation:
    return ProofreadSituation(context, messages, director)


def system_prompt(client: FakeClient, request: int = -1) -> str:
    return client.requests[request][0]["content"]


def sent_line(client: FakeClient, request: int = -1) -> str:
    return client.requests[request][-1]["content"]


# What is sent and what comes back

def test_the_fixed_line_comes_back_and_only_the_players_words_follow_the_prompt(config, context):
    client = FakeClient("Lydia, wait for me. We're going to Whiterun.")
    proofreader = LlmLineProofreader(client, config)

    fixed = proofreader.proofread("lydias weight for me. we're going to white run", True, situation(context, thread_with(config)))

    assert fixed == "Lydia, wait for me. We're going to Whiterun."
    assert len(client.requests[0]) == 2 # The prompt, then the player's words in their own message
    assert sent_line(client) == "lydias weight for me. we're going to white run"
    assert "The player is Dragonborn. They are talking with Lydia in Whiterun." in system_prompt(client)


def test_spoken_and_typed_lines_get_their_own_wording(config, context):
    client = FakeClient("Hello.", "Hello.")
    proofreader = LlmLineProofreader(client, config)
    proofreader.proofread("helo", True, situation(context, thread_with(config)))
    proofreader.proofread("helo", False, situation(context, thread_with(config)))

    spoken, typed = system_prompt(client, 0), system_prompt(client, 1)
    assert "speech-to-text" in spoken and "filler sounds" in spoken and "typos and misspelled" not in spoken
    assert "They typed it" in typed and "typos and misspelled" in typed and "speech-to-text" not in typed
    assert "{" not in spoken and "{" not in typed


def test_director_mode_instructions_are_proofread_as_instructions(config, context):
    client = FakeClient("Lydia draws her sword.")
    proofreader = LlmLineProofreader(client, config)

    fixed = proofreader.proofread("lydia drawz her sword", False, situation(context, thread_with(config), director=True))

    assert fixed == "Lydia draws her sword."
    assert "Keep it an instruction." in system_prompt(client)
    assert "directing a scene with Lydia" in system_prompt(client)


def test_quotes_and_labels_around_the_answer_are_taken_off():
    assert clean_answer('"Lydia, wait."') == "Lydia, wait."
    assert clean_answer("Fixed: Lydia, wait.") == "Lydia, wait."
    assert clean_answer('Proofread text: "Lydia, wait."') == "Lydia, wait."
    assert clean_answer("“Lydia, wait.”") == "Lydia, wait."
    assert clean_answer("  Lydia, wait.  ") == "Lydia, wait."


# The player's words are kept

@pytest.mark.parametrize("reply", [None, "", '""'])
def test_no_answer_keeps_the_players_words(config, context, reply):
    proofreader = LlmLineProofreader(FakeClient(reply), config)
    assert proofreader.proofread("lydias wait", True, situation(context, thread_with(config))) == "lydias wait"


def test_a_failed_request_keeps_the_players_words(config, context):
    proofreader = LlmLineProofreader(FakeClient(error=RuntimeError("service down")), config)
    assert proofreader.proofread("lydias wait", True, situation(context, thread_with(config))) == "lydias wait"


def test_a_slow_answer_is_given_up_on(config, context):
    config.proofread_timeout = 0.2
    proofreader = LlmLineProofreader(FakeClient("Lydia, wait.", delay=2), config)
    started = time.time()

    assert proofreader.proofread("lydias wait", True, situation(context, thread_with(config))) == "lydias wait"
    assert time.time() - started < 1.5


@pytest.mark.parametrize("answer", [
    "Of course, my Thane. I will wait right here for you until you return from your journey.", # it answered
    "I am sworn to carry your burdens.", # nothing alike
])
def test_an_answer_too_different_keeps_the_players_words(config, context, answer):
    proofreader = LlmLineProofreader(FakeClient(answer), config)
    assert proofreader.proofread("lydias wait for me", True, situation(context, thread_with(config))) == "lydias wait for me"


def test_small_fixes_are_not_too_different():
    assert not is_too_different("lydias weight for me", "Lydia, wait for me.")
    assert not is_too_different("um uh I- I want the uh sword", "I want the sword.")
    assert not is_too_different("go to white run", "Go to Whiterun.")
    assert is_too_different("hi", "Hello there, how are you doing today, friend?")


def test_a_broken_prompt_keeps_the_players_words(config, context):
    config.proofread_prompt = "Proofread this. {if spoken}No end tag."
    client = FakeClient("Lydia, wait.")
    proofreader = LlmLineProofreader(client, config)

    assert proofreader.proofread("lydias wait", True, situation(context, thread_with(config))) == "lydias wait"
    assert client.requests == []


def test_off_sends_nothing(context, config):
    assert NoLineProofreader().proofread("lydias wait", True, situation(context, thread_with(config))) == "lydias wait"


# {recent_lines}

def test_recent_lines_before_anything_was_said(config):
    assert recent_lines(thread_with(config), config) == NOTHING_SAID_YET


def test_recent_lines_count_only_lines_where_someone_speaks(config):
    config.proofread_lines = 2
    thread = thread_with(config, "First.", "Second.")
    thread.add_message(join_message(LYDIA, config)) # Doesn't count
    thread.add_message(UserMessage(config, "Third.", PLAYER.name, False))

    lines = recent_lines(thread, config).split("\n")

    assert lines[-1].endswith("Third.") and "has joined the conversation" in lines[-2] and lines[-3].endswith("Second.")
    assert not any(line.endswith("First.") for line in lines)


def test_the_prompt_has_the_recent_lines(config, context):
    client = FakeClient("Fine.")
    LlmLineProofreader(client, config).proofread("fine", False, situation(context, thread_with(config, "Where is Belethor's shop?")))
    assert "Where is Belethor's shop?" in system_prompt(client)


# The prompt is built ahead, and only what it uses

def test_the_prepared_prompt_is_used_while_nothing_changed(config, context):
    client = FakeClient("One.", "Two.")
    proofreader = LlmLineProofreader(client, config)
    messages = thread_with(config, "Hello.")
    with patch("src.proofread.recent_lines", wraps=recent_lines) as built:
        proofreader.prepare(True, situation(context, messages))
        for _ in range(50):
            if built.call_count:
                break
            time.sleep(0.02)
        proofreader.proofread("one", True, situation(context, messages))
        assert built.call_count == 1 # Built once, ahead of the line

        messages.add_message(UserMessage(config, "Another line.", PLAYER.name, False))
        proofreader.proofread("two", True, situation(context, messages))
        assert built.call_count == 2 # The lines changed

    assert client.warmed.wait(1) # Idle for long: the connection is opened again as the turn starts


def test_the_prompt_is_built_again_when_the_place_changes(config, context):
    client = FakeClient("One.", "Two.")
    proofreader = LlmLineProofreader(client, config)
    messages = thread_with(config)
    proofreader.proofread("one", True, situation(context, messages))
    context.location = "Riverwood"
    proofreader.proofread("two", True, situation(context, messages))
    assert "in Riverwood" in system_prompt(client)


def test_the_default_prompt_reads_no_memories(config, context):
    client = FakeClient("Fine.")
    with patch.object(Context, "generate_system_message") as full_fill:
        LlmLineProofreader(client, config).proofread("fine", True, situation(context, thread_with(config)))
    full_fill.assert_not_called()


def test_a_prompt_with_bios_and_memories_gets_them(config, context):
    config.proofread_prompt = "Who they are: {bios_and_summaries}\nSo far:\n{recent_lines}"
    client = FakeClient("Fine.")

    LlmLineProofreader(client, config).proofread("fine", True, situation(context, thread_with(config, "Hello.")))

    assert "Lydia is a person of Whiterun." in system_prompt(client)
    assert "Hello." in system_prompt(client)


# A spoken line's echo takes the proofreading started when it was heard

def test_the_echo_takes_the_job_started_when_the_words_were_heard(config, context):
    client = FakeClient("Lydia, wait.", delay=0.2)
    proofreader = LlmLineProofreader(client, config)
    messages = thread_with(config)

    proofreader.start("lydias wait", True, situation(context, messages))
    fixed = proofreader.proofread("Lydias wait", True, situation(context, messages)) # Papyrus may change the case

    assert fixed == "Lydia, wait."
    assert len(client.requests) == 1


def test_a_dropped_job_is_not_taken(config, context):
    client = FakeClient("Lydia, wait.", "Lydia, wait.")
    proofreader = LlmLineProofreader(client, config)
    messages = thread_with(config)
    proofreader.start("lydias wait", True, situation(context, messages))
    proofreader.drop()

    proofreader.proofread("lydias wait", True, situation(context, messages))

    assert len(client.requests) == 2 # Asked again


def test_a_line_given_up_on_behind_a_slow_request_sends_nothing(config, context):
    """The service is slow: the next line gives up while the earlier request still runs, so it isn't sent later for nothing"""
    config.proofread_timeout = 0.2
    client = FakeClient("Lydia, wait.", "Lydia, come.", delay=1)
    proofreader = LlmLineProofreader(client, config)
    messages = thread_with(config)

    assert proofreader.proofread("lydias wait", True, situation(context, messages)) == "lydias wait"
    assert proofreader.proofread("lydias come", True, situation(context, messages)) == "lydias come"
    time.sleep(1.5) # The first request is done, and the second line's turn has come

    assert len(client.requests) == 1


def test_a_replaced_heard_line_waiting_for_its_turn_sends_nothing(config, context):
    """Words heard but never echoed back, still waiting behind an earlier request, aren't sent once another line is taken"""
    client = FakeClient("Lydia, wait.", "Fine.", delay=0.5) # Answers in order: "lydias come" is never asked
    proofreader = LlmLineProofreader(client, config)
    messages = thread_with(config)
    proofreader.start("lydias wait", True, situation(context, messages))
    time.sleep(0.1) # Its request runs
    proofreader.start("lydias come", True, situation(context, messages)) # Waits for its turn
    assert proofreader.proofread("fine", False, situation(context, messages)) == "Fine."

    assert [sent_line(client, i) for i in range(len(client.requests))] == ["lydias wait", "fine"]


def test_dropping_ends_the_wait_with_the_players_words(config, context):
    proofreader = LlmLineProofreader(FakeClient("Lydia, wait.", delay=3), config)
    messages = thread_with(config)
    threading.Timer(0.2, proofreader.drop).start()
    started = time.time()

    assert proofreader.proofread("lydias wait", True, situation(context, messages)) == "lydias wait"
    assert time.time() - started < 2


def test_a_stopping_conversation_doesnt_wait(config, context):
    """The game ended the conversation just before the line was proofread: the player's words at once, nothing asked"""
    client = FakeClient("Lydia, wait.", delay=3)
    proofreader = LlmLineProofreader(client, config)
    stopping = ProofreadSituation(context, thread_with(config), False, lambda: True)
    started = time.time()

    assert proofreader.proofread("lydias wait", True, stopping) == "lydias wait"
    assert time.time() - started < 1
    assert client.requests == []


def test_an_answer_given_up_on_isnt_logged_as_used(config, context, caplog):
    """After Give Up After the player's words were sent: the answer arriving later doesn't claim it was used"""
    config.proofread_timeout = 1
    proofreader = LlmLineProofreader(FakeClient("Lydia, wait.", delay=1.5), config)
    with caplog.at_level(logging.DEBUG):
        assert proofreader.proofread("lydias wait", True, situation(context, thread_with(config))) == "lydias wait"
        time.sleep(1)

    assert "gave up" in caplog.text
    assert "Proofread: 'Lydia, wait.'" not in caplog.text


def test_the_fix_is_logged_when_used(config, context, caplog):
    proofreader = LlmLineProofreader(FakeClient("Lydia, wait."), config)
    with caplog.at_level(logging.DEBUG):
        proofreader.proofread("lydias wait", True, situation(context, thread_with(config)))

    assert "Said: 'lydias wait' → Proofread: 'Lydia, wait.'" in caplog.text
