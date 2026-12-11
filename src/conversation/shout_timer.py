"""Timings log at Full: how long it takes, step by step, from the player's line to the first answer while shouting, and how long the
game's own steps took (finding who is nearby, preparing people's details, adding people). Used to find what makes Shout slow"""
import logging
import threading
import time
from typing import Any

from src.http.communication_constants import communication_constants as comm_consts
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

timings_log = get_topic_logger(LogTopic.TIMINGS)

GAME_LINE_READY = "Game: getting your line ready and sending it"
GAME_ADDING = "Game: adding who joined"
GAME_NEXT_REQUEST = "Game: getting its next request ready"
GAME_PLAYERS_LINE = "Game: playing your voiced line"
MANTELLA_LOADING_JOINED = "Mantella: loading who joined"
MANTELLA_READING = "Mantella: reading the game's request"
MANTELLA_GAME_MASTER = "Mantella: Game Master picking who answers"
MANTELLA_ANSWER = "Mantella: writing and voicing the answer"
MANTELLA_NO_ANSWER = "Mantella: deciding nobody answers"


PLAYERS_LINE = "players_line" # The last reply was the player's own voiced line


def is_timings_full() -> bool:
    """The Timings log is at Full. The game is told with each init reply, and measures its own steps only then"""
    return timings_log.isEnabledFor(logging.DEBUG)


def format_seconds(seconds: float) -> str:
    return f"{seconds:.2f} s"


def game_step_lines(input_json: dict[str, Any]) -> list[str]:
    """The game's steps a request carries, one line each. A step the game starts with "- " is part of the one before, and is indented"""
    steps = input_json.get(comm_consts.KEY_GAME_TIMINGS) or []
    times = input_json.get(comm_consts.KEY_GAME_TIMINGS_MS) or []
    lines = []
    for step, ms in zip(steps, times):
        text = str(step)
        depth = 1
        while text.startswith("- "):
            text = text[2:]
            depth += 1
        try:
            seconds = int(ms) / 1000
        except (TypeError, ValueError):
            continue
        lines.append(f"{'  ' * depth}{text}: {format_seconds(seconds)}")
    return lines


def log_game_timings(input_json: dict[str, Any] | None) -> None:
    """Logs how long the game's own steps took since its last request, if the request carries them"""
    if not input_json or not timings_log.isEnabledFor(logging.DEBUG):
        return
    lines = game_step_lines(input_json)
    if lines:
        timings_log.debug("Game: how long its steps took before this request:\n" + "\n".join(lines))


def reply_label(reply_type: str, last_request: str) -> str:
    """What Mantella was doing until it sent this reply, when it doesn't end the wait"""
    if reply_type == comm_consts.KEY_REPLYTYPE_SHOUT_ADDACTOR:
        return "Mantella: sending who joins to the game"
    if reply_type == comm_consts.KEY_REPLYTTYPE_STARTCONVERSATIONCOMPLETED:
        return "Mantella: starting the conversation"
    if reply_type == comm_consts.KEY_REPLYTYPE_PLAYERTALK:
        return "Mantella: handing you the turn"
    if reply_type == comm_consts.KEY_REPLYTYPE_NPCTALK:
        if last_request == comm_consts.KEY_REQUESTTYPE_PLAYERINPUT:
            return "Mantella: taking your line"
        return "Mantella: answering the game's request"
    if reply_type == comm_consts.KEY_REPLYTYPE_NPCACTION:
        return "Mantella: sending an action"
    return f"Mantella: answering with {reply_type.removeprefix(comm_consts.PREFIX)}"


