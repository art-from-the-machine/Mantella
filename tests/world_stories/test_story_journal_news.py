"""What the game hears about the stories for the player's journal (story_journal.py), and the form in which it is sent"""
import random
from dataclasses import replace

import pytest

from src.http.communication_constants import communication_constants as comm_consts
from src.world_stories import game_messages
from src.world_stories.game_news import GameNews
from src.world_stories.story import PersonRef
from src.world_stories.story_journal import DAYS_AFTER_THE_END, MOST_PEOPLE, MOST_STORIES, JournalStory
from tests.world_stories.story_world import WORLD_ID, World, is_nobody_expected

ANNA, BJORN, CARLA, DAGNY = "Anna Longhair", "Bjorn Oakhand", "Carla Swift", "Dagny Bluecloak"
JOURNAL_KEYS = (comm_consts.KEY_WORLDSTORIES_JOURNALNUMBERS, comm_consts.KEY_WORLDSTORIES_JOURNALSTEPS, comm_consts.KEY_WORLDSTORIES_JOURNALTITLES,
                comm_consts.KEY_WORLDSTORIES_JOURNALTEXTS, comm_consts.KEY_WORLDSTORIES_JOURNALENDED, comm_consts.KEY_WORLDSTORIES_JOURNALCOUNTS)
PEOPLE_KEYS = (comm_consts.KEY_WORLDSTORIES_JOURNALNAMES, comm_consts.KEY_WORLDSTORIES_JOURNALBASEIDS, comm_consts.KEY_WORLDSTORIES_JOURNALREFIDS)


def journal(world: World) -> tuple[JournalStory, ...]:
    return world.stories.news(WORLD_ID).journal


def only(world: World) -> JournalStory:
    stories = journal(world)
    assert len(stories) == 1, stories
    return stories[0]


def names(story: JournalStory) -> list[str]:
    return [person.name for person in story.people]


# --- The text and the people of each step ---

def test_the_first_step(world: World):
    story = world.with_story()
    shown = only(world)
    assert (shown.number, shown.title, shown.text, shown.has_ended) == (1, story.title, story.just_happened, False)
    assert names(shown) == [ANNA, *(other.person.name for other in story.others)] and len(shown.people) == 3
    assert shown.people[0] == world.person(ANNA)
    assert is_nobody_expected(world.stories.news(WORLD_ID))


def test_a_later_step_without_the_main_person(world: World):
    world.with_story()
    first = only(world)
    world.writer.change = lambda data: [version.update(people=[BJORN]) for version in data["versions"]] and None
    world.day(11)
    shown = only(world)
    assert shown.text == world.story.steps[1].why_now and shown.text.startswith("why ") and shown.step_id != first.step_id
    assert names(shown) == [ANNA, BJORN] # She is always the first one


def test_whoever_only_heard_of_a_step(world: World):
    world.with_story()
    world.judge.change = lambda data: data["memories"].append({"name": DAGNY, "text": "Dagny Bluecloak heard of it."})
    world.writer.joins = 2
    world.day(11)
    assert set(names(only(world))) == {entry.person.name for entry in world.story.steps[1].memories} | {ANNA}


def test_the_last_step(world: World):
    world.with_story(2)
    world.writer.status = "ends"
    world.day(12)
    shown = only(world)
    assert shown.has_ended and shown.people == () and shown.text == world.story.steps[2].why_now
    world.day(12 + DAYS_AFTER_THE_END)
    assert only(world) == shown
    world.day(13 + DAYS_AFTER_THE_END)
    assert journal(world) == ()


def test_the_main_person_has_died(world: World):
    world.with_story(2)
    before = only(world)
    world.is_like(ANNA, dead=True)
    world.day(12)
    world.day(13)
    assert world.story.is_over() and only(world).has_ended and only(world).text == before.text


def test_a_step_written_ahead_waits_for_its_day(world: World):
    world.with_story()
    first = only(world)
    world.press(world.stories.write_to_the_end(WORLD_ID, 1))
    steps = world.story.steps
    assert len(steps) > 2 and only(world) == first
    for step in steps[1:]:
        world.day(step.day)
        assert only(world).text == [step.why_now for step in steps if step.day <= world.today][-1]
    assert only(world).has_ended


def test_the_names_of_the_game(world: World):
    """In a game that is not in English"""
    world.is_like(ANNA, game_name="Anna Langhaar", game_ref_id="00F001")
    world.with_story()
    world.day(11)
    assert only(world).people[0] == PersonRef("Anna Langhaar", world.person(ANNA).base_id, "00F001")


def test_more_people_than_there_are_lines(world: World):
    world.with_story(2)
    with world.store.changing() as record:
        entries = record.stories[0].steps[1].memories
        entries += [replace(entries[0], person=PersonRef(f"Guest{number} Longname")) for number in range(12)]
    assert len(only(world).people) == MOST_PEOPLE and names(only(world))[0] == ANNA


def test_signs_the_game_cannot_show(world: World):
    world.writer.change = lambda data: [story.update(title="Anna’s “Lute” — Lost…", just_happened="It is <gone>\n and – well…  gone.") for story in data["stories"]] and None
    world.with_story()
    assert only(world).title == "Anna's \"Lute\" - Lost..." and only(world).text == "It is (gone) and - well... gone."


