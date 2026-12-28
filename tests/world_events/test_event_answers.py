"""What the two language models of World Events are asked, and what happens to answers that are good, half good, or useless"""
import json
import re

import pytest

from src.world_stories.story import DriveText
from tests.world_events.event_world import ANNA, BJORN, KARI, LEIF, WHITERUN_NAMES, WORLD_ID, EventWorld, names_in, names_of, section
from tests.world_stories.test_story_answers import edit, set_all

AFFECTED = "Everybody who is seriously affected by the event takes part in it. Nobody outside the event is left with a reason to react to it later."
REJECTED = "## Your Last Answer Was Rejected"
VARIABLES = "player_name|main_person|main_person_bio|drives|people|language|unavailable_people|most_people|task|versions"


# --- The requests ---

def test_the_request_for_an_event(world: EventWorld):
    world.config.world_events_people = 2
    world.day(10)
    prompt, main = world.writer.prompts[0], world.event.main.name
    assert f"The main person of each event is {main}." in prompt and names_in(prompt, "## The Main Person") == [main]
    others = names_in(prompt, "## Other People that might get involved")
    assert len(others) == 2 and main not in others and "are up to 2 people" in prompt
    assert len(re.findall(r"^- .+?: .+", section(prompt, "## Possible Drives"), re.MULTILINE)) == 3
    assert f"This is the bio of {main}." in prompt and "Dova should not be involved" in prompt
    assert '{"events": [\n {"drive": "' in prompt and prompt.count("## Answer Format") == 1 # With its line breaks
    assert not re.search(r"\{(" + VARIABLES + r")\}", prompt)


def test_the_request_for_the_judge(world: EventWorld):
    event = world.with_event()
    prompt = world.judge.prompts[0]
    assert f"different versions of an event about {ANNA}, which begins and ends today." in prompt
    assert set(re.findall(r"^### Version (\d)$", prompt, re.MULTILINE)) == {"1", "2", "3"}
    assert all(f"This is the bio of {name}." in prompt for name in names_of(event))
    assert len(re.findall(r"^what_happens: happens 1[abc]$", prompt, re.MULTILINE)) == 3
    assert '{"pros_and_cons": [' in prompt and not re.search(r"\{(" + VARIABLES + r")\}", prompt)


def test_both_requests_say_that_everybody_who_is_affected_takes_part(world: EventWorld):
    world.with_event()
    assert AFFECTED in world.writer.prompts[0] and AFFECTED in world.judge.prompts[0]


def test_nothing_about_stories_or_steps_is_in_the_requests(world: EventWorld):
    world.with_event()
    for prompt in world.writer.prompts + world.judge.prompts:
        assert not re.search(r"\bfirst step\b|\bnext step\b|goes on\b|\bplot twist\b|story so far", prompt, re.IGNORECASE)


def test_everybody_who_is_not_free_is_named_in_the_request(world: EventWorld):
    first = world.with_event()
    free = sorted(WHITERUN_NAMES - names_of(first))
    world.is_like(free[0], dead=True)
    world.world_events.on_answers(WORLD_ID, 10, [world.answer(world.person(free[0]))])
    world.start(free[1])
    line = re.search(r"These people cannot take part: (.+)\.$", world.writer.prompts[-1], re.MULTILINE).group(1)
    assert names_of(first) | {free[0]} <= set(line.split(", "))


def test_the_mark_is_in_no_request(world: EventWorld):
    world.with_events((10, ANNA), (11, ANNA), (12, ANNA))
    assert world.events_in_memory(ANNA) == [1, 2, 3]
    prompts = world.writer.prompts + world.judge.prompts
    assert not any("[Event " in prompt or "ts=" in prompt for prompt in prompts)
    assert f"{ANNA} remembers 1." in prompts[2] and "[Day 10]" in prompts[2]


