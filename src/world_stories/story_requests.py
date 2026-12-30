"""Sends a request that expects a filled-in form, reads the answer, and asks once more if it can't be used"""
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Collection, Protocol, TypeVar

from src.config.config_loader import ConfigLoader
from src.config.definitions.prompt_definitions import PromptDefinitions
from src.conversation.game_master import TOKEN_MARGIN, fill_prompt_variables
from src.llm.message_thread import message_thread
from src.llm.messages import Message
from src.llm.reply_end import ReplyCause, ReplyEnd
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.prompt_label import label_prompt, prompt_display_name
from src.prompt_profile_manager import PromptSectionError
from src.world_stories.story_texts import UNREADABLE, rejection_text, tidy

log = get_topic_logger(LogTopic.WORLD_STORIES)
timings_log = get_topic_logger(LogTopic.TIMINGS)

T = TypeVar("T")


@dataclass(frozen=True)
class PromptWithFormat:
    """The settings with a prompt and with the answer format that follows it"""
    prompt_type: str
    format_type: str


CREATION = PromptWithFormat("world_stories_creation_prompt", "world_stories_creation_format")
STEP = PromptWithFormat("world_stories_step_prompt", "world_stories_step_format")
JUDGING = PromptWithFormat("world_stories_judge_prompt", "world_stories_judge_format")
WHO_WAITS = PromptWithFormat("world_stories_waiting_prompt", "world_stories_waiting_format")


@dataclass(frozen=True)
class RequestTexts:
    """What the messages of a request say about the feature it is for"""
    feature: str # "World Stories"
    subject: str # "story"
    subjects: str # "stories"
    tokens: str # How many tokens its models need for an answer
    log: logging.Logger


WORLD_STORIES = RequestTexts("World Stories", "story", "stories", "32,000", log)


class StoryRequestFailed(Exception):
    """A request led to nothing. The text says why, for the World tab"""
    is_service_problem = False # Whether the next request would most likely fail as well


class NoAnswer(StoryRequestFailed):
    is_service_problem = True


class AnswerRejected(StoryRequestFailed):
    pass


class RequestTooLong(StoryRequestFailed):
    pass


class RequestCancelled(StoryRequestFailed):
    """What was asked for is no longer needed"""


class StoryClient(Protocol):
    """The part of a language model client that World Stories needs"""
    @property
    def token_limit(self) -> int: ...
    @property
    def reply_end(self) -> ReplyEnd | None: ...
    def get_count_tokens(self, messages: str) -> int: ...
    def request_call(self, messages: Any, topic_log: Any = None) -> str | None: ...


class _PlainMessage(Message):
    """Sent exactly as it is. The messages of a conversation lose their line breaks, which an answer format needs"""
    ROLE = "user"

    def __init__(self, text: str, config: ConfigLoader):
        super().__init__(text, config, True)

    def get_formatted_content(self) -> str:
        return self.text

    def get_openai_message(self):
        return {"role": self.ROLE, "content": self.text}

    def get_dict_formatted_string(self) -> str:
        return f"{self.get_openai_message()}"


class _EarlierAnswer(_PlainMessage):
    """What the language model answered before"""
    ROLE = "assistant"


def read_json(text: str | None) -> Any:
    """The JSON object in an answer, whatever stands around it. None if there is none"""
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not match:
        return None
    for candidate in (match.group(0), re.sub(r",(\s*[\]}])", r"\1", match.group(0))): # Some models leave a comma after the last field
        try:
            return json.loads(candidate, strict=False)
        except json.JSONDecodeError:
            continue
    return None


