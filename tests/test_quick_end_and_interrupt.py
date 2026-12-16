"""The End Conversation and Interrupt hotkeys act right away, also while Mantella still waits for the AI model to answer.

The route answers the request the game is waiting for at once ("conversation over" or "your turn"), and the conversation stops whatever
it waits for: the AI model, the player's voice, a Game Master turn. What the NPCs remember is saved after the game has been told.
"""
import asyncio
import threading
import time
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.config.config_loader import ConfigLoader
from src.conversation.answer_again_wait import AnswerAgainWait
from src.conversation.conversation import Conversation
from src.game_manager import GameStateManager
from src.http.communication_constants import communication_constants as comm_consts
from src.http.routes.mantella_route import mantella_route
from src.llm.messages import AssistantMessage, UserMessage
from src.llm.sentence import Sentence
from tests.test_conversation_events_flow import HULDA, MIKAEL, PLAYER, YSOLDA,FakeGame, FakeMicrophone, FakeModel, manager, shout_state  # noqa: F401 (the manager fixture)
from tests.test_game_master_decisions import wait_until

QUICK = 2.0 # Seconds: the hotkeys must act well before the model answers, which is never in these tests unless released


class SlowModel(FakeModel):
    """The NPCs' model only answers once released, like OpenRouter taking its time"""

    def __init__(self):
        super().__init__()
        self.hold = False
        self.asked = threading.Event()
        self.answer = threading.Event()
        self.reply = "" # What the NPCs say instead of the usual line, when set

    async def streaming_call(self, messages, is_multi_npc: bool, response_started_at: float | None = None, **kwargs):
        if self.hold:
            self.asked.set()
            while not self.answer.is_set():
                await asyncio.sleep(0.01)
        if self.reply:
            self.npc_requests.append(str(messages.get_openai_messages()))
            yield self.reply
            return
        async for content in super().streaming_call(messages, is_multi_npc, response_started_at):
            yield content


@pytest.fixture
def model() -> SlowModel:
    return SlowModel()


@pytest.fixture(params=[False, True], ids=["one reply for everyone", "game master mode"])
def game(request, manager: GameStateManager, default_config: ConfigLoader, model: SlowModel):
    default_config.multi_npc_game_master_mode = request.param
    game = FakeGame(manager)
    game.start(HULDA) # Until the player's turn
    yield game
    model.answer.set() # Lets anything still generating finish


def player_line(text: str) -> dict[str, Any]:
    return {comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_PLAYERINPUT, comm_consts.KEY_REQUESTTYPE_PLAYERINPUT: text,
            comm_consts.KEY_CONTEXT: FakeGame.context()}


def run(call, *args) -> tuple[threading.Thread, dict[str, Any]]:
    """Runs a request in its own thread, as the route does. The reply lands in the dict"""
    result: dict[str, Any] = {}
    thread = threading.Thread(target=lambda: result.update(reply=call(*args)), daemon=True)
    thread.start()
    return thread, result


def waiting_for_the_model(game: FakeGame, model: SlowModel) -> tuple[threading.Thread, dict[str, Any]]:
    """The player said something, and the continue request waits for the NPC's answer"""
    model.hold = True
    reply = game.manager.player_input(player_line("What news from the war?"))
    assert reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_NPCTALK
    thread, result = run(game.manager.continue_conversation, game.continue_request())
    assert model.asked.wait(5)
    time.sleep(0.1)
    assert "reply" not in result # Still waiting
    return thread, result


# The conversation side

