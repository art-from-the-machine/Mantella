"""The daily check: from the message of the game to the entries in people's memories, with made-up answers of the language models"""
import json
import re

import pytest

from src.llm.reply_end import ReplyCause, ReplyEnd
from src.quest_tags.history import write_json
from src.world_stories.story import WAITING
from tests.world_stories.story_world import HOLD_IDS, PLAYER, RIFTEN, WHITERUN, WORLD_ID, World, names_in, section, since_last_step

WHITERUN_NAMES = {name for name, _ in WHITERUN}


# --- A whole story ---

def test_a_story_from_its_beginning_to_its_ending(world: World):
    world.config.world_stories_at_once = 1
    world.config.world_stories_additional = 0
    for day in range(10, 15):
        world.day(day)
    world.config.world_stories_at_once = 0
    world.day(15)
    story = world.story
    assert [step.day for step in story.steps] == [10, 11, 12, 13, 14, 15]
    assert [step.status for step in story.steps] == ["goes on"] * 5 + ["ends"]
    assert story.is_over()
    for person in story.people():
        assert world.steps_in_memory(person.name) == [1, 2, 3, 4, 5, 6]
    assert world.requests == 12 # One for the writer and one for the judge, for each step
    assert "and the story has ended" in world.message

    world.config.world_stories_at_once = 1
    world.day(16) # Its place is free, so the next one begins
    assert len(world.all) == 2
    assert world.all[1].number == 2


def test_the_file_is_read_again_after_a_restart(world: World):
    story = world.with_story(steps=3)
    world.start_again()
    assert world.story.to_dict() == story.to_dict()
    world.day(13)
    assert len(world.story.steps) == 4


def test_an_entry_has_its_day_its_mark_and_its_text(world: World):
    world.with_story(steps=1)
    lines = world.memories("Anna Longhair").splitlines()
    assert re.fullmatch(r"ts=\d+", lines[0])
    assert lines[1:4] == ["[Day 10]", "[Story 1, Step 1]", "- Anna Longhair remembers 1."]


def test_everybody_in_the_picked_version_gets_one_entry_and_nobody_else(world: World):
    story = world.with_story(steps=2)
    in_story = {person.name for person in story.people()}
    for name, _ in WHITERUN + RIFTEN:
        assert world.steps_in_memory(name) == ([1, 2] if name in in_story else [])


def test_an_ending_before_the_last_step(world: World):
    world.with_story(steps=3)
    world.writer.status = "ends"
    world.day(13)
    assert world.story.is_over() and len(world.story.steps) == 4
    world.day(14)
    assert len(world.story.steps) == 4 # Nothing comes after the ending


def test_a_story_keeps_the_number_of_steps_it_began_with(world: World):
    world.config.world_stories_most_steps = 3
    world.with_story(steps=1)
    world.config.world_stories_most_steps = 9
    for day in range(11, 20):
        world.day(day)
    assert len(world.story.steps) == 3
    assert "at most, so step 3 is always the ending" in world.writer.prompts[1]


# --- Days ---

def test_loading_saves_from_the_same_day_sends_nothing(world: World):
    world.day(10)
    requests, memories = world.requests, world.all_memories()
    for _ in range(5):
        world.day(10)
    assert world.requests == requests
    assert world.all_memories() == memories


def test_after_thirty_days_at_once_only_the_step_that_was_due_is_written(world: World):
    world.with_story(steps=1)
    world.day(40)
    assert [step.day for step in world.story.steps] == [10, 40]
    assert world.story.next_step_day == 41
    assert "This step happens on Day 40, 30 days later." in world.writer.prompts[-1]


def test_zero_days_write_the_next_step_in_the_same_check(world: World):
    world.config.world_stories_days_shortest = world.config.world_stories_days_longest = 0
    world.config.world_stories_additional = 0
    world.day(10)
    story = world.story
    assert [step.day for step in story.steps] == [10] * 6 and story.is_over()
    assert world.steps_in_memory(story.main.name) == [1, 2, 3, 4, 5, 6]


