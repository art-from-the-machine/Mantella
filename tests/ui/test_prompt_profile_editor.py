import gradio as gr

from src.config.config_loader import ConfigLoader
from src.config.definitions.game_definitions import GameEnum
from src.config.types.config_value_group import ConfigValueGroup
from src.prompt_profile_manager import PromptProfileManager
from src.ui.settings_ui_constructor import PREVIEW_TEXT_LABEL, SettingsUIConstructor
from tests.only_this_pc import only_this_pc # noqa: F401 (no test here may reach a language model)


def test_the_editor_opens_on_the_prompt_in_use(tmp_path):
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    config.definitions.get_config_value_definition("memory_prompt").value = "Edited on the Prompts tab for {name}."
    with gr.Blocks() as demo:
        SettingsUIConstructor(config).render_prompt_profile_editor(ConfigValueGroup("prompt_profiles", "Prompt Profiles", "", []))
    classic, default = PromptProfileManager.CLASSIC_LABEL, PromptProfileManager.DEFAULT_LABEL

    _about, _variables, edit, name, text, _error, active, _status = _handler(demo, "on_type_change")("Memory Prompt")

    assert edit["choices"] == [classic, default] and edit["value"] == classic and name == classic
    assert text["value"] == "Edited on the Prompts tab for {name}." and text["interactive"] is True
    assert active["choices"] == [classic, default] and active["value"] == classic
    assert not any(isinstance(b, gr.Button) and b.value == "Load from Prompts tab" for b in demo.blocks.values())


def test_default_shows_the_built_in_text_and_cant_be_typed_in(tmp_path):
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    with gr.Blocks() as demo:
        SettingsUIConstructor(config).render_prompt_profile_editor(ConfigValueGroup("prompt_profiles", "Prompt Profiles", "", []))
    name, text, _error = _handler(demo, "on_edit_change")("Memory Prompt", PromptProfileManager.DEFAULT_LABEL)
    assert name == PromptProfileManager.DEFAULT_LABEL
    assert text["value"] == config.definitions.get_config_value_definition("memory_prompt").default_value
    assert text["interactive"] is False


def test_activating_default_reaches_the_next_request(tmp_path):
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    setting = config.definitions.get_config_value_definition("memory_prompt")
    setting.value = "Edited on the Prompts tab for {name}."
    with gr.Blocks() as demo:
        SettingsUIConstructor(config).render_prompt_profile_editor(ConfigValueGroup("prompt_profiles", "Prompt Profiles", "", []))
    _handler(demo, "on_active_change")("Memory Prompt", PromptProfileManager.DEFAULT_LABEL)
    assert config.memory_prompt == setting.default_value
    _handler(demo, "on_active_change")("Memory Prompt", PromptProfileManager.CLASSIC_LABEL)
    assert config.memory_prompt == "Edited on the Prompts tab for {name}."


def _prompts_page(config):
    from src.ui.settings_ui_constructor import DEPRECATED_LAYOUT
    groups = config.definitions.base_groups
    prompts = next(group for group in groups if group.name == "Prompts")
    profiles = next(group for group in groups if getattr(group, "page", None) == "Prompts")
    with gr.Blocks() as demo:
        SettingsUIConstructor(config).render_prompts_page(prompts, profiles)
    switch = next(b for b in demo.blocks.values() if isinstance(b, gr.Radio) and DEPRECATED_LAYOUT in [c[1] for c in b.choices])
    return demo, switch