def test_the_answer_format_is_part_of_every_request_whatever_the_prompt_is(world: EventWorld):
    world.config.world_events_creation_prompt = "The main person of each event is {main_person}.\n\n## Possible Drives\n{drives}\n\n## Other People that might get involved\n{people}"
    world.config.world_events_judge_prompt = "Pick one: {task}\n\n{versions}\n\n{people}"
    world.with_event()
    assert '{"events": [' in world.writer.prompts[0] and '{"pros_and_cons": [' in world.judge.prompts[0]


def test_a_variable_in_a_bio_is_left_alone(world: EventWorld):
    world.game.set(ANNA, "bio", "Anna likes {people} and {drives}. She is an adult.")
    world.with_event()
    assert "Anna likes {people} and {drives}." in world.writer.prompts[0]


def test_a_section_the_player_excluded_from_bios_is_in_no_request(world: EventWorld):
    world.game.set(ANNA, "bio", "Anna is an adult.\n## Work\nAnna works.\n## Secrets\nAnna hides something.")
    world.config.enable_bio_section_filter = True
    world.config.bio_sections_to_exclude_list = ["secrets"]
    world.with_event()
    for prompt in world.writer.prompts + world.judge.prompts:
        assert "Anna works." in prompt and "Anna hides something." not in prompt


def test_a_quest_update_is_known_only_to_people_with_its_tag(world: EventWorld):
    world.game.set(ANNA, "tags", "whiterun,bannered_mare,some_quest")
    world.game.events_by_tag["some_quest"] = "The quest is over."
    world.quest("some_quest", 1)
    world.with_event()
    for prompt in (world.writer.prompts[-1], world.judge.prompts[-1]):
        assert prompt.count("The quest is over.") == 1
        assert "The quest is over." in prompt.split(f"### {ANNA}", 1)[1].split("\n### ", 1)[0]


def test_the_judge_sees_the_versions_in_random_order_and_its_number_leads_back(world: EventWorld):
    world.only_buttons()
    orders = set()
    for day in range(10, 20):
        world.day(day)
        world.start(ANNA)
        shown = re.findall(r"^what_happens: (happens \d+[abc])$", world.judge.prompts[-1], re.MULTILINE)
        orders.add(tuple(text[-1] for text in shown))
        assert world.all[-1].what_happens == shown[0]
    assert len(orders) > 1


@pytest.mark.parametrize("best", [1, 2, 3])
def test_only_the_picked_version_is_saved(world: EventWorld, best):
    world.judge.best = best
    event = world.with_event()
    shown = re.findall(r"^what_happens: (happens \d+[abc])$", world.judge.prompts[-1], re.MULTILINE)
    letter = shown[best - 1][-1]
    assert event.what_happens == f"happens 1{letter}" and event.title == f"Event 1{letter}" and event.goal == f"goal 1{letter}" and event.reason == f"reason 1{letter}"
    assert event.just_happened == f"just happened 1{letter}" and event.loses_if_fails == f"loses 1{letter}" and event.obstacle == f"obstacle 1{letter}"
    assert event.why_no_easy_way_out == f"no way out 1{letter}" and all(other.wants == f"wants 1{letter}" and other.part_in_story == f"part 1{letter}" for other in event.others)
    assert f"- {event.drive.name}: {event.drive.sentence}" in world.writer.prompts[0]


# --- Answers of the writer ---

@pytest.mark.parametrize("field", ["just_happened", "goal", "reason", "loses_if_fails", "obstacle", "why_no_easy_way_out", "what_happens", "story_status", "title", "drive"])
def test_an_event_with_an_empty_field_is_left_out(world: EventWorld, field):
    world.writer.answer_next(edit("events", lambda e: e.update({field: " "}), lambda e: e.pop(field), None))
    assert world.with_event().title == "Event 1c" and len(world.writer.prompts) == 1


@pytest.mark.parametrize("status", ["Goal reached", "goal_reached", "GOAL REACHED."])
def test_ways_to_write_the_status(world: EventWorld, status):
    world.writer.answer_next(set_all("events", story_status=status))
    assert world.with_event().status == "goal reached" and len(world.writer.prompts) == 1


