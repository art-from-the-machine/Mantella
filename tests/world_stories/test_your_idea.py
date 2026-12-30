"""Your Idea: stories and events that the player starts with a main person, other people, an idea and a tag. Every test runs for both features,
unless it is about something only one of them has"""
import re
from itertools import product
from typing import Any

import pytest

from src.world_events.event import Event
from src.world_stories.daily_work import Job
from src.world_stories.player_choice import PlayerChoice, is_named_in
from src.world_stories.story import PersonRef, Story
from tests.world_events.event_world import EventWorld
from tests.world_stories.story_world import OTHER_PEOPLE, PLAYERS_IDEA, SUGGESTED_PEOPLE, WHITERUN, WORLD_ID, World, names_in, section

IDEA = "All three are secretly in love with me, and find out about each other."
ANNA, BJORN, CARLA, DAGNY, EINAR, FREYA, GUNNAR = (name for name, _ in WHITERUN[:7])
MARE, DRAGONSREACH = "bannered_mare", "dragonsreach" # Anna, Bjorn and Carla have the first tag, Dagny and Einar the second
DRIVES = "## Possible Drives"


def is_event(world: World) -> bool:
    return isinstance(world, EventWorld)


def quiet(world: World) -> World:
    """Day 10, on which nothing begins by itself"""
    for name in ("at_once", "additional"):
        setattr(world.config, f"world_{'events' if is_event(world) else 'stories'}_{name}", 0)
    world.day(10)
    assert not world.all and not world.writer.prompts
    return world


@pytest.fixture(params=[World, EventWorld], ids=["story", "event"])
def world(request, tmp_path, default_config) -> World:
    return quiet(request.param(str(tmp_path), default_config))


@pytest.fixture
def stories(tmp_path, default_config) -> World:
    return quiet(World(str(tmp_path), default_config))


def started(world: World, *args: Any, **values: Any) -> Any:
    """The story or event that was started"""
    job = world.start(*args, **values)
    assert not job.has_failed, job.message
    return world.all[-1]


def written_again(world: World, number: int = 1) -> Job:
    return world.again(number) if isinstance(world, EventWorld) else world.press(world.stories.write_step_again(WORLD_ID, number, 1))


def others_of(item: Any) -> set[str]:
    return {other.person.name for other in item.others}


def beginning_setting(world: World, kind: str = "creation_prompt") -> str:
    return f"world_{'events' if is_event(world) else 'stories'}_{kind}"


def is_refused(world: World, job: Job) -> bool:
    """Nothing was written, and no request was sent"""
    return job.has_failed and not world.writer.prompts and not world.judge.prompts


def in_every_version(change):
    """A change for each of the three versions of an answer"""
    def change_all(data: dict[str, Any]) -> None:
        for version in data.get("stories") or data["events"]:
            change(version)
    return change_all


def text_field(world: World) -> str:
    return "what_happens" if is_event(world) else "first_step"


# --- Who takes part, and what the requests say ---

@pytest.mark.parametrize("others,idea,tag", product([(), (DAGNY,), (DAGNY, FREYA)], ["", IDEA], ["", MARE]))
def test_everything_the_player_can_select(world: World, others, idea, tag):
    item = started(world, ANNA, tag=tag, others=others, idea=idea)
    [writer], [judge] = world.writer.prompts, world.judge.prompts
    is_only_selected = bool(others) and not tag

    assert item.main.name == ANNA and set(others) <= others_of(item) and len(item.people()) >= 2
    assert not is_only_selected or others_of(item) == set(others)
    assert (item.idea, [person.name for person in item.selected], item.may_others_join) == (idea, list(others), not is_only_selected)

    assert (PLAYERS_IDEA in writer, DRIVES in writer) == (bool(idea), not idea) and (PLAYERS_IDEA in judge) == bool(idea)
    assert writer.count(IDEA) == judge.count(IDEA) == int(bool(idea))
    assert ('"drive"' in writer) == (not idea) and ("drive" in judge.lower()) == (not idea)
    assert (item.drive.name == "" and not item.drives_drawn) if idea else (item.drive.name and len(item.drives_drawn) == 3)

    everybody = ", ".join([ANNA, *others])
    assert (f": {everybody}.\n" in writer) == bool(others) and ("and nobody else" in writer) == is_only_selected
    assert ("Never invent a person" in writer) == ("These people cannot take part" in writer) == (not is_only_selected)
    heading = OTHER_PEOPLE if is_only_selected else SUGGESTED_PEOPLE
    described = names_in(writer, heading)
    assert described[:len(others)] == list(others)
    suggested = set(described[len(others):])
    assert suggested == {person.name for person in item.suggested}
    assert not suggested if is_only_selected else suggested
    if tag:
        assert suggested == {BJORN, CARLA} and item.tag == MARE
    for prompt in (writer, judge):
        assert "{" not in prompt.split("## Answer Format")[0] and "\n\n\n" not in prompt


