"""Timings log at Full: the wait from the player's line to the first answer while shouting, and the game's own steps"""
import logging

import pytest

from src.conversation import shout_timer
from src.conversation.shout_timer import FirstLineTimer, ShoutTimer, game_step_lines, log_game_timings
from src.http.communication_constants import communication_constants as comm_consts

LOGGER = "mantella.timings"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(shout_timer.time, "time", c)
    return c


@pytest.fixture
def full(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    return caplog


def summaries(caplog):
    return [r.getMessage() for r in caplog.records if r.name == LOGGER and r.getMessage().startswith("Shout:")]


def npc_line(speaker):
    return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_NPCTALK, comm_consts.KEY_REPLYTYPE_NPCTALK: {comm_consts.KEY_ACTOR_SPEAKER: speaker}}


def reply(reply_type):
    return {comm_consts.KEY_REPLYTYPE: reply_type}


def test_a_shout_join_is_logged_step_by_step_once_the_first_answer_goes_out(clock, full):
    timer = ShoutTimer()
    timer.player_line_arrived(500) # The game took half a second to send the line
    clock.now += 0.1
    timer.reply_sent(reply(comm_consts.KEY_REPLYTYPE_NPCTALK), "Yuji") # The line was taken
    clock.now += 0.1
    timer.request_arrived(comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION)
    clock.now += 0.4
    timer.game_master_picked()
    timer.reply_sent(reply(comm_consts.KEY_REPLYTYPE_SHOUT_ADDACTOR), "Yuji")
    clock.now += 4.0
    timer.request_arrived(comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION)
    clock.now += 1.0
    timer.request_read()
    timer.reply_sent(reply(comm_consts.KEY_REPLYTYPE_NPCTALK), "Yuji")
    clock.now += 6.0
    timer.request_arrived(comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION)
    clock.now += 0.8
    timer.reply_sent(npc_line("Christofer"), "Yuji")

    [summary] = summaries(full)
    assert summary.startswith("Shout: 12.90 s from your line to the first answer (Christofer answers)")
    lines = summary.splitlines()
    assert "  Game: getting your line ready and sending it: 0.50 s" in lines
    assert "  Mantella: taking your line: 0.10 s" in lines
    assert "  Mantella: Game Master picking who answers: 0.40 s" in lines
    assert "  Game: adding who joined: 4.00 s" in lines
    assert "  Mantella: loading who joined: 1.00 s" in lines
    assert "  Game: getting its next request ready: 6.00 s" in lines
    assert "  Mantella: writing and voicing the answer: 0.80 s" in lines
    assert "The game took 10.60 s of it, Mantella 2.30 s" in summary
    assert lines[-1] == "  Slowest: getting its next request ready (6.00 s), adding who joined (4.00 s), loading who joined (1.00 s)"
    assert not timer.is_running


def test_the_steps_follow_in_order(clock, full):
    timer = ShoutTimer()
    timer.player_line_arrived()
    clock.now += 1
    timer.game_master_picked()
    timer.reply_sent(reply(comm_consts.KEY_REPLYTYPE_SHOUT_ADDACTOR), "Yuji")
    clock.now += 2
    timer.request_arrived(comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION)
    timer.request_read()
    clock.now += 1
    timer.reply_sent(npc_line("Lydia"), "Yuji")
    labels = [line.split(":")[0].strip() + ": " + line.split(":")[1].strip() for line in summaries(full)[0].splitlines()[1:6]]
    assert labels == ["Mantella: Game Master picking who answers", "Mantella: sending who joins to the game", "Game: adding who joined",
                      "Mantella: loading who joined", "Mantella: writing and voicing the answer"]


def test_a_line_said_to_the_room_counts_from_enter_and_through_the_start(clock, full):
    timer = ShoutTimer()
    timer.start(2000, waits_for_line=True) # From Enter: the room search and the start took 2 seconds in the game
    clock.now += 0.5
    timer.reply_sent(reply(comm_consts.KEY_REPLYTTYPE_STARTCONVERSATIONCOMPLETED), "Yuji")
    clock.now += 0.5
    timer.request_arrived(comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION)
    timer.reply_sent(reply(comm_consts.KEY_REPLYTYPE_PLAYERTALK), "Yuji") # The player's turn, to send the typed line: not the end
    assert timer.is_running
    clock.now += 0.3
    timer.player_line_arrived(9999) # Already counted from Enter: the game's time here is the step since the last reply
    clock.now += 1
    timer.reply_sent(npc_line("Faendal"), "Yuji")
    [summary] = summaries(full)
    assert summary.startswith("Shout: 4.30 s from your line to the first answer (Faendal answers)")
    assert "  Mantella: starting the conversation: 0.50 s" in summary.splitlines()
    assert "  Mantella: handing you the turn: 0.00 s" in summary.splitlines()
    assert summary.splitlines().count("  Game: getting your line ready and sending it: 0.30 s") == 1


