"""People from a story meet the player on the day and at the hour they have agreed on: which days the story waits for, when Mantella asks again,
several meetings one after the other, meetings agreed on with MeetAt, what whoever has waited in vain remembers, and older saves"""
from dataclasses import replace
from typing import Any

import pytest

from src.world_stories.game_news import IS_AT, MISSING, OVER, NewsRequest
from src.world_stories.story import MEETING_INSTEAD, NOT_COME, TALKED, Meeting
from tests.world_stories.story_world import MARE, PLAYER, WORLD_ID, World, is_nobody_expected

ANNA, BJORN, CARLA = "Anna Longhair", "Bjorn Oakhand", "Carla Swift"
INN = "The Bannered Mare"
VAIN = "did not show up"


@pytest.fixture
def world(world: World) -> World:
    """The story is about Anna, with Bjorn and Carla. Step 2 is due on Day 11, so it waits for a meeting until Day 14"""
    world.config.world_stories_days_longest = 3
    return world


def agree(world: World, **days: Any) -> None:
    """What every answer says from now on: first name -> the day, or the day and the hour. None: they wait without an agreed day"""
    waiting = world.judge.waiting
    names = {name.split(" ")[0]: name for name in (ANNA, BJORN, CARLA)}
    waiting.waits = {names[first]: f"{first} has agreed on it" for first in days}
    waiting.days = {names[first]: day[0] if isinstance(day, tuple) else day for first, day in days.items()}
    waiting.hours = {names[first]: day[1] for first, day in days.items() if isinstance(day, tuple)}
    waiting.place = INN if waiting.place is None else waiting.place


def meets(world: World, name: str = ANNA, day: int | None = None, was_missed: bool = False, place: str = INN) -> Meeting:
    """What the game says about a meeting"""
    return Meeting(world.in_game(name), place, "a reason", was_missed, day)


def is_kept(world: World, *still: Meeting, name: str = ANNA) -> None:
    """Whoever waits on their agreed day has a meeting in the game, and it is over once they have talked"""
    world.hear(meets(world, name, world.today), *still)
    world.hear(*still)


def is_missed(world: World, *still: Meeting, name: str = ANNA) -> None:
    world.hear(meets(world, name, world.today), *still)
    world.hear(meets(world, name, world.today, was_missed=True), *still)
    world.work()


def marks(world: World, name: str = ANNA) -> list[tuple[int, ...]]:
    return sorted(world.entries_in_files().get(name, []))


# --- Which day ---

def test_the_story_waits_for_the_day(world: World):
    world.with_story()
    agree(world, Anna=(13, 20))
    world.day(11)
    assert world.waiting == [] and world.shown == [] and len(world.story.steps) == 1 and world.story.next_step_day == 13
    assert f"{ANNA} has agreed to meet you on Day 13" in world.message
    requests = world.requests
    world.day(12)
    assert world.requests == requests and len(world.questions) == 1
    world.day(13)
    assert len(world.questions) == 2 and world.shown == [f"{ANNA} will meet you at {INN} today at 8 PM."]
    [waits] = world.stories.news(WORLD_ID).waiting
    assert (waits.person.name, waits.place_id, waits.place_name, waits.reason, waits.day, waits.hour, waits.line) == (
        ANNA, MARE, INN, "Anna has agreed on it", 13, 20, f"Meet {ANNA} at {INN} at 8 PM")


def test_without_an_hour(world: World):
    world.with_story()
    agree(world, Anna=11)
    world.day(11)
    [waits] = world.stories.news(WORLD_ID).waiting
    assert (waits.day, waits.hour, waits.line) == (11, None, f"Meet {ANNA} at {INN}") and world.shown == [f"{ANNA} will meet you at {INN} today."]


@pytest.mark.parametrize("day, is_agreed", [(None, False), (10, False), (0, False), ("soon", False), (11, True), ("Day 11", True)])
def test_who_waits_now(world: World, day, is_agreed):
    """Without a day, and with one that is over, they wait as long as the setting says"""
    world.with_story()
    agree(world, Anna=(day, 20))
    world.day(11)
    [waits] = world.story.open_waitings()
    assert (waits.is_agreed_day, waits.hour) == ((True, 20) if is_agreed else (False, None))


