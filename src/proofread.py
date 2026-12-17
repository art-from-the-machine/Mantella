"""Proofread What You Said: a separate LLM fixes clear mistakes in the player's line (a misheard or misspelled name, a typo, filler like
"um") before the NPCs get it. The proofread words become the player's line everywhere. Off, or when anything goes wrong, the player's
words are used as they were.

The wait is kept short: a spoken line is proofread while the game gathers its details for it (start), the system message is built when
the player's turn starts (prepare), and the client keeps its connection to the service between lines (ClientBase, keep_connection)."""
import difflib
import re
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable

from src.config.config_loader import ConfigLoader
from src.config.definitions.prompt_definitions import PromptDefinitions
from src.conversation.game_master import game_master_history_lines
from src.llm.ai_client import AIClient
from src.llm.message_thread import message_thread
from src.llm.messages import UserMessage
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.prompt_errors import PromptSectionError

if TYPE_CHECKING:
    from src.conversation.context import context as Context

log = get_topic_logger(LogTopic.CONVERSATION)
timings_log = get_topic_logger(LogTopic.TIMINGS)

PROMPT_TYPE = PromptDefinitions.PROOFREAD_PROMPT_TYPE
SPOKEN = "spoken" # the Proofreading Prompt's condition: the player spoke into the microphone
DIRECTOR = "director"
RECENT_LINES = "recent_lines"
NOTHING_SAID_YET = "Nothing has been said yet."

# An answer this different from what the player said is the LLM answering them, not proofreading: their words are kept
MOST_LENGTH_RATIO = 1.5 # the answer may be at most this many times as long as what was said...
MOST_EXTRA_CHARACTERS = 15 # ...or this many characters longer, whichever is more (a short line can gain punctuation and a fixed name)
LEAST_SIMILARITY = 0.5 # how alike the two texts must be, letter by letter (difflib's ratio, upper and lower case ignored)

# Quotes and labels the LLM may put around its answer
QUOTE_PAIRS = (('"', '"'), ("'", "'"), ("“", "”"), ("‘", "’"), ("«", "»"), ("`", "`"))
LABEL_RE = re.compile(r"^\s*(?:proofread(?:ing)?(?: text| line| version)?|fixed(?: text| line)?|corrected(?: text| line)?|correction|output|result|answer)\s*:\s*",
                      re.IGNORECASE)
VARIABLE_RE = re.compile(r"\{(\w+)\}")

# With the connection kept: a turn that starts after this long without a request opens it again first, as the service may have closed it
CONNECTION_IDLE_SECONDS = 30.0


@dataclass(frozen=True)
class ProofreadSituation:
    """What the proofreader reads from the conversation at one moment"""
    context: "Context"
    messages: message_thread
    is_director: bool
    is_stopping: Callable[[], bool] = lambda: False # The game is ending the conversation: proofread doesn't wait


class LineProofreader(ABC):
    """Proofreads the player's lines. Made for each conversation"""

    @abstractmethod
    def proofread(self, said: str, spoken: bool, situation: ProofreadSituation) -> str:
        """The player's line as the NPCs get it. Waits for the proofreading started for the same words (start), if there is one.
        Returns *said* when anything goes wrong or takes longer than Give Up After"""

    @abstractmethod
    def start(self, said: str, spoken: bool, situation: ProofreadSituation) -> None:
        """Starts proofreading in the background, for proofread to take when the same words come back (the game's echo of a spoken line)"""

    @abstractmethod
    def prepare(self, spoken: bool, situation: ProofreadSituation) -> None:
        """The player's turn starts: builds the system message in the background, and opens the connection again if it was idle"""

    @abstractmethod
    def warm_up(self) -> None:
        """Opens the connection to the service in the background (the conversation starts)"""

    @abstractmethod
    def drop(self) -> None:
        """Forgets the proofreading started for words that won't come back (the conversation stopped, or Answer again)"""


class NoLineProofreader(LineProofreader):
    """Proofread What You Said is off: the player's words are used as they were"""

    def proofread(self, said: str, spoken: bool, situation: ProofreadSituation) -> str:
        return said

    def start(self, said: str, spoken: bool, situation: ProofreadSituation) -> None:
        pass

    def prepare(self, spoken: bool, situation: ProofreadSituation) -> None:
        pass

    def warm_up(self) -> None:
        pass

    def drop(self) -> None:
        pass


