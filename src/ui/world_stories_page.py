"""The World tab below its settings: the drives, how a step can turn out, where people live, and the stories with their buttons.

The rows and texts it shows come from world_stories_rows.py. What the buttons do is in src/world_stories.
"""
import time
from typing import Any, Callable, Generator, Iterator

import gradio as gr
import pandas as pd

from src.config.config_loader import ConfigLoader
from src.config.definitions.game_definitions import GameEnum
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.ui import world_stories_rows as rows
from src.ui.bio_editor_memory_files import pick_world_id
from src.ui.world_start_fields import StartFields
from src.world_stories.daily_work import DailyWork
from src.world_stories.editable_list import ChangeRefused, EditableList
from src.world_stories.story import PersonRef, Story
from src.world_stories.story_dice import StepResults
from src.world_stories.story_drives import StoryDrives
from src.world_stories.story_editor import OTHER_FIELDS, StoryEditor
from src.world_stories.story_people import HOLD_NAMES, HoldTags
from src.world_stories.story_tables import StoryTables, TableFolders
from src.world_stories.world_stories import Job, WorldStories

log = get_topic_logger(LogTopic.WORLD_STORIES)

STILL_LOADING = "Mantella is still loading, or its settings have a problem. Try again in a moment."
CLICK_A_STORY = "Click a story to read it."
NO_STORIES = "No stories yet in this playthrough."
SECONDS_BETWEEN_LOOKS = 1.0 # While a story is being written


def find_world_stories() -> WorldStories | None:
    """The running one. None while Mantella is still loading"""
    from src.ui import settings_ui_constructor as sui
    return getattr(getattr(sui, "_game_manager_ref", None), "world_stories", None)


def needed_world_stories(config: ConfigLoader) -> WorldStories:
    """The running one, with the settings as they are on the page now"""
    world_stories = find_world_stories()
    if world_stories is None:
        raise ChangeRefused(STILL_LOADING)
    config.sync_world_stories_settings_from_definitions()
    return world_stories


def current_world_id(feature: DailyWork) -> str:
    """The playthrough that was played last. feature: World Stories or World Events"""
    return feature.last_world_id or pick_world_id(feature.context.game.conversation_folder_path)


def follow(job: Job) -> Iterator[str]:
    """The message of a job, again and again until it is done"""
    while not job.is_done:
        yield job.message
        time.sleep(SECONDS_BETWEEN_LOOKS)
    yield job.message


def following(pages: Generator[list[Any], None, bool], entered: Any) -> Iterator[list[Any]]:
    """What a start button shows, each time followed by one more value: None, and at the end *entered* if it was written"""
    page: list[Any] = []
    while True:
        try:
            page = next(pages)
        except StopIteration as end:
            if end.value:
                yield [*page, entered]
            return
        yield [*page, None]


def start_story_messages(config: ConfigLoader, about: PersonRef | None = None, tag: str = "") -> Iterator[str]:
    """For the buttons in the Bio Editor and the Tag Editor: starts a story, and says how it is going"""
    try:
        world_stories = needed_world_stories(config)
        yield from follow(world_stories.start_story(current_world_id(world_stories), about, tag))
    except ChangeRefused as e:
        yield str(e)
    except Exception as e:
        log.error(f"The story could not be started: {e}", exc_info=True)
        yield f"The story could not be started: {e}"


def _table(values: list[list[str]], headers: list[str]) -> pd.DataFrame:
    return pd.DataFrame(values, columns=headers)


