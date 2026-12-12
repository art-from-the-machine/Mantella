"""Timings log at Full: how long it takes, step by step, from the player's line to the first answer while shouting, from an NPC Initiative
or NPC Event check or a Conversation, Nearby or Random Event to the first line it brings, and how long the game's own steps took (finding
who is nearby, preparing people's details, adding people). Used to find what makes them slow"""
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
GAME_CHECK_READY = "Game: getting the check ready"
GAME_EVENT_READY = "Game: getting the event ready"
GAME_STARTING = "Game: starting the conversation"
MANTELLA_STARTING = "Mantella: starting the conversation"
GAME_FIRST_REQUEST = "Game: asking for the first line"
YOU_READING = "You: reading what happened (Show What Happened)" # Before the game asks for an event's first line
GAME_AFTER_EVENT = "Game: asking to go on after the event"
MANTELLA_FIRST_LINE = "Mantella: writing and voicing the first line"
MANTELLA_YOUR_TURN = "Mantella: handing you the turn"
MANTELLA_ENDING = "Mantella: ending the conversation"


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


def request_ready_ms(input_json: dict[str, Any]) -> int:
    """How long the game took to get a check or an event request ready, in milliseconds. 0 if it didn't say: never an error, as the
    request must go on"""
    return _milliseconds(input_json, comm_consts.KEY_GAME_REQUEST_READY_MS)


def reading_ms(input_json: dict[str, Any]) -> int:
    """How long the player had an NPC Event's Show What Happened box open before the game asked for the first line, in milliseconds.
    0 if it didn't say"""
    return _milliseconds(input_json, comm_consts.KEY_GAME_READING_MS)


def _milliseconds(input_json: dict[str, Any], key: str) -> int:
    try:
        return max(0, int(input_json.get(key, 0) or 0))
    except (TypeError, ValueError):
        return 0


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


