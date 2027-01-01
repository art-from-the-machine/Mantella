"""People from a story wait for the player, and the story waits with them: the question before a step and after the last one, how its answer is
read, when nobody waits any more, what the conversations and the next requests say about it, and older saves"""
import json

import pytest

from src.world_stories.game_news import IS_AT, MISSING, GameNews, NewsRequest, waiting_message
from src.world_stories.places import Places
from src.world_stories.story import MEETING_INSTEAD, MISSED, NOT_COME, NOT_POSSIBLE, PERSON_GONE, SKIPPED, TALKED, TRAVELS, Meeting, Story, StoryStep, WaitsForPlayer
from src.world_stories.story_texts import steps_text
from src.world_stories.story_waiting import WaitingAnswer, read_waiting
from tests.world_stories.story_world import FLAGON, HOLD_IDS, MARE, PLACES, PLAYER, WORLD_ID, World, names_in, section, since_last_step
from tests.world_stories.test_story_player_wants import NOBODY

ANNA, BJORN, CARLA, DAGNY, FREYA, KARI = "Anna Longhair", "Bjorn Oakhand", "Carla Swift", "Dagny Bluecloak", "Freya Stone", "Kari Hook"
WHY = "Dova has agreed to come along"
AT_THE_MARE = "at The Bannered Mare"
IN_VAIN = f"{ANNA} waited for {PLAYER} {AT_THE_MARE}, but {PLAYER} did not show up."
SINCE = "## Since the Last Step"


def waits_next(world: World, *names: str, reason: str = WHY, place: str | None = "The Bannered Mare", day: object = None, hour: object = None) -> None:
    """The next time Mantella asks, these people wait, or have agreed on this day and hour"""
    def change(data):
        data["waits_for_player"] = [{"name": name, "reason": reason, "meeting_day": day, "meeting_hour": hour, "waiting_place": place} for name in names]
    world.judge.waiting.answer_next(change)


def of_step(world: World, step: int = 0) -> list[WaitsForPlayer]:
    """Everybody who has waited after a step. By default, after the newest one"""
    return world.story.steps[step - 1].waitings


def is_ended(world: World, *waiting: str, wants: dict[str, str] | None = None, reason: str = WHY, place: str | None = "The Bannered Mare") -> Story:
    """The story ends with step 4 on Day 13, and then these people wait"""
    world.with_story(3)
    world.writer.status, world.judge.wants = "ends", wants or {}
    world.judge.waiting.answer_next(None) # Before the step
    waits_next(world, *waiting, reason=reason, place=place)
    world.day(13)
    world.writer.status, world.judge.wants = "goes on", {}
    assert world.story.is_over() and world.waiting == list(waiting)
    world.hear()
    return world.story


# --- When Mantella asks ---

def test_it_asks_before_every_step_but_the_first(world: World):
    world.with_story()
    assert world.questions == []
    for day in (11, 12, 13):
        world.day(day)
        assert len(world.questions) == day - 10 == len(world.story.steps) - 1
    assert world.waiting == [] and world.shown == []


def test_nothing_is_written_while_somebody_waits(world: World):
    world.with_waiting()
    assert f"{ANNA} is waiting for you {AT_THE_MARE} because of {world.story.title}" in world.message
    requests = world.requests
    for day in (11, 12, 13):
        world.day(day)
        assert len(world.story.steps) == 1 and world.waiting == [ANNA]
    assert world.requests == requests and len(world.questions) == 1


def test_what_the_question_says(world: World):
    world.with_story(2)
    world.day(12)
    first, second = world.questions
    assert "- Today is Day 11." in first and "- Today is Day 12." in second and "Today is Day 12\"" in second and "The story has already ended" not in second
    assert f"### {ANNA}" in second and f"### {BJORN}" in second and "{" not in second.split("Fill in this form")[0].split("## The Story")[0]
    steps = section(second, "## What Has Happened So Far")
    assert "Step 1, Day 10" in steps and "Step 2, Day 11" in steps
    places = section(second, f"## Places Where Somebody Can Wait for {PLAYER}")
    assert "- The Bannered Mare" in places and "- Sleeping Giant Inn" in places and "Ragged Flagon" not in places # Only those in the hold of the story
    assert f"{PLAYER} must be present for the next step of the story." in second and "{player_name}" not in second and "{this_day}" not in second


def test_somebody_who_can_not_be_there_is_not_in_the_question(world: World):
    world.with_story()
    world.is_like(BJORN, dead=True)
    world.is_like(CARLA, exists=False)
    world.day(11)
    assert f"### {ANNA}" in world.questions[0] and "### Bjorn" not in world.questions[0] and "### Carla" not in world.questions[0]


def test_several_steps_on_one_day(world: World):
    """Before each of them, Mantella asks, and the first one somebody waits for is not written"""
    world.with_story()
    world.config.world_stories_days_shortest = world.config.world_stories_days_longest = 0
    world.judge.waiting.answer_next(None, None)
    waits_next(world, ANNA)
    world.day(11)
    assert len(world.questions) == 3 and len(world.story.steps) == 3 and world.waiting == [ANNA]


def test_the_second_step_on_the_day_of_the_first(world: World):
    world.config.world_stories_days_shortest = world.config.world_stories_days_longest = 0
    world.config.world_stories_at_once = 1
    world.judge.waiting.good_answer = lambda prompt: {"waits_for_player": [{"name": next(line[4:] for line in prompt.splitlines() if line.startswith("### ")), "reason": WHY}]}
    world.day(10)
    assert len(world.story.steps) == 1 and len(world.questions) == 1 and world.story.open_waitings()


@pytest.mark.parametrize("button", ["next", "again", "to the end"])
def test_the_buttons_do_not_ask(world: World, button):
    world.with_story(2)
    asked = len(world.questions)
    world.press({"next": lambda: world.stories.write_next_step(WORLD_ID, 1), "again": lambda: world.stories.write_step_again(WORLD_ID, 1, 2),
                 "to the end": lambda: world.stories.write_to_the_end(WORLD_ID, 1)}[button]())
    assert len(world.questions) == asked


def test_it_does_not_ask_with_an_older_add_on(world: World):
    world.is_add_on_new = False
    world.judge.waiting.waits = {ANNA: WHY}
    world.with_story(3)
    assert world.questions == [] and world.waiting == []


@pytest.mark.parametrize("problem", [ConnectionError("no service"), "no JSON", ""])
def test_a_request_that_fails(world: World, problem):
    """The step is not written without knowing it. Mantella tries again with the next check"""
    world.with_story()
    requests = world.requests
    world.judge.waiting.answer_next(problem, problem)
    world.day(11)
    assert len(world.story.steps) == 1 and world.requests == requests and "step 2" in world.message
    world.judge.waiting.next_answers.clear()
    world.time += 100_000
    waits_next(world, ANNA)
    world.day(12)
    assert len(world.story.steps) == 1 and world.waiting == [ANNA]


def test_a_request_that_is_too_long(world: World):
    world.with_story()
    world.judge.token_limit = world.judge.waiting.token_limit = 10
    world.day(11)
    assert len(world.story.steps) == 1 and world.questions == [] and "too long" in world.message


def test_the_story_is_deleted_during_the_request(world: World):
    world.with_story()

    def delete():
        world.judge.waiting.while_asking = None
        world.stories.delete_story(WORLD_ID, 1)
    world.judge.waiting.while_asking = delete
    waits_next(world, ANNA)
    world.day(11)
    assert world.all == [] and world.waiting == []


def test_an_older_save_is_loaded_during_the_request(world: World):
    world.with_story(2)

    def load():
        world.judge.waiting.while_asking = None
        world.send_day(10, is_without_conversation=True)
    world.judge.waiting.while_asking = load
    waits_next(world, ANNA)
    world.day(12)
    assert world.waiting == [] and all(not step.waitings for step in world.story.steps)


# --- How the answer is read ---

@pytest.mark.parametrize("value", [value for value in NOBODY if "Ulfric" not in json.dumps(value) and PLAYER not in json.dumps(value) and value not in (5, [5], "usually empty")],
                         ids=lambda value: json.dumps(value)[:40])
def test_every_way_to_say_nobody(world: World, value):
    """Then the step is written, after one request"""
    world.with_story()
    world.judge.waiting.answer_next(lambda data: data.update(waits_for_player=value, waiting_place="The Bannered Mare"))
    world.day(11)
    assert len(world.story.steps) == 2 and world.waiting == [] and len(world.questions) == 1


def test_an_answer_without_the_fields(world: World):
    world.with_story()
    world.judge.waiting.answer_next("{}")
    world.day(11)
    assert len(world.story.steps) == 2 and len(world.questions) == 1