class ListSection:
    """A table of the drives or of the results: click a tick to turn one on or off, click anything else to change it below"""

    def __init__(self, items: EditableList, headers: list[str], make_rows: Callable[[Any], list[list[str]]], kind: str):
        self.__items = items
        self.__headers = headers
        self.__make_rows = make_rows
        self.__kind = kind # "Drive" or "Result", for the labels
        self.__has_chances = isinstance(items, StepResults)

    # --- What the buttons do. Each returns the values of outputs() ---

    def show(self, open_id: str = "", message: str = "") -> list[Any]:
        items = self.__items.items()
        item = next((item for item in items if item.id == open_id), None)
        is_open = item is not None
        values = [_table(self.__make_rows(self.__items), self.__headers), open_id if is_open else "", gr.update(visible=is_open),
                  item.name if item else "", item.sentence if item else "",
                  gr.update(visible=is_open and not item.is_own and self.__items.has_own_text(open_id)), gr.update(visible=is_open and item.is_own), message]
        if self.__has_chances:
            limit = "" if not item or item.limit is None else str(item.limit)
            values += [item.chance if item else 0, limit, self.__items.shares()]
        return values

    def __try(self, change: Callable[[], str], open_id: str) -> list[Any]:
        """Runs a change that returns which one to show open afterwards, and shows the reason if it is refused"""
        try:
            return self.show(change())
        except ChangeRefused as e:
            return self.show(open_id, f"**{e}**")

    def on_click(self, open_id: str, event: gr.SelectData) -> list[Any]:
        row, column = event.index
        return self.click(open_id, row, column)

    def click(self, open_id: str, row: int, column: int) -> list[Any]:
        items = self.__items.items()
        if not 0 <= row < len(items):
            return self.show()
        item = items[row]
        if column != 0:
            return self.show(item.id)

        def toggle() -> str:
            self.__items.set_used(item.id, not item.is_used)
            return open_id
        return self.__try(toggle, open_id)

    def __extra(self, chance: Any, limit: Any) -> dict[str, Any]:
        if not self.__has_chances:
            return {}
        number = StepResults.read_limit(limit)
        return {"chance": StepResults.read_chance(chance), "limit": "" if number is None else number}

    def save(self, open_id: str, name: str, sentence: str, chance: Any = None, limit: Any = None) -> list[Any]:
        def change() -> str:
            self.__items.change(open_id, name=name, sentence=sentence, **self.__extra(chance, limit))
            return open_id
        return self.__try(change, open_id)

    def restore(self, open_id: str) -> list[Any]:
        def change() -> str:
            self.__items.restore_default(open_id)
            return open_id
        return self.__try(change, open_id)

    def delete(self, open_id: str) -> list[Any]:
        def change() -> str:
            self.__items.delete(open_id)
            return ""
        return self.__try(change, open_id)

    def add(self, name: str, sentence: str, chance: Any = None, limit: Any = None) -> list[Any]:
        """Also returns the four boxes for a new one: empty again if it was added"""
        try:
            self.__items.add(name, sentence, **self.__extra(chance, limit))
        except ChangeRefused as e:
            return [*self.show("", f"**{e}**"), *([gr.update()] * (4 if self.__has_chances else 2))]
        return [*self.show("", f"Added {name.strip()}."), "", "", *([20, ""] if self.__has_chances else [])]

    # --- The page ---

    def build(self) -> None:
        kind, first = self.__kind, self.show()
        table = gr.Dataframe(value=first[0], headers=self.__headers, datatype=["str"] * len(self.__headers), col_count=(len(self.__headers), "fixed"), interactive=False, wrap=True,
                             label="Click a tick to turn one on or off. Click a text to change it",
                             column_widths=["8%", "22%", "70%"] if not self.__has_chances else ["7%", "18%", "45%", "10%", "20%"], elem_classes="mantella-quiet-table")
        shares = gr.Markdown(first[-1]) if self.__has_chances else None
        message = gr.Markdown()
        open_id = gr.State("")
        chance = limit = new_chance = new_limit = None
        with gr.Group(visible=False) as editor:
            with gr.Row():
                name = gr.Text(label=f"Name of the {kind.lower()}", max_lines=1, scale=1)
                sentence = gr.Text(label=self.__headers[2], scale=3)
                if self.__has_chances:
                    chance = gr.Number(label="Chance (0 to 100)", precision=0, scale=1)
                    limit = gr.Text(label="Most per story (empty: no limit)", max_lines=1, scale=1)
            with gr.Row():
                save = gr.Button("Save", variant="primary", size="sm")
                default = gr.Button("Default", variant="secondary", size="sm")
                delete = gr.Button(f"Delete {kind}", variant="stop", size="sm")
        with gr.Row(equal_height=True):
            new_name = gr.Text(label=f"Name of a new {kind.lower()}", max_lines=1, scale=1)
            new_sentence = gr.Text(label=self.__headers[2], scale=3,
                                   placeholder="" if self.__has_chances else "Describe the feeling or need in broad words. The language model tends to copy examples.")
            if self.__has_chances:
                new_chance = gr.Number(label="Chance (0 to 100)", value=20, precision=0, scale=1)
                new_limit = gr.Text(label="Most per story (empty: no limit)", max_lines=1, scale=1)
            add = gr.Button(f"Add {kind}", variant="secondary", scale=0, min_width=130)

        outputs = [table, open_id, editor, name, sentence, default, delete, message, *([chance, limit, shares] if self.__has_chances else [])]
        table.select(self.on_click, inputs=[open_id], outputs=outputs, show_progress="hidden")
        save.click(self.save, inputs=[open_id, name, sentence, *([chance, limit] if self.__has_chances else [])], outputs=outputs, show_progress="hidden")
        default.click(self.restore, inputs=[open_id], outputs=outputs, show_progress="hidden")
        delete.click(self.delete, inputs=[open_id], outputs=outputs, show_progress="hidden")
        new_boxes = [new_name, new_sentence, *([new_chance, new_limit] if self.__has_chances else [])]
        add.click(self.add, inputs=new_boxes, outputs=[*outputs, *new_boxes], show_progress="hidden")


