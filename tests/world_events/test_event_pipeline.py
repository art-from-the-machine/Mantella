"""The daily check of World Events: from the message of the game to the entries in people's memories, with made-up answers of the language models"""
import json
import re

import pytest

from src.llm.reply_end import ReplyCause, ReplyEnd
from src.quest_tags.history import write_json
from src.world_events.event_store import EventStore
from src.world_stories.story import WAITING
from tests.world_events.event_world import ANNA, BJORN, CARLA, KARI, RIFTEN_NAMES, WHITERUN_NAMES, WORLD_ID, EventWorld, names_in, names_of, section
from tests.world_stories.story_world import HOLD_IDS, PLAYER


def days_of(world: EventWorld) -> list[int]:
    return [event.day for event in world.all]


def one_place(world: EventWorld, **settings) -> None:
    """One event at the same time, and no additional one in a new hold"""
    for name, value in {"additional": 0, **settings}.items():
        setattr(world.config, f"world_events_{name}", value)


# --- One event ---

def test_an_event_begins_and_ends_on_its_day(world: EventWorld):
    world.day(10)
    event = world.event
    assert event.day == 10 and event.status == "goal reached" and event.hold == "whiterun_hold" and not event.is_waiting
    assert event.what_happens == event.title.replace("Event ", "happens ")
    assert len(event.others) == 2 and names_of(event) == {event.main.name, *(other.person.name for other in event.others)} <= WHITERUN_NAMES
    assert world.requests == 2 # One for the writer and one for the judge
    assert world.message == f"Day 10: {event.title} has happened, an event about {event.main.name}."


def test_everybody_in_it_remembers_it_and_nobody_else(world: EventWorld):
    event = world.with_event()
    for name in WHITERUN_NAMES | RIFTEN_NAMES:
        assert world.events_in_memory(name) == ([1] if name in names_of(event) else [])


def test_an_entry_has_its_day_its_mark_and_its_text(world: EventWorld):
    world.with_event()
    lines = world.memories(ANNA).splitlines()
    assert re.fullmatch(r"ts=\d+", lines[0])
    assert lines[1:4] == ["[Day 10]", "[Event 1]", f"- {ANNA} remembers 1."]


def test_nothing_more_happens_in_an_event_afterwards(world: EventWorld):
    before = world.with_event().to_dict()
    requests, memories = world.requests, world.all_memories()
    for day in range(11, 20):
        world.day(day)
    assert world.event.to_dict() == before and world.requests == requests and world.all_memories() == memories


def test_the_file_is_read_again_after_a_restart(world: EventWorld):
    one_place(world)
    world.day(10)
    before = world.event.to_dict()
    world.start_again()
    assert world.event.to_dict() == before
    world.day(10)
    assert world.requests == 2
    world.day(11)
    assert world.numbers == [1, 2]


def test_the_saved_file_is_readable_and_complete(world: EventWorld):
    event = world.with_event()
    with open(world.store.path, encoding="utf-8") as f:
        data = json.load(f)
    assert data["events"][0] == event.to_dict() and "stories" not in data
    assert world.store.path.replace("\\", "/").endswith(f"/{WORLD_ID}/world_events.json")


# --- Places and days ---

def test_a_place_is_free_again_after_the_time_between_events(world: EventWorld):
    one_place(world, days_shortest=3, days_longest=3)
    for day in range(10, 20):
        world.day(day)
    assert days_of(world) == [10, 13, 16, 19] and [event.free_day for event in world.all] == [13, 16, 19, 22]


def test_the_days_between_events_stay_within_the_setting(world: EventWorld):
    one_place(world, days_shortest=2, days_longest=4)
    for day in range(1, 90):
        world.day(day)
    days = days_of(world)
    assert {later - earlier for earlier, later in zip(days, days[1:])} == {2, 3, 4}


def test_the_shortest_time_is_never_longer_than_the_longest(world: EventWorld):
    one_place(world, days_shortest=5, days_longest=2)
    for day in range(10, 16):
        world.day(day)
    assert days_of(world) == [10, 15]


def test_zero_days_mean_one_event_in_every_check(world: EventWorld):
    """The place is free at once, but the check doesn't look at it a second time"""
    one_place(world, days_shortest=0, days_longest=0)
    world.day(10)
    assert days_of(world) == [10]
    world.day(10)
    assert days_of(world) == [10]
    world.day(11)
    assert days_of(world) == [10, 11]


