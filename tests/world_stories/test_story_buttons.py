"""The buttons in the list of stories, and Start a Story"""
import logging

import pytest

from src.world_stories.editable_list import ChangeRefused
from src.world_stories.story import PersonRef
from src.world_stories.story_teller import log as teller_log
from tests.world_stories.story_world import RIFTEN, WHITERUN, WORLD_ID, World, names_in

ANNA = "Anna Longhair"


# --- Start a Story ---

def test_a_double_click_starts_one_story(world: World):
    world.config.world_stories_at_once = 0
    world.day(10)
    start = world.stories.start_story
    first, again = start(WORLD_ID, world.person(ANNA), idea="An idea"), start(WORLD_ID, world.person(ANNA), idea=" An idea")
    assert not first.is_done and again.has_failed and again.message.startswith("A story that begins with exactly this is being written already")
    other = start(WORLD_ID, world.person("Kari Hook")) # Something else waits for its turn
    world.press(other)
    assert first.is_done and not first.has_failed and not other.has_failed and len(world.all) == 2


def test_start_a_story_in_the_hold_of_the_player(world: World):
    world.config.world_stories_at_once = 0
    world.day(10, "the_rift")
    job = world.start()
    assert not job.has_failed and world.story.title in job.message
    assert world.story.main.name in {name for name, _ in RIFTEN}


def test_start_a_story_about_an_npc_in_another_hold(world: World):
    world.config.world_stories_additional = 0
    world.day(10)
    assert len(world.all) == 1 # The setting is reached already
    job = world.start("Mjoll Rook")
    assert not job.has_failed
    story = world.all[1]
    assert story.main.name == "Mjoll Rook" and story.hold == "the_rift"
    assert {other.person.name for other in story.others} <= {name for name, _ in RIFTEN}


def test_start_a_story_about_somebody_whose_home_is_not_known(world: World):
    world.game.add("Olga Nowhere", tags="merchant")
    world.with_story(name="Olga Nowhere")
    assert world.story.hold == "whiterun_hold"
    assert {other.person.name for other in world.story.others} <= {name for name, _ in WHITERUN}


def test_start_a_story_with_a_tag(world: World):
    world.config.world_stories_at_once = 0
    world.day(10)
    assert not world.start(tag="the_companions").has_failed
    assert {person.name for person in world.story.people()} == {"Freya Stone", "Gunnar Ash"}


def log_of_new_stories(caplog) -> list[str]:
    return [line for record in caplog.records if (line := record.getMessage()).startswith("Inventing a story about")]


def test_the_log_names_the_tag_of_a_new_story(world: World, caplog):
    caplog.set_level(logging.INFO, logger=teller_log.name)
    world.config.world_stories_at_once = 0
    world.day(10)
    world.start(tag="the_companions")
    [line] = log_of_new_stories(caplog)
    assert "Tag: the_companions. Suggested: " in line and "Hold: Whiterun" in line


def test_the_log_names_the_tag_of_a_story_that_begins_by_itself(world: World, caplog):
    """The tag in the log is one that the main person and everybody who is suggested have"""
    caplog.set_level(logging.INFO, logger=teller_log.name)
    world.day(10)
    lines = log_of_new_stories(caplog)
    assert lines
    tags = world.game.character_df.set_index("name")["tags"]
    for line in lines:
        main = line.removeprefix("Inventing a story about ").split(". Hold: ")[0]
        tag, others = line.split("Tag: ")[1].split(". Drives: ")[0].split(". Suggested: ")
        assert all(tag in tags[name].split(",") for name in (main, *others.split(", ")))


def test_the_log_says_that_nobody_shares_a_tag(world: World, caplog):
    caplog.set_level(logging.INFO, logger=teller_log.name)
    world.game.set(ANNA, "tags", "riverwood")
    world.config.world_stories_at_once = 0
    world.day(10)
    world.start(ANNA)
    assert f"Tag: whiterun_hold (the whole hold, as {ANNA} shares no tag for a place or group with anybody). " in log_of_new_stories(caplog)[0]


