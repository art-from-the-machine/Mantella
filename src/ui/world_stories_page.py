"""World Stories on the World tab (world_page.py): the stories with their buttons, and how a step can turn out. Also where people live, and the drives.

The rows and texts it shows come from world_stories_rows.py, and how an open story reads from world_reading.py. What the buttons do is in src/world_stories.
"""
import time
from typing import Any, Callable, Generator, Iterator, Sequence

import gradio as gr
import pandas as pd

from src.config.config_loader import ConfigLoader
from src.config.definitions.game_definitions import GameEnum
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.ui import world_reading as reading
from src.ui import world_stories_rows as rows
from src.ui.bio_editor_memory_files import pick_world_id
from src.ui.world_editing import EDITABLE, HINT as EDIT_HINT, TAKE_EDIT_JS, Changed, Edit, Editable, button_id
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
OTHER_PLAYTHROUGH = "This page still showed another playthrough, so nothing was changed. It now shows the one you loaded last."
CLICK_A_STORY = "Click a story to read it."
NO_STORIES = "No stories yet in this playthrough. They begin by themselves while you play, if **Enable World Stories** is on."
NOTHING_YET = "Nothing yet. Mantella looks for something to write when you load a save, and once a day in the game."
SECONDS_BETWEEN_LOOKS = 1.0 # While a story is being written
# For every button that has something written. Several stories can wait for it, so a click counts also while an earlier one is not done yet:
# otherwise, Gradio ignores it without a word. A second click for the same story is refused where it is written (DailyWork)
WRITING: dict[str, Any] = {"trigger_mode": "multiple", "concurrency_limit": 10}
LIST_HEIGHT = 380 # Of the list of stories or events, in pixels: about eight rows. The others are reached by scrolling inside it
SMALL_BUTTON = 170 # How wide the buttons of an open story are, in pixels
DrawAround = Callable[[Callable[[], Any]], None] # Draws the switch and the settings of a feature around what it is given


def drawn_inside(draw_around: DrawAround, draw: Callable[[], tuple[Any, ...]]) -> tuple[Any, ...]:
    """What *draw* returned, when draw_around called it"""
    drawn: list[tuple[Any, ...]] = []
    draw_around(lambda: drawn.append(draw()))
    return drawn[0]


def draw_list_top() -> tuple[gr.Markdown, gr.Button]:
    """What stands above the list of stories or events, and the button that brings the page up to date"""
    with gr.Row(elem_classes="world-list-top"):
        hint = gr.Markdown()
        refresh = gr.Button("Refresh", variant="secondary", size="sm", scale=0, min_width=90)
    return hint, refresh


def draw_unseen_buttons(item: str) -> tuple[gr.Text, gr.Button, gr.Button]:
    """What EDIT_JS gives the changes of the player to: the text it fills in, the button for changes that are made at once, and the one for
    what a language model has to write"""
    return gr.Text(visible=False), gr.Button(elem_id=button_id(item), visible=False), gr.Button(elem_id=button_id(item, is_written=True), visible=False)


def load_early(show: Callable[..., list[Any]], inputs: list[Any], outputs: list[Any]) -> None:
    """Fills the page together with the whole settings page, so it doesn't build up in front of the player when they open the tab for the first time"""
    if (page := gr.context.Context.root_block) is not None:
        page.load(show, inputs=inputs, outputs=outputs, show_progress="hidden")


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


class StartMessages:
    """What a start button in the Bio Editor or the Tag Editor says below it. The player can click it for one NPC or tag after another while the
    earlier ones are still being written, so each has its own line.
    Kept in a gr.State, one for each button: every click gets the same object, also while an earlier one is still running"""

    def __init__(self) -> None:
        self.__lines: dict[str, str] = {}
        self.__unfinished: set[str] = set()

    def follow(self, key: str, messages: Iterator[str]) -> Iterator[str]:
        """All lines, each time the one of this click changes. The lines of what was finished before the click are gone

        Args:
            key: the NPC or the tag. A second click for the same one changes nothing while the first is unfinished
            messages: starts the story or event when it is first asked for a message
        """
        if key in self.__unfinished:
            yield self.__text()
            return
        self.__unfinished.add(key)
        self.__lines = {other: line for other, line in list(self.__lines.items()) if other in self.__unfinished and other != key}
        try:
            for message in messages:
                self.__lines[key] = message
                yield self.__text()
        finally:
            self.__unfinished.discard(key)

    def __text(self) -> str:
        return "\n\n".join(self.__lines.values())


