"""World Events on the World tab (world_page.py): the events with their buttons, and its drives. Built like World Stories.

The rows and texts it shows come from world_events_rows.py, and how an open event reads from world_reading.py. What the buttons do is in src/world_events.
"""
import time
from typing import Any, Callable, Generator, Iterator, Sequence

import gradio as gr
import pandas as pd

from src.config.config_loader import ConfigLoader
from src.config.definitions.game_definitions import GameEnum
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.ui import world_events_rows as rows
from src.ui import world_reading as reading
from src.ui import world_stories_page as shared
from src.ui.world_editing import EDITABLE, HINT as EDIT_HINT, TAKE_EDIT_JS, Changed, Edit, Editable
from src.ui.world_start_fields import StartFields
from src.ui.world_stories_rows import DRIVE_HEADERS, drive_rows
from src.world_events.event import Event
from src.world_events.event_context import EventDrives
from src.world_events.event_editor import OTHER_FIELDS, EventEditor
from src.world_events.world_events import WorldEvents
from src.world_stories.daily_work import Job
from src.world_stories.editable_list import ChangeRefused
from src.world_stories.story import PersonRef
from src.world_stories.story_tables import StoryTables, TableFolders

log = get_topic_logger(LogTopic.WORLD_EVENTS)

CLICK_AN_EVENT = "Click an event to read it."
NO_EVENTS = "No events yet in this playthrough. They happen by themselves while you play, if **Enable World Events** is on."


def find_world_events() -> WorldEvents | None:
    """The running one. None while Mantella is still loading"""
    from src.ui import settings_ui_constructor as sui
    return getattr(getattr(sui, "_game_manager_ref", None), "world_events", None)


def needed_world_events(config: ConfigLoader) -> WorldEvents:
    """The running one, with the settings as they are on the page now"""
    world_events = find_world_events()
    if world_events is None:
        raise ChangeRefused(shared.STILL_LOADING)
    config.sync_world_events_settings_from_definitions()
    return world_events


def start_event_messages(config: ConfigLoader, about: PersonRef | None = None, tag: str = "") -> Iterator[str]:
    """For the buttons in the Bio Editor and the Tag Editor: starts an event, and says how it is going"""
    try:
        world_events = needed_world_events(config)
        yield from shared.follow(world_events.start_event(shared.current_world_id(world_events), about, tag))
    except ChangeRefused as e:
        yield str(e)
    except Exception as e:
        log.error(f"The event could not be started: {e}", exc_info=True)
        yield f"The event could not be started: {e}"