def test_the_log_of_a_story_that_is_invented_again(world: World, caplog):
    story = world.with_story()
    tag = story.tag
    caplog.set_level(logging.INFO, logger=teller_log.name)
    assert not world.press(world.stories.write_step_again(WORLD_ID, story.number, 1)).has_failed
    [line] = log_of_new_stories(caplog)
    assert "Tag: no new one, the same people as before. " in line
    assert tag and world.story.tag == tag


def test_what_the_language_models_write_is_only_in_the_log_at_full(world: World, caplog):
    """At Short: what was asked for, and that a story began or got a step"""
    caplog.set_level(logging.DEBUG, logger="mantella.world_stories")
    world.writer.answer_next(lambda data: data["stories"][2].update(others=[{"name": "Nobody Known", "wants": "x", "part_in_story": "y"}]))
    world.judge.answer_next(lambda data: data.update(problems=["a problem"]))
    world.with_story(steps=2)
    short = "\n".join(record.getMessage() for record in caplog.records if record.levelno >= logging.INFO)
    full = "\n".join(record.getMessage() for record in caplog.records)
    first, second = world.story.steps
    for text in (first.what_happens, second.what_happens, world.story.goal, "Pros: good", "it is better", "a problem", "was left out"):
        assert text in full and text not in short, text
    title = world.story.title
    for text in (f"Inventing a story about {ANNA}", f"{title} has begun", f"Writing step 2 of {title}", f"step 2 of {title} was written"):
        assert text in short, text


def test_start_a_story_with_a_tag_that_is_in_no_list_of_a_hold(world: World):
    for name in (ANNA, "Kari Hook"):
        world.game.set(name, "tags", world.game.character_df.set_index("name").loc[name, "tags"] + ",book_club")
    world.config.world_stories_at_once = 0
    world.day(10)
    assert not world.start(tag="book_club").has_failed
    assert {person.name for person in world.story.people()} == {ANNA, "Kari Hook"}


def test_a_tag_that_only_one_person_has(world: World):
    world.game.set(ANNA, "tags", "whiterun,bannered_mare,lonely_tag")
    world.config.world_stories_at_once = 0
    world.day(10)
    assert not world.start(tag="lonely_tag").has_failed
    assert world.story.main.name == ANNA and world.story.others


@pytest.mark.parametrize("state,reason", [({"dead": True}, "is dead"), ({"follower": True}, "is traveling with you"),
                                          ({"exists": False}, "is not in your game"), ({"hidden": True}, "has not appeared in your game yet")])
def test_starting_a_story_about_somebody_who_cannot_be_in_one(world: World, state, reason):
    world.config.world_stories_at_once = 0
    world.day(10)
    world.is_like(ANNA, **state)
    world.stories.on_answers(WORLD_ID, 10, [world.answer(world.person(ANNA))])
    job = world.start(ANNA)
    assert job.has_failed and reason in job.message and ANNA in job.message
    assert world.requests == 0


def test_starting_a_story_about_somebody_in_a_story_or_on_the_list(world: World):
    world.with_story()
    assert f"is already in a story: {world.story.title}" in world.start(ANNA).message
    world.config.world_stories_leave_out = "Kari Hook; Leif Barrel"
    assert "People to Leave Out" in world.start("Kari Hook").message


def test_starting_a_story_about_somebody_without_a_bio(world: World):
    world.config.world_stories_at_once = 0
    world.day(10)
    world.game.add("Whiterun Guard")
    world.game.add("Pia Blank", bio="You are a female Nord Pia Blank.")
    for name in ("Whiterun Guard", "Pia Blank"):
        assert "has no bio of their own" in world.start(name).message
    assert "nobody with this name has a bio" in world.press(world.stories.start_story(WORLD_ID, PersonRef("Who Else"))).message


def test_starting_a_story_with_a_tag_nobody_can_use(world: World):
    world.config.world_stories_at_once = 0
    world.day(10)
    assert world.start(tag="no_such_tag").message == "Nobody with the tag no_such_tag can be in a story right now."
    world.config.world_stories_leave_out = "Freya Stone, Gunnar Ash"
    message = world.start(tag="the_companions").message
    assert "Freya Stone is on the list" in message and "Gunnar Ash is on the list" in message


