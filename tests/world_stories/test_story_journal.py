"""The stories in the player's journal: the real script MantellaStoryJournal.psc of Mantella-Spell, in a small made-up game (journal_game.py)"""
import os
import re
import struct

import pytest

from src.http.communication_constants import communication_constants as comm_consts
from src.world_stories.story_journal import MOST_PEOPLE, MOST_STORIES
from tests.papyrus import SPELL_PATH
from tests.world_stories.journal_game import FIRST_QUEST, FIRST_TEXT, JOURNAL, JournalGame, story
from tests.world_stories.test_story_meetings import INN, in_story, records

NAMES = ["Idolaf", "Brenuin", "Ysolda", "Hulda", "Mikael", "Saadia", "Nazeem", "Olfina", "Jon", "Carlotta"]
IDOLAF, BRENUIN, YSOLDA, HULDA = NAMES[:4]


@pytest.fixture
def game() -> JournalGame:
    return JournalGame(None, *NAMES)


# --- One story ---

@pytest.mark.parametrize("count", [1, 2, 3, 8, 9])
def test_a_story_appears(game, count):
    game.hear(story(1, *NAMES[:count]))
    assert game.stories_shown == {"Story 1": ("The text of 1, 1|0", NAMES[:min(count, 8)])} # The main person is at the top
    assert not game.quests[0].is_active and game.notices[0] == "Started: Story 1" and game.notices[-1] == f"Talk to {IDOLAF}"
    assert len(game.notices) == 1 + min(count, 8) and game.quests[0].starts == 1


def test_the_same_news_change_nothing(game):
    game.hear(story(1, *NAMES[:3]))
    notices, writes = list(game.notices), game.writes
    for _ in range(3):
        game.hear(story(1, *NAMES[:3]))
    assert game.notices == notices and game.writes == writes and game.quests[0].starts == 1


def test_no_text_and_a_very_long_one(game):
    game.hear(story(1, IDOLAF, text=""), story(2, HULDA, text="long " * 400))
    assert [text for text, _ in game.stories_shown.values()] == [" ", "long " * 400]


def test_a_new_title_and_a_new_text(game):
    """The player has changed them on the World tab. Nothing else happens"""
    game.hear(story(1, IDOLAF, BRENUIN))
    game.talk(game.known[BRENUIN])
    game.end_talk()
    notices = list(game.notices)
    game.hear(story(1, IDOLAF, BRENUIN, title="The Lute", text="It is gone."))
    assert game.stories_shown == {"The Lute": ("It is gone.", [IDOLAF, f"{BRENUIN} +"])} and game.notices == notices


def test_the_next_step(game):
    """Other people, a new text, and nobody is ticked off any more. The story stays selected"""
    game.hear(story(1, IDOLAF, BRENUIN, YSOLDA))
    game.talk(game.known[IDOLAF])
    game.end_talk()
    game.select(1)
    game.notices.clear()
    game.hear(story(1, IDOLAF, HULDA, step="2|a"))
    assert game.stories_shown == {"Story 1": ("The text of 1, 2|a", [IDOLAF, HULDA])}
    assert game.quest(1).is_active and game.notices == [f"Talk to {HULDA}", f"Talk to {IDOLAF}"] and game.quest(1).starts == 1


def test_a_story_that_is_not_selected_stays_so(game):
    game.hear(story(1, IDOLAF))
    game.hear(story(1, IDOLAF, step="2|a"))
    assert not game.quest(1).is_active
    game.select(1)
    game.hear(story(1, IDOLAF, step="3|a"))
    game.quest(1).is_active = False # The player selects something else
    game.hear(story(1, IDOLAF, BRENUIN, step="3|a"))
    game.hear(story(1, IDOLAF, step="4|a"))
    assert not game.quest(1).is_active


def test_the_first_step_written_again(game):
    game.hear(story(1, IDOLAF, BRENUIN))
    game.talk(game.known[IDOLAF])
    game.end_talk()
    game.hear(story(1, IDOLAF, YSOLDA, step="1|5"))
    assert game.people(1) == [IDOLAF, YSOLDA]


# --- Whoever talks to the player ---

def test_somebody_is_ticked_off(game):
    game.hear(story(1, IDOLAF, BRENUIN), story(2, HULDA, BRENUIN))
    game.talk(game.known[BRENUIN])
    assert game.people(1) == [IDOLAF, f"{BRENUIN} +"] and game.people(2) == [HULDA, f"{BRENUIN} +"]