def test_an_event_can_fail(world: EventWorld):
    world.writer.status = "goal not reached"
    assert world.with_event().status == "goal not reached"


@pytest.mark.parametrize("change,reason", [
    (set_all("events", story_status="goes on"), "the event ends today, so story_status must be goal reached or goal not reached."),
    (set_all("events", story_status="to be continued"), "the event ends today, so story_status must be goal reached or goal not reached."),
    (set_all("events", what_happens=None), "the field what_happens is empty."),
    (set_all("events", others=[]), f"nobody besides {ANNA} takes part"),
    (set_all("events", others=[{"name": ANNA, "wants": "a", "part_in_story": "b"}]), f"nobody besides {ANNA} takes part"),
    (set_all("events", others=[{"name": "Ulf the Invented", "wants": "a", "part_in_story": "b"}]), "Ulf the Invented takes part, but nobody with this name exists in the game."),
    (set_all("events", drive="Hunger for Cheese"), "drive"),
    (lambda data: data.update(events=[]), 'must have a list called "events"'),
    (lambda data: {"stories": data["events"]}, 'must have a list called "events"'),
    (lambda data: data.update(events=["a", "b"]), "does not have the fields"),
    (lambda data: [1, 2], "The answer could not be read."),
    (lambda data: "I am sorry, I can't do that.", "The answer could not be read."),
    (lambda data: '{"events": [{"drive": "cut', "The answer could not be read."),
])
def test_a_useless_answer_is_asked_for_once_more_with_the_reason(world: EventWorld, change, reason):
    world.writer.answer_next(change)
    world.with_event()
    assert len(world.writer.prompts) == 2
    assert reason in world.writer.prompts[-1].split(REJECTED)[1]


def test_there_is_never_a_third_time(world: EventWorld):
    world.writer.change = lambda data: "nonsense"
    world.day(10)
    assert len(world.writer.prompts) == 2 and not world.judge.prompts and not world.all and "could not be used" in world.message
    world.writer.change = None
    world.judge.change = lambda data: {}
    world.day(11)
    assert len(world.judge.prompts) == 2 and not world.all and not world.all_memories()


def test_an_answer_with_text_around_it_and_a_comma_too_much(world: EventWorld):
    world.writer.answer_next(lambda data: "Here it is:\n```json\n" + json.dumps(data)[:-2] + ",\n]}\n```\nHave fun!")
    world.with_event()
    assert len(world.writer.prompts) == 1


def test_the_judge_gets_only_the_versions_that_passed(world: EventWorld):
    world.writer.answer_next(edit("events", lambda e: e.update(story_status="goes on"), None, lambda e: e.update(others=[])))
    event = world.with_event()
    assert "### Version 1" in world.judge.prompts[-1] and "### Version 2" not in world.judge.prompts[-1]
    assert event.title == "Event 1b" and len(world.writer.prompts) == 1 # One good version is enough


def test_three_events_have_three_drives(world: EventWorld):
    world.writer.answer_next(lambda data: [event.update(drive=data["events"][0]["drive"]) for event in data["events"]] and None)
    world.with_event()
    assert "### Version 2" not in world.judge.prompts[-1]


def test_somebody_who_was_not_suggested_can_be_in_an_event(world: EventWorld):
    world.writer.answer_next(set_all("events", others=[{"name": "kari hook", "wants": "a", "part_in_story": "b"}]))
    event = world.with_event()
    assert names_of(event) == {ANNA, KARI} and world.events_in_memory(KARI) == [1]
    assert "This is the bio of Kari Hook." not in world.writer.prompts[-1] and "This is the bio of Kari Hook." in world.judge.prompts[-1]


@pytest.mark.parametrize("state,reason", [({"dead": True}, "they are dead"), ({"child": True}, "they are a child"), ({"exists": False}, "nobody with this name exists"),
                                          ({"follower": True}, "they are traveling with the player")])