class OpenItem:
    """Which story or event one browser window shows now. Something that is written in the background brings the page up to date again and again.
    In the meantime, the player can go back to the list or open another one, and that must stay open.
    Kept in a gr.State: every handler gets the same object, also while another one is still running"""

    def __init__(self) -> None:
        self.world_id = "" # The playthrough the page shows. Stories have the same numbers in every playthrough. '' if it doesn't show any yet
        self.number = 0 # 0: none, so the list is shown
        self.deleted: set[int] = set() # What the player has deleted. If it was still being written, nothing more is said about it

    def is_from_another(self, world_id: str) -> bool:
        """Whether the page still shows another playthrough than this one, because the player has loaded a save of another character since"""
        return bool(self.world_id and world_id) and self.world_id != world_id

    def move_to(self, world_id: str) -> bool:
        """Before the page is drawn for this playthrough. Returns whether it showed another one. What was open there is then no longer open"""
        has_changed = self.is_from_another(world_id)
        if has_changed:
            self.number = 0
        self.world_id = world_id or self.world_id
        return has_changed

    def remember(self, number: int) -> None:
        """At every click with which the player goes somewhere else, before the page for it is drawn"""
        self.number = number

    def is_another_open(self, number: int) -> bool:
        """Whether the player reads something else than this one now. The list doesn't count"""
        return self.number not in (0, number)

    def delete(self, number: int) -> None:
        self.number = 0
        self.deleted.add(number)

    def page_about(self, world_id: str, number: int, draw: Callable[[int], list[Any]], message: str, places: Sequence[int], outputs: int) -> list[Any]:
        """What the background sends about something that is being written: the page as the player has it open now. If they read another one, only
        the message. If they have deleted it, nothing, as the page says so already. Also nothing if the page shows another playthrough by now

        Args:
            world_id: the playthrough it is written in
            draw: draws the page of this playthrough with this number open
            places: which of the values of the page are the message
            outputs: how many values the page has
        """
        while number not in self.deleted and self.world_id == world_id:
            if self.is_another_open(number): # It may be written as well, and says so itself
                return [message if place in places else gr.update() for place in range(outputs)]
            open_now = self.number
            page = draw(open_now)
            if self.number == open_now and self.world_id == world_id: # Otherwise, the player has gone somewhere else while it was drawn
                return page
        return [gr.update() for _ in range(outputs)]


def number_in_row(numbers: Sequence[int], row: int) -> int:
    """Which story or event the player has clicked. 0 for none

    Args:
        numbers: those in the list when it was drawn. There may be new ones since then
    """
    return numbers[row] if 0 <= row < len(numbers) else 0


def for_you_update(lines: list[str]) -> Any:
    """The part For You, which only shows while somebody needs the player"""
    return gr.update(value="\n".join(["### For You", "", *(f"- {line}" for line in lines)]), visible=bool(lines))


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
        load_early(self.show, [], outputs) # Otherwise, a page that is opened again shows the list as it was when Mantella started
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

    def own_tags(self) -> list[str]:
        """What each box says, in the order of the holds"""
        tags = HoldTags(self.__tables)
        return [", ".join(tags.own_tags_of(hold)) for hold in HOLD_NAMES]

    @staticmethod
    def people_without_home() -> str:
        world_stories = find_world_stories()
        if world_stories is None:
            return "Shown once Mantella has loaded. Then open this tab again."
        people = world_stories.context.people(world_stories.store(current_world_id(world_stories))).without_home_tag()
        if not people:
            return "Nobody: everybody whose bio you have written has a tag that says where they live."
        return f"**{len(people)}:** " + ", ".join(sorted((person.name for person in people), key=str.casefold))

    def build(self) -> tuple[Callable[[], str], gr.Markdown]:
        tags = HoldTags(self.__tables)
        gr.Markdown("New stories and events begin in the hold where you are, with people who live there. Mantella knows where somebody lives from their tags. "
                    "Type your own tags here, separated by commas. Everybody with one of them lives in this hold, and can be in a story or an event together. This counts for both World Stories and World Events.")
        boxes = [gr.Text(value=own, label=name, info="Already counted: " + ", ".join([hold, *tags.shipped_tags_of(hold)]), max_lines=2)
                 for (hold, name), own in zip(HOLD_NAMES.items(), self.own_tags())]
        load_early(self.own_tags, [], boxes) # Otherwise, a page that is opened again shows the tags from when Mantella started, and saving would bring them back
        with gr.Row():
            save = gr.Button("Save Your Tags", variant="primary", size="sm", scale=0, min_width=160)
            message = gr.Markdown()
        gr.Markdown("#### People Without a Home Tag\nYou wrote their bio, but no tag says where they live, so no story or event begins with them by itself. Give them a tag from the lists above in the Bio Editor.")
        people = gr.Markdown(self.people_without_home())
        save.click(self.save, inputs=boxes, outputs=[message], show_progress="hidden").then(self.people_without_home, outputs=[people], show_progress="hidden")
        return self.people_without_home, people