def test_the_number_of_events_at_the_same_time(world: EventWorld):
    one_place(world, at_once=3)
    world.day(10)
    assert days_of(world) == [10, 10, 10]
    people = [person.name for event in world.all for person in event.people()]
    assert len(people) == len(set(people)) # Nobody is in two events on the same day
    world.day(11)
    assert days_of(world) == [10, 10, 10, 11, 11, 11]


def test_a_lower_number_of_events(world: EventWorld):
    one_place(world, at_once=3, days_shortest=2, days_longest=2)
    world.day(10)
    world.config.world_events_at_once = 1
    world.day(11)
    assert days_of(world) == [10, 10, 10]
    world.day(12)
    assert days_of(world) == [10, 10, 10, 12]


def test_after_thirty_days_at_once_there_is_one_event_and_not_thirty(world: EventWorld):
    one_place(world)
    world.day(10)
    world.day(40)
    assert days_of(world) == [10, 40]


def test_loading_saves_from_the_same_day_sends_nothing(world: EventWorld):
    world.day(10)
    requests, memories = world.requests, world.all_memories()
    for _ in range(5):
        world.day(10)
        world.load_save(10)
    assert world.requests == requests and world.all_memories() == memories


def test_most_new_events_per_day_and_the_button_does_not_count(world: EventWorld):
    one_place(world, at_once=3, people=1, new_per_day=1, days_shortest=9, days_longest=9)
    world.day(10)
    assert len(world.all) == 1
    free = min(WHITERUN_NAMES - names_of(world.event))
    assert not world.start(free).has_failed
    world.day(10)
    assert len(world.all) == 2
    world.day(11)
    assert len(world.all) == 3
    world.day(12)
    assert len(world.all) == 3 # All places are taken


def test_most_new_events_per_day_after_an_older_save(world: EventWorld):
    """The day comes again, so its new events are counted anew"""
    one_place(world, at_once=4, people=1, new_per_day=1, days_shortest=9, days_longest=9)
    world.day(10)
    world.day(11)
    world.day(11)
    assert days_of(world) == [10, 11]
    world.day(10)
    world.day(11)
    assert days_of(world) == [10, 11, 11]


def test_an_event_in_a_new_hold_happens_after_two_checks_there(world: EventWorld):
    world.config.world_events_days_shortest = world.config.world_events_days_longest = 20
    world.day(10, "whiterun_hold")
    world.day(11, "the_rift")
    assert len(world.all) == 1
    for day in (12, 13, 14):
        world.day(day, "the_rift")
    assert [event.hold for event in world.all] == ["whiterun_hold", "the_rift"]
    assert names_of(world.all[1]) <= RIFTEN_NAMES


def test_without_additional_events_a_new_hold_waits_for_a_free_place(world: EventWorld):
    one_place(world, days_shortest=5, days_longest=5)
    world.day(10, "whiterun_hold")
    for day in range(11, 15):
        world.day(day, "the_rift")
    assert len(world.all) == 1
    world.day(15, "the_rift")
    assert world.all[1].hold == "the_rift"


def test_an_unknown_hold_starts_no_event_and_the_last_known_one_counts(world: EventWorld):
    world.day(10, "")
    assert not world.all and "no new event, because Mantella does not know yet in which hold you are" in world.message
    world.day(11, "the_rift")
    assert world.event.hold == "the_rift"
    world.day(12, "")
    with world.store.reading() as record:
        assert record.hold == "the_rift"


def test_an_unknown_hold_is_no_problem_while_no_event_is_wanted(world: EventWorld):
    world.only_buttons()
    world.day(10, "")
    assert world.message == "Day 10: no new event was needed."


def test_too_few_people_for_another_event(world: EventWorld):
    one_place(world, at_once=5)
    world.day(10, "the_rift") # Four people live there
    assert 1 <= len(world.all) < 5
    assert "can be in a new event today" in world.message
    people = [person.name for event in world.all for person in event.people()]
    assert len(people) == len(set(people))


def test_the_message_when_nothing_was_needed(world: EventWorld):
    one_place(world, days_shortest=5, days_longest=5)
    world.day(10)
    world.day(11)
    assert world.message == "Day 11: no new event was needed."


def test_only_the_newest_of_several_waiting_days_is_checked(world: EventWorld):
    one_place(world)
    for day in (11, 12, 13):
        world.answer_questions(world.send_day(day))
    world.work()
    assert days_of(world) == [13]


