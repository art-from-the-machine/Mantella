"""How a story, its people and its versions are written into the requests. The prompts and the answer formats themselves are settings"""
import re
from typing import Any

from src.world_stories.story import TALKED, DriveText, PersonRef, Story, StoryStep, is_among

NOTHING_YET = "Nothing yet. This is a new story."
ENDING_SENTENCE = "Nothing is decided in advance. This is the ending, and it must follow from what has happened."
NOBODY = "nobody"
NEW_MEMORIES = ("These people have new memories. They may or may not have to do with this story, depends on the contents. "
                "Only the person themselves knows what is under their name, unless the memories of others say it too.")

REJECTION = """## Your Last Answer Was Rejected
It was rejected for this reason:
{reason}

Write a new, complete answer in the same format that solves this."""

UNREADABLE = "The answer could not be read. It must be one JSON object with exactly the fields that were asked for."

_HEADING_RE = re.compile(r"^(\s*)(#+)(?=\s)", re.MULTILINE)


def rejection_text(reasons: list[str]) -> str:
    return REJECTION.replace("{reason}", "\n".join(reasons))


def with_smaller_headings(text: str) -> str:
    """Headings inside a bio get two more # signs, and at least four, so they are not mistaken for a part of the prompt or for a person"""
    return _HEADING_RE.sub(lambda match: match.group(1) + "#" * max(4, len(match.group(2)) + 2), text)


def person_text(name: str, bio: str, memories: str) -> str:
    """One person as every request shows them: the whole bio, and everything they remember"""
    parts = [with_smaller_headings(bio.strip())] if bio.strip() else []
    if memories.strip():
        parts.append("Below is a summary of past events:\n" + with_smaller_headings(memories.strip()))
    return f"### {name}\n" + "\n\n".join(parts)


def drives_text(drives: list[DriveText]) -> str:
    return "\n".join(f"- {drive.name}: {drive.sentence}" for drive in drives)


def form_text(story: Story) -> str:
    """The form from the creation of the story, without the first step. One that came from an idea of the player has no drive"""
    lines = [
        f"Main person: {story.main.name}", *([f"Drive: {story.drive.name} ({story.drive.sentence})"] if not story.idea else []), f"What has happened: {story.just_happened}",
        f"Goal: {story.goal}", f"Reason: {story.reason}", f"What they lose if they fail: {story.loses_if_fails}", f"What makes it hard: {story.obstacle}",
        f"Why there is no easy way out: {story.why_no_easy_way_out}", "The others:",
    ]
    for other in story.others:
        lines += ["", other.person.name, f"- What they want: {other.wants}", f"- Their part in the story: {other.part_in_story}"]
    return "\n".join(lines)


def step_result_text(number: int, step: StoryStep) -> str:
    if number == 1:
        return "The beginning"
    return step.result_sentence or ENDING_SENTENCE


def steps_text(steps: list[StoryStep], player_name: str) -> str:
    """Everything that has happened. If somebody waited for the player in vain after a step, this follows it. Otherwise the old promise would still
    be in people's memories, and they would wait again and again. After the last one, since_last_step_text says it. Whoever has met the player or
    talked to them as expected follows every step"""
    texts: list[str] = []
    for number, step in enumerate(steps, start=1):
        text = f"Step {number}, Day {step.day}\nHow it turned out: {step_result_text(number, step)}\nWhat happened: {step.what_happens}"
        afterwards = [waited_in_vain_text(waiting.names, waiting.where, player_name) for waiting in step.missed_waitings] if number < len(steps) else []
        afterwards += have_talked_texts(step, player_name)
        if afterwards:
            text += f"\nAfterwards: {' '.join(afterwards)}"
        texts.append(text)
    return "\n\n".join(texts)


def have_talked_texts(step: StoryStep, player_name: str) -> list[str]:
    """Who has met the player after waiting for them, and who has talked to them after wanting to. Not what was said: that is in people's memories"""
    texts: list[str] = []
    met: list[PersonRef] = []
    for waiting in step.waitings:
        if waiting.end is None or waiting.how_it_ended != TALKED:
            continue
        there = [waiter.person for waiter in waiting.people if waiter.has_talked] or [waiter.person for waiter in waiting.people] # Not in an older file
        met += there
        waited = f"{names_text(waiting.names)} waited for {player_name}{f' {waiting.where}' if waiting.where else ''}"
        if any(name not in [person.name for person in there] for name in waiting.names): # One of them is enough
            texts.append(f"{waited}. {names_text([*(person.name for person in there), player_name])} met and talked on Day {waiting.end.day}.")
        else:
            texts.append(f"{waited}, and they met and talked on Day {waiting.end.day}.")
    talked: dict[int, list[str]] = {}
    for wants in step.wants_to_talk:
        if wants.talked_day is not None and not is_among(wants.person, met):
            talked.setdefault(wants.talked_day, []).append(wants.person.name)
    return texts + [f"{names_text(names)} wanted to talk to {player_name}, and they talked on Day {day}." for day, names in talked.items()]


