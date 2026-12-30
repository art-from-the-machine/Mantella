"""What the two language models are asked, and what happens to answers that are good, half good, or useless"""
import json
import re

import pytest

from tests.world_stories.story_world import PLAYER, World, names_in, section, since_last_step

ANNA = "Anna Longhair"


def edit(list_name, *changes):
    """Changes the versions of an answer, one function for each. None leaves one alone"""
    def change(data):
        for entry, change_one in zip(data[list_name], changes):
            if change_one:
                change_one(entry)
    return change


def set_all(list_name, **values):
    def change(data):
        for entry in data[list_name]:
            entry.update(values)
    return change


# --- The request for a new story ---

def test_the_request_for_a_new_story(world: World):
    world.config.world_stories_days_shortest, world.config.world_stories_days_longest = 2, 5
    world.config.world_stories_people_new = 2
    world.day(10)
    prompt = world.writer.prompts[0]
    main = world.story.main.name
    assert f"The main person of each story is {main}." in prompt
    assert names_in(prompt, "## The Main Person") == [main]
    assert len(names_in(prompt, "## Other People that might get involved")) == 2
    assert "are up to 2 people" in prompt
    assert len(re.findall(r"^- .+?: .+", section(prompt, "## Possible Drives"), re.MULTILINE)) == 3
    assert f"This is the bio of {main}." in prompt
    assert '{"stories": [\n {"drive": "' in prompt # With its line breaks
    assert prompt.count("## Answer Format") == 1
    assert "## About the World" not in prompt
    assert not re.search(r"\{(player_name|main_person|drives|people|shortest|longest|language|unavailable_people|most_people)\}", prompt)
    rules = section(prompt, "## Rules") + section(prompt, "## The First Step") + section(prompt, "## What Makes a Good Story")
    assert re.search(r"\b2\b.*\b5\b", rules, re.DOTALL)


def test_the_request_for_a_step(world: World):
    story = world.with_story(steps=2)
    prompt = world.writer.prompts[-1]
    assert "This is step 2." in prompt and "The last step happened on Day 10. This step happens on Day 11, 1 days later." in prompt
    assert set(names_in(prompt, "## People in the Story")) == {person.name for person in story.people()}
    assert story.just_happened in section(prompt, "## The Story")
    assert story.steps[0].what_happens in section(prompt, "## What Has Happened So Far")
    assert story.steps[1].result_sentence in prompt
    assert f"{ANNA} remembers 1." in section(prompt, "## People in the Story") and "[Day 10]" in prompt


def test_the_result_is_the_sentence_of_the_table_and_the_same_for_all_versions(world: World):
    results = world.results()
    for result in ("failure", "plot_twist"):
        results.set_used(result, False)
    results.change("success", sentence="It goes {so} well, 100%.")
    world.with_story(steps=2)
    assert "What happens in this step: It goes {so} well, 100%." in world.writer.prompts[-1]
    assert '(planned result: "It goes {so} well, 100%.")' in world.judge.prompts[-1]


def test_the_judge_reads_the_planned_result_except_for_the_beginning_and_the_ending(world: World):
    world.config.world_stories_most_steps = 3
    world.with_story(steps=3)
    assert ["planned result" in prompt for prompt in world.judge.prompts] == [False, True, False]
    assert "step 2 of the story below, which happens on Day 11, 1 day after the last step" in world.judge.prompts[1]
    assert "a new story about Anna Longhair, each with its first step" in world.judge.prompts[0]


def test_the_mark_is_in_no_request(world: World):
    world.with_story(steps=4)
    assert not any("[Story " in prompt or "ts=" in prompt for prompt in world.writer.prompts + world.judge.prompts)


def test_the_answer_format_is_part_of_every_request_whatever_the_prompt_is(world: World):
    world.config.world_stories_creation_prompt = "The main person of each story is {main_person}.\n\n## Possible Drives\n{drives}\n\n## Other People that might get involved\n{people}"
    world.config.world_stories_step_prompt = "Go on.\n\n## People in the Story\n{people}\n\n## Other People that might get involved\n{possible_new_people}\n\n## This Step\nThe end."
    world.config.world_stories_judge_prompt = "Pick one: {task}\n\n{versions}\n\n{people}"
    world.with_story(steps=2)
    assert '{"stories": [' in world.writer.prompts[0] and '{"versions": [' in world.writer.prompts[1]
    assert all('{"pros_and_cons": [' in prompt for prompt in world.judge.prompts)