def test_a_conversation_without_the_player(game):
    game.hear(story(1, IDOLAF, BRENUIN))
    game.talk(game.known[IDOLAF], with_player=False)
    assert game.people(1) == [IDOLAF, BRENUIN]
    game.talking.append(game.player) # They join later
    game.stories.OnSomebodyJoined(game.player)
    assert game.people(1) == [f"{IDOLAF} +", BRENUIN]


def test_a_conversation_with_somebody_who_is_in_no_story(game):
    game.talk(game.known[MIKAEL := "Mikael"])
    game.hear(story(1, IDOLAF))
    game.talk(game.known[MIKAEL])
    assert game.people(1) == [IDOLAF]


def test_ticks_stay_while_the_people_of_a_step_change(game):
    """Somebody who could not be found before is there now, and somebody else is gone"""
    del game.known[YSOLDA]
    game.hear(story(1, IDOLAF, YSOLDA, BRENUIN))
    assert game.people(1) == [IDOLAF, BRENUIN]
    game.talk(game.known[BRENUIN], game.known[IDOLAF])
    game.end_talk()
    game.add(YSOLDA)
    game.known[IDOLAF].is_dead = True
    game.hear(story(1, IDOLAF, YSOLDA, BRENUIN))
    assert game.people(1) == [YSOLDA, f"{BRENUIN} +"]
    game.hear(story(1, IDOLAF, BRENUIN, YSOLDA))
    assert game.people(1) == [f"{BRENUIN} +", YSOLDA]


def test_somebody_is_found_later(game):
    """Their line comes between the others, with the main person still at the top"""
    del game.known[BRENUIN]
    game.hear(story(1, IDOLAF, BRENUIN, YSOLDA))
    assert game.people(1) == [IDOLAF, YSOLDA]
    game.notices.clear()
    game.add(BRENUIN)
    game.hear(story(1, IDOLAF, BRENUIN, YSOLDA))
    assert game.people(1) == [IDOLAF, BRENUIN, YSOLDA] and f"Talk to {YSOLDA}" not in game.notices


@pytest.mark.parametrize("reason, is_shown", [("dead", False), ("disabled", False), ("asleep", True), ("in combat", True)])
def test_who_has_no_line(game, reason, is_shown):
    game.known[BRENUIN].reason = reason
    game.hear(story(1, IDOLAF, BRENUIN, YSOLDA))
    assert (BRENUIN in game.people(1)) is is_shown and game.people(1)[0] == IDOLAF


def test_nobody_is_found(game):
    game.known.clear()
    game.hear(story(1, IDOLAF, BRENUIN))
    assert game.stories_shown == {"Story 1": ("The text of 1, 1|0", [])}


# --- Several stories ---

def test_five_stories_and_a_new_one(game):
    game.hear(*(story(number, NAMES[number]) for number in range(1, 6)))
    game.select(3)
    game.hear(*(story(number, NAMES[number]) for number in range(1, 7)))
    assert list(game.stories_shown) == [f"Story {number}" for number in range(1, 7)]
    assert [game.quest(number).is_active for number in range(1, 7)] == [False, False, True, False, False, False]


def test_fifty_stories_with_eight_people_each_and_more_after_them(game):
    for number in range(400):
        game.add(f"Person{number}")
    people = {number: [f"Person{(number - 1) * 8 + i}" for i in range(8)] for number in range(1, 51)}
    game.hear(*(story(number, *people[number]) for number in people))
    assert len(game.stories_shown) == 50 and all(game.people(number) == people[number] for number in people)
    game.talk(game.known["Person399"])
    assert game.people(50)[-1] == "Person399 +"
    game.hear(*(story(number, *people[number]) for number in people), story(51, IDOLAF)) # There is no room
    assert len(game.stories_shown) == 50
    ended = [story(number, step="6|x", ended=True) for number in (7, 3)]
    others = [story(number, *people[number]) for number in people if number not in (3, 7)]
    game.hear(*others, *ended)
    assert list(game.completed) == ["Story 3", "Story 7"] and len(game.stories_shown) == 48
    game.hear(*others, story(51, IDOLAF), *ended) # Story 7 has ended first
    assert list(game.completed) == ["Story 3"] and game.people(51) == [IDOLAF]
    game.hear(*others, story(51, IDOLAF), story(52, HULDA), *ended)
    assert game.completed == {} and game.people(52) == [HULDA] and len(game.stories_shown) == 50