@pytest.mark.parametrize("value,expected", [
    ([{"name": ANNA, "reason": WHY}], {ANNA: WHY}), ({"name": ANNA, "reason": WHY}, {ANNA: WHY}), ([ANNA], {ANNA: ""}), (ANNA, {ANNA: ""}),
    ([{"name": ANNA}], {ANNA: ""}), ([{"name": ANNA, "reason": None}], {ANNA: ""}), ([{"name": ANNA, "reason": "null"}], {ANNA: ""}),
    ([{"name": "anna longhair", "reason": " Two\n lines "}], {ANNA: "Two lines"}), ([{"name": "Anna", "reason": WHY}], {ANNA: WHY}),
    ([{"name": BJORN, "reason": "b"}, {"name": ANNA, "reason": "a"}], {BJORN: "b", ANNA: "a"}), ([{"name": ANNA, "reason": "a"}, {"name": "", "reason": "x"}], {ANNA: "a"})])
def test_the_names_and_reasons(value, expected):
    answer, problems = read_waiting({"waits_for_player": value}, [ANNA, BJORN, CARLA], PLAYER)
    assert answer is not None and not problems and [(name, entry.reason) for name, entry in answer.items()] == list(expected.items())


def answer_for_anna(**fields: object) -> WaitingAnswer:
    answer, problems = read_waiting({"waits_for_player": [{"name": ANNA, "reason": WHY, **fields}]}, [ANNA, BJORN], PLAYER)
    assert answer is not None and not problems
    return answer[ANNA]


@pytest.mark.parametrize("place", [None, "", "null", "none", "None.", [], {}])
def test_an_answer_without_a_place(place):
    assert answer_for_anna(waiting_place=place) == answer_for_anna() == WaitingAnswer(WHY)


@pytest.mark.parametrize("day,expected", [(54, 54), ("54", 54), ("Day 54", 54), (54.0, 54), (None, None), ("null", None), ("", None), ("tomorrow", None), ([], None), ({}, None)])
def test_how_the_day_is_read(day, expected):
    """A day that can't be read counts like none, and the answer is not rejected"""
    assert answer_for_anna(meeting_day=day, how_the_day_was_counted=["They talked", 3]).day == expected


@pytest.mark.parametrize("hour,expected", [(20, 20), ("20", 20), ("20:00", 20), ("8 PM", 20), ("8 a.m.", 8), ("12 AM", 0), ("12 PM", 12), (0, 0), (24, 24), (20.0, 20),
                                           (25, None), (99, None), (None, None), ("null", None), ("evening", None), ([], None)])
def test_how_the_hour_is_read(hour, expected):
    assert answer_for_anna(meeting_day=54, meeting_hour=hour).hour == expected


def test_an_hour_without_a_day_says_nothing():
    assert answer_for_anna(meeting_hour=20) == WaitingAnswer(WHY)


@pytest.mark.parametrize("name", ["Ulfric Stormcloak", PLAYER, KARI])
def test_somebody_who_is_not_in_the_story(world: World, name):
    """The request is sent once more with the reason. After a second one like this, nothing is written yet"""
    world.with_story()
    waits_next(world, ANNA, name)
    waits_next(world, ANNA)
    world.day(11)
    assert len(world.questions) == 2 and f"{name} is not one of the people in the story, so {name} cannot wait for {PLAYER}." in world.questions[1]
    assert world.waiting == [ANNA]


def test_two_answers_with_somebody_who_is_not_in_the_story(world: World):
    world.with_story()
    waits_next(world, KARI)
    waits_next(world, KARI)
    world.day(11)
    assert len(world.questions) == 2 and world.waiting == [] and len(world.story.steps) == 1
    world.day(12)
    assert len(world.story.steps) == 2


# --- The place ---

@pytest.mark.parametrize("name", ["The Bannered Mare", "Bannered Mare", "the bannered-mare."])
def test_the_place_is_found_however_its_name_is_written(world: World, name):
    world.with_waiting(place=name)
    [waits] = of_step(world)
    assert (waits.place, waits.place_id, waits.is_area) == ("The Bannered Mare", MARE, False)
    assert world.shown == [f"{ANNA} is waiting for you {AT_THE_MARE}."]
    assert [(entry.place_id, entry.line) for entry in world.stories.news(WORLD_ID).waiting] == [(MARE, f"Meet {ANNA} {AT_THE_MARE}")]


def test_the_same_name_in_several_holds(world: World):
    world.with_waiting(place="Hall of the Dead")
    assert of_step(world)[0].place_id == "Skyrim.esm:016778" # In the town where Anna lives


def test_where_the_player_is_does_not_matter(world: World):
    world.game.places.current = "Markarth"
    world.with_waiting(place="Hall of the Dead")
    assert of_step(world)[0].place_id == "Skyrim.esm:016778"


@pytest.mark.parametrize("place", ["Jon's house", None, "null"])
def test_a_place_the_game_does_not_have(world: World, place):
    """They wait where the first of them is, and the message says so as soon as the game has"""
    world.with_story()
    waits_next(world, ANNA, BJORN, place=place)
    world.day(11)
    assert world.shown == [f"{ANNA} and {BJORN} are waiting for you."] and [entry.place_id for entry in world.stories.news(WORLD_ID).waiting] == ["", ""]
    world.ask_for_news(Anna=IS_AT + "Dragonsreach", Bjorn=IS_AT + "Whiterun")
    world.hear() # Now there is a place to which both can be brought
    assert world.shown == [f"{ANNA} and {BJORN} are waiting for you at Dragonsreach."]
    assert [entry.place_id for entry in world.stories.news(WORLD_ID).waiting] == ["Skyrim.esm:0165A3"] * 2 # So Bjorn is brought there too


def test_somebody_who_is_outside(world: World):
    world.with_story()
    waits_next(world, ANNA, place=None)
    world.day(11)
    world.hear(Anna=IS_AT + "Whiterun")
    assert world.shown == [f"{ANNA} is waiting for you in Whiterun."] and world.stories.news(WORLD_ID).waiting[0].place_id == ""
    world.hear(Anna=IS_AT + "Riverwood") # Only looked at once, so the message doesn't follow her around
    assert world.shown == [f"{ANNA} is waiting for you in Whiterun."]


@pytest.mark.parametrize("answer,expected", [(IS_AT, f"{ANNA} is waiting for you."), (MISSING, f"{ANNA} is waiting for you in Whiterun.")])
def test_nobody_knows_where_they_are(world: World, answer, expected):
    """If the game can't find somebody, they are at home, as far as anybody knows"""
    world.with_story()
    waits_next(world, ANNA, place=None)
    world.day(11)
    world.hear(Anna=answer)
    assert world.shown == [expected] and len(world.waiting) == 1


def test_the_game_has_not_sent_its_list(world: World):
    world.game.places = Places()
    world.changed_characters()
    world.with_story()
    waits_next(world, ANNA)
    world.day(11)
    assert "None." in section(world.questions[0], f"## Places Where Somebody Can Wait for {PLAYER}") and world.shown == [f"{ANNA} is waiting for you."]


def test_a_game_with_other_names(world: World):
    """The game is not in English, so its names for holds and places are in its own language"""
    world.game.places.take([f"{MARE}|Zur Beflaggten Mähre|Fürstentum Weißlauf|Weißlauf", f"{FLAGON}|Zersplitterte Flasche|Rift|Rifton"],
                           {"whiterun_hold": "Fürstentum Weißlauf", "the_rift": "Rift"})
    world.with_waiting(place="Zur beflaggten Mähre")
    assert "- Zur Beflaggten Mähre" in world.questions[0] and "Zersplitterte" not in world.questions[0]
    assert of_step(world)[0].place_id == MARE


def test_one_of_them_can_not_be_brought(world: World):
    world.with_waiting(ANNA, BJORN, CARLA)
    world.hear(Bjorn=MISSING)
    assert world.shown == [f"{ANNA} and {CARLA} are waiting for you {AT_THE_MARE}."]
    assert world.waiting == [ANNA, BJORN, CARLA] # The game tries again with every news
    told = world.short_talk(ANNA, at=MARE)
    assert told[0] == f"{ANNA} and {CARLA} are waiting here for {PLAYER}. {BJORN} did not come. The reason of {ANNA}: They have agreed on it"
    world.hear()
    assert world.shown == [f"{ANNA}, {BJORN} and {CARLA} are waiting for you {AT_THE_MARE}."]


def test_nobody_can_be_brought_to_the_place(world: World):
    """There is no way into the building, or something else keeps them. So they wait where the first of them is"""
    world.with_waiting(ANNA, BJORN)
    world.hear(Anna=IS_AT + "Dragonsreach", Bjorn=IS_AT + "Whiterun")
    assert world.shown == [f"{ANNA} and {BJORN} are waiting for you at Dragonsreach."]


def test_there_is_no_way_into_the_building_in_which_they_are(world: World):
    world.with_waiting()
    world.hear(Anna=IS_AT + "The Bannered Mare")
    assert world.shown == [f"{ANNA} is waiting for you {AT_THE_MARE}."] and world.stories.news(WORLD_ID).waiting[0].place_id == ""


def test_the_place_is_in_the_file(world: World):
    world.with_waiting()
    before = world.stories.news(WORLD_ID)
    world.start_again()
    assert world.stories.news(WORLD_ID) == before and before.id == world.stories.news(WORLD_ID).id
    assert Story.from_dict(json.loads(json.dumps(world.story.to_dict()))).open_waitings() == world.story.open_waitings() != []