def test_a_day_that_begins_while_an_event_is_written_is_the_day_of_the_event(world: EventWorld):
    one_place(world, days_shortest=2, days_longest=2)

    def next_day():
        world.writer.while_asking = None
        world.send_day(12)
    world.writer.while_asking = next_day
    world.day(11)
    event = world.all[0]
    assert event.day == 12 and event.free_day == 14
    assert "[Day 12]" in world.memories(event.main.name) and "[Day 11]" not in world.memories(event.main.name)


def test_a_pause_leads_to_fewer_checks_and_the_buttons_work_meanwhile(world: EventWorld):
    one_place(world, pause_minutes=15)
    world.day(1)
    start = world.time
    for day in range(2, 21):
        world.time = start + day * 15 # Twenty days in five minutes
        world.answer_questions(world.send_day(day))
        world.work()
    assert days_of(world) == [1]
    assert not world.start().has_failed
    world.time = start + 16 * 60
    world.day(21)
    assert days_of(world) == [1, 20, 21]


def test_a_check_goes_on_without_answers_after_a_minute(world: EventWorld):
    reply = world.send_day(10)
    assert reply.people
    world.work()
    assert not world.all # The game is still being asked
    world.time += 61
    world.work()
    assert len(world.all) == 1


def test_a_day_without_a_free_place_asks_the_game_nothing(world: EventWorld):
    one_place(world, days_shortest=9, days_longest=9)
    world.day(10)
    reply = world.send_day(11)
    assert not reply.people and not reply.wants_quest_checks


def test_a_message_without_a_day_or_a_playthrough_is_ignored(world: EventWorld):
    events = world.world_events
    assert not events.on_day("", PLAYER, 10).people
    assert not events.on_day(WORLD_ID, PLAYER, None).people
    assert not events.on_day(WORLD_ID, PLAYER, -1).people
    assert not events.on_answers("Nobody9", 10, []).people
    world.work()
    assert world.requests == 0 and not events.has_file(WORLD_ID)


def test_two_playthroughs_have_their_own_events(world: EventWorld):
    world.day(10)
    before, events = world.all_memories(), world.world_events
    reply = events.on_day("Other2", "Other", 10, HOLD_IDS["whiterun_hold"])
    while reply.people:
        reply = events.on_answers("Other2", 10, [world.answer(person) for person in reply.people])
    world.work()
    assert len(world.all) == 1 and world.all_memories() == before
    with events.store("Other2").reading() as record:
        assert record.player_name == "Other"
        people = {f"{person.name}_summary_1.txt" for person in record.events[0].people()}
    assert set(world.all_memories("Other2")) == people
    events.delete_event("Other2", 1)
    assert not world.all_memories("Other2") and world.all_memories() == before


# --- On and off ---

def test_nothing_happens_while_the_feature_is_off(world: EventWorld):
    world.config.world_events_enabled = False
    reply = world.send_day(10)
    assert not reply.people and not reply.wants_quest_checks
    world.work()
    assert world.requests == 0 and not world.world_events.has_file(WORLD_ID)


def test_the_feature_turned_on_later_knows_the_day_it_heard_before(world: EventWorld):
    world.config.world_events_enabled = False
    world.send_day(10)
    world.config.world_events_enabled = True
    assert not world.start().has_failed
    assert world.event.day == 10


def test_turned_off_after_the_first_events(world: EventWorld):
    one_place(world)
    world.day(10)
    world.config.world_events_enabled = False
    requests = world.requests
    for day in (11, 12):
        world.day(day)
    assert world.requests == requests and len(world.all) == 1


# --- Conversations ---

def test_somebody_who_joins_a_conversation_while_the_event_is_written_remembers_it_afterwards(world: EventWorld):
    world.only_buttons()
    world.day(10)

    def talk():
        world.judge.while_asking = None
        world.talk_to(ANNA)
    world.judge.while_asking = talk
    world.start(ANNA)
    assert world.event.memories[0].state == WAITING and world.events_in_memory(ANNA) == []
    assert world.events_in_memory(world.event.others[0].person.name) == [1]
    world.end_talk(ANNA)
    assert world.events_in_memory(ANNA) == [1]


def test_nobody_from_the_conversation_is_in_an_event_that_happens_by_itself(world: EventWorld):
    world.config.world_events_want = ANNA
    world.talk_to(ANNA, BJORN)
    world.day(10)
    assert not {ANNA, BJORN} & names_of(world.event)
    assert not {ANNA, BJORN} & set(names_in(world.writer.prompts[0], "## Other People that might get involved"))