def names_text(names: list[str], most: int | None = None) -> str:
    """"Jon", "Jon and Idolaf", or "Jon, Idolaf and Brenuin"

    Args:
        most: with more names than this, it says how many others there are instead of the last ones: "Jon, Idolaf and 2 others"
    """
    if most is not None and len(names) > most:
        names = [*names[:most - 1], f"{len(names) - most + 1} others"]
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def waited_in_vain_text(names: list[str], where: str, player_name: str) -> str:
    """
    Args:
        where: "at The Bannered Mare", or '' if it isn't known
    """
    return f"{names_text(names)} waited for {player_name}{f' {where}' if where else ''}, but {player_name} did not show up."


def hour_text(hour: int) -> str:
    """As the game writes it: "8 PM", "noon" or "midnight" """
    hour %= 24
    if hour in (0, 12):
        return "noon" if hour else "midnight"
    return f"{hour % 12} {'AM' if hour < 12 else 'PM'}"


def since_last_step_text(could_not_talk: list[str], waited: list[str], new_memories: list[tuple[str, str]], player_name: str) -> str:
    """Who wanted to talk to the player after the last step but has not, who waited for them in vain (waited_in_vain_text), and what the people in
    the story remember since then. It says nothing about how they feel or what they do about it

    Args:
        new_memories: the name of each person and what is new for them
    """
    lines = [f"- {names_text(could_not_talk)} wanted to talk to {player_name}, but could not find {player_name}."] if could_not_talk else []
    lines += [f"- {text}" for text in waited]
    parts = ["\n".join(lines)] if lines else []
    if new_memories:
        parts += [NEW_MEMORIES, *(f"### {name}\n{with_smaller_headings(memories)}" for name, memories in new_memories)]
    return "## Since the Last Step\n" + "\n\n".join(parts) if parts else ""


def changes_text(dead: list[str], followers: list[str], player_name: str, heading: str = "##") -> str:
    """Who has died or is traveling with the player. '' if nobody"""
    lines = [f"- {name} has died. The others in the story know about it." for name in dead]
    lines += [f"- {name} is traveling with {player_name} now, and cannot take part in this step." for name in followers]
    return f"{heading} Who Is Not There Any More\n" + "\n".join(lines) if lines else ""


def places_text(names: list[str]) -> str:
    """The places where somebody can wait for the player, each name exactly as the game writes it"""
    return "\n".join(f"- {name}" for name in names) or "None."


def story_so_far_text(story: Story, steps: list[StoryStep], changes: str, player_name: str) -> str:
    """The form, all steps, and what has changed since then, for the judge. Each heading in changes gets one more #, as they all stand below one of
    the judge's prompt"""
    parts = ["### The Story\n" + form_text(story), "### What Has Happened So Far\n" + steps_text(steps, player_name)]
    return "\n\n".join(parts + ([re.sub(r"^(#+)(?=\s)", r"#\1", changes, flags=re.MULTILINE)] if changes else []))


def creation_task(main_person: str) -> str:
    return f"a new story about {main_person}, each with its first step"


def step_task(step_number: int, this_day: int, days_since: int, planned_result: str) -> str:
    days = f"{days_since} day{'' if days_since == 1 else 's'} after the last step"
    task = f"step {step_number} of the story below, which happens on Day {this_day}, {days}"
    return task + (f' (planned result: "{planned_result}")' if planned_result else "")


def versions_text(versions: list[dict[str, Any]]) -> str:
    """The versions with the numbers 1, 2 and 3. Each one with the names of its fields, as the judge uses them when it fixes something"""
    return "\n\n".join(f"### Version {number}\n{_fields_text(version)}" for number, version in enumerate(versions, start=1))


def _fields_text(version: dict[str, Any]) -> str:
    lines: list[str] = []
    for name, value in version.items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            lines.append(f"{name}:")
            for entry in value:
                lines += [f"{'-' if position == 0 else ' '} {field}: {text}" for position, (field, text) in enumerate(entry.items())]
        else:
            lines.append(f"{name}: {', '.join(value) if isinstance(value, list) else value}")
    return "\n".join(lines)


def tidy(prompt: str) -> str:
    """An empty variable leaves no gap"""
    return re.sub(r"\n{3,}", "\n\n", prompt.replace("\r\n", "\n")).strip()