@pytest.mark.parametrize("day, waits", [(12, True), (14, True), (15, False), (60, False)])
def test_the_limit(world: World, day, waits):
    """Longest Time Between Steps, from the day on which the step was due"""
    world.with_story()
    agree(world, Anna=day)
    world.day(11)
    assert (len(world.story.steps), world.story.next_step_day) == ((1, day) if waits else (2, 12)) and world.waiting == []


def test_the_limit_is_zero(world: World):
    """Everything happens on one day, so only today is within it"""
    world.with_story()
    world.config.world_stories_days_shortest = world.config.world_stories_days_longest = 0
    world.judge.waiting.answer_next(lambda data: {"waits_for_player": [{"name": ANNA, "meeting_day": 12, "waiting_place": INN}]})
    agree(world, Anna=11)
    world.day(11)
    assert len(world.story.steps) == 2 and world.waiting == [ANNA] and world.story.open_waitings()[0].is_agreed_day


def test_nobody_waits_on_the_day(world: World):
    """They have talked in the meantime, and it is settled"""
    world.with_story()
    agree(world, Anna=13)
    world.day(11)
    agree(world)
    world.day(13)
    assert [step.day for step in world.story.steps] == [10, 13] and len(world.questions) == 2 and VAIN not in world.writer.prompts[1]


def test_the_limit_after_the_day_was_moved_twice(world: World):
    """It still counts from the day on which the step was due at first"""
    world.with_story()
    for today, day in ((11, 12), (12, 14)):
        agree(world, Anna=day)
        world.day(today)
        assert world.story.next_step_day == day and world.story.first_due_day() == 11 and len(world.story.steps) == 1
    agree(world, Anna=15)
    world.day(14)
    assert [step.day for step in world.story.steps] == [10, 14]


def test_several_days_are_skipped(world: World):
    """The player sleeps or travels past the day"""
    world.with_story()
    agree(world, Anna=12)
    world.day(11)
    world.day(13)
    assert len(world.questions) == 2 and world.waiting == [ANNA] and not world.story.open_waitings()[0].is_agreed_day


def test_after_the_last_step(world: World):
    """There is no story to hold up, so no day is too far away"""
    world.with_story(3)
    world.writer.status = "ends"
    world.judge.waiting.answer_next(lambda data: {"waits_for_player": []}) # Before the last step
    agree(world, Anna=(60, 20))
    world.day(13)
    assert world.story.is_over() and world.story.has_question_after_last_step() and [agreed.day for agreed in world.story.agreed_days()] == [60]
    asked = len(world.questions)
    world.day(14)
    world.day(59)
    assert len(world.questions) == asked and world.waiting == []
    world.day(60)
    assert len(world.questions) == asked + 1 and world.waiting == [ANNA] and world.shown == [f"{ANNA} will meet you at {INN} today at 8 PM."]
    is_missed(world)
    assert not world.story.has_question_after_last_step() and marks(world)[-1] == (1, 5) and VAIN in world.memories(ANNA)
    world.day(61)
    assert len(world.questions) == asked + 1


def test_whoever_has_agreed_on_a_day_is_in_no_new_story(world: World):
    world.with_story(3)
    world.writer.status = "ends"
    world.judge.waiting.answer_next(lambda data: {"waits_for_player": []})
    agree(world, Anna=20)
    world.day(13)
    job = world.start(ANNA)
    assert job.has_failed and len(world.all) == 1


# --- Several people ---

def test_together_at_one_time(world: World):
    world.with_story()
    agree(world, Anna=(11, 20), Bjorn=(11, 20))
    world.day(11)
    assert len(world.story.open_waitings()) == 1 and world.shown == [f"{ANNA} and {BJORN} will meet you at {INN} today at 8 PM."]


def test_different_hours_and_places(world: World):
    world.with_story()
    agree(world, Anna=(11, 8), Bjorn=(11, 20), Carla=(11, 20))
    world.judge.waiting.places = {CARLA: "Dragonsreach"}
    world.day(11)
    assert len(world.story.open_waitings()) == 3
    assert world.shown == [f"{ANNA} will meet you at {INN} today at 8 AM.", f"{BJORN} will meet you at {INN} today at 8 PM.", f"{CARLA} will meet you at Dragonsreach today at 8 PM."]