class StoriesSection:
    """The list of stories, or the one that is open in place of it, and the buttons"""
    OUTPUTS = 16 # How many values show() returns
    MESSAGES = (3, 12) # Which of them are the message: above the list, and in the open story

    def __init__(self, config: ConfigLoader):
        self.__config = config

    # --- What is shown. show() returns the values of outputs() ---

    @staticmethod
    def __world_id() -> str:
        """The playthrough that was played last. '' while Mantella is still loading"""
        world_stories = find_world_stories()
        return current_world_id(world_stories) if world_stories else ""

    @staticmethod
    def __read(world_id: str, number: int) -> tuple[WorldStories | None, int | None, list[Story], Story | None]:
        world_stories = find_world_stories()
        if world_stories is None:
            return None, None, [], None
        editor = StoryEditor(world_stories)
        today = None
        if world_stories.has_stories(world_id):
            with world_stories.store(world_id).reading() as record:
                today = record.current_day
        return world_stories, today, editor.stories(world_id), editor.story(world_id, number) if number else None

    def show(self, number: int = 0, message: str = "", changed: Changed | None = None, open_item: OpenItem | None = None, world_id: str = "") -> list[Any]:
        """
        Args:
            number: the story that is open. 0 for none
            changed: what the player has just changed. The message is then next to it, instead of above the open story
            open_item: what the browser window has shown so far. If that was another playthrough, the number is from there, so the list is shown
            world_id: the playthrough. '' for the one that was played last
        """
        world_id = world_id or self.__world_id()
        if open_item and open_item.move_to(world_id):
            number, message, changed = 0, OTHER_PLAYTHROUGH, None
        world_stories, today, stories, story = self.__read(world_id, number)
        if world_stories is None:
            status = reading.notice(STILL_LOADING)
        else:
            last = StoryEditor(world_stories).last_message(world_id) or NOTHING_YET
            why_nobody_comes = world_stories.why_nobody_comes(world_id) if stories else ""
            status = reading.status_panel(world_id, today, last if world_stories.is_news(last) else "", why_nobody_comes, world_stories.activity)
        editable = Editable("story", number, changed)
        is_open, can_go_on = story is not None, story is not None and not story.is_fully_written()
        who_waits = {other.number: waiting for other in stories if other.open_waitings() and world_stories and (waiting := world_stories.who_waits(world_id, other.number))}
        meetings = {other.number: meeting for other in stories if world_stories and (meeting := world_stories.meeting_before(world_id, other.number))}
        wishes = {other.number: wants for other in stories if other.who_wants_to_talk() and world_stories and (wants := world_stories.who_wants_to_talk(world_id, other.number))}
        waiting, days_waits = who_waits.get(story.number, []) if story else [], world_stories.context.settings.days_waits if world_stories else 0
        header = rows.story_header(story, today, editable, wishes.get(story.number), waiting, days_waits, meetings.get(story.number)) if story else ""
        text = rows.story_text(story, today, world_stories.context.results, editable) if story and world_stories else ""
        about = reading.about(story, editable, rows.text_keys(story), rows.text_of) if story else ""
        return [
            status,
            gr.update(value=_table(rows.story_rows(stories, today, who_waits, days_waits, meetings), rows.STORY_HEADERS), visible=bool(stories)),
            CLICK_A_STORY if stories else NO_STORIES,
            message,
            story.number if story else 0,
            gr.update(visible=not is_open), # Everything besides the open story
            for_you_update(rows.for_you_lines(stories, wishes, who_waits, days_waits, meetings, today)),
            gr.update(visible=is_open),
            header,
            gr.update(visible=bool(waiting)),
            gr.update(visible=can_go_on), gr.update(visible=can_go_on), # Write the Next Step, Write to the End
            editable.message_above(message), # The same one, in the open story
            text, about,
            [other.number for other in stories], # In the rows of the list, for on_story
        ]

    def __change(self, world_id: str, change: Callable[[WorldStories, str], str | None]) -> tuple[str, bool]:
        """Runs a change without a request. Returns what to tell the player, and whether it was refused or has failed"""
        try:
            return change(needed_world_stories(self.__config), world_id) or "Saved.", False
        except ChangeRefused as e:
            return str(e), True
        except Exception as e:
            log.error(f"The story could not be changed: {e}", exc_info=True)
            return f"The story could not be changed: {e}", True

    def __follow(self, number: int, start: Callable[[WorldStories, str], Job], open_item: OpenItem | None, what: tuple[Any, ...] = ()) -> Generator[list[Any], None, bool]:
        """Starts something that is written in the background, and shows each step as soon as it is there. Returns whether it was written

        Args:
            open_item: what the player has opened in the meantime stays open. None for what was open at the start
            what: the button in the text that started it (Action), which then says how it is going. () for the others
        """
        now, world_id = open_item or OpenItem(), self.__world_id()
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
            world_stories = needed_world_stories(self.__config)
            job = start(world_stories, world_id)
        except ChangeRefused as e:
            yield page(str(e), "**", has_failed=True)
            return False
        shown: tuple[Any, ...] | None = None
        while not job.is_done and number not in now.deleted:
            state = (job.message, world_stories.activity, self.__versions(world_stories, world_id))
            if state != shown and not now.is_another_open(number): # Otherwise, a text the player is typing would be emptied every second
                shown = state
                yield page(job.message, "*")
            time.sleep(SECONDS_BETWEEN_LOOKS)
        yield page(job.message, "**" if job.has_failed else "", job.has_failed) # Also after a deletion: at the end, Gradio sends the last page again
        return not job.has_failed

    @staticmethod
    def __versions(world_stories: WorldStories, world_id: str) -> tuple[tuple[int, int], ...]:
        return tuple((story.number, story.version) for story in StoryEditor(world_stories).stories(world_id))

    # --- What the player picks ---

    def refresh(self, number: int, open_item: OpenItem) -> list[Any]:
        """Brings the page up to date, with the same story open"""
        return self.show(number, open_item=open_item)

    def on_story(self, numbers: list[int], open_item: OpenItem, event: gr.SelectData) -> list[Any]:
        open_item.remember(number_in_row(numbers, event.index[0]))
        return self.show(open_item.number, open_item=open_item)

    def go_back(self, open_item: OpenItem) -> list[Any]:
        open_item.remember(0)
        return self.show(open_item=open_item)

    # --- The buttons ---

    def start(self, number: int, main: str | None = None, others: list[str] | None = None, idea: str = "", tag: str | None = None,
              open_item: OpenItem | None = None) -> Iterator[list[Any]]:
        """The arguments after the number are the fields below the button (StartFields). After the values of outputs(), it returns what was
        written from them, or None if it isn't written (yet)"""
        def start(world_stories: WorldStories, world_id: str) -> Job:
            chosen = StartFields.read(world_stories, main, others, idea, tag)
            return world_stories.start_story(world_id, chosen.about, chosen.tag, chosen.others, chosen.idea)
        yield from following(self.__follow(number, start, open_item), StartFields.as_entered(main, others, idea, tag))

    def next_step(self, number: int, open_item: OpenItem | None = None) -> Iterator[list[Any]]:
        yield from self.__follow(number, lambda stories, world_id: stories.write_next_step(world_id, number), open_item)

    def go_on_without_me(self, number: int, open_item: OpenItem | None = None) -> Iterator[list[Any]]:
        yield from self.__follow(number, lambda stories, world_id: stories.go_on_without_me(world_id, number), open_item)

    def to_the_end(self, number: int, open_item: OpenItem | None = None) -> Iterator[list[Any]]:
        yield from self.__follow(number, lambda stories, world_id: stories.write_to_the_end(world_id, number), open_item)

    # --- Changing a story where it is read. sent: as Edit.read needs it ---

    def step_again(self, sent: str, open_item: OpenItem | None = None) -> Iterator[list[Any]]:
        edit = Edit.read(sent)
        yield from self.__follow(edit.number, lambda stories, world_id: stories.write_step_again(world_id, edit.number, edit.what[1]), open_item, edit.what)

    def save_edit(self, sent: str, open_item: OpenItem | None = None) -> list[Any]:
        """The player has changed a text, or used a button in the story. The answer appears next to it"""
        world_id_now = self.__world_id()
        if open_item and open_item.is_from_another(world_id_now):
            return self.show(open_item=open_item)
        edit = Edit.read(sent)

        def change(world_stories: WorldStories, world_id: str) -> str | None:
            editor = StoryEditor(world_stories)
            kind, *which = edit.what
            if kind == "delete":
                return world_stories.delete_story(world_id, edit.number)
            if kind == "end":
                return world_stories.end_story(world_id, edit.number)
            if kind == "rewind":
                return world_stories.rewind(world_id, edit.number, *which)
            if kind == "add":
                return f"{editor.add_person(world_id, edit.number, *which, edit.name, edit.text)} is part of step {which[0]} now."
            if kind == "text":
                return self.__save_text(editor, world_id, edit, *which)
            if kind == "step":
                return editor.change_step(world_id, edit.number, *which, edit.text)
            person = self.__person(world_stories, world_id, edit.number, *which)
            if not edit.is_removed:
                return editor.change_memory(world_id, edit.number, which[0], person, edit.text)
            editor.remove_person(world_id, edit.number, which[0], person)
            return f"{person.name} remembers nothing of step {which[0]} any more."
        message, has_failed = self.__change(world_id_now, change)
        where = edit.what
        if not has_failed and edit.what[0] == "delete" and open_item:
            open_item.delete(edit.number)
        if not has_failed and edit.is_removed: # Their text is gone, so the button that adds somebody says it
            where = ("add", edit.what[1])
        elif not has_failed and edit.what[0] == "rewind": # Nothing comes after this step now, so it no longer has this button
            where = ("again", edit.what[1])
        return self.show(edit.number, message, Changed(where, message, has_failed), open_item)

    @staticmethod
    def __save_text(editor: StoryEditor, world_id: str, edit: Edit, field: str, key: str) -> None:
        """One of the texts about the whole story, or about one person in it"""
        if field == "title":
            editor.change_title(world_id, edit.number, edit.text)
        elif field in OTHER_FIELDS:
            story = editor.story(world_id, edit.number)
            other = rows.other_with(story, key) if story else None
            if other is None:
                raise ChangeRefused("This person is no longer part of the story.")
            editor.change_other(world_id, edit.number, other.person, field, edit.text)
        else:
            editor.change_form(world_id, edit.number, field, edit.text)

    @staticmethod
    def __person(world_stories: WorldStories, world_id: str, number: int, step_number: int, key: str) -> PersonRef:
        story = StoryEditor(world_stories).story(world_id, number)
        entries = story.steps[step_number - 1].memories if story and 1 <= step_number <= len(story.steps) else []
        person = next((entry.person for entry in entries if entry.person.key == key), None)
        if person is None:
            raise ChangeRefused("This person is no longer part of this step.")
        return person

    # --- The page ---

    def build(self, tabs: Sequence[gr.Tab], draw_around: DrawAround) -> None:
        """
        Args:
            tabs: opening one of these brings the section up to date
            draw_around: draws the switch and the settings of World Stories around the list
        """
        start_fields = StartFields("story", find_world_stories)

        def draw_list() -> tuple[Any, ...]:
            status = gr.HTML()
            for_you = gr.Markdown(visible=False, elem_classes="world-for-you")
            hint, refresh = draw_list_top()
            stories = gr.Dataframe(headers=rows.STORY_HEADERS, datatype=["str"] * len(rows.STORY_HEADERS), col_count=(len(rows.STORY_HEADERS), "fixed"), interactive=False, wrap=True,
                                   height=LIST_HEIGHT, visible=False, label="Stories", column_widths=["30%", "20%", "18%", "32%"], elem_classes=["mantella-quiet-table", "world-list"])
            message = gr.Markdown() # Between the list and the button, as it is about both
            with gr.Accordion("Start a story yourself", open=False):
                who = start_fields.build()
                start = gr.Button("Start a Story", variant="primary", size="sm", elem_classes="world-small-button")
            return status, for_you, start, refresh, who, message, hint, stories

        with gr.Column() as overview: # Hidden while a story is open
            status, for_you, start, refresh, (start_inputs, refresh_lists, lists_shown, lists), message, hint, stories = drawn_inside(draw_around, draw_list)
            build_results(self.__config)
        number = gr.State(0)
        numbers = gr.State([]) # Of the stories in the rows of the list
        open_item = gr.State(OpenItem())
        with gr.Column(visible=False, elem_classes="world-open") as story_box:
            back = gr.Button("← Back to All Stories", variant="secondary", size="sm", elem_classes="world-small-button")
            header = gr.HTML(elem_classes=EDITABLE) # With the title
            with gr.Row():
                without_me = gr.Button("Go On Without Me", variant="primary", size="sm", scale=0, min_width=SMALL_BUTTON, visible=False)
                next_step = gr.Button("Write the Next Step", variant="secondary", size="sm", scale=0, min_width=SMALL_BUTTON)
                to_the_end = gr.Button("Write to the End", variant="secondary", size="sm", scale=0, min_width=SMALL_BUTTON)
            story_message = gr.Markdown()
            gr.Markdown(f"{EDIT_HINT} Your changes count from the next step on.", elem_classes="world-edit-intro")
            text = gr.HTML(elem_classes=EDITABLE)
            with gr.Accordion("What the story is about", open=False, elem_classes="world-about"):
                about = gr.HTML(elem_classes=EDITABLE)
            sent, save_edit, again = draw_unseen_buttons("story")

        outputs = [status, stories, hint, message, number, overview, for_you, story_box, header, without_me, next_step, to_the_end, story_message, text, about, numbers]
        quiet: dict[str, Any] = {"outputs": outputs, "show_progress": "hidden"}
        refresh.click(self.refresh, inputs=[number, open_item], **quiet).then(refresh_lists, inputs=lists_shown, outputs=lists, show_progress="hidden")
        load_early(self.refresh, [number, open_item], outputs)
        for tab in tabs:
            tab.select(self.refresh, inputs=[number, open_item], **quiet)
            tab.select(refresh_lists, inputs=lists_shown, outputs=lists, show_progress="hidden")
        written = gr.State(None) # What the fields said when the last story was started. None if it was not written
        start.click(self.start, inputs=[number, *start_inputs, open_item], outputs=[*outputs, written], show_progress="hidden", **WRITING).then(
            start_fields.empty, inputs=[written, *start_inputs], outputs=start_inputs, show_progress="hidden")
        stories.select(self.on_story, inputs=[numbers, open_item], **quiet)
        back.click(self.go_back, inputs=[open_item], **quiet)
        for button, handler in ((next_step, self.next_step), (to_the_end, self.to_the_end), (without_me, self.go_on_without_me)):
            button.click(handler, inputs=[number, open_item], **WRITING, **quiet)
        save_edit.click(self.save_edit, inputs=[sent, open_item], js=TAKE_EDIT_JS, **quiet)
        again.click(self.step_again, inputs=[sent, open_item], js=TAKE_EDIT_JS, **WRITING, **quiet)