def test_starting_a_story_before_the_game_was_heard(world: World):
    job = world.start(ANNA)
    assert job.has_failed and "has not heard from the game" in job.message
    world.config.world_stories_enabled = False
    assert "has not heard from the game" in world.start(ANNA).message
    assert world.requests == 0


# --- While World Stories is off ---

@pytest.fixture
def switched_off(world: World) -> World:
    """It was never on in this playthrough, and the game has sent its day"""
    world.config.world_stories_enabled = False
    world.day(10)
    assert world.requests == 0
    return world


@pytest.mark.parametrize("about", [{}, {"name": ANNA}, {"tag": "the_companions"}])
def test_a_story_can_be_started_while_the_feature_is_off(switched_off: World, about):
    job = switched_off.start(**about)
    assert not job.has_failed, job.message
    story = switched_off.story
    assert [step.day for step in story.steps] == [10] and switched_off.steps_in_memory(story.main.name) == [1]


def test_only_the_buttons_write_while_the_feature_is_off(switched_off: World):
    world = switched_off
    world.start(ANNA)
    requests = world.requests
    for day in (11, 12, 20):
        assert not world.send_day(day).people # The game is not asked about anybody
        world.work()
    assert world.requests == requests and len(world.all) == 1 and len(world.story.steps) == 1
    assert not world.press(world.stories.write_next_step(WORLD_ID, 1)).has_failed
    assert [step.day for step in world.story.steps] == [10, 20]
    assert not world.press(world.stories.write_step_again(WORLD_ID, 1, 2)).has_failed
    assert not world.press(world.stories.write_step_again(WORLD_ID, 1, 1)).has_failed
    world.stories.end_story(WORLD_ID, 1)
    assert not world.press(world.stories.write_next_step(WORLD_ID, 1)).has_failed
    assert world.story.is_over()


def test_a_story_written_to_the_end_goes_on_while_the_feature_is_off(switched_off: World):
    world = switched_off
    world.start(ANNA)
    assert not world.press(world.stories.write_to_the_end(WORLD_ID, 1)).has_failed
    requests, steps = world.requests, len(world.story.steps)
    assert steps > 2 and world.steps_in_memory(ANNA) == [1]
    for number, step in enumerate(world.story.steps[1:], start=2):
        world.day(step.day)
        assert world.steps_in_memory(ANNA) == list(range(1, number + 1))
    assert world.requests == requests


def test_a_story_from_a_button_goes_on_by_itself_once_the_feature_is_on(switched_off: World):
    world = switched_off
    world.start(ANNA)
    world.config.world_stories_enabled = True
    world.day(11)
    assert [step.day for step in world.story.steps] == [10, 11]


def test_a_failed_start_says_why(world: World):
    world.config.world_stories_at_once = 0
    world.day(10)
    world.writer.answer_next(ConnectionError("no credit"))
    job = world.start(ANNA)
    assert job.has_failed and "no credit" in job.message and not world.all


def test_starting_a_story_in_an_unknown_hold(world: World):
    world.config.world_stories_at_once = 0
    world.day(10, hold="")
    job = world.stories.start_story(WORLD_ID)
    assert job.has_failed and "in which hold you are" in job.message and world.requests == 0


def test_starting_a_story_where_nobody_can_be_in_one(world: World):
    world.config.world_stories_at_once = 0
    world.day(10)
    for name, _ in WHITERUN:
        world.is_like(name, follower=True)
    world.stories.on_answers(WORLD_ID, 10, [world.answer(world.person(name)) for name, _ in WHITERUN])
    job = world.stories.start_story(WORLD_ID)
    assert job.has_failed and "Nobody in Whiterun Hold can be in a new story right now" in job.message and world.requests == 0


def test_the_same_button_twice(world: World):
    """The second one begins with something else, so it waits for its turn, and then finds that the person is taken"""
    world.config.world_stories_at_once = 0
    world.day(10)
    first = world.stories.start_story(WORLD_ID, world.person(ANNA))
    second = world.stories.start_story(WORLD_ID, world.person(ANNA), idea="An idea")
    world.work()
    assert not first.has_failed and second.has_failed and "already in a story" in second.message
    assert len(world.all) == 1