def test_a_story_ends_and_another_one_begins_with_the_same_news(game):
    game.hear(*(story(number, IDOLAF) for number in range(1, 51)))
    game.hear(*(story(number, IDOLAF) for number in range(2, 52)), story(1, step="6|x", ended=True))
    assert game.completed == {} and len(game.stories_shown) == 50 and game.people(51) == [IDOLAF]


# --- The end ---

def test_the_last_step(game):
    game.hear(story(1, IDOLAF, BRENUIN), story(2, HULDA))
    game.select(1)
    game.notices.clear()
    game.hear(story(2, HULDA), story(1, step="6|x", ended=True))
    assert game.completed == {"Story 1": "The text of 1, 6|x"} and list(game.stories_shown) == ["Story 2"] and game.notices == ["Completed: Story 1"]
    game.hear(story(2, HULDA), story(1, step="6|x", ended=True))
    game.hear(story(2, HULDA)) # Long ago
    assert list(game.completed) == ["Story 1"] and game.notices == ["Completed: Story 1"]
    game.hear(story(2, HULDA), story(3, YSOLDA))
    assert list(game.completed) == ["Story 1"] # There are other free quests


def test_a_story_that_was_over_before_the_journal_knew_of_it(game):
    game.hear(story(1, step="6|x", ended=True))
    assert game.completed == {} and game.stories_shown == {} and game.notices == []


def test_a_story_that_is_over_goes_on_after_steps_were_deleted(game):
    game.hear(story(1, IDOLAF, step="5|x"))
    game.hear(story(1, step="6|x", ended=True))
    game.hear(story(1, IDOLAF, BRENUIN, step="4|x"))
    assert game.completed == {} and game.people(1) == [IDOLAF, BRENUIN]


def test_a_story_is_deleted(game):
    game.hear(story(1, IDOLAF), story(2, HULDA))
    game.hear(story(2, HULDA))
    assert list(game.stories_shown) == ["Story 2"] and game.completed == {}
    game.hear(story(2, HULDA), story(3, BRENUIN)) # In the free quest
    assert game.quests[0].name == "Story 3" and game.people(3) == [BRENUIN]


def test_world_stories_is_turned_off(game):
    game.hear(story(1, IDOLAF), story(2, HULDA))
    game.hear(story(2, HULDA), story(1, ended=True, step="6|x"))
    assert game.stories.HasStories()
    game.hear(is_over=True)
    assert game.stories_shown == {} and list(game.completed) == ["Story 1"] and not game.stories.HasStories()


def test_news_of_an_older_mantella(game):
    """It sends none of the lists"""
    game.hear()
    assert game.stories_shown == {} and not game.stories._people # Nothing is looked at


# --- Meetings ---

def test_somebody_waits_because_of_a_story(game):
    """They keep their line in the story, and have another one for the meeting"""
    game.hear(story(1, IDOLAF, BRENUIN, YSOLDA))
    game.notices.clear()
    game.hear(story(1, IDOLAF, BRENUIN, YSOLDA), waiting=(in_story(BRENUIN, INN, "w1"),))
    assert game.people(1) == [IDOLAF, BRENUIN, YSOLDA] and game.journal == [f"Meet {BRENUIN} at The Bannered Mare"] and game.notices == []
    game.talk(game.known[BRENUIN])
    assert game.people(1) == [IDOLAF, f"{BRENUIN} +", YSOLDA]
    game.end_talk()
    game.hear(story(1, IDOLAF, BRENUIN, YSOLDA))
    assert game.people(1) == [IDOLAF, f"{BRENUIN} +", YSOLDA] and game.journal == [] and f"Talk to {YSOLDA}" not in game.notices


def test_somebody_agrees_on_a_meeting_and_misses_the_player(game):
    game.hear(story(1, IDOLAF, BRENUIN))
    game.agree(game.known[IDOLAF])
    game.settle()
    assert game.people(1) == [IDOLAF, BRENUIN] and len(game.journal) == 1
    game.wait(24)
    game.settle()
    assert game.people(1) == [IDOLAF, BRENUIN] and game.journal == []


