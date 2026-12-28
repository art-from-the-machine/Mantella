"""The line above a memory that comes from a story: '[Story 7, Step 2]'.

The player sees it in the Bio Editor. It is never sent to a language model. This file imports nothing from Mantella,
as everything that reads memories uses it.
"""
import re

MARK_RE = re.compile(r'^\[Story (\d+), Step (\d+)\]$')


def mark_line(story: int, step: int) -> str:
    return f"[Story {story}, Step {step}]"


def read_mark(line: str) -> tuple[int, int] | None:
    """The story and the step a line names, if it is nothing but a mark"""
    match = MARK_RE.match(line.strip())
    return (int(match.group(1)), int(match.group(2))) if match else None


def has_story_mark(block: str) -> bool:
    """Whether a memory comes from a story"""
    return any(read_mark(line) for line in block.split('\n'))


def strip_story_marks(text: str) -> str:
    """The text without the lines that are nothing but a mark"""
    if "[Story " not in text:
        return text
    return '\n'.join(line for line in text.split('\n') if not read_mark(line))
