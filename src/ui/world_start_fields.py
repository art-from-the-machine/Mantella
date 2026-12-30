"""The four fields on the World tab with which the player decides who a new story or event is about, who takes part, and how it begins"""
from dataclasses import dataclass
from typing import Any, Callable

import gradio as gr

from src.ui.npc_labels import build_labels_and_map, people_by_label, tags_in_use
from src.world_stories.daily_work import DailyWork
from src.world_stories.editable_list import ChangeRefused
from src.world_stories.story import PersonRef

# At the top of the lists, as a selected entry can't be taken back in any other way
NOBODY_SELECTED = ("(Nobody selected)", "")
NO_TAG = ("(No tag)", "")
HINT_FOR_IDEA = "Say what the main person has to do with it."


@dataclass(frozen=True)
class StartValues:
    """What the four fields say, as World Stories and World Events need it"""
    about: PersonRef | None
    others: list[PersonRef]
    idea: str
    tag: str


class StartFields:
    """For stories or for events. Neither the lists nor what was typed is saved"""

    def __init__(self, kind: str, find_feature: Callable[[], DailyWork | None]):
        """
        Args:
            kind: "story" or "event"
            find_feature: World Stories or World Events. None while Mantella is still loading
        """
        self.__kind = kind
        self.__find_feature = find_feature

    # --- What the fields say ---

    @staticmethod
    def as_entered(main: str | None, others: list[str] | None, idea: str | None, tag: str | None) -> tuple[Any, ...]:
        """The values as they are in the fields, with everything empty written in the same way"""
        return main or "", tuple(others or ()), idea or "", tag or ""

    @classmethod
    def read(cls, feature: DailyWork, main: str | None, others: list[str] | None, idea: str | None, tag: str | None) -> StartValues:
        """Raises ChangeRefused if somebody is no longer in the list of NPCs"""
        main_label, other_labels, idea_text, tag_name = cls.as_entered(main, others, idea, tag)
        people = people_by_label(feature.context.game.character_df) if main_label or other_labels else {}

        def person(label: str) -> PersonRef:
            if label not in people:
                raise ChangeRefused(f"{label} is no longer in the list of NPCs. Click Refresh, and select them again.")
            return people[label]
        return StartValues(person(main_label) if main_label else None, [person(label) for label in other_labels], idea_text.strip(), tag_name)

    # --- What the handlers return ---

    def refresh(self, shown: Any = None) -> list[Any]:
        """Brings the lists of the three dropdowns up to date. They are long, so they are only sent to the browser if something in them has changed

        Args:
            shown: which lists the browser has: the last value this method returned
        """
        feature = self.__find_feature()
        if feature is None:
            return [gr.update(), gr.update(), gr.update(), shown]
        characters = feature.context.game.character_df
        labels, tags = list(dict.fromkeys(build_labels_and_map(characters)[0])), tags_in_use(characters)
        new = (len(labels), len(tags), hash((*labels, *tags)))
        if new == shown:
            return [gr.update(), gr.update(), gr.update(), shown]
        return [gr.update(choices=[NOBODY_SELECTED, *labels]), gr.update(choices=labels), gr.update(choices=[NO_TAG, *tags]), new]

    @classmethod
    def empty(cls, used: Any, main: str | None, others: list[str] | None, idea: str | None, tag: str | None) -> list[Any]:
        """Empties the fields after something was written from them. What the player has entered in the meantime stays

        Args:
            used: as_entered() of what was written. None if nothing was, so the player can try again
        """
        if used is None or used != cls.as_entered(main, others, idea, tag):
            return [gr.update() for _ in range(4)]
        return [None, [], "", None]

    # --- The page ---

    def build(self) -> tuple[list[Any], Callable[..., list[Any]], list[Any], list[Any]]:
        """Returns the four fields, and what refreshes their lists, with its inputs and outputs"""
        kind = self.__kind
        with gr.Group():
            with gr.Row():
                main = gr.Dropdown(choices=[NOBODY_SELECTED], label="Main Person", scale=2, info=f"Who the {kind} is about. If you select nobody, Mantella does.")
                others = gr.Dropdown(choices=[], multiselect=True, label="Other People", scale=3,
                                     info="Everybody else who takes part. If you also select a tag, the AI can add more people.")
                tag = gr.Dropdown(choices=[NO_TAG], label="Tag (optional)", scale=2, info="Suggests other people with this tag to the AI.")
            idea = gr.Text(label="Your Idea", lines=2, max_lines=8, placeholder=HINT_FOR_IDEA,
                           info=f"How the {kind} begins. The AI writes the rest. Select a Main Person as well.")
        shown = gr.State(None)
        return [main, others, idea, tag], self.refresh, [shown], [main, others, tag, shown]