def test_a_file_from_before():
    step = StoryStep.from_dict({"day": 3})
    assert step.waitings == step.open_waitings == step.agreed == [] and not step.asks_who_waits and step.is_question_needed and step.due_day is None


# --- The messages ---

@pytest.mark.parametrize("names,where,expected", [
    (["Jon"], "at the Mare", "Jon is waiting for you at the Mare."), (["Jon", "Idolaf"], "in Whiterun", "Jon and Idolaf are waiting for you in Whiterun."),
    (["Jon", "Idolaf", "Olfina"], "", "Jon, Idolaf and Olfina are waiting for you."),
    (["Jon", "Idolaf", "Olfina", "Brenuin"], "at the Mare", "Jon, Idolaf and 2 others are waiting for you at the Mare.")])
def test_names_are_merged_into_one_message(names, where, expected):
    assert waiting_message(names, where) == expected


def two_stories(world: World, place: str) -> None:
    """Anna waits because of the first story, and Freya because of the second one"""
    world.with_waiting()
    world.start(FREYA)
    world.judge.waiting.waits, world.judge.waiting.place = {FREYA: "f"}, place
    world.day(12)
    world.judge.waiting.waits = {}
    assert world.waiting == [ANNA, FREYA], world.message


def test_the_same_place(world: World):
    two_stories(world, "Bannered Mare")
    assert world.shown == [f"{ANNA} and {FREYA} are waiting for you {AT_THE_MARE}."]
    assert "Freya" not in world.short_talk(ANNA, at=MARE)[0] # It is not about the same thing


def test_different_places_and_one_of_two_is_done(world: World):
    two_stories(world, "Dragonsreach")
    assert world.shown == [f"{ANNA} is waiting for you {AT_THE_MARE}.", f"{FREYA} is waiting for you at Dragonsreach."]
    world.talk(ANNA, at=MARE)
    assert world.shown == [f"{FREYA} is waiting for you at Dragonsreach."]


def test_both_kinds_at_once(world: World):
    world.with_waiting()
    world.judge.wants = {FREYA: "f"}
    world.start(FREYA)
    assert world.shown == [f"{FREYA} wants to talk to you.", f"{ANNA} is waiting for you {AT_THE_MARE}."] and world.wanting == [FREYA]


def test_their_names_in_the_game(world: World):
    world.is_like(ANNA, game_name="Anna Langhaar", game_ref_id="0FFFFF")
    world.with_waiting()
    [waits] = world.stories.news(WORLD_ID).waiting
    assert world.shown == [f"Anna Langhaar is waiting for you {AT_THE_MARE}."] and waits.line == f"Meet Anna Langhaar {AT_THE_MARE}" and waits.person.ref_id == "0FFFFF"
    assert world.short_talk(ANNA, at=MARE)[0].startswith(f"Anna Langhaar is waiting here for {PLAYER}.")


# --- The days ---

def test_the_player_does_not_come(world: World):
    """The game says nothing, so their time must have passed after two days and one more. The step is written at once and without asking again"""
    world.with_waiting()
    world.day(13)
    assert len(world.story.steps) == 1
    world.day(14)
    assert len(world.story.steps) == 2 and len(world.questions) == 1 and world.waiting == [] and world.shown == []
    assert of_step(world, 1)[0].how_it_ended == NOT_COME and f"{ANNA} no longer waits for you {AT_THE_MARE} ({world.story.title}), because you did not come" in world.message
    assert since_last_step(world.writer.prompts[1]) == since_last_step(world.judge.prompts[1]) == ([], {ANNA: f"[Day 14]\n- {IN_VAIN}"})
    world.day(15)
    assert len(world.questions) == 2 # Before the step after it as usual


def test_many_days_are_skipped(world: World):
    world.with_waiting()
    world.day(60)
    assert len(world.story.steps) == 2 and world.waiting == []


@pytest.mark.parametrize("days,until", [(1, 13), (5, 17)])
def test_the_setting(world: World, days, until):
    world.config.world_stories_days_waits = days
    world.with_waiting()
    world.day(until - 1)
    assert len(world.story.steps) == 1
    world.day(until)
    assert len(world.story.steps) == 2


def test_no_limit(world: World):
    world.config.world_stories_days_waits = 0
    world.with_waiting()
    world.day(500)
    assert len(world.story.steps) == 1 and world.waiting == [ANNA]


def test_the_days_begin_when_the_game_has_heard_of_it(world: World):
    """The player sleeps for a week right after the question was answered"""
    world.with_story()
    waits_next(world, ANNA)
    world.day(11)
    world.day(18)
    assert world.waiting == [ANNA] and of_step(world)[0].received_day is None
    news = world.stories.news(WORLD_ID)
    world.stories.request_for_news(WORLD_ID, NewsRequest("something older"))
    assert of_step(world)[0].received_day is None
    world.stories.request_for_news(WORLD_ID, NewsRequest(news.id))
    assert of_step(world)[0].received_day == 18
    world.day(20)
    world.hear()
    assert of_step(world)[0].received_day == 18 and world.waiting == [ANNA]
    world.day(21)
    assert len(world.story.steps) == 2


# --- The button ---

def test_go_on_without_me(world: World):
    world.with_waiting()
    job = world.go_on_without_me()
    assert not job.has_failed and len(world.story.steps) == 2 and len(world.questions) == 1 and world.waiting == []
    assert of_step(world, 1)[0].how_it_ended == SKIPPED and IN_VAIN in world.writer.prompts[1] and IN_VAIN in world.judge.prompts[1]
    refused = world.go_on_without_me()
    assert refused.has_failed and "Nobody waits for you" in refused.message


def test_go_on_without_me_and_the_request_fails(world: World):
    """Nobody waits any more, and the step is written with the next check, without asking"""
    world.with_waiting()
    world.writer.answer_next(ConnectionError("no service"))
    assert world.go_on_without_me().has_failed and world.waiting == [] and len(world.story.steps) == 1
    world.time += 100_000
    world.day(12)
    assert len(world.story.steps) == 2 and len(world.questions) == 1 and IN_VAIN in world.writer.prompts[-1]


@pytest.mark.parametrize("state", [{"dead": True}, {"follower": True}])
def test_go_on_without_me_and_the_main_person_can_not(world: World, state):
    world.with_waiting(BJORN)
    world.is_like(ANNA, **state)
    world.send_answers([world.answer(world.person(ANNA))])
    refused = world.go_on_without_me()
    assert refused.has_failed and ANNA in refused.message and world.story.open_waitings() and len(world.story.steps) == 1


def test_write_the_next_step_while_somebody_waits(world: World):
    world.with_waiting()
    world.step()
    assert len(world.story.steps) == 2 and world.waiting == [] and of_step(world, 1)[0].how_it_ended == SKIPPED
    assert since_last_step(world.writer.prompts[1]) == ([f"- {IN_VAIN}"], {}) and len(world.questions) == 1 # She doesn't remember it yet


def test_write_the_next_step_while_somebody_waits_and_it_fails(world: World):
    world.with_waiting()
    world.writer.answer_next(ConnectionError("no service"))
    assert world.step().has_failed and world.waiting == [ANNA]


def test_write_to_the_end_while_somebody_waits(world: World):
    world.with_waiting()
    world.press(world.stories.write_to_the_end(WORLD_ID, 1))
    assert world.story.is_fully_written() and world.waiting == [] and len(world.questions) == 1
    for day in range(12, 20):
        world.day(day)
        assert world.waiting == []
    assert world.story.is_over() and len(world.questions) == 1


def test_end_this_story_while_somebody_waits(world: World):
    world.with_waiting()
    assert f"once {ANNA} no longer waits for you" in world.stories.end_story(WORLD_ID, 1)
    world.day(12)
    assert world.waiting == [ANNA]


# --- They have met ---

def test_the_player_talks_to_them(world: World):
    """After one or two days, the next step is due again, and so is the question. Nobody waits, so it is written, and follows from the talk"""
    world.with_waiting()
    world.day(12)
    told = world.talk(ANNA, at=MARE, text="Dova helped her.")
    assert told[0] == f"{ANNA} is waiting here for {PLAYER}. Reason: They have agreed on it" and told[1].startswith(f"What {ANNA} remembers of it: ") and len(told) == 2
    assert of_step(world)[0].how_it_ended == TALKED and world.waiting == [] and world.shown == [] and len(world.story.steps) == 1
    world.day(13)
    assert len(world.questions) == 2 and "Dova helped her." in world.questions[1] and len(world.story.steps) == 2
    assert since_last_step(world.writer.prompts[1]) == ([], {ANNA: "[Day 12, noon]\nDova helped her."}) and "did not show up" not in world.writer.prompts[1]


def test_they_agree_on_something_new(world: World):
    world.with_waiting()
    world.talk(ANNA, at=MARE)
    waits_next(world, BJORN, place="Dragonsreach")
    world.day(12)
    assert world.waiting == [BJORN] and world.shown == [f"{BJORN} is waiting for you at Dragonsreach."] and len(of_step(world)) == 2
    world.hear()
    world.day(15)
    assert len(world.story.steps) == 2 and "Bjorn Oakhand waited for Dova at Dragonsreach" in world.writer.prompts[1] and IN_VAIN not in world.writer.prompts[1]