def test_a_variable_in_a_bio_is_left_alone(world: World):
    world.game.set(ANNA, "bio", "Anna likes {people} and {drives}. She is an adult.")
    world.with_story(steps=1)
    assert "Anna likes {people} and {drives}." in world.writer.prompts[0]


def test_headings_inside_a_bio_are_smaller_than_those_of_the_prompt(world: World):
    world.game.set(ANNA, "bio", "# Life\nAnna lives.\n## Work\nAnna works.\n### Anna Longhair\nSame.")
    world.with_story(steps=1)
    assert "#### Life" in world.writer.prompts[0] and "#### Work" in world.writer.prompts[0] and "##### Anna Longhair" in world.writer.prompts[0]


def test_a_section_the_player_excluded_from_bios_is_in_no_request(world: World):
    world.game.set(ANNA, "bio", "Anna is an adult.\n## Work\nAnna works.\n## Secrets\nAnna hides something.")
    world.config.enable_bio_section_filter = True
    world.config.bio_sections_to_exclude_list = ["secrets"]
    world.with_story(steps=3)
    prompts = world.writer.prompts + world.judge.prompts
    assert all("Anna works." in prompt for prompt in prompts)
    assert not any("Anna hides something." in prompt or "Secrets" in prompt for prompt in prompts)


def test_a_quest_update_is_known_only_to_people_with_its_tag(world: World):
    world.game.set(ANNA, "tags", world.game.character_df.set_index("name").loc[ANNA, "tags"] + ",some_quest")
    world.game.events_by_tag["some_quest"] = "The quest is over."
    world.with_story(steps=1)
    assert "The quest is over." not in world.writer.prompts[-1] # Nothing has happened in the quest yet
    world.quest("some_quest", 1)
    assert world.step().is_done
    for prompt in (world.writer.prompts[-1], world.judge.prompts[-1]):
        assert prompt.count("The quest is over.") == 1
        assert "The quest is over." in prompt.split(f"### {ANNA}", 1)[1].split("\n### ", 1)[0]


@pytest.mark.parametrize("counts_days", [True, False])
def test_every_memory_shows_its_day_whatever_is_set_for_conversations(world: World, counts_days):
    world.config.memory_times_count_days = counts_days
    world.with_story(steps=1)
    world.conversation(ANNA, text="They talked about fish.")
    world.step()
    assert since_last_step(world.writer.prompts[-1]) == ([], {ANNA: "[Day 10, noon]\nThey talked about fish."})
    assert f"[Day 10]\n- {ANNA} remembers 1." in section(world.writer.prompts[-1], "## People in the Story")
    world.step()
    assert f"[Day 10]\n- {ANNA} remembers 1.\n[Day 10, noon]\nThey talked about fish." in section(world.writer.prompts[-1], "## People in the Story")


def test_the_player_is_named_in_bios(world: World):
    world.game.set(ANNA, "bio", "Anna knows {player_name} well. She is an adult.")
    world.with_story(steps=1)
    assert f"Anna knows {PLAYER} well." in world.writer.prompts[0]


def test_writer_and_judge_are_asked_separately(world: World):
    world.with_story(steps=3)
    assert len(world.writer.prompts) == len(world.judge.prompts) == 3
    assert all("### Version 1" in prompt for prompt in world.judge.prompts)
    assert not any("### Version 1" in prompt for prompt in world.writer.prompts)


# --- What the judge sees ---

def test_the_judge_sees_the_versions_in_random_order_and_its_number_leads_back(world: World):
    orders = set()
    world.config.world_stories_most_steps = 20
    world.with_story(steps=12)
    for prompt, step in zip(world.judge.prompts[1:], world.story.steps[1:]):
        shown = re.findall(r"^what_happens: happens (\d+[abc])$", prompt, re.MULTILINE)
        orders.add("".join(text[-1] for text in shown))
        assert step.what_happens == f"happens {shown[0]}" # The judge always picks its number 1
    assert len(orders) > 1


@pytest.mark.parametrize("best", [1, 2, 3])
def test_only_the_picked_version_is_saved(world: World, best):
    world.judge.best = best
    world.with_story(steps=2)
    shown = re.findall(r"^what_happens: (happens \d+[abc])$", world.judge.prompts[-1], re.MULTILINE)
    assert world.story.steps[1].what_happens == shown[best - 1]


