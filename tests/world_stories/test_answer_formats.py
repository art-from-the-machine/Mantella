"""The answer formats that follow the prompts of World Stories and World Events, which players can edit: what they need, what else is allowed,
and how an edited one reaches the request"""
import json
import re

import pytest

from src.config.config_loader import ConfigLoader
from src.config.definitions.prompt_definitions import PromptDefinitions
from src.prompt_conditions import apply_conditions, every_version
from src.world_events import event_checker
from src.world_stories import story_checker, story_waiting
from tests.world_events.event_world import EventWorld
from tests.world_stories.story_world import WORLD_ID, World

FORMATS = tuple(PromptDefinitions.ANSWER_FORMAT_FIELDS)
CREATION, STEP, JUDGE, WAITING = (f"world_stories_{kind}_format" for kind in ("creation", "step", "judge", "waiting"))
EVENT, EVENT_JUDGE = "world_events_creation_format", "world_events_judge_format"
FIELDS = [(prompt_type, field) for prompt_type, fields in PromptDefinitions.ANSWER_FORMAT_FIELDS.items() for field in fields]
MEMORY_RULE = "Begin with everything just_happened says, as far as this person was there or knows about it"


@pytest.fixture
def event_world(tmp_path, default_config) -> EventWorld:
    return EventWorld(str(tmp_path), default_config)


def definition(config: ConfigLoader, prompt_type: str):
    return config.definitions.get_config_value_definition(prompt_type)


def problem_with(config: ConfigLoader, prompt_type: str, text: str) -> str | None:
    """What the Prompts tab says about a text. The check before a request has to agree with it"""
    result = definition(config, prompt_type).does_value_cause_error(text)
    try:
        config.prompt_profile_manager.resolve_prompt(prompt_type, text)
        is_refused = False
    except Exception:
        is_refused = True
    assert is_refused == (not result.is_success)
    return None if result.is_success else result.error_message


def without_field(text: str, field: str) -> str:
    return text.replace(f'"{field}"', '"something"')


# --- The built-in texts ---

@pytest.mark.parametrize("prompt_type", FORMATS)
def test_each_format_follows_its_prompt_and_has_no_problem(default_config: ConfigLoader, prompt_type):
    names = [value.identifier for group in default_config.definitions.base_groups if group.identifier == "Prompts" for value in group.value]
    assert names[names.index(prompt_type) - 1] == prompt_type.replace("_format", "_prompt")
    assert problem_with(default_config, prompt_type, definition(default_config, prompt_type).default_value) is None


@pytest.mark.parametrize("prompt_type,needed", [
    (CREATION, ("stories", "drive", "others", *story_checker.OTHER_FIELDS, *story_checker.FORM_FIELDS)),
    (STEP, ("versions", *story_checker.STEP_FIELDS)),
    (JUDGE, (*story_checker.JUDGE_FIELDS, "name", "text", "reason", story_checker.WANTS_TO_TALK, story_checker.DAYS_UNTIL_NEXT)),
    (WAITING, (story_waiting.WAITS, "name", "reason", story_waiting.MEETING_DAY, story_waiting.MEETING_HOUR, story_waiting.WAITING_PLACE)),
    (EVENT, ("events", "drive", "others", *story_checker.OTHER_FIELDS, *event_checker.EVENT_FIELDS)),
    (EVENT_JUDGE, (*story_checker.JUDGE_FIELDS, "name", "text")),
])
def test_every_field_that_mantella_reads_is_needed(prompt_type, needed):
    assert set(PromptDefinitions.ANSWER_FORMAT_FIELDS[prompt_type]) == set(needed)


def test_a_new_story_has_one_more_rule_for_the_memories(world: World):
    world.with_story(steps=3)
    for prompt in world.judge.prompts:
        before_format, answer_format = prompt.split("## Answer Format")
        is_new = prompt is world.judge.prompts[0]
        assert (MEMORY_RULE in answer_format) == is_new and (f"- {MEMORY_RULE}." in before_format) == is_new
        assert "{if" not in prompt and "{end if}" not in prompt
        assert '"text": "what this person experienced from their pov, in the third person and with names, as a whole paragraph' + (f'. {MEMORY_RULE}"' if is_new else '"') in answer_format