def test_the_shortest_time_is_never_longer_than_the_longest(world: World):
    world.config.world_stories_days_shortest, world.config.world_stories_days_longest = 5, 2
    world.with_story(steps=1)
    assert world.story.next_step_day == 15
    world.day(14)
    assert len(world.story.steps) == 1
    world.day(15)
    assert len(world.story.steps) == 2


@pytest.mark.parametrize("answer,days", [(3, 3), (2, 2), (5, 5), ("4", 4), ("in 3 days", 3), (3.0, 3), (1, 2), (0, 2), (-3, 2), (6, 5), ("400", 5), (10 ** 30, 5), (["4"], None)])
def test_the_judge_chooses_when_the_next_step_happens(world: World, answer, days):
    world.config.world_stories_days_shortest, world.config.world_stories_days_longest = 2, 5
    world.judge.days = answer
    story = world.with_story(steps=1)
    assert len(world.judge.prompts) == 1 # No answer to this question costs a second request
    assert story.next_step_day == 10 + days if days else 12 <= story.next_step_day <= 15
    day = story.next_step_day
    world.day(day - 1)
    assert len(world.story.steps) == 1
    world.day(day)
    assert len(world.story.steps) == 2 and world.story.next_step_day - day == (days or world.story.next_step_day - day)


@pytest.mark.parametrize("answer", [3, "", None])
def test_the_day_after_the_last_step_means_nothing(world: World, answer):
    world.config.world_stories_most_steps = 2
    world.with_story(steps=1)
    world.judge.days = answer
    world.day(11)
    assert world.story.is_over()
    world.day(30)
    assert len(world.story.steps) == 2


@pytest.mark.parametrize("days", [0, 3])
def test_the_shortest_and_the_longest_time_are_the_same(world: World, days):
    world.config.world_stories_days_shortest = world.config.world_stories_days_longest = days
    world.config.world_stories_most_steps = 3
    world.judge.days = 9
    world.day(10)
    if days:
        assert world.story.next_step_day == 13 and len(world.story.steps) == 1
    else:
        assert [step.day for step in world.all[0].steps] == [10] * 3


def test_steps_written_ahead_happen_on_the_days_that_the_judge_chose(world: World):
    world.config.world_stories_days_shortest, world.config.world_stories_days_longest = 1, 5
    world.config.world_stories_most_steps = 4
    world.judge.days = 5
    world.with_story(steps=1)
    world.judge.answer_next(lambda data: data.update(days_until_next_step=2), lambda data: data.update(days_until_next_step=4))
    world.press(world.stories.write_to_the_end(WORLD_ID, 1))
    assert [step.day for step in world.story.steps] == [10, 15, 17, 21]


def test_all_three_prompts_know_the_shortest_and_the_longest_time(world: World):
    world.config.world_stories_days_shortest, world.config.world_stories_days_longest = 17, 23
    world.with_story(steps=1)
    world.step()
    assert len(world.writer.prompts) == len(world.judge.prompts) == 2
    for prompt in world.writer.prompts + world.judge.prompts:
        assert re.search(r"\b17\b[^\n]*\b23\b", prompt.split("## Answer Format")[0])
    assert all('"days_until_next_step": "a whole number from 17 to 23:' in prompt for prompt in world.judge.prompts)


def test_after_later_steps_were_deleted_the_day_is_drawn(world: World):
    world.config.world_stories_days_shortest, world.config.world_stories_days_longest = 2, 4
    world.judge.days = 2
    world.with_story(steps=1)
    drawn = set()
    for _ in range(15):
        world.press(world.stories.write_to_the_end(WORLD_ID, 1))
        world.stories.rewind(WORLD_ID, 1, 1)
        drawn.add(world.story.next_step_day)
    assert drawn == {12, 13, 14}


@pytest.mark.parametrize("answer", [None, "", "null", "soon", {}, True, float("inf"), float("nan")])
def test_without_a_number_the_day_is_drawn(world: World, answer):
    world.config.world_stories_days_shortest, world.config.world_stories_days_longest = 2, 4
    world.config.world_stories_most_steps = 20
    world.judge.days = answer
    world.with_story(steps=1)
    while not world.story.is_over():
        world.day(world.story.next_step_day - 1)
        world.day(world.story.next_step_day)
    days = [step.day for step in world.story.steps]
    assert len(days) == 20 and {later - earlier for earlier, later in zip(days, days[1:])} == {2, 3, 4}


