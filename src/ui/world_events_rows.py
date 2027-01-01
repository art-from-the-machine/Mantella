"""What the World tab shows about events: the rows of its list and its short texts. Nothing here knows about Gradio"""
from src.ui import world_reading as reading
from src.ui.world_editing import Action, Editable
from src.world_events.event import Event
from src.world_stories.story import OtherPerson
from src.world_stories.story_people import HOLD_NAMES

EVENT_HEADERS = ["Event", "Main person", "Hold", "Day"] # The rest is in the open event
FORM_LABELS = {
    "title": "Title", "just_happened": "What has just happened", "goal": "Goal", "reason": "Reason", "loses_if_fails": "What they lose if they fail",
    "obstacle": "What makes it hard", "why_no_easy_way_out": "Why there is no easy way out",
}
OTHER_LABELS = {"wants": "What {name} wants", "part_in_story": "The part of {name}"}


def event_rows(events: list[Event], today: int | None) -> list[list[str]]:
    """today: the day in the game. None if it isn't known"""
    return [[event.title, event.main.name, HOLD_NAMES.get(event.hold, reading.NOT_KNOWN), reading.happens_text(event.day, today, event.is_waiting)] for event in events]


def event_header(event: Event, today: int | None, editable: Editable) -> str:
    """The top of the open event (HTML)"""
    begins_with = "the same idea" if event.idea else "the same drives"
    actions = [Action(("again",), "Write Again", f"Write a different event with {event.main.name} and {begins_with}? It replaces this one, also in everybody's memories.", "Write Again", is_written=True),
               Action(("delete",), "Delete", "Delete this event, and everybody's memories of it? It can't be brought back.", "Delete")]
    return reading.header_panel(event, editable.title(event.title, actions), "Day", reading.happens_text(event.day, today, event.is_waiting))


def event_text(event: Event, editable: Editable) -> str:
    """The whole event to read (HTML)"""
    return reading.passage(editable, 1, "", "", event.what_happens, event.memories, remove="Remove From This Event")


def text_keys(event: Event) -> list[tuple[str, str]]:
    """Every text of an event besides what happens in it: (field, key of the person). The person is '' for the texts about the whole event"""
    return [(field, "") for field in FORM_LABELS] + [(field, other.person.key) for other in event.others for field in OTHER_LABELS]


def other_with(event: Event, key: str) -> OtherPerson | None:
    return next((other for other in event.others if other.person.key == key), None)


def text_of(event: Event, field: str, key: str) -> tuple[str, str]:
    """The label and the content of one of these texts"""
    other = other_with(event, key) if key else None
    if other:
        return OTHER_LABELS[field].format(name=other.person.name), getattr(other, field)
    return FORM_LABELS[field], getattr(event, field)