def test_the_first_step_written_again_is_a_new_story_as_well(world: World):
    world.with_story(steps=2)
    world.press(world.stories.write_step_again(WORLD_ID, 1, 1))
    world.press(world.stories.write_step_again(WORLD_ID, 1, 1))
    assert [MEMORY_RULE in prompt for prompt in world.judge.prompts] == [True, False, True, True]


def test_no_variable_is_left_in_a_format(world: World):
    world.with_waiting(steps=2)
    for prompt in world.writer.prompts + world.judge.prompts + world.questions:
        assert not re.search(r"\{\w+\}", prompt.split("## Answer Format")[1])


# --- What a player can change ---

@pytest.mark.parametrize("prompt_type,read_prompts", [(CREATION, lambda world: world.writer.prompts[:1]), (STEP, lambda world: world.writer.prompts[1:]),
                                                      (JUDGE, lambda world: world.judge.prompts), (WAITING, lambda world: world.questions)])
def test_a_changed_format_reaches_the_request(world: World, prompt_type, read_prompts):
    text = getattr(world.config, prompt_type).replace("## Answer Format", "## My Format for {language}")
    setattr(world.config, prompt_type, text)
    world.with_waiting(steps=2)
    prompts = world.writer.prompts + world.judge.prompts + world.questions
    changed = [prompt for prompt in prompts if "## My Format for English\n" in prompt]
    assert changed == read_prompts(world) and changed and all("## Answer Format" not in prompt for prompt in changed)


@pytest.mark.parametrize("prompt_type,is_writer", [(EVENT, True), (EVENT_JUDGE, False)])
def test_a_changed_format_of_an_event_reaches_the_request(event_world: EventWorld, prompt_type, is_writer):
    setattr(event_world.config, prompt_type, getattr(event_world.config, prompt_type).replace("## Answer Format", "## My Format"))
    event_world.with_event()
    assert ("## My Format\n" in event_world.writer.prompts[0], "## My Format\n" in event_world.judge.prompts[0]) == (is_writer, not is_writer)


def test_the_format_stays_a_message_of_its_own(world: World):
    seen = []
    ask = world.writer.request_call

    def look(messages, topic_log=None):
        seen.append([str(message["content"]) for message in messages.get_openai_messages()])
        return ask(messages, topic_log)
    world.writer.request_call = look
    world.with_story(steps=2)
    assert all(len(texts) == 2 and texts[1].startswith("## Answer Format\n") and "## Answer Format" not in texts[0] for texts in seen) and len(seen) == 2


@pytest.mark.parametrize("prompt_type,field", FIELDS)
def test_a_missing_field_is_named(default_config: ConfigLoader, prompt_type, field):
    text = without_field(definition(default_config, prompt_type).default_value, field)
    problem = problem_with(default_config, prompt_type, text)
    assert problem and f'The field "{field}" is missing.' in problem


@pytest.mark.parametrize("prompt_type", [JUDGE, EVENT_JUDGE])
def test_the_pros_and_cons_can_be_deleted(default_config: ConfigLoader, prompt_type):
    text = definition(default_config, prompt_type).default_value
    shorter = re.sub(r'\{"pros_and_cons".*?\}\],\n ', "{", text, flags=re.DOTALL)
    assert '{"why_best"' in shorter and "pros" not in shorter
    assert problem_with(default_config, prompt_type, shorter) is None


def test_an_answer_without_the_pros_and_cons(world: World):
    world.judge.change = lambda data: data.pop("pros_and_cons") and None
    assert len(world.with_story(steps=2).steps) == 2 and len(world.judge.prompts) == 2


def test_a_new_field_does_no_harm(world: World):
    world.config.world_stories_step_format = world.config.world_stories_step_format.replace('{"why_now"', '{"weather": "how the sky looks",\n  "why_now"')
    world.with_story(steps=1)
    world.writer.answer_next(lambda data: [version.update(weather="rain") for version in data["versions"]] and None)
    world.day(11)
    assert len(world.story.steps) == 2
    assert '"weather": "how the sky looks"' in world.writer.prompts[-1] and len(world.writer.prompts) == 2 and len(world.judge.prompts) == 2


@pytest.mark.parametrize("prompt_type", FORMATS)
def test_an_unknown_variable_is_refused(default_config: ConfigLoader, prompt_type):
    problem = problem_with(default_config, prompt_type, definition(default_config, prompt_type).default_value + " {weather}")
    assert problem and "{weather}" in problem