def test_days_that_arrive_one_after_another_each_get_a_check(world: World):
    world.with_story(steps=1)
    for day in range(11, 15):
        world.answer_questions(world.send_day(day)) # No real time passes
        world.work()
    assert [step.day for step in world.story.steps] == [10, 11, 12, 13, 14]


def test_only_the_newest_of_several_waiting_days_is_checked(world: World):
    world.with_story(steps=1)
    for day in (11, 12, 13):
        world.answer_questions(world.send_day(day))
    world.work()
    assert [step.day for step in world.story.steps] == [10, 13]


def test_a_day_that_begins_while_a_step_is_written_is_the_day_of_the_step(world: World):
    world.with_story(steps=1)

    def next_day():
        world.writer.while_asking = None
        world.send_day(12)
    world.writer.while_asking = next_day
    world.day(11)
    assert world.story.steps[1].day == 12


def test_a_pause_leads_to_fewer_checks_and_the_buttons_work_meanwhile(world: World):
    world.config.world_stories_pause_minutes = 15
    world.config.world_stories_additional = 0
    world.day(1)
    start = world.time
    for day in range(2, 21):
        world.time = start + day * 15 # Twenty days in five minutes
        world.answer_questions(world.send_day(day))
        world.work()
    assert [step.day for step in world.story.steps] == [1]
    assert not world.press(world.stories.start_story(WORLD_ID)).has_failed
    world.time = start + 16 * 60
    world.work()
    assert [step.day for step in world.all[0].steps] == [1, 20]


def test_a_check_goes_on_without_answers_after_a_minute(world: World):
    reply = world.send_day(10)
    assert reply.people
    world.work()
    assert not world.all # The game is still being asked
    world.time += 61
    world.work()
    assert len(world.all) == 1


def test_answers_from_another_day_are_ignored(world: World):
    reply = world.send_day(10)
    answers = [world.answer(person) for person in reply.people]
    world.send_day(12)
    assert not world.stories.on_answers(WORLD_ID, 10, answers).people
    with world.store.reading() as record:
        assert not record.answers


def test_a_message_without_a_day_or_a_playthrough_is_ignored(world: World):
    assert not world.stories.on_day("", PLAYER, 10).people
    assert not world.stories.on_day(WORLD_ID, PLAYER, None).people
    assert not world.stories.on_day(WORLD_ID, PLAYER, -1).people
    assert not world.stories.on_answers("Nobody9", 10, []).people
    world.work()
    assert world.requests == 0 and not world.stories.has_stories(WORLD_ID)


def test_two_playthroughs_have_their_own_stories(world: World):
    world.day(10)
    before = world.all_memories()
    reply = world.stories.on_day("Other2", "Other", 10, HOLD_IDS["whiterun_hold"])
    while reply.people:
        reply = world.stories.on_answers("Other2", 10, [world.answer(person) for person in reply.people])
    world.work()
    assert len(world.all) == 1 and world.all_memories() == before
    with world.stories.store("Other2").reading() as record:
        assert record.player_name == "Other" and len(record.stories) == 1
        people = {f"{person.name}_summary_1.txt" for person in record.stories[0].people()}
    assert set(world.all_memories("Other2")) == people
    world.stories.delete_story("Other2", 1)
    assert not world.all_memories("Other2") and world.all_memories() == before and len(world.all) == 1


# --- How many stories ---

def test_nothing_happens_while_the_feature_is_off(world: World):
    world.config.world_stories_enabled = False
    reply = world.send_day(10)
    assert not reply.people and not reply.wants_quest_checks
    world.work()
    assert world.requests == 0
    assert not world.stories.has_stories(WORLD_ID) # Not even a file


def test_the_feature_turned_on_later_knows_the_day_it_heard_before(world: World):
    world.config.world_stories_enabled = False
    world.send_day(10)
    world.config.world_stories_enabled = True
    job = world.start()
    assert not job.has_failed, job.message
    assert world.story.steps[0].day == 10