def test_nobody_waits_the_second_time(world: World):
    world.with_waiting()
    world.talk(ANNA, at=MARE)
    world.day(12)
    assert len(world.questions) == 2 and len(world.story.steps) == 2


def test_the_day_is_drawn_anew_after_a_talk(world: World):
    world.with_waiting()
    world.config.world_stories_days_shortest = world.config.world_stories_days_longest = 4
    world.talk(ANNA, at=MARE)
    assert world.story.next_step_day == 15
    world.day(14)
    assert len(world.questions) == 1


def test_a_talk_that_is_too_short(world: World):
    world.with_waiting()
    assert len(world.short_talk(ANNA, at=MARE)) == 2 and world.waiting == [ANNA]
    assert len(world.talk(ANNA, at=MARE)) == 2 and world.waiting == [] # Brought up again


def test_the_player_meets_them_somewhere_else(world: World):
    """It counts like the meeting"""
    world.with_waiting()
    assert world.talk(ANNA)[0] == f"{ANNA} is waiting for {PLAYER} {AT_THE_MARE}. Reason: They have agreed on it"
    assert world.waiting == [] and of_step(world)[0].how_it_ended == TALKED


def test_the_place_belongs_to_somebody_else(world: World):
    world.with_waiting()
    assert " is waiting for Dova at " in world.short_talk(ANNA, at=FLAGON)[0]


@pytest.mark.parametrize("name", [BJORN, DAGNY])
def test_a_conversation_with_somebody_who_does_not_wait(world: World, name):
    world.with_waiting()
    assert world.talk(name) == [] and world.waiting == [ANNA]


def test_one_talk_is_enough_for_all_who_wait(world: World):
    world.with_waiting(ANNA, BJORN, CARLA, reason="")
    told = world.talk(BJORN, at=MARE)
    assert told[0] == f"{BJORN}, {ANNA} and {CARLA} are waiting here for {PLAYER}." and world.waiting == []


def test_each_of_them_is_told_about_once(world: World):
    world.with_waiting(ANNA, BJORN)
    world.talk_to(ANNA)
    assert len(world.tell(ANNA, at=MARE)) == 2 and world.tell(ANNA, at=MARE) == []
    world.join_talk(BJORN)
    joined = world.tell(ANNA, BJORN, at=MARE)
    assert joined[0].startswith(f"{BJORN} and {ANNA} are waiting here for {PLAYER}. The reason of {BJORN}: ") and len(joined) == 2
    world.end_talk(ANNA, BJORN)
    assert world.waiting == []


def test_somebody_with_reasons_from_two_stories(world: World):
    """Anna wants to talk because of a story that is over, and waits because of her next one. Both are told, and one talk is enough"""
    is_ended(world, wants={ANNA: "the old one"})
    world.start(ANNA)
    waits_next(world, ANNA, reason="the new one")
    world.day(14)
    assert world.wanting == [ANNA] and world.waiting == [ANNA]
    told = world.talk(ANNA, at=MARE)
    assert told[0].endswith("Reason: the old one") and told[2].endswith("Reason: the new one") and len(told) == 4
    assert world.wanting == [] and world.waiting == []


def test_somebody_who_joins_later_and_waits(world: World):
    world.with_waiting()
    world.talk_to(DAGNY)
    assert world.tell(DAGNY, at=MARE) == []
    world.join_talk(ANNA)
    assert len(world.tell(DAGNY, ANNA, at=MARE)) == 2
    world.end_talk(DAGNY, ANNA)
    assert world.waiting == []


def test_only_whoever_remembers_it_has_talked(world: World):
    world.with_waiting()
    world.talk_to(DAGNY, ANNA)
    world.tell(DAGNY, ANNA, at=MARE)
    world.end_talk(DAGNY)
    assert world.waiting == [ANNA]


def test_a_conversation_without_the_player(world: World):
    world.with_waiting()
    world.conversation(ANNA, BJORN)
    assert world.waiting == [ANNA]


def test_the_question_is_asked_during_the_conversation(world: World):
    """It waits, like the step, so what they have just agreed on counts"""
    world.with_story()
    world.talk_to(ANNA)
    waits_next(world, ANNA)
    world.day(11)
    assert world.questions == [] and world.tell(ANNA) == []
    world.end_talk(ANNA, text="Dova has promised to come.")
    assert len(world.questions) == 1 and "Dova has promised to come." in world.questions[0] and world.waiting == [ANNA]


def test_the_days_run_out_during_the_conversation(world: World):
    world.with_waiting()
    world.talk_to(ANNA)
    assert len(world.tell(ANNA, at=MARE)) == 2
    world.day(14)
    assert len(world.story.steps) == 1 and world.waiting == [ANNA]
    world.end_talk(ANNA)
    assert of_step(world)[0].how_it_ended == TALKED and len(world.story.steps) == 1
    world.day(15)
    assert len(world.story.steps) == 2 and "did not show up" not in world.writer.prompts[1]


def test_the_days_run_out_during_a_conversation_that_is_not_remembered(world: World):
    world.with_waiting()
    world.talk_to(ANNA)
    world.tell(ANNA, at=MARE)
    world.day(14)
    world.stories.conversation_ended()
    world.work()
    assert len(world.story.steps) == 2 and IN_VAIN in world.writer.prompts[1]


# --- Wants to talk, and waits ---

def test_before_a_next_step_only_the_waiting_counts(world: World):
    world.with_story()
    world.judge.wants = {ANNA: "a", BJORN: "b"}
    world.day(11)
    world.judge.wants = {}
    assert world.wanting == [ANNA, BJORN]
    waits_next(world, ANNA)
    world.day(12)
    assert world.wanting == [BJORN] and world.shown == [f"{BJORN} wants to talk to you.", f"{ANNA} is waiting for you {AT_THE_MARE}."]
    told = world.short_talk(ANNA, at=MARE)
    assert "is waiting here" in told[0] and "wants to talk" not in "".join(told)
    world.hear()
    world.day(15)
    for prompt in (world.writer.prompts[-1], world.judge.prompts[-1]):
        assert since_last_step(prompt) == ([f"- {BJORN} wanted to talk to {PLAYER}, but could not find {PLAYER}."], {ANNA: f"[Day 15]\n- {IN_VAIN}"})


def test_they_no_longer_want_to_talk_after_the_waiting(world: World):
    world.with_story()
    world.judge.wants = {ANNA: "a"}
    world.day(11)
    world.judge.wants = {}
    waits_next(world, ANNA)
    world.day(12)
    world.talk(ANNA, at=MARE)
    assert world.wanting == [] and world.shown == []


# --- What later requests say ---

def test_the_line_stays_in_the_story(world: World):
    """Otherwise, the old promise would still be in people's memories, and they would wait again and again"""
    world.with_waiting()
    world.day(14)
    world.day(15)
    world.day(16)
    line = f"Afterwards: {IN_VAIN}"
    for prompt in (world.writer.prompts[2], world.judge.prompts[2], world.writer.prompts[3], world.judge.prompts[3], world.questions[1], world.questions[2]):
        assert prompt.count(line) == 1 and prompt.count(IN_VAIN) == 2 and SINCE not in prompt # Also in her memories
    assert world.writer.prompts[1].count(IN_VAIN) == world.judge.prompts[1].count(IN_VAIN) == 1 # Only as her new memory


def test_several_have_waited_in_vain(world: World):
    world.with_waiting(ANNA, BJORN, CARLA)
    world.hear(Carla=MISSING)
    world.day(14)
    assert since_last_step(world.writer.prompts[1]) == ([], {name: f"[Day 14]\n- {name} waited for {PLAYER} {AT_THE_MARE}, but {PLAYER} did not show up." for name in (ANNA, BJORN)})
    world.day(15)
    assert f"Afterwards: {ANNA} and {BJORN} waited for {PLAYER} {AT_THE_MARE}, but {PLAYER} did not show up." in world.writer.prompts[2]


# --- Somebody is gone ---

@pytest.mark.parametrize("state", [{"dead": True}, {"exists": False}])
def test_somebody_who_was_expected_is_gone(world: World, state):
    world.with_waiting(ANNA, BJORN)
    world.is_like(BJORN, **state)
    world.day(12)
    assert len(world.story.steps) == 2 and len(world.questions) == 1 and world.waiting == [] and "is gone" in world.message
    assert of_step(world, 1)[0].how_it_ended == PERSON_GONE and "did not show up" not in world.writer.prompts[1]


def test_the_main_person_dies(world: World):
    world.with_waiting(BJORN)
    world.is_like(ANNA, dead=True)
    world.day(12)
    assert world.story.is_over() and world.waiting == [] and world.shown == [] and len(world.story.steps) == 1


def test_somebody_else_from_the_story_dies(world: World):
    """They don't wait, so the others still do"""
    world.with_waiting()
    world.is_like(CARLA, dead=True)
    world.day(12)
    assert world.waiting == [ANNA] and len(world.story.steps) == 1