class StoryRequest:
    """One prompt with its variables and its answer format, for one language model"""

    def __init__(self, config: ConfigLoader, client: StoryClient | None, model_name: str, prompt: PromptWithFormat, values: dict[str, str],
                 conditions: Collection[str] = (), texts: RequestTexts = WORLD_STORIES):
        """Raises StoryRequestFailed if the answer format from the settings can't be used

        Args:
            model_name: how the World tab calls the model, "World Stories Writer" or "World Stories Judge"
            prompt: the names of the two settings
            values: short variables, for the prompt and for its answer format
            conditions: the conditions that are true, also for both
        """
        self.__config = config
        self.__client = client
        self.__model_name = model_name
        self.__prompt_type = prompt.prompt_type
        self.__values = values
        self.__conditions = set(conditions)
        self.__texts = texts
        self.__format = tidy(self.__fill(prompt.format_type))

    def __fill(self, prompt_type: str) -> str:
        """The text of a setting with its conditions and its short variables"""
        try:
            text = self.__config.prompt_profile_manager.resolve_prompt(prompt_type, getattr(self.__config, prompt_type))
        except PromptSectionError as e:
            raise StoryRequestFailed(f"{prompt_display_name(prompt_type)} can't be used: {e}") from e
        return fill_prompt_variables(PromptDefinitions.apply_prompt_conditions(prompt_type, text, self.__conditions), self.__values)

    def has(self, name: str) -> bool:
        """Whether the prompt has a variable for this text. A prompt that the player has changed may not"""
        return "{" + name + "}" in self.__fill(self.__prompt_type)

    def build(self, texts: dict[str, str], needed: Collection[str] = ()) -> str:
        """The filled prompt, without its answer format.

        Args:
            texts: bios and other texts that people have written. Filled last and in one go, so text in them that looks like a variable is left alone
            needed: those of them the prompt has to have, or else the player would not get what they asked for. Raises StoryRequestFailed if one
                is missing, which can only be in a prompt that the player has changed
        """
        prompt = self.__fill(self.__prompt_type)
        if missing := next((name for name in needed if not self.has(name)), None):
            name = prompt_display_name(self.__prompt_type)
            raise StoryRequestFailed(f"Your {name} has no {{{missing}}}, so the {self.__model_name} would not know what you asked for. "
                                     f"Add {{{missing}}} to it on the Prompts tab, or press Default there")
        pattern = "|".join(re.escape("{" + name + "}") for name in texts)
        return tidy(re.sub(pattern, lambda match: texts[match.group(0)[1:-1]], prompt) if pattern else prompt)

    def fits(self, prompt: str) -> bool:
        client = self.__needed_client()
        token_limit = getattr(client, "token_limit", None)
        if not isinstance(token_limit, int):
            return True
        return client.get_count_tokens(prompt) + client.get_count_tokens(self.__format) <= int(token_limit * TOKEN_MARGIN)

    def ask(self, prompt: str, read: Callable[[Any], tuple[T | None, list[str]]], is_cancelled: Callable[[], bool]) -> T:
        """Asks, and once more with the reasons if the answer can't be used. Never a third time.

        Args:
            read: turns the JSON object of the answer into the result, or gives the reasons why it can't be used
        """
        client = self.__needed_client()
        request = message_thread(self.__config, label_prompt(prompt, self.__config.prompt_profile_manager, self.__prompt_type, self.__conditions))
        request.add_message(_PlainMessage(self.__format, self.__config)) # type: ignore[arg-type]
        reasons: list[str] = []
        for attempt in range(2):
            if is_cancelled():
                raise RequestCancelled(f"The {self.__texts.subject} has changed in the meantime.")
            answer = self.__call(client, request)
            if is_cancelled():
                raise RequestCancelled(f"The {self.__texts.subject} has changed in the meantime.")
            data = read_json(answer)
            result, reasons = (None, [UNREADABLE]) if data is None else read(data)
            if result is not None:
                return result
            self.__texts.log.info(f"The answer of the {self.__model_name} can't be used" + (", so it is asked once more: " if attempt == 0 else " either: ") + " ".join(reasons))
            request.add_message(_EarlierAnswer(answer, self.__config)) # type: ignore[arg-type]
            request.add_message(_PlainMessage(rejection_text(reasons), self.__config)) # type: ignore[arg-type]
            if attempt == 1 and data is None and client.reply_end and client.reply_end.cause == ReplyCause.LIMIT:
                raise NoAnswer(f"The {self.__model_name} did not finish its answer. {self.__why(client.reply_end)}")
        raise AnswerRejected(f"The answers of the {self.__model_name} could not be used. {' '.join(reasons)}")

    def __needed_client(self) -> StoryClient:
        if self.__client is None:
            raise NoAnswer(f"The {self.__model_name} could not be started. Check its service, its model and the key for the service on the Large Language Model tab.")
        return self.__client

    def __call(self, client: StoryClient, request: message_thread) -> str:
        started_at = time.time()
        try:
            answer = client.request_call(request, topic_log=self.__texts.log)
        except Exception as e:
            self.__texts.log.error(f"The request to the {self.__model_name} failed: {e}")
            raise NoAnswer(f"The {self.__model_name} did not answer: {str(e).strip()[:300]}") from e
        finally:
            timings_log.debug(f"{self.__model_name} request took {time.time() - started_at:.2f} seconds")
        if not answer or not answer.strip():
            raise NoAnswer(f"The {self.__model_name} sent an empty answer. {self.__why(client.reply_end)}")
        return answer

    def __why(self, end: ReplyEnd | None) -> str:
        """Why an answer was empty or cut off, and what the player can do"""
        cause = end.cause if end else ReplyCause.UNKNOWN
        if end and cause == ReplyCause.LIMIT:
            limit = f"of {end.limit:,} tokens " if end.limit else ""
            return (f"It used up its limit {limit}for thinking and writing. Set a higher max_tokens: in the profile of its model on the Model Profiles tab, "
                    f"or in {self.__model_name} LLM Parameters if it uses no profile. {self.__texts.feature} needs about {self.__texts.tokens}.")
        if cause == ReplyCause.FILTER:
            return "The content filter of its service blocked it. Another model may write it."
        if cause == ReplyCause.RATE_LIMIT:
            return "Its service takes no more requests from you right now. You may have reached the limit of a free model."
        if end and cause == ReplyCause.ERROR:
            return f"Its service reported an error{f': {end.error}' if end.error else ''}."
        return "Its service gave no reason. If it happens again, try another model or service."