def test_ending_stops_the_wait_for_the_model(game: FakeGame, model: SlowModel):
    thread, result = waiting_for_the_model(game, model)

    game.manager.stop_conversation_now()
    thread.join(QUICK)

    assert result["reply"][comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_ENDCONVERSATION
    assert not model.answer.is_set() # The model never answered
    game.manager.end_requested_conversation()
    assert game.manager._GameStateManager__talk is None


def test_the_interrupt_hotkey_stops_the_wait_for_the_model(game: FakeGame, model: SlowModel):
    thread, result = waiting_for_the_model(game, model)

    assert game.manager.interrupt_conversation({comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_INTERRUPT})
    thread.join(QUICK)

    assert result["reply"][comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_PLAYERTALK
    assert not model.answer.is_set()


def test_after_an_interruption_the_player_speaks_and_the_npc_answers(game: FakeGame, model: SlowModel):
    thread, _ = waiting_for_the_model(game, model)
    game.manager.interrupt_conversation({comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_INTERRUPT})
    thread.join(QUICK)

    model.hold = False
    model.answer.set()
    game.say("Sorry, go on.")

    assert game.lines[-1][0] == HULDA.name
    talk = game.manager._GameStateManager__talk
    assert "Interrupting..." in str(talk._Conversation__messages.get_openai_messages())


# The undo buttons of the conversation editor stop the NPCs like the interrupt hotkey, in every kind of conversation

UNDO_CASES = { # Game Master Mode, who the player talks to, Shout
    "one on one": (False, [HULDA], False),
    "group": (False, [HULDA, MIKAEL], False),
    "group in game master mode": (True, [HULDA, MIKAEL], False),
    "shout": (True, [HULDA], True),
}


@pytest.fixture(params=list(UNDO_CASES))
def undo_game(request, manager: GameStateManager, default_config: ConfigLoader, model: SlowModel):
    game_master_mode, npcs, shout = UNDO_CASES[request.param]
    default_config.multi_npc_game_master_mode = game_master_mode
    game = FakeGame(manager, [YSOLDA])
    game.start(*npcs) # Until the player's turn
    if shout:
        game.set_shout(True)
    yield game
    model.answer.set()


def history(game: FakeGame) -> str:
    return str(game.manager._GameStateManager__talk._Conversation__messages.get_openai_messages())


def test_undo_while_the_npcs_wait_for_the_model_gives_the_player_the_turn(undo_game: FakeGame, model: SlowModel):
    model.hold = True
    thread, _ = run(undo_game.say, "What news from the war?")
    assert model.asked.wait(5)
    lines_before = len(undo_game.lines)

    assert undo_game.manager.undo_last_conversation_round()
    thread.join(QUICK)

    assert not thread.is_alive() and undo_game.is_player_turn
    assert len(undo_game.lines) == lines_before
    assert "What news from the war?" not in history(undo_game)
    assert not model.answer.is_set() # The model never answered

    # The player's next line gets an answer, and isn't sent as an interruption
    model.hold = False
    model.answer.set()
    undo_game.say("Sorry, go on.")
    assert len(undo_game.lines) > lines_before
    assert "Interrupting..." not in history(undo_game)


def test_undo_npc_reply_while_the_npcs_wait_for_the_model_gives_the_player_the_turn(undo_game: FakeGame, model: SlowModel):
    """Shout used to start the NPCs again, as whoever the player's line was aimed at still had to answer it"""
    model.hold = True
    thread, _ = run(undo_game.say, "What news from the war?")
    assert model.asked.wait(5)
    lines_before = len(undo_game.lines)
    asked_before = len(model.npc_requests)
    state = shout_state(undo_game.manager)
    if state: # As with Who must speak before your turn: Hulda still has to answer the player's line
        talk = undo_game.manager._GameStateManager__talk
        hulda = next(npc for npc in talk.context.npcs_in_conversation.get_all_characters() if npc.name == HULDA.name)
        state.add_still_to_answer([(hulda.ref_id, hulda.name)], "", True)

    undo_game.manager.undo_last_npc_reply()
    thread.join(QUICK)

    assert not thread.is_alive() and undo_game.is_player_turn
    assert len(undo_game.lines) == lines_before
    assert "What news from the war?" in history(undo_game)
    assert len(model.npc_requests) == asked_before # Nobody was asked to answer it again


def test_undo_npc_reply_throws_away_the_line_waiting_to_be_said(undo_game: FakeGame, model: SlowModel):
    model.reply = "Aye, I saw that too. The war goes badly for us."
    talk = undo_game.manager._GameStateManager__talk
    first_line_said = threading.Event()
    def long_first_line():
        talk.last_sentence_audio_length = 10 # The next line waits for this one to be said
        first_line_said.set()
    undo_game.at_line[len(undo_game.lines) + 1] = long_first_line

    thread, _ = run(undo_game.say, "What news from the war?")
    assert first_line_said.wait(5)
    time.sleep(0.3) # The continue request holds the second line until the first has been said
    assert thread.is_alive()

    assert undo_game.manager.undo_last_npc_reply()
    thread.join(QUICK)

    assert not thread.is_alive() and undo_game.is_player_turn
    assert undo_game.lines[-1][1] == "Aye, I saw that too."
    assert "The war goes badly" not in history(undo_game) # Not said, so not added back after the undo
    assert "What news from the war?" in history(undo_game)


def test_undo_in_shout_forgets_who_still_had_to_answer(manager: GameStateManager, default_config: ConfigLoader):
    default_config.multi_npc_game_master_mode = True
    game = FakeGame(manager, [YSOLDA])
    game.start(HULDA)
    game.set_shout(True)
    game.say("Ysolda, what do you think?")
    state = shout_state(manager)
    state.add_still_to_answer([(str(YSOLDA.ref_id), YSOLDA.name)], "", True)

    manager.undo_last_npc_reply()

    assert not state.still_to_answer


def test_undo_while_the_microphone_waits_for_the_player_works_right_away(manager: GameStateManager, model: SlowModel):
    """The undo buttons used to wait until the player spoke, then undid the line just spoken"""
    microphone = FakeMicrophone()
    manager._GameStateManager__stt = microphone
    manager._GameStateManager__mic_input = True
    game = FakeGame(manager)
    game.start(HULDA)
    manager._GameStateManager__talk.set_mic_setup(microphone, True, False)
    game.say("Hello there.")
    lines_before = len(game.lines)
    thread, result = run(manager.player_input, player_line(""))
    assert microphone.waiting.wait(5)

    undo_thread, undo_result = run(manager.undo_last_conversation_round)
    undo_thread.join(QUICK)
    assert not undo_thread.is_alive() and undo_result["reply"] is True
    assert "Hello there." not in history(game)

    microphone.speak("What news from the war?")
    thread.join(QUICK)
    game.handle(result["reply"])
    assert "What news from the war?" in history(game)
    assert len(game.lines) > lines_before # The NPC answers the line spoken after the undo


# Answer again in the conversation editor: the last NPC reply is removed and the NPCs answer again, in every kind of conversation

NEW_ANSWER = "Let me think again."


def test_answer_again_while_the_npcs_talk_replaces_their_reply(undo_game: FakeGame, model: SlowModel):
    model.reply = "Aye, I saw that too. The war goes badly for us."
    talk = undo_game.manager._GameStateManager__talk
    first_line_said = threading.Event()
    def long_first_line():
        talk.last_sentence_audio_length = 10 # The next line waits for this one to be said
        model.reply = NEW_ANSWER
        first_line_said.set()
    undo_game.at_line[len(undo_game.lines) + 1] = long_first_line

    thread, _ = run(undo_game.say, "What news from the war?")
    assert first_line_said.wait(5)
    time.sleep(0.3) # The continue request holds the second line until the first has been said

    assert undo_game.manager.answer_again() == Conversation.ANSWERING_AGAIN
    talk.last_sentence_audio_length = 0 # The first line has been said
    thread.join(QUICK)

    assert not thread.is_alive() and undo_game.is_player_turn
    assert undo_game.lines[-1][1] == NEW_ANSWER
    assert "The war goes badly" not in history(undo_game) # Thrown away unsaid
    assert "What news from the war?" in history(undo_game) and NEW_ANSWER in history(undo_game)
    assert "Interrupting..." not in history(undo_game)


def test_answer_again_during_the_players_typed_turn_waits_for_a_dot(undo_game: FakeGame, model: SlowModel):
    """With an older add-on, which doesn't wait for Answer again during the player's turn"""
    model.reply = "Aye, I saw that too."
    undo_game.say("What news from the war?")
    assert undo_game.is_player_turn

    model.reply = NEW_ANSWER
    assert undo_game.manager.answer_again() == Conversation.ANSWER_AFTER_DOT
    assert "Aye, I saw that too." not in history(undo_game)

    undo_game.say(".")
    assert undo_game.is_player_turn
    assert undo_game.lines[-1][1] == NEW_ANSWER
    talk = undo_game.manager._GameStateManager__talk
    player_lines = [m.text for m in talk._Conversation__messages.get_persistent_messages() if isinstance(m, UserMessage)]
    assert "." not in player_lines and "What news from the war?" in player_lines # The dot isn't added as a line


def games_wait_for_answer_again(manager: GameStateManager) -> tuple[threading.Thread, dict[str, Any]]:
    """The game's request that waits for Answer again at the start of the player's turn, awaited as the route does"""
    async def wait():
        return await manager.wait_for_answer_again()
    thread, result = run(asyncio.run, wait())
    assert wait_until(lambda: manager._GameStateManager__answer_again_wait._AnswerAgainWait__waiting is not None)
    return thread, result


def test_answer_again_during_the_players_typed_turn_answers_the_games_wait(undo_game: FakeGame, model: SlowModel):
    model.reply = "Aye, I saw that too."
    undo_game.say("What news from the war?")
    assert undo_game.is_player_turn
    thread, result = games_wait_for_answer_again(undo_game.manager)

    model.reply = NEW_ANSWER
    assert undo_game.manager.answer_again() == Conversation.ANSWERING_AGAIN # No "." needed
    thread.join(QUICK)
    assert result["reply"] is True

    undo_game.say(".") # What the game sends once its wait is answered
    assert undo_game.is_player_turn and undo_game.lines[-1][1] == NEW_ANSWER
    assert "Aye, I saw that too." not in history(undo_game)


def test_answer_again_with_push_to_talk_answers_the_games_wait(manager: GameStateManager, model: SlowModel):
    game, _microphone = mic_game(manager, push_to_talk=True)
    game.say("What news from the war?")
    thread, result = games_wait_for_answer_again(manager)

    model.reply = NEW_ANSWER
    assert manager.answer_again() == Conversation.ANSWERING_AGAIN
    thread.join(QUICK)
    assert result["reply"] is True

    game.say(".")
    assert game.is_player_turn and game.lines[-1][1] == NEW_ANSWER


def test_the_players_line_ends_the_games_wait_for_answer_again(game: FakeGame):
    thread, result = games_wait_for_answer_again(game.manager)

    game.manager.end_answer_again_wait() # The route does this as the player's line arrives
    thread.join(QUICK)
    assert result["reply"] is False
    # The next Answer again in the player's turn reaches the game's next wait
    assert game.manager.answer_again() == Conversation.ANSWERING_AGAIN


def test_the_end_of_the_conversation_ends_the_games_wait_for_answer_again(game: FakeGame):
    thread, result = games_wait_for_answer_again(game.manager)

    game.manager.stop_conversation_now()
    thread.join(QUICK)
    assert result["reply"] is False


def mic_game(manager: GameStateManager, push_to_talk: bool) -> tuple[FakeGame, FakeMicrophone]:
    microphone = FakeMicrophone()
    manager._GameStateManager__stt = microphone
    manager._GameStateManager__mic_input = True
    game = FakeGame(manager)
    game.start(HULDA)
    manager._GameStateManager__talk.set_mic_setup(microphone, True, push_to_talk)
    return game, microphone


def test_answer_again_while_the_microphone_waits_ends_the_wait(manager: GameStateManager, model: SlowModel):
    game, microphone = mic_game(manager, push_to_talk=False)
    game.say("What news from the war?")
    thread, result = run(manager.player_input, player_line(""))
    assert microphone.waiting.wait(5)

    model.reply = NEW_ANSWER
    assert manager.answer_again() == Conversation.ANSWERING_AGAIN
    thread.join(QUICK)

    assert result["reply"][comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_NPCTALK
    game.handle(result["reply"])
    assert game.is_player_turn and game.lines[-1][1] == NEW_ANSWER
    assert "What news from the war?" in history(game)


def test_answer_again_with_push_to_talk_waits_for_the_key(manager: GameStateManager, model: SlowModel):
    """With an older add-on, which doesn't wait for Answer again during the player's turn"""
    game, _microphone = mic_game(manager, push_to_talk=True)
    game.say("What news from the war?")

    model.reply = NEW_ANSWER
    assert manager.answer_again() == Conversation.ANSWER_AFTER_PUSH_TO_TALK

    reply = manager.player_input(player_line("")) # The key was pressed: no waiting for the player's voice
    assert reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_NPCTALK
    game.handle(reply)
    assert game.is_player_turn and game.lines[-1][1] == NEW_ANSWER


def npc_turns_since_the_player(game: FakeGame) -> str:
    """The NPC turns after the player's last line, as in the conversation's history"""
    talk = game.manager._GameStateManager__talk
    last = talk._Conversation__messages.get_persistent_messages()[-1]
    return last.get_formatted_content() if isinstance(last, AssistantMessage) else ""


def test_answer_again_in_game_master_mode_has_only_the_npc_whose_reply_was_removed_answer_again(manager: GameStateManager,
                                                                                               default_config: ConfigLoader, model: SlowModel):
    """Answer again used to start the NPCs' turn over: Hulda answered a second time, and Mikael, whose reply was removed, never did"""
    default_config.multi_npc_game_master_mode = True
    game = FakeGame(manager)
    game.start(HULDA, MIKAEL)
    model.picks = [HULDA.name, MIKAEL.name, PLAYER.name]
    model.reply = "Aye, I saw that too."
    game.say("What news from the war?")
    assert npc_turns_since_the_player(game) == f"{HULDA.name}: Aye, I saw that too. {MIKAEL.name}: Aye, I saw that too."

    model.reply = NEW_ANSWER
    assert manager.answer_again() == Conversation.ANSWER_AFTER_DOT
    game.say(".")

    assert npc_turns_since_the_player(game) == f"{HULDA.name}: Aye, I saw that too. {MIKAEL.name}: {NEW_ANSWER}"


def shout_group_answered(manager: GameStateManager, default_config: ConfigLoader, model: SlowModel) -> tuple[FakeGame, list[str]]:
    """Shout with Hulda, Mikael and Ysolda: the player's line is spoken to all three, so each answers it before the player's turn.
    Returns the game and who answered, in order"""
    default_config.multi_npc_game_master_mode = True
    game = FakeGame(manager)
    game.start(HULDA, MIKAEL, YSOLDA)
    game.set_shout(True)
    model.reply = "Aye, I saw that too."
    model.picks, model.also = [HULDA.name, PLAYER.name, PLAYER.name, PLAYER.name], [[MIKAEL.name, YSOLDA.name]]
    since = len(game.lines)
    game.say("Good evening, everyone.")
    answered = game.speakers(since)
    assert answered[0] == HULDA.name and sorted(answered) == sorted([HULDA.name, MIKAEL.name, YSOLDA.name]) and game.is_player_turn
    return game, answered


def test_answer_again_after_undoing_every_reply_asks_again_who_the_players_line_was_spoken_to(manager: GameStateManager,
                                                                                              default_config: ConfigLoader, model: SlowModel):
    """After Undo NPC reply then Answer again, only the NPC whose reply was removed answered: the undo had forgotten who still had to answer
    the player's line, and the Game Master wasn't asked about it again"""
    game, _answered = shout_group_answered(manager, default_config, model)
    assert manager.undo_last_npc_reply() and manager.undo_last_npc_reply() # Only Hulda's reply is left
    assert npc_turns_since_the_player(game) == f"{HULDA.name}: Aye, I saw that too."

    # Asked again, the Game Master picks Mikael to speak first and finds the line spoken to Mikael only this time
    model.picks, model.also = [MIKAEL.name, PLAYER.name, PLAYER.name], [[MIKAEL.name]]
    model.reply = NEW_ANSWER
    since = len(game.lines)
    assert manager.answer_again() == Conversation.ANSWER_AFTER_DOT
    game.say(".")

    assert game.speakers(since) == [HULDA.name, MIKAEL.name] # Hulda answers again first, then who the line was spoken to
    assert npc_turns_since_the_player(game) == f"{HULDA.name}: {NEW_ANSWER} {MIKAEL.name}: {NEW_ANSWER}"
    assert game.is_player_turn


def test_answer_again_after_an_undo_has_who_still_had_to_answer_answer(manager: GameStateManager, default_config: ConfigLoader, model: SlowModel):
    """The undo forgot who still had to answer the player's line, also the NPC whose reply it removed"""
    game, answered = shout_group_answered(manager, default_config, model)
    second, third = answered[1], answered[2]
    turns = manager._GameStateManager__talk._Conversation__game_master_turns
    assert manager.undo_last_npc_reply() # Removes the third reply, which no longer counts
    assert sum(turns._GameMasterTurns__replies_by_npc.values()) == 2

    model.picks, model.also = [PLAYER.name, PLAYER.name], []
    model.reply = NEW_ANSWER
    since = len(game.lines)
    assert manager.answer_again() == Conversation.ANSWER_AFTER_DOT # Removes the second reply
    game.say(".")

    assert game.speakers(since) == [second, third]
    assert npc_turns_since_the_player(game) == f"{HULDA.name}: Aye, I saw that too. {second}: {NEW_ANSWER} {third}: {NEW_ANSWER}"


def test_answer_again_after_undoing_every_reaction_to_an_event_asks_again_who_is_part_of_it(manager: GameStateManager,
                                                                                           default_config: ConfigLoader, model: SlowModel):
    """The Game Master was asked as if the NPCs answered a line of the player's: it skipped the event, and nobody it was about had to react"""
    default_config.multi_npc_game_master_mode = True
    game = FakeGame(manager)
    game.start(HULDA, MIKAEL, YSOLDA)
    game.set_shout(True)
    model.reply = "Aye, I saw that too."
    model.after_event, model.picks, model.also = HULDA.name, [PLAYER.name, PLAYER.name, PLAYER.name], [[MIKAEL.name, YSOLDA.name]]
    since = len(game.lines)
    game.pick_event("conversation")
    assert sorted(game.speakers(since)) == sorted([HULDA.name, MIKAEL.name, YSOLDA.name]) and game.is_player_turn
    assert manager.undo_last_npc_reply() and manager.undo_last_npc_reply() # Only Hulda's reaction is left

    # Asked again, the event is about Mikael only this time
    model.after_event, model.picks, model.also = MIKAEL.name, [PLAYER.name, PLAYER.name], [[MIKAEL.name]]
    model.reply = NEW_ANSWER
    since, asked_before = len(game.lines), len(model.game_master_requests)
    assert manager.answer_again() == Conversation.ANSWER_AFTER_DOT
    game.say(".")

    assert "for whom this is true: that person did it" in model.game_master_requests[asked_before] # Asked who is part of the event
    assert game.speakers(since) == [HULDA.name, MIKAEL.name]


def test_undo_of_what_an_npc_said_after_the_games_answer_to_an_action_leaves_their_turn_going(manager: GameStateManager,
                                                                                              default_config: ConfigLoader, model: SlowModel):
    """Advanced Actions: the game's answer to an action comes in the middle of an NPC's reply. Ending with it after the undo, the
    conversation was taken as back at the player's line: every reply since it stopped counting, and the Game Master would be asked again"""
    game, answered = shout_group_answered(manager, default_config, model)
    talk = manager._GameStateManager__talk
    turns = talk._Conversation__game_master_turns
    messages = talk._Conversation__messages
    persistent = messages.get_persistent_messages()
    replies = persistent[-1]
    # The third NPC looked something up: the game's answer, then what they said after it
    after_answer = AssistantMessage(default_config)
    after_answer.thoughts_in_place = True
    for sentence in [s for s in replies._AssistantMessage__sentences if s.speaker.name == answered[2]]:
        after_answer._AssistantMessage__sentences.append(sentence)
    replies.remove_last_speaker_turn()
    action_answer = UserMessage(default_config, "", PLAYER.name, True)
    action_answer.is_director_message = True
    messages.replace_persistent_messages(persistent[:-1] + [replies, action_answer, after_answer])

    assert manager.undo_last_npc_reply()

    assert not turns._GameMasterTurns__asks_again
    assert sum(turns._GameMasterTurns__replies_by_npc.values()) == 2 # Only the removed reply stopped counting


def test_undo_last_round_after_undoing_every_reply_doesnt_ask_about_the_line_before(manager: GameStateManager, default_config: ConfigLoader,
                                                                                   model: SlowModel):
    _game, _answered = shout_group_answered(manager, default_config, model)
    turns = manager._GameStateManager__talk._Conversation__game_master_turns
    assert manager.undo_last_npc_reply() and manager.undo_last_npc_reply() and manager.undo_last_npc_reply()
    assert turns._GameMasterTurns__asks_again # Back at the player's line

    assert manager.undo_last_conversation_round()

    assert not turns._GameMasterTurns__asks_again


def test_after_an_undo_the_players_next_line_forgets_who_still_had_to_answer(manager: GameStateManager, default_config: ConfigLoader,
                                                                              model: SlowModel):
    game, _answered = shout_group_answered(manager, default_config, model)
    assert manager.undo_last_npc_reply()

    model.picks, model.also = [HULDA.name, PLAYER.name], [[]]
    since = len(game.lines)
    game.say("Hulda, a mead please.")

    assert game.speakers(since) == [HULDA.name]


def test_answer_again_while_the_last_line_of_a_reply_is_said_counts_neither_that_reply_nor_the_next(manager: GameStateManager,
                                                                                                   default_config: ConfigLoader, model: SlowModel):
    """Clicked while Hulda's last line was being said and Mikael's reply was ready, Hulda's removed reply still counted, and so did Mikael's,
    of which nothing was said: Most Replies per Person and Max NPC Turns per Player Turn were reached a reply too early"""
    default_config.multi_npc_game_master_mode = True
    game = FakeGame(manager)
    game.start(HULDA, MIKAEL)
    model.picks = [HULDA.name, MIKAEL.name, PLAYER.name]
    model.reply = "Aye, I saw that too."
    talk = manager._GameStateManager__talk
    turns = talk._Conversation__game_master_turns
    hulda_said = threading.Event()
    def long_line():
        talk.last_sentence_audio_length = 10 # Mikael's first line waits for Hulda's to be said
        hulda_said.set()
    game.at_line[len(game.lines) + 1] = long_line

    thread, _ = run(game.say, "What news from the war?")
    assert hulda_said.wait(5)
    assert wait_until(lambda: sum(turns._GameMasterTurns__replies_by_npc.values()) == 2) # Mikael's reply is ready and counted
    time.sleep(0.3) # The continue request holds Mikael's first line until Hulda's has been said

    assert manager.answer_again() == Conversation.ANSWERING_AGAIN
    assert not any(turns._GameMasterTurns__replies_by_npc.values()) # Hulda's reply was removed, and nothing of Mikael's was said
    assert turns._GameMasterTurns__npc_turns_since_player == 0
    talk.last_sentence_audio_length = 0
    thread.join(QUICK)
    assert not thread.is_alive()


def test_answer_again_before_the_players_first_line_replaces_the_npcs_opening(manager: GameStateManager, default_config: ConfigLoader,
                                                                              model: SlowModel):
    """With Automatic Greeting, the NPC's answer to the greeting used to stay, and a second one was added after it"""
    default_config.multi_npc_game_master_mode = False
    default_config.automatic_greeting = True
    model.reply = "Aye, I saw that too."
    game = FakeGame(manager)
    game.start(HULDA)
    assert [line for _, line in game.lines] == ["Aye, I saw that too."]

    model.reply = NEW_ANSWER
    assert manager.answer_again() == Conversation.ANSWER_AFTER_DOT
    game.say(".")

    assert "Aye, I saw that too." not in history(game) and NEW_ANSWER in history(game)
    assert manager.undo_last_npc_reply() # Undo NPC reply can remove it too
    assert NEW_ANSWER not in history(game)


def test_answer_again_after_an_event_keeps_the_events_talk_settings(manager: GameStateManager, default_config: ConfigLoader, model: SlowModel):
    default_config.multi_npc_game_master_mode = True
    game = FakeGame(manager)
    game.start(HULDA, MIKAEL)
    game.pick_event("conversation")
    assert game.is_player_turn
    turns = manager._GameStateManager__talk._Conversation__game_master_turns
    assert turns._GameMasterTurns__event_kind == "conversation"

    assert manager.answer_again() == Conversation.ANSWER_AFTER_DOT
    game.say(".")

    assert turns._GameMasterTurns__event_kind == "conversation" # The NPCs answered the event again, not a line of the player's


def test_the_editor_buttons_leave_the_goodbye_alone(manager: GameStateManager, model: SlowModel):
    game = FakeGame(manager)
    game.start(HULDA)
    game.say("What news from the war?")
    talk = manager._GameStateManager__talk
    talk.initiate_end_sequence() # The goodbye that ends the conversation is being said

    assert manager.answer_again() == Conversation.ENDING
    manager.undo_last_npc_reply() # Still removes the reply from what the NPCs remember

    reply = manager.continue_conversation(game.continue_request())
    assert reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_NPCTALK
    actions = reply[comm_consts.KEY_REPLYTYPE_NPCTALK][comm_consts.KEY_ACTOR_ACTIONS]
    assert any(action.get("identifier") == comm_consts.ACTION_ENDCONVERSATION for action in actions)


def test_ending_stops_the_wait_for_the_players_voice(manager: GameStateManager, model: SlowModel):
    microphone = FakeMicrophone()
    manager._GameStateManager__stt = microphone
    manager._GameStateManager__mic_input = True
    game = FakeGame(manager)
    game.start(HULDA)
    talk = manager._GameStateManager__talk
    talk.set_mic_setup(microphone, True, False)
    thread, result = run(manager.player_input, player_line(""))
    assert microphone.waiting.wait(5)

    manager.stop_conversation_now()
    thread.join(QUICK)

    assert "reply" in result # Done, without the player saying anything


def test_a_conversation_ended_before_its_start_request_ran_never_starts(manager: GameStateManager):
    ends_before = manager.ends_requested
    manager.stop_conversation_now() # The player ended it while the start request waited for the requests before it

    reply = manager.start_conversation({comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_STARTCONVERSATION}, ends_before)

    assert reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_ENDCONVERSATION
    assert manager._GameStateManager__talk is None


def test_the_end_of_the_last_conversation_is_handled_by_the_next_start(game: FakeGame):
    old_talk = game.manager._GameStateManager__talk
    game.manager.stop_conversation_now() # Its end has not run yet when the player starts the next conversation
    game.start(HULDA)

    assert old_talk.has_already_ended
    new_talk = game.manager._GameStateManager__talk
    game.manager.end_requested_conversation() # The last conversation's end, running late: the new one goes on
    assert game.manager._GameStateManager__talk is new_talk


def test_an_end_that_arrives_while_the_conversation_starts_ends_it(game: FakeGame):
    talk = game.manager._GameStateManager__talk
    game.manager.end_requested_conversation() # Nothing was ended: the conversation goes on
    assert game.manager._GameStateManager__talk is talk

    game.manager.stop_conversation_now()
    game.manager.end_requested_conversation()
    assert game.manager._GameStateManager__talk is None


# The route

class StuckManager:
    """Stands in for GameStateManager: the continue request waits until released, like one waiting for the AI model"""

    def __init__(self):
        self.release = threading.Event()
        self.started = threading.Event()
        self.ended = threading.Event()
        self.ends = 0
        self.can_interrupt = True
        self.answer_again_wait = AnswerAgainWait()
        self.player_speaks_first = False

    @property
    def ends_requested(self) -> int:
        return self.ends

    def continue_conversation(self, input_json: dict[str, Any]) -> dict[str, Any]:
        self.started.set()
        self.release.wait(10)
        return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_NPCTALK}

    def interrupt_conversation(self, input_json: dict[str, Any]) -> bool:
        return self.can_interrupt

    def player_turn_reply(self) -> dict[str, Any]:
        return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_PLAYERTALK}

    def stop_conversation_now(self):
        self.ends += 1
        self.answer_again_wait.end()

    def end_requested_conversation(self, input_json: dict[str, Any] | None = None):
        self.end_request = input_json
        self.ended.set()

    def wait_for_answer_again(self):
        return self.answer_again_wait.wait()

    def end_answer_again_wait(self):
        self.answer_again_wait.end()

    def player_input(self, input_json: dict[str, Any]) -> dict[str, Any]:
        return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_NPCTALK}