def test_a_version_with_somebody_who_cannot_take_part_is_left_out(world: EventWorld, state, reason):
    world.only_buttons()
    world.day(10)
    world.is_like(KARI, **state)
    world.world_events.on_answers(WORLD_ID, 10, [world.answer(world.person(KARI))])
    world.writer.answer_next(set_all("events", others=[{"name": KARI, "wants": "a", "part_in_story": "b"}]))
    world.start(ANNA)
    assert f"Kari Hook takes part, but {reason}" in world.writer.prompts[-1] and KARI not in names_of(world.event)


@pytest.mark.parametrize("day,is_refused", [(10, True), (11, False)])
def test_somebody_from_another_event_only_counts_on_the_same_day(world: EventWorld, day, is_refused):
    world.with_event(KARI)
    world.writer.answer_next(set_all("events", others=[{"name": KARI, "wants": "a", "part_in_story": "b"}]))
    event = world.with_event(ANNA, day)
    assert (KARI in names_of(event)) != is_refused
    assert ("they are part of another event on the same day" in world.writer.prompts[-1]) == is_refused


# --- Answers of the judge ---

def test_fixed_fields_replace_only_themselves(world: EventWorld):
    world.judge.answer_next(lambda data: data.update(fixed_version={"what_happens": "This is fixed.", "others": [{"name": entry["name"], "wants": "a better wish"} for entry in data["memories"][1:]]},
                                                     problems=["It made no sense."]))
    event = world.with_event()
    assert event.what_happens == "This is fixed." and event.goal.startswith("goal 1")
    assert all(other.wants == "a better wish" and other.part_in_story.startswith("part 1") for other in event.others)


@pytest.mark.parametrize("before,after", [("goal reached", "goal not reached"), ("goal not reached", "goal reached")])
def test_the_judge_can_change_one_ending_into_the_other(world: EventWorld, before, after):
    world.writer.status = before
    world.judge.answer_next(lambda data: data.update(fixed_version={"story_status": after}))
    assert world.with_event().status == after and len(world.judge.prompts) == 1


@pytest.mark.parametrize("fix,reason", [
    ({"story_status": "goes on"}, "story_status can only change"),
    ({"others": [{"name": KARI}]}, "must stay the same people"),
    ({"drive": "Something Else"}, "The drive must stay the same"),
    ({"mood": "sad"}, "The field mood in fixed_version does not exist"),
    ({"what_happens": ""}, "does not pass the checks"),
    ("all new", "must be an object"),
])
def test_a_fix_that_changes_too_much_is_rejected(world: EventWorld, fix, reason):
    world.judge.answer_next(lambda data: data.update(fixed_version=fix))
    event = world.with_event()
    assert reason in world.judge.prompts[-1].split(REJECTED)[1]
    assert event.what_happens.startswith("happens 1") and event.status == "goal reached"


@pytest.mark.parametrize("field", ["why_best", "best", "problems", "fixed_version", "memories"])
def test_an_answer_of_the_judge_with_a_missing_field_is_rejected(world: EventWorld, field):
    world.judge.answer_next(lambda data: {name: value for name, value in data.items() if name != field})
    world.with_event()
    assert f"The field {field} is missing." in world.judge.prompts[-1]


@pytest.mark.parametrize("position", [0, 1, 2])
def test_everybody_in_an_event_needs_a_memory(world: EventWorld, position):
    """An event is over at once, so nobody can get theirs later"""
    missing = []
    world.judge.answer_next(lambda data: missing.append(data["memories"].pop(position)["name"]))
    event = world.with_event()
    assert f"The field memories has no text for {missing[0]}" in world.judge.prompts[-1]
    assert {entry.person.name for entry in event.memories} == names_of(event) and all(world.events_in_memory(name) == [1] for name in names_of(event))


def test_a_judge_that_forgets_somebody_twice_leads_to_no_event(world: EventWorld):
    world.judge.change = lambda data: data["memories"].pop() and None
    world.day(10)
    assert not world.all and not world.all_memories() and "no event about" in world.message