def build_world_stories_page(config: ConfigLoader, draw_around: DrawAround, *tabs: gr.Tab) -> None:
    """World Stories: what is going on, its settings and its lists, or the open story in place of all this

    Args:
        draw_around: draws the switch and the settings around what it is given
        tabs: opening one of these brings the page up to date
    """
    if config.game.base_game == GameEnum.FALLOUT4:
        draw_around(lambda: gr.Markdown("World Stories works in Skyrim only."))
        return
    StoriesSection(config).build(tabs, draw_around)


def build_results(config: ConfigLoader) -> None:
    """How a step can turn out, folded"""
    with gr.Accordion("How a Step Can Turn Out", open=False):
        gr.Markdown("One of these is drawn for every step after the first. A higher chance means it is drawn more often. The numbers don't have to add up to 100. "
                    "The last possible step draws nothing: it is always the ending.")
        ListSection(StepResults(StoryTables(TableFolders.from_config(config))), rows.RESULT_HEADERS, rows.result_rows, "Result").build()


def build_drives(config: ConfigLoader) -> None:
    """The drives, for World Stories and World Events"""
    if config.game.base_game == GameEnum.FALLOUT4:
        gr.Markdown("World Stories and World Events work in Skyrim only.")
        return
    gr.Markdown("Why somebody in a story or an event acts. Every new story and every new event draws three of these, unless it begins with your idea, "
                "and the Writer invents a version for each. The best one is used. Changes count for both, from the next new one on.")
    ListSection(StoryDrives(StoryTables(TableFolders.from_config(config))), rows.DRIVE_HEADERS, rows.drive_rows, "Drive").build()


def build_homes(config: ConfigLoader, *tabs: gr.Tab) -> None:
    """Location: where people live, for World Stories and World Events. tabs: opening one of these brings the people without a home up to date"""
    if config.game.base_game == GameEnum.FALLOUT4:
        gr.Markdown("World Stories and World Events work in Skyrim only.")
        return
    refresh, people = HomesSection(StoryTables(TableFolders.from_config(config))).build()
    for tab in tabs:
        tab.select(refresh, outputs=[people], show_progress="hidden")
