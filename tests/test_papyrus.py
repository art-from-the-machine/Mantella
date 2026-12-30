"""The tool that plays the scripts of the game (papyrus.py)"""
import os
from types import SimpleNamespace

import pytest

from tests import papyrus

SCRIPT = '''Scriptname Small extends Quest
{A description
of two lines}

int property MOST = 3 autoReadonly
string property Title = "A ; in a text" auto Hidden
bool property isOn auto
Actor property PlayerRef auto

int _count = 2 ; How many

string Function Describe(string prefix, int from = 1)
    string[] Names = new string[4]
    int continue = From + 1
    NAMES[continue] = PREFIX
    if ISON && !(_COUNT != 2)
        _Count += 1
        return names[Continue] + _count + " True and none " + names.length
    ElseIf playerref == none
        Return "nobody"
    EndIf
    return ""
EndFunction

Function Greet(Quest akQuest)
    Quest other = akQuest
    OTHER.title = playerRef.getname() + Utility.randomint(1, 3)
    other.Count += 1
EndFunction

int Function Long()
    int[] numbers = new int[129]
    return numbers.Length
EndFunction
'''


@pytest.fixture
def small(tmp_path, monkeypatch):
    folder = tmp_path / "Scripts" / "Source"
    folder.mkdir(parents=True)
    (folder / "Small.psc").write_text(SCRIPT, encoding="utf-8")
    monkeypatch.setattr(papyrus, "SPELL_PATH", str(tmp_path))
    return papyrus.load_script("Small", {"Utility": SimpleNamespace(RandomInt=lambda least, most: most)})


def test_properties_have_their_values(small):
    assert (small.MOST, small.Title, small.isOn, small.PlayerRef, small._count) == (3, "A ; in a text", False, None, 2)


def test_capital_and_small_letters_are_the_same_and_python_words_are_names(small):
    assert small.Describe("Hello") == "nobody"
    small.isOn = True
    assert small.Describe("Hello") == "Hello3 True and none 4" and small._count == 3


def test_what_belongs_to_other_things(small):
    small.PlayerRef = SimpleNamespace(GetName=lambda: "Ado")
    quest = SimpleNamespace(Title="", Count=1)
    small.Greet(quest)
    assert (quest.Title, quest.Count) == ("Ado3", 2)


def test_an_array_that_the_game_does_not_allow(small):
    with pytest.raises(AssertionError, match="for 129 with new"):
        small.Long()


@pytest.mark.parametrize("name", ["MantellaConstants", "MantellaListenerScript", "MantellaMCM", "MantellaMCM_GeneralSettings", "MantellaMCM_WorldSettings", "MantellaMeetings", "MantellaRepository", "MantellaStoryJournal"])
def test_every_line_of_the_scripts_around_the_stories_can_be_read(name: str):
    if not os.path.exists(papyrus.SPELL_PATH):
        pytest.skip(f"{papyrus.SPELL_PATH} not found")
    assert papyrus.load_script(name, {"Utility": SimpleNamespace()})