def test_the_number_of_stories_at_the_same_time(world: World):
    world.config.world_stories_at_once = 3
    world.config.world_stories_people_new = 1
    world.day(10)
    assert len(world.all) == 3
    names = [person.name for story in world.all for person in story.people()]
    assert len(names) == len(set(names)) # Nobody is in two of them
    world.day(11)
    assert len(world.all) == 3


def test_most_new_stories_per_day_and_the_button_does_not_count(world: World):
    world.config.world_stories_at_once = 3
    world.config.world_stories_people_new = 1
    world.config.world_stories_new_per_day = 1
    world.day(10)
    assert len(world.all) == 1
    free = next(name for name, _ in WHITERUN if name not in {person.name for person in world.story.people()})
    assert not world.start(free).has_failed
    world.day(11)
    assert len(world.all) == 3
    world.day(12)
    assert len(world.all) == 3


def test_most_new_stories_per_day_after_an_older_save(world: World):
    """The day comes again, so its new stories are counted anew"""
    world.config.world_stories_at_once = 4
    world.config.world_stories_people_new = 1
    world.config.world_stories_new_per_day = 1
    world.day(10)
    world.day(11)
    assert len(world.all) == 2
    world.day(11)
    assert len(world.all) == 2
    world.day(10)
    world.day(11)
    assert len(world.all) == 3


def test_a_drive_is_not_used_again_in_the_next_three_stories(world: World):
    world.config.world_stories_most_steps = 1
    world.config.world_stories_additional = 0
    for day in range(10, 40):
        world.day(day)
    stories = world.all
    assert len(stories) == 30
    for position, story in enumerate(stories):
        assert not {drive.id for drive in story.drives_drawn} & {earlier.drive.id for earlier in stories[max(0, position - 3):position]}


def test_the_game_is_asked_about_people_who_may_join_a_step(world: World):
    """So nobody joins who is dead or was never there"""
    world.with_story(steps=1)
    in_story = {person.name for person in world.story.people()}
    others = {name for name, _ in WHITERUN} - in_story
    dead = min(others)
    world.is_like(dead, dead=True)
    world.asked.clear()
    world.config.world_stories_people_step = 5
    world.day(11)
    assert set(world.asked) >= in_story | others # Seven are left, and there are five places and five spares
    offered = names_in(world.writer.prompts[-1], "## Other People that might get involved")
    assert len(offered) == 5 and set(offered) <= others - {dead}


def test_a_lower_number_stops_no_running_story(world: World):
    world.config.world_stories_at_once = 2
    world.config.world_stories_people_new = 1
    world.day(10)
    world.config.world_stories_at_once = 1
    world.day(11)
    assert [len(story.steps) for story in world.all] == [2, 2]


def test_a_new_story_begins_in_the_check_in_which_another_ends(world: World):
    world.config.world_stories_most_steps = 2
    world.config.world_stories_additional = 0
    world.day(10)
    world.day(11)
    assert [story.is_over() for story in world.all] == [True, False]


def test_a_story_in_a_new_hold_begins_after_two_checks_there(world: World):
    world.day(10, "whiterun_hold")
    world.day(11, "the_rift")
    assert len(world.all) == 1
    world.day(12, "the_rift")
    assert [story.hold for story in world.all] == ["whiterun_hold", "the_rift"]
    assert {person.name for person in world.all[1].people()} <= {name for name, _ in RIFTEN}
    world.day(13, "the_rift")
    world.day(14, "the_rift")
    assert len(world.all) == 2


def test_without_additional_stories_a_new_hold_has_to_wait_for_a_free_place(world: World):
    world.config.world_stories_additional = 0
    world.day(10, "whiterun_hold")
    for day in range(11, 15):
        world.day(day, "the_rift")
    assert len(world.all) == 1


def test_only_people_from_the_hold_of_the_player_are_drawn(world: World):
    world.day(10, "the_rift")
    assert {person.name for person in world.story.people()} <= {name for name, _ in RIFTEN}
    assert not WHITERUN_NAMES & set(world.asked)


def test_an_unknown_hold_starts_no_story_and_the_last_known_one_counts(world: World):
    world.day(10, "")
    assert not world.all
    assert "does not know yet in which hold you are" in world.message
    world.day(11, "the_rift")
    assert world.story.hold == "the_rift"
    world.day(12, "")
    with world.store.reading() as record:
        assert record.hold == "the_rift"