class ShoutTimer:
    """From the player's line to the first answer while shouting. Each step ends when the game's next request arrives or Mantella's reply
    goes out, so it says whether the game or Mantella was working. Mantella writes the answer while the game is busy, so a step can hide
    work that runs at the same time: the last step is only what was still left to wait for. Logged once, when the first answer is sent.
    Steps can be marked from several threads"""

    def __init__(self) -> None:
        self.__lock = threading.Lock()
        self.__running = False
        self.__waits_for_line = False
        self.__started_at = 0.0
        self.__last_at = 0.0
        self.__steps: list[tuple[str, float]] = []
        self.__last_reply = ""
        self.__last_request = ""

    def __deepcopy__(self, memo: dict) -> "ShoutTimer":
        """Shared, not copied: copies of the conversation (e.g. the history each NPC reply gets) reach the Shout state, and a lock can't be copied"""
        return self

    @property
    def is_running(self) -> bool:
        return self.__running

    def start(self, game_ms: int = 0, waits_for_line: bool = False) -> None:
        """The player's line, or the start of a conversation that says it to the room, has arrived

        Args:
            game_ms (int): how long the game took from the player finishing their line to sending the request
            waits_for_line (bool): the conversation is starting, and the line comes with a later request. It doesn't start the timer again
        """
        if not timings_log.isEnabledFor(logging.DEBUG):
            return
        with self.__lock:
            now = time.time()
            game_seconds = max(0, game_ms) / 1000
            self.__steps = [(GAME_LINE_READY, game_seconds)] if game_seconds > 0 else []
            self.__started_at = now - game_seconds
            self.__last_at = now
            self.__running = True
            self.__waits_for_line = waits_for_line
            self.__last_reply = ""
            self.__last_request = ""

    def player_line_arrived(self, game_ms: int = 0) -> None:
        """The player's line has arrived. Starts the timer, unless it started with the conversation the line was said to"""
        with self.__lock:
            goes_on = self.__running and self.__waits_for_line
            if goes_on:
                self.__waits_for_line = False
                self.__step(GAME_LINE_READY)
                self.__last_request = comm_consts.KEY_REQUESTTYPE_PLAYERINPUT
        if not goes_on:
            self.start(game_ms)
            with self.__lock:
                self.__last_request = comm_consts.KEY_REQUESTTYPE_PLAYERINPUT

    def request_arrived(self, request_type: str) -> None:
        """A continue request has arrived: until now, the game was working"""
        with self.__lock:
            if self.__last_reply == comm_consts.KEY_REPLYTYPE_SHOUT_ADDACTOR:
                self.__step(GAME_ADDING)
            elif self.__last_reply == PLAYERS_LINE:
                self.__step(GAME_PLAYERS_LINE) # The game asks again once the line has played
            else:
                self.__step(GAME_NEXT_REQUEST)
            self.__last_request = request_type

    def request_read(self) -> None:
        """Mantella has taken in what the request brought, such as the people who joined"""
        with self.__lock:
            self.__step(MANTELLA_LOADING_JOINED if self.__last_reply == comm_consts.KEY_REPLYTYPE_SHOUT_ADDACTOR else MANTELLA_READING)

    def game_master_picked(self) -> None:
        with self.__lock:
            self.__step(MANTELLA_GAME_MASTER)

    def reply_sent(self, reply: dict[str, Any], player_name: str) -> None:
        """Mantella's reply is going out. The first line of someone other than the player ends the wait, and so does handing the player
        the turn or ending the conversation, as nobody answered"""
        with self.__lock:
            if not self.__running:
                return
            reply_type = str(reply.get(comm_consts.KEY_REPLYTYPE, ""))
            line = reply.get(comm_consts.KEY_REPLYTYPE_NPCTALK)
            speaker = str(line.get(comm_consts.KEY_ACTOR_SPEAKER, "")) if isinstance(line, dict) else ""
            if speaker and speaker != player_name:
                self.__finish(MANTELLA_ANSWER, f"{speaker} answers")
            elif speaker:
                self.__step(reply_label(reply_type, self.__last_request))
                self.__last_reply = PLAYERS_LINE
            elif reply_type == comm_consts.KEY_REPLYTYPE_ENDCONVERSATION or (reply_type == comm_consts.KEY_REPLYTYPE_PLAYERTALK and not self.__waits_for_line):
                self.__finish(MANTELLA_NO_ANSWER, "nobody answers")
            elif reply_type == "error":
                self.__running = False
            else:
                self.__step(reply_label(reply_type, self.__last_request))
                self.__last_reply = reply_type

    def stop(self) -> None:
        with self.__lock:
            self.__running = False

    def __step(self, label: str) -> None:
        """Call while holding the lock"""
        if not self.__running:
            return
        now = time.time()
        self.__steps.append((label, now - self.__last_at))
        self.__last_at = now

    def __finish(self, label: str, outcome: str) -> None:
        """Call while holding the lock"""
        self.__step(label)
        self.__running = False
        total = self.__last_at - self.__started_at
        timings_log.debug(summary_text(self.__steps, total, outcome))


def summary_text(steps: list[tuple[str, float]], total: float, outcome: str) -> str:
    """The total, each step in order, the time the game and Mantella each took, and the slowest steps"""
    lines = [f"Shout: {format_seconds(total)} from your line to the first answer ({outcome})"]
    lines += [f"  {label}: {format_seconds(seconds)}" for label, seconds in steps]
    game = sum(seconds for label, seconds in steps if label.startswith("Game:"))
    lines.append(f"  The game took {format_seconds(game)} of it, Mantella {format_seconds(total - game)}. Mantella goes on writing the answer while the "
                 "game gets its next request ready, so the last step is only what was still left to wait for")
    slowest = sorted(steps, key=lambda step: -step[1])[:3]
    lines.append("  Slowest: " + ", ".join(f"{label.split(': ', 1)[-1]} ({format_seconds(seconds)})" for label, seconds in slowest))
    return "\n".join(lines)