@pytest.mark.parametrize("addition", ['{"a name with spaces": "a text"}', "{ language }", "{}", "{", "}", '{"a": {"b": ["c"]}}', "{two words}"])
def test_the_braces_of_the_answer_are_no_variables(default_config: ConfigLoader, addition):
    for prompt_type in FORMATS:
        assert problem_with(default_config, prompt_type, definition(default_config, prompt_type).default_value + "\n" + addition) is None


def test_braces_are_sent_as_they_are(world: World):
    world.config.world_stories_step_format += '\n{"a name with spaces": "a text"} {two words}'
    world.with_story(steps=2)
    assert world.writer.prompts[-1].endswith('{"a name with spaces": "a text"} {two words}')


# --- Conditions ---

def test_a_field_that_is_only_there_in_some_situations(default_config: ConfigLoader):
    text = definition(default_config, JUDGE).default_value
    only_new = text.replace('"best": "the number', '{if new_story}"best": "the number').replace('you picked",\n "problems"', 'you picked",{end if}\n "problems"')
    assert only_new.count("{if new_story}") == 2
    problem = problem_with(default_config, JUDGE, only_new)
    assert problem and 'The field "best" is only there in some situations.' in problem


def test_a_field_in_every_branch(default_config: ConfigLoader):
    text = definition(default_config, JUDGE).default_value
    both = text.replace('"best": "the number of the version you picked"', '{if new_story}"best": "1, 2 or 3"{else}"best": "the number"{end if}')
    assert both != text and problem_with(default_config, JUDGE, both) is None


def test_a_field_only_for_one_language_model(default_config: ConfigLoader):
    text = definition(default_config, STEP).default_value
    one = text.replace('"why_now"', '{if model has claude}"why_now"{end if}')
    problem = problem_with(default_config, STEP, one)
    assert problem and '"why_now" is only there in some situations' in problem
    assert problem_with(default_config, STEP, text.replace('"why_now"', '{if model has claude}"why_now"{else}"why_now"{end if}')) is None


@pytest.mark.parametrize("prompt_type,condition", [(CREATION, "new_story"), (STEP, "new_story"), (WAITING, "new_story"), (EVENT_JUDGE, "new_story"), (JUDGE, "story_is_over")])
def test_a_condition_of_another_prompt_is_refused(default_config: ConfigLoader, prompt_type, condition):
    assert problem_with(default_config, prompt_type, definition(default_config, prompt_type).default_value + "{if " + condition + "}More.{end if}")


def test_a_condition_without_an_end_is_refused(default_config: ConfigLoader):
    assert problem_with(default_config, JUDGE, definition(default_config, JUDGE).default_value + "{if new_story}More.")


def test_the_condition_after_the_last_step_works_in_the_format(world: World):
    world.config.world_stories_waiting_format += "\n{if story_is_over}The story is over.{else}The story goes on.{end if}"
    world.with_story(steps=5)
    world.day(15)
    assert world.story.is_over()
    assert ["The story is over." in question for question in world.questions] == [False] * 5 + [True]
    assert ["The story goes on." in question for question in world.questions] == [True] * 5 + [False]


def test_every_version_of_a_text():
    text = "a{if x}x{else if y and model has claude}y{else}z{end if}"
    versions = set(every_version(text, {"x", "y"}))
    assert {version for version, _ in versions} == {"ax", "ay", "az"}
    assert {active for version, active in versions if version == "ax"} == {frozenset({"x"}), frozenset({"x", "y"})}
    assert ("ay", frozenset({"y"})) in versions and ("az", frozenset()) in versions
    assert set(every_version("nothing", {"x"})) == {("nothing", frozenset())}
    many = "".join(f"{{if c{number}}}{number} {{end if}}" for number in range(12))
    names = {f"c{number}" for number in range(12)}
    versions = [version for version, _ in every_version(many, names)]
    assert len(versions) == 1 + 12 + 12 + 1 and apply_conditions(many, names, names) in versions and "" in versions


# --- A text that can't be used ---

def test_a_broken_format_costs_no_request_and_says_why(world: World):
    world.with_story(steps=1)
    world.config.world_stories_step_format = without_field(world.config.world_stories_step_format, "why_now")
    requests = world.requests
    world.day(11)
    assert world.requests == requests and len(world.story.steps) == 1
    assert "World Stories: Next Step Answer Format can't be used" in world.message and 'The field "why_now" is missing.' in world.message