@pytest.mark.parametrize("first", [is_kept, is_missed])
def test_different_days(world: World, first):
    """The second meeting is not lost, whatever becomes of the first"""
    world.with_story()
    agree(world, Anna=12, Bjorn=14)
    world.day(11)
    assert world.story.next_step_day == 12
    world.day(12)
    assert world.waiting == [ANNA] and [agreed.person.name for agreed in world.story.agreed_days()] == [BJORN]
    first(world)
    agree(world, Bjorn=14)
    for day in (13, 14):
        world.day(day)
    assert world.waiting == [BJORN] and VAIN not in world.memories(BJORN) and (VAIN in world.memories(ANNA)) == (first is is_missed)
    assert first is is_kept or len(world.story.steps) == 1 # After a meeting, the step can be due before the next one
    is_missed(world, name=BJORN)
    agree(world)
    world.day(15)
    prompt = world.writer.prompts[-1]
    assert f"{BJORN} waited for {PLAYER} at {INN}, but {PLAYER} {VAIN}." in prompt and (f"{ANNA} waited for {PLAYER}" in prompt) == (first is is_missed)


def test_two_missed_meetings_after_one_step(world: World):
    """Each of them is remembered on its own"""
    world.with_story()
    agree(world, Anna=11)
    world.day(11)
    world.hear(meets(world, day=11))
    world.hear(meets(world, day=11, was_missed=True), meets(world, BJORN, 12))
    world.hear(meets(world, BJORN, 12))
    world.hear(meets(world, day=12, place="Dragonsreach"))
    world.hear(meets(world, day=12, place="Dragonsreach", was_missed=True))
    assert marks(world) == [(1, 1), (1, 1, 1), (1, 1, 2)]


def test_one_with_a_day_and_one_without(world: World):
    world.with_story()
    agree(world, Anna=None, Bjorn=(12, 9))
    world.day(11)
    assert world.waiting == [ANNA] and world.story.steps[0].agreed[0].person.name == BJORN
    world.hear()
    world.day(12) # Anna still waits
    assert world.waiting == [ANNA, BJORN] and world.shown == [f"{ANNA} is waiting for you at {INN}.", f"{BJORN} will meet you at {INN} today at 9 AM."]
    assert len(world.story.steps) == 1


def test_one_within_the_limit_and_one_after_it(world: World):
    world.with_story()
    agree(world, Anna=60, Bjorn=12)
    world.day(11)
    assert [agreed.person.name for agreed in world.story.agreed_days()] == [BJORN] and world.story.next_step_day == 12


# --- Where ---

@pytest.mark.parametrize("answer, where", [(f"{IS_AT}Dragonsreach", "at Dragonsreach"), (IS_AT, ""), (MISSING, "in Whiterun")])
def test_a_day_without_a_place(world: World, answer, where):
    """They wait where they are, and the day and hour still count"""
    world.with_story()
    agree(world, Anna=(11, 20))
    world.judge.waiting.place = ""
    world.day(11)
    news = world.stories.news(WORLD_ID)
    assert news.waiting[0].place_id == "" and news.waiting[0].day == 11
    world.hear(Anna=answer)
    [waits] = world.story.open_waitings()
    assert (waits.where, waits.is_agreed_day, waits.hour) == (where, True, 20)


# --- The game says that their time is over ---

@pytest.mark.parametrize("day", [None, 11])
def test_the_next_step_comes_at_once(world: World, day):
    world.with_story()
    agree(world, Anna=day)
    world.day(11)
    world.hear()
    assert world.story.open_waitings() and len(world.story.steps) == 1
    agree(world)
    world.ask_for_news(Anna=OVER)
    world.work()
    assert [step.day for step in world.story.steps] == [10, 11] and world.story.steps[0].waitings[0].how_it_ended == NOT_COME
    assert f"{ANNA} waited for {PLAYER} at {INN}, but {PLAYER} {VAIN}." in world.writer.prompts[1] and marks(world) == [(1, 1), (1, 1, 1), (1, 2)]


def test_their_time_is_over_after_the_last_step(world: World):
    world.with_story(3)
    world.writer.status = "ends"
    world.judge.waiting.answer_next(lambda data: {"waits_for_player": []})
    agree(world, Anna=None)
    world.day(13)
    world.hear()
    requests = world.requests
    world.ask_for_news(Anna=OVER)
    world.work()
    assert world.waiting == [] and world.requests == requests and marks(world)[-1] == (1, 5)