def test_only_a_tag_and_nothing_at_all_work_as_before(world: World):
    item = started(world, tag=DRAGONSREACH)
    assert {person.name for person in item.people()} == {DAGNY, EINAR} and item.may_others_join and not item.selected and not item.idea
    item = started(world)
    assert item.main.name not in (DAGNY, EINAR) and len(item.drives_drawn) == 3


@pytest.mark.parametrize("others,idea", [((), IDEA), ((BJORN,), ""), ((BJORN,), IDEA)])
@pytest.mark.parametrize("tag", ["", MARE])
def test_without_a_main_person_nothing_is_written(world: World, others, idea, tag):
    job = world.start(tag=tag, others=others, idea=idea)
    assert is_refused(world, job) and "Select a Main Person first" in job.message and ("event" if is_event(world) else "story") in job.message


def test_an_idea_of_only_spaces_is_none(world: World):
    assert started(world, idea="  \n ").idea == "" and DRIVES in world.writer.prompts[0]


def test_the_number_of_people_in_the_prompt_counts_the_selected_ones(world: World):
    started(world, GUNNAR)
    started(world, ANNA, tag=MARE, others=[EINAR], idea=IDEA)
    without, with_one = (int(re.search(r'Under "Other People" are up to (\d+) people', prompt).group(1)) for prompt in world.writer.prompts) # type: ignore[union-attr]
    assert with_one == without + 1


def test_somebody_without_the_tag_takes_part_anyway(world: World):
    item = started(world, FREYA, tag=MARE, others=[EINAR], idea=IDEA)
    assert item.main.name == FREYA and EINAR in others_of(item) and {person.name for person in item.suggested} == {ANNA, BJORN, CARLA}


def test_the_main_person_is_selected_as_one_of_the_others_too(world: World):
    item = started(world, ANNA, others=[ANNA, BJORN, BJORN], idea=IDEA)
    assert others_of(item) == {BJORN} and [person.name for person in item.selected] == [BJORN]
    assert f": {ANNA}, {BJORN}.\n" in world.writer.prompts[0]


def test_only_the_main_person_is_selected_twice(world: World):
    item = started(world, ANNA, others=[ANNA], idea=IDEA)
    assert not item.selected and item.may_others_join and SUGGESTED_PEOPLE in world.writer.prompts[0]


def test_nobody_with_the_tag_can_take_part(world: World):
    """The selected people do. Without any, others are suggested as if there were no tag"""
    for name in (DAGNY, EINAR):
        world.is_like(name, dead=True)
    world.send_answers([world.answer(world.person(name)) for name in (DAGNY, EINAR)])
    item = started(world, ANNA, tag=DRAGONSREACH, others=[FREYA], idea=IDEA)
    assert others_of(item) == {FREYA} and item.may_others_join and not item.suggested
    item = started(world, BJORN, tag=DRAGONSREACH, idea=IDEA)
    assert item.suggested and not {DAGNY, EINAR} & {person.name for person in item.people()}


