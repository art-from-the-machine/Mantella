"""What the World tab shows: the rows of its tables and its short texts. Nothing here knows about Gradio.

How an open story reads is in world_reading.py."""
from typing import Sequence

from src.ui import world_reading as reading
from src.ui.world_editing import Action, Editable
from src.ui.world_reading import day_text
from src.world_stories.editable_list import EditableList
from src.world_stories.player_talks import Waiting, Wish
from src.world_stories.story import MAIN_DIED, MAIN_GONE, Meeting, OtherPerson, Story, StoryStep, WaitsForPlayer
from src.world_stories.story_dice import StepResults
from src.world_stories.story_people import HOLD_NAMES
from src.world_stories.story_texts import hour_text, names_text

HOURS_AT_AGREED_TIME = 3 # As in the game's script MantellaMeetings, HOURS_THEY_WAIT
TICKED, NOT_TICKED = "☑", "☐"
OWN = " (added by you)"
DRIVE_HEADERS = ["Use", "Drive", "What it means"]
RESULT_HEADERS = ["Use", "Result", "What the language model is told", "Chance", "Most per story"]
STORY_HEADERS = ["Story", "Main person", "Hold", "Where it stands"] # The rest is in the open story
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


# --- Who needs the player. today: the day in the game, None if it isn't known ---

def _last_day(waits: WaitsForPlayer, days_waits: int) -> int | None:
    """The day on which they stop waiting for the player. None if there is no limit or it isn't known yet"""
    if waits.is_agreed_day:
        return waits.day
    return waits.received_day + days_waits if days_waits and waits.received_day is not None else None


def _until_text(waiting: Sequence[Waiting], days_waits: int, today: int | None) -> str:
    """Until when anybody waits for the player: "until Day 14 (tomorrow)", or '' if there is no limit or it isn't known yet"""
    days = [_last_day(group.waits, days_waits) for group in waiting]
    return "" if None in days else f"until {day_text(max(day for day in days if day is not None), today)}"


def _who_waits_lines(waiting: Waiting, today: int | None) -> list[str]:
    """Who waits for the player at one place and where, and who of them travels with the player instead"""
    waits, lines = waiting.waits, []
    if waiting.at_place:
        there = [waiter for waiter in waiting.at_place if not waiter.is_missing]
        names = [waiter.person.name for waiter in there or waiting.at_place]
        where = f" {waits.where}" if waits.where else ""
        if waits.is_agreed_day and waits.day is not None:
            hour = "" if waits.hour is None else f" at {hour_text(waits.hour)}"
            lines.append(f"**{names_text(names)} will meet you{where} on {day_text(waits.day, today)}{hour}.**")
        else:
            lines.append(f"**{names_text(names)} {'is' if len(names) == 1 else 'are'} waiting for you{where}.**")
    if with_you := [waiter.person.name for waiter in waiting.present if waiter not in waiting.at_place]:
        lines.append(f"**{names_text(with_you)} {'travels' if len(with_you) == 1 else 'travel'} with you and want{'s' if len(with_you) == 1 else ''} to talk to you.**")
    return lines


def _agreed_lines(story: Story, today: int | None) -> list[str]:
    return [f"**{agreed.person.name} has agreed to meet you on {day_text(agreed.day, today)}.**" for agreed in story.agreed_days()]


def for_you_lines(stories: Sequence[Story], who_wants_to_talk: dict[int, list[Wish]], who_waits: dict[int, list[Waiting]], days_waits: int,
                  meetings: dict[int, Meeting], today: int | None) -> list[str]:
    """Everybody in all stories who needs the player, one line each with the title of the story: first those who wait now, then those who want to
    talk, then those who will meet the player later

    Args:
        who_wants_to_talk, who_waits, meetings: by the number of the story, as in story_rows
    """
    waiting_now, wishes, later = [], [], []
    for story in stories:
        title = f"*{story.title}*"
        for waiting in who_waits.get(story.number, []):
            until = "" if waiting.waits.is_agreed_day else _until_text([waiting], days_waits, today)
            waiting_now.append(" ".join([*_who_waits_lines(waiting, today), *([f"{until[0].upper()}{until[1:]}."] if until else []), title]))
        wishes += [f"**{wish.person.name} wants to talk to you.** {title}" for wish in who_wants_to_talk.get(story.number, [])]
        later += [f"{line} {title}" for line in _agreed_lines(story, today)]
        if meeting := meetings.get(story.number):
            later.append(f"**{meeting.person.name} will meet you at {meeting.place}{'' if meeting.day is None else f' on {day_text(meeting.day, today)}'}.** {title}")
    return [*waiting_now, *wishes, *later]


def waiting_lines(story: Story, waiting: Waiting, days_waits: int, is_only_one: bool = True, today: int | None = None) -> list[str]:
    """Who waits for the player at one place, why, and what happens if they don't come

    Args:
        days_waits: Days a Story Waits for You
        is_only_one: nobody else from the story waits somewhere else or at another time
    """
    waits = waiting.waits
    lines = _who_waits_lines(waiting, today)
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
        lines.append(f"If you don't {come}, {what} on {day_text(waits.received_day + days_waits, today)}.")
    return lines