def test_their_time_is_over_during_a_conversation(world: World):
    """The talk decides about it, as always"""
    world.with_waiting()
    world.talk_to(ANNA)
    world.tell(ANNA, at=MARE)
    world.ask_for_news(Anna=OVER)
    world.work()
    assert len(world.story.steps) == 1 and world.waiting == [ANNA]
    world.end_talk(ANNA)
    assert world.story.steps[0].waitings[0].how_it_ended == TALKED and marks(world) == [(1, 1)]


def test_their_time_is_over_during_a_conversation_with_somebody_else(world: World):
    world.with_waiting()
    world.talk_to(BJORN)
    world.ask_for_news(Anna=OVER)
    world.work()
    assert len(world.story.steps) == 1 # Bjorn is in the story as well
    world.end_talk(BJORN)
    assert len(world.story.steps) == 2 and VAIN in world.writer.prompts[1]


def test_their_time_is_over_and_the_request_fails(world: World):
    """It is tried again with the next message of the game about the day, as always"""
    world.with_waiting()
    world.writer.answer_next(ConnectionError("no service"), ConnectionError("no service"))
    world.ask_for_news(Anna=OVER)
    world.work()
    assert len(world.story.steps) == 1 and world.waiting == [] and VAIN in world.memories(ANNA)
    world.writer.next_answers.clear()
    world.time += 100_000
    world.day(world.today)
    assert len(world.story.steps) == 2


def test_the_game_says_nothing(world: World):
    """Such as an older add-on. An agreed day is over with the next but one"""
    world.with_story()
    agree(world, Anna=11)
    world.day(11)
    world.hear()
    agree(world)
    world.day(12)
    assert world.waiting == [ANNA]
    world.day(13)
    assert world.waiting == [] and len(world.story.steps) == 2


def test_news_the_game_does_not_have_yet(world: World):
    """An answer about older news doesn't count"""
    world.with_waiting()
    world.stories.request_for_news(WORLD_ID, NewsRequest("older", ((world.in_game(ANNA), OVER),)))
    world.work()
    assert world.waiting == [ANNA]


# --- MeetAt ---

@pytest.mark.parametrize("day, waits", [(11, True), (14, True), (15, False), (60, False), (None, True)])
def test_a_meeting_and_the_limit(world: World, day, waits):
    """An older add-on doesn't say the day (None), so the story waits as before"""
    world.with_story()
    world.hear(meets(world, day=day))
    world.day(11)
    assert len(world.story.steps) == (1 if waits else 2) and len(world.questions) == (0 if waits else 1)


def test_somebody_with_a_meeting_after_the_limit_does_not_wait_as_well(world: World):
    world.with_story()
    world.hear(meets(world, day=20))
    agree(world, Anna=(20, 8), Bjorn=None)
    world.day(11)
    assert world.waiting == [BJORN] and world.story.agreed_days() == []


def test_a_meeting_comes_within_the_limit_later(world: World):
    world.with_story()
    world.hear(meets(world, day=16))
    world.day(11)
    world.day(12)
    assert len(world.story.steps) == 3 # Step 4 is due on Day 13, so the limit is Day 16 now
    for day in (13, 14, 15):
        world.day(day)
        assert len(world.story.steps) == 3
    world.day(16)
    world.hear(meets(world, day=16, was_missed=True))
    world.work()
    assert len(world.story.steps) == 4 and VAIN in world.writer.prompts[-1]


def test_a_meeting_after_the_last_step_has_no_limit(world: World):
    world.with_story(3)
    world.writer.status = "ends"
    world.hear(meets(world, day=60))
    world.day(13)
    asked = len(world.questions)
    world.day(14)
    assert world.story.is_over() and len(world.questions) == asked and world.story.has_question_after_last_step()


def test_a_meeting_is_agreed_on_before_the_day(world: World):
    """They agree with MeetAt on what the story waits for already. The game takes care of it"""
    world.with_story()
    agree(world, Anna=13)
    world.day(11)
    world.hear(meets(world, day=13))
    world.day(13)
    assert world.waiting == [] and len(world.questions) == 1 and len(world.story.steps) == 1
    world.hear()
    agree(world)
    world.day(world.story.next_step_day)
    assert len(world.story.steps) == 2 and VAIN not in world.writer.prompts[1]