def test_a_version_with_somebody_from_the_conversation_is_left_out(world: EventWorld):
    world.talk_to(ANNA)

    def with_anna(data):
        data["events"][0]["others"].append({"name": ANNA, "wants": "to be there", "part_in_story": "is there"})
    world.writer.answer_next(with_anna)
    world.day(10)
    assert ANNA not in names_of(world.event) and "### Version 3" not in world.judge.prompts[0]


def test_only_people_from_the_conversation_live_in_the_hold(world: EventWorld):
    world.talk_to(*RIFTEN_NAMES)
    world.day(10, "the_rift")
    assert not world.all and world.requests == 0 and "can be in a new event today" in world.message


def test_the_end_of_a_conversation_sends_no_request(world: EventWorld):
    world.with_event()
    requests = world.requests
    world.conversation(ANNA)
    assert world.requests == requests and world.events_in_memory(ANNA) == [1]


def test_a_conversation_is_part_of_the_next_request(world: EventWorld):
    world.with_event()
    world.conversation(ANNA, text=f"Dova told {ANNA} a secret.")
    world.with_event(ANNA, 11)
    main = section(world.writer.prompts[-1], "## The Main Person")
    assert f"Dova told {ANNA} a secret." in main and "[Day 10, noon]" in main and f"{ANNA} remembers 1." in main


def test_a_conversation_in_a_playthrough_without_events_makes_no_file(world: EventWorld):
    world.talk_to(ANNA, day=10)
    world.world_events.conversation_ended()
    world.work()
    assert not world.world_events.has_file(WORLD_ID)


# --- What goes wrong ---

@pytest.mark.parametrize("model", ["writer", "judge"])
@pytest.mark.parametrize("answer,message", [(ConnectionError("no service"), "did not answer: no service"), ("", "sent an empty answer")])
def test_a_service_that_does_not_answer_changes_nothing(world: EventWorld, model, answer, message):
    one_place(world)
    world.day(10)
    before, memories = [event.to_dict() for event in world.all], world.all_memories()
    getattr(world, model).answer_next(answer)
    world.day(11)
    assert [event.to_dict() for event in world.all] == before and world.all_memories() == memories
    assert f"The World Events {model.capitalize()}" in world.message and message in world.message and "load a save from this day to try again" in world.message
    world.day(12)
    assert days_of(world) == [10, 12] and world.numbers == [1, 2]


def test_after_two_failures_in_a_row_nothing_more_is_asked(world: EventWorld):
    one_place(world, at_once=5, people=1)
    world.writer.change = lambda data: (_ for _ in ()).throw(ConnectionError("down"))
    world.day(10)
    assert len(world.writer.prompts) == 2 and not world.all


def test_one_failure_does_not_stop_the_other_events(world: EventWorld):
    one_place(world, at_once=3, people=1)
    world.writer.answer_next("")
    world.day(10)
    assert len(world.all) == 2
    world.load_save(10) # Only what is missing
    assert len(world.all) == 3 and "load a save" not in world.message
    requests = world.requests
    world.load_save(10)
    assert world.requests == requests


def test_a_failed_day_never_starts_more_events_than_wanted(world: EventWorld):
    one_place(world, at_once=3, people=1, new_per_day=2, days_shortest=9, days_longest=9)
    world.writer.answer_next(None, "")
    world.day(10)
    assert len(world.all) == 1
    world.load_save(10)
    world.load_save(10)
    assert len(world.all) == 2


def test_a_failed_day_is_tried_again_after_mantella_was_closed(world: EventWorld):
    world.writer.answer_next("")
    world.day(10)
    world.start_again()
    world.load_save(10)
    assert days_of(world) == [10]


def test_an_answer_that_cannot_be_used_does_not_repeat_the_day(world: EventWorld):
    """The service has answered, and every try costs money"""
    world.writer.answer_next("nonsense", "nonsense")
    world.day(10)
    assert not world.all and "load a save" not in world.message
    requests = world.requests
    world.load_save(10)
    assert world.requests == requests