class EventsSection:
    """The list of events, or the one that is open in place of it, and the buttons"""
    OUTPUTS = 12 # How many values show() returns
    MESSAGES = (3, 8) # Which of them are the message: above the list, and in the open event

    def __init__(self, config: ConfigLoader):
        self.__config = config

    # --- What is shown. show() returns the values of outputs() ---

    @staticmethod
    def __world_id() -> str:
        """The playthrough that was played last. '' while Mantella is still loading"""
        world_events = find_world_events()
        return shared.current_world_id(world_events) if world_events else ""

    @staticmethod
    def __read(world_id: str, number: int) -> tuple[WorldEvents | None, list[Event], Event | None]:
        world_events = find_world_events()
        if world_events is None:
            return None, [], None
        editor = EventEditor(world_events)
        return world_events, editor.events(world_id), editor.event(world_id, number) if number else None

    def show(self, number: int = 0, message: str = "", changed: Changed | None = None, open_item: shared.OpenItem | None = None, world_id: str = "") -> list[Any]:
        """
        Args:
            number: the event that is open. 0 for none
            changed: what the player has just changed. The message is then next to it, instead of above the open event
            open_item: what the browser window has shown so far. If that was another playthrough, the number is from there, so the list is shown
            world_id: the playthrough. '' for the one that was played last
        """
        world_id = world_id or self.__world_id()
        if open_item and open_item.move_to(world_id):
            number, message, changed = 0, shared.OTHER_PLAYTHROUGH, None
        world_events, events, event = self.__read(world_id, number)
        editable = Editable("event", number, changed)
        today = None
        if world_events is None:
            status = reading.notice(shared.STILL_LOADING)
        else:
            editor = EventEditor(world_events)
            today = editor.today(world_id)
            last = editor.last_message(world_id) or shared.NOTHING_YET
            status = reading.status_panel(world_id, today, last if world_events.is_news(last) else "", activity=world_events.activity)
        header = rows.event_header(event, today, editable) if event else ""
        text = rows.event_text(event, editable) if event else ""
        about = reading.about(event, editable, rows.text_keys(event), rows.text_of) if event else ""
        return [
            status,
            gr.update(value=pd.DataFrame(rows.event_rows(events, today), columns=rows.EVENT_HEADERS), visible=bool(events)),
            CLICK_AN_EVENT if events else NO_EVENTS,
            message,
            event.number if event else 0,
            gr.update(visible=event is None), # Everything besides the open event
            gr.update(visible=event is not None),
            header,
            editable.message_above(message), # The same one, in the open event
            text, about,
            [other.number for other in events], # In the rows of the list, for on_event
        ]

    def __change(self, world_id: str, change: Callable[[WorldEvents, str], str | None]) -> tuple[str, bool]:
        """Runs a change without a request. Returns what to tell the player, and whether it was refused or has failed"""
        try:
            return change(needed_world_events(self.__config), world_id) or "Saved.", False
        except ChangeRefused as e:
            return str(e), True
        except Exception as e:
            log.error(f"The event could not be changed: {e}", exc_info=True)
            return f"The event could not be changed: {e}", True

    def __follow(self, number: int, start: Callable[[WorldEvents, str], Job], open_item: shared.OpenItem | None, what: tuple[Any, ...] = ()) -> Generator[list[Any], None, bool]:
        """Starts something that is written in the background, and shows it as soon as it is there. Returns whether it was written

        Args:
            open_item: what the player has opened in the meantime stays open. None for what was open at the start
            what: the button in the event that started it (Action), which then says how it is going. () for Start an Event
        """
        now, world_id = open_item or shared.OpenItem(), self.__world_id()
        if now.is_from_another(world_id):
            yield self.show(open_item=now)
            return False
        now.world_id, now.number = world_id, number
        now.deleted.discard(number)

        def page(text: str, look: str, has_failed: bool = False) -> list[Any]:
            message = f"{look}{text}{look}"
            return now.page_about(world_id, number,
                                  lambda open_now: self.show(open_now, message, Changed(what, text, has_failed) if what and open_now == number else None, world_id=world_id),
                                  message, self.MESSAGES, self.OUTPUTS)
        try:
            world_events = needed_world_events(self.__config)
            job = start(world_events, world_id)
        except ChangeRefused as e:
            yield page(str(e), "**", has_failed=True)
            return False
        shown: tuple[Any, ...] | None = None
        while not job.is_done and number not in now.deleted:
            state = (job.message, world_events.activity)
            if state != shown and not now.is_another_open(number): # Otherwise, a text the player is typing would be emptied every second
                shown = state
                yield page(job.message, "*")
            time.sleep(shared.SECONDS_BETWEEN_LOOKS)
        yield page(job.message, "**" if job.has_failed else "", job.has_failed) # Also after a deletion: at the end, Gradio sends the last page again
        return not job.has_failed

    # --- What the player picks ---

    def refresh(self, number: int, open_item: shared.OpenItem) -> list[Any]:
        """Brings the page up to date, with the same event open"""
        return self.show(number, open_item=open_item)

    def on_event(self, numbers: list[int], open_item: shared.OpenItem, event: gr.SelectData) -> list[Any]:
        open_item.remember(shared.number_in_row(numbers, event.index[0]))
        return self.show(open_item.number, open_item=open_item)

    def go_back(self, open_item: shared.OpenItem) -> list[Any]:
        open_item.remember(0)
        return self.show(open_item=open_item)

    # --- The buttons ---

    def start_event(self, number: int, main: str | None = None, others: list[str] | None = None, idea: str = "", tag: str | None = None,
                    open_item: shared.OpenItem | None = None) -> Iterator[list[Any]]:
        """The arguments after the number are the fields below the button (StartFields). After the values of outputs(), it returns what was
        written from them, or None if it isn't written (yet)"""
        def start(world_events: WorldEvents, world_id: str) -> Job:
            chosen = StartFields.read(world_events, main, others, idea, tag)
            return world_events.start_event(world_id, chosen.about, chosen.tag, chosen.others, chosen.idea)
        yield from shared.following(self.__follow(number, start, open_item), StartFields.as_entered(main, others, idea, tag))

    # --- Changing an event where it is read. sent: as Edit.read needs it ---

    def event_again(self, sent: str, open_item: shared.OpenItem | None = None) -> Iterator[list[Any]]:
        edit = Edit.read(sent)
        yield from self.__follow(edit.number, lambda events, world_id: events.write_event_again(world_id, edit.number), open_item, edit.what)

    def save_event_edit(self, sent: str, open_item: shared.OpenItem | None = None) -> list[Any]:
        """The player has changed a text, or used a button in the event. The answer appears next to it. An event has only one step"""
        world_id_now = self.__world_id()
        if open_item and open_item.is_from_another(world_id_now):
            return self.show(open_item=open_item)
        edit = Edit.read(sent)

        def change(world_events: WorldEvents, world_id: str) -> str | None:
            editor = EventEditor(world_events)
            kind, *which = edit.what
            if kind == "delete":
                return world_events.delete_event(world_id, edit.number)
            if kind == "add":
                return f"{editor.add_person(world_id, edit.number, edit.name, edit.text)} is part of this event now."
            if kind == "text":
                return self.__save_text(editor, world_id, edit, *which)
            if kind == "step":
                return editor.change_text(world_id, edit.number, "what_happens", edit.text)
            person = self.__person(world_events, world_id, edit.number, which[1])
            if not edit.is_removed:
                return editor.change_memory(world_id, edit.number, person, edit.text)
            editor.remove_person(world_id, edit.number, person)
            return f"{person.name} remembers nothing of this event any more."
        message, has_failed = self.__change(world_id_now, change)
        if not has_failed and edit.what[0] == "delete" and open_item:
            open_item.delete(edit.number)
        # Who was removed has no text any more, so the button that adds somebody says it
        where = ("add", edit.what[1]) if edit.is_removed and not has_failed else edit.what
        return self.show(edit.number, message, Changed(where, message, has_failed), open_item)

    @staticmethod
    def __save_text(editor: EventEditor, world_id: str, edit: Edit, field: str, key: str) -> None:
        """One of the texts about the whole event, or about one person in it"""
        if field == "title":
            editor.change_title(world_id, edit.number, edit.text)
        elif field in OTHER_FIELDS:
            event = editor.event(world_id, edit.number)
            other = rows.other_with(event, key) if event else None
            if other is None:
                raise ChangeRefused("This person is no longer part of the event.")
            editor.change_other(world_id, edit.number, other.person, field, edit.text)
        else:
            editor.change_text(world_id, edit.number, field, edit.text)

    @staticmethod
    def __person(world_events: WorldEvents, world_id: str, number: int, key: str) -> PersonRef:
        event = EventEditor(world_events).event(world_id, number)
        person = next((entry.person for entry in (event.memories if event else []) if entry.person.key == key), None)
        if person is None:
            raise ChangeRefused("This person is no longer part of this event.")
        return person

    # --- The page ---

    def build(self, tabs: Sequence[gr.Tab], draw_around: shared.DrawAround) -> None:
        """
        Args:
            tabs: opening one of these brings the section up to date
            draw_around: draws the switch and the settings of World Events around the list
        """
        start_fields = StartFields("event", find_world_events)

        def draw_list() -> tuple[Any, ...]:
            status = gr.HTML()
            hint, refresh = shared.draw_list_top()
            events = gr.Dataframe(headers=rows.EVENT_HEADERS, datatype=["str"] * len(rows.EVENT_HEADERS), col_count=(len(rows.EVENT_HEADERS), "fixed"), interactive=False, wrap=True,
                                  height=shared.LIST_HEIGHT, visible=False, label="Events", column_widths=["34%", "22%", "18%", "26%"], elem_classes=["mantella-quiet-table", "world-list"])
            message = gr.Markdown()
            with gr.Accordion("Start an event yourself", open=False):
                who = start_fields.build()
                start = gr.Button("Start an Event", variant="primary", size="sm", elem_classes="world-small-button")
            return status, start, refresh, who, message, hint, events

        with gr.Column() as overview: # Hidden while an event is open
            status, start, refresh, (start_inputs, refresh_lists, lists_shown, lists), message, hint, events = shared.drawn_inside(draw_around, draw_list)
            build_event_lists(self.__config)
        number = gr.State(0)
        numbers = gr.State([]) # Of the events in the rows of the list
        open_item = gr.State(shared.OpenItem())
        with gr.Column(visible=False, elem_classes="world-open") as event_box:
            back = gr.Button("← Back to All Events", variant="secondary", size="sm", elem_classes="world-small-button")
            header = gr.HTML(elem_classes=EDITABLE) # With the title
            event_message = gr.Markdown()
            gr.Markdown(EDIT_HINT, elem_classes="world-edit-intro")
            text = gr.HTML(elem_classes=EDITABLE)
            with gr.Accordion("What the event is about", open=False, elem_classes="world-about"):
                about = gr.HTML(elem_classes=EDITABLE)
            sent, save_edit, again = shared.draw_unseen_buttons("event")

        outputs = [status, events, hint, message, number, overview, event_box, header, event_message, text, about, numbers]
        quiet: dict[str, Any] = {"outputs": outputs, "show_progress": "hidden"}
        refresh.click(self.refresh, inputs=[number, open_item], **quiet).then(refresh_lists, inputs=lists_shown, outputs=lists, show_progress="hidden")
        shared.load_early(self.refresh, [number, open_item], outputs)
        for tab in tabs:
            tab.select(self.refresh, inputs=[number, open_item], **quiet)
            tab.select(refresh_lists, inputs=lists_shown, outputs=lists, show_progress="hidden")
        written = gr.State(None) # What the fields said when the last event was started. None if it was not written
        start.click(self.start_event, inputs=[number, *start_inputs, open_item], outputs=[*outputs, written], show_progress="hidden", **shared.WRITING).then(
            start_fields.empty, inputs=[written, *start_inputs], outputs=start_inputs, show_progress="hidden")
        events.select(self.on_event, inputs=[numbers, open_item], **quiet)
        back.click(self.go_back, inputs=[open_item], **quiet)
        save_edit.click(self.save_event_edit, inputs=[sent, open_item], js=TAKE_EDIT_JS, **quiet)
        again.click(self.event_again, inputs=[sent, open_item], js=TAKE_EDIT_JS, **shared.WRITING, **quiet)


def build_world_events_page(config: ConfigLoader, draw_around: shared.DrawAround, *tabs: gr.Tab) -> None:
    """World Events: what is going on, its settings and its drives, or the open event in place of all this

    Args:
        draw_around: draws the switch and the settings around what it is given
        tabs: opening one of these brings the page up to date
    """
    if config.game.base_game == GameEnum.FALLOUT4:
        draw_around(lambda: gr.Markdown("World Events works in Skyrim only."))
        return
    EventsSection(config).build(tabs, draw_around)


def build_event_lists(config: ConfigLoader) -> None:
    """The list new events are drawn from, folded"""
    with gr.Accordion("Drives for Events: Why Somebody Acts", open=False):
        gr.Markdown("Every event draws three of these, unless it begins with your idea, and the Writer invents one event for each. The best one is used. What you change here doesn't change the drives for stories.")
        shared.ListSection(EventDrives(StoryTables(TableFolders.from_config(config))), DRIVE_HEADERS, drive_rows, "Drive").build()
