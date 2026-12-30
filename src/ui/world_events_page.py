"""World Events on the World tab, below its settings: its drives, and the events with their buttons.

The rows and texts it shows come from world_events_rows.py. What the buttons do is in src/world_events.
"""
import time
from typing import Any, Callable, Generator, Iterator

import gradio as gr
import pandas as pd

from src.config.config_loader import ConfigLoader
from src.config.definitions.game_definitions import GameEnum
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.ui import world_events_rows as rows
from src.ui import world_stories_page as shared
from src.ui.world_start_fields import StartFields
from src.ui.world_stories_rows import DRIVE_HEADERS, MEMORY_HEADERS, TEXT_HEADERS, drive_rows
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
NO_EVENTS = "No events yet in this playthrough."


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
    """The list of events, the one that is open, and the buttons"""

    def __init__(self, config: ConfigLoader):
        self.__config = config

    # --- What is shown. show() returns the values of outputs() ---

    @staticmethod
    def __read(number: int) -> tuple[WorldEvents | None, str, list[Event], Event | None]:
        world_events = find_world_events()
        if world_events is None:
            return None, "", [], None
        world_id = shared.current_world_id(world_events)
        editor = EventEditor(world_events)
        return world_events, world_id, editor.events(world_id), editor.event(world_id, number) if number else None

    def show(self, number: int = 0, message: str = "") -> list[Any]:
        """
        Args:
            number: the event that is open. 0 for none
        """
        world_events, world_id, events, event = self.__read(number)
        if world_events is None:
            status = shared.STILL_LOADING
        else:
            last = EventEditor(world_events).last_message(world_id) or "The game has not sent a message for World Events in this playthrough yet. It does once a day in the game, and when a save loads."
            status = f"**Playthrough:** {world_id}\n\n{last}" + (f"\n\n**{world_events.activity}...**" if world_events.activity else "")
        return [
            status,
            gr.update(value=pd.DataFrame(rows.event_rows(events), columns=rows.EVENT_HEADERS), visible=bool(events)),
            "" if event else CLICK_AN_EVENT if events else NO_EVENTS,
            message,
            event.number if event else 0,
            "", "", # Which text and which memory is open: none after every change
            gr.update(visible=event is not None),
            rows.event_header(event) if event else "",
            event.what_happens if event else "",
            pd.DataFrame(rows.text_rows(event) if event else [], columns=TEXT_HEADERS),
            gr.update(visible=False),
            pd.DataFrame(rows.memory_rows(event) if event else [], columns=MEMORY_HEADERS),
            gr.update(visible=False),
            gr.update(visible=False), # The button that confirms deleting
            gr.update(value="", visible=True), gr.update(value="", visible=True), # Who is added to the event, and what they remember
        ]

    def __do(self, number: int, change: Callable[[WorldEvents, str], str | None]) -> list[Any]:
        """Runs a change without a request, and shows the reason if it is refused"""
        try:
            world_events = needed_world_events(self.__config)
            message = change(world_events, shared.current_world_id(world_events)) or "Saved."
        except ChangeRefused as e:
            message = f"**{e}**"
        except Exception as e:
            log.error(f"The event could not be changed: {e}", exc_info=True)
            message = f"**The event could not be changed: {e}**"
        return self.show(number, message)

    def __follow(self, number: int, start: Callable[[WorldEvents, str], Job]) -> Generator[list[Any], None, bool]:
        """Starts something that is written in the background, and shows it as soon as it is there. Returns whether it was written"""
        try:
            world_events = needed_world_events(self.__config)
            job = start(world_events, shared.current_world_id(world_events))
        except ChangeRefused as e:
            yield self.show(number, f"**{e}**")
            return False
        shown: tuple[Any, ...] | None = None
        while not job.is_done:
            state = (job.message, world_events.activity)
            if state != shown: # Otherwise, a text the player is typing would be emptied every second
                shown = state
                yield self.show(number, f"*{job.message}*")
            time.sleep(shared.SECONDS_BETWEEN_LOOKS)
        yield self.show(number, f"**{job.message}**" if job.has_failed else job.message)
        return not job.has_failed

    # --- Clicks into the tables ---

    def on_event(self, event: gr.SelectData) -> list[Any]:
        return self.open_event(event.index[0])

    def open_event(self, row: int) -> list[Any]:
        events = self.__read(0)[2]
        return self.show(events[row].number if 0 <= row < len(events) else 0)

    def on_text(self, number: int, event: gr.SelectData) -> list[Any]:
        return self.open_text(number, event.index[0])

    def open_text(self, number: int, row: int) -> list[Any]:
        """Which text is open, its box, and the text"""
        event = self.__read(number)[3]
        keys = rows.text_keys(event) if event else []
        if not event or not 0 <= row < len(keys):
            return ["", gr.update(visible=False), gr.update(value="")]
        label, text = rows.text_of(event, *keys[row])
        return ["\n".join(keys[row]), gr.update(visible=True), gr.update(value=text, label=label)]

    def on_memory(self, number: int, event: gr.SelectData) -> list[Any]:
        return self.open_memory(number, event.index[0])

    def open_memory(self, number: int, row: int) -> list[Any]:
        """Whose memory is open, its box, and the text"""
        event = self.__read(number)[3]
        memories = event.memories if event else []
        if not 0 <= row < len(memories):
            return ["", gr.update(visible=False), gr.update(value="")]
        return [memories[row].person.key, gr.update(visible=True), gr.update(value=memories[row].text, label=f"What {memories[row].person.name} remembers")]

    # --- The buttons ---

    def start_event(self, number: int, main: str | None = None, others: list[str] | None = None, idea: str = "", tag: str | None = None) -> Iterator[list[Any]]:
        """The arguments after the number are the fields above the button (StartFields). After the values of outputs(), it returns what was
        written from them, or None if it isn't written (yet)"""
        def start(world_events: WorldEvents, world_id: str) -> Job:
            chosen = StartFields.read(world_events, main, others, idea, tag)
            return world_events.start_event(world_id, chosen.about, chosen.tag, chosen.others, chosen.idea)
        yield from shared.following(self.__follow(number, start), StartFields.as_entered(main, others, idea, tag))

    def event_again(self, number: int) -> Iterator[list[Any]]:
        yield from self.__follow(number, lambda events, world_id: events.write_event_again(world_id, number))

    def delete_event(self, number: int) -> list[Any]:
        return self.__do(number, lambda events, world_id: events.delete_event(world_id, number))

    @staticmethod
    def ask_delete_event() -> tuple[Any, str]:
        return gr.update(visible=True), "Delete this event, and everybody's memories of it? It can't be brought back."

    # --- Changing texts by hand ---

    def save_event_text(self, number: int, which: str, text: str) -> list[Any]:
        field, _, key = which.partition("\n")

        def change(world_events: WorldEvents, world_id: str) -> None:
            editor = EventEditor(world_events)
            if field == "title":
                editor.change_title(world_id, number, text)
            elif field in OTHER_FIELDS:
                event = editor.event(world_id, number)
                other = rows.other_with(event, key) if event else None
                if other is None:
                    raise ChangeRefused("This person is no longer part of the event.")
                editor.change_other(world_id, number, other.person, field, text)
            else:
                editor.change_text(world_id, number, field, text)
        return self.__do(number, change)

    def save_what_happens(self, number: int, text: str) -> list[Any]:
        return self.__do(number, lambda events, world_id: EventEditor(events).change_text(world_id, number, "what_happens", text))

    @staticmethod
    def __person(world_events: WorldEvents, world_id: str, number: int, key: str) -> PersonRef:
        event = EventEditor(world_events).event(world_id, number)
        person = next((entry.person for entry in (event.memories if event else []) if entry.person.key == key), None)
        if person is None:
            raise ChangeRefused("This person is no longer part of this event.")
        return person

    def save_event_memory(self, number: int, key: str, text: str) -> list[Any]:
        return self.__do(number, lambda events, world_id: EventEditor(events).change_memory(world_id, number, self.__person(events, world_id, number, key), text))

    def remove_from_event(self, number: int, key: str) -> list[Any]:
        def change(world_events: WorldEvents, world_id: str) -> str:
            person = self.__person(world_events, world_id, number, key)
            EventEditor(world_events).remove_person(world_id, number, person)
            return f"{person.name} remembers nothing of this event any more."
        return self.__do(number, change)

    def add_to_event(self, number: int, name: str, text: str) -> list[Any]:
        added = False

        def change(world_events: WorldEvents, world_id: str) -> str:
            nonlocal added
            full_name = EventEditor(world_events).add_person(world_id, number, name, text)
            added = True
            return f"{full_name} is part of this event now."
        values = self.__do(number, change)
        if not added: # What was typed stays, so it can be corrected
            values[-2], values[-1] = gr.update(), gr.update()
        return values

    # --- The page ---

    def build(self, tab: gr.Tab) -> tuple[Callable[..., list[Any]], list[Any], list[Any]]:
        """Returns what refreshes the section, its inputs and its outputs"""
        status = gr.Markdown()
        start_fields = StartFields("event", find_world_events)
        fields, refresh_lists, lists_shown, lists = start_fields.build()
        with gr.Row():
            start = gr.Button("Start an Event", variant="primary")
            refresh = gr.Button("Refresh", variant="secondary")
        message = gr.Markdown()
        events = gr.Dataframe(headers=rows.EVENT_HEADERS, datatype=["str"] * len(rows.EVENT_HEADERS), col_count=(len(rows.EVENT_HEADERS), "fixed"), interactive=False, wrap=True,
                              label="Events", column_widths=["18%", "8%", "12%", "20%", "10%", "12%", "9%", "11%"], elem_classes=["mantella-quiet-table", "mantella-stories-table"])
        hint = gr.Markdown()
        number, open_text, open_memory = gr.State(0), gr.State(""), gr.State("")
        with gr.Column(visible=False) as event_box:
            header = gr.Markdown()
            with gr.Row():
                again = gr.Button("Write This Event Again", variant="secondary", size="sm")
                delete = gr.Button("Delete This Event", variant="stop", size="sm")
                confirm_delete = gr.Button("Yes, delete it", variant="stop", size="sm", visible=False)
            gr.Markdown("**Write This Event Again** replaces it with a new event for the same main person, with the same suggested people, and the same drives or idea. Everybody's memories change with it.")
            what_happens = gr.Text(lines=7, label="What happens")
            save_what_happens = gr.Button("Save", variant="primary", size="sm")
            memories = gr.Dataframe(headers=MEMORY_HEADERS, datatype=["str"] * 2, col_count=(2, "fixed"), interactive=False, wrap=True,
                                    label="What everybody remembers of it. Click one to change it", column_widths=["25%", "75%"], elem_classes="mantella-quiet-table")
            with gr.Group(visible=False) as memory_editor:
                memory = gr.Text(lines=4, label="What they remember")
                with gr.Row():
                    save_memory = gr.Button("Save", variant="primary", size="sm")
                    remove = gr.Button("Remove From This Event", variant="stop", size="sm")
            with gr.Row(equal_height=True):
                new_person = gr.Text(label="Add somebody to this event", placeholder="Their full name", max_lines=1, scale=1)
                new_memory = gr.Text(label="What they remember of it", scale=3)
                add = gr.Button("Add", variant="secondary", scale=0, min_width=90)
            with gr.Accordion("What the event is about", open=False):
                texts = gr.Dataframe(headers=TEXT_HEADERS, datatype=["str"] * 2, col_count=(2, "fixed"), interactive=False, wrap=True,
                                     label="Click a text to change it", column_widths=["25%", "75%"], elem_classes="mantella-quiet-table")
                with gr.Group(visible=False) as text_editor:
                    text = gr.Text(lines=3, label="Text")
                    save_text = gr.Button("Save", variant="primary", size="sm")

        outputs = [status, events, hint, message, number, open_text, open_memory, event_box, header, what_happens, texts, text_editor, memories, memory_editor, confirm_delete,
                   new_person, new_memory]
        quiet: dict[str, Any] = {"outputs": outputs, "show_progress": "hidden"}
        refresh.click(self.show, inputs=[number], **quiet).then(refresh_lists, inputs=lists_shown, outputs=lists, show_progress="hidden")
        tab.select(refresh_lists, inputs=lists_shown, outputs=lists, show_progress="hidden")
        written = gr.State(None) # What the fields said when the last event was started. None if it was not written
        start.click(self.start_event, inputs=[number, *fields], outputs=[*outputs, written], show_progress="hidden", concurrency_limit=3).then(
            start_fields.empty, inputs=[written, *fields], outputs=fields, show_progress="hidden")
        events.select(self.on_event, **quiet)
        texts.select(self.on_text, inputs=[number], outputs=[open_text, text_editor, text], show_progress="hidden")
        memories.select(self.on_memory, inputs=[number], outputs=[open_memory, memory_editor, memory], show_progress="hidden")
        again.click(self.event_again, inputs=[number], concurrency_limit=3, **quiet)
        delete.click(self.ask_delete_event, outputs=[confirm_delete, message], show_progress="hidden")
        confirm_delete.click(self.delete_event, inputs=[number], **quiet)
        save_text.click(self.save_event_text, inputs=[number, open_text, text], **quiet)
        save_what_happens.click(self.save_what_happens, inputs=[number, what_happens], **quiet)
        save_memory.click(self.save_event_memory, inputs=[number, open_memory, memory], **quiet)
        remove.click(self.remove_from_event, inputs=[number, open_memory], **quiet)
        add.click(self.add_to_event, inputs=[number, new_person, new_memory], **quiet)
        return self.show, [number], outputs


def build_world_events_page(config: ConfigLoader, tab: gr.Tab) -> None:
    """Everything of World Events on the World tab below its settings"""
    if config.game.base_game == GameEnum.FALLOUT4:
        gr.Markdown("World Events works in Skyrim only.")
        return
    with gr.Accordion("Drives for Events: Why Somebody Acts", open=False):
        gr.Markdown("Every event draws three of these, unless it begins with your idea, and the Writer invents one event for each. The best one is used. What you change here doesn't change the drives for stories.")
        shared.ListSection(EventDrives(StoryTables(TableFolders.from_config(config))), DRIVE_HEADERS, drive_rows, "Drive").build()
    gr.Markdown("## Events")
    refresh, inputs, outputs = EventsSection(config).build(tab)
    tab.select(refresh, inputs=inputs, outputs=outputs, show_progress="hidden")
