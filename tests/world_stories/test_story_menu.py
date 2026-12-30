"""The page World Stories/Events of Mantella's menu in the game: the real scripts MantellaMCM*.psc of Mantella-Spell, with a small made-up SkyUI"""
from types import SimpleNamespace

import pytest

from tests.papyrus import Array, load_script

OLD_PAGES = ["General", "Player", "Player Tracking", "Target Tracking", "Equipment", "Advanced", "NPC Initiative", "Events", "Shout Mode", "Vanilla Dialogues"]
WORLD_PAGE = "World Stories/Events"
MESSAGES, JOURNAL = "Show Story Messages", "Show Stories in the Journal"


class SkyUI:
    """What MantellaMCM gets from SkyUI. The number of an option comes from its page and its place there"""
    OPTION_FLAG_NONE, OPTION_FLAG_DISABLED, OPTION_FLAG_WITH_UNMAP, TOP_TO_BOTTOM = 0, 1, 4, 2

    def __init__(self):
        self.shown: dict[int, list] = {} # Option -> its text and its value
        self.help_text = ""
        self.number_of_page = self.place = 0

    def open(self, page: str) -> dict[str, int]:
        """Returns the options of the page: text -> number"""
        self.shown, self.place, self.number_of_page = {}, 0, self.Pages.index(page)
        self.OnPageReset(page)
        return {text: number for number, (text, _) in self.shown.items()}

    def help_for(self, option: int) -> str:
        self.help_text = ""
        self.OnOptionHighlight(option)
        return self.help_text

    def AddToggleOption(self, text, value, flags=0):
        number = self.number_of_page * 256 + self.place
        self.shown[number] = [text, value]
        self.place += 2
        return number
    AddSliderOption = AddKeyMapOption = AddTextOption = AddToggleOption

    def AddHeaderOption(self, text):
        self.place += 2

    def AddEmptyOption(self):
        self.place += 2

    def SetCursorPosition(self, place):
        self.place = place

    def SetToggleOptionValue(self, option, value):
        self.shown[option][1] = value

    def SetInfoText(self, text):
        self.help_text = text

    def SetCursorFillMode(self, mode):
        pass

    def UnloadCustomContent(self):
        pass


def open_menu(pages: list[str], journal: object | None, mistakes: dict[str, str] | None = None):
    """The menu in a save with these pages, just opened, and the settings"""
    settings = load_script("MantellaRepository", {"Utility": SimpleNamespace()})
    vars(settings).update(EnsureEventDefaults=lambda: None, assignDefaultSettings=lambda version: None)
    game = {"MantellaStoryJournal": SimpleNamespace(Get=lambda: journal)}
    page_scripts = {name: load_script(name, game) for name in ("MantellaMCM_GeneralSettings", "MantellaMCM_WorldSettings")}
    own_variables_of_skyui = {"string MantellaMCMcurrentPage": "string MantellaMCMcurrentPage\nstring[] Pages\nstring ModName"}
    menu = load_script("MantellaMCM", {"Quest": SkyUI, **page_scripts}, {**own_variables_of_skyui, **(mistakes or {})})
    menu.repository, menu.Pages = settings, Array(pages)
    menu.OnConfigOpen()
    return menu, settings


def test_the_page(mistakes: dict[str, str] | None = None):
    calls: list[str] = []
    menu, settings = open_menu(OLD_PAGES, SimpleNamespace(OnSwitched=lambda: calls.append("switched")), mistakes)
    assert menu.Pages == OLD_PAGES + [WORLD_PAGE] # Also in a save from before the page
    assert not any("Stor" in text for text in menu.open("General"))
    options = menu.open(WORLD_PAGE)
    messages, journal = options[MESSAGES], options[JOURNAL]
    assert menu.shown[messages][1] is True and menu.shown[journal][1] is True # On in every save
    assert "wants to talk to you" in menu.help_for(messages) and "quest in your journal" in menu.help_for(journal)
    menu.OnOptionSelect(journal)
    assert settings.hideStoryQuests is True and menu.shown[journal][1] is False and calls == ["switched"] and not settings.hideStoryMessages
    menu.OnOptionSelect(messages)
    assert settings.hideStoryMessages is True and menu.shown[messages][1] is False and calls == ["switched"]
    menu.OnOptionSelect(journal)
    menu.OnOptionSelect(messages)
    assert not settings.hideStoryQuests and not settings.hideStoryMessages and menu.shown[journal][1] is True and calls == ["switched"] * 2


def test_the_help_on_the_general_page_after_the_switches_have_moved():
    """They used to be there, and a save still has their old numbers until the new page is opened"""
    menu, _ = open_menu(OLD_PAGES, None)
    menu.oid_showStoryMessages, menu.oid_showStoryQuests = 10, 12
    assert menu.open("General")["Start Conversation / Add NPC"] == 12
    assert menu.help_for(12).startswith("Either starts a conversation")


def test_with_an_older_esp():
    """Without the quest that has the script of the journal"""
    menu, settings = open_menu(OLD_PAGES + [WORLD_PAGE], None)
    menu.OnOptionSelect(menu.open(WORLD_PAGE)[JOURNAL])
    assert settings.hideStoryQuests is True


@pytest.mark.parametrize("right, wrong", [
    ("Pages.Length < 11", "Pages.Length < 10"), # A save from before never gets the page
    ("Pages[10] = PAGE_WORLD", "Pages[9] = PAGE_WORLD"),
    ("MantellaMCMcurrentPage=PAGE_WORLD", "MantellaMCMcurrentPage=PAGE_SHOUT"),
    ("MantellaMCM_WorldSettings.OptionUpdate(self,optionID, repository)", "MantellaMCM_GeneralSettings.OptionUpdate(self,optionID, repository)"),
])
def test_a_mistake_is_noticed(right, wrong):
    with pytest.raises((AssertionError, AttributeError, NameError)):
        test_the_page({right: wrong})