@pytest.mark.parametrize("end,reason", [
    (ReplyEnd(ReplyCause.LIMIT, "length", 5000, 5000, 4990), "It used up its limit of 5,000 tokens for thinking and writing. Set a higher max_tokens"),
    (ReplyEnd(ReplyCause.FILTER, "content_filter"), "The content filter of its service blocked it."),
    (None, "Its service gave no reason."),
])
def test_an_empty_answer_says_why(world: EventWorld, end, reason):
    world.writer.reply_end = end
    world.writer.answer_next("")
    world.day(10)
    assert f"The World Events Writer sent an empty answer. {reason}" in world.message


def test_the_advice_names_the_token_limit_and_the_setting_of_world_events(world: EventWorld):
    world.judge.reply_end = ReplyEnd(ReplyCause.LIMIT, "length", 5000, 5000)
    world.judge.answer_next("")
    world.day(10)
    assert "World Events Judge LLM Parameters" in world.message and "35,000" in world.message
    assert "World Stories" not in world.message and "32,000" not in world.message


def test_an_answer_that_was_cut_off_once_is_asked_for_again(world: EventWorld):
    world.writer.reply_end = ReplyEnd(ReplyCause.LIMIT, "length", 5000, 5000)
    world.writer.answer_next('{"events": [{"drive": "Mon')
    world.day(10)
    assert len(world.all) == 1


def test_an_answer_from_before_an_older_save_is_thrown_away(world: EventWorld):
    """It is from a game that no longer exists. Going back sends no request, so the next event happens on the next day"""
    one_place(world, pause_minutes=0)

    def load_save():
        world.writer.while_asking = None
        world.answer_questions(world.send_day(8))
    world.writer.while_asking = load_save
    world.day(10)
    assert not world.all and not world.all_memories() and not world.judge.prompts
    world.day(8)
    assert not world.all and len(world.writer.prompts) == 1
    world.day(9)
    assert days_of(world) == [9] and world.events_in_memory(world.event.main.name) == [1]


def test_the_feature_is_turned_off_while_events_are_written(world: EventWorld):
    one_place(world, at_once=3, people=1)

    def turn_off():
        world.config.world_events_enabled = False
    world.writer.while_asking = turn_off
    world.day(10)
    assert len(world.all) == 1 # What was being written is finished, and nothing new begins


def test_a_broken_file_is_kept_and_new_events_get_new_numbers(world: EventWorld):
    world.with_events((10, ANNA), (11, KARI))
    path = world.store.path
    with open(path, "w", encoding="utf-8") as f:
        f.write("{broken")
    world.start_again()
    world.day(12)
    assert not world.start(CARLA).has_failed
    assert world.numbers == [3] # Two are still in people's memories
    with open(path + ".broken", encoding="utf-8") as f:
        assert f.read() == "{broken"


def test_a_lost_file(world: EventWorld):
    """The highest number is found in the memories, so no new event gets the number of an old one"""
    world.with_events((10, ANNA), (11, KARI), (12, CARLA))
    world.start_again()
    store = EventStore(world.store.path.rsplit("world_events.json", 1)[0].rstrip("/\\"))
    with store.reading() as record:
        assert record.next_number == 4
    with open(world.memory_path(ANNA), encoding="utf-8") as f:
        assert "[Event 1]" in f.read()


def test_a_file_that_cannot_be_written_changes_nothing(world: EventWorld, monkeypatch):
    world.with_event()
    before, memories = world.event.to_dict(), world.all_memories()

    def fail(*_):
        raise OSError("disk full")
    monkeypatch.setattr("src.world_stories.story_store.write_json", fail)
    job = world.world_events.start_event(WORLD_ID, world.person(KARI))
    world.work()
    assert job.has_failed and "disk full" in job.message
    monkeypatch.setattr("src.world_stories.story_store.write_json", write_json)
    assert world.event.to_dict() == before and world.all_memories() == memories


def test_a_memory_file_that_cannot_be_written_is_tried_again(world: EventWorld, monkeypatch):
    from src.world_events.event_context import EventMemoryFile
    add = EventMemoryFile.add

    def fail(self, *args):
        if ANNA in self.path:
            raise PermissionError("in use")
        add(self, *args)
    monkeypatch.setattr(EventMemoryFile, "add", fail)
    event = world.with_event()
    assert world.events_in_memory(ANNA) == [] and world.events_in_memory(event.others[0].person.name) == [1]
    monkeypatch.setattr(EventMemoryFile, "add", add)
    world.day(11)
    assert world.events_in_memory(ANNA) == [1]


def test_without_a_client_the_message_says_what_to_check(world: EventWorld):
    world.writer = None
    world.day(10)
    assert "World Events Writer" in world.message and not world.all
