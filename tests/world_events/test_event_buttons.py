"""The buttons of World Events, and changing an event by hand"""
import logging

import pytest

from src.world_events.event_editor import TEXT_FIELDS
from src.world_stories.editable_list import ChangeRefused
from src.world_stories.story import GONE, PersonRef
from tests.world_events.event_world import ANNA, BJORN, KARI, LEIF, RIFTEN_NAMES, WHITERUN_NAMES, WORLD_ID, EventWorld, names_in, names_of, section

OTHERS = "## Other People that might get involved"


@pytest.fixture
def quiet(world: EventWorld) -> EventWorld:
    """Day 10, and no event happens by itself"""
    world.only_buttons()
    world.day(10)
    return world


# --- Start an Event ---

def test_start_an_event_in_the_hold_of_the_player(world: EventWorld):
    world.only_buttons()
    world.day(10, "the_rift")
    job = world.start()
    event = world.event
    assert not job.has_failed and job.message == f"{event.title} has happened, an event about {event.main.name}. You can read it on the World tab."
    assert event.main.name in RIFTEN_NAMES and event.hold == "the_rift" and event.day == 10


def test_start_an_event_although_all_places_are_taken(world: EventWorld):
    world.config.world_events_additional = 0
    world.day(10)
    taken = names_of(world.event)
    assert not world.start().has_failed
    assert len(world.all) == 2 and not names_of(world.all[1]) & taken


def test_start_an_event_about_an_npc_in_another_hold(quiet: EventWorld):
    assert not quiet.start("Mjoll Rook").has_failed
    assert quiet.event.main.name == "Mjoll Rook" and quiet.event.hold == "the_rift" and names_of(quiet.event) <= RIFTEN_NAMES


def test_start_an_event_about_somebody_whose_home_is_not_known(quiet: EventWorld):
    quiet.game.add("Olga Nowhere", tags="merchant")
    assert not quiet.start("Olga Nowhere").has_failed
    assert quiet.event.hold == "whiterun_hold" and names_of(quiet.event) - {"Olga Nowhere"} <= WHITERUN_NAMES


@pytest.mark.parametrize("tag,expected", [("the_companions", {"Freya Stone", "Gunnar Ash"}), ("book_club", {ANNA, KARI})])
def test_start_an_event_with_a_tag(quiet: EventWorld, tag, expected):
    """Also with one that is in no list of a hold"""
    tags = quiet.game.character_df.set_index("name")["tags"]
    for name in (ANNA, KARI):
        quiet.game.set(name, "tags", tags[name] + ",book_club")
    assert not quiet.start(tag=tag).has_failed
    assert names_of(quiet.event) == expected and quiet.event.tag == tag


def test_a_tag_that_only_one_person_has(quiet: EventWorld):
    quiet.game.set(ANNA, "tags", "whiterun,bannered_mare,lonely_tag")
    assert not quiet.start(tag="lonely_tag").has_failed
    assert quiet.event.main.name == ANNA and quiet.event.others


@pytest.mark.parametrize("state,reason", [({"dead": True}, "is dead"), ({"follower": True}, "is traveling with you"),
                                          ({"exists": False}, "is not in your game"), ({"hidden": True}, "has not appeared in your game yet")])
def test_starting_an_event_about_somebody_who_cannot_be_in_one(quiet: EventWorld, state, reason):
    quiet.is_like(ANNA, **state)
    quiet.world_events.on_answers(WORLD_ID, 10, [quiet.answer(quiet.person(ANNA))])
    job = quiet.start(ANNA)
    assert job.has_failed and reason in job.message and ANNA in job.message and quiet.requests == 0


def test_starting_an_event_about_somebody_without_a_bio(quiet: EventWorld):
    quiet.game.add("Whiterun Guard")
    quiet.game.add("Pia Blank", bio="You are a female Nord Pia Blank.")
    for name in ("Whiterun Guard", "Pia Blank"):
        assert "has no bio of their own" in quiet.start(name).message
    assert "nobody with this name has a bio" in quiet.press(quiet.world_events.start_event(WORLD_ID, PersonRef("Who Else"))).message


def test_starting_an_event_with_a_tag_nobody_can_use(quiet: EventWorld):
    assert quiet.start(tag="no_such_tag").message == "Nobody with the tag no_such_tag can be in an event right now."
    quiet.config.world_events_leave_out = "Freya Stone, Gunnar Ash"
    message = quiet.start(tag="the_companions").message
    assert "Freya Stone is on the list People to Leave Out of Events" in message and "Gunnar Ash is on the list" in message