def test_too_few_people_for_another_story(world: World):
    world.config.world_stories_at_once = 5
    world.day(10, "the_rift") # Four people live there
    assert 1 <= len(world.all) < 5
    assert "can be in a new story today" in world.message
    names = [person.name for story in world.all for person in story.people()]
    assert len(names) == len(set(names))


def test_the_message_after_every_check(world: World):
    world.config.world_stories_additional = 0
    world.day(10)
    assert world.message.startswith("Day 10: ") and "has begun" in world.message
    world.config.world_stories_days_shortest = world.config.world_stories_days_longest = 5
    world.day(11)
    assert "step 2 of" in world.message
    world.day(12)
    assert world.message == "Day 12: no step was due, and no new story was needed."


# --- Conversations ---

def test_somebody_who_joins_a_conversation_while_their_step_is_written_remembers_it_afterwards(world: World):
    world.with_story(steps=1)

    def talk():
        world.judge.while_asking = None
        world.talk_to("Anna Longhair")
    world.judge.while_asking = talk
    world.day(11)
    assert len(world.story.steps) == 2
    assert world.story.steps[1].memories[0].state == WAITING
    assert world.steps_in_memory("Anna Longhair") == [1]
    world.stories.conversation_ended()
    world.work()
    assert world.steps_in_memory("Anna Longhair") == [1, 2]


def test_the_end_of_a_conversation_sends_no_request(world: World):
    world.with_story(steps=1)
    requests = world.requests
    world.conversation("Anna Longhair")
    assert world.requests == requests


def test_a_conversation_is_part_of_the_next_request(world: World):
    world.with_story(steps=1)
    world.conversation("Anna Longhair", text="Dova told Anna Longhair a secret.")
    world.day(11)
    for prompt in (world.writer.prompts[-1], world.judge.prompts[-1]):
        assert since_last_step(prompt) == ([], {"Anna Longhair": "[Day 10, noon]\nDova told Anna Longhair a secret."})


def test_a_conversation_in_a_playthrough_without_stories_makes_no_file(world: World):
    world.stories.conversation_starts(WORLD_ID, 10)
    world.stories.conversation_ended()
    world.work()
    assert not world.stories.has_stories(WORLD_ID)


# --- What goes wrong ---

@pytest.mark.parametrize("answer,message", [(ConnectionError("no service"), "did not answer: no service"), ("", "sent an empty answer")])
def test_a_service_that_does_not_answer_changes_nothing(world: World, answer, message):
    before = world.with_story(steps=2).to_dict()
    memories = world.all_memories()
    world.writer.answer_next(answer)
    world.day(12)
    assert world.story.to_dict() == before
    assert world.all_memories() == memories
    assert message in world.message
    world.day(13) # Tried again
    assert [step.day for step in world.story.steps] == [10, 11, 13]


def test_a_judge_that_does_not_answer_changes_nothing(world: World):
    world.with_story(steps=1)
    memories = world.all_memories()
    world.judge.answer_next(TimeoutError("too slow"))
    world.day(11)
    assert len(world.story.steps) == 1 and world.all_memories() == memories


def test_after_two_failures_in_a_row_nothing_more_is_asked(world: World):
    world.config.world_stories_at_once = 4
    world.config.world_stories_people_new = 1
    world.day(10)
    assert len(world.all) >= 3
    asked = len(world.writer.prompts)
    world.writer.change = lambda data: (_ for _ in ()).throw(ConnectionError("down"))
    world.day(11)
    assert len(world.writer.prompts) == asked + 2


@pytest.mark.parametrize("end,reason", [
    (ReplyEnd(ReplyCause.LIMIT, "length", 5000, 5000, 4990), "It used up its limit of 5,000 tokens for thinking and writing. Set a higher max_tokens"),
    (ReplyEnd(ReplyCause.LIMIT, "length"), "It used up its limit for thinking and writing."),
    (ReplyEnd(ReplyCause.FILTER, "content_filter"), "The content filter of its service blocked it."),
    (ReplyEnd(ReplyCause.RATE_LIMIT), "Its service takes no more requests from you right now."),
    (ReplyEnd(ReplyCause.ERROR, error="Provider is down"), "Its service reported an error: Provider is down"),
    (ReplyEnd(ReplyCause.COMPLETE, "stop"), "Its service gave no reason."),
    (None, "Its service gave no reason."),
])
def test_an_empty_answer_says_why(world: World, end, reason):
    world.writer.reply_end = end
    world.writer.answer_next("")
    world.day(10)
    assert f"The World Stories Writer sent an empty answer. {reason}" in world.message
    assert "key" not in world.message and "credit" not in world.message