def test_the_judge_gets_only_the_versions_that_passed(world: World):
    world.with_story(steps=1)
    world.writer.answer_next(edit("versions", lambda v: v.update(what_happens=""), None, lambda v: v.update(people=["Nobody Known"])))
    world.day(11)
    assert "### Version 1" in world.judge.prompts[-1] and "### Version 2" not in world.judge.prompts[-1]
    assert world.story.steps[1].what_happens == "happens 2b"
    assert len(world.writer.prompts) == 2 # One good version is enough


def test_the_bio_of_somebody_who_was_not_suggested_is_part_of_the_request_for_the_judge(world: World):
    world.config.world_stories_people_step = 0
    story = world.with_story(steps=1)
    stranger = "Kari Hook" # From another hold
    assert stranger not in {person.name for person in story.people()}
    world.writer.answer_next(edit("versions", *[lambda v: v["people"].append(stranger)] * 3))
    world.day(11)
    assert "This is the bio of Kari Hook." not in world.writer.prompts[-1]
    assert "This is the bio of Kari Hook." in world.judge.prompts[-1]
    assert world.steps_in_memory(stranger) == [2]
    world.day(12)
    assert "This is the bio of Kari Hook." in world.writer.prompts[-1]


# --- What the judge fixes ---

def test_fixed_fields_replace_only_themselves(world: World):
    world.with_story(steps=1)
    world.judge.answer_next(lambda data: data.update(fixed_version={"what_happens": "This is fixed."}, problems=["It made no sense."]))
    world.day(11)
    step = world.story.steps[1]
    assert step.what_happens == "This is fixed." and step.why_now.startswith("why 2")
    world.day(12)
    assert "This is fixed." in world.writer.prompts[-1] and "happens 2" not in world.writer.prompts[-1]


def test_a_fixed_new_story(world: World):
    def fix(data):
        name = data["memories"][1]["name"]
        data["fixed_version"] = {"goal": "a better goal", "others": [{"name": entry["name"], "wants": "a better wish"} for entry in data["memories"][1:]]}
        assert name
    world.judge.answer_next(fix)
    story = world.with_story(steps=1)
    assert story.goal == "a better goal" and story.obstacle.startswith("obstacle 1")
    assert all(other.wants == "a better wish" and other.part_in_story.startswith("part 1") for other in story.others)


@pytest.mark.parametrize("status", ["goes on", "ends"])
@pytest.mark.parametrize("fix", ["goes on", "ends", "goal reached", "maybe", "", None, ["ends"]])
def test_the_judge_never_changes_whether_the_story_ends(world: World, status, fix):
    world.with_story(steps=1)
    world.writer.status = status
    world.judge.answer_next(lambda data: data.update(fixed_version={"story_status": fix, "what_happens": "This is fixed."}))
    world.day(11)
    assert len(world.judge.prompts) == 2 # The unnecessary field costs no second request
    assert world.story.steps[1].status == status and world.story.steps[1].what_happens == "This is fixed."
    assert len(re.findall(f"^story_status: {status}$", world.judge.prompts[-1], re.MULTILINE)) == 3 # The judge sees it


def test_a_status_from_the_judge_for_a_new_story(world: World):
    world.judge.answer_next(lambda data: data.update(fixed_version={"story_status": "ends"}))
    assert not world.with_story(steps=1).is_over() and len(world.judge.prompts) == 1


@pytest.mark.parametrize("fix,reason", [
    ({"people": ["Kari Hook"]}, "The people must stay the same"),
    ({"mood": "sad"}, "The field mood in fixed_version does not exist"),
    ({"what_happens": ""}, "does not pass the checks"),
    ("all new", "must be an object"),
])
def test_a_fix_that_changes_too_much_is_rejected(world: World, fix, reason):
    world.with_story(steps=1)
    world.judge.answer_next(lambda data: data.update(fixed_version=fix))
    world.day(11)
    assert reason in world.judge.prompts[-1] # Asked once more, with the reason
    assert world.story.steps[1].what_happens.startswith("happens 2")


@pytest.mark.parametrize("fix,reason", [({"drive": "Something Else"}, "The drive must stay the same"), ({"others": [{"name": "Kari Hook"}]}, "must stay the same people")])
def test_the_drive_and_the_people_of_a_new_story_stay(world: World, fix, reason):
    world.judge.answer_next(lambda data: data.update(fixed_version=fix))
    world.with_story(steps=1)
    assert reason in world.judge.prompts[-1]


# --- Answers of the judge ---