def test_the_game_makes_it_a_meeting(world: World):
    world.with_story()
    agree(world, Anna=(11, 20))
    world.day(11)
    world.hear(meets(world, day=11))
    assert world.waiting == [] and world.shown == [] and world.story.steps[0].waitings[0].how_it_ended == MEETING_INSTEAD
    news = world.stories.news(WORLD_ID)
    assert news.story_meetings == ("1|1|1|11",) and is_nobody_expected(replace(news, story_meetings=())) # Nobody waits, but the meeting still counts
    world.day(12)
    assert len(world.story.steps) == 1


# --- The memories ---

def with_missed(world: World) -> None:
    """Anna has waited in vain after step 1, and step 2 has happened on Day 11, step 3 on Day 12"""
    world.with_waiting()
    world.ask_for_news(Anna=OVER)
    world.work()
    world.day(12)
    assert marks(world) == [(1, 1), (1, 1, 1), (1, 2), (1, 3)]


def test_the_order_in_the_file(world: World):
    with_missed(world)
    text = world.memories(ANNA)
    assert text.index("[Story 1, Step 1]") < text.index("[Story 1, Step 1, Waiting 1]") < text.index("[Story 1, Step 2]")
    assert marks(world, BJORN) == [(1, 1), (1, 2), (1, 3)]


@pytest.mark.parametrize("button, expected", [
    (lambda world: world.stories.rewind(WORLD_ID, 1, 2), [(1, 1), (1, 1, 1), (1, 2)]),
    (lambda world: world.stories.write_step_again(WORLD_ID, 1, 2), [(1, 1), (1, 1, 1), (1, 2)]),
    (lambda world: world.stories.write_step_again(WORLD_ID, 1, 1), [(1, 1)]),
    (lambda world: world.stories.delete_story(WORLD_ID, 1), []),
])
def test_the_buttons_and_the_memory(world: World, button, expected):
    with_missed(world)
    job = button(world)
    if not isinstance(job, str):
        world.press(job)
    world.work()
    assert marks(world) == expected


def test_an_older_save_and_the_memory(world: World):
    with_missed(world)
    world.load_save(10)
    assert marks(world) == [(1, 1)]
    world.day(11)
    world.day(12)
    assert marks(world)[:2] == [(1, 1), (1, 1, 1)] and len(marks(world)) == 4 # The steps came back, so she had waited before them


# --- Older saves ---

def test_a_save_from_before_the_day_was_moved(world: World):
    world.with_story()
    agree(world, Anna=13)
    world.day(11)
    world.day(12)
    world.load_save(10)
    assert world.story.next_step_day == 11 and world.story.agreed_days() == []
    agree(world)
    world.day(11)
    assert len(world.questions) == 2 and [step.day for step in world.story.steps] == [10, 11]


def test_a_save_from_after_the_day_was_moved(world: World):
    world.with_story()
    agree(world, Anna=13)
    world.day(11)
    world.day(13)
    world.hear(meets(world, day=13))
    world.load_save(12)
    world.hear()
    assert world.waiting == [] and len(world.story.steps) == 1
    world.day(13)
    assert world.waiting == [ANNA]


def test_the_same_save_day_after_mantella_was_closed(world: World):
    world.with_story()
    agree(world, Anna=(13, 7))
    world.day(11)
    world.start_again()
    world.day(12)
    assert len(world.questions) == 1 and world.story.next_step_day == 13
    world.day(13)
    assert world.stories.news(WORLD_ID).waiting[0].hour == 7


# --- The buttons ---

def test_write_the_next_step_before_the_day(world: World):
    """The story does not wait any more. If they still want to meet, the question before the step after it says so"""
    world.with_story()
    agree(world, Anna=13)
    world.day(11)
    world.step()
    assert len(world.story.steps) == 2 and world.waiting == [] and world.story.agreed_days() == [] and VAIN not in world.writer.prompts[1]
    world.day(12)
    assert len(world.questions) == 2 and world.story.next_step_day == 13
    world.day(13)
    assert world.waiting == [ANNA]


def test_write_to_the_end_before_the_day(world: World):
    world.with_story()
    agree(world, Anna=13)
    world.day(11)
    world.press(world.stories.write_to_the_end(WORLD_ID, 1))
    assert world.story.is_fully_written() and world.waiting == []
    for day in range(12, 60):
        world.day(day)
    assert world.story.is_over()
