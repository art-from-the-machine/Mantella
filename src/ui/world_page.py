"""The World tab, with four tabs inside it: Stories, Events, and Location and Drives, which count for both.

Stories and Events look the same: the switch, what is going on now, and then everything that is only set up once, folded. A story or an event the
player opens takes the place of all this.
"""
from functools import partial

import gradio as gr

from src.config.config_loader import ConfigLoader
from src.config.types.config_value_group import ConfigValueGroup
from src.ui.settings_ui_constructor import SettingsUIConstructor
from src.ui.world_events_page import build_world_events_page
from src.ui.world_stories_page import build_drives, build_homes, build_world_stories_page

STORIES_TAB, EVENTS_TAB, LOCATION_TAB, DRIVES_TAB = "Stories", "Events", "Location", "Drives"


def build_world_page(config: ConfigLoader, constructor: SettingsUIConstructor, stories: ConfigValueGroup, events: ConfigValueGroup, world_tab: gr.Tab) -> None:
    """
    Args:
        stories: the settings of World Stories
        events: the settings of World Events
        world_tab: the main tab all of this is on. What is shown is brought up to date when the player opens it, or one of the tabs inside it
    """
    with gr.Tabs(elem_classes="world-page"):
        with gr.Tab(STORIES_TAB) as tab:
            build_world_stories_page(config, partial(constructor.render_around, stories), world_tab, tab)
        with gr.Tab(EVENTS_TAB) as tab:
            build_world_events_page(config, partial(constructor.render_around, events), world_tab, tab)
        with gr.Tab(LOCATION_TAB) as tab:
            build_homes(config, world_tab, tab)
        with gr.Tab(DRIVES_TAB):
            build_drives(config)