def test_a_broken_format_of_the_judge(world: World):
    world.config.world_stories_judge_format = "Just pick one, {name}."
    world.day(10)
    assert not world.all and not world.judge.prompts and "World Stories: Judge Answer Format can't be used" in world.message


# --- Saving, setting back, and prompt profiles ---

@pytest.mark.parametrize("prompt_type", FORMATS)
def test_a_changed_format_is_saved_and_can_be_set_back(tmp_path, prompt_type):
    def start() -> ConfigLoader:
        return ConfigLoader(str(tmp_path), prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))

    def is_saved() -> bool:
        return f"\n{prompt_type} = " in (tmp_path / "config.ini").read_text(encoding="utf-8")
    config = start()
    built_in = definition(config, prompt_type).default_value
    assert getattr(config, prompt_type) == built_in and not is_saved()
    changed = built_in.replace("## Answer Format", "## My Format")
    definition(config, prompt_type).value = changed
    config.update_config_loader_with_changed_config_values()
    assert getattr(config, prompt_type) == changed and is_saved()
    again = start()
    assert getattr(again, prompt_type) == changed
    definition(again, prompt_type).value = built_in
    assert getattr(start(), prompt_type) == built_in and not is_saved()


@pytest.mark.parametrize("prompt_type", FORMATS)
def test_a_prompt_profile_with_a_format_of_its_own(tmp_path, prompt_type):
    config = ConfigLoader(str(tmp_path), prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    built_in, profiles = getattr(config, prompt_type), config.prompt_profile_manager
    is_saved, _ = profiles.save_profile(prompt_type, "Mine", built_in.replace("## Answer Format", "## My Format"))
    assert is_saved and profiles.set_active(prompt_type, "Mine")[0]
    config.notify_prompt_profiles_changed()
    assert getattr(config, prompt_type).startswith("## My Format")
    is_saved, message = profiles.save_profile(prompt_type, "Broken", without_field(built_in, PromptDefinitions.ANSWER_FORMAT_FIELDS[prompt_type][0]))
    assert not is_saved and "is missing" in message
    profiles.set_active(prompt_type, None)
    config.notify_prompt_profiles_changed()
    assert getattr(config, prompt_type) == built_in


@pytest.mark.parametrize("prompt_type", FORMATS)
def test_the_preview_of_a_format(default_config: ConfigLoader, prompt_type):
    profiles = default_config.prompt_profile_manager
    text = definition(default_config, prompt_type).default_value
    for situation in profiles.preview_situation_labels(prompt_type) or [None]:
        preview = str(profiles.preview_text(prompt_type, text, situation))
        has_idea = prompt_type in (CREATION, EVENT) and situation == "Your idea"
        needed = [field for field in PromptDefinitions.ANSWER_FORMAT_FIELDS[prompt_type] if not (has_idea and field == "drive")]
        assert "{if" not in preview and all(f'"{field}"' in preview for field in needed)
        assert ('"drive"' in preview) == (prompt_type in (CREATION, EVENT) and not has_idea)
        assert (MEMORY_RULE in preview) == (str(situation).startswith("A new story") or prompt_type == EVENT_JUDGE) # Every event has a beginning


@pytest.mark.parametrize("prompt_type", [JUDGE, WAITING, EVENT_JUDGE]) # The others only say that the second and the third version have the same fields
def test_the_form_is_readable_json_in_every_situation(default_config: ConfigLoader, prompt_type):
    for text, _ in every_version(definition(default_config, prompt_type).default_value, {"new_story", "story_is_over", "player_idea"}):
        assert json.loads(text[text.index("\n\n{") + 2:])


@pytest.mark.parametrize("prompt_type", [CREATION, EVENT])
def test_the_drive_is_only_needed_without_an_idea(default_config: ConfigLoader, prompt_type):
    text = definition(default_config, prompt_type).default_value
    always, with_an_idea = apply_conditions(text, set(), {"player_idea"}), apply_conditions(text, {"player_idea"}, {"player_idea"})
    assert '"drive"' not in with_an_idea and '"drive"' in always and problem_with(default_config, prompt_type, always) is None # An older text that the player has changed
    only_with_an_idea = always.replace('"drive"', '{if player_idea}"drive"{end if}')
    problem = problem_with(default_config, prompt_type, only_with_an_idea)
    assert problem and 'The field "drive" is only there in some situations.' in problem