def test_starting_an_event_where_nobody_can_be_in_one(quiet: EventWorld):
    for name in WHITERUN_NAMES:
        quiet.is_like(name, follower=True)
    quiet.world_events.on_answers(WORLD_ID, 10, [quiet.answer(quiet.person(name)) for name in WHITERUN_NAMES])
    assert quiet.start().message == "Nobody in Whiterun Hold can be in a new event right now." and quiet.requests == 0


def test_starting_an_event_in_an_unknown_hold(world: EventWorld):
    world.only_buttons()
    world.day(10, hold="")
    assert "in which hold you are" in world.start().message
    assert not world.start(ANNA).has_failed and world.event.hold == "whiterun_hold" # Where Anna lives


@pytest.mark.parametrize("is_enabled", [True, False])
def test_starting_an_event_before_the_game_was_heard(world: EventWorld, is_enabled):
    world.config.world_events_enabled = is_enabled
    job = world.start(ANNA)
    assert job.has_failed and "has not heard from the game" in job.message and world.requests == 0


def test_the_buttons_work_while_the_feature_is_off(world: EventWorld):
    world.config.world_events_enabled = False
    world.day(10)
    assert world.requests == 0
    assert not world.start(ANNA).has_failed and not world.again().has_failed
    assert world.events_in_memory(ANNA) == [1] and world.event.day == 10
    requests = world.requests
    for day in (11, 12, 20):
        assert not world.send_day(day).people # The game is not asked about anybody
        world.work()
    assert world.requests == requests
    world.delete()
    assert not world.all and not world.all_memories()


def test_a_failed_start_says_why(quiet: EventWorld):
    quiet.writer.answer_next(ConnectionError("no credit"))
    job = quiet.start(ANNA)
    assert job.has_failed and "no credit" in job.message and not quiet.all


def test_the_same_button_twice(quiet: EventWorld):
    """A double click is refused at once. One that begins with something else waits for its turn, and then finds that the person is taken"""
    first, again, second = (quiet.world_events.start_event(WORLD_ID, quiet.person(ANNA), idea=idea) for idea in ("", "", "An idea"))
    assert again.has_failed and again.message.startswith("An event that begins with exactly this is being written already") and not second.is_done
    quiet.work()
    assert not first.has_failed and second.has_failed and "already in an event on this day" in second.message
    assert len(quiet.all) == 1


def test_a_button_works_during_a_conversation(quiet: EventWorld):
    quiet.talk_to(ANNA)
    assert not quiet.start(ANNA).has_failed
    other = quiet.event.others[0].person.name
    assert quiet.events_in_memory(ANNA) == [] and quiet.events_in_memory(other) == [1]
    quiet.end_talk(ANNA)
    assert quiet.events_in_memory(ANNA) == [1]


def test_a_new_day_while_the_button_works(quiet: EventWorld):
    """The event happens on the day on which its answer arrives"""
    def next_day():
        quiet.judge.while_asking = None
        quiet.answer_questions(quiet.send_day(11))
    quiet.judge.while_asking = next_day
    assert not quiet.start(ANNA).has_failed
    assert quiet.event.day == 11 and "[Day 11]" in quiet.memories(ANNA)


# --- Write This Event Again ---

def test_write_an_event_again(world: EventWorld):
    old = world.with_event()
    job = world.again()
    event = world.event
    assert not job.has_failed and job.message == f"{event.title} has happened, an event about {ANNA}."
    assert event.number == 1 and event.main == old.main and event.day == 10 and event.what_happens != old.what_happens
    assert [person.name for person in event.suggested] == [person.name for person in old.suggested] and event.tag == old.tag
    assert [drive.id for drive in event.drives_drawn] == [drive.id for drive in old.drives_drawn]
    first, again = world.writer.prompts
    assert names_in(first, OTHERS) == names_in(again, OTHERS) and section(first, "## Possible Drives") == section(again, "## Possible Drives")
    assert "remembers" not in again and "remembers" not in world.judge.prompts[-1] # Nobody knows the old version
    assert world.events_in_memory(ANNA) == [1] and "remembers 2." in world.memories(ANNA) and "remembers 1." not in world.memories(ANNA)


def test_an_event_that_is_written_again_later_happens_today(world: EventWorld):
    world.with_event()
    world.config.world_events_days_shortest = world.config.world_events_days_longest = 2
    world.day(15)
    assert not world.again().has_failed
    assert world.event.day == 15 and world.event.free_day == 17 and "[Day 15]" in world.memories(ANNA) and "[Day 10]" not in world.memories(ANNA)
    world.day(14)
    assert not world.all_memories()