def test_somebody_is_left_out_by_the_player(world: World):
    world.with_waiting(ANNA, BJORN)
    world.config.world_stories_leave_out = BJORN
    assert world.waiting == [ANNA]
    world.day(12)
    assert world.waiting == [] and len(world.story.steps) == 2


def test_somebody_who_waits_begins_to_travel_with_the_player(world: World):
    """They can talk at any time, so they don't wait anywhere"""
    world.with_waiting(BJORN, reason=WHY)
    world.is_like(BJORN, follower=True)
    world.day(12)
    assert world.waiting == [] and world.shown == [f"{BJORN} wants to talk to you."] and len(world.story.steps) == 1
    assert world.talk(BJORN)[0] == f"{BJORN} wants to talk to {PLAYER}. Reason: {WHY}"
    assert of_step(world)[0].how_it_ended == TALKED and world.shown == []
    world.day(13)
    assert len(world.questions) == 2 and len(world.story.steps) == 2


def test_somebody_who_waits_no_longer_travels_with_the_player(world: World):
    world.with_waiting(BJORN)
    world.is_like(BJORN, follower=True)
    world.day(12)
    world.is_like(BJORN, follower=False)
    world.day(13)
    assert world.waiting == [BJORN] and world.shown == [f"{BJORN} is waiting for you {AT_THE_MARE}."]
    world.day(14)
    assert f"{BJORN} waited for {PLAYER} {AT_THE_MARE}, but {PLAYER} did not show up." in world.writer.prompts[1]


@pytest.mark.parametrize("how", ["days", "without me", "next step"])
def test_nobody_waits_in_vain_while_they_travel_with_the_player(world: World, how):
    world.with_waiting(BJORN)
    world.is_like(BJORN, follower=True)
    world.day(12)
    if how == "days":
        world.day(14)
        assert f"{BJORN} no longer waits for you {AT_THE_MARE} ({world.story.title}), because you travel together" in world.message
    elif how == "without me":
        world.go_on_without_me()
    else:
        world.press(world.stories.write_next_step(WORLD_ID, 1))
    assert of_step(world, 1)[0].how_it_ended == TRAVELS and len(world.story.steps) == 2 and len(world.questions) == 1
    assert "did not show up" not in world.writer.prompts[1] + world.judge.prompts[1]
    assert f"{BJORN} is traveling with {PLAYER} now" in world.writer.prompts[1]


@pytest.mark.parametrize("how", ["days", "without me", "next step"])
def test_one_of_two_who_wait_travels_with_the_player(world: World, how):
    """Only the other one has waited in vain, in this step and in all later ones"""
    world.with_waiting(ANNA, BJORN)
    world.is_like(BJORN, follower=True)
    world.day(12)
    assert world.waiting == [ANNA] and world.shown == [f"{BJORN} wants to talk to you.", f"{ANNA} is waiting for you {AT_THE_MARE}."]
    if how == "days":
        world.day(14)
    elif how == "without me":
        world.go_on_without_me()
    else:
        world.press(world.stories.write_next_step(WORLD_ID, 1))
    assert of_step(world, 1)[0].was_missed and SINCE in world.writer.prompts[1] and IN_VAIN in world.writer.prompts[1]
    world.day(world.story.next_step_day)
    assert len(world.story.steps) == 3 and IN_VAIN in world.writer.prompts[2] and f"{BJORN} waited" not in world.writer.prompts[2]


def test_the_player_comes_together_with_one_of_them(world: World):
    world.with_waiting(ANNA, BJORN, reason=WHY)
    world.is_like(BJORN, follower=True)
    world.day(12)
    events = world.talk(ANNA, BJORN, at=MARE)
    assert f"{ANNA} is waiting here for {PLAYER}. Reason: {WHY}" in events and f"{BJORN} wants to talk to {PLAYER}. Reason: {WHY}" in events
    assert of_step(world)[0].how_it_ended == TALKED


def test_the_answer_names_somebody_who_travels_with_the_player(world: World):
    world.with_story()
    world.is_like(BJORN, follower=True)
    waits_next(world, BJORN)
    world.day(11)
    assert f"{BJORN} wants to talk to you because of {world.story.title}" in world.message and "waiting for you" not in world.message
    assert world.shown == [f"{BJORN} wants to talk to you."] and world.waiting == []
    world.hear() # The days begin as always
    world.day(14)
    assert of_step(world, 1)[0].how_it_ended == TRAVELS and len(world.story.steps) == 2


def test_somebody_travels_with_the_player_after_the_last_step(world: World):
    is_ended(world, ANNA, BJORN)
    world.is_like(BJORN, follower=True)
    world.day(16)
    [waits] = of_step(world)
    assert waits.how_it_ended == NOT_COME and [entry.person.name for entry in waits.end.memories] == [ANNA]


def test_everybody_travels_with_the_player_after_the_last_step(world: World):
    is_ended(world, BJORN)
    world.is_like(BJORN, follower=True)
    world.day(16)
    [waits] = of_step(world)
    assert waits.how_it_ended == TRAVELS and waits.end.memories == [] and world.shown == []


def test_a_save_from_before_they_traveled_with_the_player(world: World):
    """They wait again. If nothing changes until then, the step that was written comes back"""
    world.with_waiting(BJORN)
    world.day(12)
    world.is_like(BJORN, follower=True)
    world.day(14)
    world.is_like(BJORN, follower=False)
    world.load_save(12)
    assert world.waiting == [BJORN]
    world.day(14)
    assert of_step(world, 1)[0].how_it_ended == TRAVELS and len(world.story.steps) == 2 and len(world.writer.prompts) == 2


def test_the_main_person_travels_with_the_player(world: World):
    """The story pauses until they no longer do"""
    world.with_waiting()
    world.is_like(ANNA, follower=True)
    world.day(14)
    assert len(world.story.steps) == 1 and world.waiting == [] and "no longer travels with you" in world.message
    world.is_like(ANNA, follower=False)
    world.day(16)
    assert len(world.story.steps) == 2 and len(world.questions) == 1


# --- Turned off ---

MET = f"Afterwards: {ANNA} waited for {PLAYER} {AT_THE_MARE}, and they met and talked on Day 11."


def test_conversation_summaries_are_turned_off(world: World):
    """Everything about who waits works as with them. The story knows that they have met, also in every later step"""
    world.config.conversation_summary_enabled = False
    world.with_waiting()
    assert world.short_talk(ANNA, at=MARE) and world.waiting == [ANNA]
    assert world.talk_without_summary(ANNA, at=MARE) and world.waiting == [] and world.shown == [] and of_step(world)[0].how_it_ended == TALKED
    world.start_again() # It is saved
    asked = len(world.questions)
    world.day(world.story.next_step_day)
    assert len(world.story.steps) == 2 and len(world.questions) == asked + 1
    assert all(MET in prompt and IN_VAIN not in prompt for prompt in (world.questions[-1], world.writer.prompts[-1], world.judge.prompts[-1]))
    world.day(world.story.next_step_day)
    assert len(world.story.steps) == 3 and MET in world.writer.prompts[-1]


def test_an_ordinary_talk_is_not_noted(world: World):
    """Only somebody who wanted to talk or waited counts"""
    world.with_waiting()
    world.talk_without_summary(BJORN, CARLA)
    assert world.waiting == [ANNA] and "talked on Day" not in steps_text(world.story.steps, PLAYER)


def test_two_people_who_waited_have_met_the_player(world: World):
    world.with_waiting(ANNA, BJORN)
    world.talk_without_summary(ANNA, BJORN, at=MARE)
    assert steps_text(world.story.steps, PLAYER).endswith(f"\nAfterwards: {ANNA} and {BJORN} waited for {PLAYER} {AT_THE_MARE}, and they met and talked on Day 11.")


@pytest.mark.parametrize("place", [MARE, FLAGON])
def test_only_one_of_two_has_met_the_player(world: World, place):
    """That is enough for both of them to stop waiting, but only one has talked"""
    world.with_waiting(ANNA, BJORN)
    world.talk_without_summary(ANNA, at=place)
    world.start_again() # It is saved
    assert world.waiting == []
    assert steps_text(world.story.steps, PLAYER).endswith(f"\nAfterwards: {ANNA} and {BJORN} waited for {PLAYER} {AT_THE_MARE}. {ANNA} and {PLAYER} met and talked on Day 11.")


def test_they_meet_in_an_older_save_without_a_summary(world: World):
    """The step in which the player did not come is written anew"""
    world.with_waiting()
    world.day(14)
    assert len(world.story.steps) == 2 and "did not show up" in world.writer.prompts[-1]
    world.load_save(11)
    assert world.waiting == [ANNA] and len(world.story.steps) == 2
    world.talk_without_summary(ANNA, at=MARE)
    assert len(world.story.steps) == 1 and world.waiting == []
    world.day(world.story.next_step_day)
    assert len(world.story.steps) == 2 and MET in world.writer.prompts[-1] and "did not show up" not in world.writer.prompts[-1] + world.memories(ANNA)


