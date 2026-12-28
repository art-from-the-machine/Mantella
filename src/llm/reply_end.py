"""How a reply of a language model ended, as far as its service says so"""
from dataclasses import dataclass
from enum import Enum
from typing import Any


class ReplyCause(Enum):
    COMPLETE = "complete"
    LIMIT = "limit" # The model used up the tokens it was allowed, thinking included
    FILTER = "filter"
    RATE_LIMIT = "rate limit"
    ERROR = "error" # The service reported an error inside its answer
    UNKNOWN = "unknown"


_CAUSES = {"stop": ReplyCause.COMPLETE, "length": ReplyCause.LIMIT, "content_filter": ReplyCause.FILTER, "error": ReplyCause.ERROR}


@dataclass(frozen=True)
class ReplyEnd:
    cause: ReplyCause = ReplyCause.UNKNOWN
    finish_reason: str = "" # As the service calls it
    limit: int | None = None # max_tokens of the request
    used: int | None = None # Tokens, thinking included
    used_for_thinking: int | None = None
    error: str = ""

    @staticmethod
    def of(completion: Any, request_params: dict[str, Any]) -> "ReplyEnd":
        """Args:
            completion: what the service answered. Services leave out much of it, so nothing is taken for granted
        """
        choices = _field(completion, "choices")
        choice = choices[0] if isinstance(choices, list) and choices else None
        usage = _field(completion, "usage")
        finish_reason = _field(choice, "finish_reason")
        finish_reason = finish_reason if isinstance(finish_reason, str) else ""
        limit = _number(request_params.get("max_tokens")) or _number(request_params.get("max_completion_tokens"))
        used = _number(_field(usage, "completion_tokens"))
        error = _error_text(_field(choice, "error")) or _error_text(_field(completion, "error")) # Where OpenRouter puts it
        cause = _CAUSES.get(finish_reason, ReplyCause.UNKNOWN)
        if error:
            cause = ReplyCause.ERROR
        elif limit and used and used >= limit: # Some services call this a normal end
            cause = ReplyCause.LIMIT
        return ReplyEnd(cause, finish_reason, limit, used, _number(_field(_field(usage, "completion_tokens_details"), "reasoning_tokens")), error)

    def __str__(self) -> str:
        """For the log"""
        parts = [f"finish reason: {self.finish_reason or 'none given'}"]
        if self.cause == ReplyCause.RATE_LIMIT:
            parts = ["rate limited"]
        if self.error:
            parts.append(f"error: {self.error}")
        if self.used is not None:
            parts.append(f"tokens used: {self.used}" + (f", {self.used_for_thinking} of them for thinking" if self.used_for_thinking else ""))
        if self.limit is not None:
            parts.append(f"limit (max_tokens): {self.limit}")
        return "; ".join(parts)


def _field(part: Any, name: str) -> Any:
    """None if it is missing. The library leaves some parts of an answer as they came, as a dict"""
    return part.get(name) if isinstance(part, dict) else getattr(part, name, None)


def _number(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _error_text(error: Any) -> str:
    if isinstance(error, dict):
        error = error.get("message") or error.get("code")
    return str(error).strip()[:300].rstrip(".") if isinstance(error, (str, int)) and error else ""