def test_somebody_who_was_only_in_the_old_event_remembers_nothing(world: EventWorld):
    old = world.with_event()
    one, two = (other.person.name for other in old.others)
    world.writer.answer_next(lambda data: [event["others"].pop() for event in data["events"]] and None)
    world.again()
    assert names_of(world.event) == {ANNA, one} and world.events_in_memory(two) == []


def test_other_memories_stay_when_an_event_is_written_again(world: EventWorld):
    world.with_event(day=10)
    world.conversation(ANNA, text="An important talk.")
    world.with_event(day=11)
    world.again(2)
    assert world.events_in_memory(ANNA) == [1, 2] and "An important talk." in world.memories(ANNA)
    assert "An important talk." in world.writer.prompts[-1] and f"{ANNA} remembers 1." in world.writer.prompts[-1] and f"{ANNA} remembers 2." not in world.writer.prompts[-1]


@pytest.mark.parametrize("model", ["writer", "judge"])
def test_a_failed_attempt_to_write_an_event_again_leaves_everything_as_it_was(world: EventWorld, model):
    before, memories = world.with_event().to_dict(), world.all_memories()
    getattr(world, model).answer_next(ConnectionError("down"))
    job = world.again()
    assert job.has_failed and "down" in job.message
    assert world.event.to_dict() == before and world.all_memories() == memories


def test_a_suggested_person_who_is_dead_now_is_not_suggested_again(world: EventWorld):
    old = world.with_event()
    dead = old.others[0].person.name
    world.is_like(dead, dead=True)
    world.world_events.on_answers(WORLD_ID, 10, [world.answer(world.person(dead))])
    assert not world.again().has_failed
    assert dead not in names_in(world.writer.prompts[-1], OTHERS) and dead not in names_of(world.event) and world.events_in_memory(dead) == []


def test_an_event_is_not_written_again_if_the_main_person_is_dead(world: EventWorld):
    world.with_event()
    world.is_like(ANNA, dead=True)
    world.world_events.on_answers(WORLD_ID, 10, [world.answer(world.person(ANNA))])
    requests = world.requests
    job = world.world_events.write_event_again(WORLD_ID, 1)
    assert job.is_done and job.message == f"{ANNA} is dead." and world.requests == requests and world.events_in_memory(ANNA) == [1]


def test_an_event_is_not_written_again_if_the_main_person_is_in_another_one_today(world: EventWorld):
    first, second = world.with_events((10, ANNA), (11, ANNA))
    job = world.again(1)
    assert job.has_failed and job.message == f"{ANNA} is already in an event on this day: {second.title}."
    assert first.title in [event.title for event in world.all]


def test_an_event_whose_main_person_is_gone_from_the_list(world: EventWorld):
    world.with_event()
    world.game.character_df = world.game.character_df[world.game.character_df["name"] != ANNA].reset_index(drop=True)
    world.changed_characters()
    assert "is no longer in the character list" in world.again().message


def test_writing_an_event_again_does_not_count_as_a_new_one(world: EventWorld):
    world.config.world_events_additional, world.config.world_events_at_once, world.config.world_events_new_per_day = 0, 2, 1
    world.day(10)
    world.again()
    with world.store.reading() as record:
        assert record.new_events == 1 and record.next_number == 2


def test_writing_an_event_again_that_does_not_exist(world: EventWorld):
    world.day(10)
    assert world.again(77).message == "This event no longer exists."


# --- Delete This Event ---

def test_delete_an_event_leaves_everything_else_in_the_memories(quiet: EventWorld):
    quiet.conversation(ANNA, text="Before the event.\n- A list.\n[Day 3]")
    before = quiet.memories(ANNA)
    title = quiet.with_event().title
    quiet.conversation(ANNA, text="After it.")
    assert quiet.delete() == f"{title} was deleted."
    after = quiet.memories(ANNA)
    assert not quiet.all and after.startswith(before) and "After it." in after and "[Event" not in after
    assert list(quiet.all_memories()) == [f"{ANNA}_summary_1.txt"]
    assert not quiet.start(ANNA).has_failed and quiet.numbers == [2] # A number is never used twice


def test_delete_an_event_that_does_not_exist(quiet: EventWorld):
    with pytest.raises(ChangeRefused, match="This event no longer exists."):
        quiet.delete(77)