def test_the_meeting_comes_back_with_the_step_after_it(world: World):
    """An older save is loaded, and the player does nothing differently"""
    world.with_waiting()
    world.day(12)
    world.talk_without_summary(ANNA, at=MARE)
    day = world.story.next_step_day
    world.day(day)
    world.load_save(11)
    assert world.waiting == [ANNA] and "met and talked" not in steps_text(world.story.steps, PLAYER)
    world.day(day)
    assert len(world.story.steps) == 2 and "met and talked on Day 12" in steps_text(world.story.steps, PLAYER)


@pytest.mark.parametrize("is_first", [True, False], ids=["before Mantella hears of the conversation", "during it"])
def test_a_meeting_with_meet_at_is_kept(world: World, is_first):
    """The game takes care of it and says when it is over"""
    world.with_waiting()
    world.hear(meeting(world))
    world.day(12)
    if is_first:
        world.hear()
        world.time += 5
        world.stories.conversation_ended() # Every start begins with this, in case the one before was left open
    world.talk_to(ANNA)
    world.tell(ANNA)
    if not is_first:
        world.hear()
    world.time += 1000 # A long one
    world.stories.conversation_ended([world.in_game(ANNA).name])
    world.day(world.story.next_step_day)
    text = f"{ANNA} waited for {PLAYER} at Dragonsreach, and they met and talked on Day 12."
    assert len(world.story.steps) == 2 and all(text in prompt for prompt in (world.questions[-1], world.writer.prompts[-1], world.judge.prompts[-1]))
    world.load_save(11)
    assert text not in steps_text([step for step in world.story.steps if not step.is_waiting], PLAYER)


def test_a_meeting_that_was_not_agreed_on_in_the_loaded_save(world: World):
    """The save is from earlier on the same day. The game's first request after it names no news"""
    world.with_waiting()
    world.hear(meeting(world))
    world.load_save(11)
    world.stories.request_for_news(WORLD_ID, NewsRequest())
    world.stories.conversation_starts(WORLD_ID, 11, [world.in_game(ANNA)])
    world.stories.conversation_ended([world.in_game(ANNA).name])
    assert "met and talked" not in steps_text(world.story.steps, PLAYER)


@pytest.mark.parametrize("is_asked_for_news", [True, False])
def test_an_older_save_is_loaded_during_the_meeting(world: World, is_asked_for_news):
    """It is from before they agreed on it. The old conversation is still open in Mantella, and only ends when the next one starts"""
    world.with_waiting()
    world.hear(meeting(world))
    world.hear()
    world.talk_to(ANNA)
    world.load_save(11)
    if is_asked_for_news:
        world.stories.request_for_news(WORLD_ID, NewsRequest())
    world.stories.conversation_ended([world.in_game(ANNA).name])
    assert "met and talked" not in steps_text(world.story.steps, PLAYER)


@pytest.mark.parametrize("is_first", [True, False], ids=["before Mantella hears of the conversation", "during it"])
def test_a_meeting_begins_at_midnight(world: World, is_first):
    """The game says that it was kept a moment before it says that the next day has begun"""
    world.with_waiting()
    world.hear(Meeting(world.in_game(ANNA), "Dragonsreach", "a reason", False, 13))
    world.day(12)
    if not is_first:
        world.talk_to(ANNA)
    world.hear()
    if is_first:
        world.stories.conversation_starts(WORLD_ID, 13, [world.in_game(ANNA)])
    else:
        world.day(13)
    world.stories.conversation_ended([world.in_game(ANNA).name])
    assert f"{ANNA} waited for {PLAYER} at Dragonsreach, and they met and talked on Day 13." in steps_text(world.story.steps, PLAYER)


@pytest.mark.parametrize("why", ["an ordinary talk before it", "called off", "somebody else", "too short"])
def test_a_meeting_with_meet_at_that_has_not_taken_place(world: World, why):
    world.with_waiting()
    later = Meeting(world.in_game(ANNA), "Dragonsreach", "a reason", False, 13)
    world.hear(later)
    world.day(12)
    if why == "an ordinary talk before it":
        world.talk_without_summary(ANNA)
    elif why == "called off":
        world.talk_to(ANNA)
        world.hear()
        world.stories.conversation_ended([world.in_game(ANNA).name])
    else:
        world.day(13)
        world.talk_to(ANNA, BJORN)
        world.hear()
        world.stories.conversation_ended([world.in_game(BJORN).name] if why == "somebody else" else [])
        world.time += 1000
        world.talk_without_summary(ANNA) # Another conversation later on
    assert "met and talked" not in steps_text(world.story.steps, PLAYER)


def test_an_older_add_on_is_installed(world: World):
    world.with_waiting()
    world.is_add_on_new = False
    world.day(12)
    assert len(world.story.steps) == 2 and world.waiting == [] and of_step(world, 1)[0].how_it_ended == NOT_POSSIBLE
    assert "because the Mantella add-on in your game is too old" in world.message and "did not show up" not in world.writer.prompts[1]


def test_world_stories_is_turned_off(world: World):
    world.with_waiting()
    world.config.world_stories_enabled = False
    assert world.stories.news(WORLD_ID) == GameNews(is_over=True) and world.short_talk(ANNA, at=MARE) == [] and world.stories.who_waits(WORLD_ID, 1) == []
    world.day(20)
    assert len(world.story.steps) == 1
    world.config.world_stories_enabled = True
    assert world.waiting == [ANNA]


# --- Older saves ---

def test_a_save_from_before_the_waiting(world: World):
    world.with_waiting(steps=2) # From Day 12 on
    asked = len(world.questions)
    world.load_save(11)
    assert world.waiting == [] and world.shown == []
    world.day(12)
    assert world.waiting == [ANNA] and len(world.questions) == asked
    assert of_step(world)[0].received_day is None
    world.hear()
    assert of_step(world)[0].received_day == 12


def test_a_save_from_before_the_step(world: World):
    world.with_waiting(steps=2)
    asked = len(world.questions)
    world.load_save(10)
    world.day(11)
    assert len(world.story.waiting_steps()) == 0 and world.waiting == []
    world.day(12)
    assert world.waiting == [ANNA] and len(world.questions) == asked and len(world.story.steps) == 2


def test_a_save_from_during_the_waiting(world: World):
    world.with_waiting()
    world.day(13)
    world.load_save(12)
    assert world.waiting == [ANNA] and of_step(world)[0].received_day == 11
    world.day(14)
    assert len(world.story.steps) == 2


def test_a_save_from_before_the_talk(world: World):
    world.with_waiting()
    world.day(13)
    world.talk(ANNA, at=MARE)
    assert world.waiting == []
    world.load_save(12)
    assert world.waiting == [ANNA]
    world.day(13)
    assert world.waiting == [ANNA] and len(world.story.steps) == 1 # They have not talked in this save
    world.day(14)
    assert len(world.story.steps) == 2


def test_a_save_from_before_the_player_did_not_come(world: World):
    """This time, the player goes there. The step that was written without them no longer fits"""
    world.with_waiting()
    world.day(14)
    assert len(world.story.steps) == 2
    world.load_save(12)
    assert world.waiting == [ANNA]
    world.talk(ANNA, at=MARE, text="Dova came this time.")
    assert world.waiting == []
    world.day(13)
    world.day(14)
    assert "Dova came this time." in world.writer.prompts[-1] and all("did not show up" not in prompt for prompt in world.writer.prompts[2:])


def test_the_player_does_not_come_in_the_older_save_either(world: World):
    world.with_waiting()
    world.day(14)
    requests, questions = world.requests, len(world.questions)
    world.load_save(12)
    world.day(14)
    assert len(world.story.steps) == 2 and not world.story.waiting_steps() and world.waiting == []
    assert (world.requests, len(world.questions)) == (requests, questions) # The same step comes back


def test_a_save_from_after_everything(world: World):
    world.with_waiting()
    world.day(14)
    world.day(16)
    world.load_save(15)
    assert world.waiting == [] and of_step(world, 1)[0].how_it_ended == NOT_COME


def test_the_button_and_then_a_save_from_before(world: World):
    world.with_waiting()
    world.day(12)
    world.go_on_without_me()
    world.load_save(11)
    assert world.waiting == [ANNA] and len(world.story.waiting_steps()) == 1


def test_the_button_after_an_older_save(world: World):
    """The step that was written without the player has not happened again yet. The story goes on today instead"""
    world.with_waiting()
    world.day(14)
    world.load_save(12)
    job = world.go_on_without_me()
    assert not job.has_failed and [step.day for step in world.story.steps] == [10, 12] and IN_VAIN in world.writer.prompts[-1] and world.waiting == []


def test_a_step_that_has_not_happened_again_is_written_again(world: World):
    """It still only happens if the player doesn't come"""
    world.with_waiting()
    world.day(14)
    world.load_save(12)
    world.press(world.stories.write_step_again(WORLD_ID, 1, 2))
    assert world.waiting == [ANNA] and world.story.steps[1].day == 14 and IN_VAIN in world.writer.prompts[-1]
    world.day(14)
    assert world.waiting == [] and of_step(world, 1)[0].how_it_ended == NOT_COME