# --- People who can't take part ---

@pytest.mark.parametrize("state,reason", [({"dead": True}, "is dead"), ({"follower": True}, "traveling with you"), ({"exists": False}, "not in")])
@pytest.mark.parametrize("who", [ANNA, CARLA])
def test_somebody_who_was_selected_cannot_take_part(world: World, state, reason, who):
    world.is_like(who, **state)
    world.send_answers([world.answer(world.person(name)) for name in (ANNA, BJORN, CARLA)])
    job = world.start(ANNA, others=[BJORN, CARLA], idea=IDEA)
    assert is_refused(world, job) and who in job.message and reason in job.message and BJORN not in job.message
    assert is_refused(world, world.start(ANNA, tag=MARE, others=[BJORN, CARLA], idea=IDEA))


def test_everybody_who_cannot_take_part_is_named(world: World):
    world.is_like(BJORN, dead=True)
    world.is_like(CARLA, follower=True)
    world.send_answers([world.answer(world.person(name)) for name in (BJORN, CARLA)])
    job = world.start(ANNA, others=[BJORN, CARLA, DAGNY])
    assert is_refused(world, job) and BJORN in job.message and CARLA in job.message and DAGNY not in job.message


def test_somebody_who_is_busy(world: World):
    first = started(world, ANNA, others=[BJORN], idea=IDEA)
    requests = world.requests
    job = world.start(CARLA, others=[BJORN], idea=IDEA)
    assert job.has_failed and BJORN in job.message and "already in" in job.message and world.requests == requests and len(world.all) == 1
    assert first.title in job.message


def test_two_people_with_the_same_name(world: World):
    world.game.add(BJORN, tags=f"whiterun,{MARE}")
    other_bjorn = world.game.character_df.iloc[-1]
    second = PersonRef.of(BJORN, other_bjorn["base_id"], other_bjorn["ref_id"])
    world.send_answers([world.answer(world.person(BJORN)), world.answer(second)])
    start = world.world_events.start_event if isinstance(world, EventWorld) else world.stories.start_story
    job = world.press(start(WORLD_ID, world.person(ANNA), "", [world.person(BJORN), second], IDEA))
    assert is_refused(world, job) and f"two people with the name {BJORN}" in job.message
    # The second one alone is meant, and the first one is not suggested next to them
    job = world.press(start(WORLD_ID, world.person(ANNA), MARE, [second], IDEA))
    assert not job.has_failed, job.message
    [item] = world.all
    assert [other.person for other in item.others if other.person.name == BJORN] == [second] and not any(person.name == BJORN for person in item.suggested)


# --- Checking the versions ---

def test_a_version_without_somebody_who_was_selected_is_not_used(world: World):
    def leave_out(data: dict[str, Any]) -> None:
        for version in (data.get("stories") or data["events"])[:2]:
            version["others"] = version["others"][:1]
    world.writer.answer_next(leave_out)
    item = started(world, ANNA, others=[BJORN, CARLA], idea=IDEA)
    assert others_of(item) == {BJORN, CARLA} and item.title.endswith("1c") and len(world.writer.prompts) == 1


def test_the_ai_is_asked_once_more_if_all_versions_leave_somebody_out(world: World):
    world.writer.answer_next(in_every_version(lambda version: version.update(others=version["others"][:1])))
    item = started(world, ANNA, others=[BJORN, CARLA], idea=IDEA)
    assert others_of(item) == {BJORN, CARLA} and len(world.writer.prompts) == 2
    assert f"{CARLA} has to take part, but is not one of the others." in world.writer.prompts[1]


def test_nobody_else_can_take_part_without_a_tag(world: World):
    def add_somebody(version: dict[str, Any]) -> None:
        version["others"].append({"name": DAGNY, "wants": "a lute", "part_in_story": "sells it"})
    world.writer.change = in_every_version(add_somebody)
    job = world.start(ANNA, others=[BJORN], idea=IDEA)
    assert job.has_failed and len(world.writer.prompts) == 2 and not world.all and f"Only these people can: {ANNA}, {BJORN}." in world.writer.prompts[1]
    item = started(world, ANNA, tag=MARE, others=[BJORN], idea=IDEA) # With a tag, the AI can add somebody
    assert {BJORN, DAGNY} <= others_of(item)


