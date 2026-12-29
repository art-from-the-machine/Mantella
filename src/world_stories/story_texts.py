"""How a story, its people and its versions are written into the requests. The prompts themselves can be edited by the player;
the answer formats are always added after them, so an edited prompt can't break them.
"""
import re
from typing import Any

from src.world_stories.story import DriveText, Story, StoryStep

NOTHING_YET = "Nothing yet. This is a new story."
ENDING_SENTENCE = "Nothing is decided in advance. This is the ending, and it must follow from what has happened."
NOBODY = "nobody"

FORMAT_START = ("## Answer Format\n"
                "Answer with one JSON object and nothing else. The text in each field below only explains what belongs there. Fill in every field with your own answer instead. "
                "Do not use double quotation marks inside the texts. Write the texts in {language}. ")

CREATION_FORMAT = FORMAT_START + """Leave the names of the fields, the people and the drives exactly as they are given.

{"stories": [
 {"drive": "the drive of this story",
  "just_happened": "the one particular event that has just happened, and with which the story begins",
  "goal": "something specific that the main person can clearly achieve or fail to achieve",
  "reason": "why the main person wants it, from their own life or their own motivation",
  "loses_if_fails": "what is personally at stake for the main person",
  "obstacle": "the real obstacle or conflict that makes the goal hard to get",
  "why_no_easy_way_out": "the simplest solution that common sense suggests, and why it does not work here",
  "others": [
   {"name": "full name",
    "wants": "something this person wants for themselves, which would matter to them even without the main person",
    "part_in_story": "this person's real reason to be involved, how they come to deal with the main person, and what they already know about the matter"}],
  "first_step": "the main person's first attempt to reach the goal, which happens today: where it happens, what happens, and the result, told in full",
  "title": "a few words"},
 the story for the second drive, with the same fields,
 the story for the third drive, with the same fields]}"""

STEP_FORMAT = FORMAT_START + """Leave the names of the fields and the people exactly as they are given. For story_status, write one of the three given answers in English.

{"versions": [
 {"why_now": "what happened earlier that causes this step, who acts because of it, and what they hope to gain",
  "what_happens": "this step: where it happens, what happens, and the result, told in full",
  "story_status": "goes on, goal reached, or goal not reached",
  "people": ["full name of everybody who takes part in this step or learns something from it"]},
 the second version, with the same fields,
 the third version, with the same fields]}"""

JUDGE_FORMAT = FORMAT_START + """Leave the names of the fields and the people exactly as they are given.
In fixed_version, write only the fields that you changed, with the same names as in the version you picked. The drive and the people stay the same. story_status can only change from goal reached to goal not reached, or the other way round. If nothing needs fixing, leave problems and fixed_version empty.

{"pros_and_cons": [
  {"version": "the number of the version",
   "pros": "what is good about this version",
   "cons": "what is weak about this version or does not make sense in it"}],
 "why_best": "what makes this version better than the others",
 "best": "the number of the version you picked",
 "problems": ["things in this version that do not make sense, are not explained, or do not fit what has already happened, and how you fix it"],
 "fixed_version": {"the name of a field that you changed": "the whole new text of this field"},
 "memories": [
  {"name": "full name of somebody who took part in this version or learned something from it",
   "text": "what this person experienced from their pov, in the third person and with names, as a whole paragraph"}],
 "wants_to_talk_to_player": [
   {"name": "usually empty. Only the full name of somebody who has a real reason of their own to talk to {player_name} in private after this step and before the next step, whatever it is",
    "reason": "what this person wants to tell or ask {player_name}, and why. Leave it empty if the name above is empty"}]}"""

WAITING_FORMAT = FORMAT_START + """Leave the names of the fields, the people and the places exactly as they are given.

{"waits_for_player": [
  {"name": "usually empty. Only the full name of somebody who will wait for {player_name} because {player_name} has to be present for what is still to come or agreed to be present. Everybody who waits gets an entry of their own",
   "reason": "why this person waits for {player_name}. Leave it empty if the name above is empty"}],
 "waiting_place": "null, or the place where they will wait, exactly as it is written in the list of places"}"""

REJECTION = """## Your Last Answer Was Rejected
It was rejected for this reason:
{reason}

Write a new, complete answer in the same format that solves this."""

UNREADABLE = "The answer could not be read. It must be one JSON object with exactly the fields that were asked for."

_HEADING_RE = re.compile(r"^(\s*)(#+)(?=\s)", re.MULTILINE)


def answer_format(template: str, language: str, player_name: str = "") -> str:
    return template.replace("{language}", language).replace("{player_name}", player_name)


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
    """The form from the creation of the story, without the first step"""
    lines = [
        f"Main person: {story.main.name}", f"Drive: {story.drive.name} ({story.drive.sentence})", f"What has just happened: {story.just_happened}",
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
    be in people's memories, and they would wait again and again. After the last one, since_last_step_text says it"""
    texts: list[str] = []
    for number, step in enumerate(steps, start=1):
        text = f"Step {number}, Day {step.day}\nHow it turned out: {step_result_text(number, step)}\nWhat happened: {step.what_happens}"
        if number < len(steps) and step.missed_waiting:
            text += f"\nAfterwards: {waited_in_vain_text(step.missed_waiting.names, step.missed_waiting.where, player_name)}"
        texts.append(text)
    return "\n\n".join(texts)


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


def since_last_step_text(could_not_talk: list[str], waited: str, player_name: str) -> str:
    """Who wanted to talk to the player after the last step but has not, and who waited for them in vain (waited_in_vain_text). It says nothing
    about how they feel or what they do about it"""
    lines = [f"- {names_text(could_not_talk)} wanted to talk to {player_name}, but could not find {player_name}."] if could_not_talk else []
    lines += [f"- {waited}"] if waited else []
    return "## Since the Last Step\n" + "\n".join(lines) if lines else ""


def changes_text(dead: list[str], followers: list[str], player_name: str, heading: str = "##") -> str:
    """Who has died or is traveling with the player. '' if nobody"""
    lines = [f"- {name} has died. The others in the story know about it." for name in dead]
    lines += [f"- {name} is traveling with {player_name} now, and cannot take part in this step." for name in followers]
    return f"{heading} Who Is Not There Any More\n" + "\n".join(lines) if lines else ""


def places_text(names: list[str]) -> str:
    """The places where somebody can wait for the player, each name exactly as the game writes it"""
    return "\n".join(f"- {name}" for name in names) or "None."


def story_so_far_text(story: Story, steps: list[StoryStep], changes: str, player_name: str) -> str:
    """The form and all steps, for the judge"""
    parts = ["### The Story\n" + form_text(story), "### What Has Happened So Far\n" + steps_text(steps, player_name)]
    return "\n\n".join(parts + ([changes] if changes else []))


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