# --- The list of stories ---

def state_text(story: Story, today: int | None = None, waiting: Sequence[Waiting] = (), days_waits: int = 0, meeting: Meeting | None = None) -> str:
    """Where a story stands, in one line

    Args:
        waiting: who in it waits for the player now
        days_waits: Days a Story Waits for You
        meeting: agreed on with MeetAt, and the story waits for it
    """
    if story.cut_short_day is not None:
        why = {MAIN_DIED: "has died", MAIN_GONE: "is no longer in the game"}.get(story.cut_short_reason, "is not part of stories any more")
        return f"Ended on {day_text(story.cut_short_day, today)}: {story.main.name} {why}"
    if story.is_over():
        return f"Ended on {day_text(story.steps[-1].day, today)}"
    later_steps = story.waiting_steps()
    if later_steps:
        return f"Step {story.steps.index(later_steps[0]) + 1} happens on {day_text(later_steps[0].day, today)}"
    if waiting:
        return f"Waits for you {_until_text(waiting, days_waits, today)}".rstrip()
    if meeting:
        return f"Waits until {meeting.person.name} has met you at {meeting.place}" + ("" if meeting.day is None else f" on {day_text(meeting.day, today)}")
    if on_that_day := [agreed.person.name for agreed in story.agreed_days() if agreed.day == story.next_step_day and (today is None or agreed.day > today)]:
        return f"Waits until {day_text(story.next_step_day, today)}, when {names_text(on_that_day)} will meet you"
    number = len(story.steps) + 1
    ending = ", as the ending" if story.ends_next or number >= story.last_step else ""
    if today is not None and story.next_step_day <= today:
        return f"Step {number} is due now{ending}"
    return f"Step {number} is due on {day_text(story.next_step_day, today)}{ending}"


def story_rows(stories: list[Story], today: int | None, who_waits: dict[int, list[Waiting]] | None = None, days_waits: int = 0,
               meetings: dict[int, Meeting] | None = None) -> list[list[str]]:
    """
    Args:
        who_waits: the number of a story -> who in it waits for the player now
        meetings: the number of a story -> the meeting it waits for
    """
    return [[story.title, story.main.name, HOLD_NAMES.get(story.hold, reading.NOT_KNOWN),
             state_text(story, today, (who_waits or {}).get(story.number, []), days_waits, (meetings or {}).get(story.number))] for story in stories]


# --- The open story ---

def story_header(story: Story, today: int | None, editable: Editable, who_wants_to_talk: list[Wish] | None = None, waiting: Sequence[Waiting] = (),
                 days_waits: int = 0, meeting: Meeting | None = None) -> str:
    """The top of the open story (HTML), with who in it needs the player"""
    wishes = [[f"**{wish.person.name} wants to talk to you.**" + (f" {wish.reason}" if wish.reason else "")] for wish in who_wants_to_talk or []]
    waits = [waiting_lines(story, group, days_waits, len(waiting) == 1, today) for group in waiting]
    return reading.header_panel(story, editable.title(story.title, _story_actions(story)), "Where it stands", state_text(story, today, waiting, days_waits, meeting),
                                [*wishes, *waits, *([line] for line in _agreed_lines(story, today))])


def _story_actions(story: Story) -> list[Action]:
    """The buttons for the whole story"""
    next_step = len(story.steps) + 1
    is_open_ended = not story.is_fully_written() and not story.ends_next and next_step < story.last_step
    end = [Action(("end",), "End This Story", f"Make step {next_step} the ending?", "Yes")] if is_open_ended else []
    return [*end, Action(("delete",), "Delete", "Delete this story, and everybody's memories of it? It can't be brought back.", "Delete")]


def _step_actions(story: Story, number: int) -> list[Action]:
    """The buttons for one step. What comes after it is deleted by each of them"""
    first, last = number + 1, len(story.steps)
    later = "" if number == last else f"step {last}" if first == last else f"steps {first} {'and' if first + 1 == last else 'to'} {last}"
    question = f"Write a different version of step {number}?" if number > 1 else f"Write a whole new story for the same people{', from the same idea' if story.idea else ''}?"
    again = Action(("again", number), "Write Again", question + (f" This deletes {later}." if later else ""), "Write Again", is_written=True)
    if not later:
        return [again]
    return [Action(("rewind", number), "Rewind to Here", f"Delete {later}, and go on from step {number}? {'It' if first == last else 'They'} can't be brought back.", "Delete"), again]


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


def result_name(number: int, step: StoryStep, results: StepResults) -> str:
    if number == 1:
        name = "The beginning"
    elif not step.result_id:
        return "The ending" # The last possible step rolls no dice
    else:
        name = next((item.name for item in results.items() if item.id == step.result_id), step.result_sentence)
    return f"{name} (the ending)" if step.is_ending else name


def story_text(story: Story, today: int | None, results: StepResults, editable: Editable) -> str:
    """The whole story to read, one step below the other (HTML)"""
    return "".join(reading.passage(editable, number, f"Step {number} · {result_name(number, step, results)}", reading.happens_text(step.day, today, step.is_waiting),
                                   step.what_happens, step.memories, _step_actions(story, number)) for number, step in enumerate(story.steps, start=1))
