"""The merged built-in prompts reproduce, branch by branch, the 18 prompts they replaced. The old texts are frozen in
tests/prompt_merge_fixtures, as they were before the merge. So is the Memory Prompt from before it got a Director Mode part.
What was added to a branch since is listed in ADDED_SINCE and taken out before comparing"""
from pathlib import Path

import pytest

from src.config.definitions.prompt_definitions import PromptDefinitions as P

FIXTURES = Path(__file__).parent / "prompt_merge_fixtures"
NL_JOIN = "\n"

# (merged prompt, the old prompt it replaces, the conditions that are true in that old prompt's situation)
# The old Game Master NPC prompts always asked for turn thoughts: now only while Turn Thoughts is on (turn_thoughts)
CASES = [
    ("skyrim_game_master_prompt", "skyrim_game_master_prompt", set()),
    ("skyrim_game_master_prompt", "skyrim_game_master_director_prompt", {"director"}),
    ("skyrim_game_master_prompt", "skyrim_shout_game_master_prompt", {"shout"}),
    ("skyrim_game_master_prompt", "skyrim_shout_room_game_master_prompt", {"say_to_room"}),
    ("skyrim_game_master_prompt", "skyrim_npc_event_game_master_prompt", {"npc_event"}),
    ("skyrim_game_master_npc_prompt", "skyrim_game_master_npc_prompt", {"turn_thoughts"}),
    ("skyrim_game_master_npc_prompt", "skyrim_game_master_director_npc_prompt", {"director", "turn_thoughts"}),
    ("skyrim_game_master_npc_prompt", "skyrim_shout_npc_prompt", {"shout", "turn_thoughts"}),
    ("skyrim_game_master_npc_prompt", "skyrim_npc_event_npc_prompt", {"npc_event", "turn_thoughts"}),
    ("skyrim_conversation_event_generator_prompt", "skyrim_conversation_event_generator_prompt", {"talk_event"}),
    ("skyrim_conversation_event_generator_prompt", "skyrim_nearby_event_generator_prompt", {"nearby_event"}),
    ("skyrim_conversation_event_generator_prompt", "skyrim_random_event_generator_prompt", {"random_event"}),
    ("skyrim_game_master_decision_instructions", "skyrim_game_master_decision_instructions", set()),
    ("skyrim_game_master_decision_instructions", "skyrim_game_master_decision_event_instructions", {"after_event"}),
    ("skyrim_game_master_decision_player_criteria", "skyrim_game_master_decision_player_criteria", set()),
    ("skyrim_game_master_decision_player_criteria", "skyrim_game_master_decision_event_player_criteria", {"after_event"}),
    ("skyrim_shout_decision_nearby_criteria", "skyrim_shout_decision_nearby_criteria", {"shout"}),
    ("skyrim_shout_decision_nearby_criteria", "skyrim_shout_decision_nearby_criteria", {"say_to_room"}),
    ("skyrim_shout_decision_nearby_criteria", "skyrim_npc_event_decision_nearby_criteria", {"npc_event"}),
    ("memory_prompt", "memory_prompt", set()),
]


# Added to a merged prompt's branch after the merge: (merged prompt, the old prompt) -> the text added
ACTIONS_SECTION = "\n\n## ACTIONS\n- {actions}" # Every kind of conversation lists the actions (NPC Actions)
ADDED_SINCE = {
    ("skyrim_game_master_npc_prompt", "skyrim_game_master_npc_prompt"): ACTIONS_SECTION,
    ("skyrim_game_master_npc_prompt", "skyrim_npc_event_npc_prompt"): ACTIONS_SECTION,
}


# Changed in a merged prompt's branch after the merge: merged prompt -> (old text, new text)
OLD_EXAMPLE = "Ysolda: Keep your voice down. We're here to close the deal,  we don't want to draw the attention of the town guard.\n"
NEW_EXAMPLE = "Ysolda: The buyer's late. Keep your voice down. The guards are close. Now smile, like we're two old friends out for a walk.\n"
# Written indented in the code, which the AI got until the indentation was removed from the built-in texts: compared line by line, without it
INDENT_REMOVED = {"memory_prompt"}
SUMMARIZE = "Please summarize the conversation into a single paragraph"
CHANGED_SINCE = {
    "memory_prompt": [(SUMMARIZE, "Always keep the promises people made, and their plans to meet.\n" + SUMMARIZE)], # So nobody in a story forgets them
    "skyrim_game_master_npc_prompt": [(OLD_EXAMPLE, NEW_EXAMPLE)], # The reply example, written to show sounds, moods and directions
}
# The brackets line: what happens is sent after "Just now:" or "Meanwhile, nearby:", and the NPCs react to it
OLD_BRACKETS = "  - Actions may be described in brackets like this: (The player picks up an item). These are informational only — do not respond to or include bracketed text.\n"
NEW_BRACKETS = ("  - What happens in the scene is shown in brackets after \"Just now:\", or after \"Meanwhile, nearby:\" when it happens among the "
                "people around. React to it if it matters to {name}, but never repeat it.\n")