def test_an_empty_answer_of_the_judge_names_the_judge(world: World):
    world.judge.reply_end = ReplyEnd(ReplyCause.LIMIT, "length", 5000, 5000)
    world.judge.answer_next("")
    world.day(10)
    assert "The World Stories Judge sent an empty answer." in world.message and "World Stories Judge LLM Parameters" in world.message


def test_an_answer_that_was_cut_off_twice_names_the_limit(world: World):
    world.writer.reply_end = ReplyEnd(ReplyCause.LIMIT, "length", 5000, 5000)
    world.writer.answer_next('{"stories": [{"drive": "Mon', '{"stories": [{"dri')
    world.day(10)
    assert "The World Stories Writer did not finish its answer. It used up its limit of 5,000 tokens" in world.message
    assert len(world.writer.prompts) == 2 and not world.all


def test_an_answer_that_was_cut_off_once_is_asked_for_again(world: World):
    world.writer.reply_end = ReplyEnd(ReplyCause.LIMIT, "length", 5000, 5000)
    world.writer.answer_next('{"stories": [{"drive": "Mon')
    world.day(10)
    assert len(world.all) == 1


# --- Loading a save from a day on which the service did not answer ---

def test_a_new_story_that_failed_is_tried_again_on_the_same_day(world: World):
    world.writer.answer_next("")
    world.day(10)
    assert not world.all and "load a save from this day to try again" in world.message
    world.load_save(10)
    assert [step.day for step in world.story.steps] == [10] and "load a save" not in world.message
    requests = world.requests
    world.load_save(10) # Nothing is missing any more
    assert world.requests == requests and len(world.all) == 1


def test_a_step_that_failed_is_tried_again_on_the_same_day(world: World):
    world.with_story(steps=1)
    world.writer.answer_next(ConnectionError("no service"))
    world.day(11)
    assert len(world.story.steps) == 1
    world.load_save(11)
    assert [step.day for step in world.story.steps] == [10, 11]
    requests = world.requests
    world.load_save(11)
    assert world.requests == requests


def test_only_what_failed_is_tried_again(world: World):
    world.config.world_stories_at_once = 2
    world.config.world_stories_people_new = 1
    world.day(10)
    assert len(world.all) == 2
    world.writer.answer_next("") # The first story. The second one gets its step
    world.day(11)
    assert sorted(len(story.steps) for story in world.all) == [1, 2]
    world.load_save(11)
    assert [[step.day for step in story.steps] for story in world.all] == [[10, 11], [10, 11]]


def test_a_failed_day_is_tried_again_after_mantella_was_closed(world: World):
    world.writer.answer_next("")
    world.day(10)
    world.start_again()
    world.load_save(10)
    assert len(world.all) == 1


def test_a_failed_day_never_starts_more_stories_than_wanted(world: World):
    world.config.world_stories_at_once = 3
    world.config.world_stories_people_new = 1
    world.config.world_stories_new_per_day = 2
    world.writer.answer_next(None, "")
    world.day(10)
    assert len(world.all) == 1
    world.load_save(10)
    world.load_save(10)
    assert len(world.all) == 2 # Most New Stories per Day also counts the one from before


def test_an_answer_that_cannot_be_used_does_not_repeat_the_day(world: World):
    """The service has answered, and every try costs money"""
    world.writer.answer_next("nonsense", "nonsense")
    world.day(10)
    assert not world.all and "load a save" not in world.message
    requests = world.requests
    world.load_save(10)
    assert world.requests == requests