def test_a_button_works_during_a_conversation(world: World):
    world.with_story()
    world.talk_to(ANNA)
    assert not world.step().has_failed
    assert len(world.story.steps) == 2 and world.steps_in_memory(ANNA) == [1]
    world.stories.conversation_ended()
    world.work()
    assert world.steps_in_memory(ANNA) == [1, 2]


# --- Write Next Step ---

def test_the_next_step_from_the_button_happens_today(world: World):
    world.with_story()
    assert not world.step().has_failed
    assert [step.day for step in world.story.steps] == [10, 10]
    assert "0 days later" in world.writer.prompts[-1]
    for _ in range(4):
        job = world.step()
    assert world.story.is_over() and "it is the ending" in job.message
    assert "already has its ending" in world.step().message


def test_a_story_whose_main_person_travels_with_the_player_waits(world: World):
    world.with_story()
    world.is_like(ANNA, follower=True)
    world.day(11)
    assert len(world.story.steps) == 1 and "waits until Anna Longhair no longer travels with you" in world.message
    assert "is traveling with you" in world.step().message
    world.config.world_stories_at_once = 1
    world.day(12)
    assert len(world.all) == 2 # Its place is free meanwhile
    world.is_like(ANNA, follower=False)
    world.day(13)
    assert len(world.all[0].steps) == 2


def test_somebody_else_who_became_a_follower_does_not_act(world: World):
    story = world.with_story()
    other = story.others[0].person.name
    world.is_like(other, follower=True)
    world.day(11)
    assert f"- {other} is traveling with Dova now, and cannot take part in this step." in world.writer.prompts[-1]
    assert world.steps_in_memory(other) == [1]
    world.is_like(other, follower=False)
    world.day(12)
    assert world.steps_in_memory(other) == [1, 3]


# --- Write to the End ---

def test_write_to_the_end(world: World):
    world.with_story(steps=2)
    job = world.press(world.stories.write_to_the_end(WORLD_ID, 1))
    assert not job.has_failed
    story = world.story
    assert [step.day for step in story.steps] == [10, 11, 12, 13, 14, 15]
    assert [step.is_waiting for step in story.steps] == [False, False, True, True, True, True]
    assert story.is_fully_written() and not story.is_over()
    assert world.steps_in_memory(ANNA) == [1, 2] # Nobody knows the future
    prompt = world.writer.prompts[-1]
    assert f"[Day 14]\n- {ANNA} remembers 5." in prompt and f"{ANNA} remembers 6." not in prompt # But the request for the last step knows the ones before
    requests = world.requests
    for day in range(12, 16):
        world.day(day)
        assert world.steps_in_memory(ANNA) == list(range(1, day - 8))
    assert world.requests == requests and world.story.is_over()


def test_a_conversation_does_not_change_steps_that_were_written_ahead(world: World):
    world.with_story(steps=2)
    world.press(world.stories.write_to_the_end(WORLD_ID, 1))
    texts = [step.what_happens for step in world.story.steps]
    world.conversation(ANNA)
    world.day(10)
    world.conversation(ANNA)
    for day in range(11, 16):
        world.day(day)
    assert [step.what_happens for step in world.story.steps] == texts and world.story.is_over()


@pytest.mark.parametrize("state", [{"dead": True}, {"exists": False}, {"follower": True}])
def test_somebody_in_a_step_that_was_written_ahead_is_gone_on_its_day(world: World, state):
    story = world.with_story()
    other = story.others[0].person.name
    world.press(world.stories.write_to_the_end(WORLD_ID, 1))
    requests = world.requests
    world.day(11)
    world.is_like(other, **state)
    world.day(12)
    story = world.story
    assert [step.day for step in story.steps] == [10, 11, 12] and world.requests == requests + 2
    assert world.steps_in_memory(other) == [1, 2]


def test_write_to_the_end_stops_when_the_service_does(world: World):
    world.with_story()
    world.writer.answer_next(None, None, ConnectionError("down"))
    job = world.press(world.stories.write_to_the_end(WORLD_ID, 1))
    assert job.has_failed and "down" in job.message
    assert len(world.story.steps) == 3 # What was written stays
    assert not world.press(world.stories.write_to_the_end(WORLD_ID, 1)).has_failed
    assert world.story.is_fully_written()