def test_the_place_of_an_event_the_player_deleted_is_free(world: EventWorld):
    world.config.world_events_additional = 0
    world.config.world_events_days_shortest = world.config.world_events_days_longest = 9
    world.day(10)
    world.delete()
    world.day(10)
    assert not world.all # Not on the same day
    world.day(11)
    assert [event.day for event in world.all] == [11]


def test_delete_during_a_conversation_reaches_the_memories_after_it(world: EventWorld):
    event = world.with_event()
    world.talk_to(ANNA)
    world.delete()
    assert world.events_in_memory(ANNA) == [1] and world.events_in_memory(event.others[0].person.name) == []
    world.world_events.conversation_ended()
    world.work()
    assert world.events_in_memory(ANNA) == []


# --- Changing texts by hand ---

def test_every_text_can_be_changed(world: EventWorld):
    other = world.with_event().others[0].person
    editor = world.editor
    editor.change_title(WORLD_ID, 1, "  My\n Title ")
    for field in TEXT_FIELDS:
        editor.change_text(WORLD_ID, 1, field, f" new {field}\n\nand more ")
    editor.change_other(WORLD_ID, 1, other, "wants", "to sell the sword")
    editor.change_other(WORLD_ID, 1, other, "part_in_story", "sells swords")
    event = world.event
    assert event.title == "My Title" and all(getattr(event, field) == f"new {field}\n\nand more" for field in TEXT_FIELDS)
    assert event.others[0].wants == "to sell the sword" and event.others[0].part_in_story == "sells swords" and event.others[1].wants.startswith("wants 1")
    world.start_again()
    assert world.event.to_dict() == event.to_dict()


def test_a_changed_memory_changes_nothing_else_and_is_in_later_requests(world: EventWorld):
    world.with_event()
    world.conversation(ANNA)
    before = world.memories(ANNA)
    assert world.editor.change_memory(WORLD_ID, 1, world.person(ANNA), "New\n\ntext.") == ""
    assert world.memories(ANNA) == before.replace(f"- {ANNA} remembers 1.", "- New text.")
    world.with_event(day=11)
    assert "- New text." in world.writer.prompts[-1] and f"{ANNA} remembers 1." not in world.writer.prompts[-1]


def test_a_memory_the_player_changed_in_the_bio_editor_is_shown(world: EventWorld):
    world.with_event()
    with open(world.memory_path(ANNA), "w", encoding="utf-8") as f:
        f.write("ts=5\n[Day 10]\n[Event 1]\n- Written in the Bio Editor.\n\n")
    assert world.editor.event(WORLD_ID, 1).memories[0].text == "Written in the Bio Editor."
    with open(world.memory_path(ANNA), "w", encoding="utf-8") as f:
        f.write("All gone.\n\n")
    assert world.editor.event(WORLD_ID, 1).memories[0].state == GONE
    assert "have been shortened" in world.editor.change_memory(WORLD_ID, 1, world.person(ANNA), "Too late.")
    assert world.memories(ANNA).strip() == "All gone."


def test_changing_a_memory_during_a_conversation(world: EventWorld):
    world.with_event()
    world.talk_to(ANNA)
    assert "as soon as the conversation is over" in world.editor.change_memory(WORLD_ID, 1, world.person(ANNA), "Changed.")
    assert "Changed." not in world.memories(ANNA) and world.editor.event(WORLD_ID, 1).memories[0].text == "Changed."
    world.end_talk(ANNA)
    assert "- Changed." in world.memories(ANNA)


def test_add_somebody_to_an_event(world: EventWorld):
    world.with_event()
    assert world.editor.add_person(WORLD_ID, 1, " kari HOOK ", "Kari saw it all.") == KARI
    assert "[Event 1]\n- Kari saw it all." in world.memories(KARI).replace("\r\n", "\n") and "[Day 10]" in world.memories(KARI)
    assert "is already in an event on this day" in world.start(KARI).message


def test_add_somebody_to_an_event_of_another_day(world: EventWorld):
    """Whether they are busy is a question of the day of the event"""
    world.with_events((10, ANNA), (11, KARI))
    assert world.editor.add_person(WORLD_ID, 1, KARI, "Kari saw it.") == KARI
    assert sorted(world.events_in_memory(KARI)) == [1, 2]
    world.start("Freya Stone") # Also on Day 11
    with pytest.raises(ChangeRefused, match="already in an event on this day"):
        world.editor.add_person(WORLD_ID, 3, KARI, "text")