# --- What changes afterwards ---

def test_the_player_changes_the_title_and_the_first_text(world: World):
    """It stays the same step, so the game only replaces the texts"""
    world.with_story()
    before = only(world)
    with world.store.changing() as record:
        record.stories[0].title, record.stories[0].just_happened = "The Lute", "The lute is gone."
    shown = only(world)
    assert (shown.title, shown.text, shown.step_id, shown.people) == ("The Lute", "The lute is gone.", before.step_id, before.people)
    assert world.stories.news(WORLD_ID).id != GameNews(journal=(before,)).id


def test_steps_written_again(world: World):
    world.with_story()
    first = only(world)
    world.time += 5
    world.press(world.stories.write_step_again(WORLD_ID, 1, 1))
    again = only(world)
    assert again.number == first.number and again.step_id != first.step_id and again.text != first.text
    world.day(11)
    second = only(world)
    world.press(world.stories.write_step_again(WORLD_ID, 1, 2))
    assert only(world).step_id != second.step_id and only(world).text != second.text


def test_rewind_and_delete(world: World):
    world.with_story()
    first = only(world)
    world.day(11)
    world.stories.rewind(WORLD_ID, 1, 1)
    assert only(world) == first
    world.stories.delete_story(WORLD_ID, 1)
    assert world.stories.news(WORLD_ID) == GameNews()


def test_older_saves(world: World):
    world.with_story()
    first = only(world)
    world.day(11)
    second = only(world)
    world.load_save(10)
    assert only(world) == first
    world.load_save(9)
    assert journal(world) == ()
    world.day(11)
    assert only(world) == second


def test_an_older_save_before_the_end(world: World):
    world.with_story(2)
    running = only(world)
    world.writer.status = "ends"
    world.day(12)
    assert only(world).has_ended
    world.load_save(11)
    assert only(world) == running


def test_the_same_after_mantella_was_closed(world: World):
    world.with_story(2)
    before = world.stories.news(WORLD_ID)
    world.start_again()
    assert world.stories.news(WORLD_ID) == before and world.stories.news(WORLD_ID).id == before.id


# --- When it is sent ---

def test_without_summaries_nobody_comes_but_the_journal_has_the_story(world: World):
    world.judge.wants = {ANNA: "She needs help"}
    world.with_story()
    assert world.shown
    shown = only(world)
    world.config.world_stories_talks_are_remembered = False
    assert is_nobody_expected(world.stories.news(WORLD_ID)) and only(world) == shown


def test_world_stories_is_turned_off(world: World):
    world.with_story()
    world.config.world_stories_enabled = False
    assert world.stories.news(WORLD_ID) == GameNews(is_over=True)


def test_several_stories_and_somebody_who_waits(world: World):
    world.with_waiting(ANNA)
    other = world.press(world.stories.start_story(WORLD_ID, world.person("Freya Stone"), ""))
    assert not other.has_failed, other.message
    assert [story.number for story in journal(world)] == [1, 2] and world.waiting == [ANNA] and ANNA in names(journal(world)[0]) # The game leaves her line out


def test_more_stories_than_there_is_room_for(world: World, caplog):
    world.with_story()
    with world.store.changing() as record:
        template = record.stories[0].to_dict()
        for number in range(2, MOST_STORIES + 3):
            record.stories.append(type(record.stories[0]).from_dict(template | {"number": number}))
        random.Random(1).shuffle(record.stories)
    assert [story.number for story in journal(world)] == list(range(1, MOST_STORIES + 1)) and journal(world)
    assert sum("room for 50 running stories, so the newest 2 of them are not in it" in entry.getMessage() for entry in caplog.records) in (0, 1) # Off or once


# --- The message ---

def test_the_message():
    stories = (JournalStory(3, "2|abc", "The Lute", "It is gone.", (PersonRef("Jon", "00A001", "00B001"), PersonRef("Olfina", "00A002"))),
               JournalStory(5, "1|7", "The Ring", "", (PersonRef("Idolaf"),)), JournalStory(1, "6|x", "The End", "Over.", (), True))
    reply = game_messages.write_news({}, GameNews(journal=stories))
    assert [reply[key] for key in JOURNAL_KEYS] == [["3", "5", "1"], ["2|abc", "1|7", "6|x"], ["The Lute", "The Ring", "The End"], ["It is gone.", "", "Over."],
                                                    ["0", "0", "1"], ["2", "1", "0"]]
    assert [reply[key] for key in PEOPLE_KEYS] == [["Jon", "Olfina", "Idolaf"], ["00A001", "00A002", ""], ["00B001", "", ""]]


@pytest.mark.parametrize("stories, missing", [((), JOURNAL_KEYS + PEOPLE_KEYS), ((JournalStory(1, "6|x", "The End", "Over.", (), True),), PEOPLE_KEYS)])
def test_no_empty_lists(stories, missing):
    """The add-on can't read them"""
    reply = game_messages.write_news({}, GameNews(journal=stories))
    assert not any(key in reply for key in missing) and all(key in reply for key in JOURNAL_KEYS if key not in missing)
