"""What the World tab shows: the rows of its tables and its short texts. Nothing here knows about Gradio"""
from typing import Any, Sequence

from src.world_stories.editable_list import EditableList
from src.world_stories.player_talks import Waiting, Wish
from src.world_stories.story import GONE, MAIN_DIED, MAIN_GONE, Meeting, OtherPerson, Story, StoryStep, WaitsForPlayer
from src.world_stories.story_dice import StepResults
from src.world_stories.story_people import HOLD_NAMES
from src.world_stories.story_texts import hour_text, names_text

HOURS_AT_AGREED_TIME = 3 # As in the game's script MantellaMeetings, HOURS_THEY_WAIT
YOUR_IDEA = "Your Idea"
NO_TAG = "None" # Exactly the people the player selected take part, so nobody was suggested
TICKED, NOT_TICKED = "☑", "☐"
OWN = " (added by you)"
DRIVE_HEADERS = ["Use", "Drive", "What it means"]
RESULT_HEADERS = ["Use", "Result", "What the language model is told", "Chance", "Most per story"]
STORY_HEADERS = ["Story", "Main person", "Other people", "Drive", "Tag", "Where", "Where it stands", "Steps"]
TEXT_HEADERS = ["", "Text"]
STEP_HEADERS = ["Step", "Day", "How it turned out", "What happens"]
MEMORY_HEADERS = ["Person", "What they remember"]
FORM_LABELS = {
    "title": "Title", "just_happened": "What has just happened", "goal": "Goal", "reason": "Reason", "loses_if_fails": "What they lose if they fail",
    "obstacle": "What makes it hard", "why_no_easy_way_out": "Why there is no easy way out",
}
OTHER_LABELS = {"wants": "What {name} wants", "part_in_story": "The part of {name}"}


def drive_rows(drives: EditableList) -> list[list[str]]:
    return [[TICKED if item.is_used else NOT_TICKED, item.name + (OWN if item.is_own else ""), item.sentence] for item in drives.items()]


def result_rows(results: StepResults) -> list[list[str]]:
    return [[TICKED if item.is_used else NOT_TICKED, item.name + (OWN if item.is_own else ""), item.sentence, str(item.chance),
             str(item.limit) if item.limit else "No limit"] for item in results.items()]


def _last_day(waits: WaitsForPlayer, days_waits: int) -> int | None:
    """The day on which they stop waiting for the player. None if there is no limit or it isn't known yet"""
    if waits.is_agreed_day:
        return waits.day
    return waits.received_day + days_waits if days_waits and waits.received_day is not None else None


def _until_text(waiting: Sequence[Waiting], days_waits: int) -> str:
    """Until when anybody waits for the player: "until Day 14", or '' if there is no limit or it isn't known yet"""
    days = [_last_day(group.waits, days_waits) for group in waiting]
    return "" if None in days else f"until Day {max(day for day in days if day is not None)}"


def waiting_lines(story: Story, waiting: Waiting, days_waits: int, is_only_one: bool = True) -> list[str]:
    """Who waits for the player at one place, why, and what happens if they don't come

    Args:
        days_waits: Days a Story Waits for You
        is_only_one: nobody else from the story waits somewhere else or at another time
    """
    waits = waiting.waits
    lines: list[str] = []
    if waiting.at_place:
        there = [waiter for waiter in waiting.at_place if not waiter.is_missing]
        names = [waiter.person.name for waiter in there or waiting.at_place]
        where = f" {waits.where}" if waits.where else ""
        if waits.is_agreed_day:
            hour = "" if waits.hour is None else f" at {hour_text(waits.hour)}"
            lines.append(f"**{names_text(names)} will meet you{where} on Day {waits.day}{hour}.**")
        else:
            lines.append(f"**{names_text(names)} {'is' if len(names) == 1 else 'are'} waiting for you{where}.**")
    if with_you := [waiter.person.name for waiter in waiting.present if waiter not in waiting.at_place]:
        lines.append(f"**{names_text(with_you)} {'travels' if len(with_you) == 1 else 'travel'} with you and want{'s' if len(with_you) == 1 else ''} to talk to you.**")
    lines += [f"{waiter.person.name}: {waiter.reason}" for waiter in waiting.present if waiter.reason]
    if missing := [waiter.person.name for waiter in waiting.at_place if waiter.is_missing]:
        lines.append(f"Your game could not find {names_text(missing)}, so they may not be there.")
    what = "they stop waiting" if story.is_over() or not is_only_one else "the story goes on without you"
    come = "come" if waiting.at_place else "talk to them"
    if waits.is_agreed_day:
        lines.append(f"If you don't {come} {'that day' if waits.hour is None else f'within {HOURS_AT_AGREED_TIME} hours'}, {what}.")
    elif not days_waits:
        lines.append(f"They wait until you {come}." if story.is_over() else f"The story waits until you {come}.")
    elif waits.received_day is None:
        lines.append(f"If you don't {come}, {what} {days_waits} day{'' if days_waits == 1 else 's'} after your game has heard of it.")
    else:
        lines.append(f"If you don't {come}, {what} on Day {waits.received_day + days_waits}.")
    return lines