def test_who_cannot_be_added(world: EventWorld):
    world.with_event()
    world.start(KARI)
    for name, reason in ((ANNA, "already part of this event"), (KARI, "already in an event on this day"), ("Nobody", "nobody with this name"), ("", "nobody")):
        with pytest.raises(ChangeRefused, match=reason):
            world.editor.add_person(WORLD_ID, 1, name, "text")
    with pytest.raises(ChangeRefused, match="can't be empty"):
        world.editor.add_person(WORLD_ID, 1, "Freya Stone", "  ")
    with pytest.raises(ChangeRefused, match="no longer exists"):
        world.editor.add_person(WORLD_ID, 9, "Freya Stone", "text")


def test_remove_somebody_from_an_event(world: EventWorld):
    other = world.with_event().others[0].person
    world.editor.remove_person(WORLD_ID, 1, other)
    assert world.events_in_memory(other.name) == [] and world.events_in_memory(ANNA) == [1]
    with pytest.raises(ChangeRefused, match="no longer part of this event"):
        world.editor.remove_person(WORLD_ID, 1, other)
    with pytest.raises(ChangeRefused, match="no longer part of this event"):
        world.editor.change_memory(WORLD_ID, 1, other, "text")


def test_empty_texts_are_refused(world: EventWorld):
    before = world.with_event().to_dict()
    editor, other = world.editor, world.event.others[0].person
    for change in (lambda: editor.change_title(WORLD_ID, 1, " "), lambda: editor.change_text(WORLD_ID, 1, "goal", ""), lambda: editor.change_text(WORLD_ID, 1, "what_happens", "\n"),
                   lambda: editor.change_other(WORLD_ID, 1, other, "wants", ""), lambda: editor.change_memory(WORLD_ID, 1, world.person(ANNA), "")):
        with pytest.raises(ChangeRefused, match="can't be empty"):
            change()
    assert world.event.to_dict() == before


def test_changes_of_something_that_is_gone(world: EventWorld):
    world.with_event()
    with pytest.raises(ChangeRefused, match="event no longer exists"):
        world.editor.change_title(WORLD_ID, 8, "text")
    with pytest.raises(ChangeRefused, match="no longer part of this event"):
        world.editor.change_other(WORLD_ID, 1, world.person(LEIF), "wants", "text")
    with pytest.raises(ValueError):
        world.editor.change_text(WORLD_ID, 1, "status", "text")
    assert world.editor.event(WORLD_ID, 8) is None


def test_the_list_of_events(world: EventWorld):
    assert world.editor.events(WORLD_ID) == [] and world.editor.last_message(WORLD_ID) == ""
    world.with_events((11, ANNA), (12, KARI))
    world.day(10)
    world.start(BJORN)
    assert [(event.number, event.day) for event in world.editor.events(WORLD_ID)] == [(2, 12), (1, 11), (3, 10)] # The newest day first
    world.editor.events(WORLD_ID)[0].title = "changed copy"
    assert "changed copy" not in [event.title for event in world.all]


# --- The log ---

def test_what_the_language_models_write_is_only_in_the_log_at_full(quiet: EventWorld, caplog):
    """At Short: what was asked for, and that an event happened"""
    caplog.set_level(logging.DEBUG, logger="mantella.world_events")
    quiet.writer.answer_next(lambda data: data["events"][2].update(others=[{"name": "Nobody Known", "wants": "x", "part_in_story": "y"}]))
    quiet.judge.answer_next(lambda data: data.update(problems=["a problem"]))
    quiet.start(tag="bannered_mare")
    event = quiet.event
    records = [record for record in caplog.records if record.name == "mantella.world_events"]
    short = "\n".join(record.getMessage() for record in records if record.levelno >= logging.INFO)
    full = "\n".join(record.getMessage() for record in records)
    for text in (event.what_happens, event.goal, "Pros: good", "it is better", "a problem", "was left out"):
        assert text in full and text not in short, text
    assert f"Inventing an event about {event.main.name}. Hold: Whiterun Hold. Tag: bannered_mare. Suggested: " in short and f"{event.title} has happened" in short


def test_nothing_about_events_is_in_the_log_of_world_stories(quiet: EventWorld, caplog):
    caplog.set_level(logging.DEBUG, logger="mantella")
    quiet.writer.answer_next(ConnectionError("down"))
    quiet.start(ANNA)
    quiet.start(ANNA)
    quiet.again()
    quiet.day(9)
    quiet.day(10)
    quiet.delete()
    assert not [record.getMessage() for record in caplog.records if record.name == "mantella.world_stories"]