def test_entries_for_strangers_and_double_entries_are_ignored(world: EventWorld):
    world.judge.answer_next(lambda data: data["memories"].extend([{"name": LEIF, "text": "I saw it."}, {"name": ANNA, "text": "Twice."}, {"text": "Whose?"}, "text"]))
    world.with_event()
    assert not world.memories(LEIF) and "Twice." not in world.memories(ANNA) and len(world.judge.prompts) == 1


def test_a_shortened_name_in_the_memories(world: EventWorld):
    world.judge.answer_next(lambda data: data["memories"][0].update(name="Anna"))
    world.with_event()
    assert world.events_in_memory(ANNA) == [1] and len(world.judge.prompts) == 1


def test_a_memory_with_empty_lines_stays_one_entry(world: EventWorld):
    world.judge.answer_next(lambda data: data["memories"][0].update(text="- First.\n\n[Day 99]\n\nts=5\nSecond."))
    world.with_event()
    world.delete()
    assert world.memories(ANNA) == ""


# --- Requests that are too long ---

def test_a_request_that_is_too_long_loses_suggested_people_only(world: EventWorld):
    for name in world.game.character_df["name"]:
        world.game.set(name, "bio", f"{name} is an adult. " + "word " * 300)
    world.with_event()
    prompt = world.writer.prompts[-1]
    assert len(names_in(prompt, "## Other People that might get involved")) == 2 # Everybody else with this tag
    world.writer.token_limit = world.writer.get_count_tokens(prompt) - 100
    world.with_event(ANNA, 11)
    prompt = world.writer.prompts[-1]
    assert len(names_in(prompt, "## Other People that might get involved")) == 1 and names_in(prompt, "## The Main Person") == [ANNA]


@pytest.mark.parametrize("model", ["writer", "judge"])
def test_a_request_that_never_fits_is_not_sent(world: EventWorld, model):
    getattr(world, model).token_limit = 10
    world.day(10)
    assert not getattr(world, model).prompts and "too long" in world.message and not world.all


# --- An answer that comes too late ---

def test_an_event_that_was_deleted_while_it_was_written_again(world: EventWorld):
    world.with_event()

    def delete():
        world.writer.while_asking = None
        world.delete()
    world.writer.while_asking = delete
    job = world.again()
    assert job.has_failed and not world.all and not world.all_memories()
    assert len(world.judge.prompts) == 1 # The judge isn't asked any more


def test_an_event_that_was_changed_by_hand_while_it_was_written_again(world: EventWorld):
    world.with_event()

    def change():
        world.judge.while_asking = None
        world.editor.change_title(WORLD_ID, 1, "My Title")
    world.judge.while_asking = change
    assert world.again().has_failed
    assert world.event.title == "My Title" and "remembers 1." in world.memories(ANNA)


def test_somebody_who_was_added_to_another_event_meanwhile(world: EventWorld):
    """The check of the answer is one thing, but the event is only saved if it still holds"""
    world.with_event(KARI)

    def add_bjorn():
        world.judge.while_asking = None
        world.editor.add_person(WORLD_ID, 1, BJORN, "Bjorn was there.")
    world.judge.while_asking = add_bjorn
    world.writer.answer_next(set_all("events", others=[{"name": BJORN, "wants": "a", "part_in_story": "b"}]))
    job = world.start(ANNA)
    assert job.has_failed and f"{BJORN} has become part of another event on the same day" in job.message
    assert world.numbers == [1] and world.events_in_memory(ANNA) == []


# --- The drives ---

def test_the_drives_of_the_last_three_events_are_not_drawn(world: EventWorld):
    world.config.world_events_additional = 0
    for day in range(10, 40):
        world.day(day)
    events = world.all
    assert len(events) == 30
    for position, event in enumerate(events):
        assert not {drive.id for drive in event.drives_drawn} & {earlier.drive.id for earlier in events[max(0, position - 3):position]}


def test_an_event_keeps_its_drive_if_the_list_changes(world: EventWorld):
    event = world.with_event()
    world.drives().change(event.drive.id, name="Other", sentence="Something else.")
    assert world.event.drive == event.drive == DriveText(event.drive.id, event.drive.name, event.drive.sentence)