def test_a_meeting_after_which_somebody_is_ticked_off(game):
    game.hear(story(1, IDOLAF, BRENUIN))
    game.agree(game.known[IDOLAF], hour=13)
    game.settle()
    game.wait(1.5)
    game.go(INN)
    assert "meet here now" in game.talk(game.known[IDOLAF])[0]
    assert game.people(1) == [f"{IDOLAF} +", BRENUIN]


def test_the_player_hears_of_the_meeting_after_the_last_step(game):
    game.hear(story(1, IDOLAF, BRENUIN))
    game.hear(story(1, step="6|x", ended=True), waiting=(in_story(IDOLAF, INN, "w1"),))
    assert list(game.completed) == ["Story 1"] and game.journal == [f"Meet {IDOLAF} at The Bannered Mare"]


# --- The switch ---

def test_the_switch_is_turned_off_and_on(game):
    game.hear(story(1, IDOLAF, BRENUIN), story(2, HULDA, YSOLDA))
    game.talk(game.known[BRENUIN])
    game.end_talk()
    game.select(1)
    before = game.stories_shown
    game.switch(False)
    assert game.stories_shown == {} and game.completed == {} and not any(quest.is_running for quest in game.quests)
    game.switch(True)
    assert game.stories_shown == before and game.quest(1).is_active and not game.quest(2).is_active


def test_what_happens_while_the_switch_is_off(game):
    """A new step, somebody who talks, a new story, and an ending without a notice"""
    game.hear(story(1, IDOLAF, BRENUIN), story(2, HULDA), story(3, YSOLDA))
    game.select(1)
    game.switch(False)
    game.notices.clear()
    game.hear(story(1, IDOLAF, YSOLDA, step="2|a"), story(3, YSOLDA), story(4, "Jon"), story(2, step="6|x", ended=True))
    game.talk(game.known[YSOLDA])
    game.end_talk()
    assert game.stories_shown == {} and game.completed == {} and game.notices == [] and game.stories.HasStories()
    game.switch(True)
    assert {title: people for title, (_, people) in game.stories_shown.items()} == {"Story 1": [IDOLAF, f"{YSOLDA} +"], "Story 3": [f"{YSOLDA} +"], "Story 4": ["Jon"]}
    assert game.completed == {} and game.quest(1).is_active


def test_the_switch_is_used_twice_before_the_menu_is_closed(game):
    game.hear(story(1, IDOLAF))
    game.notices.clear()
    game.repository.hideStoryQuests = True
    game.stories.OnSwitched()
    game.switch(True)
    assert game.people(1) == [IDOLAF] and game.notices == [] and game.quest(1).starts == 1


def test_an_ending_arrives_before_the_menu_is_closed(game):
    game.hear(story(1, IDOLAF))
    game.repository.hideStoryQuests = True
    game.hear(story(1, step="6|x", ended=True))
    assert game.stories_shown == {} and game.completed == {}


def test_what_was_completed_stays(game):
    game.hear(story(1, IDOLAF))
    game.hear(story(1, step="6|x", ended=True))
    game.switch(False)
    game.switch(True)
    assert list(game.completed) == ["Story 1"]


# --- Saves ---

def test_the_same_save_is_loaded(game):
    """The names and the lines are not kept in it"""
    game.hear(story(1, IDOLAF, BRENUIN), story(2, HULDA), story(3, YSOLDA))
    game.hear(story(1, IDOLAF, BRENUIN), story(2, HULDA), story(3, step="6|x", ended=True))
    game.talk(game.known[BRENUIN])
    game.end_talk()
    game.select(1)
    shown, completed = game.stories_shown, game.completed
    game.notices.clear()
    game.load()
    assert (game.stories_shown, game.completed) == (shown, completed) and game.quest(1).is_active and game.notices == []
    assert game.quests[2].name == "Story 3"


def test_an_older_save_is_loaded(game):
    game.hear(story(1, IDOLAF, BRENUIN))
    game.select(1)
    saved, before = game.save(), game.stories_shown
    game.hear(story(1, HULDA, step="2|a"), story(2, YSOLDA))
    game.hear(story(2, YSOLDA), story(1, step="3|x", ended=True))
    game.load(saved)
    assert game.stories_shown == before and game.completed == {} and game.quest(1).is_active
    game.hear(story(1, IDOLAF, BRENUIN))
    assert game.stories_shown == before