def test_the_players_own_voiced_line_is_not_the_answer(clock, full):
    timer = ShoutTimer()
    timer.player_line_arrived()
    timer.reply_sent(npc_line("Yuji"), "Yuji")
    assert timer.is_running
    assert not summaries(full)


@pytest.mark.parametrize("reply_type", [comm_consts.KEY_REPLYTYPE_ENDCONVERSATION, comm_consts.KEY_REPLYTYPE_PLAYERTALK])
def test_nobody_answering_ends_the_wait_too(clock, full, reply_type):
    timer = ShoutTimer()
    timer.player_line_arrived()
    clock.now += 2
    timer.reply_sent(reply(reply_type), "Yuji")
    [summary] = summaries(full)
    assert summary.startswith("Shout: 2.00 s from your line to the first answer (nobody answers)")


def test_a_new_line_starts_the_wait_again(clock, full):
    timer = ShoutTimer()
    timer.player_line_arrived()
    clock.now += 5
    timer.player_line_arrived()
    clock.now += 1
    timer.reply_sent(npc_line("Lydia"), "Yuji")
    assert summaries(full)[0].startswith("Shout: 1.00 s")


def test_nothing_is_measured_below_full(clock, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    timer = ShoutTimer()
    timer.player_line_arrived()
    assert not timer.is_running
    timer.reply_sent(npc_line("Lydia"), "Yuji")
    assert not summaries(caplog)


def test_marks_after_the_end_change_nothing(clock, full):
    timer = ShoutTimer()
    timer.player_line_arrived()
    timer.reply_sent(npc_line("Lydia"), "Yuji")
    timer.game_master_picked()
    timer.request_arrived(comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION)
    timer.reply_sent(npc_line("Lydia"), "Yuji")
    assert len(summaries(full)) == 1


def test_the_games_steps_are_indented_by_their_dashes():
    request = {comm_consts.KEY_GAME_TIMINGS: ["Searching for people nearby: looked at 23", "- checking each of them (40 ms each)", "- - deeper"],
               comm_consts.KEY_GAME_TIMINGS_MS: [1234, 920, 5]}
    assert game_step_lines(request) == ["  Searching for people nearby: looked at 23: 1.23 s", "    checking each of them (40 ms each): 0.92 s",
                                        "      deeper: 0.01 s"]


def test_the_games_steps_are_logged_at_full_only(caplog):
    request = {comm_consts.KEY_GAME_TIMINGS: ["Adding the people picked by Shout"], comm_consts.KEY_GAME_TIMINGS_MS: [4000]}
    caplog.set_level(logging.INFO, logger=LOGGER)
    log_game_timings(request)
    assert not [r for r in caplog.records if r.name == LOGGER]
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    log_game_timings(request)
    [record] = [r for r in caplog.records if r.name == LOGGER]
    assert record.getMessage() == "Game: how long its steps took before this request:\n  Adding the people picked by Shout: 4.00 s"


def test_a_request_without_the_games_steps_logs_nothing(full):
    log_game_timings({comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION})
    log_game_timings(None)
    assert not [r for r in full.records if r.name == LOGGER]


def test_the_players_voiced_line_playing_is_named_as_such(clock, full):
    timer = ShoutTimer()
    timer.player_line_arrived()
    timer.reply_sent(npc_line("Yuji"), "Yuji") # The player's own line, voiced
    clock.now += 2
    timer.request_arrived(comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION)
    timer.reply_sent(npc_line("Lydia"), "Yuji")
    assert "  Game: playing your voiced line: 2.00 s" in summaries(full)[0].splitlines()


def test_the_game_is_told_whether_to_measure(caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    assert not shout_timer.is_timings_full()
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    assert shout_timer.is_timings_full()


# The game manager's part: the timer is taken from the Shout state of the running conversation

from types import SimpleNamespace
from unittest.mock import MagicMock

from src.conversation.bystanders import ShoutState
from src.game_manager import GameStateManager


def manager_with_shout():
    manager = object.__new__(GameStateManager)
    state = ShoutState()
    player = SimpleNamespace(name="Yuji")
    talk = MagicMock()
    talk.context.shout = state
    talk.context.npcs_in_conversation.get_player_character.return_value = player
    manager._GameStateManager__talk = talk
    return manager, state


def test_nobody_answering_a_line_said_to_the_room_is_still_summed_up(clock, full, monkeypatch):
    """Mantella closes that conversation before the reply goes out"""
    manager, state = manager_with_shout()
    state.timer.player_line_arrived()
    clock.now += 3

    def ends(_input_json):
        manager._GameStateManager__talk = None
        return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_ENDCONVERSATION}
    monkeypatch.setattr(manager, "_GameStateManager__continue_conversation", ends)
    manager.continue_conversation({comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION})
    [summary] = summaries(full)
    assert summary.startswith("Shout: 3.00 s from your line to the first answer (nobody answers)")


def test_a_spoken_line_stops_the_last_wait_until_the_player_has_spoken(clock, full, monkeypatch):
    """With the microphone, the line arrives empty: the wait starts once the player stops speaking, not at the request"""
    manager, state = manager_with_shout()
    state.timer.player_line_arrived()
    monkeypatch.setattr(manager, "_GameStateManager__take_heard_lines", lambda *_: None)
    monkeypatch.setattr(manager, "_GameStateManager__apply_shout", lambda _json: True)
    monkeypatch.setattr(manager, "_GameStateManager__handle_player_input", lambda _json: {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_NPCTALK})
    manager._GameStateManager__talk.is_stopping = False
    manager.player_input({comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_PLAYERINPUT, comm_consts.KEY_REQUESTTYPE_PLAYERINPUT: ""})
    assert not state.timer.is_running


def first_line_summaries(caplog, title):
    return [r.getMessage() for r in caplog.records if r.name == LOGGER and r.getMessage().startswith(title + ":")]


def test_an_npc_event_is_timed_from_the_check_to_the_first_line(clock, full):
    timer = FirstLineTimer()
    timer.started("NPC Event", "the check", shout_timer.GAME_CHECK_READY, 800) # The game took 0.8 s to get the check ready
    clock.now += 4.0
    timer.answered("Mantella: writing the scene", True, "no scene", is_check=True)
    clock.now += 1.5
    timer.start_arrived(True)
    clock.now += 1.0
    timer.start_replied(reply(comm_consts.KEY_REPLYTTYPE_STARTCONVERSATIONCOMPLETED))
    clock.now += 0.2
    timer.request_arrived(comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION)
    clock.now += 2.0
    timer.reply_sent(npc_line("Yrsa"), "Yuji")
    [summary] = first_line_summaries(full, "NPC Event")
    assert summary.startswith("NPC Event: 9.50 s from the check to the first line (Yrsa speaks)")
    for step in ["Game: getting the check ready: 0.80 s", "Mantella: writing the scene: 4.00 s", "Game: starting the conversation: 1.50 s",
                 "Mantella: starting the conversation: 1.00 s", "Game: asking for the first line: 0.20 s",
                 "Mantella: writing and voicing the first line: 2.00 s"]:
        assert step in summary
    assert not timer.is_running


def test_reading_what_happened_is_the_players_time_not_the_games(clock, full):
    """With Show What Happened, the game waits for the box to close before asking for the first line. Mantella wrote the line meanwhile"""
    timer = FirstLineTimer()
    timer.started("NPC Event", "the check", shout_timer.GAME_CHECK_READY, 2000)
    clock.now += 3.0
    timer.answered("Mantella: writing the scene", True, "no scene", is_check=True)
    clock.now += 1.5
    timer.start_arrived(True)
    clock.now += 0.5
    timer.start_replied(reply(comm_consts.KEY_REPLYTTYPE_STARTCONVERSATIONCOMPLETED))
    clock.now += 17.0
    timer.request_arrived(comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION, 16800) # The box was open 16.8 s of it
    clock.now += 0.1
    timer.reply_sent(npc_line("Joanne"), "Yuji")
    [summary] = first_line_summaries(full, "NPC Event")
    assert summary.startswith("NPC Event: 24.10 s from the check to the first line (Joanne speaks)")
    assert "You: reading what happened (Show What Happened): 16.80 s" in summary
    assert "Game: asking for the first line: 0.20 s" in summary
    assert "The game took 3.70 s of it, Mantella 3.60 s, and you read for 16.80 s" in summary
    assert "Slowest: writing the scene (3.00 s), getting the check ready (2.00 s), starting the conversation (1.50 s)" in summary


def test_the_reading_time_is_never_an_error():
    assert shout_timer.reading_ms({comm_consts.KEY_GAME_READING_MS: "not a number"}) == 0
    assert shout_timer.reading_ms({comm_consts.KEY_GAME_READING_MS: -5}) == 0
    assert shout_timer.reading_ms({}) == 0


def test_a_check_that_brings_nobody_is_summed_up_at_its_answer(clock, full):
    timer = FirstLineTimer()
    timer.started("NPC Initiative", "the check", shout_timer.GAME_CHECK_READY, 300)
    clock.now += 1.0
    timer.answered("Mantella: deciding who approaches", False, "nobody approaches", is_check=True)
    [summary] = first_line_summaries(full, "NPC Initiative")
    assert summary.startswith("NPC Initiative: 1.30 s from the check to its answer (nobody approaches)")


def test_another_start_after_a_check_isnt_timed_as_its_start(clock, full):
    """The game couldn't start the scene, and the player started a conversation of their own"""
    timer = FirstLineTimer()
    timer.started("NPC Event", "the check", shout_timer.GAME_CHECK_READY, 0)
    timer.answered("Mantella: writing the scene", True, "no scene", is_check=True)
    timer.start_arrived(False)
    assert not timer.is_running
    timer.start_replied(reply(comm_consts.KEY_REPLYTTYPE_STARTCONVERSATIONCOMPLETED))
    timer.request_arrived(comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION)
    timer.reply_sent(npc_line("Hulda"), "Yuji")
    assert not first_line_summaries(full, "NPC Event")


def test_an_event_is_timed_until_the_first_reaction_or_the_players_turn(clock, full):
    timer = FirstLineTimer()
    timer.started("Nearby Event", "the event", shout_timer.GAME_EVENT_READY, 400)
    clock.now += 3.0
    timer.answered("Mantella: writing what happens", True, "nothing happened", is_check=False)
    clock.now += 5.0
    timer.request_arrived(comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION, 4600) # The player read what happened for 4.6 s of it
    clock.now += 0.5
    timer.reply_sent(reply(comm_consts.KEY_REPLYTYPE_PLAYERTALK), "Yuji") # The Game Master picked the player to react first
    [summary] = first_line_summaries(full, "Nearby Event")
    assert summary.startswith("Nearby Event: 8.90 s from the event to the first line (your turn first)")
    assert "You: reading what happened (Show What Happened): 4.60 s" in summary
    assert "Game: asking to go on after the event: 0.40 s" in summary
    assert "The game took 0.80 s of it, Mantella 3.50 s, and you read for 4.60 s" in summary


def test_people_join_while_the_player_reads_and_only_the_wait_after_is_theirs(clock, full):
    timer = FirstLineTimer()
    timer.started("Nearby Event", "the event", shout_timer.GAME_EVENT_READY, 400)
    clock.now += 3.0
    timer.answered("Mantella: writing what happens", True, "nothing happened", is_check=False)
    clock.now += 0.1
    timer.request_arrived(comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION)
    clock.now += 0.5
    timer.reply_sent(reply(comm_consts.KEY_REPLYTYPE_SHOUT_ADDACTOR), "Yuji")
    clock.now += 1.0
    timer.request_arrived(comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION)
    clock.now += 0.6
    timer.reply_sent(reply(comm_consts.KEY_REPLYTYPE_NPCTALK), "Yuji")
    clock.now += 3.0
    timer.request_arrived(comm_consts.KEY_REQUESTTYPE_CONTINUECONVERSATION, 2950)
    clock.now += 0.2
    timer.reply_sent(npc_line("Sven"), "Yuji")
    [summary] = first_line_summaries(full, "Nearby Event")
    assert summary.startswith("Nearby Event: 8.80 s from the event to the first line (Sven speaks)")
    assert "Game: asking to go on after the event: 0.10 s" in summary
    assert "Game: adding who joined: 1.00 s" in summary
    assert "You: reading what happened (Show What Happened): 2.95 s" in summary
    assert "Game: getting its next request ready: 0.05 s" in summary
    assert "The game took 1.55 s of it, Mantella 4.30 s, and you read for 2.95 s" in summary


def test_nothing_is_timed_unless_the_timings_log_is_at_full(clock, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    timer = FirstLineTimer()
    timer.started("NPC Event", "the check", shout_timer.GAME_CHECK_READY, 500)
    assert not timer.is_running