class HomesSection:
    """Your Tags for Each Hold, and the people whose home Mantella doesn't know"""

    def __init__(self, tables: StoryTables):
        self.__tables = tables

    def save(self, *texts: str) -> str:
        try:
            HoldTags(self.__tables).save_own(dict(zip(HOLD_NAMES, texts)))
        except ChangeRefused as e:
            return f"**{e}**"
        return "Saved."

    @staticmethod
    def people_without_home() -> str:
        world_stories = find_world_stories()
        if world_stories is None:
            return "Shown once Mantella has loaded. Click **Refresh**."
        people = world_stories.context.people(world_stories.store(current_world_id(world_stories))).without_home_tag()
        if not people:
            return "Nobody: everybody whose bio you have written has a tag that says where they live."
        return f"**{len(people)}:** " + ", ".join(sorted((person.name for person in people), key=str.casefold))

    def build(self) -> tuple[Callable[[], str], gr.Markdown]:
        tags = HoldTags(self.__tables)
        gr.Markdown("New stories and events begin in the hold where you are, with people who live there. Mantella knows where somebody lives from their tags. "
                    "Type your own tags here, separated by commas. Everybody with one of them lives in this hold, and can be in a story or an event together. This counts for both World Stories and World Events.")
        boxes = [gr.Text(value=", ".join(tags.own_tags_of(hold)), label=name, info="Already counted: " + ", ".join([hold, *tags.shipped_tags_of(hold)]), max_lines=2)
                 for hold, name in HOLD_NAMES.items()]
        with gr.Row():
            save = gr.Button("Save Your Tags", variant="primary", size="sm", scale=0, min_width=160)
            message = gr.Markdown()
        gr.Markdown("#### People Without a Home Tag\nYou wrote their bio, but no tag says where they live, so no story or event begins with them by itself. Give them a tag from the lists above in the Bio Editor.")
        people = gr.Markdown(self.people_without_home())
        save.click(self.save, inputs=boxes, outputs=[message], show_progress="hidden").then(self.people_without_home, outputs=[people], show_progress="hidden")
        return self.people_without_home, people


