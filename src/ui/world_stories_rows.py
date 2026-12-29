"""What the World tab shows: the rows of its tables and its short texts. Nothing here knows about Gradio"""
from src.world_stories.editable_list import EditableList
from src.world_stories.player_talks import Wish
from src.world_stories.story import GOAL_REACHED, GONE, MAIN_DIED, MAIN_GONE, OtherPerson, Story, StoryStep
from src.world_stories.story_dice import StepResults
from src.world_stories.story_people import HOLD_NAMES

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


def state_text(story: Story, today: int | None = None) -> str:
    """Where a story stands, in one line"""
    if story.cut_short_day is not None:
        why = {MAIN_DIED: "has died", MAIN_GONE: "is no longer in the game"}.get(story.cut_short_reason, "is not part of stories any more")
        return f"Ended on Day {story.cut_short_day}: {story.main.name} {why}"
    if story.is_over():
        return f"Ended on Day {story.steps[-1].day}: {'goal reached' if story.steps[-1].status == GOAL_REACHED else 'goal not reached'}"
    waiting = story.waiting_steps()
    if waiting:
        return f"Running. Step {story.steps.index(waiting[0]) + 1} happens on Day {waiting[0].day}"
    number = len(story.steps) + 1
    ending = ", as the ending" if story.ends_next or number >= story.last_step else ""
    if today is not None and story.next_step_day <= today:
        return f"Running. Step {number} is due now{ending}"
    return f"Running. Step {number} is due on Day {story.next_step_day}{ending}"


def tag_text(story: Story) -> str:
    """The tag by which the first suggested people were picked: one they share with the main person, or else that of the whole hold"""
    return "Not known" if story.tag is None else story.tag or f"{story.hold} (whole hold)"


def others_text(story: Story) -> str:
    return ", ".join(person.name for person in story.people()[1:]) or "Nobody"


def story_rows(stories: list[Story], today: int | None) -> list[list[str]]:
    return [[story.title, story.main.name, others_text(story), story.drive.name, tag_text(story), HOLD_NAMES.get(story.hold, "Not known"), state_text(story, today),
             str(len(story.steps))] for story in stories]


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
        name = "The ending" # The last possible step rolls no dice
    else:
        name = next((item.name for item in results.items() if item.id == step.result_id), step.result_sentence)
    if step.is_ending:
        name += f" ({step.status})"
    return name


def step_rows(story: Story, results: StepResults) -> list[list[str]]:
    return [[str(number), f"Day {step.day}" + (" (has not happened yet)" if step.is_waiting else ""), result_name(number, step, results), step.what_happens]
            for number, step in enumerate(story.steps, start=1)]


def memory_rows(step: StoryStep) -> list[list[str]]:
    return [[entry.person.name + (" (no longer in their memories)" if entry.state == GONE else ""), entry.text] for entry in step.memories]


def story_header(story: Story, today: int | None, who_wants_to_talk: list[Wish] | None = None) -> str:
    drive = f"{story.drive.name}: {story.drive.sentence}"
    lines = [f"**{wish.person.name} wants to talk to you.**" + (f" {wish.reason}" if wish.reason else "") for wish in who_wants_to_talk or []]
    return "\n\n".join([f"### {story.title}\n**{state_text(story, today)}**", *lines,
                        f"**Main person:** {story.main.name} · **Others:** {others_text(story)} · **Drive:** {drive}"])