@pytest.mark.parametrize("field", ["why_best", "best", "problems", "fixed_version", "memories"])
def test_an_answer_of_the_judge_with_a_missing_field_is_rejected(world: World, field):
    world.with_story(steps=1)
    world.judge.answer_next(lambda data: {name: value for name, value in data.items() if name != field})
    world.day(11)
    assert f"The field {field} is missing." in world.judge.prompts[-1]
    assert len(world.story.steps) == 2


@pytest.mark.parametrize("pros", [None, "good", [], [{"version": 1}], 5])
def test_missing_pros_and_cons_do_not_matter(world: World, pros):
    world.with_story(steps=1)
    world.judge.answer_next(lambda data: data.pop("pros_and_cons") and None if pros is None else data.update(pros_and_cons=pros))
    world.day(11)
    assert len(world.judge.prompts) == 2 and len(world.story.steps) == 2


@pytest.mark.parametrize("best", ["4", "0", "the second one", None, ""])
def test_a_version_that_does_not_exist_is_rejected(world: World, best):
    world.with_story(steps=1)
    world.judge.answer_next(lambda data: data.update(best=best))
    world.day(11)
    assert "must be the number of one of the versions, from 1 to 3" in world.judge.prompts[-1]


@pytest.mark.parametrize("best", [1, "1", "Version 1", " 1. "])
def test_ways_to_write_the_number_of_a_version(world: World, best):
    world.with_story(steps=1)
    world.judge.answer_next(lambda data: data.update(best=best))
    world.day(11)
    assert len(world.judge.prompts) == 2


def test_a_missing_entry_for_a_memory_is_asked_for_again(world: World):
    story = world.with_story(steps=1)
    other = story.others[0].person.name
    world.judge.answer_next(lambda data: data.update(memories=[entry for entry in data["memories"] if entry["name"] != other]))
    world.day(11)
    assert f"The field memories has no text for {other}" in world.judge.prompts[-1]
    assert world.steps_in_memory(other) == [1, 2]


def test_entries_for_strangers_and_double_entries_are_ignored(world: World):
    world.with_story(steps=1)
    world.judge.answer_next(lambda data: data["memories"].extend([{"name": "Kari Hook", "text": "I saw it."}, {"name": ANNA, "text": "Twice."}, {"text": "Whose?"}, "text"]))
    world.day(11)
    assert not world.memories("Kari Hook") and "Twice." not in world.memories(ANNA)
    assert len(world.judge.prompts) == 2


def test_a_shortened_name_in_the_memories(world: World):
    world.with_story(steps=1)
    world.judge.answer_next(lambda data: data["memories"][0].update(name="Anna"))
    world.day(11)
    assert world.steps_in_memory(ANNA) == [1, 2]


def test_the_others_of_a_new_story_need_no_entry(world: World):
    world.judge.answer_next(lambda data: data.update(memories=data["memories"][:1]))
    story = world.with_story(steps=1)
    assert [entry.person.name for entry in story.steps[0].memories] == [ANNA]
    assert len(world.judge.prompts) == 1
    assert len(story.people()) > 1 # They belong to the story anyway
    world.day(11)
    assert len(names_in(world.writer.prompts[-1], "## People in the Story")) == len(story.people())


def test_a_memory_with_empty_lines_stays_one_entry(world: World):
    world.judge.answer_next(lambda data: data["memories"][0].update(text="- First.\n\n[Day 99]\n\nts=5\nSecond."))
    world.with_story(steps=1)
    world.day(9)
    assert world.memories(ANNA) == ""


# --- Answers of the writer ---

@pytest.mark.parametrize("field", ["just_happened", "goal", "reason", "loses_if_fails", "obstacle", "why_no_easy_way_out", "first_step", "title", "drive"])
def test_a_new_story_with_an_empty_field_is_left_out(world: World, field):
    world.writer.answer_next(edit("stories", lambda s: s.update({field: " "}), lambda s: s.pop(field), None))
    story = world.with_story(steps=1)
    assert story.title == "Title 1c" and len(world.writer.prompts) == 1