@pytest.mark.parametrize("button", ["next step", "to the end"])
def test_a_button_before_the_day_of_the_waiting_has_come_again(world: World, button):
    """The story goes on differently, so nobody waits on that day"""
    world.with_waiting(steps=2) # From Day 12 on
    world.load_save(11)
    world.press(world.stories.write_next_step(WORLD_ID, 1) if button == "next step" else world.stories.write_to_the_end(WORLD_ID, 1))
    world.day(12)
    world.day(13)
    assert world.waiting == [] and not world.story.steps[1].waitings and "did not show up" not in "".join(world.writer.prompts)


def test_the_same_save_again(world: World):
    """World Stories only counts days"""
    world.with_waiting()
    world.talk(ANNA, at=MARE)
    world.load_save(11)
    assert world.waiting == []


# --- Rewind, write again, delete ---

def test_rewind_and_delete(world: World):
    world.with_waiting(steps=2)
    world.stories.rewind(WORLD_ID, 1, 1)
    assert world.waiting == [] and world.shown == []
    world.day(13)
    assert len(world.questions) == 3 # Asked anew
    world.stories.delete_story(WORLD_ID, 1)
    assert world.stories.news(WORLD_ID) == GameNews()


def test_rewind_to_the_step_after_which_somebody_waited_in_vain(world: World):
    """What has happened stays: they have waited, and the next step is written without asking"""
    world.with_waiting()
    world.day(14)
    world.stories.rewind(WORLD_ID, 1, 1)
    asked = len(world.questions)
    world.day(16)
    assert len(world.story.steps) == 2 and len(world.questions) == asked and IN_VAIN in world.writer.prompts[-1]


def test_write_this_step_again(world: World):
    """Nobody waits because of the old step any more"""
    world.with_waiting(steps=2)
    world.press(world.stories.write_step_again(WORLD_ID, 1, 2))
    assert world.waiting == [] and world.shown == [] and "did not show up" not in world.writer.prompts[-1]


def test_write_the_step_again_that_was_written_without_the_player(world: World):
    world.with_waiting()
    world.day(14)
    world.press(world.stories.write_step_again(WORLD_ID, 1, 2))
    assert since_last_step(world.writer.prompts[-1]) == ([], {ANNA: f"[Day 14]\n- {IN_VAIN}"})


# --- After the last step ---

def test_it_asks_once_more_after_the_last_step(world: World):
    is_ended(world)
    assert len(world.questions) == 4 and "The story has already ended." in world.questions[3] and "Today is Day 13." in world.questions[3]
    assert "Step 4, Day 13" in world.questions[3] and "The story is still ongoing" not in world.questions[3]
    world.day(14)
    world.day(20)
    assert len(world.questions) == 4 and world.waiting == []


def test_somebody_waits_after_the_last_step(world: World):
    is_ended(world, ANNA)
    assert world.shown == [f"{ANNA} is waiting for you {AT_THE_MARE}."]
    world.day(15)
    assert world.waiting == [ANNA]
    assert "is waiting here" in world.talk(ANNA, at=MARE)[0]
    assert world.waiting == [] and len(world.story.steps) == 4
    world.day(30)
    assert len(world.questions) == 4 and "did not show up" not in world.memories(ANNA)


@pytest.mark.parametrize("how", ["days", "button"])
def test_nobody_comes_after_the_last_step(world: World, how):
    """Everybody who waited remembers it, and nothing more is written"""
    is_ended(world, ANNA, BJORN)
    requests = world.requests
    if how == "days":
        world.day(16)
    else:
        assert "no longer wait for you" in world.go_on_without_me().message
    assert world.waiting == [] and world.shown == [] and world.requests == requests and len(world.story.steps) == 4
    for name in (ANNA, BJORN):
        assert f"{name} waited for {PLAYER} {AT_THE_MARE}, but {PLAYER} did not show up." in world.memories(name) and world.steps_in_memory(name)[-1] == 5
    assert "did not show up" not in world.memories(CARLA)
    world.day(17)
    assert world.memories(ANNA).count("did not show up") == 1


def test_a_save_from_before_nobody_came(world: World):
    """The memory of it disappears with the day, and comes back only if it happens again"""
    is_ended(world, ANNA)
    world.day(16)
    assert "did not show up" in world.memories(ANNA)
    world.load_save(14)
    assert world.waiting == [ANNA] and "did not show up" not in world.memories(ANNA)
    world.talk(ANNA, at=MARE)
    world.day(16)
    world.day(18)
    assert "did not show up" not in world.memories(ANNA) and world.waiting == []


def test_nobody_comes_a_second_time_after_an_older_save(world: World):
    is_ended(world, ANNA)
    world.day(16)
    world.load_save(14)
    world.day(17)
    assert world.memories(ANNA).count("did not show up") == 1 and world.waiting == []


def test_a_save_from_before_the_last_step(world: World):
    is_ended(world, ANNA)
    asked = len(world.questions)
    world.load_save(12)
    assert world.waiting == []
    world.day(13)
    assert world.waiting == [ANNA] and len(world.questions) == asked


def test_a_save_from_after_the_last_step_but_before_the_waiting(world: World):
    """The question failed at first, so they only began to wait two days later"""
    world.with_story(3)
    world.writer.status = "ends"
    world.judge.waiting.answer_next(None, ConnectionError("no service"))
    world.day(13)
    assert world.story.is_over() and world.waiting == [] and "does not know yet who waits for you" in world.message
    world.time += 100_000
    waits_next(world, ANNA)
    world.day(15)
    assert world.waiting == [ANNA]
    asked = len(world.questions)
    world.load_save(14)
    assert world.waiting == []
    world.day(15)
    assert world.waiting == [ANNA] and len(world.questions) == asked


def test_wants_to_talk_and_waits_and_the_talk_is_somewhere_else_first(world: World):
    """She invites the player to the party, and then waits for them there"""
    is_ended(world, ANNA, wants={ANNA: "She wants to invite Dova"})
    assert world.wanting == [ANNA] and world.shown == [f"{ANNA} wants to talk to you.", f"{ANNA} is waiting for you {AT_THE_MARE}."]
    told = world.talk(ANNA)
    assert told[0] == f"{ANNA} wants to talk to {PLAYER}. Reason: She wants to invite Dova" and told[1] == f"{ANNA} is waiting for {PLAYER} {AT_THE_MARE}. Reason: {WHY}" and len(told) == 3
    assert world.wanting == [] and world.waiting == [ANNA]
    assert "is waiting here" in world.talk(ANNA, at=MARE)[0] and world.waiting == []


def test_wants_to_talk_and_waits_and_the_talk_is_there_first(world: World):
    is_ended(world, ANNA, wants={ANNA: "She wants to invite Dova"})
    assert len(world.talk(ANNA, at=MARE)) == 3
    assert world.wanting == [] and world.waiting == []


def test_nobody_invites_the_player_to_something_that_is_over(world: World):
    is_ended(world, ANNA, wants={ANNA: "a", BJORN: "b"})
    world.day(16)
    assert world.wanting == [BJORN] and world.waiting == []


def test_only_wants_to_talk_after_the_last_step(world: World):
    is_ended(world, wants={BJORN: "b"})
    assert world.wanting == [BJORN] and world.waiting == []


def test_one_of_two_dies_after_the_last_step(world: World):
    is_ended(world, ANNA, BJORN)
    world.is_like(BJORN, dead=True)
    world.day(14)
    assert world.waiting == [ANNA]
    world.is_like(ANNA, dead=True)
    world.day(15)
    assert world.waiting == [] and "did not show up" not in world.memories(ANNA)


def test_the_last_step_is_written_again(world: World):
    is_ended(world, ANNA)
    world.writer.status = "ends"
    waits_next(world, BJORN)
    world.press(world.stories.write_step_again(WORLD_ID, 1, 4))
    assert world.waiting == [BJORN] and len(world.questions) == 5 # Also with a button, as there is no other day on which Mantella could ask


def test_the_last_step_is_written_again_after_nobody_came(world: World):
    is_ended(world, ANNA)
    world.day(16)
    world.writer.status = "ends"
    world.press(world.stories.write_step_again(WORLD_ID, 1, 4))
    assert "did not show up" not in world.memories(ANNA) and world.waiting == []


def test_a_button_writes_the_last_step_and_the_question_fails(world: World):
    world.with_story(3)
    world.writer.status = "ends"
    world.judge.waiting.answer_next(ConnectionError("no service"))
    job = world.step()
    assert not job.has_failed and world.story.is_over()
    world.time += 100_000
    waits_next(world, ANNA)
    world.day(13)
    assert world.waiting == [ANNA]


def test_whoever_waits_is_in_no_new_story(world: World):
    is_ended(world, ANNA)
    assert world.start(ANNA).has_failed
    assert not world.start(BJORN).has_failed # Bjorn doesn't wait
    assert ANNA not in [person.name for person in world.all[1].people()]
    world.talk(ANNA, at=MARE)
    assert not world.start(ANNA).has_failed