def test_loading_an_earlier_day_after_a_failure_sends_nothing(world: World):
    world.with_story(steps=1)
    world.writer.answer_next("")
    world.day(12)
    requests = world.requests
    world.load_save(11)
    assert world.requests == requests
    world.day(12)
    assert [step.day for step in world.story.steps] == [10, 12]


def test_a_failure_during_a_conversation_is_tried_again_after_it(world: World):
    """The part of the check that waited for the conversation goes well, but the day still does not count as checked"""
    world.config.world_stories_at_once = 2
    world.config.world_stories_people_new = 1
    world.day(10)
    first, second = world.all
    world.talk_to(first.main.name)
    world.writer.answer_next("")
    world.day(11)
    assert [len(story.steps) for story in world.all] == [1, 1]
    world.end_talk(first.main.name)
    world.work()
    world.load_save(11)
    assert [[step.day for step in story.steps] for story in world.all] == [[10, 11], [10, 11]]


def test_without_a_client_the_message_says_what_to_check(world: World):
    world.writer = None # type: ignore[assignment]
    world.day(10)
    assert not world.all
    assert "could not be started" in world.message and "Large Language Model tab" in world.message


def test_a_closed_mantella_writes_the_step_after_the_next_message_of_the_same_day(world: World):
    world.with_story(steps=1)
    world.answer_questions(world.send_day(11)) # Closed before anything was written
    world.start_again()
    world.day(11)
    assert [step.day for step in world.story.steps] == [10, 11]


def test_a_broken_file_is_kept_and_new_stories_get_new_numbers(world: World):
    world.with_story(steps=2)
    with open(world.store.path, "w", encoding="utf-8") as f:
        f.write('{"stories": [')
    world.start_again()
    assert not world.all
    with open(world.store.path + ".broken", encoding="utf-8") as f:
        assert f.read() == '{"stories": ['
    world.day(12)
    world.start("Hilde Marsh")
    assert world.story.number == 2 # The memories still have entries of story 1


def test_a_file_that_cannot_be_written_changes_nothing(world: World, monkeypatch):
    world.with_story(steps=1)
    attempts: list[int] = []

    def fails_with_the_new_step(path, data):
        if len(data["stories"][0]["steps"]) == 2:
            attempts.append(1)
            raise OSError("disk full")
        write_json(path, data)
    monkeypatch.setattr("src.world_stories.story_store.write_json", fails_with_the_new_step)
    world.day(11)
    assert attempts and len(world.writer.prompts) == 2 # The step was written, and only saving it failed
    assert len(world.story.steps) == 1 and world.steps_in_memory("Anna Longhair") == [1]
    monkeypatch.undo()
    world.day(12)
    assert len(world.story.steps) == 2 and world.steps_in_memory("Anna Longhair") == [1, 2]


def test_a_memory_file_that_cannot_be_written_is_tried_again(world: World, monkeypatch):
    world.with_story(steps=1)

    def fails(*_, **__):
        raise PermissionError("in use")
    monkeypatch.setattr("src.world_stories.story_memories.MemoryFile.add", fails)
    world.day(11)
    assert len(world.story.steps) == 2 and world.steps_in_memory("Anna Longhair") == [1]
    monkeypatch.undo()
    world.day(12)
    assert world.steps_in_memory("Anna Longhair") == [1, 2, 3]


def test_the_saved_file_is_readable_and_complete(world: World):
    world.with_story(steps=2)
    with open(world.store.path, encoding="utf-8") as f:
        data = json.load(f)
    assert data["current_day"] == 11 and data["player_name"] == PLAYER
    assert data["stories"][0]["steps"][1]["memories"][0]["person"]["name"] == "Anna Longhair"


def test_new_people_for_a_step_live_in_the_hold_of_the_story(world: World):
    story = world.with_story(steps=1)
    world.writer.joins = 1
    world.day(11, "the_rift")
    offered = names_in(world.writer.prompts[-1], "## Other People that might get involved")
    assert len(offered) == world.config.world_stories_people_step
    assert set(offered) <= WHITERUN_NAMES - {person.name for person in story.people()}
    joined = {person.name for person in world.story.people()} - {person.name for person in story.people()}
    assert joined == {offered[0]}
    world.day(12)
    assert offered[0] in names_in(world.writer.prompts[-1], "## People in the Story") # Part of the story from then on