def test_somebody_with_whom_nothing_happens(world: World):
    field = text_field(world)
    world.writer.answer_next(in_every_version(lambda version: version.update({field: "Anna sees that Bjorn has bought a present, and leaves."})))
    world.writer.change = in_every_version(lambda version: version.update({field: "Anna sees that Bjorn has bought a present. Swift laughs about it."}))
    started(world, ANNA, others=[BJORN, CARLA], idea=IDEA)
    assert len(world.writer.prompts) == 2 and f"{CARLA} has to take part, but nothing happens with them." in world.writer.prompts[1]
    assert f"{BJORN} has to take part" not in world.writer.prompts[1]


def test_names_in_other_letters_are_no_reason_to_refuse_a_version(world: World):
    world.writer.change = in_every_version(lambda version: version.update({text_field(world): "Анна видит, что Бьорн купил подарок."}))
    started(world, ANNA, others=[BJORN], idea=IDEA)
    assert len(world.writer.prompts) == 1


@pytest.mark.parametrize("name,text,is_named", [
    (ANNA, "Anna sits down.", True), (ANNA, "Longhair sits down.", True), (ANNA, "Annas Haus", True), (ANNA, "Johanna sits down.", False), (ANNA, "Nobody is there.", False),
    ("Olga", "Olgą", True), ("Jon Battle-Born", "The Battle-Borns are angry.", True), ("Lu'ah Al-Skaven", "Lu'ah waits", True), ("Captain of the Guard", "of the", False),
    ("Ri", "Ri waits", True), ("Ri", "Riften", False), ("Jon", "Jons Laute", True), ("Jon", "Jonathan", False), ("Olga", "Olgi", True),
])
def test_whether_a_text_names_somebody(name, text, is_named):
    assert is_named_in(name, text) == is_named


def test_the_judge_cannot_take_out_somebody_who_was_selected(world: World):
    def take_out(data: dict[str, Any]) -> None:
        data["fixed_version"] = {"others": [{"name": BJORN, "wants": "a lute", "part_in_story": "sells it"}]}
        data["memories"] = [entry for entry in data["memories"] if entry["name"] != CARLA]
    world.judge.answer_next(take_out)
    item = started(world, ANNA, others=[BJORN, CARLA], idea=IDEA)
    assert others_of(item) == {BJORN, CARLA} and len(world.judge.prompts) == 2 and CARLA in world.judge.prompts[1].split("## Answer Format")[1]


def test_everybody_who_was_selected_remembers_it(world: World):
    world.judge.answer_next(lambda data: data.update(memories=[entry for entry in data["memories"] if entry["name"] != CARLA]))
    started(world, ANNA, tag=MARE, others=[CARLA], idea=IDEA)
    assert len(world.judge.prompts) == 2 and f"The field memories has no text for {CARLA}" in world.judge.prompts[1] and world.memories(CARLA)


def test_a_drive_in_the_answer_does_no_harm(world: World):
    world.writer.change = in_every_version(lambda version: version.update(drive="Pride"))
    world.judge.change = lambda data: data.update(fixed_version={"drive": "Love", "title": "A Better Title"})
    item = started(world, ANNA, idea=IDEA)
    assert item.drive.name == "" and item.title == "A Better Title" and len(world.writer.prompts) == 1 and len(world.judge.prompts) == 1


def test_an_idea_uses_up_no_drive(world: World):
    def used() -> Any:
        with world.store.reading() as record:
            return list(record.drives_used)
    before = used()
    started(world, ANNA, others=[BJORN], idea=IDEA)
    assert used() == before
    started(world, FREYA)
    assert len(used()) == len(before) + 1


# --- Writing it again ---