# Shout: people who join because of a Nearby or Random Event heard the conversation only from the event on, so the line is gone
JOINED_LATER = "- Someone who joined later heard what was said since {player_name} started speaking up, not what was said before.\n"
# Changed in one old prompt's branch after the merge: (merged prompt, the old prompt) -> [(old text, new text)]
CHANGED_SINCE_IN = {
    ("skyrim_game_master_npc_prompt", "skyrim_game_master_npc_prompt"): [(OLD_BRACKETS, NEW_BRACKETS)],
    ("skyrim_game_master_npc_prompt", "skyrim_shout_npc_prompt"): [(OLD_BRACKETS, NEW_BRACKETS), (JOINED_LATER, "")],
    ("skyrim_game_master_npc_prompt", "skyrim_npc_event_npc_prompt"): [(OLD_BRACKETS, NEW_BRACKETS)],
}
# Rewritten in a merged prompt's branch after the merge, and checked on its own: merged prompt -> ((start, end) in the old text, in the new).
# The turn thoughts and the example, now in {reply_format} under headings (tests/tts/test_voice_tags.py, tests/prompt_profiles/test_reply_format_section.py)
REWRITTEN_SINCE = {
    "skyrim_game_master_npc_prompt": ((NL_JOIN + "- At the very END", "city gates." + NL_JOIN),
                                      (NL_JOIN + "### Turn thoughts", "city gates." + NL_JOIN * 2)),
}


def cut(text: str, start: str, end: str) -> str:
    """*text* without the part from *start* to *end*"""
    first = text.index(start)
    return text[:first] + text[text.index(end, first) + len(end):]


def default(prompt_type: str) -> str:
    return getattr(P, f"get_{prompt_type}_config_value")().default_value


@pytest.mark.parametrize("merged, old, conditions", CASES, ids=[f"{old}-{'+'.join(sorted(c)) or 'none'}" for _m, old, c in CASES])
def test_each_branch_is_the_old_prompt(merged, old, conditions):
    old_text = (FIXTURES / f"{old}.txt").read_text(encoding="utf-8")
    text = P.apply_prompt_conditions(merged, default(merged), conditions)
    for before, after in CHANGED_SINCE.get(merged, []) + CHANGED_SINCE_IN.get((merged, old), []):
        assert old_text.count(before) == 1
        old_text = old_text.replace(before, after)
    added = ADDED_SINCE.get((merged, old))
    if added:
        assert text.count(added) == 1
        text = text.replace(added, "")
    rewritten = REWRITTEN_SINCE.get(merged)
    if rewritten and rewritten[0][0] in old_text:
        old_text, text = cut(old_text, *rewritten[0]), cut(text, *rewritten[1])
    if merged in INDENT_REMOVED:
        text, old_text = (NL_JOIN.join(line.strip() for line in t.splitlines()) for t in (text, old_text))
    assert text == old_text


def test_every_old_prompt_is_covered():
    assert {old for _merged, old, _conditions in CASES} == {path.stem for path in FIXTURES.glob("*.txt")}


@pytest.mark.parametrize("prompt_type", list(P.PROMPT_CONDITIONS))
def test_merged_defaults_pass_their_own_checks(prompt_type):
    of_the_world_tab = {value.identifier: value for value in [*P.get_world_stories_prompt_config_values(), *P.get_world_events_prompt_config_values()]}
    value = of_the_world_tab.get(prompt_type) or getattr(P, f"get_{prompt_type}_config_value")()
    assert value.does_value_cause_error(value.default_value).is_success


def test_director_lines_are_never_alternatives_to_the_kinds_of_conversation():
    """Director in Shout comes later: then 'director' is true together with 'shout'. So the built-in prompts keep director in its own blocks"""
    for prompt_type in ("skyrim_game_master_prompt", "skyrim_game_master_npc_prompt"):
        text = default(prompt_type)
        assert "{else if director}" not in text, prompt_type
        for kind in ("shout", "npc_event", "say_to_room"):
            assert f"{{if director}}\n{{else if {kind}}}" not in text and f"{{if {kind} or director}}" not in text, prompt_type


@pytest.mark.parametrize("prompt_type", ["skyrim_game_master_director_prompt", "skyrim_shout_npc_prompt", "skyrim_nearby_event_generator_prompt",
                                         "skyrim_game_master_decision_event_instructions", "skyrim_npc_event_decision_nearby_criteria"])
def test_absorbed_prompts_are_gone(prompt_type):
    from src.prompt_profile_manager import PromptProfileManager
    assert not PromptProfileManager.is_known_type(prompt_type)
    assert not hasattr(P, f"get_{prompt_type}_config_value")