class FirstLineTimer:
    """From an NPC Initiative or NPC Event check, or a Conversation, Nearby or Random Event, to the first line it brings. Each step ends
    when the game's next request arrives or Mantella's reply goes out, so it says whether the game or Mantella was working. The game's
    own steps come with each request, and are logged by log_game_timings. Logged once: at the first line, or when nothing comes of it.
    Steps can be marked from several threads: the checks run alongside the other requests"""
    START_LIMIT = 120.0 # Seconds. A start that comes later than this after the answer isn't the one it led to

    CHECK = "check" # The check or the event is being answered
    STARTING = "starting" # A check's answer went out: the game starts the conversation
    STARTED = "started" # The start request arrived
    GOING = "going" # Requests until the first line

    def __init__(self) -> None:
        self.__lock = threading.Lock()
        self.__phase = ""
        self.__title = ""
        self.__what = ""
        self.__started_at = 0.0
        self.__last_at = 0.0
        self.__steps: list[tuple[str, float]] = []
        self.__last_reply = ""
        self.__last_request = ""

    @property
    def is_running(self) -> bool:
        return self.__phase != ""

    def started(self, title: str, what: str, game_label: str, game_ms: int = 0) -> None:
        """The check or the event request arrived

        Args:
            title (str): what is timed, such as "NPC Event"
            what (str): what the wait starts with, such as "the check"
            game_label (str): the game's step before it (GAME_CHECK_READY or GAME_EVENT_READY)
            game_ms (int): how long the game took to get the request ready, without the time a text box was open
        """
        if not timings_log.isEnabledFor(logging.DEBUG):
            return
        with self.__lock:
            now = time.time()
            game_seconds = max(0, game_ms) / 1000
            self.__steps = [(game_label, game_seconds)] if game_seconds > 0 else []
            self.__started_at = now - game_seconds
            self.__last_at = now
            self.__phase = self.CHECK
            self.__title = title
            self.__what = what
            self.__last_reply = ""
            self.__last_request = ""

    def answered(self, label: str, goes_on: bool, outcome: str, is_check: bool) -> None:
        """Mantella's answer to the check or the event goes out. Without goes_on, nothing comes of it

        Args:
            label (str): what Mantella was doing, such as "Mantella: writing the scene"
            outcome (str): what came of it, when nothing does, such as "no scene"
            is_check (bool): an NPC Initiative or NPC Event check, whose answer the game starts a conversation with. An event's goes on
                in the conversation that runs
        """
        with self.__lock:
            if self.__phase != self.CHECK:
                return
            if not goes_on:
                self.__finish(label, outcome, "to its answer")
                return
            self.__step(label)
            self.__phase = self.STARTING if is_check else self.GOING
            self.__last_reply = "" if is_check else comm_consts.KEY_REPLYTYPE_CONVERSATIONEVENT

    def start_arrived(self, is_ours: bool) -> None:
        """A start request arrived. is_ours: an NPC Initiative or NPC Event start, as a check's answer leads to. Any other start ends the
        timer: the player started something else"""
        with self.__lock:
            if not self.__phase:
                return
            if self.__phase == self.STARTING and is_ours and time.time() - self.__last_at <= self.START_LIMIT:
                self.__step(GAME_STARTING)
                self.__phase = self.STARTED
            else:
                self.__phase = ""

    def start_replied(self, reply: dict[str, Any]) -> None:
        with self.__lock:
            if self.__phase != self.STARTED:
                return
            if str(reply.get(comm_consts.KEY_REPLYTYPE, "")) != comm_consts.KEY_REPLYTTYPE_STARTCONVERSATIONCOMPLETED:
                self.__phase = "" # Not started
                return
            self.__step(MANTELLA_STARTING)
            self.__phase = self.GOING
            self.__last_reply = comm_consts.KEY_REPLYTTYPE_STARTCONVERSATIONCOMPLETED

    def request_arrived(self, request_type: str, reading_ms: int = 0) -> None:
        """A continue request arrived: until now, the game was working. reading_ms: how long of it the game waited for the player to close
        an event's Show What Happened box, which isn't the game's time. After an NPC Event's start, or after any reply that came while a
        Nearby, Random or Conversation Event's box was open: the game asks to go on as the box opens, so people join while the player reads"""
        with self.__lock:
            if self.__phase != self.GOING:
                return
            if reading_ms > 0:
                reading = min(reading_ms / 1000, time.time() - self.__last_at)
                self.__steps.append((YOU_READING, reading))
                self.__last_at += reading
            if self.__last_reply == comm_consts.KEY_REPLYTTYPE_STARTCONVERSATIONCOMPLETED:
                self.__step(GAME_FIRST_REQUEST)
            elif self.__last_reply == comm_consts.KEY_REPLYTYPE_CONVERSATIONEVENT:
                self.__step(GAME_AFTER_EVENT)
            elif self.__last_reply == comm_consts.KEY_REPLYTYPE_SHOUT_ADDACTOR:
                self.__step(GAME_ADDING)
            elif self.__last_reply == PLAYERS_LINE:
                self.__step(GAME_PLAYERS_LINE)
            else:
                self.__step(GAME_NEXT_REQUEST)
            self.__last_request = request_type

    def reply_sent(self, reply: dict[str, Any], player_name: str) -> None:
        """Mantella's reply to a continue request goes out. The first line of someone other than the player ends the wait, and so do
        handing the player the turn and ending the conversation"""
        with self.__lock:
            if self.__phase != self.GOING or not self.__last_request:
                return
            reply_type = str(reply.get(comm_consts.KEY_REPLYTYPE, ""))
            line = reply.get(comm_consts.KEY_REPLYTYPE_NPCTALK)
            speaker = str(line.get(comm_consts.KEY_ACTOR_SPEAKER, "")) if isinstance(line, dict) else ""
            if speaker and speaker != player_name:
                self.__finish(MANTELLA_FIRST_LINE, f"{speaker} speaks", "to the first line")
            elif speaker:
                self.__step(reply_label(reply_type, self.__last_request))
                self.__last_reply = PLAYERS_LINE
            elif reply_type == comm_consts.KEY_REPLYTYPE_PLAYERTALK:
                self.__finish(MANTELLA_YOUR_TURN, "your turn first", "to the first line")
            elif reply_type == comm_consts.KEY_REPLYTYPE_ENDCONVERSATION:
                self.__finish(MANTELLA_ENDING, "the conversation ended", "to the first line")
            elif reply_type == "error":
                self.__phase = ""
            else:
                self.__step(reply_label(reply_type, self.__last_request))
                self.__last_reply = reply_type

    def stop(self) -> None:
        with self.__lock:
            self.__phase = ""

    def __step(self, label: str) -> None:
        """Call while holding the lock"""
        now = time.time()
        self.__steps.append((label, now - self.__last_at))
        self.__last_at = now

    def __finish(self, label: str, outcome: str, until: str) -> None:
        """Call while holding the lock"""
        self.__step(label)
        self.__phase = ""
        total = self.__last_at - self.__started_at
        header = f"{self.__title}: {format_seconds(total)} from {self.__what} {until} ({outcome})"
        timings_log.debug(summary_text(self.__steps, total, outcome, header))


def summary_text(steps: list[tuple[str, float]], total: float, outcome: str, header: str = "") -> str:
    """The total, each step in order, the time the game and Mantella each took, and the slowest steps. header: the first line, if not
    Shout's"""
    lines = [header or f"Shout: {format_seconds(total)} from your line to the first answer ({outcome})"]
    lines += [f"  {label}: {format_seconds(seconds)}" for label, seconds in steps]
    game = sum(seconds for label, seconds in steps if label.startswith("Game:"))
    you = sum(seconds for label, seconds in steps if label.startswith("You:"))
    reading = f", and you read for {format_seconds(you)}" if you > 0 else ""
    lines.append(f"  The game took {format_seconds(game)} of it, Mantella {format_seconds(total - game - you)}{reading}. Mantella goes on writing the answer "
                 "while the game gets its next request ready, so the last step is only what was still left to wait for")
    slowest = sorted((step for step in steps if not step[0].startswith("You:")), key=lambda step: -step[1])[:3]
    lines.append("  Slowest: " + ", ".join(f"{label.split(': ', 1)[-1]} ({format_seconds(seconds)})" for label, seconds in slowest))
    return "\n".join(lines)