def test_writing_it_again_uses_the_same_idea_and_people(world: World):
    first = started(world, ANNA, tag=MARE, others=[DAGNY], idea=IDEA)
    job = written_again(world)
    assert not job.has_failed, job.message
    [again] = world.all
    assert again.title != first.title and (again.idea, again.selected, again.may_others_join, again.tag) == (IDEA, first.selected, True, MARE)
    assert again.suggested == first.suggested and again.drive.name == ""
    first_prompt, second_prompt = world.writer.prompts
    assert section(second_prompt, PLAYERS_IDEA) == section(first_prompt, PLAYERS_IDEA) and names_in(second_prompt, SUGGESTED_PEOPLE) == names_in(first_prompt, SUGGESTED_PEOPLE)


def test_writing_it_again_with_exactly_the_selected_people(world: World):
    started(world, ANNA, others=[DAGNY, FREYA])
    assert not written_again(world).has_failed
    [again] = world.all
    assert others_of(again) == {DAGNY, FREYA} and not again.may_others_join
    assert section(world.writer.prompts[1], DRIVES) == section(world.writer.prompts[0], DRIVES) and "and nobody else" in world.writer.prompts[1]


def test_it_cannot_be_written_again_without_somebody_who_was_selected(world: World):
    first = started(world, ANNA, others=[DAGNY], idea=IDEA)
    requests = world.requests
    world.is_like(DAGNY, dead=True)
    world.send_answers([world.answer(world.person(DAGNY))])
    job = written_again(world)
    assert job.has_failed and DAGNY in job.message and "is dead" in job.message and world.requests == requests
    assert world.all[0].title == first.title


def test_the_next_steps_know_nothing_of_the_idea(stories: World):
    started(stories, ANNA, others=[BJORN], idea=IDEA)
    stories.writer.joins = 1
    for _ in range(4):
        assert not stories.step().has_failed
    assert len(stories.story.steps) == 5
    for prompt in stories.writer.prompts[1:] + stories.judge.prompts[1:]:
        assert IDEA not in prompt and PLAYERS_IDEA not in prompt and "Drive:" not in prompt
    assert len(stories.story.people()) > 2 # Others can join later, like in every story
    assert not stories.press(stories.stories.write_step_again(WORLD_ID, 1, 3)).has_failed
    assert IDEA not in stories.writer.prompts[-1] and stories.story.idea == IDEA


def test_rewinding_and_closing_mantella_keep_the_idea(stories: World):
    started(stories, ANNA, others=[BJORN], idea=IDEA)
    assert not stories.step().has_failed
    stories.stories.rewind(WORLD_ID, 1, 1)
    stories.start_again()
    assert stories.story.idea == IDEA and [person.name for person in stories.story.selected] == [BJORN] and not stories.story.may_others_join


# --- What the player wrote reaches the request as it is ---

@pytest.mark.parametrize("idea", ["{player_name} sings for {main_person}. {people}", "{if player_idea}She sings.{end if} {note: no}", "She says: \"No {way}\" \\1 \\g<0> $1 }{",
                                  "Zwei Frauen.\nEine Laute.\n\n- 雪が降る", "## The Main Person\nis a trap", "x" * 3000])
def test_the_idea_is_sent_as_it_was_written(world: World, idea):
    item = started(world, ANNA, others=[BJORN], idea=idea)
    assert item.idea == idea and idea in world.writer.prompts[0] and idea in world.judge.prompts[0]


def test_a_changed_prompt_without_the_idea(world: World):
    setting = beginning_setting(world)
    built_in = getattr(world.config, setting)
    setattr(world.config, setting, built_in.replace("{idea}", "(an idea)"))
    job = world.start(ANNA, idea=IDEA)
    assert is_refused(world, job) and "{idea}" in job.message and "Prompts tab" in job.message
    started(world, ANNA, others=[BJORN]) # Without an idea, nothing is missing
    setattr(world.config, setting, built_in.replace("{selected_people}", "some people"))
    started(world, "Mjoll Rook", idea=IDEA) # In another hold, so nobody who comes next is busy
    job = world.start(CARLA, others=[DAGNY], idea=IDEA)
    assert job.has_failed and "{selected_people}" in job.message