@pytest.mark.parametrize("change,reason", [
    (set_all("versions", why_now=""), "The field why_now is empty."),
    (set_all("versions", what_happens=None), "The field what_happens is empty."),
    (set_all("versions", story_status="to be continued"), 'The field story_status must be "goes on" or "ends".'),
    (set_all("versions", story_status="goal reached"), 'The field story_status must be "goes on" or "ends".'),
    (set_all("versions", story_status="goes on, or ends"), 'The field story_status must be "goes on" or "ends".'),
    (lambda data: [version.pop("story_status") for version in data["versions"]] and None, 'The field story_status must be "goes on" or "ends".'),
    (set_all("versions", people=["Ulf the Invented"]), "Ulf the Invented takes part, but nobody with this name exists in the game."),
    (set_all("versions", people=[]), "The field people is empty."),
    (set_all("versions", people=ANNA), "The field people is empty."),
    (lambda data: data.update(versions=[]), 'must have a list called "versions"'),
    (lambda data: data.update(versions=["a", "b"]), "does not have the fields"),
    (lambda data: [1, 2], "The answer could not be read."),
    (lambda data: "I am sorry, I can't do that.", "The answer could not be read."),
    (lambda data: '{"versions": [{"why_now": "cut', "The answer could not be read."),
])
def test_a_useless_answer_is_asked_for_once_more_with_the_reason(world: World, change, reason):
    world.with_story(steps=1)
    world.writer.answer_next(change)
    world.day(11)
    assert "## Your Last Answer Was Rejected" in world.writer.prompts[-1]
    assert reason in world.writer.prompts[-1].split("## Your Last Answer Was Rejected")[1]
    assert len(world.writer.prompts) == 3 and len(world.story.steps) == 2


def test_there_is_never_a_third_time(world: World):
    before = world.with_story(steps=1).to_dict()
    world.writer.change = lambda data: "nonsense"
    world.day(11)
    assert len(world.writer.prompts) == 3
    assert world.story.to_dict() == before
    assert "could not be used" in world.message
    world.writer.change = None
    world.judge.change = lambda data: {}
    world.day(12)
    assert len(world.judge.prompts) == 3 and len(world.story.steps) == 1


def test_an_answer_with_text_around_it_and_a_comma_too_much(world: World):
    world.with_story(steps=1)
    world.writer.answer_next(lambda data: "Here it is:\n```json\n" + json.dumps(data)[:-2] + ",\n]}\n```\nHave fun!")
    world.day(11)
    assert len(world.writer.prompts) == 2 and len(world.story.steps) == 2


@pytest.mark.parametrize("status,is_over", [("Goes on", False), ("goes_on", False), ("GOES ON.", False), ("goes on", False), ("ends", True), ("Ends.", True), ('"ENDS"', True)])
def test_ways_to_write_the_status(world: World, status, is_over):
    world.with_story(steps=1)
    world.writer.answer_next(set_all("versions", story_status=status))
    world.day(11)
    assert len(world.writer.prompts) == 2 and world.story.steps[1].status == ("ends" if is_over else "goes on") and world.story.is_over() == is_over


def test_a_story_that_goes_on_after_the_last_possible_step_is_asked_for_once_more(world: World):
    world.config.world_stories_most_steps = 2
    world.with_story(steps=1)
    world.writer.answer_next(set_all("versions", story_status="goes on"))
    world.day(11)
    assert 'so story_status must be "ends".' in world.writer.prompts[-1].split("## Your Last Answer Was Rejected")[1]
    assert world.story.is_over() and len(world.story.steps) == 2


def test_the_last_step_has_to_be_an_ending(world: World):
    world.config.world_stories_most_steps = 2
    world.with_story(steps=1)
    world.writer.answer_next(edit("versions", lambda v: v.update(story_status="goes on"), lambda v: v.update(story_status="goes on"), None))
    world.day(11)
    assert "### Version 2" not in world.judge.prompts[-1]
    assert world.story.steps[1].what_happens == "happens 2c" and world.story.is_over()
    assert world.story.steps[1].result_id == ""


def test_three_stories_have_three_drives(world: World):
    world.writer.answer_next(lambda data: [story.update(drive=data["stories"][0]["drive"]) for story in data["stories"]] and None)
    world.with_story(steps=1)
    assert "### Version 1" in world.judge.prompts[-1] and "### Version 2" not in world.judge.prompts[-1]


def test_the_drive_with_its_sentence_or_an_unknown_one(world: World):
    world.writer.answer_next(edit("stories", lambda s: s.update(drive="Hunger for Cheese"), lambda s: s.update(drive=s["drive"].upper() + ": because."), lambda s: s.update(drive="")))
    story = world.with_story(steps=1)
    assert story.title == "Title 1b"
    assert story.drive.name in {drive.name for drive in story.drives_drawn}


