"""What the World tab shows about events: the rows of its tables and its short texts. Nothing here knows about Gradio"""
from src.ui.world_stories_rows import NO_TAG, drive_name, drive_text
from src.world_events.event import Event
from src.world_stories.story import GONE, OtherPerson
from src.world_stories.story_people import HOLD_NAMES

EVENT_HEADERS = ["Event", "Day", "Main person", "Other people", "Drive", "Tag", "Where", "Status"]
FORM_LABELS = {
    "title": "Title", "just_happened": "What has just happened", "goal": "Goal", "reason": "Reason", "loses_if_fails": "What they lose if they fail",
    "obstacle": "What makes it hard", "why_no_easy_way_out": "Why there is no easy way out",
}
OTHER_LABELS = {"wants": "What {name} wants", "part_in_story": "The part of {name}"}


def status_text(event: Event) -> str:
    return "Has not happened yet" if event.is_waiting else "Has happened"


def tag_text(event: Event) -> str:
    """The tag by which the suggested people were picked: one they share with the main person, or else that of the whole hold"""
    if not event.may_others_join:
        return NO_TAG
    return "Not known" if event.tag is None else event.tag or f"{event.hold} (whole hold)"


def others_text(event: Event) -> str:
    return ", ".join(person.name for person in event.people()[1:]) or "Nobody"


def event_rows(events: list[Event]) -> list[list[str]]:
    return [[event.title, f"Day {event.day}", event.main.name, others_text(event), drive_name(event), tag_text(event), HOLD_NAMES.get(event.hold, "Not known"), status_text(event)]
            for event in events]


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


def text_rows(event: Event) -> list[list[str]]:
    return [list(text_of(event, field, key)) for field, key in text_keys(event)]


def memory_rows(event: Event) -> list[list[str]]:
    return [[entry.person.name + (" (no longer in their memories)" if entry.state == GONE else ""), entry.text] for entry in event.memories]


def event_header(event: Event) -> str:
    return f"### {event.title}\n**Day {event.day}: {status_text(event)}**\n\n**Main person:** {event.main.name} · **Others:** {others_text(event)} · {drive_text(event)}"