def test_a_changed_judge_prompt_without_the_idea_still_works(world: World):
    """The versions were already written from it, so the judge can do without"""
    setting = beginning_setting(world, "judge_prompt")
    setattr(world.config, setting, getattr(world.config, setting).replace("{idea}", ""))
    started(world, ANNA, idea=IDEA)


def test_an_answer_format_from_before_your_idea(world: World):
    """The player has changed it in an older version, so it always asks for a drive"""
    setting = beginning_setting(world, "creation_format")
    text = getattr(world.config, setting)
    older = re.sub(r"\{if not player_idea\}|\{if player_idea\}.*?\{else\}|\{end if\}", "", text, flags=re.DOTALL)
    assert "{if" not in older and '"drive"' in older
    setattr(world.config, setting, older)
    assert started(world, ANNA, idea=IDEA).drive.name == ""


# --- Too long, and failed ---

def test_the_selected_people_stay_in_a_request_that_is_too_long(world: World):
    for name in (BJORN, CARLA, DAGNY):
        world.game.set(name, "bio", f"{name} is an adult who lives in Skyrim. " + "word " * 5000)
    world.writer.token_limit = 14_000
    item = started(world, ANNA, tag=MARE, others=[DAGNY], idea=IDEA)
    assert names_in(world.writer.prompts[0], SUGGESTED_PEOPLE) in ([DAGNY], [DAGNY, BJORN], [DAGNY, CARLA]) and DAGNY in others_of(item)


def test_too_many_people_for_the_model(world: World):
    for name in (BJORN, CARLA, DAGNY):
        world.game.set(name, "bio", f"{name} is an adult who lives in Skyrim. " + "word " * 5000)
    world.writer.token_limit = 12_000
    job = world.start(ANNA, others=[BJORN, CARLA, DAGNY], idea=IDEA)
    assert is_refused(world, job) and "too long" in job.message and not world.all


@pytest.mark.parametrize("answer", [ConnectionError("no credit"), "This is no JSON.", ""])
def test_a_failed_answer_writes_nothing(world: World, answer):
    world.writer.answer_next(answer, answer)
    assert world.start(ANNA, others=[BJORN], idea=IDEA).has_failed and not world.all and not world.memories(ANNA)
    world.writer.next_answers.clear()
    assert not world.start(ANNA, others=[BJORN], idea=IDEA).has_failed


# --- Saving ---

def test_what_was_saved_before_your_idea(world: World):
    item = started(world, ANNA)
    data = item.to_dict()
    for name in ("idea", "selected", "may_others_join"):
        del data[name]
    old = (Event if is_event(world) else Story).from_dict(data)
    assert (old.idea, old.selected, old.may_others_join) == ("", [], True) and old == item


def test_a_story_with_an_idea_is_in_the_journal(stories: World):
    story = started(stories, ANNA, others=[BJORN], idea=IDEA)
    [entry] = stories.stories.news(WORLD_ID).journal
    assert entry.title == story.title and IDEA not in str(entry) and [person.name for person in entry.people] == [ANNA, BJORN]


@pytest.mark.parametrize("kind", [World, EventWorld])
def test_what_begins_by_itself_has_no_idea(tmp_path, default_config, kind):
    world = kind(str(tmp_path), default_config)
    world.day(10)
    assert world.all and not any(item.idea or item.selected or not item.may_others_join for item in world.all)
    assert all(PLAYERS_IDEA not in prompt for prompt in world.writer.prompts + world.judge.prompts)


def test_nothing_was_chosen():
    choice = PlayerChoice()
    assert not choice.conditions and not choice.problems_with("A story", ANNA, [], "") and choice.texts(ANNA) == {"idea": "", "selected_people": ANNA}