def test_the_next_step_while_others_are_waiting(world: World):
    world.with_story()
    world.press(world.stories.write_to_the_end(WORLD_ID, 1))
    assert "has steps that have not happened yet" in world.step().message
    assert "already has its ending" in world.press(world.stories.write_to_the_end(WORLD_ID, 1)).message


# --- Rewind to Here ---

def test_rewind_removes_exactly_the_later_steps(world: World):
    world.with_story(steps=2)
    early = world.all_memories()
    world.conversation(ANNA)
    talked = world.memories(ANNA)
    for day in (12, 13):
        world.day(day)
    message = world.stories.rewind(WORLD_ID, 1, 2)
    assert "back at step 2" in message
    assert world.memories(ANNA) == talked
    assert {name: text for name, text in world.all_memories().items() if ANNA not in name} == {name: text for name, text in early.items() if ANNA not in name}
    assert world.story.next_step_day == 13 # Never before today
    world.day(14)
    assert [step.day for step in world.story.steps] == [10, 11, 14]


def test_rewind_a_finished_story(world: World):
    world.config.world_stories_most_steps = 3
    world.with_story(steps=3)
    world.stories.rewind(WORLD_ID, 1, 1)
    assert not world.story.is_over()
    world.day(13)
    assert len(world.story.steps) == 2


def test_rewind_refuses_what_makes_no_sense(world: World):
    world.with_story(steps=2)
    for number, step, text in ((1, 2, "nothing after it"), (1, 5, "no longer exists"), (1, 0, "no longer exists"), (9, 1, "no longer exists")):
        with pytest.raises(ChangeRefused, match=text):
            world.stories.rewind(WORLD_ID, number, step)


def test_rewind_refuses_if_somebody_is_in_another_story_now(world: World):
    world.config.world_stories_most_steps = 2
    world.with_story(steps=2)
    world.start(ANNA)
    with pytest.raises(ChangeRefused, match=f"{ANNA} is part of another running story now"):
        world.stories.rewind(WORLD_ID, 1, 1)


def test_rewind_during_a_conversation_reaches_the_memories_after_it(world: World):
    world.with_story(steps=3)
    world.talk_to(ANNA)
    world.stories.rewind(WORLD_ID, 1, 1)
    assert world.steps_in_memory(ANNA) == [1, 2, 3]
    world.stories.conversation_ended()
    world.work()
    assert world.steps_in_memory(ANNA) == [1]


def test_only_plot_twists_in_the_steps_that_stay_are_counted(world: World):
    results = world.results()
    results.set_used("failure", False)
    results.change("success", chance=1)
    results.change("plot_twist", chance=100)
    world.config.world_stories_most_steps = 10
    world.with_story(steps=6)
    assert [step.result_id for step in world.story.steps].count("plot_twist") == 2
    world.stories.rewind(WORLD_ID, 1, 1)
    for day in range(16, 20):
        world.day(day)
    assert [step.result_id for step in world.story.steps].count("plot_twist") == 2


# --- Write This Step Again ---

def test_write_a_step_again(world: World):
    world.with_story(steps=4)
    world.writer.joins = 1
    job = world.press(world.stories.write_step_again(WORLD_ID, 1, 2))
    assert not job.has_failed
    story = world.story
    assert [step.day for step in story.steps] == [10, 13]
    assert "happens 5" in story.steps[1].what_happens
    assert world.steps_in_memory(ANNA) == [1, 2]
    assert "This is step 2." in world.writer.prompts[-1]
    assert not any(f"remembers {number}." in world.writer.prompts[-1] for number in (2, 3, 4)) # The old steps are not in the request


def test_somebody_who_was_only_in_the_old_step_remembers_nothing(world: World):
    world.with_story(steps=1)
    world.writer.joins = 1
    world.day(11)
    joined = world.story.people()[-1].name
    assert world.steps_in_memory(joined) == [2]
    world.writer.joins = 0
    world.press(world.stories.write_step_again(WORLD_ID, 1, 2))
    assert world.steps_in_memory(joined) == [] and joined not in {person.name for person in world.story.people()}