def test_the_question_comes_late_and_somebody_is_in_another_story_by_then(world: World):
    world.with_story(3)
    world.writer.status = "ends"
    world.judge.waiting.answer_next(ConnectionError("no service"))
    world.step()
    world.writer.status = "goes on"
    assert world.story.has_question_after_last_step() and not world.start(ANNA).has_failed
    world.time += 100_000
    asked = len(world.questions)
    world.day(13)
    first, second = ([person.name for person in story.people()] for story in world.all)
    questions = [names_in(question, "## People in the Story") for question in world.questions[asked:] if "The story has already ended." in question]
    assert questions == [[name for name in first if name not in second]] and ANNA not in questions[0] and questions[0]


def test_deleting_a_story_that_is_over_while_somebody_waits(world: World):
    is_ended(world, ANNA)
    world.day(16)
    world.stories.delete_story(WORLD_ID, 1)
    assert "did not show up" not in world.memories(ANNA) and world.stories.news(WORLD_ID) == GameNews()


# --- Prompts the player has changed ---

def test_a_prompt_of_the_player(world: World):
    world.config.world_stories_waiting_prompt = "My own question about {player_name}.\n{if story_is_over}\nIt is over.\n{else}\nIt goes on.\n{end if}\n{story}\n{people}"
    world.with_waiting()
    assert "My own question about Dova.\nIt goes on." in world.questions[0] and world.waiting == [ANNA]


def test_the_texts_of_people_are_not_filled_in_again(world: World):
    world.game.set(ANNA, "bio", "Anna likes {places} and {if story_is_over}.")
    world.with_story()
    world.day(11)
    assert "Anna likes {places} and {if story_is_over}." in world.questions[0]


# --- Meetings with MeetAt ---

def meeting(world: World, name: str = ANNA, was_missed: bool = False, place: str = "Dragonsreach") -> Meeting:
    return Meeting(world.in_game(name), place, "a reason", was_missed)


def test_a_story_does_not_go_on_before_a_meeting(world: World):
    world.with_story()
    world.hear(meeting(world))
    world.day(11)
    world.day(12)
    assert world.questions == [] and len(world.story.steps) == 1 and world.waiting == [] # The game takes care of it
    world.hear() # They have met, or it was called off
    assert world.story.next_step_day == 13
    world.day(13)
    assert len(world.questions) == 1 and len(world.story.steps) == 2 and "did not show up" not in world.writer.prompts[1]


def test_a_meeting_with_somebody_who_is_in_no_story(world: World):
    world.with_story()
    world.hear(meeting(world, DAGNY))
    world.day(11)
    assert len(world.story.steps) == 2


def test_a_meeting_the_player_has_missed(world: World):
    world.with_story()
    world.hear(meeting(world))
    world.day(11)
    world.hear(meeting(world, was_missed=True))
    world.hear(meeting(world, was_missed=True))
    [waits] = of_step(world)
    assert waits.is_meeting and waits.how_it_ended == NOT_COME and world.waiting == []
    world.day(12)
    assert len(world.story.steps) == 2 and world.questions == [] and f"{ANNA} waited for {PLAYER} at Dragonsreach, but {PLAYER} did not show up." in world.writer.prompts[1]
    world.day(13)
    assert world.writer.prompts[2].count("did not show up") == 2 # In what has happened, and in her memories


def test_the_story_goes_on_right_after_a_missed_meeting(world: World):
    """The day has already been checked, as the meeting was still to come"""
    world.with_story()
    world.hear(meeting(world))
    world.day(11)
    world.hear(meeting(world, was_missed=True))
    world.work()
    assert [step.day for step in world.story.steps] == [10, 11] and world.questions == []


def test_a_missed_meeting_in_a_loaded_save_sends_no_request(world: World):
    """The game names it again after the save has loaded. The story goes on with the next day"""
    world.with_story(2)
    world.day(12)
    requests = world.requests
    world.load_save(12)
    world.stories.request_for_news(WORLD_ID, NewsRequest(meetings=(meeting(world, was_missed=True),)))
    world.work()
    assert world.requests == requests


def test_a_missed_meeting_is_heard_of_after_mantella_was_closed(world: World):
    world.with_story()
    world.start_again()
    world.hear(meeting(world, was_missed=True))
    assert len(of_step(world)) == 1
    world.start_again()
    world.hear(meeting(world, was_missed=True))
    assert len(of_step(world)) == 1


def test_an_older_save_with_a_meeting(world: World):
    """The game says what there is in this save"""
    world.with_story(2)
    world.hear(meeting(world))
    world.day(12)
    world.hear(meeting(world, was_missed=True))
    world.load_save(11)
    assert not any(waits.is_open or waits.was_missed for waits in of_step(world))
    world.hear(meeting(world))
    world.day(12)
    assert len(world.story.steps) == 2
    world.hear()
    world.day(13)
    assert len(world.story.steps) == 3 and "did not show up" not in world.writer.prompts[-1]


def test_a_meeting_after_which_somebody_waits(world: World):
    world.with_waiting()
    world.hear(meeting(world, BJORN))
    assert world.waiting == [ANNA]
    world.hear(meeting(world, BJORN, was_missed=True))
    assert world.waiting == [ANNA] and [waits.was_missed for waits in of_step(world)] == [False, True] # Bjorn remembers it, and Anna still waits
    assert f"{BJORN} waited for {PLAYER} at Dragonsreach, but {PLAYER} did not show up." in world.memories(BJORN)


def test_a_meeting_takes_the_place_of_the_waiting(world: World):
    """Anna waits at the inn, and then agrees on a meeting somewhere else, also after the three days"""
    world.with_waiting()
    world.hear(meeting(world))
    assert world.waiting == [] and world.shown == [] and of_step(world)[0].how_it_ended == MEETING_INSTEAD
    assert world.short_talk(ANNA, at=MARE) == []
    for day in (12, 14, 16):
        world.day(day)
        assert len(world.story.steps) == 1 and len(world.questions) == 1
    world.hear() # They have met
    world.day(world.story.next_step_day)
    assert len(world.story.steps) == 2 and len(world.questions) == 2 and "did not show up" not in world.writer.prompts[1]


def test_a_meeting_instead_of_the_waiting_is_missed(world: World):
    """It counts once, with the new place"""
    world.with_waiting()
    world.hear(meeting(world))
    world.day(12)
    world.hear(meeting(world, was_missed=True))
    world.day(13)
    assert len(world.story.steps) == 2 and len(world.questions) == 1 and IN_VAIN not in world.writer.prompts[1]
    assert world.writer.prompts[1].count("did not show up") == world.writer.prompts[1].count(f"{ANNA} waited for {PLAYER} at Dragonsreach, but") == 1


def test_one_of_two_who_wait_agrees_on_a_meeting(world: World):
    """As with a talk, one of them is enough for all"""
    world.with_waiting(ANNA, BJORN)
    world.hear(meeting(world, BJORN))
    assert world.waiting == [] and of_step(world)[0].how_it_ended == MEETING_INSTEAD


def test_the_new_meeting_is_heard_of_after_the_talk(world: World):
    world.with_waiting()
    world.talk(ANNA, at=MARE)
    world.hear(meeting(world))
    world.day(13)
    assert len(world.story.steps) == 1 and of_step(world)[0].how_it_ended == TALKED
    world.hear()
    world.day(world.story.next_step_day)
    assert len(world.story.steps) == 2 and "did not show up" not in world.writer.prompts[1]


def test_a_meeting_takes_the_place_of_the_waiting_after_the_last_step(world: World):
    is_ended(world, ANNA)
    world.hear(meeting(world))
    world.day(17)
    [waits] = of_step(world)
    assert world.waiting == [] and waits.how_it_ended == MEETING_INSTEAD and waits.end.memories == []


def test_the_question_after_the_last_step_comes_after_a_meeting(world: World):
    world.with_story(3)
    world.hear(meeting(world))
    world.writer.status = "ends"
    waits_next(world, ANNA)
    world.press(world.stories.write_next_step(WORLD_ID, 1))
    world.day(14)
    assert world.story.is_over() and world.waiting == [] and world.story.has_question_after_last_step()
    world.hear()
    world.day(15)
    assert world.waiting == [ANNA]


def test_a_save_from_before_the_new_meeting(world: World):
    world.with_waiting()
    world.day(12)
    world.hear(meeting(world))
    world.load_save(11)
    world.hear() # There is no meeting in this save
    assert world.waiting == [ANNA] and world.shown == [f"{ANNA} is waiting for you {AT_THE_MARE}."]


def test_a_save_from_after_the_new_meeting(world: World):
    world.with_waiting()
    world.hear(meeting(world))
    world.day(13)
    world.load_save(12)
    world.hear(meeting(world))
    world.day(13)
    assert world.waiting == [] and len(world.story.steps) == 1


def test_the_same_meetings_change_nothing(world: World):
    world.with_story()
    world.hear(meeting(world))
    version = world.story.version
    world.hear(meeting(world))
    assert world.story.version == version


def test_the_constants_say_what_is_missed():
    assert set(MISSED) == {NOT_COME, SKIPPED} and HOLD_IDS["whiterun_hold"] == "016772" and PLACES
