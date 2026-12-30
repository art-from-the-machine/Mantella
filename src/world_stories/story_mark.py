"""The line above a memory that comes from a story or an event: '[Story 7, Step 2]' or '[Event 12]'. After a step, somebody can wait for the
player in vain, more than once: '[Story 7, Step 2, Waiting 1]'.

The player sees it in the Bio Editor. It is never sent to a language model. This file imports nothing from Mantella,
as everything that reads memories uses it.
"""
import re

MARK_RE = re.compile(r'^\[Story (\d+), Step (\d+)(?:, Waiting (\d+))?\]$')
EVENT_MARK_RE = re.compile(r'^\[Event (\d+)\]$')


def mark_line(story: int, step: int, waiting: int = 0) -> str:
    return f"[Story {story}, Step {step}{f', Waiting {waiting}' if waiting else ''}]"


def event_mark_line(event: int) -> str:
    return f"[Event {event}]"


def read_mark(line: str) -> tuple[int, ...] | None:
    """The numbers a line names, if it is nothing but a mark: story and step, and the third one if it has it"""
    match = MARK_RE.match(line.strip())
    return tuple(int(number) for number in match.groups() if number) if match else None


def read_event_mark(line: str) -> int | None:
    """The event a line names, if it is nothing but a mark"""
    match = EVENT_MARK_RE.match(line.strip())
    return int(match.group(1)) if match else None


def is_mark(line: str) -> bool:
    """Whether a line is nothing but the mark of a story or an event"""
    return read_mark(line) is not None or read_event_mark(line) is not None


def has_story_mark(block: str) -> bool:
    """Whether a memory comes from a story or an event, and not from a conversation"""
    return any(is_mark(line) for line in block.split('\n'))


def strip_story_marks(text: str) -> str:
    """The text without the lines that are nothing but a mark of a story or an event"""
    if "[Story " not in text and "[Event " not in text:
        return text
    return '\n'.join(line for line in text.split('\n') if not is_mark(line))