@dataclass
class _Job:
    said: str
    started_at: float
    done: threading.Event = field(default_factory=threading.Event)
    result: str = ""
    note: str = "" # What happened, logged only if proofread takes the result: a job given up on or dropped says nothing more
    note_is_error: bool = False
    dropped: bool = False # drop() ended the wait for it
    unwanted: bool = False # Nobody will take its result (given up on, dropped or replaced): if it still waits for its turn, it sends nothing


class LlmLineProofreader(LineProofreader):
    """Asks the Proofreading model, with the Proofreading Prompt as the system message and the player's words as the only other message"""

    def __init__(self, client: AIClient, config: ConfigLoader) -> None:
        self.__client = client
        self.__config = config
        self.__lock = threading.Lock()
        self.__job: _Job | None = None # Started for words that come back later (start)
        self.__waited_for: _Job | None = None # The one proofread waits for now
        self.__prepared: tuple[tuple, str] | None = None # (fingerprint, system message)
        # One request at a time: a line given up on while an earlier request was still running sends nothing once its turn comes
        self.__request_lock = threading.Lock()

    # LineProofreader

    def proofread(self, said: str, spoken: bool, situation: ProofreadSituation) -> str:
        with self.__lock:
            # stop_now marks the stop before it calls drop: either drop sees this wait and ends it, or this sees the stop
            if situation.is_stopping():
                return said
            job, self.__job = self.__job, None
            if job is None or not is_same_line(job.said, said):
                if job is not None:
                    job.unwanted = True # The heard words never came back
                job = self.__run_in_background(said, spoken, situation)
            self.__waited_for = job
        timeout = float(self.__config.proofread_timeout)
        waited_from = time.time()
        try:
            is_done = job.done.wait(max(0.0, job.started_at + timeout - waited_from))
        finally:
            with self.__lock:
                self.__waited_for = None
        if job.dropped:
            return said
        if not is_done:
            job.unwanted = True
            log.info(f"Proofread: gave up after {timeout:g} seconds, so your words are sent as you said them")
            return said
        if job.note_is_error:
            log.error(job.note)
        elif job.note:
            log.info(job.note)
        took = time.time() - job.started_at
        outlasted = time.time() - waited_from
        timings_log.debug(f"Proofreading took {took:.2f} seconds, {outlasted:.2f} of them after the line was taken")
        return job.result

    def start(self, said: str, spoken: bool, situation: ProofreadSituation) -> None:
        job = self.__run_in_background(said, spoken, situation)
        with self.__lock:
            if self.__job is not None:
                self.__job.unwanted = True
            self.__job = job

    def prepare(self, spoken: bool, situation: ProofreadSituation) -> None:
        def build():
            try:
                self.__system_prompt(spoken, situation)
            except Exception as e:
                log.debug(f"Proofread: could not build the prompt ahead of time: {e}")
        threading.Thread(target=build, daemon=True).start()
        if self.__seconds_since_used() >= CONNECTION_IDLE_SECONDS:
            self.warm_up()

    def warm_up(self) -> None:
        warm_up = getattr(self.__client, "warm_up", None)
        if callable(warm_up):
            threading.Thread(target=warm_up, daemon=True).start()

    def drop(self) -> None:
        with self.__lock:
            if self.__job is not None:
                self.__job.unwanted = True
            self.__job = None
            waited_for = self.__waited_for
        if waited_for is not None: # The conversation stopped while proofread waited: it stops waiting
            waited_for.unwanted = True
            waited_for.dropped = True
            waited_for.done.set()

    # The work

    def __seconds_since_used(self) -> float:
        seconds = getattr(self.__client, "seconds_since_used", None)
        return float(seconds()) if callable(seconds) else 0.0

    def __run_in_background(self, said: str, spoken: bool, situation: ProofreadSituation) -> _Job:
        job = _Job(said, time.time())
        def run():
            try:
                job.result, job.note, job.note_is_error = self.__proofread_now(job, spoken, situation)
            except Exception as e:
                job.result, job.note, job.note_is_error = said, f"Proofread failed, so your words are sent as you said them: {e}", True
            job.done.set()
        threading.Thread(target=run, daemon=True).start()
        return job

    def __proofread_now(self, job: _Job, spoken: bool, situation: ProofreadSituation) -> tuple[str, str, bool]:
        """The words to use, what happened, and whether that was an error"""
        said = job.said
        try:
            system_prompt = self.__system_prompt(spoken, situation)
        except (PromptSectionError, KeyError, ValueError, IndexError) as e:
            return said, f"Proofread: your Proofreading Prompt is broken ({e}), so your words are sent as you said them", True
        request = message_thread(self.__config, system_prompt)
        request.add_message(UserMessage(self.__config, said, "", True))
        with self.__request_lock:
            if job.unwanted: # Given up on while an earlier request ran: nobody takes its answer
                return said, "", False
            reply = self.__client.request_call(request, topic_log=log)
        fixed = clean_answer(reply or "")
        if not fixed:
            return said, "Proofread: no answer, so your words are sent as you said them", False
        if is_too_different(said, fixed):
            return said, f"Proofread: the answer '{fixed}' is too different from '{said}', so your words are sent as you said them", False
        if fixed == said.strip():
            return fixed, "Proofread: no change", False
        return fixed, f"Said: '{said}' → Proofread: '{fixed}'", False

    def __system_prompt(self, spoken: bool, situation: ProofreadSituation) -> str:
        """The Proofreading Prompt filled for now. Built again only if the people, place, weather, hour, Director Mode, the kind of line,
        the prompt or the conversation's lines changed since it was last built"""
        context = situation.context
        conditions = {SPOKEN} if spoken else set()
        if situation.is_director:
            conditions.add(DIRECTOR)
        prompt = self.__config.proofread_prompt
        fingerprint = (context.get_character_names_as_text(True), context.location, context.weather, context.ingame_time,
                       frozenset(conditions), len(situation.messages), prompt)
        prepared = self.__prepared
        if prepared is not None and prepared[0] == fingerprint:
            return prepared[1]
        recent = recent_lines(situation.messages, self.__config)
        applied = PromptDefinitions.apply_prompt_conditions(PROMPT_TYPE, self.__config.prompt_profile_manager.resolve_prompt(PROMPT_TYPE, prompt),
                                                            conditions)
        used = set(VARIABLE_RE.findall(applied))
        if used <= context.CHEAP_PROMPT_VARIABLES | {RECENT_LINES}:
            # No bios, memories or lorebook: filled without reading them
            system_prompt = applied.format(**context.cheap_prompt_values(), **{RECENT_LINES: recent})
        else:
            system_prompt = context.generate_system_message(prompt, [], messages_for_lorebook=situation.messages, prompt_type=PROMPT_TYPE,
                                                            conditions=conditions, extra_values={RECENT_LINES: recent})
        self.__prepared = (fingerprint, system_prompt)
        return system_prompt