@pytest.fixture
def stuck() -> StuckManager:
    return StuckManager()


@pytest.fixture
def client(default_config: ConfigLoader, english_language_info: dict, stuck: StuckManager):
    route = mantella_route(default_config, "STT_SECRET_KEY.txt", "IMAGE_SECRET_KEY.txt", "GPT_SECRET_KEY.txt", english_language_info)
    route._can_route_be_used = lambda: True
    route._mantella_route__game = stuck
    route._mantella_route__add_extras = lambda reply: reply # No voice clips in these tests
    app = FastAPI()
    route.add_route_to_server(app)
    with TestClient(app) as client:
        yield client
    stuck.release.set()


def post(client: TestClient, request_type: str) -> dict[str, Any]:
    return client.post("/mantella", json={comm_consts.KEY_REQUESTTYPE: request_type}).json()


def continue_in_background(client: TestClient, stuck: StuckManager) -> tuple[threading.Thread, dict[str, Any]]:
    thread, result = run(post, client, comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION)
    assert stuck.started.wait(5)
    return thread, result


def test_the_end_answers_the_request_the_game_waits_for_right_away(client: TestClient, stuck: StuckManager):
    thread, result = continue_in_background(client, stuck)

    end_reply = post(client, comm_consts.KEY_REQUESTTYPE_ENDCONVERSATION)
    thread.join(QUICK)

    assert result["reply"][comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_ENDCONVERSATION
    # The game cleans up once: the end request's own reply is one it ignores
    assert end_reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_INTERRUPTRECEIVED
    # The conversation ends once the request still running is done
    assert not stuck.ended.is_set()
    stuck.release.set()
    assert stuck.ended.wait(5)


def test_the_end_is_answered_with_the_end_when_the_game_waits_for_nothing(client: TestClient, stuck: StuckManager):
    end_reply = post(client, comm_consts.KEY_REQUESTTYPE_ENDCONVERSATION)

    assert end_reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_ENDCONVERSATION
    assert stuck.ended.wait(5)


END_TIME = {comm_consts.KEY_CONTEXT_TIME: 22, comm_consts.KEY_CONTEXT_DAY: 256}


def test_the_end_request_reaches_the_conversation_with_when_it_ended(client: TestClient, stuck: StuckManager):
    """In-Game Date in Memory: the hour and the day the game sends with the end are what the memories saved then say"""
    client.post("/mantella", json={comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_ENDCONVERSATION, comm_consts.KEY_CONTEXT: END_TIME})
    assert stuck.ended.wait(5)
    assert stuck.end_request[comm_consts.KEY_CONTEXT] == END_TIME


def test_the_memories_saved_at_the_end_say_when_it_ended(game: FakeGame):
    talk = game.manager._GameStateManager__talk
    stamps = []
    talk.end = lambda: stamps.append(talk.context.get_day_stamp())
    game.manager.stop_conversation_now()
    game.manager.end_requested_conversation({comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_ENDCONVERSATION,
                                             comm_consts.KEY_CONTEXT: END_TIME})
    assert stamps == ["[Day 256, 10 at night]"]


def test_the_interrupt_hotkey_gives_the_player_the_turn_right_away(client: TestClient, stuck: StuckManager):
    thread, result = continue_in_background(client, stuck)

    interrupt_reply = post(client, comm_consts.KEY_REQUESTTYPE_INTERRUPT)
    thread.join(QUICK)

    assert interrupt_reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_INTERRUPTRECEIVED
    assert result["reply"][comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_PLAYERTALK


def test_an_interruption_with_nothing_to_interrupt_leaves_the_request_running(client: TestClient, stuck: StuckManager):
    stuck.can_interrupt = False # The goodbye that ends the conversation is being said
    thread, result = continue_in_background(client, stuck)

    post(client, comm_consts.KEY_REQUESTTYPE_INTERRUPT)
    thread.join(0.3)
    assert "reply" not in result

    stuck.release.set()
    thread.join(5)
    assert result["reply"][comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_NPCTALK


# The game's wait for Answer again, during the player's typed or push-to-talk turn

def wait_in_background(client: TestClient, stuck: StuckManager) -> tuple[threading.Thread, dict[str, Any]]:
    thread, result = run(post, client, comm_consts.KEY_REQUESTTYPE_WAITFORANSWERAGAIN)
    assert wait_until(lambda: stuck.answer_again_wait._AnswerAgainWait__waiting is not None)
    return thread, result


def test_answer_again_answers_the_games_wait(client: TestClient, stuck: StuckManager):
    thread, result = wait_in_background(client, stuck)

    assert stuck.answer_again_wait.answer()
    thread.join(QUICK)

    assert result["reply"][comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_ANSWERAGAIN


def test_the_wait_for_answer_again_holds_up_no_other_request(client: TestClient, stuck: StuckManager):
    thread, result = wait_in_background(client, stuck)

    # The player's line goes through, and the wait ends with a reply the game ignores
    assert post(client, comm_consts.KEY_REQUESTTYPE_PLAYERINPUT)[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_NPCTALK
    thread.join(QUICK)

    assert result["reply"][comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_INTERRUPTRECEIVED


def test_the_end_ends_the_wait_for_answer_again(client: TestClient, stuck: StuckManager):
    thread, result = wait_in_background(client, stuck)

    assert post(client, comm_consts.KEY_REQUESTTYPE_ENDCONVERSATION)[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_ENDCONVERSATION
    thread.join(QUICK)

    assert result["reply"][comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_INTERRUPTRECEIVED


def test_answer_again_clicked_just_before_the_games_wait_arrives_answers_it(client: TestClient, stuck: StuckManager):
    thread, _ = wait_in_background(client, stuck)
    post(client, comm_consts.KEY_REQUESTTYPE_PLAYERINPUT) # An earlier turn
    thread.join(QUICK)

    assert stuck.answer_again_wait.answer() # The player's turn has only just begun: the game's wait is on its way
    reply = post(client, comm_consts.KEY_REQUESTTYPE_WAITFORANSWERAGAIN)

    assert reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_ANSWERAGAIN


def test_a_click_long_before_the_games_wait_is_forgotten(client: TestClient, stuck: StuckManager, monkeypatch: pytest.MonkeyPatch):
    thread, _ = wait_in_background(client, stuck)
    post(client, comm_consts.KEY_REQUESTTYPE_PLAYERINPUT)
    thread.join(QUICK)
    monkeypatch.setattr(AnswerAgainWait, "ANSWER_KEPT_SECONDS", 0.0)

    stuck.answer_again_wait.answer()
    time.sleep(0.05)
    thread, result = wait_in_background(client, stuck)

    assert "reply" not in result # Still waiting
    stuck.answer_again_wait.end()
    thread.join(QUICK)


def test_without_the_games_wait_answer_again_isnt_heard():
    """An older add-on never sends the wait: Answer again then waits for "." or the push-to-talk key"""
    assert not AnswerAgainWait().answer()


def test_the_game_is_told_mantella_takes_the_wait_for_answer_again(client: TestClient):
    reply = post(client, comm_consts.KEY_REQUESTTYPE_INIT)
    assert reply[comm_consts.KEY_ANSWERAGAIN_WAITS] is True


def test_playback_timer_starts_when_game_confirms_continue(game: FakeGame, model: SlowModel):
    assert game.manager.player_input(player_line("Hello there."))[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_NPCTALK
    talk = game.manager._GameStateManager__talk
    assert talk is not None

    first_reply = game.manager.continue_conversation(game.continue_request())
    assert first_reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_NPCTALK
    assert first_reply[comm_consts.KEY_REPLYTYPE_NPCTALK][comm_consts.KEY_ACTOR_LINETOSPEAK].strip() == "Aye, I saw that too."
    sent_time = talk.last_sentence_start_time

    # Simulate Skyrim spending time in WaitForNpcToFinishSpeaking / NpcSpeak before sending continue_conversation
    time.sleep(0.06)
    game.manager.continue_conversation(game.continue_request())
    anchored_time = talk.last_sentence_start_time
    assert anchored_time >= sent_time + 0.05

    # Once anchored on that continue_conversation, a subsequent mark_playback_started without a new spoken line is a no-op
    time.sleep(0.03)
    talk.mark_playback_started()
    assert talk.last_sentence_start_time == anchored_time


def test_narrated_line_is_not_waited_for_twice(game: FakeGame, model: SlowModel, monkeypatch: pytest.MonkeyPatch):
    # The game reads a narrated line out to the end before it sends continue_conversation, so the timer keeps running from when it was sent
    monkeypatch.setattr(Sentence, "is_narration", property(lambda self: True))
    assert game.manager.player_input(player_line("Hello there."))[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_NPCTALK
    talk = game.manager._GameStateManager__talk
    assert talk is not None

    first_reply = game.manager.continue_conversation(game.continue_request())
    assert first_reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_NPCTALK
    assert first_reply[comm_consts.KEY_REPLYTYPE_NPCTALK][comm_consts.KEY_ACTOR_ISNARRATION] is True
    sent_time = talk.last_sentence_start_time

    time.sleep(0.06) # The game reads the line out
    talk.mark_playback_started()
    assert talk.last_sentence_start_time == sent_time
