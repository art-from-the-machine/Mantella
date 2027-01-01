"""What the player reads on the World tab (HTML): the state at the top, and an open story or event as a text. Nothing here knows about Gradio.

The language models write the texts and the player changes them, so every one of them is escaped.
"""
import re
from html import escape
from typing import TYPE_CHECKING, Any, Callable, Iterable, Sequence

from src.world_stories.story import GONE
from src.world_stories.story_people import HOLD_NAMES

if TYPE_CHECKING:
    from src.ui.world_editing import Action, Editable

YOUR_IDEA = "Your Idea"
NO_TAG = "None" # Exactly the people the player selected take part, so nobody was suggested
NOT_KNOWN = "Not known"
WHAT_EVERYBODY_REMEMBERS = "What everybody remembers"
FORGOTTEN = " (no longer in their memories)"
_DAY_IN_FRONT_RE = re.compile(r"Day (\d+): (.+)", re.DOTALL)
_BOLD_START_RE = re.compile(r"^\*\*(.+?)\*\*")


def day_text(day: int, today: int | None) -> str:
    """"Day 261 (tomorrow)": the number alone says little

    Args:
        today: None if the game has not said it yet
    """
    return f"Day {day}" if today is None else f"Day {day} ({_how_far_away(day - today)})"


def _how_far_away(days: int) -> str:
    near = {-1: "yesterday", 0: "today", 1: "tomorrow"}
    return near.get(days) or (f"in {days} days" if days > 0 else f"{-days} days ago")


def happens_text(day: int, today: int | None, is_waiting: bool) -> str:
    """The day of a step or an event. is_waiting: it is written, but its day has not come yet"""
    return day_text(day, today) + (", has not happened yet" if is_waiting else "")


def tag_text(item: Any) -> str:
    """The tag by which the first suggested people were picked: one they share with the main person, or else that of the whole hold"""
    if not item.may_others_join:
        return NO_TAG
    return NOT_KNOWN if item.tag is None else item.tag or f"{item.hold} (whole hold)"


def beginning(item: Any) -> list[tuple[str, str]]:
    """What a story or an event began with: (label, text)"""
    return [(YOUR_IDEA, item.idea) if item.idea else ("Drive", f"{item.drive.name}: {item.drive.sentence}"), ("Tag", tag_text(item))]


def remembers_name(entry: Any) -> str:
    """The name of somebody who remembers something, and whether they have forgotten it"""
    return entry.person.name + (FORGOTTEN if entry.state == GONE else "")


# --- HTML ---

def _field(name: str, value: str, value_class: str = "world-status-value") -> str:
    """One field of a panel. value: as HTML"""
    return f'<div class="world-status-field"><div class="world-status-name">{name}</div><div class="{value_class}">{value}</div></div>'


def _names(names: Iterable[str]) -> str:
    """Each name on a label of its own"""
    return "".join(f'<span class="world-name">{escape(name)}</span>' for name in names)


def _with_bold_start(line: str) -> str:
    return _BOLD_START_RE.sub(r"<strong>\1</strong>", escape(line))


def header_panel(item: Any, title: str, stands_name: str, stands: str, calls: Iterable[Sequence[str]] = ()) -> str:
    """The top of an open story or event: its title, and under it who is in it, the hold and where it stands, next to each other. Below the panel,
    each on a strip of its own, is what somebody in it wants from the player

    Args:
        title: as HTML (Editable.title)
        stands_name, stands: the last field, which stands out
        calls: the lines of each strip. **Two stars** around the beginning of a line make it bold
    """
    others = [person.name for person in item.people()[1:]]
    fields = [_field("Main person", _names([item.main.name])), *([_field("Also in it", _names(others))] if others else []),
              _field("Hold", escape(HOLD_NAMES.get(item.hold, NOT_KNOWN))), _field(stands_name, f'<span class="world-stands">{escape(stands)}</span>')]
    strips = "".join('<div class="world-notice world-call">' + "".join(f"<div>{_with_bold_start(line)}</div>" for line in lines) + "</div>" for lines in calls)
    return f'<div class="world-header">{title}<div class="world-header-fields">{"".join(fields)}</div></div>{strips}'