class StoriesSection:
    """The list of stories, the one that is open, and the buttons"""

    def __init__(self, config: ConfigLoader):
        self.__config = config

    # --- What is shown. show() returns the values of outputs() ---

    @staticmethod
    def __read(number: int) -> tuple[WorldStories | None, str, int | None, list[Story], Story | None]:
        world_stories = find_world_stories()
        if world_stories is None:
            return None, "", None, [], None
        world_id = current_world_id(world_stories)
        editor = StoryEditor(world_stories)
        today = None
        if world_stories.has_stories(world_id):
            with world_stories.store(world_id).reading() as record:
                today = record.current_day
        return world_stories, world_id, today, editor.stories(world_id), editor.story(world_id, number) if number else None

    def show(self, number: int = 0, step_number: int = 0, message: str = "") -> list[Any]:
        """
        Args:
            number: the story that is open. 0 for none
            step_number: its step that is open. 0 for none
        """
        world_stories, world_id, today, stories, story = self.__read(number)
        if world_stories is None:
            status = STILL_LOADING
        else:
            last = StoryEditor(world_stories).last_message(world_id) or "The game has not sent a message for World Stories in this playthrough yet. It does once a day in the game, and when a save loads."
            why_nobody_comes = world_stories.why_nobody_comes(world_id) if stories else ""
            status = "\n\n".join([f"**Playthrough:** {world_id}", last, *([why_nobody_comes] if why_nobody_comes else []),
                                  *([f"**{world_stories.activity}...**"] if world_stories.activity else [])])
        step = story.steps[step_number - 1] if story and 1 <= step_number <= len(story.steps) else None
        steps_after = len(story.steps) - step_number if story and step else 0
        who_waits = {other.number: waiting for other in stories if other.open_waitings() and world_stories and (waiting := world_stories.who_waits(world_id, other.number))}
        meetings = {other.number: meeting for other in stories if world_stories and (meeting := world_stories.meeting_before(world_id, other.number))}
        waiting, days_waits = who_waits.get(story.number, []) if story else [], world_stories.context.settings.days_waits if world_stories else 0
        return [
            status,
            gr.update(value=_table(rows.story_rows(stories, today, who_waits, days_waits, meetings), rows.STORY_HEADERS), visible=bool(stories)),
            "" if story else CLICK_A_STORY if stories else NO_STORIES,
            message,
            story.number if story else 0,
            step_number if step else 0,
            "", "", # Which text and which memory is open: none after every change
            gr.update(visible=story is not None),
            rows.story_header(story, today, world_stories.who_wants_to_talk(world_id, story.number), waiting, days_waits, meetings.get(story.number)) if story and world_stories else "",
            _table(rows.text_rows(story) if story else [], rows.TEXT_HEADERS),
            gr.update(visible=False),
            _table(rows.step_rows(story, world_stories.context.results) if story and world_stories else [], rows.STEP_HEADERS),
            gr.update(visible=step is not None),
            f"### Step {step_number}" if step else "",
            step.what_happens if step else "",
            _table(rows.memory_rows(step) if step else [], rows.MEMORY_HEADERS),
            gr.update(visible=False),
            gr.update(visible=steps_after > 0),
            gr.update(visible=False), gr.update(visible=False), # The two buttons that confirm something
            gr.update(visible=bool(waiting)),
            gr.update(value="", visible=True), gr.update(value="", visible=True), # Who is added to a step, and what they remember
        ]

    def __do(self, number: int, step_number: int, change: Callable[[WorldStories, str], str | None], keep_step: bool = True) -> list[Any]:
        """Runs a change without a request, and shows the reason if it is refused"""
        try:
            world_stories = needed_world_stories(self.__config)
            message = change(world_stories, current_world_id(world_stories)) or "Saved."
        except ChangeRefused as e:
            message = f"**{e}**"
        except Exception as e:
            log.error(f"The story could not be changed: {e}", exc_info=True)
            message = f"**The story could not be changed: {e}**"
        return self.show(number, step_number if keep_step else 0, message)

    def __follow(self, number: int, step_number: int, start: Callable[[WorldStories, str], Job]) -> Generator[list[Any], None, bool]:
        """Starts something that is written in the background, and shows each step as soon as it is there. Returns whether it was written"""
        try:
            world_stories = needed_world_stories(self.__config)
            job = start(world_stories, current_world_id(world_stories))
        except ChangeRefused as e:
            yield self.show(number, step_number, f"**{e}**")
            return False
        shown: tuple[Any, ...] | None = None
        while not job.is_done:
            state = (job.message, world_stories.activity, self.__versions(world_stories))
            if state != shown: # Otherwise, a text the player is typing would be emptied every second
                shown = state
                yield self.show(number, step_number, f"*{job.message}*")
            time.sleep(SECONDS_BETWEEN_LOOKS)
        yield self.show(number, step_number, f"**{job.message}**" if job.has_failed else job.message)
        return not job.has_failed

    @staticmethod
    def __versions(world_stories: WorldStories) -> tuple[tuple[int, int], ...]:
        return tuple((story.number, story.version) for story in StoryEditor(world_stories).stories(current_world_id(world_stories)))

    # --- Clicks into the tables ---

    def on_story(self, event: gr.SelectData) -> list[Any]:
        return self.open_story(event.index[0])

    def open_story(self, row: int) -> list[Any]:
        stories = self.__read(0)[3]
        return self.show(stories[row].number if 0 <= row < len(stories) else 0)

    def on_step(self, number: int, event: gr.SelectData) -> list[Any]:
        return self.show(number, event.index[0] + 1)

    def on_text(self, number: int, event: gr.SelectData) -> list[Any]:
        return self.open_text(number, event.index[0])

    def open_text(self, number: int, row: int) -> list[Any]:
        """Which text is open, its box, and the text"""
        story = self.__read(number)[4]
        keys = rows.text_keys(story) if story else []
        if not story or not 0 <= row < len(keys):
            return ["", gr.update(visible=False), gr.update(value="")]
        label, text = rows.text_of(story, *keys[row])
        return ["\n".join(keys[row]), gr.update(visible=True), gr.update(value=text, label=label)]

    def on_memory(self, number: int, step_number: int, event: gr.SelectData) -> list[Any]:
        return self.open_memory(number, step_number, event.index[0])

    def open_memory(self, number: int, step_number: int, row: int) -> list[Any]:
        """Whose memory is open, its box, and the text"""
        story = self.__read(number)[4]
        memories = story.steps[step_number - 1].memories if story and 1 <= step_number <= len(story.steps) else []
        if not 0 <= row < len(memories):
            return ["", gr.update(visible=False), gr.update(value="")]
        return [memories[row].person.key, gr.update(visible=True), gr.update(value=memories[row].text, label=f"What {memories[row].person.name} remembers")]

    # --- The buttons ---

    def start(self, number: int, step_number: int, main: str | None = None, others: list[str] | None = None, idea: str = "", tag: str | None = None) -> Iterator[list[Any]]:
        """The arguments after the two numbers are the fields above the button (StartFields). After the values of outputs(), it returns what was
        written from them, or None if it isn't written (yet)"""
        def start(world_stories: WorldStories, world_id: str) -> Job:
            chosen = StartFields.read(world_stories, main, others, idea, tag)
            return world_stories.start_story(world_id, chosen.about, chosen.tag, chosen.others, chosen.idea)
        yield from following(self.__follow(number, step_number, start), StartFields.as_entered(main, others, idea, tag))

    def next_step(self, number: int, step_number: int) -> Iterator[list[Any]]:
        yield from self.__follow(number, step_number, lambda stories, world_id: stories.write_next_step(world_id, number))

    def go_on_without_me(self, number: int, step_number: int) -> Iterator[list[Any]]:
        yield from self.__follow(number, step_number, lambda stories, world_id: stories.go_on_without_me(world_id, number))

    def to_the_end(self, number: int, step_number: int) -> Iterator[list[Any]]:
        yield from self.__follow(number, step_number, lambda stories, world_id: stories.write_to_the_end(world_id, number))

    def step_again(self, number: int, step_number: int) -> Iterator[list[Any]]:
        yield from self.__follow(number, step_number, lambda stories, world_id: stories.write_step_again(world_id, number, step_number))

    def end(self, number: int, step_number: int) -> list[Any]:
        return self.__do(number, step_number, lambda stories, world_id: stories.end_story(world_id, number))

    def delete(self, number: int) -> list[Any]:
        return self.__do(number, 0, lambda stories, world_id: stories.delete_story(world_id, number))

    def rewind(self, number: int, step_number: int) -> list[Any]:
        return self.__do(number, step_number, lambda stories, world_id: stories.rewind(world_id, number, step_number))

    @staticmethod
    def ask_delete() -> tuple[Any, str]:
        return gr.update(visible=True), "Delete this story, and everybody's memories of it? It can't be brought back."

    def ask_rewind(self, number: int, step_number: int) -> tuple[Any, str]:
        story = self.__read(number)[4]
        last = len(story.steps) if story else step_number
        which = f"step {last}" if last == step_number + 1 else f"steps {step_number + 1} to {last}"
        return gr.update(visible=True), f"Delete {which}? {'It' if last == step_number + 1 else 'They'} can't be brought back."

    # --- Changing texts by hand ---

    def save_text(self, number: int, step_number: int, which: str, text: str) -> list[Any]:
        field, _, key = which.partition("\n")

        def change(world_stories: WorldStories, world_id: str) -> None:
            editor = StoryEditor(world_stories)
            if field == "title":
                editor.change_title(world_id, number, text)
            elif field in OTHER_FIELDS:
                story = editor.story(world_id, number)
                other = rows.other_with(story, key) if story else None
                if other is None:
                    raise ChangeRefused("This person is no longer part of the story.")
                editor.change_other(world_id, number, other.person, field, text)
            else:
                editor.change_form(world_id, number, field, text)
        return self.__do(number, step_number, change)

    def save_step(self, number: int, step_number: int, text: str) -> list[Any]:
        return self.__do(number, step_number, lambda stories, world_id: StoryEditor(stories).change_step(world_id, number, step_number, text))

    @staticmethod
    def __person(world_stories: WorldStories, world_id: str, number: int, step_number: int, key: str) -> PersonRef:
        story = StoryEditor(world_stories).story(world_id, number)
        entries = story.steps[step_number - 1].memories if story and 1 <= step_number <= len(story.steps) else []
        person = next((entry.person for entry in entries if entry.person.key == key), None)
        if person is None:
            raise ChangeRefused("This person is no longer part of this step.")
        return person

    def save_memory(self, number: int, step_number: int, key: str, text: str) -> list[Any]:
        return self.__do(number, step_number, lambda stories, world_id: StoryEditor(stories).change_memory(
            world_id, number, step_number, self.__person(stories, world_id, number, step_number, key), text))

    def remove_person(self, number: int, step_number: int, key: str) -> list[Any]:
        def change(world_stories: WorldStories, world_id: str) -> str:
            person = self.__person(world_stories, world_id, number, step_number, key)
            StoryEditor(world_stories).remove_person(world_id, number, step_number, person)
            return f"{person.name} remembers nothing of step {step_number} any more."
        return self.__do(number, step_number, change)

    def add_person(self, number: int, step_number: int, name: str, text: str) -> list[Any]:
        added = False

        def change(world_stories: WorldStories, world_id: str) -> str:
            nonlocal added
            full_name = StoryEditor(world_stories).add_person(world_id, number, step_number, name, text)
            added = True
            return f"{full_name} is part of step {step_number} now."
        values = self.__do(number, step_number, change)
        if not added: # What was typed stays, so it can be corrected
            values[-2], values[-1] = gr.update(), gr.update()
        return values

    # --- The page ---

    def build(self, tab: gr.Tab) -> tuple[Callable[..., list[Any]], list[Any], list[Any]]:
        """Returns what refreshes the section, its inputs and its outputs"""
        status = gr.Markdown()
        start_fields = StartFields("story", find_world_stories)
        fields, refresh_lists, lists_shown, lists = start_fields.build()
        with gr.Row():
            start = gr.Button("Start a Story", variant="primary")
            refresh = gr.Button("Refresh", variant="secondary")
        message = gr.Markdown()
        stories = gr.Dataframe(headers=rows.STORY_HEADERS, datatype=["str"] * len(rows.STORY_HEADERS), col_count=(len(rows.STORY_HEADERS), "fixed"), interactive=False, wrap=True,
                               label="Stories", column_widths=["17%", "12%", "19%", "10%", "13%", "9%", "14%", "6%"], elem_classes=["mantella-quiet-table", "mantella-stories-table"])
        hint = gr.Markdown()
        number, step_number, open_text, open_memory = gr.State(0), gr.State(0), gr.State(""), gr.State("")
        with gr.Column(visible=False) as story_box:
            header = gr.Markdown()
            with gr.Row():
                without_me = gr.Button("Go On Without Me", variant="primary", size="sm", visible=False)
                next_step = gr.Button("Write the Next Step", variant="secondary", size="sm")
                to_the_end = gr.Button("Write to the End", variant="secondary", size="sm")
                end = gr.Button("End This Story", variant="secondary", size="sm")
                delete = gr.Button("Delete This Story", variant="stop", size="sm")
                confirm_delete = gr.Button("Yes, delete it", variant="stop", size="sm", visible=False)
            with gr.Accordion("What the story is about", open=False):
                texts = gr.Dataframe(headers=rows.TEXT_HEADERS, datatype=["str"] * 2, col_count=(2, "fixed"), interactive=False, wrap=True,
                                     label="Click a text to change it. The change counts from the next step on", column_widths=["25%", "75%"], elem_classes="mantella-quiet-table")
                with gr.Group(visible=False) as text_editor:
                    text = gr.Text(lines=3, label="Text")
                    save_text = gr.Button("Save", variant="primary", size="sm")
            steps = gr.Dataframe(headers=rows.STEP_HEADERS, datatype=["str"] * 4, col_count=(4, "fixed"), interactive=False, wrap=True,
                                 label="Click a step to change it, or to go on differently from there", column_widths=["7%", "15%", "18%", "60%"], elem_classes="mantella-quiet-table")
            with gr.Column(visible=False) as step_box:
                step_title = gr.Markdown()
                with gr.Row():
                    rewind = gr.Button("Rewind to This Step", variant="secondary", size="sm")
                    confirm_rewind = gr.Button("Yes, delete them", variant="stop", size="sm", visible=False)
                    again = gr.Button("Write This Step Again", variant="secondary", size="sm")
                gr.Markdown("**Rewind to This Step** deletes every step after this one. **Write This Step Again** replaces this step, and deletes those after it. "
                            "Next to step 1, it invents a new story for the same people, and from the same idea if you wrote one. Everybody's memories change with it.")
                step_text = gr.Text(lines=5, label="What happens in this step")
                save_step = gr.Button("Save", variant="primary", size="sm")
                memories = gr.Dataframe(headers=rows.MEMORY_HEADERS, datatype=["str"] * 2, col_count=(2, "fixed"), interactive=False, wrap=True,
                                        label="What everybody remembers of it. Click one to change it", column_widths=["25%", "75%"], elem_classes="mantella-quiet-table")
                with gr.Group(visible=False) as memory_editor:
                    memory = gr.Text(lines=4, label="What they remember")
                    with gr.Row():
                        save_memory = gr.Button("Save", variant="primary", size="sm")
                        remove = gr.Button("Remove From This Step", variant="stop", size="sm")
                with gr.Row(equal_height=True):
                    new_person = gr.Text(label="Add somebody to this step", placeholder="Their full name", max_lines=1, scale=1)
                    new_memory = gr.Text(label="What they remember of it", scale=3)
                    add = gr.Button("Add", variant="secondary", scale=0, min_width=90)

        outputs = [status, stories, hint, message, number, step_number, open_text, open_memory, story_box, header, texts, text_editor, steps, step_box, step_title,
                   step_text, memories, memory_editor, rewind, confirm_delete, confirm_rewind, without_me, new_person, new_memory]
        where = [number, step_number]
        quiet: dict[str, Any] = {"outputs": outputs, "show_progress": "hidden"}
        refresh.click(self.show, inputs=where, **quiet).then(refresh_lists, inputs=lists_shown, outputs=lists, show_progress="hidden")
        tab.select(refresh_lists, inputs=lists_shown, outputs=lists, show_progress="hidden")
        written = gr.State(None) # What the fields said when the last story was started. None if it was not written
        start.click(self.start, inputs=[*where, *fields], outputs=[*outputs, written], show_progress="hidden", concurrency_limit=3).then(
            start_fields.empty, inputs=[written, *fields], outputs=fields, show_progress="hidden")
        stories.select(self.on_story, **quiet)
        steps.select(self.on_step, inputs=[number], **quiet)
        texts.select(self.on_text, inputs=[number], outputs=[open_text, text_editor, text], show_progress="hidden")
        memories.select(self.on_memory, inputs=where, outputs=[open_memory, memory_editor, memory], show_progress="hidden")
        for button, handler in ((next_step, self.next_step), (to_the_end, self.to_the_end), (again, self.step_again), (without_me, self.go_on_without_me)):
            button.click(handler, inputs=where, concurrency_limit=3, **quiet)
        end.click(self.end, inputs=where, **quiet)
        delete.click(self.ask_delete, outputs=[confirm_delete, message], show_progress="hidden")
        confirm_delete.click(self.delete, inputs=[number], **quiet)
        rewind.click(self.ask_rewind, inputs=where, outputs=[confirm_rewind, message], show_progress="hidden")
        confirm_rewind.click(self.rewind, inputs=where, **quiet)
        save_text.click(self.save_text, inputs=[*where, open_text, text], **quiet)
        save_step.click(self.save_step, inputs=[*where, step_text], **quiet)
        save_memory.click(self.save_memory, inputs=[*where, open_memory, memory], **quiet)
        remove.click(self.remove_person, inputs=[*where, open_memory], **quiet)
        add.click(self.add_person, inputs=[*where, new_person, new_memory], **quiet)
        return self.show, where, outputs