def test_the_prompts_tab_opens_on_the_profiles_and_remembers_the_layout(tmp_path):
    from src.ui.settings_ui_constructor import DEPRECATED_LAYOUT, PROFILES_LAYOUT
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    demo, switch = _prompts_page(config)
    assert switch.value == PROFILES_LAYOUT

    profiles, deprecated, *_boxes = _handler(demo, "on_switch")(DEPRECATED_LAYOUT)

    assert profiles["visible"] is False and deprecated["visible"] is True
    assert config.shows_deprecated_prompts_tab() is True
    assert config.has_any_config_value_changed is False # not a change for the next request
    _demo, switch = _prompts_page(ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json")))
    assert switch.value == DEPRECATED_LAYOUT


def test_a_prompt_saved_in_one_layout_shows_in_the_other(tmp_path):
    from src.ui.settings_ui_constructor import DEPRECATED_LAYOUT, PROFILES_LAYOUT
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    demo, _switch = _prompts_page(config)
    label = PromptProfileManager.CLASSIC_LABEL
    assert config.prompt_profile_manager.save_from_editor("memory_prompt", label, label, "Saved in the profiles for {name}.")[0]

    _profiles, _deprecated, *boxes = _handler(demo, "on_switch")(DEPRECATED_LAYOUT)
    assert any(box.get("value") == "Saved in the profiles for {name}." for box in boxes)

    config.definitions.get_config_value_definition("memory_prompt").value = "Typed in the deprecated layout for {name}."
    outputs = _handler(demo, "on_profiles_shown")(PROFILES_LAYOUT, "Memory Prompt")
    assert outputs[4]["value"] == "Typed in the deprecated layout for {name}."


def test_reopening_the_page_shows_the_layout_and_texts_saved_since_mantella_started(tmp_path):
    from src.ui.settings_ui_constructor import DEPRECATED_LAYOUT
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    demo, switch = _prompts_page(config) # built once, when Mantella starts
    load = next(d for d in demo.fns if getattr(d.fn, "__name__", "") == "on_page_load")
    assert load.targets[0][1] == "load"
    assert not any(target[0] == switch._id and target[1] == "change" for d in demo.fns for target in d.targets) # the load sets it
    label = PromptProfileManager.CLASSIC_LABEL
    assert config.prompt_profile_manager.save_from_editor("skyrim_prompt", label, label, "Saved after the start, {name}.")[0]
    config.save_shows_deprecated_prompts_tab(True)

    layout, profiles, deprecated, *rest = load.fn("Skyrim Prompt")

    assert layout["value"] == DEPRECATED_LAYOUT and profiles["visible"] is False and deprecated["visible"] is True
    assert any(update.get("value") == "Saved after the start, {name}." for update in rest[:-8]) # the deprecated layout's box
    assert rest[-8:][4]["value"] == "Saved after the start, {name}." # the profile editor's Prompt text


def _handler(demo, name):
    return next(d.fn for d in demo.fns if getattr(d.fn, "__name__", "") == name)


def test_preview_shows_a_merged_prompt_as_one_situation(tmp_path):
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    constructor = SettingsUIConstructor(config)
    with gr.Blocks() as demo:
        constructor.render_prompt_profile_editor(ConfigValueGroup("prompt_profiles", "Prompt Profiles", "", []))
    refresh = _handler(demo, "refresh_preview")
    text = "Start\n{if shout}\nShouting {nearby}\n{else if npc_event}\nWatching\n{else}\nGroup\n{end if}\nEnd"
    assert refresh("Skyrim Game Master Prompt", text, "Shout", "") == "Start\nShouting {nearby}\nEnd"
    assert refresh("Skyrim Game Master Prompt", text, "Watching an NPC Event", "") == "Start\nWatching\nEnd"
    assert refresh("Skyrim Game Master Prompt", text, "Group conversation", "") == "Start\nGroup\nEnd"
    assert refresh("Skyrim Game Master Prompt", "{if shout}A", "Shout", "") == "No preview: {if shout} has no matching {end if}."


def test_your_current_settings_follows_the_settings_on_the_page(tmp_path):
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    setting = config.definitions.get_config_value_definition
    setting("multi_conversation_director_mode").value = False
    setting("tts_service").value = "Inworld"
    setting("inworld_audio_tags").value = False
    setting("inworld_directions").value = False
    constructor = SettingsUIConstructor(config)
    with gr.Blocks() as demo:
        constructor.render_prompt_profile_editor(ConfigValueGroup("prompt_profiles", "Prompt Profiles", "", []))
    refresh = _handler(demo, "refresh_preview")
    current = PromptProfileManager.CURRENT_SETTINGS_LABEL
    text = "{if director}\nD\n{end if}\n{if audio_tags}\nSounds\n{end if}\nEnd"
    assert refresh("Skyrim Game Master NPC Prompt", text, current, "") == "End"
    # Changed on the page, not yet loaded by a request from the game: the preview shows it right away
    setting("multi_conversation_director_mode").value = True
    setting("inworld_audio_tags").value = True
    assert refresh("Skyrim Game Master NPC Prompt", text, current, "") == "D\nSounds\nEnd"


def test_your_current_model_is_the_model_each_prompt_goes_to_with_the_settings_on_the_page(tmp_path):
    from src.ui.settings_ui_constructor import PREVIEW_CURRENT_MODEL, PREVIEW_EVERY_MODEL
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    setting = config.definitions.get_config_value_definition
    setting("model").value = "anthropic/claude-sonnet-4.5"
    setting("summary_model").value = "deepseek/deepseek-chat | 64k" # the details after the name are not part of it
    setting("thoughts_use_summary_model").value = True
    setting("game_master_use_decision_model").value = False
    setting("game_master_model").value = "google/gemini-3.1-flash-lite"
    setting("custom_vision_model").value = False
    constructor = SettingsUIConstructor(config)
    with gr.Blocks() as demo:
        constructor.render_prompt_profile_editor(ConfigValueGroup("prompt_profiles", "Prompt Profiles", "", []))
    refresh = _handler(demo, "refresh_preview")
    text = "{if model has claude}\nClaude\n{else if model has deepseek}\nDeepSeek\n{else if model has gemini}\nGemini\n{else}\nOther\n{end if}"
    assert refresh("Skyrim Prompt", text, PromptProfileManager.CURRENT_SETTINGS_LABEL, PREVIEW_CURRENT_MODEL) == "Claude"
    assert refresh("Inner Monologue Prompt", text, "", PREVIEW_CURRENT_MODEL) == "DeepSeek" # follows the Summary model
    assert refresh("Skyrim Game Master Prompt", text, "Shout", PREVIEW_CURRENT_MODEL) == "Gemini" # the decision model is off
    assert refresh("Skyrim Prompt", text, PromptProfileManager.CURRENT_SETTINGS_LABEL, PREVIEW_EVERY_MODEL) == text
    assert refresh("Skyrim Prompt", text, PromptProfileManager.CURRENT_SETTINGS_LABEL, "gpt-4o") == "Other" # a model typed in
    assert refresh("Vision Prompt", text, "", PREVIEW_CURRENT_MODEL) == text # not sent with these settings: every model's text
    # Changed on the page: the preview follows right away, and the Model box names the model
    setting("model").value = "google/gemini-2.5-pro"
    assert refresh("Skyrim Prompt", text, PromptProfileManager.CURRENT_SETTINGS_LABEL, PREVIEW_CURRENT_MODEL) == "Gemini"
    _accordion, _situations, models = _handler(demo, "on_preview_type_change")("Skyrim Prompt")
    choices = models["choices"]
    assert choices[0] == ("google/gemini-2.5-pro (yours)", PREVIEW_CURRENT_MODEL)


def test_every_prompt_sent_to_an_ai_model_knows_which_model_it_goes_to():
    from src.ui.prompt_preview_settings import PROMPT_MODELS
    previewed = {prompt_type for prompt_type, _name, _allowed in PromptProfileManager.prompt_types() if PromptProfileManager.has_preview(prompt_type)}
    assert set(PROMPT_MODELS) == previewed


def test_a_preview_is_filled_in_again_only_when_it_is_opened(tmp_path):
    from src.ui.prompt_preview_js import PREVIEW_CLASS, PREVIEW_OPENED_CLASS
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    prompts_group = next(group for group in config.definitions.base_groups if group.name == "Prompts")
    with gr.Blocks() as demo:
        prompts_group.accept_visitor(SettingsUIConstructor(config))
    previews = [b for b in demo.blocks.values() if isinstance(b, gr.Accordion) and PREVIEW_CLASS in (b.elem_classes or [])]
    opens = [d for d in demo.fns if getattr(d.fn, "__name__", "") == "on_preview_open"]
    assert len(previews) == len(opens) > 0 # One for each preview, and nothing that fills in every preview at once
    for d in opens:
        button = demo.blocks[d.targets[0][0]]
        assert d.targets[0][1] == "click" and PREVIEW_OPENED_CLASS in (button.elem_classes or []) and not button.visible
        assert any(_is_inside(button, preview) for preview in previews) # the page clicks it when its preview opens


def test_opening_a_preview_shows_the_settings_changed_since(tmp_path):
    from src.ui.settings_ui_constructor import PREVIEW_CURRENT_MODEL, PREVIEW_NOT_SENT
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    setting = config.definitions.get_config_value_definition
    setting("model").value = "anthropic/claude-sonnet-4.5"
    with gr.Blocks() as demo:
        SettingsUIConstructor(config).render_prompt_profile_editor(ConfigValueGroup("prompt_profiles", "Prompt Profiles", "", []))
    on_open = _handler(demo, "on_preview_open")
    text = "{if model is google/gemini-2.5-pro}\nGemini\n{else}\nOther\n{end if}"
    setting("model").value = "google/gemini-2.5-pro"
    models, preview = on_open("Skyrim Prompt", text, PromptProfileManager.CURRENT_SETTINGS_LABEL, PREVIEW_CURRENT_MODEL)
    assert models["choices"][0] == ("google/gemini-2.5-pro (yours)", PREVIEW_CURRENT_MODEL)
    assert preview == "Gemini"
    # Gradio's Model box takes the shown text as its value once it loses the focus: it still means the current model, also after a change
    assert on_open("Skyrim Prompt", text, PromptProfileManager.CURRENT_SETTINGS_LABEL, "anthropic/claude-sonnet-4.5 (yours)")[1] == "Gemini"
    # and the None line, for a prompt the settings don't send, means the same as the model marked (yours)
    assert on_open("Vision Prompt", text, "", PREVIEW_NOT_SENT)[1] == on_open("Vision Prompt", text, "", PREVIEW_CURRENT_MODEL)[1]


def test_preview_expands_shared_sections_in_the_profile_editor(tmp_path):
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    assert config.prompt_profile_manager.save_section("crowd", "{if shout}\nPeople can hear you.\n{end if}")[0]
    constructor = SettingsUIConstructor(config)
    with gr.Blocks() as demo:
        constructor.render_prompt_profile_editor(ConfigValueGroup("prompt_profiles", "Prompt Profiles", "", []))
    refresh = _handler(demo, "refresh_preview")
    assert refresh("Skyrim Game Master Prompt", "A\n{crowd}\nB", "Shout", "") == "A\nPeople can hear you.\nB"
    assert refresh("Skyrim Game Master Prompt", "A\n{crowd}\nB", "Group conversation", "") == "A\nB" # The section's lines go, so no gap is left


def test_the_situations_are_only_shown_for_merged_prompts(tmp_path):
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    constructor = SettingsUIConstructor(config)
    with gr.Blocks() as demo:
        constructor.render_prompt_profile_editor(ConfigValueGroup("prompt_profiles", "Prompt Profiles", "", []))
    on_type = _handler(demo, "on_preview_type_change")
    accordion, situations, _models = on_type("Vision Prompt")
    assert accordion["visible"] is True and situations["visible"] is False and situations["choices"] == [] # Every prompt can be previewed for a model
    accordion, _situations, _models = on_type("Speech-to-Text Names")
    assert accordion["visible"] is False # Only a list of names
    accordion, situations, _models = on_type("Skyrim Talk/Nearby/Random Event Generator Prompt")
    assert accordion["visible"] is True
    assert situations["choices"] == ["Talk Event", "Nearby Event", "Random Event", "Talk Event, Director Mode", "Nearby Event, Director Mode",
                                     "Random Event, Director Mode"] and situations["value"] == "Talk Event"


def test_every_merged_prompt_has_preview_situations_for_all_its_conditions():
    from src.config.definitions.prompt_definitions import PromptDefinitions
    for prompt_type, conditions in PromptDefinitions.PROMPT_CONDITIONS.items():
        situations = PromptDefinitions.PREVIEW_SITUATIONS[prompt_type]
        used = set().union(*(active for _label, active in situations))
        possible = set(conditions) - PromptDefinitions.NEVER_TRUE.get(prompt_type, frozenset()) # Known only for {reply_format}
        assert used == possible - {"say_to_room"} or used == possible, prompt_type


def test_prompts_tab_shows_a_preview_under_each_prompt(tmp_path):
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    constructor = SettingsUIConstructor(config)
    prompts_group = next(group for group in config.definitions.base_groups if group.name == "Prompts")
    with gr.Blocks() as demo:
        prompts_group.accept_visitor(constructor)
    with_preview = [prompt for prompt in prompts_group.value if PromptProfileManager.has_preview(prompt.identifier)]
    previews = [d for d in demo.fns if getattr(d.fn, "__name__", "") == "refresh"]
    assert len(previews) == 3 * len(with_preview) > 0 # The situation, the model and the text each refresh the preview
    textboxes = [block for block in demo.blocks.values() if isinstance(block, gr.Textbox) and block.label == PREVIEW_TEXT_LABEL]
    assert len(textboxes) == len(with_preview)
    assert any("You are the game master of a group conversation" in box.value for box in textboxes)


def test_shared_sections_are_their_own_box_with_a_folded_note(tmp_path):
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    with gr.Blocks() as demo:
        SettingsUIConstructor(config).render_prompt_profile_editor(ConfigValueGroup("prompt_profiles", "Prompt Profiles", "", []))
    box = next(b for b in demo.blocks.values() if "prompt-editor-subsection" in (getattr(b, "elem_classes", None) or []))
    assert isinstance(box, gr.Accordion) and box.label == "Shared sections" and box.open is False # Folded until the player opens it
    inside = [b for b in demo.blocks.values() if b is not box and _is_inside(b, box)]
    note = next(b for b in inside if isinstance(b, gr.Accordion) and b.label == "How shared sections work")
    assert note.open is False
    assert any(isinstance(b, gr.Dropdown) and b.label == "Edit shared section" for b in inside)
    assert not any(isinstance(b, gr.Textbox) and b.label == "Prompt text" for b in inside) # The profile editor stays above it


def test_the_two_event_generators_have_names_that_tell_them_apart():
    from src.prompt_profile_manager import PromptProfileManager
    names = PromptProfileManager.display_names()
    assert "Skyrim NPC Event Generator Prompt" in names and "Skyrim Talk/Nearby/Random Event Generator Prompt" in names
    assert "Skyrim Event Generator Prompt" not in names


def _is_inside(block, container) -> bool:
    parent = getattr(block, "parent", None)
    while parent is not None:
        if parent is container:
            return True
        parent = getattr(parent, "parent", None)
    return False


def test_custom_conditions_sit_below_the_shared_sections_and_their_ticks_reach_the_prompts(tmp_path):
    from src.config.definitions.prompt_definitions import PromptDefinitions
    from src.ui.prompt_highlight import CUSTOM_CONDITIONS_BOX_ID
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    with gr.Blocks() as demo:
        SettingsUIConstructor(config).render_prompt_profile_editor(ConfigValueGroup("prompt_profiles", "Prompt Profiles", "", []))
    boxes = [b for b in demo.blocks.values() if "prompt-editor-subsection" in (getattr(b, "elem_classes", None) or [])]
    sections, conditions = boxes
    assert sections._id < conditions._id
    assert isinstance(conditions, gr.Accordion) and conditions.label == "Custom conditions" and conditions.open is False
    inside = [b for b in demo.blocks.values() if _is_inside(b, conditions)]
    assert next(b for b in inside if isinstance(b, gr.Accordion)).open is False
    ticks = next(b for b in inside if isinstance(b, gr.CheckboxGroup))
    assert ticks.elem_id == CUSTOM_CONDITIONS_BOX_ID # The colouring reads the names from it

    text = "A\n{if narration}\nB\n{end if}"
    _status, ticks_update, edit, name, error, variables = _handler(demo, "on_condition_add")("narration", "Memory Prompt", text)
    assert "**Your conditions:** `narration`" in variables # The Variables fold lists it right away
    assert ticks_update["choices"] == ["narration"] and ticks_update["value"] == [] and edit["value"] == "narration"
    assert name == "" # Emptied, ready for the next one
    assert error["visible"] is False # The prompt that uses it is fine now
    _handler(demo, "on_conditions_ticked")(["narration"])
    assert PromptDefinitions.apply_prompt_conditions("memory_prompt", text, set()) == "A\nB"
    _status, ticks_update, edit, name, error, variables = _handler(demo, "on_condition_delete")("narration", "Memory Prompt", text)
    assert "**Your conditions:** none yet" in variables
    assert ticks_update["choices"] == [] and edit["value"] is None
    assert error["visible"] is True
    assert not [b for b in inside if isinstance(b, gr.Button) and b.value == "Rename"] # Rename would only keep the tick: gone