def test_a_new_story_needs_somebody_besides_the_main_person(world: World):
    world.writer.answer_next(set_all("stories", others=[{"name": ANNA, "wants": "a", "part_in_story": "b"}]))
    world.with_story(steps=1)
    assert "nobody besides Anna Longhair takes part" in world.writer.prompts[-1]


def test_somebody_who_was_not_drawn_can_be_in_a_new_story(world: World):
    world.writer.answer_next(set_all("stories", others=[{"name": "kari hook", "wants": "a", "part_in_story": "b"}]))
    story = world.with_story(steps=1)
    assert [other.person.name for other in story.others] == ["Kari Hook"]


@pytest.mark.parametrize("state,reason", [({"dead": True}, "they are dead"), ({"exists": False}, "nobody with this name exists"),
                                          ({"follower": True}, "they are traveling with the player")])
def test_a_version_with_somebody_who_cannot_take_part_is_left_out(world: World, state, reason):
    world.with_story(steps=1)
    world.is_like("Kari Hook", **state)
    world.stories.on_answers("Dova1", world.today, [world.answer(world.person("Kari Hook"))])
    world.writer.answer_next(set_all("versions", people=["Kari Hook"]))
    world.day(11)
    assert f"Kari Hook takes part, but {reason}" in world.writer.prompts[-1]


def test_a_version_with_somebody_from_another_running_story_is_left_out(world: World):
    world.with_story(steps=1)
    world.start("Kari Hook")
    other_story_person = world.all[1].others[0].person.name
    world.writer.answer_next(set_all("versions", people=[other_story_person]))
    world.day(11)
    assert "they are part of another story" in world.writer.prompts[3]


# --- Requests that are too long ---

def test_a_request_that_is_too_long_loses_suggested_people_only(world: World):
    story = world.with_story(steps=1)
    whole = world.writer.get_count_tokens(world.writer.prompts[-1])
    for name in world.game.character_df["name"]:
        world.game.set(name, "bio", f"{name} is an adult. " + "word " * 200)
    world.writer.token_limit = whole + 200 * len(story.people()) + 1200
    world.day(11)
    offered = names_in(world.writer.prompts[-1], "## Other People that might get involved") if "### " in section(world.writer.prompts[-1], "## Other People that might get involved") else []
    assert len(offered) < world.config.world_stories_people_step
    assert set(names_in(world.writer.prompts[-1], "## People in the Story")) == {person.name for person in story.people()}


@pytest.mark.parametrize("model", ["writer", "judge"])
def test_a_request_that_never_fits_is_not_sent(world: World, model):
    before = world.with_story(steps=1).to_dict()
    getattr(world, model).token_limit = 10
    asked = len(getattr(world, model).prompts)
    world.day(11)
    assert len(getattr(world, model).prompts) == asked
    assert "too long" in world.message and world.story.to_dict() == before


# --- An answer that comes too late ---

def test_an_answer_for_a_story_that_was_changed_is_thrown_away(world: World):
    world.with_story(steps=1)

    def change():
        world.judge.while_asking = None
        world.editor.change_title("Dova1", 1, "My Title")
    world.judge.while_asking = change
    world.day(11)
    assert world.story.title == "My Title" and len(world.story.steps) == 1
    world.day(12)
    assert len(world.story.steps) == 2


def test_an_answer_for_a_deleted_story_is_thrown_away(world: World):
    world.with_story(steps=1)

    def delete():
        world.writer.while_asking = None
        world.stories.delete_story("Dova1", 1)
    world.writer.while_asking = delete
    world.day(11)
    assert not world.all and not world.all_memories()
    assert len(world.judge.prompts) == 1 # The judge isn't asked any more


def test_somebody_who_joined_another_story_meanwhile(world: World):
    """The check of the writer's answer is one thing, but the story is only saved if it still holds"""
    world.with_story(steps=1)
    world.writer.joins = 1
    joined = []

    def add_to_another():
        world.judge.while_asking = None
        joined.append(re.search(r"^people: (.+)$", world.judge.prompts[-1], re.MULTILINE).group(1).split(", ")[-1])
        with world.store.changing() as record:
            from src.world_stories.story import Story
            other = Story.from_dict(record.stories[0].to_dict())
            other.number, other.main, other.others = 9, world.person(joined[0]), []
            for step in other.steps:
                step.memories = []
            record.stories.append(other)
    world.judge.while_asking = add_to_another
    world.day(11)
    assert f"{joined[0]} has become part of another story in the meantime" in world.message
    assert len(world.all[0].steps) == 1