def build_world_stories_page(config: ConfigLoader, tab: gr.Tab) -> None:
    """Everything on the World tab below its settings"""
    if config.game.base_game == GameEnum.FALLOUT4:
        gr.Markdown("World Stories works in Skyrim only.")
        return
    tables = StoryTables(TableFolders.from_config(config))
    with gr.Accordion("Where People Live", open=False):
        refresh_homes, homes = HomesSection(tables).build()
    with gr.Accordion("Drives: Why Somebody Acts", open=False):
        gr.Markdown("Every new story draws three of these, unless it begins with your idea, and the Writer invents one story for each. The best one is used. Changes count from the next new story on.")
        ListSection(StoryDrives(tables), rows.DRIVE_HEADERS, rows.drive_rows, "Drive").build()
    with gr.Accordion("How a Step Can Turn Out", open=False):
        gr.Markdown("One of these is drawn for every step after the first. A higher chance means it is drawn more often. The numbers don't have to add up to 100. "
                    "The last possible step draws nothing: it is always the ending.")
        ListSection(StepResults(tables), rows.RESULT_HEADERS, rows.result_rows, "Result").build()
    gr.Markdown("## Stories")
    refresh, inputs, outputs = StoriesSection(config).build(tab)
    tab.select(refresh, inputs=inputs, outputs=outputs, show_progress="hidden").then(refresh_homes, outputs=[homes], show_progress="hidden")