def is_same_line(heard: str, echoed: str) -> bool:
    """The game sent back the words it was given. Papyrus can change their case: its strings share one case-insensitive table"""
    return heard.strip().casefold() == echoed.strip().casefold()


def recent_lines(messages: message_thread, config: ConfigLoader) -> str:
    """{recent_lines}: the latest lines of the conversation, one per line. Lines It Reads sets how many lines where someone speaks"""
    lines = game_master_history_lines(messages.get_persistent_messages(), config, message_count=max(1, int(config.proofread_lines)),
                                      include_turn_thoughts=False)
    return "\n".join(lines) if lines else NOTHING_SAID_YET


def clean_answer(reply: str) -> str:
    """The proofread words without quotes or a label like "Fixed:" around them"""
    text = reply.strip()
    for _ in range(2): # a label inside quotes, or quotes after a label
        text = LABEL_RE.sub("", text).strip()
        for opening, closing in QUOTE_PAIRS:
            if len(text) >= 2 and text.startswith(opening) and text.endswith(closing):
                text = text[len(opening):-len(closing)].strip()
                break
    return text


def is_too_different(said: str, fixed: str) -> bool:
    """The answer is much longer, or shares too little with what was said: the LLM answered the player instead of proofreading"""
    said, fixed = said.strip(), fixed.strip()
    if len(fixed) > max(len(said) * MOST_LENGTH_RATIO, len(said) + MOST_EXTRA_CHARACTERS):
        return True
    return difflib.SequenceMatcher(None, said.lower(), fixed.lower()).ratio() < LEAST_SIMILARITY