def test_a_save_from_before_the_stories_were_in_the_journal(game):
    game.stories.is_running = False
    game.load()
    assert game.stories.IsRunning() and game.stories_shown == {}
    game.hear(story(1, IDOLAF))
    assert game.people(1) == [IDOLAF]


def test_a_save_that_was_made_during_the_work(game):
    game.stories._isWorking = True
    game.load()
    game.hear(story(1, IDOLAF))
    assert game.people(1) == [IDOLAF]


def test_the_daily_message_says_whether_there_are_stories(game):
    has_waiting = comm_consts.KEY_WORLDSTORIES_HASWAITING
    assert not game.daily_message()[has_waiting]
    game.hear(story(1, IDOLAF))
    assert game.daily_message()[has_waiting]
    game.switch(False)
    assert game.daily_message()[has_waiting] # Mantella still has to say if World Stories is off
    game.hear(is_over=True)
    assert not game.daily_message()[has_waiting]


# --- What can go wrong ---

def test_a_quest_does_not_start(game):
    """It is tried again with the next news"""
    game.can_quests_start = False
    game.hear(story(1, IDOLAF))
    assert game.stories_shown == {}
    game.can_quests_start = True
    game.quests[0].is_running = False
    game.hear(story(1, IDOLAF))
    assert game.people(1) == [IDOLAF]


def test_news_while_the_ones_before_are_still_at_work(game):
    """The script waits, and the next news come meanwhile"""
    find = game.quests[1].Start

    def start():
        find()
        if game.quests[1].starts == 1:
            game.hear(story(2, HULDA, step="2|a"), story(3, YSOLDA))
    game.quests[1].Start = start
    game.hear(story(1, IDOLAF), story(2, HULDA))
    assert {title: text for title, (text, _) in game.stories_shown.items()} == {"Story 2": "The text of 2, 2|a", "Story 3": "The text of 3, 1|0"}


def test_lists_that_do_not_fit_together(game):
    game.hear(story(1, IDOLAF))
    reply = {comm_consts.KEY_WORLDSTORIES_NEWSNUMBER: game.listener._storyNewsNumber, comm_consts.KEY_WORLDSTORIES_JOURNALNUMBERS: ["1"]}
    game.take(reply | {key: [] for key in (comm_consts.KEY_WORLDSTORIES_JOURNALSTEPS, comm_consts.KEY_WORLDSTORIES_JOURNALTITLES, comm_consts.KEY_WORLDSTORIES_JOURNALTEXTS,
                                           comm_consts.KEY_WORLDSTORIES_JOURNALENDED, comm_consts.KEY_WORLDSTORIES_JOURNALCOUNTS)})
    assert game.stories_shown == {}


# --- Mistakes on purpose: does a test notice them? ---

MISTAKES = [
    ("int i = MOST_PEOPLE() - 1\n    while i >= 0", "int i = 0\n    while i < 0", test_the_next_step),
    ("elseIf isBelowNew || !_haveLines[j]", "elseIf !_haveLines[j]", test_somebody_is_found_later),
    ("if _haveTalked[j] ; Showing", "if false ; Showing", test_the_switch_is_turned_off_and_on),
    ("if _wereSelected[story] ;", "if true ;", test_five_stories_and_a_new_one),
    ("_wereSelected[story] = true", "_wereSelected[story] = false", test_the_switch_is_turned_off_and_on),
    ("        _wereSelected[story] = false\n        shown", "        shown", test_a_story_that_is_not_selected_stays_so),
    ("if _steps[i] != step", "if false", test_the_next_step),
    ("if _steps[i] != step", "if true", test_the_same_news_change_nothing),
    ("shown.Reset()", "shown.Stop()", test_the_switch_is_turned_off_and_on),
    ("_endings[i] < _endings[oldest]", "_endings[i] > _endings[oldest]", test_fifty_stories_with_eight_people_each_and_more_after_them),
    ("QuestOf(i).CompleteQuest()", "Forget(i)", test_the_last_step),
    ("elseIf !isShown || !_areInJournal[i]", "elseIf false", test_an_ending_arrives_before_the_menu_is_closed),
    ("_writesAgain = true", "_writesAgain = false", test_the_same_save_is_loaded),
    ("    _isWorking = false ; In case", "    ; In case", test_a_save_that_was_made_during_the_work),
    ("text = \" \"", "text = \"\"", test_no_text_and_a_very_long_one),
    ("!conversation.IsPlayerInConversation()", "false", test_a_conversation_without_the_player),
    ("i = _people.Find(person, i + 1)", "i = -1", test_somebody_is_ticked_off),
    ("isThere = person && !MantellaMeetings.IsNotThere(reasons[first + i])", "isThere = person", test_ticks_stay_while_the_people_of_a_step_change),
    ("first += size", "first += 0", test_fifty_stories_with_eight_people_each_and_more_after_them),
    ("Utility.CreateFormArray(400)", "new Form[400]", test_the_next_step),
    ("_worksAgain = true\n        return", "return", test_news_while_the_ones_before_are_still_at_work),
]