def test_a_failed_attempt_to_write_a_step_again_leaves_everything_as_it_was(world: World):
    before, memories = world.with_story(steps=3).to_dict(), world.all_memories()
    for step in (1, 2):
        world.writer.answer_next(ConnectionError("down"))
        assert world.press(world.stories.write_step_again(WORLD_ID, 1, step)).has_failed
        assert world.story.to_dict() == before and world.all_memories() == memories


def test_write_the_first_step_again_invents_a_new_story_with_the_same_people(world: World):
    old = world.with_story(steps=3)
    job = world.press(world.stories.write_step_again(WORLD_ID, 1, 1))
    assert not job.has_failed, job.message
    story = world.story
    assert story.number == 1 and story.main == old.main and len(story.steps) == 1 and story.goal != old.goal
    first, again = world.writer.prompts[0], world.writer.prompts[-1]
    assert [drive.id for drive in story.drives_drawn] == [drive.id for drive in old.drives_drawn]
    heading = "## Other People that might get involved"
    assert names_in(first, heading) == names_in(again, heading)
    assert "remembers" not in again
    assert world.steps_in_memory(ANNA) == [1] and "remembers 4." in world.memories(ANNA)


def test_write_a_waiting_step_again(world: World):
    """The step keeps its day in the future, and nobody remembers it yet"""
    world.with_story()
    world.press(world.stories.write_to_the_end(WORLD_ID, 1))
    assert not world.press(world.stories.write_step_again(WORLD_ID, 1, 3)).has_failed
    story = world.story
    assert [step.day for step in story.steps] == [10, 11, 12] and story.steps[2].is_waiting
    assert world.steps_in_memory(ANNA) == [1]
    world.day(12)
    assert world.steps_in_memory(ANNA) == [1, 2, 3]


def test_no_step_is_written_again_if_the_main_person_is_dead(world: World):
    world.with_story(steps=2)
    world.is_like(ANNA, dead=True)
    world.day(11) # The game is asked with the check of a new day
    world.stories.on_answers(WORLD_ID, 11, [world.answer(world.person(ANNA))])
    requests = world.requests
    for step in (1, 2):
        job = world.stories.write_step_again(WORLD_ID, 1, step)
        assert job.is_done and job.has_failed and "can't be in a story any more" in job.message
    assert world.requests == requests and len(world.story.steps) == 2 and world.steps_in_memory(ANNA) == [1, 2]


# --- End This Story and Delete ---

def test_end_this_story(world: World):
    world.with_story(steps=1)
    assert "ending with step 2, on Day 11" in world.stories.end_story(WORLD_ID, 1)
    world.day(11)
    assert "step 2 is always the ending" in world.writer.prompts[-1]
    assert world.story.is_over() and world.story.steps[1].result_id == ""
    with pytest.raises(ChangeRefused, match="already has its ending"):
        world.stories.end_story(WORLD_ID, 1)


def test_delete_a_story_leaves_everything_else_in_the_memories(world: World):
    world.config.world_stories_at_once = 0
    world.day(9)
    world.conversation(ANNA, text="Before the story.\n- A list.\n[Day 3]")
    before = world.memories(ANNA)
    world.with_story(steps=3)
    world.conversation(ANNA, text="After it.")
    assert "deleted" in world.stories.delete_story(WORLD_ID, 1)
    assert not world.all
    after = world.memories(ANNA)
    assert after.startswith(before) and "After it." in after and "[Story" not in after
    assert list(world.all_memories()) == [f"{ANNA}_summary_1.txt"]
    assert not world.start(ANNA).has_failed
    assert world.story.number == 2 # A number is never used twice


def test_delete_a_story_that_does_not_exist(world: World):
    world.day(10)
    with pytest.raises(ChangeRefused):
        world.stories.delete_story(WORLD_ID, 77)


def test_delete_also_works_while_the_feature_is_off(world: World):
    world.with_story()
    world.config.world_stories_enabled = False
    world.stories.delete_story(WORLD_ID, 1)
    assert not world.all and not world.all_memories()