def state_text(story: Story, today: int | None = None, waiting: Sequence[Waiting] = (), days_waits: int = 0, meeting: Meeting | None = None) -> str:
    """Where a story stands, in one line

    Args:
        waiting: who in it waits for the player now
        days_waits: Days a Story Waits for You
        meeting: agreed on with MeetAt, and the story waits for it
    """
    if story.cut_short_day is not None:
        why = {MAIN_DIED: "has died", MAIN_GONE: "is no longer in the game"}.get(story.cut_short_reason, "is not part of stories any more")
        return f"Ended on Day {story.cut_short_day}: {story.main.name} {why}"
    if story.is_over():
        return f"Ended on Day {story.steps[-1].day}"
    later_steps = story.waiting_steps()
    if later_steps:
        return f"Running. Step {story.steps.index(later_steps[0]) + 1} happens on Day {later_steps[0].day}"
    if waiting:
        return f"Running. Waits for you {_until_text(waiting, days_waits)}".rstrip()
    if meeting:
        return f"Running. Waits until {meeting.person.name} has met you at {meeting.place}" + ("" if meeting.day is None else f" on Day {meeting.day}")
    if on_that_day := [agreed.person.name for agreed in story.agreed_days() if agreed.day == story.next_step_day and (today is None or agreed.day > today)]:
        return f"Running. Waits until Day {story.next_step_day}, when {names_text(on_that_day)} will meet you"
    number = len(story.steps) + 1
    ending = ", as the ending" if story.ends_next or number >= story.last_step else ""
    if today is not None and story.next_step_day <= today:
        return f"Running. Step {number} is due now{ending}"
    return f"Running. Step {number} is due on Day {story.next_step_day}{ending}"


def drive_name(item: Any) -> str:
    """What a story or an event began with, in one or two words"""
    return YOUR_IDEA if item.idea else item.drive.name


def drive_text(item: Any) -> str:
    """The same in full, for the header"""
    return f"**{YOUR_IDEA}:** {' '.join(item.idea.split())}" if item.idea else f"**Drive:** {item.drive.name}: {item.drive.sentence}"


def tag_text(story: Story) -> str:
    """The tag by which the first suggested people were picked: one they share with the main person, or else that of the whole hold"""
    if not story.may_others_join:
        return NO_TAG
    return "Not known" if story.tag is None else story.tag or f"{story.hold} (whole hold)"


def others_text(story: Story) -> str:
    return ", ".join(person.name for person in story.people()[1:]) or "Nobody"


def story_rows(stories: list[Story], today: int | None, who_waits: dict[int, list[Waiting]] | None = None, days_waits: int = 0,
               meetings: dict[int, Meeting] | None = None) -> list[list[str]]:
    """
    Args:
        who_waits: the number of a story -> who in it waits for the player now
        meetings: the number of a story -> the meeting it waits for
    """
    return [[story.title, story.main.name, others_text(story), drive_name(story), tag_text(story), HOLD_NAMES.get(story.hold, "Not known"),
             state_text(story, today, (who_waits or {}).get(story.number, []), days_waits, (meetings or {}).get(story.number)), str(len(story.steps))] for story in stories]


def text_keys(story: Story) -> list[tuple[str, str]]:
    """Every text of a story that isn't part of a step: (field, key of the person). The person is '' for the texts about the whole story"""
    return [(field, "") for field in FORM_LABELS] + [(field, other.person.key) for other in story.others for field in OTHER_LABELS]


def other_with(story: Story, key: str) -> OtherPerson | None:
    return next((other for other in story.others if other.person.key == key), None)


def text_of(story: Story, field: str, key: str) -> tuple[str, str]:
    """The label and the content of one of these texts"""
    other = other_with(story, key) if key else None
    if other:
        return OTHER_LABELS[field].format(name=other.person.name), getattr(other, field)
    return FORM_LABELS[field], getattr(story, field)


def text_rows(story: Story) -> list[list[str]]:
    return [list(text_of(story, field, key)) for field, key in text_keys(story)]


def result_name(number: int, step: StoryStep, results: StepResults) -> str:
    if number == 1:
        name = "The beginning"
    elif not step.result_id:
        return "The ending" # The last possible step rolls no dice
    else:
        name = next((item.name for item in results.items() if item.id == step.result_id), step.result_sentence)
    return f"{name} (the ending)" if step.is_ending else name


def step_rows(story: Story, results: StepResults) -> list[list[str]]:
    return [[str(number), f"Day {step.day}" + (" (has not happened yet)" if step.is_waiting else ""), result_name(number, step, results), step.what_happens]
            for number, step in enumerate(story.steps, start=1)]


def memory_rows(step: StoryStep) -> list[list[str]]:
    return [[entry.person.name + (" (no longer in their memories)" if entry.state == GONE else ""), entry.text] for entry in step.memories]


def story_header(story: Story, today: int | None, who_wants_to_talk: list[Wish] | None = None, waiting: Sequence[Waiting] = (), days_waits: int = 0,
                 meeting: Meeting | None = None) -> str:
    lines = [f"**{wish.person.name} wants to talk to you.**" + (f" {wish.reason}" if wish.reason else "") for wish in who_wants_to_talk or []]
    for group in waiting:
        lines += waiting_lines(story, group, days_waits, is_only_one=len(waiting) == 1)
    lines += [f"**{agreed.person.name} has agreed to meet you on Day {agreed.day}.**" for agreed in story.agreed_days()]
    return "\n\n".join([f"### {story.title}\n**{state_text(story, today, waiting, days_waits, meeting)}**", *lines,
                        f"**Main person:** {story.main.name} · **Others:** {others_text(story)} · {drive_text(story)}"])