@pytest.mark.parametrize("right, wrong, test", MISTAKES, ids=[f"{number} {right[:40]}" for number, (right, _, _) in enumerate(MISTAKES)])
def test_the_tests_notice_mistakes(right, wrong, test):
    game = JournalGame({right: wrong}, *NAMES)
    with pytest.raises((AssertionError, KeyError, IndexError)):
        test(game)


# --- Mantella.esp ---

def test_the_quests_in_the_esp_are_those_the_script_uses(game):
    with open(os.path.join(SPELL_PATH, "Mantella.esp"), "rb") as f:
        found = {form_id: (kind, fields) for kind, form_id, fields in records(f.read())}
    script = game.stories
    assert (script.FIRST_QUEST(), script.FIRST_TEXT()) == (FIRST_QUEST, FIRST_TEXT) and (script.MOST_STORIES(), script.MOST_PEOPLE()) == (MOST_STORIES, MOST_PEOPLE)
    names = set()
    for i in range(MOST_STORIES):
        kind, fields = found[0x05000000 + FIRST_QUEST + i]
        values = dict(fields)
        flags, _, _, _, quest_type = struct.unpack("<HBBII", values["DNAM"])
        assert (kind, flags, quest_type) == ("QUST", 0, 8) and "VMAD" not in values # A side quest that only runs while it has a story
        aliases = [struct.unpack("<I", value)[0] for name, value in fields if name == "ALST"]
        assert aliases == [*(script.FIRST_PERSON() + n for n in range(MOST_PEOPLE)), script.TEXT_ALIAS()]
        assert [struct.unpack("<H", value)[0] for name, value in fields if name == "QOBJ"] == [script.FIRST_LINE() + n for n in range(MOST_PEOPLE)]
        assert [struct.unpack("<i", value[:4])[0] for name, value in fields if name == "QSTA"] == [script.FIRST_PERSON() + n for n in range(MOST_PEOPLE)]
        assert [struct.unpack("<H", value[:2])[0] for name, value in fields if name == "INDX"] == [script.TEXT_STAGE()]
        assert values["CNAM"] == b"<Alias=Text>\0" and [value for name, value in fields if name == "ALID"][-1] == b"Text\0"
        text_kind, text_fields = found[0x05000000 + FIRST_TEXT + i]
        assert text_kind == "MISC" and "FULL" in dict(text_fields) and "MODL" not in dict(text_fields)
        names |= {values["EDID"], dict(text_fields)["EDID"]}
    assert len(names) == 2 * MOST_STORIES
    kind, fields = found[0x05000000 + JOURNAL]
    values = dict(fields)
    assert kind == "QUST" and b"MantellaStoryJournal" in values["VMAD"] and struct.unpack("<H", values["DNAM"][:2])[0] & 1 and "QOBJ" not in values # It always runs
    with open(os.path.join(SPELL_PATH, "Scripts", "Source", "MantellaStoryJournal.psc"), encoding="utf-8") as f:
        text = f.read()
    properties = re.findall(r"^\w+ Property (\w+) Auto", text, re.MULTILINE)
    assert len(properties) == 4 and all(name.encode() in values["VMAD"] for name in properties)
    assert f'GetFormFromFile(0x00{JOURNAL:X}, "Mantella.esp")' in text


def test_the_text_files_of_the_esp():
    folder = os.path.join(SPELL_PATH, "Spriggit_data")
    assert len([name for name in os.listdir(os.path.join(folder, "Quests")) if name.startswith("MantellaStory")]) == MOST_STORIES + 1
    assert len(os.listdir(os.path.join(folder, "MiscItems"))) == MOST_STORIES