def status_panel(world_id: str, today: int | None, last_message: str, warning: str = "", activity: str = "") -> str:
    """The top of the page: which playthrough it shows, which day it is there, and what Mantella did last, next to each other. Under them, each on
    a strip of its own: what keeps the feature from working, and what is being written now

    Args:
        today: None if the game has not said it yet
        last_message: as Mantella has saved it, with its day in front: "Day 12: a story has begun." It is shown as "Yesterday: a story has begun."
            '' if there is nothing to say, which leaves the field out
    """
    message = _DAY_IN_FRONT_RE.match(last_message)
    if message and today is not None:
        last_message = f"{_how_far_away(int(message.group(1)) - today)}: {message.group(2)}"
    panel = _field("Playthrough", escape(world_id)) + (_field("Today in your game", f"Day {today}") if today is not None else "") \
        + (_field("What happened last", escape(last_message[:1].upper() + last_message[1:]), "world-status-news") if last_message else "")
    return f'<div class="world-status">{panel}</div>{notice(warning)}{notice(f"{activity}..." if activity else "", is_warning=False)}'


def notice(text: str, is_warning: bool = True) -> str:
    """One sentence on a strip of its own. '' for none"""
    return f'<div class="world-notice{" world-notice-warning" if is_warning else ""}">{escape(text)}</div>' if text else ""


def paragraphs(text: str) -> str:
    parts = [part.strip() for part in text.replace("\r\n", "\n").split("\n\n")]
    return "".join(f"<p>{escape(part)}</p>".replace("\n", "<br>") for part in parts if part)


def labelled(texts: Iterable[tuple[str, str]]) -> str:
    """Short texts, each under its label

    Args:
        texts: (label, text as HTML)
    """
    return '<dl class="world-texts">' + "".join(f"<dt>{escape(label)}</dt><dd>{text}</dd>" for label, text in texts) + "</dl>"


def about(item: Any, editable: "Editable", keys: Iterable[tuple[str, str]], text_of: Callable[..., tuple[str, str]]) -> str:
    """What a story or an event is about: what it began with, and its texts without the title

    Args:
        keys, text_of: text_keys() and text_of() of the item
    """
    texts = [(field, key, *text_of(item, field, key)) for field, key in keys if field != "title"]
    return labelled([*((label, paragraphs(text)) for label, text in beginning(item)), *((label, editable.text(("text", field, key), text)) for field, key, label, text in texts)])


def memories(editable: "Editable", number: int, entries: Sequence[Any], remove: str) -> str:
    """What everybody remembers of one step, folded, and the button that adds somebody"""
    texts = labelled((remembers_name(entry), editable.text(("memory", number, entry.person.key), entry.text, remove)) for entry in entries) if entries else ""
    return (f'<details class="world-memories" data-fold="{editable.fold_id(f"memories {number}")}"><summary>{WHAT_EVERYBODY_REMEMBERS}</summary>'
            f'<div class="world-memories-inside">{texts}{editable.new_person(number)}</div></details>')


def passage(editable: "Editable", number: int, heading: str, when: str, text: str, entries: Sequence[Any], actions: Iterable["Action"] = (),
            remove: str = "Remove From This Step") -> str:
    """One step of a story, or a whole event

    Args:
        number: of the step. 1 for an event
        heading: '' for none
        actions: the buttons next to the heading
        remove: what the button says that removes somebody from it, next to what they remember
    """
    title = editable.top(f"<h4>{escape(heading)} <span>{escape(when)}</span></h4>", actions) if heading else ""
    return f'<section class="world-passage">{title}{editable.text(("step", number), text)}{memories(editable, number, entries, remove)}</section>'
