import itertools
import json
import typing
import gradio as gr
from typing import Any, Callable, TypeVar, NamedTuple, Dict, TypedDict, Optional

from src.llm.client_base import ClientBase
from src.model_profile_manager import ModelProfileManager
from src.prompt_profile_manager import PromptProfileManager
from src.ui.prompt_highlight import CUSTOM_CONDITIONS_BOX_ID, prompt_box_classes
from src.ui.prompt_preview_js import PREVIEW_CLASS, PREVIEW_OPENED_CLASS
from src.ui.prompt_preview_settings import IPageSettings, PageSettings
from src.config.config_loader import ConfigLoader
from src.config.types.config_value_path import ConfigValuePath
from src.config.types.config_value_bool import ConfigValueBool
from src.config.types.config_value_float import ConfigValueFloat
from src.config.types.config_value_selection import ConfigValueSelection
from src.config.types.config_value_multi_selection import ConfigValueMultiSelection
from src.config.types.config_value_string import ConfigValueString
from src.config.config_value_constraint import ConfigValueConstraintResult
from src.config.types.config_value import ConfigValue, ConfigValueTag, condition_holds, shown_when_conditions
from src.config.types.config_value_group import ConfigValueGroup
from src.config.types.config_value_int import ConfigValueInt
from src.config.types.model_job import HeadedLines, ModelJob, ModelPart, SettingsLine
from src.config.types.config_value_visitor import ConfigValueVisitor
from src.config.definitions.conversation_definitions import (AT_REPLY_LIMIT, EXTRA_ROUNDS, REPLIES_IN_BETWEEN, SHARED, TALK_KINDS, WHO_MUST_SPEAK,
                                                             greyed_choices, talk_key, who_still_speaks_now)
from src.config.definitions.action_definitions import ConfigValueActionTicks, ConfigValueAllActionTicks
from src.config.definitions.tts_definitions import (HEAR_IT_PART, NPC_VOICES_PART, ONLINE_SERVICE_GROUPS, OPENROUTER_GROUP, POCKET_TTS_GROUP,
                                                    SERVICE_PARTS, SERVICE_VOLUMES, SPEED_PART, VOICE_EFFECTS_GROUP, VOICE_SETUPS_PART,
                                                    WORD_LISTS_GROUP, TTSDefinitions, every_npc_part, service_part_id, sound_part_id)
from src.tts.model_catalog import ServiceModel, ServiceModels
from src.tts.registry import voice_services
from src.tts.voice_style import EXTRA_REQUEST_LABEL, EXTRA_REQUESTS, ServiceStyle
from src.ui.voice_ui import QUICKEST_WAY, render_voice_setups_editor, render_voice_test, render_word_lists_editor
from src.ui.voice_clips_ui import pocket_tts_language_note, pocket_tts_signed_in, render_pocket_tts_panel, render_voice_clips_editor
from src.ui.online_voices_ui import (HOW_MODELS_WORK, SERVICES as ONLINE_SERVICES, ModelListUI, ModelSettingsUI, SharedSettingsUI, has_key,
                                     render_online_service_panel)
from src.ui.voice_effects_ui import render_voice_effects_editor
from src.config.definitions.stt_definitions import (GREYED_UNLESS_ON, SERVICE_DESCRIPTION as STT_SERVICE_DESCRIPTION, SERVICE_PART as STT_SERVICE_PART,
                                                    TALKING_DESCRIPTION as STT_TALKING_DESCRIPTION, TALKING_PART as STT_TALKING_PART)
from src.stt_backends.model_lists import speech_models
from src.stt_backends.presets import ONLINE_PRESETS, takes_name_list
from src.ui.stt_ui import render_key_box, render_stt_test
from src.ui.chat_keys_ui import render_chat_keys
from src.ui.llm_services_ui import LLMServiceLists, LLMServicesUI
from src.llm.llm_services import SERVICE_SETTINGS, RememberedModels, is_address, llm_services, normalized
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

log = get_topic_logger(LogTopic.SETTINGS_PAGE)
models_log = get_topic_logger(LogTopic.MODELS_AND_PROFILES)

# Global reference to the game manager for character data reload functionality
_game_manager_ref = None

def set_game_manager_reference(game_manager):
    """Set the global game manager reference for UI access"""
    global _game_manager_ref
    _game_manager_ref = game_manager

def part_of_service(value: str | None) -> str:
    """The choice under Settings for that shows this TTS Service's settings: Your voice setups for a setup, Pocket TTS (which speaks
    instead) for one that's gone"""
    info = voice_services.find(value)
    if info is not None and info.is_setup:
        return VOICE_SETUPS_PART
    return info.name if info is not None and info.name in SERVICE_PARTS else POCKET_TTS_GROUP

def is_action_list(config_value: ConfigValue) -> bool:
    """One of the Actions section's lists (a kind's, or Actions: Global Settings), which update each other"""
    return isinstance(config_value, ConfigValueActionTicks)

def two_by_two(settings: list[ConfigValue]) -> list[list[ConfigValue]]:
    """Settings in rows of two, kept in their order: tick boxes side by side, the others side by side, and a tick box and another
    setting left over share a row. E.g. Similarity, Audio tags, Volume -> [Similarity, Volume], [Audio tags]"""
    ticks = [cf for cf in settings if isinstance(cf, ConfigValueBool)]
    others = [cf for cf in settings if not isinstance(cf, ConfigValueBool)]
    rows = [group[i:i + 2] for group in (ticks, others) for i in range(0, len(group), 2)]
    alone = [row for row in rows if len(row) == 1]
    if len(alone) == 2:
        rows.remove(alone[1])
        alone[0].append(alone[1][0])
        alone[0].sort(key=settings.index)
    return sorted(rows, key=lambda row: settings.index(row[0]))

class SettingUIComponents(NamedTuple):
    input_ui: Any
    error_message: gr.Markdown

class SettingConfig(NamedTuple):
    config_value: ConfigValue
    create_input: Callable[[ConfigValue], Any]
    update_on_change: bool
    update_on_submit: bool
    update_on_blur: bool
    additional_buttons: list[tuple[str, Callable[[], Any]]]

# Model dropdowns where no selection (empty value) means "use the active Summary model".
SUMMARY_FALLBACK_MODEL_IDS = {"thoughts_model", "reflection_model"}
# Lists that grow long: a text box of a few lines that players can stretch by dragging its corner, instead of one long line
STRETCHABLE_LISTS = {"heard_lines_menu_only", "heard_lines_ignored_npcs", "heard_lines_story_quests", "heard_lines_chatter_quests", "world_stories_want", "world_stories_leave_out",
                     "world_events_want", "world_events_leave_out"}
STRETCHABLE_LIST_LINES = 4

# The LLM page, above the lines of a part: what each column is (style.css hides it in a narrow window)
MODEL_LINES_HEAD = """
<div class="model-lines-head"><span class="model-line-name"></span><span class="model-line-service">LLM Service</span><span class="model-line-model">Model</span></div>
"""
LONGEST_CHOICE_IN_A_SMALL_LIST = 12 # letters. A list on a line with a longer choice gets a wider box
WHO_STILL_SPEAKS_KEYS = {talk_key(kind, AT_REPLY_LIMIT) for kind in [SHARED] + TALK_KINDS}

# The preview under a prompt (Prompts tab and Prompt Profiles editor): the text sent in a situation, to a model
PREVIEW_TITLE = "See what the AI gets"
PREVIEW_SITUATION_LABEL = "Situation"
PREVIEW_TEXT_LABEL = "What the AI gets"
PREVIEW_TEXT_INFO = "Words in {braces} are filled in during the conversation."
PREVIEW_MODEL_BOX = {"label": "Model", "allow_custom_value": True,
                     "info": "Some text is only for certain models. Pick one, or type a name like claude."}
PREVIEW_CURRENT_MODEL = "Your current model" # the Model box's choices, as their values
PREVIEW_EVERY_MODEL = "All models"
PREVIEW_YOURS = " (yours)" # after the name of the model this prompt goes to
PREVIEW_CURRENT_MODEL_NAMED = "{model}" + PREVIEW_YOURS
PREVIEW_NOT_SENT = "None: your settings don't use this prompt"

# Custom conditions, below the shared sections on the Prompts tab
CUSTOM_CONDITIONS_HOW_TO = (
    "1. Type a name, such as `narration`, in the name box and click **Add condition**. Letters, digits and underscores only.\n"
    "2. In any prompt or shared section, put the text inside a block:\n\n"
    "```\n{if narration}\nYsolda: Ysolda adjusted the strap of her satchel, glancing warily down the road.\n{end if}\n```\n"
    "3. Tick `narration` to send that text. Untick it and the text is left out, lines and all.\n\n"
    "- Combine it with other conditions: `{if narration and not shout}`. `{else}` works too.\n"
    "- A tick takes effect right away (with Hot Swap on, from the next request). The preview above follows the ticks.\n"
    "- To delete one, pick it in the list next to **Delete**. Deleting it doesn't change the prompts that use it: they can't be sent until you "
    "fix them. To give one a new name, add the new name and delete the old one, then change `{if old_name}` in your prompts."
)

# The Prompts tab's two layouts, picked in its top right corner
PROFILES_LAYOUT = "Prompt profiles"
DEPRECATED_LAYOUT = "Deprecated Prompts tab"
DEPRECATED_LAYOUT_NOTE = ("**Deprecated:** the Prompts tab from older versions of Mantella, with every prompt on one page. It may be removed in a later update.\n\n"
                          "Mantella uses a prompt's text here while **Prompt from the deprecated Prompts tab** is that prompt's "
                          "**Active profile** in the prompt profiles. Fallout 4's prompts have no profiles and always use their text here.")

class ModelConfig(TypedDict):
    dependent_config: str  # The config value this model depends on (e.g., "llm_api")
    model_list_getter: Callable[[str, str, str, bool], Any]  # Function to get model list based on service, secret_key_file, default_model, is_vision

class SettingsUIConstructor(ConfigValueVisitor):
    def __init__(self, config_loader: ConfigLoader | None = None) -> None:
        super().__init__()
        self.__identifier_to_config_value: dict[str, ConfigValue] = {}
        self.__config_value_to_ui_element: dict[ConfigValue, Any] = {}
        self.__pending_shared_setting: SettingConfig | None = None
        self.__row_groups: dict[str, list[SettingConfig]] = {}  # Track settings by row_group
        self.__last_row_group: str | None = None  # Track the last row group being built
        self.__model_dependencies: list[tuple[str, str]] = []  # (model_id, service_id) pairs
        self.__profile_manager: ModelProfileManager | None = None
        self.__config_loader = config_loader
        self.__prompt_profile_manager: PromptProfileManager | None = None
        self.__page_settings: IPageSettings | None = PageSettings(config_loader) if config_loader is not None else None
        self.__right_now_lines: dict[str, gr.Markdown] = {} # By identifier: the "Right now" line under each "Who still speaks"
        self.__inside_setting: dict[str, Callable[[], None]] = {} # By identifier: draws more inside that setting's box, under its controls
        self.__action_list_defaults: dict[str, Any] = {} # By identifier: the Default button of each Actions list, wired by __link_action_lists
        self.__second_in_row = False # The setting drawn now is the right one of two side by side: its help opens to the left
        self.__on_a_line = False # The setting drawn now is part of a line (ModelJob): only its control is drawn
        # The lines' notes, by condition: connected once every setting is drawn (setup_model_dependencies), as their switch can come after them
        self.__line_notes: dict[tuple[str, ...], list[Any]] = {}
        self.__llm_service_lists = LLMServiceLists() # every LLM Service list: they all offer Your LLM services
        self.__llm_services_ui: LLMServicesUI | None = None # Your LLM services, on the Game page

    @property
    def config_value_to_ui_element(self) -> dict[ConfigValue, gr.Column]:
        return self.__config_value_to_ui_element

    @property
    def llm_service_lists(self) -> LLMServiceLists:
        """Every LLM Service list on the page, the Bio Editor's too: Your LLM services updates them all"""
        return self.__llm_service_lists
    
    def get_profile_manager(self) -> ModelProfileManager:
        """Lazily initialize and return the profile manager"""
        if self.__profile_manager is None:
            self.__profile_manager = ModelProfileManager()
        return self.__profile_manager

    def get_prompt_profile_manager(self) -> PromptProfileManager:
        if self.__config_loader is not None:
            return self.__config_loader.prompt_profile_manager
        if self.__prompt_profile_manager is None:
            self.__prompt_profile_manager = PromptProfileManager()
        return self.__prompt_profile_manager

    def __current_conditions(self) -> frozenset[str]:
        """What the settings on the page make true now, for the prompt preview's "With your current settings\""""
        return self.__page_settings.conditions() if self.__page_settings is not None else frozenset()

    def __current_model(self, prompt_type: str) -> str:
        """The model this prompt goes to with the settings on the page now. Empty when it isn't sent with them"""
        return self.__page_settings.model_for(prompt_type) if self.__page_settings is not None else ""

    def __preview_model(self, prompt_type: str, picked: str) -> str:
        """The model the preview shows the text for, from what the Model box says. Empty for every model's text"""
        picked = (picked or "").strip()
        # Also the shown text: Gradio's Model box takes "<name> (yours)" or the None line as its value once it loses the focus
        if picked in (PREVIEW_CURRENT_MODEL, PREVIEW_NOT_SENT) or picked.endswith(PREVIEW_YOURS):
            return self.__current_model(prompt_type)
        return "" if picked == PREVIEW_EVERY_MODEL else picked

    def __preview_model_choices(self, prompt_type: str) -> list[tuple[str, str]]:
        """The Model box's choices, as (shown, value): the current one names the model"""
        model = self.__current_model(prompt_type)
        current = PREVIEW_CURRENT_MODEL_NAMED.format(model=model) if model else PREVIEW_NOT_SENT
        return [(current, PREVIEW_CURRENT_MODEL), (PREVIEW_EVERY_MODEL, PREVIEW_EVERY_MODEL)]

    

    
    def setup_model_dependencies(self) -> None:
        """Set up automatic model list updates when dependent service changes.
        Call this after all UI elements have been created."""
        special_handlers: Dict[str, ModelConfig] = {
            "model": {
                "dependent_config": "llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "vision_model": {
                "dependent_config": "vision_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "multi_npc_model": {
                "dependent_config": "multi_npc_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "game_master_model": {
                "dependent_config": "game_master_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "game_master_decision_model": {
                "dependent_config": "game_master_decision_service",
                "model_list_getter": ClientBase.get_decision_model_list,
            },
            "summary_model": {
                "dependent_config": "summary_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "thoughts_model": {
                "dependent_config": "thoughts_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "reflection_model": {
                "dependent_config": "reflection_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "npc_event_model": {
                "dependent_config": "npc_event_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "fallback_model": {
                "dependent_config": "fallback_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "advanced_actions_model": {
                "dependent_config": "advanced_actions_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "proofread_model": {
                "dependent_config": "proofread_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "world_stories_writer_model": {
                "dependent_config": "world_stories_writer_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "world_stories_judge_model": {
                "dependent_config": "world_stories_judge_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "world_events_writer_model": {
                "dependent_config": "world_events_writer_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "world_events_judge_model": {
                "dependent_config": "world_events_judge_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "profile_selected_model": {
                "dependent_config": "profile_selected_service",
                "model_list_getter": ClientBase.get_model_list,
            }
        }
        
        self.__show_columns_with_their_switch(self.__line_notes)

        for identifier in SERVICE_SETTINGS: # the LLM page's LLM Service lists
            selection = self.__identifier_to_config_value.get(identifier)
            if isinstance(selection, ConfigValueSelection):
                self.__llm_service_lists.add(self.__config_value_to_ui_element.get(selection), selection=selection)
        remembered = RememberedModels(self.__config_loader) if self.__config_loader is not None else None

        for model_id, service_id in self.__model_dependencies:
            model_config = self.__identifier_to_config_value.get(model_id)
            service_config = self.__identifier_to_config_value.get(service_id)
            
            if model_config and service_config:
                model_ui = self.__config_value_to_ui_element.get(model_config)
                service_ui = self.__config_value_to_ui_element.get(service_config)
                
                if model_ui and service_ui and hasattr(service_ui, "_id"):
                    handler = special_handlers.get(model_id)
                    if handler:
                        def create_update_function(model_cfg, handler_cfg):
                            def update_model_list_for_service() -> gr.Dropdown:
                                return self.__create_model_dropdown(model_cfg, handler_cfg)
                            return update_model_list_for_service
                        
                        def create_change_handler(model_cfg, service_cfg, update_func):
                            def on_service_change(new_service_value):
                                # Update the service config value
                                service_cfg.value = new_service_value
                                # Return updated model dropdown
                                return update_func()
                            return on_service_change

                        def create_llm_service_change_handler(model_cfg, service_cfg, handler_cfg, service_dropdown):
                            """An LLM Service list that offers Your LLM services: a typed address is saved as one, and the Model list
                            picks the model last used with the new service in this list (else its default)"""
                            box = model_cfg.identifier
                            last = {"service": service_cfg.value}
                            def on_service_change(new_service_value):
                                name = llm_services.name_for(new_service_value)
                                if normalized(name) == normalized(last["service"]): # the same service: nothing to switch
                                    return [gr.update(), *self.__llm_service_lists.no_updates()]
                                if remembered is not None:
                                    remembered.keep(box, last["service"], model_cfg.value)
                                llm_services.keep_typed_model(last["service"], str(model_cfg.value or "")) # one it doesn't list stays pickable
                                last["service"] = name
                                service_cfg.value = name
                                model_update = self.__create_model_dropdown(model_cfg, handler_cfg, switched_to=name, remembered=remembered)
                                if is_address(new_service_value): # typed in: saved as one of Your LLM services, shown by its name everywhere
                                    gr.Info(f"Saved as {name} under Game → Your LLM services. Add its key there.")
                                    return [model_update, *self.__llm_service_lists.updates({id(service_dropdown): name})]
                                return [model_update, *self.__llm_service_lists.no_updates()]
                            return on_service_change

                        def create_model_change_handler(model_cfg, service_cfg):
                            """The model picked in a list is remembered for its service, and a typed name joins Your models"""
                            def on_model_change(new_model):
                                if remembered is not None:
                                    remembered.keep(model_cfg.identifier, service_cfg.value, new_model)
                                llm_services.keep_typed_model(service_cfg.value, str(new_model or ""))
                            return on_model_change
                        
                        update_func = create_update_function(model_config, handler)
                        change_handler = create_change_handler(model_config, service_config, update_func)
                        
                        # Special handling for profile service changes
                        if model_config.identifier == "profile_selected_model":
                            parameters_config = self.__identifier_to_config_value.get("profile_parameters")
                            parameters_ui = self.__config_value_to_ui_element.get(parameters_config) if parameters_config else None
                            
                            if parameters_ui:
                                def profile_service_change_handler(new_service_value):
                                    # Update the service config value
                                    service_config.value = new_service_value
                                    
                                    # Clear parameters when service changes
                                    parameters_config.value = ""
                                    log.debug(f"Service changed to {new_service_value}, cleared profile parameters")
                                    
                                    # Return updated model dropdown and cleared parameters
                                    updated_dropdown = update_func()
                                    return updated_dropdown, ""
                                
                                service_ui.change(
                                    profile_service_change_handler,
                                    inputs=service_ui,
                                    outputs=[model_ui, parameters_ui],
                                    show_progress="hidden"
                                )
                            else:
                                service_ui.change(
                                    change_handler,
                                    inputs=service_ui,
                                    outputs=model_ui,
                                    show_progress="hidden"
                                )
                        elif service_config.identifier in SERVICE_SETTINGS:
                            service_ui.change(
                                create_llm_service_change_handler(model_config, service_config, handler, service_ui),
                                inputs=service_ui,
                                outputs=[model_ui, *self.__llm_service_lists.dropdowns],
                                show_progress="hidden"
                            )
                            model_ui.change(create_model_change_handler(model_config, service_config), inputs=model_ui, outputs=None,
                                            show_progress="hidden")
                        else:
                            service_ui.change(
                                change_handler,
                                inputs=service_ui,
                                outputs=model_ui,
                                show_progress="hidden"
                            )

        if self.__llm_services_ui is not None:
            self.__llm_services_ui.wire(self.__llm_service_lists)
        
        # Set up automatic profile loading for model profiles  
        # This will be handled by the standard model dependency system above, 
        # we just need to add a custom handler for when the profile model changes
        profile_model_config = self.__identifier_to_config_value.get("profile_selected_model")
        profile_service_config = self.__identifier_to_config_value.get("profile_selected_service")
        
        if profile_model_config and profile_service_config:
            profile_model_ui = self.__config_value_to_ui_element.get(profile_model_config)
            parameters_config = self.__identifier_to_config_value.get("profile_parameters")
            parameters_ui = self.__config_value_to_ui_element.get(parameters_config) if parameters_config else None
            
            if profile_model_ui and parameters_ui:
                def load_profile_on_model_change(new_model_value):
                    """Load profile when model changes"""
                    try:
                        # Update the model config value
                        profile_model_config.value = new_model_value
                        
                        # Load profile if it exists
                        service_value = profile_service_config.value
                        if service_value and new_model_value:
                            profile = self.get_profile_manager().get_profile_for_model(service_value, new_model_value)
                            
                            if profile:
                                import json
                                parameters_json = json.dumps(profile.parameters, indent=4)
                                parameters_config.value = parameters_json
                                models_log.info(f"Loaded profile for {new_model_value}")
                                return parameters_json
                            else:
                                # Clear parameters if no profile exists
                                parameters_config.value = ""
                                models_log.debug(f"No profile found for {new_model_value}")
                                return ""
                        else:
                            return ""
                    except Exception as e:
                        models_log.error(f"Error loading profile on model change: {e}")
                        return ""
                
                # Set up profile loading when model changes
                profile_model_ui.change(
                    load_profile_on_model_change,
                    inputs=profile_model_ui,
                    outputs=parameters_ui,
                    show_progress="hidden"
                )
    
    def __create_model_dropdown(self, model_config: ConfigValue, handler: ModelConfig, switched_to: str | None = None,
                                remembered: RememberedModels | None = None) -> gr.Dropdown:
        """Create a model dropdown for the given config and handler. *switched_to*: the list's service was just switched to this one. Then
        the model last used with it in this list is picked (*remembered*), else the service's default, never the old service's model"""
        service: str = self.__identifier_to_config_value[handler["dependent_config"]].value
        saved_service = llm_services.find(service) if switched_to is not None else None
        if saved_service is not None:
            llm_services.ask(saved_service) # picked in a list: ask it again which models it has
        # Choose appropriate secret key file based on service and model type
        if model_config.identifier == 'vision_model':
            secret_key_file = 'IMAGE_SECRET_KEY.txt'
        else:
            from src.llm.key_file_resolver import key_file_resolver
            # Use the first (primary) key file from the resolver
            key_files = key_file_resolver.get_key_files_for_service(service, 'GPT_SECRET_KEY.txt')
            secret_key_file = key_files[0] if key_files else 'GPT_SECRET_KEY.txt'
        default_model = 'openrouter/free'
        is_vision = True if model_config.identifier == 'vision_model' else False
        model_list = handler["model_list_getter"](service, secret_key_file, default_model, is_vision)
        selected_model = model_config.value
        if switched_to is not None:
            earlier = remembered.get(model_config.identifier, switched_to) if remembered is not None else None
            if earlier and llm_services.can_pick(switched_to, earlier, model_list): # not one the service has since dropped
                selected_model = earlier
            elif not (model_config.identifier in SUMMARY_FALLBACK_MODEL_IDS and not selected_model):
                selected_model = model_list.default_model
            if selected_model and model_config.value != selected_model:
                model_config.value = selected_model
        # Leave an unselected summary-fallback model empty instead of replacing it with the default model
        if model_config.identifier in SUMMARY_FALLBACK_MODEL_IDS and not selected_model:
            selected_model = None
        elif not model_list.is_model_in_list(selected_model):
            selected_model = model_list.default_model
            # Update the config value to the default model
            model_config.value = selected_model
            
        return gr.update(
            value=selected_model,
            choices=model_list.available_models,
            allow_custom_value=model_list.allows_manual_model_input
        )
    
    def __tooltip_content_class(self, config_value: ConfigValue, is_second_setting: bool) -> str:
        """Bools and the right column of a pair keep the popover anchored to the ? on the right."""
        use_right_aligned_tooltip = is_second_setting or isinstance(config_value, ConfigValueBool)
        return "tooltip-content-right" if use_right_aligned_tooltip else "tooltip-content-left"

    def __create_tooltip(self, config_value: ConfigValue, is_second_setting: bool = False) -> str:
        """Creates the tooltip HTML for a config value"""
        constraints_html = (
            f'<p class="constraints">' +
            '<br>'.join(c.description for c in config_value.constraints) +
            '</p>' if config_value.constraints else ''
        )
        tooltip_content = self.__tooltip_content_class(config_value, is_second_setting)
        description_html = (config_value.description or "").replace("\n", "<br>")

        return f"""
        <div class="tooltip-container" role="tooltip" aria-label="{config_value.name} help">
            <span class="tooltip-icon" tabindex="0">?</span>
            <div class="{tooltip_content}">
                <p>{description_html}</p>
                {constraints_html}
            </div>
        </div>
        """

    def __create_buttons(self, config_value: ConfigValue, 
                        create_input_component: Callable[[ConfigValue], Any],
                        input_ui: Any,
                        error_message: gr.Markdown,
                        additional_buttons: list[tuple[str, Callable[[], Any]]]) -> None:
        """Creates the buttons for a setting"""
        with gr.Row(elem_classes="button-container"):
            for btn_label, btn_action in additional_buttons:
                button = gr.Button(btn_label, variant="primary", size='sm')
                # Ensure the button click event is properly connected
                if hasattr(button, "_id"):
                    button.click(btn_action, outputs=input_ui)
                else:
                    # Fallback: try connecting without checking _id
                    try:
                        button.click(btn_action, outputs=input_ui)
                    except Exception as e:
                        log.error(f"Failed to connect button '{btn_label}' click event: {e}")
            if not additional_buttons:
                reset_button = gr.Button("Default", size='sm')
                if is_action_list(config_value):
                    self.__action_list_defaults[config_value.identifier] = reset_button # also updates Actions: Global Settings
                elif hasattr(reset_button, "_id"):
                    reset_button.click(
                        lambda: self.__on_reset_click(config_value, create_input_component),
                        outputs = [input_ui, error_message]
                    )

    def __on_reset_click(self, config_value: ConfigValue, create_input_component: Callable[[ConfigValue], Any]):
        if config_value.refused_text is not None: # The player gives up the text of theirs that config.ini kept: it is saved without it
            config_value.value = config_value.default_value
        error_message = self.__on_change(config_value, config_value.default_value)
        return [gr.update(value=config_value.default_value), error_message]

    def __setup_event_handlers(self, config_value: ConfigValue, 
                             input_ui: Any,
                             error_message: gr.Markdown,
                             update_on_change: bool,
                             update_on_submit: bool,
                             update_on_blur: bool) -> None:
        """Sets up the event handlers for an input component"""
        if is_action_list(config_value):
            return # __link_action_lists, once every list is drawn: a click in one updates Actions: Global Settings, or every list
        if hasattr(input_ui, "_id") and isinstance(config_value, ConfigValueMultiSelection) and ConfigValueTag.tick_boxes in config_value.tags:
            # Tick boxes: some can't be ticked together, so a click can untick another. Only a click saves, not the update that follows it
            def on_ticks(ticked: list[str] | None):
                resolved = config_value.resolve_ticks(list(config_value.value), list(ticked or []))
                return gr.update(value=resolved), self.__on_change(config_value, resolved)
            input_ui.input(on_ticks, input_ui, [input_ui, error_message], show_progress="hidden")
            return
        if hasattr(input_ui, "_id"):
            if update_on_change:
                input_ui.change(lambda x: self.__on_change(config_value, x), input_ui, error_message, show_progress="hidden")
            if update_on_submit:
                input_ui.submit(lambda x: self.__on_change(config_value, x), input_ui, error_message, show_progress="hidden")
            if update_on_blur:
                input_ui.blur(lambda x: self.__on_change(config_value, x), input_ui, error_message, show_progress="hidden")

    def __create_setting_components(self, setting: SettingConfig, is_second_setting: bool = False) -> SettingUIComponents:
        """Creates the UI components for a single setting"""
        if isinstance(setting.config_value, ConfigValueBool):
            # dynamically change width of bool title depending on whether the setting shares a row with another setting
            elem_class = "setting-bool-container-wide" if ConfigValueTag.share_row in setting.config_value.tags else "setting-bool-container-narrow"
            with gr.Row(elem_classes=elem_class):
                input_ui = setting.create_input(setting.config_value)
                gr.HTML(self.__create_tooltip(setting.config_value, is_second_setting))
            if setting.config_value.identifier == "enable_bio_section_filter":
                self.__embed_bio_sections_to_exclude()
                with gr.Column(elem_classes="bio-section-filter-memory-toggle"):
                    self.__embed_bool_toggle("enable_bio_section_filter_for_memory", is_second_setting=True)
        else:
            self.__construct_name_description_constraints(setting.config_value, is_second_setting)
            with gr.Row(equal_height=True, elem_classes="setting-controls"):
                input_ui = setting.create_input(setting.config_value)
                input_ui.scale = 999
                self.__create_buttons(setting.config_value, setting.create_input,
                                    input_ui, gr.Markdown(None), setting.additional_buttons)
            if isinstance(setting.config_value, ConfigValueSelection) and setting.config_value.option_descriptions:
                self.__embed_picked_option_description(setting.config_value, input_ui)
            if setting.config_value.identifier == "save_summary_now":
                self.__embed_save_summary_now_toggles()
            if setting.config_value.identifier in self.__inside_setting:
                self.__inside_setting.pop(setting.config_value.identifier)()

        error_message = self.__construct_initial_error_message(setting.config_value)
        
        self.__setup_event_handlers(
            setting.config_value, input_ui, error_message,
            setting.update_on_change, setting.update_on_submit, setting.update_on_blur
        )
        if isinstance(setting.config_value, ConfigValueString):
            self.__embed_prompt_preview(setting.config_value, input_ui)

        return SettingUIComponents(input_ui, error_message)

    def __embed_picked_option_description(self, config_value: ConfigValueSelection, input_ui: Any) -> None:
        """Under a dropdown: what the picked option does, updated when another option is picked"""
        descriptions = config_value.option_descriptions
        description_ui = gr.Markdown(descriptions.get(config_value.value, ""), elem_classes="picked-option-description")
        if hasattr(input_ui, "_id"):
            # Looked up in the browser: no trip to Mantella, so the text doesn't fade or jump while it changes
            input_ui.change(None, input_ui, description_ui, js=f"(picked) => ({json.dumps(descriptions)})[picked] || ''")

    def __embed_save_summary_now_toggles(self) -> None:
        """Render the Save Summary Now extra toggles inside the same settings panel."""
        with gr.Row(elem_classes="save-summary-now-toggles"):
            self.__embed_bool_toggle("save_summary_now_also_save_inner_thoughts", is_second_setting=False)
            self.__embed_bool_toggle("save_summary_now_also_save_personal_reflection", is_second_setting=True)

    def __embed_bio_sections_to_exclude(self) -> None:
        """Render the exclude-list field inside the bio section filter panel."""
        if self.__config_loader is None:
            return
        try:
            config_value = self.__config_loader.definitions.get_config_value_definition("bio_sections_to_exclude")
        except Exception:
            return
        if not isinstance(config_value, ConfigValueString):
            return

        def create_input_component(raw_config_value: ConfigValue) -> gr.Text:
            config_value = typing.cast(ConfigValueString, raw_config_value)
            return gr.Text(
                value=config_value.value,
                show_label=False,
                container=False,
                max_lines=1,
                placeholder="Personal History, Race",
            )

        with gr.Column(elem_classes="bio-section-filter-exclude"):
            setting = SettingConfig(
                config_value,
                create_input_component,
                False,
                True,
                True,
                [],
            )
            components = self.__create_setting_components(setting, is_second_setting=True)
            self.__identifier_to_config_value[config_value.identifier] = config_value
            self.__config_value_to_ui_element[config_value] = components.input_ui

    def __embed_bool_toggle(self, identifier: str, is_second_setting: bool) -> None:
        if self.__config_loader is None:
            return
        try:
            config_value = self.__config_loader.definitions.get_config_value_definition(identifier)
        except Exception:
            return
        if not isinstance(config_value, ConfigValueBool):
            return
        with gr.Column():
            error_message = self.__construct_initial_error_message(config_value)
            with gr.Row(elem_classes="setting-bool-container-wide"):
                checkbox = gr.Checkbox(
                    label=config_value.name,
                    value=config_value.value,
                    show_label=False,
                    container=False,
                    elem_classes="checkboxelement",
                )
                gr.HTML(self.__create_tooltip(config_value, is_second_setting))
            self.__setup_event_handlers(config_value, checkbox, error_message, True, False, False)
            self.__identifier_to_config_value[config_value.identifier] = config_value
            self.__config_value_to_ui_element[config_value] = checkbox

    def __create_paired_settings(self, setting1: SettingConfig, setting2: SettingConfig):
        """Creates two settings side by side in the same row"""
        with gr.Row():
            is_second_setting = False
            for setting in [setting1, setting2]:
                with gr.Column(variant="panel", scale=1):
                    components = self.__create_setting_components(setting, is_second_setting)
                    is_second_setting = True
                    self.__identifier_to_config_value[setting.config_value.identifier] = setting.config_value
                    self.__config_value_to_ui_element[setting.config_value] = components.input_ui

    def __create_single_setting(self, setting: SettingConfig):
        """Creates a single setting taking up the full row"""
        with gr.Column(variant="panel", scale=1):
            components = self.__create_setting_components(setting, self.__second_in_row)
            self.__identifier_to_config_value[setting.config_value.identifier] = setting.config_value
            self.__config_value_to_ui_element[setting.config_value] = components.input_ui

    def __create_config_value_ui_element(self, config_value: ConfigValue, 
                                       create_input_component: Callable[[ConfigValue], Any],
                                       update_on_change: bool = True, 
                                       update_on_submit: bool = False,
                                       update_on_blur: bool = False,
                                       additional_buttons: list[tuple[str, Callable[[], Any]]] = []):
        current_setting = SettingConfig(
            config_value, create_input_component,
            update_on_change, update_on_submit, update_on_blur,
            additional_buttons
        )

        if self.__on_a_line:
            self.__create_control_on_a_line(current_setting)
            return

        # Handle row grouping
        if config_value.row_group is not None:
            # Check if we need to render a different pending row group first
            if self.__last_row_group is not None and self.__last_row_group != config_value.row_group:
                self.__render_row_group(self.__last_row_group)
            
            # Add to the current row group
            if config_value.row_group not in self.__row_groups:
                self.__row_groups[config_value.row_group] = []
            self.__row_groups[config_value.row_group].append(current_setting)
            self.__last_row_group = config_value.row_group
            return
        
        # If we have a pending row group, render it now before processing this non-grouped item
        if self.__last_row_group is not None:
            self.__render_row_group(self.__last_row_group)
            self.__last_row_group = None
        
        # Legacy share_row tag support (for backwards compatibility)
        if ConfigValueTag.share_row in config_value.tags:
            if self.__pending_shared_setting is not None:
                self.__create_paired_settings(self.__pending_shared_setting, current_setting)
                self.__pending_shared_setting = None
            else:
                self.__pending_shared_setting = current_setting
            return

        if self.__pending_shared_setting is not None:
            self.__create_single_setting(self.__pending_shared_setting)
            self.__pending_shared_setting = None
            
        self.__create_single_setting(current_setting)

    T = TypeVar('T')
    def __on_change(self, config_value: ConfigValue[T], new_value: T) -> Any:
        result: ConfigValueConstraintResult = config_value.does_value_cause_error(new_value)
        if result.is_success:
            reminder = ""
            if config_value.value != new_value:
                config_value.value = new_value
                log.debug(f'{config_value.name} set to {config_value.value}')
                if new_value is True and config_value.identifier in TTSDefinitions.VOICE_TAG_SWITCHES:
                    reminder = self.__reply_format_reminder(config_value.name)
            # The reminder stays under the switch until it changes again, so it can't be missed
            return self.__update_error_message_panel(reminder, is_visible=bool(reminder))
        else:
            return self.__update_error_message_panel(result.error_message, is_visible=True)

    def __reply_format_reminder(self, switch_name: str) -> str:
        """Audio tags or Directions just turned on: names the conversation prompts in use that don't tell the AI about voice tags, so the
        player isn't left wondering why NPCs never use them. Empty when every one does"""
        try:
            missing = self.get_prompt_profile_manager().prompts_without_voice_tags()
        except Exception as e:
            log.debug(f"Couldn't check the prompts for voice tags: {e}")
            return ""
        if not missing:
            return ""
        return (f"{switch_name} is on, but you need to tell the AI to use them in your prompts. Add the shared section variable "
                f"`{{reply_format}}` to them. (You can check out the '{PromptProfileManager.DEFAULT_LABEL}' prompt profile for reference.) "
                f"These prompts need updates: {', '.join(missing)}.")

    def __construct_error_message_panel(self, message: str, is_visible: bool) -> gr.Markdown:
        return gr.Markdown(value=message, visible=is_visible, elem_classes="constraint-violation")

    def __update_error_message_panel(self, message: str, is_visible: bool) -> Any:
        return gr.update(value=message, visible=is_visible)

    def _construct_badges(self, config_value: ConfigValue):
        if len(config_value.tags) > 0:
            with gr.Row():
                for tag in config_value.tags:
                    gr.HTML(f"<b>{str(tag).upper()}</b>", elem_classes=["badge",f"badge-{tag}"])
                gr.Column()

    def __construct_name_description_constraints(self, config_value: ConfigValue, is_second_setting: bool = False):
        with gr.Row():
            description_html = (config_value.description or "").replace("\n", "<br>")
            tooltip_content = self.__tooltip_content_class(config_value, is_second_setting)
            tooltip_html = f"""
            <div style="display: flex; align-items: center;">
                <h3 style="margin: 0; font-size: 1.25em;">{config_value.name}</h3>
                <div class="tooltip-container" role="tooltip" aria-label="{config_value.name} help">
                    <span class="tooltip-icon">?</span>
                    <div class="{tooltip_content}">
                        <p>{description_html}</p>
                        {'<p>' + '<br>'.join(c.description for c in config_value.constraints if c.description is not None) + '</p>' if config_value.constraints else ''}
                    </div>
                </div>
            </div>
            """
            gr.HTML(tooltip_html)
        
    def __construct_initial_error_message(self, config_value: ConfigValue) -> gr.Markdown:
        result: ConfigValueConstraintResult = config_value.does_value_cause_error(config_value.value)
        return self.__construct_error_message_panel(result.error_message, is_visible=not result.is_success)

    def __render_row_group(self, group_id: str):
        """Render all settings in a row group"""
        if group_id in self.__row_groups and len(self.__row_groups[group_id]) > 0:
            settings = self.__row_groups[group_id]
            with gr.Row():
                for i, setting in enumerate(settings):
                    is_second_setting = i > 0
                    with gr.Column(variant="panel", scale=1):
                        components = self.__create_setting_components(setting, is_second_setting)
                        self.__identifier_to_config_value[setting.config_value.identifier] = setting.config_value
                        self.__config_value_to_ui_element[setting.config_value] = components.input_ui
            # Clear the group after rendering
            del self.__row_groups[group_id]

    def render_model_profile_editor(self, config_value: ConfigValueGroup) -> None:
        """Render the fixed ten-slot model profile editor."""
        import json
        from src.llm.key_file_resolver import key_file_resolver

        values_by_id = {value.identifier: value for value in config_value.value}
        selected_service = values_by_id["profile_selected_service"].value
        selected_model = values_by_id["profile_selected_model"].value

        def get_models_for_service(service: str, preferred_model: str | None = None) -> tuple[str, Any]:
            key_files = key_file_resolver.get_key_files_for_service(service, "GPT_SECRET_KEY.txt")
            secret_key_file = key_files[0] if key_files else "GPT_SECRET_KEY.txt"
            model_list = ClientBase.get_model_list(
                service,
                secret_key_file,
                "openrouter/free",
                False
            )
            model = preferred_model if preferred_model and model_list.is_model_in_list(preferred_model) else model_list.default_model
            return model, model_list

        def make_model_dropdown(model: str, model_list: Any) -> gr.Dropdown:
            return gr.Dropdown(
                value=model,
                choices=model_list.available_models,
                multiselect=False,
                allow_custom_value=model_list.allows_manual_model_input,
                label="Model"
            )

        def update_model_dropdown(model: str, model_list: Any) -> Any:
            return gr.update(
                value=model,
                choices=model_list.available_models,
                allow_custom_value=model_list.allows_manual_model_input
            )

        def get_slot_values(service: str, model: str) -> list[Any]:
            slots = self.get_profile_manager().get_profile_slots(service, model)
            result: list[Any] = []
            for index, profile in enumerate(slots):
                result.append(profile.enabled if profile else index == 0)
                result.append(profile.weight if profile else 1.0)
                result.append(json.dumps(profile.parameters, indent=4) if profile else "")
            return result

        selected_model, initial_model_list = get_models_for_service(selected_service, selected_model)
        profile_services = ("OpenRouter", "OpenAI", "NanoGPT", "Player2")
        with gr.Row():
            service_ui = gr.Dropdown(
                value=selected_service,
                choices=LLMServiceLists.choices(profile_services), # and Your LLM services
                allow_custom_value=False,
                label="Service"
            )
            model_ui = make_model_dropdown(selected_model, initial_model_list)
        self.__llm_service_lists.add(service_ui, profile_services)

        slot_inputs: list[Any] = []
        initial_slots = self.get_profile_manager().get_profile_slots(selected_service, selected_model)
        for index in range(10):
            profile = initial_slots[index]
            with gr.Accordion(label=f"Profile {index + 1}", open=index == 0):
                enabled_ui = gr.Checkbox(
                    value=profile.enabled if profile else index == 0,
                    label="Enabled for random selection"
                )
                weight_ui = gr.Number(
                    value=profile.weight if profile else 1.0,
                    label="Selection weight",
                    minimum=0,
                    step=0.1
                )
                parameters_ui = gr.Textbox(
                    value=json.dumps(profile.parameters, indent=4) if profile else "",
                    label="Parameters (JSON)",
                    lines=8,
                    max_lines=20,
                    placeholder='{\n  "temperature": 0.8,\n  "max_tokens": 5000\n}'
                )
                slot_inputs.extend([enabled_ui, weight_ui, parameters_ui])

        save_ui = gr.Button("Save Profiles", variant="primary")
        status_ui = gr.Markdown()

        def load_service(service: str):
            model, model_list = get_models_for_service(service)
            values_by_id["profile_selected_service"].value = service
            values_by_id["profile_selected_model"].value = model
            return [update_model_dropdown(model, model_list)] + get_slot_values(service, model)

        def load_model(service: str, model: str):
            values_by_id["profile_selected_service"].value = service
            values_by_id["profile_selected_model"].value = model
            return get_slot_values(service, model)

        def save_profiles(service: str, model: str, *slot_values: Any) -> str:
            import math

            values_by_id["profile_selected_service"].value = service
            values_by_id["profile_selected_model"].value = model
            slots: list[Optional[dict[str, Any]]] = []
            enabled_slots: list[bool] = []
            weight_slots: list[float] = []
            for index in range(0, len(slot_values), 3):
                enabled_slots.append(bool(slot_values[index]))
                try:
                    weight = float(slot_values[index + 1])
                except (TypeError, ValueError):
                    return f"Profile {index // 3 + 1} weight must be a number."
                if not math.isfinite(weight) or weight < 0:
                    return f"Profile {index // 3 + 1} weight must be a non-negative number."
                weight_slots.append(weight)
                raw_parameters = str(slot_values[index + 2] or "").strip()
                if not raw_parameters:
                    slots.append(None)
                    continue
                try:
                    parameters = json.loads(raw_parameters)
                except json.JSONDecodeError as e:
                    return f"Profile {index // 3 + 1} has invalid JSON: {e}"
                if not isinstance(parameters, dict):
                    return f"Profile {index // 3 + 1} parameters must be a JSON object."
                slots.append(parameters)

            success = self.get_profile_manager().save_profile_slots(
                service,
                model,
                slots,
                enabled_slots,
                weight_slots
            )
            return "Profiles saved." if success else "Profiles could not be saved. Check the log."

        service_ui.change(
            load_service,
            inputs=service_ui,
            outputs=[model_ui] + slot_inputs,
            show_progress="hidden"
        )
        model_ui.change(
            load_model,
            inputs=[service_ui, model_ui],
            outputs=slot_inputs,
            show_progress="hidden"
        )
        save_ui.click(
            save_profiles,
            inputs=[service_ui, model_ui] + slot_inputs,
            outputs=status_ui
        )

    def render_prompt_profile_editor(self, config_value: ConfigValueGroup) -> tuple[Callable[..., Any], list[Any], list[Any]]:
        """Render named prompt profiles with separate edit and activate dropdowns.

        Returns the function, inputs and outputs that show the editor again from what is saved: the deprecated Prompts tab's text
        may have changed in the other layout"""
        manager = self.get_prompt_profile_manager()
        classic_label = PromptProfileManager.CLASSIC_LABEL
        type_choices = PromptProfileManager.display_names()
        initial_type_display = type_choices[0]
        initial_type = PromptProfileManager.identifier_for_display(initial_type_display) or "skyrim_prompt"
        initial_names = manager.get_entry_names(initial_type)
        initial_edit = manager.get_default_edit_name(initial_type)
        initial_text = manager.get_profile_text(initial_type, initial_edit) or ""
        initial_active = manager.get_active_name(initial_type) or classic_label

        def type_id(type_display: str) -> str:
            return PromptProfileManager.identifier_for_display(type_display) or "skyrim_prompt"

        def edit_dropdown(prompt_type: str, selected: str | None) -> Any:
            names = manager.get_entry_names(prompt_type)
            value = selected if selected in names else None
            return gr.update(choices=names, value=value)

        def active_dropdown(prompt_type: str) -> Any:
            active = manager.get_active_name(prompt_type) or classic_label
            return gr.update(choices=manager.get_entry_names(prompt_type), value=active)

        def is_read_only(selected: str | None) -> bool:
            return selected == PromptProfileManager.DEFAULT_LABEL # Mantella's own prompt: copied under a new name, never changed

        def error_panel(message: str, visible: bool) -> Any:
            return self.__update_error_message_panel(message, is_visible=visible)

        def validation_result(prompt_type: str, text: str) -> tuple[str, bool]:
            result = manager.validate_text(prompt_type, text or "")
            if result.is_success:
                return "", False
            return result.error_message, True

        def validation_panel(prompt_type: str, text: str) -> Any:
            message, visible = validation_result(prompt_type, text)
            return error_panel(message, visible)

        def notify_if_needed(changed: bool) -> None:
            if changed and self.__config_loader is not None:
                self.__config_loader.notify_prompt_profiles_changed()

        if config_value.description:
            gr.Markdown(config_value.description)

        initial_section_names = manager.get_section_names()
        initial_section = initial_section_names[0] if initial_section_names else None
        initial_section_text = manager.get_section_text(initial_section) if initial_section else ""

        def section_dropdown(selected: str | None) -> Any:
            names = manager.get_section_names()
            value = selected if selected in names else (names[0] if names else None)
            return gr.update(choices=names, value=value)

        def section_buttons(selected: str | None) -> tuple[Any, Any, Any]:
            """Rename and Delete for the player's sections, Default for Mantella's own (reply_format)"""
            built_in = manager.is_built_in_section(selected)
            return gr.update(visible=not built_in), gr.update(visible=not built_in), gr.update(visible=built_in)

        def section_validation_panel(text: str) -> Any:
            result = manager.validate_section_text(text or "")
            if result.is_success:
                return error_panel("", False)
            return error_panel(result.error_message, True)

        type_ui = gr.Dropdown(
            choices=type_choices,
            value=initial_type_display,
            label="Prompt type",
            allow_custom_value=False
        )
        with gr.Accordion("About this prompt", open=False, elem_classes="help-fold"):
            about_ui = gr.Markdown(manager.about_markdown(initial_type))
        with gr.Accordion("Variables", open=False, elem_classes="help-fold"):
            variables_ui = gr.Markdown(manager.variables_markdown(initial_type))
        with gr.Row(elem_classes="prompt-profile-controls"):
            edit_ui = gr.Dropdown(
                choices=initial_names,
                value=initial_edit,
                label="Edit profile",
                allow_custom_value=False,
                scale=1
            )
            save_btn = gr.Button("Save", variant="primary", size="sm", scale=0, min_width=100)
            rename_btn = gr.Button("Rename", size="sm", scale=0, min_width=100)
            delete_btn = gr.Button("Delete", variant="secondary", size="sm", scale=0, min_width=100)
        name_ui = gr.Text(value=initial_edit or "", label="Name", max_lines=1)
        text_ui = gr.Textbox(
            value=initial_text or "",
            label="Prompt text",
            lines=16,
            max_lines=16,
            interactive=not is_read_only(initial_edit),
            elem_classes=["multiline-textbox", *prompt_box_classes(initial_type)]
        )
        initial_error_message, initial_error_visible = validation_result(initial_type, initial_text or "")
        error_ui = self.__construct_error_message_panel(initial_error_message, is_visible=initial_error_visible)
        active_ui = gr.Dropdown(
            choices=initial_names,
            value=initial_active,
            label="Active profile",
            allow_custom_value=False
        )
        status_ui = gr.Markdown("")
        initial_situations = PromptProfileManager.preview_situation_labels(initial_type)
        with gr.Accordion(PREVIEW_TITLE, open=False, visible=PromptProfileManager.has_preview(initial_type), elem_classes=PREVIEW_CLASS) as preview_accordion_ui:
            preview_opened_btn = gr.Button(visible=False, elem_classes=PREVIEW_OPENED_CLASS)
            preview_situation_ui = gr.Dropdown(
                choices=initial_situations,
                value=initial_situations[0] if initial_situations else None,
                label=PREVIEW_SITUATION_LABEL,
                allow_custom_value=False,
                visible=bool(initial_situations)
            )
            preview_model_ui = gr.Dropdown(choices=self.__preview_model_choices(initial_type), value=PREVIEW_CURRENT_MODEL, **PREVIEW_MODEL_BOX)
            preview_ui = gr.Textbox(
                value=manager.preview_text(initial_type, initial_text or "", initial_situations[0] if initial_situations else None,
                                           model=self.__current_model(initial_type), current=self.__current_conditions()),
                label=PREVIEW_TEXT_LABEL,
                info=PREVIEW_TEXT_INFO,
                lines=12,
                max_lines=12,
                interactive=False,
                elem_classes="multiline-textbox"
            )

        # Shared sections: their own box below the profiles, since a section is used by profiles of every prompt type
        with gr.Accordion("Shared sections", open=False, elem_classes="prompt-editor-subsection"):
            with gr.Accordion("How shared sections work", open=False, elem_classes="help-fold"):
                gr.Markdown(
                    "Write a block of prompt text once, then reuse it in any profile. "
                    "In a profile's prompt text, insert the section by name, for example `{roleplay_section}`. "
                    "Saving the section updates every active profile that uses it. The next request sends the new text.\n\n"
                    "- The name can use letters, digits, and underscores, such as `roleplay_section`.\n"
                    "- Inside the section, built-in variables such as `{name}` and `{player_name}` are filled in when the prompt is sent.\n"
                    "- A section cannot contain another shared section.\n"
                    "- If the expanded section uses a variable this prompt type does not allow, saving that profile is rejected.\n"
                    "- `reply_format` comes with Mantella: how NPCs write each reply (voice tags, turn thoughts and an example). Every "
                    "conversation prompt uses it. Mantella's updates to it reach you until you save your own text. **Default** puts Mantella's text back."
                )
            with gr.Row(elem_classes="prompt-profile-controls"):
                section_edit_ui = gr.Dropdown(
                    choices=initial_section_names,
                    value=initial_section,
                    label="Edit shared section",
                    allow_custom_value=False,
                    scale=1
                )
                initial_built_in = manager.is_built_in_section(initial_section)
                section_save_btn = gr.Button("Save", variant="primary", size="sm", scale=0, min_width=100)
                section_rename_btn = gr.Button("Rename", size="sm", visible=not initial_built_in, scale=0, min_width=100)
                section_delete_btn = gr.Button("Delete", variant="secondary", size="sm", visible=not initial_built_in, scale=0, min_width=100)
                section_default_btn = gr.Button("Default", variant="secondary", size="sm", visible=initial_built_in, scale=0, min_width=100)
            section_name_ui = gr.Text(value=initial_section or "", label="Section name", max_lines=1)
            section_text_ui = gr.Textbox(
                value=initial_section_text or "",
                label="Section text",
                lines=8,
                max_lines=8,
                elem_classes=["multiline-textbox", *prompt_box_classes(None)] # A section can go into any prompt
            )
            initial_section_error = manager.validate_section_text(initial_section_text or "")
            section_error_ui = self.__construct_error_message_panel(
                "" if initial_section_error.is_success else initial_section_error.error_message,
                is_visible=not initial_section_error.is_success
            )
            section_status_ui = gr.Markdown("")

        # Custom conditions: below the shared sections, since every prompt and section can use them
        initial_condition_names = manager.custom_condition_names()
        initial_condition = initial_condition_names[0] if initial_condition_names else None
        with gr.Accordion("Custom conditions", open=False, elem_classes="prompt-editor-subsection"):
            gr.Markdown("Your own on/off switches for prompts. Tick one to send the text between `{if its_name}` and `{end if}`.")
            with gr.Accordion("How custom conditions work", open=False, elem_classes="help-fold"):
                gr.Markdown(CUSTOM_CONDITIONS_HOW_TO)
            conditions_ui = gr.CheckboxGroup(choices=initial_condition_names, value=sorted(manager.custom_conditions_on()), label="Your conditions",
                                             show_label=False, container=False,
                                             elem_id=CUSTOM_CONDITIONS_BOX_ID) # The prompt colouring reads the names from it
            # One row: a new condition's name and Add, then the condition to delete and Delete
            with gr.Row(equal_height=True, elem_classes="prompt-condition-controls"):
                condition_name_ui = gr.Text(value="", label="Condition name", show_label=False, container=False,
                                            max_lines=1, placeholder="Condition name, such as narration", scale=3, min_width=160)
                condition_add_btn = gr.Button("Add condition", variant="primary", size="sm", scale=0, min_width=130)
                condition_edit_ui = gr.Dropdown(choices=initial_condition_names, value=initial_condition, label="Condition to delete",
                                                show_label=False, container=False, allow_custom_value=False, scale=2, min_width=140)
                condition_delete_btn = gr.Button("Delete", variant="secondary", size="sm", scale=0, min_width=90)
            condition_status_ui = gr.Markdown("", elem_id="prompt-condition-message")

        def on_type_change(type_display: str):
            prompt_type = type_id(type_display)
            selected = manager.get_default_edit_name(prompt_type)
            text = manager.get_profile_text(prompt_type, selected) or ""
            return (
                manager.about_markdown(prompt_type),
                manager.variables_markdown(prompt_type),
                edit_dropdown(prompt_type, selected),
                selected,
                # The text box's colouring follows the prompt type, for the conditions it may use
                gr.update(value=text, interactive=not is_read_only(selected), elem_classes=["multiline-textbox", *prompt_box_classes(prompt_type)]),
                validation_panel(prompt_type, text),
                active_dropdown(prompt_type),
                ""
            )

        def on_edit_change(type_display: str, selected: str):
            prompt_type = type_id(type_display)
            if not selected:
                return "", gr.update(value="", interactive=True), error_panel("", False)
            text = manager.get_profile_text(prompt_type, selected) or ""
            return selected, gr.update(value=text, interactive=not is_read_only(selected)), validation_panel(prompt_type, text)

        def on_text_change(type_display: str, text: str):
            return validation_panel(type_id(type_display), text or "")

        def on_save(type_display: str, selected: str, name: str, text: str):
            prompt_type = type_id(type_display)
            ok, msg, created = manager.save_from_editor(prompt_type, selected, name, text)
            if not ok:
                return msg, error_panel(msg, True), gr.update(), name or "", gr.update()
            saved_name = name.strip()
            if created:
                return (
                    msg,
                    error_panel("", False),
                    edit_dropdown(prompt_type, saved_name),
                    saved_name,
                    active_dropdown(prompt_type)
                )
            if manager.get_active_name(prompt_type) == saved_name:
                notify_if_needed(True)
            return msg, error_panel("", False), gr.update(), saved_name, gr.update()

        def on_rename(type_display: str, selected: str, name: str):
            prompt_type = type_id(type_display)
            was_active = manager.get_active_name(prompt_type) == selected
            ok, msg = manager.rename_profile(prompt_type, selected, name)
            if not ok:
                return msg, error_panel(msg, True), gr.update(), name or "", gr.update()
            new_selected = name.strip()
            if was_active:
                notify_if_needed(True)
            return (
                msg,
                error_panel("", False),
                edit_dropdown(prompt_type, new_selected),
                new_selected,
                active_dropdown(prompt_type)
            )

        def on_delete(type_display: str, selected: str):
            prompt_type = type_id(type_display)
            was_active = manager.get_active_name(prompt_type) == selected
            ok, msg = manager.delete_profile(prompt_type, selected)
            if not ok:
                return msg, error_panel(msg, True), gr.update(), selected or "", gr.update(), gr.update()
            if was_active:
                notify_if_needed(True)
            next_selected = manager.get_default_edit_name(prompt_type)
            next_text = manager.get_profile_text(prompt_type, next_selected) or ""
            return (
                msg,
                error_panel("", False),
                edit_dropdown(prompt_type, next_selected),
                next_selected,
                gr.update(value=next_text, interactive=not is_read_only(next_selected)),
                active_dropdown(prompt_type)
            )

        def on_section_edit(selected: str):
            if not selected:
                return "", "", error_panel("", False), *section_buttons(None)
            text = manager.get_section_text(selected) or ""
            return selected, text, section_validation_panel(text), *section_buttons(selected)

        def on_section_text_change(text: str):
            return section_validation_panel(text or "")

        def on_section_save(selected: str, name: str, text: str, type_display: str, prompt_text: str):
            ok, msg, _created = manager.save_section_from_editor(selected, name, text)
            prompt_type = type_id(type_display)
            if not ok:
                return msg, error_panel(msg, True), gr.update(), name or "", gr.update(), gr.update(), *section_buttons(selected)
            notify_if_needed(True)
            saved_name = name.strip()
            return (
                msg,
                error_panel("", False),
                section_dropdown(saved_name),
                saved_name,
                manager.variables_markdown(prompt_type),
                validation_panel(prompt_type, prompt_text or ""),
                *section_buttons(saved_name)
            )

        def on_section_rename(selected: str, name: str, type_display: str, prompt_text: str):
            ok, msg = manager.rename_section(selected, name)
            prompt_type = type_id(type_display)
            if not ok:
                return msg, error_panel(msg, True), gr.update(), name or "", gr.update(), gr.update()
            notify_if_needed(True)
            new_selected = name.strip()
            return (
                msg,
                error_panel("", False),
                section_dropdown(new_selected),
                new_selected,
                manager.variables_markdown(prompt_type),
                validation_panel(prompt_type, prompt_text or "")
            )

        def on_section_delete(selected: str, type_display: str, prompt_text: str):
            ok, msg = manager.delete_section(selected)
            prompt_type = type_id(type_display)
            if not ok:
                return msg, error_panel(msg, True), gr.update(), selected or "", gr.update(), gr.update(), gr.update(), *section_buttons(selected)
            notify_if_needed(True)
            names = manager.get_section_names()
            next_selected = names[0] if names else None
            next_text = manager.get_section_text(next_selected) if next_selected else ""
            return (
                msg,
                error_panel("", False),
                section_dropdown(next_selected),
                next_selected or "",
                next_text or "",
                manager.variables_markdown(prompt_type),
                validation_panel(prompt_type, prompt_text or ""),
                *section_buttons(next_selected)
            )

        def on_section_default(selected: str, type_display: str, prompt_text: str):
            ok, msg = manager.reset_section(selected)
            prompt_type = type_id(type_display)
            if not ok:
                return msg, error_panel(msg, True), gr.update(), gr.update(), gr.update()
            notify_if_needed(True)
            text = manager.get_section_text(selected) or ""
            return msg, section_validation_panel(text), text, manager.variables_markdown(prompt_type), validation_panel(prompt_type, prompt_text or "")

        def condition_lists(selected: str | None) -> tuple[Any, Any]:
            """The tick boxes and the list of conditions to delete, as saved, with *selected* picked"""
            names = manager.custom_condition_names()
            value = selected if selected in names else (names[0] if names else None)
            return (gr.update(choices=names, value=sorted(manager.custom_conditions_on())),
                    gr.update(choices=names, value=value))

        def on_conditions_ticked(ticked: list[str]):
            ok, changed = manager.set_conditions_on(ticked or [])
            if not ok:
                return "Could not save your custom conditions. Check the log."
            notify_if_needed(changed)
            return ""

        def on_condition_add(name: str, type_display: str, prompt_text: str):
            ok, msg = manager.add_condition(name)
            if not ok:
                return msg, gr.update(), gr.update(), gr.update(), gr.update(), gr.update()
            notify_if_needed(True)
            added = (name or "").strip().lower()
            # The name box is emptied, ready for the next one. Variables lists the player's conditions
            return (msg, *condition_lists(added), "", validation_panel(type_id(type_display), prompt_text or ""),
                    manager.variables_markdown(type_id(type_display)))

        def on_condition_delete(selected: str, type_display: str, prompt_text: str):
            ok, msg = manager.delete_condition(selected)
            if not ok:
                return msg, gr.update(), gr.update(), gr.update(), gr.update(), gr.update()
            notify_if_needed(True)
            return (msg, *condition_lists(None), gr.update(), validation_panel(type_id(type_display), prompt_text or ""),
                    manager.variables_markdown(type_id(type_display)))

        def on_preview_type_change(type_display: str):
            situations = PromptProfileManager.preview_situation_labels(type_id(type_display))
            return (gr.update(visible=PromptProfileManager.has_preview(type_id(type_display))),
                    gr.update(choices=situations, value=situations[0] if situations else None, visible=bool(situations)),
                    refresh_preview_models(type_display))

        def refresh_preview_models(type_display: str):
            return gr.update(choices=self.__preview_model_choices(type_id(type_display)))

        def refresh_preview(type_display: str, text: str, situation: str, model: str):
            prompt_type = type_id(type_display)
            return manager.preview_text(prompt_type, text or "", situation or "", model=self.__preview_model(prompt_type, model),
                                        current=self.__current_conditions())

        def on_active_change(type_display: str, active_value: str):
            prompt_type = type_id(type_display)
            if active_value and active_value not in manager.get_entry_names(prompt_type):
                return "Ignored invalid active selection."
            ok, msg, changed = manager.set_active(prompt_type, active_value or None)
            if ok:
                notify_if_needed(changed)
            return msg

        section_edit_ui.change(
            on_section_edit,
            inputs=[section_edit_ui],
            outputs=[section_name_ui, section_text_ui, section_error_ui, section_rename_btn, section_delete_btn, section_default_btn],
            show_progress="hidden"
        )
        section_text_ui.blur(
            on_section_text_change,
            inputs=[section_text_ui],
            outputs=[section_error_ui],
            show_progress="hidden"
        )
        section_save_btn.click(
            on_section_save,
            inputs=[section_edit_ui, section_name_ui, section_text_ui, type_ui, text_ui],
            outputs=[section_status_ui, section_error_ui, section_edit_ui, section_name_ui, variables_ui, error_ui,
                     section_rename_btn, section_delete_btn, section_default_btn]
        )
        section_rename_btn.click(
            on_section_rename,
            inputs=[section_edit_ui, section_name_ui, type_ui, text_ui],
            outputs=[section_status_ui, section_error_ui, section_edit_ui, section_name_ui, variables_ui, error_ui]
        )
        section_delete_btn.click(
            on_section_delete,
            inputs=[section_edit_ui, type_ui, text_ui],
            outputs=[section_status_ui, section_error_ui, section_edit_ui, section_name_ui, section_text_ui, variables_ui, error_ui,
                     section_rename_btn, section_delete_btn, section_default_btn]
        )
        section_default_btn.click(
            on_section_default,
            inputs=[section_edit_ui, type_ui, text_ui],
            outputs=[section_status_ui, section_error_ui, section_text_ui, variables_ui, error_ui]
        )
        type_ui.change(
            on_type_change,
            inputs=[type_ui],
            outputs=[about_ui, variables_ui, edit_ui, name_ui, text_ui, error_ui, active_ui, status_ui],
            show_progress="hidden"
        )
        edit_ui.change(
            on_edit_change,
            inputs=[type_ui, edit_ui],
            outputs=[name_ui, text_ui, error_ui],
            show_progress="hidden"
        )
        text_ui.blur(
            on_text_change,
            inputs=[type_ui, text_ui],
            outputs=[error_ui],
            show_progress="hidden"
        )
        text_ui.submit(
            on_text_change,
            inputs=[type_ui, text_ui],
            outputs=[error_ui],
            show_progress="hidden"
        )
        save_btn.click(
            on_save,
            inputs=[type_ui, edit_ui, name_ui, text_ui],
            outputs=[status_ui, error_ui, edit_ui, name_ui, active_ui]
        )
        rename_btn.click(
            on_rename,
            inputs=[type_ui, edit_ui, name_ui],
            outputs=[status_ui, error_ui, edit_ui, name_ui, active_ui]
        )
        delete_btn.click(
            on_delete,
            inputs=[type_ui, edit_ui],
            outputs=[status_ui, error_ui, edit_ui, name_ui, text_ui, active_ui]
        )
        active_ui.change(
            on_active_change,
            inputs=[type_ui, active_ui],
            outputs=[status_ui],
            show_progress="hidden"
        )
        # The preview follows the prompt type, the chosen situation and the text, also when the text is loaded or a section changes
        preview_inputs = [type_ui, text_ui, preview_situation_ui, preview_model_ui]
        type_ui.change(
            on_preview_type_change,
            inputs=[type_ui],
            outputs=[preview_accordion_ui, preview_situation_ui, preview_model_ui],
            show_progress="hidden"
        ).then(refresh_preview, inputs=preview_inputs, outputs=[preview_ui], show_progress="hidden") # Each type goes to its own model
        for trigger in (preview_situation_ui.change, preview_model_ui.change, text_ui.change, section_save_btn.click, section_default_btn.click, section_rename_btn.click,
                        section_delete_btn.click):
            trigger(refresh_preview, inputs=preview_inputs, outputs=[preview_ui], show_progress="hidden")
        # Each time it is opened, as settings on other pages change it
        def on_preview_open(type_display: str, text: str, situation: str, model: str):
            return refresh_preview_models(type_display), refresh_preview(type_display, text, situation, model)
        preview_opened_btn.click(on_preview_open, inputs=preview_inputs, outputs=[preview_model_ui, preview_ui], show_progress="hidden")
        # Custom conditions: the preview follows the ticks, and the prompt's error message what exists
        conditions_ui.input(on_conditions_ticked, inputs=[conditions_ui], outputs=[condition_status_ui], show_progress="hidden"
                            ).then(refresh_preview, inputs=preview_inputs, outputs=[preview_ui], show_progress="hidden")
        condition_outputs = [condition_status_ui, conditions_ui, condition_edit_ui, condition_name_ui, error_ui, variables_ui]
        for trigger, handler, inputs in ((condition_add_btn.click, on_condition_add, [condition_name_ui, type_ui, text_ui]),
                                         (condition_name_ui.submit, on_condition_add, [condition_name_ui, type_ui, text_ui]),
                                         (condition_delete_btn.click, on_condition_delete, [condition_edit_ui, type_ui, text_ui])):
            trigger(handler, inputs=inputs, outputs=condition_outputs).then(refresh_preview, inputs=preview_inputs, outputs=[preview_ui], show_progress="hidden")
        return on_type_change, [type_ui], [about_ui, variables_ui, edit_ui, name_ui, text_ui, error_ui, active_ui, status_ui]

    def render_prompts_page(self, prompts: ConfigValueGroup, profiles: ConfigValueGroup) -> None:
        """The Prompts tab: the prompt profiles, and the deprecated layout of every prompt on one page behind a switch in the corner.
        The layout the player switched to last is shown first"""
        deprecated_first = self.__config_loader.shows_deprecated_prompts_tab() if self.__config_loader is not None else False
        with gr.Row(elem_classes="prompts-layout-switch"):
            switch_ui = gr.Radio(choices=[PROFILES_LAYOUT, DEPRECATED_LAYOUT], value=DEPRECATED_LAYOUT if deprecated_first else PROFILES_LAYOUT,
                                 show_label=False, container=False)
        with gr.Column(visible=not deprecated_first) as profiles_ui:
            show_profiles, profiles_inputs, profiles_outputs = self.render_prompt_profile_editor(profiles)
        with gr.Column(visible=deprecated_first) as deprecated_ui:
            gr.Markdown(DEPRECATED_LAYOUT_NOTE)
            prompts.accept_visitor(self)
        deprecated_boxes = [(setting, self.__config_value_to_ui_element[setting]) for setting in prompts.value
                            if setting in self.__config_value_to_ui_element]

        def on_switch(layout: str):
            deprecated = layout == DEPRECATED_LAYOUT
            if self.__config_loader is not None:
                self.__config_loader.save_shows_deprecated_prompts_tab(deprecated)
            # A prompt saved in one layout shows in the other: the deprecated layout's boxes are filled in again from what is saved
            texts = [gr.update(value=setting.value) if deprecated else gr.update() for setting, _box in deprecated_boxes]
            return [gr.update(visible=not deprecated), gr.update(visible=deprecated), *texts]

        def on_profiles_shown(layout: str, *values: Any):
            """The profiles show what is saved: the deprecated Prompts tab's text may have changed in the other layout"""
            if layout != PROFILES_LAYOUT:
                return tuple(gr.update() for _ in profiles_outputs)
            return show_profiles(*values)

        def on_page_load(*values: Any):
            """The page is built once, when Mantella starts: each time it is opened, it shows the layout and the texts saved since"""
            deprecated = self.__config_loader.shows_deprecated_prompts_tab() if self.__config_loader is not None else False
            return [gr.update(value=DEPRECATED_LAYOUT if deprecated else PROFILES_LAYOUT), gr.update(visible=not deprecated),
                    gr.update(visible=deprecated), *[gr.update(value=setting.value) for setting, _box in deprecated_boxes],
                    *show_profiles(*values)]

        layouts_and_boxes = [profiles_ui, deprecated_ui, *[box for _setting, box in deprecated_boxes]]
        # Only a click: the page load sets the switch too, and does its own filling in
        switch_ui.input(on_switch, inputs=[switch_ui], outputs=layouts_and_boxes, show_progress="hidden").then(
            on_profiles_shown, inputs=[switch_ui, *profiles_inputs], outputs=profiles_outputs, show_progress="hidden")
        root = gr.context.Context.root_block
        if root is not None:
            root.load(on_page_load, inputs=profiles_inputs, outputs=[switch_ui, *layouts_and_boxes, *profiles_outputs], show_progress="hidden")

    def __embed_prompt_preview(self, config_value: ConfigValue, input_ui: Any) -> None:
        """The Prompts tab: under a prompt, the text it sends to one AI model, and for a merged prompt in one chosen situation, with its
        shared sections filled in"""
        prompt_type = config_value.identifier
        if not PromptProfileManager.has_preview(prompt_type):
            return
        situations = PromptProfileManager.preview_situation_labels(prompt_type)
        manager = self.get_prompt_profile_manager()
        with gr.Accordion(PREVIEW_TITLE, open=False, elem_classes=PREVIEW_CLASS):
            opened_btn = gr.Button(visible=False, elem_classes=PREVIEW_OPENED_CLASS)
            situation_ui = gr.Dropdown(choices=situations, value=situations[0] if situations else None, label=PREVIEW_SITUATION_LABEL, allow_custom_value=False,
                                       visible=bool(situations))
            model_ui = gr.Dropdown(choices=self.__preview_model_choices(prompt_type), value=PREVIEW_CURRENT_MODEL, **PREVIEW_MODEL_BOX)
            preview_ui = gr.Textbox(
                value=manager.preview_text(prompt_type, str(config_value.value), situations[0] if situations else None,
                                           model=self.__current_model(prompt_type), current=self.__current_conditions()),
                label=PREVIEW_TEXT_LABEL,
                info=PREVIEW_TEXT_INFO,
                lines=12,
                max_lines=12,
                interactive=False,
                elem_classes="multiline-textbox"
            )
        def refresh(text: str, situation: str, model: str):
            return manager.preview_text(prompt_type, text or "", situation or "", model=self.__preview_model(prompt_type, model),
                                        current=self.__current_conditions())
        def on_preview_open(text: str, situation: str, model: str): # Each time it is opened, as settings on other pages change it
            return gr.update(choices=self.__preview_model_choices(prompt_type)), refresh(text, situation, model)
        for trigger in (situation_ui.change, model_ui.change, input_ui.change):
            trigger(refresh, inputs=[input_ui, situation_ui, model_ui], outputs=[preview_ui], show_progress="hidden")
        opened_btn.click(on_preview_open, inputs=[input_ui, situation_ui, model_ui], outputs=[model_ui, preview_ui], show_progress="hidden")

    def __render_tts_page(self, config_value: ConfigValueGroup) -> bool:
        """The Text-to-Speech page (see tts_definitions for its order): its settings, and the voice parts that keep their own files next
        to config.ini. A list (Settings for) shows one service's part at a time, and follows the TTS Service: Global settings (with Your
        key) and the Model, or its program settings. Under it, folded: Hear it and Customization per voice type and per NPC. False for any other group"""
        if config_value.identifier != "TTS" or self.__config_loader is None:
            return False
        config_loader = self.__config_loader
        chat_manager_getter = lambda: getattr(_game_manager_ref, "chat_manager", None) if _game_manager_ref is not None else None
        if config_value.description:
            gr.Markdown(config_value.description)
        parts: dict[str, list[ConfigValue]] = {} # e.g. XTTS: its settings, in the order they were added
        main_settings: list[ConfigValue] = []
        for cf in config_value.value:
            if not cf.is_hidden:
                if cf.shown_in:
                    parts.setdefault(cf.shown_in, []).append(cf)
                else:
                    main_settings.append(cf)

        with gr.Accordion(label=SPEED_PART, open=False):
            gr.Markdown(TTSDefinitions.SPEED_DESCRIPTION)
            self.__render_settings(parts.get(SPEED_PART, []))
        # TTS Service and the Model it speaks with (only for a service with models) side by side, then Backup Voice Service on its own row
        service_cf = next((cf for cf in main_settings if cf.identifier == "tts_service"), None)
        backup_cf = next((cf for cf in main_settings if cf.identifier == "tts_backup_service"), None)
        speaking_part = part_of_service(str(service_cf.value)) if service_cf is not None else ""
        used_models: dict[str, tuple[Any, gr.Markdown, gr.Column]] = {} # by service: its Model, the note under it, and its column
        with gr.Row(equal_height=True):
            if service_cf is not None:
                self.__render_settings([service_cf])
            for part in SERVICE_PARTS:
                models = ServiceModels.of(part)
                model_cf = next((cf for cf in parts.get(part, []) if models is not None and cf.identifier == models.setting), None)
                if model_cf is None:
                    continue
                drawn: dict[str, Any] = {}

                def under_model(part=part, models=models, drawn=drawn) -> None: # inside the Model's box
                    note = ModelSettingsUI.note(part, models.picked(config_loader))
                    drawn["note"] = gr.Markdown(note, visible=bool(note))

                with gr.Column(visible=part == speaking_part, scale=1, min_width=160) as column:
                    self.__inside_setting[model_cf.identifier] = under_model
                    self.__second_in_row = True
                    self.__render_settings([model_cf])
                    self.__second_in_row = False
                used_models[part] = (self.__config_value_to_ui_element.get(model_cf), drawn["note"], column)
        if backup_cf is not None:
            self.__render_settings([backup_cf])
        how_models: list[gr.Accordion] = [] # under Backup Voice Service, for the service the TTS Service picks
        for part in used_models:
            with gr.Accordion("How model settings work", open=False, visible=part == speaking_part, elem_classes="help-fold") as how:
                gr.Markdown(HOW_MODELS_WORK.format(name=part))
            how_models.append(how)
        self.__render_settings([cf for cf in main_settings if cf is not service_cf and cf is not backup_cf])

        dropdowns = [] # the TTS Service and Backup Voice Service lists, which list the voice setups too
        for identifier in ("tts_service", "tts_backup_service"):
            selection = self.__identifier_to_config_value.get(identifier)
            component = self.__config_value_to_ui_element.get(selection) if selection is not None else None
            if isinstance(selection, ConfigValueSelection) and component is not None:
                dropdowns.append((selection, component))
        service_ui = dropdowns[0][1] if dropdowns and dropdowns[0][0].identifier == "tts_service" else None
        tts_service = str(service_ui.value) if service_ui is not None else config_loader.tts_service_name
        picked = part_of_service(tts_service)

        notes = {POCKET_TTS_GROUP: pocket_tts_language_note(config_loader), VOICE_SETUPS_PART: QUICKEST_WAY} # in the box of the Settings for list
        notes = {part: note for part, note in notes.items() if note}
        intros: list[gr.Column] = []
        edit_models: dict[str, gr.Dropdown] = {} # by service: the model whose settings show, next to Settings for
        model_lists: dict[str, ModelListUI] = {} # by service: Add, Remove at the top right of its Model
        with gr.Group(elem_classes="tts-service-picker"):
            with gr.Row():
                picker_ui = gr.Dropdown(choices=list(SERVICE_PARTS), value=picked, label="Settings for", allow_custom_value=False, scale=1)
                for part in used_models:
                    models = ServiceModels.of(part)
                    shown = models.picked(config_loader) # opens on the model the service speaks with
                    ServiceStyle(config_loader, part).show_model(shown.id)
                    choices = models.choices(shown.id, config_loader)
                    if all(value != shown.id for _, value in choices): # a model typed in
                        choices.append((shown.id, shown.id))
                    edit_models[part] = gr.Dropdown(choices=choices, value=shown.id, label="Model", allow_custom_value=True, render=False)
                    model_lists[part] = ModelListUI(config_loader, part, part == picked, edit_models[part])
            for part, note in notes.items():
                with gr.Column(visible=part == picked, elem_classes="tts-service-intro") as intro:
                    gr.Markdown(note)
                intros.append(intro)

        columns: list[gr.Column] = []
        edit_ui = None # Setup to edit, under Your voice setups
        shown_model_ui = gr.Textbox(value="", visible=False) # changes when a Model is picked, so the voice under Customization per voice type and per NPC redraws
        model_settings_uis: list[ModelSettingsUI] = []
        for part in SERVICE_PARTS:
            module = ONLINE_SERVICES.get(part, (None, None))[0]
            sign_in = getattr(module, "WORKSPACE_SETTING", None) # Qwen's Workspace ID goes with the key
            settings = parts.get(part, [])
            with gr.Column(visible=part == picked, elem_id=service_part_id(part), elem_classes="tts-service-part") as column:
                if part == VOICE_SETUPS_PART:
                    edit_ui = render_voice_setups_editor(config_loader, dropdowns, selected=tts_service)
                # Your key (Turn on voice cloning for Pocket TTS), at the top of Global settings for <service>, which is open until it's saved
                key_panel, key_missing = None, False
                if part == POCKET_TTS_GROUP:
                    key_panel, key_missing = (lambda fold: render_pocket_tts_panel(config_loader)), not pocket_tts_signed_in()
                elif part in ONLINE_SERVICE_GROUPS:
                    key_settings = [cf for cf in settings if cf.identifier == sign_in]
                    key_panel = lambda fold, part=part, key_settings=key_settings: render_online_service_panel(
                        config_loader, part, lambda: self.__render_settings(key_settings), fold)
                    key_missing = not has_key(part, config_loader)
                if part in SERVICE_VOLUMES: # Global settings for <service>, then the Model
                    self.__render_every_npc(config_loader, part, [cf for cf in settings if cf.identifier != sign_in], key_panel, key_missing,
                                            shown_model_ui, model_settings_uis, used_models.get(part), edit_models.get(part))
                    if part in model_lists:
                        model_lists[part].wire(next(ui for ui in model_settings_uis if ui.name == part))
                else:
                    self.__render_settings(settings) # e.g. XTTS's folder and server
            columns.append(column)

        def shown_service(part: str, setup: str | None) -> str:
            """The service whose part is shown: Hear it and Customization per voice type and per NPC use it. Under Your voice setups, the saved setup being edited"""
            if part != VOICE_SETUPS_PART:
                return part
            info = voice_services.find(setup)
            return info.name if info is not None and info.is_setup else ""

        def clones(service: str) -> bool:
            info = voice_services.find(service)
            return info is not None and info.uses_clips

        def no_cloning_note(service: str) -> str:
            if not service:
                return "Save a setup above to change the voices it clones."
            return TTSDefinitions.NO_CLONING_NOTE.format(name=service)

        first_shown = shown_service(picked, edit_ui.value if edit_ui is not None else None)
        shown_service_ui = gr.Textbox(value=first_shown, visible=False) # the service Hear it and Customization per voice type and per NPC use

        # a voice setup has its own Hear it, with the boxes as they are now
        with gr.Accordion(label=HEAR_IT_PART, open=False, visible=picked != VOICE_SETUPS_PART) as hear_part:
            render_voice_test(config_loader, chat_manager_getter, shown_service_ui)

        with gr.Accordion(label=NPC_VOICES_PART, open=False):
            no_cloning_ui = gr.Markdown(no_cloning_note(first_shown), visible=not clones(first_shown))
            with gr.Column(visible=clones(first_shown), elem_id=service_part_id(NPC_VOICES_PART)) as clips_part:
                gr.Markdown(TTSDefinitions.VOICE_CLIPS_DESCRIPTION)
                # redraws when another service is shown, or another model picked
                render_voice_clips_editor(config_loader, chat_manager_getter, shown_service_ui, shown_model_ui)

        with gr.Accordion(label=VOICE_EFFECTS_GROUP, open=False):
            gr.Markdown(TTSDefinitions.VOICE_EFFECTS_DESCRIPTION)
            render_voice_effects_editor(config_loader, chat_manager_getter)
        with gr.Accordion(label=WORD_LISTS_GROUP, open=False):
            gr.Markdown(TTSDefinitions.WORD_LISTS_DESCRIPTION)
            render_word_lists_editor(config_loader, chat_manager_getter)

        def on_pick(part: str, setup: str | None):
            return [*(gr.update(visible=p == part) for p in (*notes, *SERVICE_PARTS, *model_lists)),
                    gr.update(visible=part != VOICE_SETUPS_PART), shown_service(part, setup)]

        def on_shown(service: str):
            return gr.update(value=no_cloning_note(service), visible=not clones(service)), gr.update(visible=clones(service))

        setup_inputs = [edit_ui] if edit_ui is not None else []
        picker_ui.change(lambda part, *setup: on_pick(part, setup[0] if setup else None), inputs=[picker_ui, *setup_inputs],
                         outputs=[*intros, *columns, *(tools.column for tools in model_lists.values()), hear_part,
                                  shown_service_ui], show_progress="hidden", show_api=False)
        if edit_ui is not None: # another setup picked, saved or deleted under Your voice setups
            edit_ui.change(lambda part, setup: shown_service(part, setup) if part == VOICE_SETUPS_PART else gr.update(), inputs=[picker_ui, edit_ui],
                           outputs=[shown_service_ui], show_progress="hidden", show_api=False)
        shown_service_ui.change(on_shown, inputs=[shown_service_ui], outputs=[no_cloning_ui, clips_part], show_progress="hidden", show_api=False)
        if service_ui is not None and hasattr(service_ui, "_id"): # a new TTS Service shows its settings
            service_ui.change(part_of_service, inputs=[service_ui], outputs=[picker_ui], show_progress="hidden", show_api=False)
            # and the Model it speaks with, next to it, and How model settings work for that service
            service_ui.change(lambda value: [gr.update(visible=part_of_service(value) == p) for p in used_models] * 2, inputs=[service_ui],
                              outputs=[*(column for _, _, column in used_models.values()), *how_models], show_progress="hidden", show_api=False)
        return True

    def visit_ConfigValueGroup(self, config_value: ConfigValueGroup):
        if not config_value.is_hidden:
            if self.__render_tts_page(config_value) or self.__render_stt_page(config_value):
                return
            if config_value.name == "Model Profiles":
                if config_value.description:
                    gr.Markdown(config_value.description)
                self.render_model_profile_editor(config_value)
                for child_value in config_value.value:
                    if child_value.identifier not in {
                        "profile_selected_service",
                        "profile_selected_model",
                        "profile_parameters"
                    }:
                        child_value.accept_visitor(self)
                return
            if config_value.foldable:
                with gr.Accordion(label=config_value.name, open=False):
                    self.__render_group_settings(config_value)
            else:
                self.__render_group_settings(config_value)

    def render_around(self, group: ConfigValueGroup, draw_content: Callable[[], None]) -> None:
        """A page with its switch at the very top, its description folded below it, and something of its own before its other folded parts:
        World Stories, with the list of stories"""
        if not group.is_hidden:
            self.__render_group_settings(group, draw_content)

    def __render_group_settings(self, config_value: ConfigValueGroup, draw_content: Callable[[], None] | None = None):
        if config_value.description and draw_content is None:
            gr.Markdown(config_value.description)
        if config_value.identifier == "Game" and self.__config_loader is not None: # Your keys, at the top of the Game page
            render_chat_keys(self.__config_loader)
            self.__llm_services_ui = LLMServicesUI(self.__config_loader)
            self.__llm_services_ui.render()

        has_advanced_values = False
        regular_settings = []
        advanced_settings = []
        folded_parts: dict[str, list[ConfigValue]] = {} # e.g. XTTS: its settings, in the order they were added
        on_lines = {setting.identifier for part in itertools.chain(config_value.model_parts, *config_value.headed_lines.values()) for setting in part.settings}
        for cf in config_value.value:
            if not cf.is_hidden and cf.identifier not in on_lines:
                if cf.shown_in:
                    folded_parts.setdefault(cf.shown_in, []).append(cf)
                elif ConfigValueTag.advanced in cf.tags:
                    advanced_settings.append(cf)
                    has_advanced_values = True
                else:
                    regular_settings.append(cf)

        for part in config_value.model_parts:
            if not part.below_settings:
                self.__render_model_part(part)

        self.__render_headed_lines(config_value.headed_lines.get("", []))
        columns_by_switch = self.__render_settings_in_columns(regular_settings, config_value.headed_lines)
        if config_value.page and self.__pending_shared_setting is not None:
            # A section of a page (e.g. the Conversation page): its last setting stays in it, instead of sharing a row with the next section's first
            self.__create_single_setting(self.__pending_shared_setting)
            self.__pending_shared_setting = None
        self.__show_columns_with_their_switch(columns_by_switch)
        self.__grey_out_talk_settings(config_value)

        # Render any pending row group after processing regular settings
        if self.__last_row_group is not None:
            self.__render_row_group(self.__last_row_group)
            self.__last_row_group = None
        
        # Render any remaining row groups (shouldn't happen but just in case)
        for group_id in list(self.__row_groups.keys()):
            self.__render_row_group(group_id)

        if draw_content is not None:
            self.__finish_rows()
            if config_value.description:
                with gr.Accordion("What it does", open=False, elem_classes="help-fold"):
                    gr.Markdown(config_value.description)
            draw_content()
        for part in config_value.model_parts:
            if part.below_settings:
                self.__finish_rows() # a setting from above doesn't share a row with this part's first
                self.__render_model_part(part)
        for name, settings in folded_parts.items():
            self.__render_folded_part(name, settings, config_value.folded_part_intros.get(name))
        self.__link_action_lists(config_value)
        if has_advanced_values:
            self.__render_folded_part("Advanced", advanced_settings)

    def __render_model_part(self, part: ModelPart) -> None:
        """A part of the LLM page that starts folded: a line for each job, then lines of other settings"""
        with gr.Accordion(label=part.name, open=False):
            with gr.Column(elem_classes="model-lines"):
                if part.jobs:
                    gr.HTML(MODEL_LINES_HEAD)
                for job in part.jobs:
                    self.__render_model_job(job)
                for line in part.lines:
                    self.__render_settings_line(line)

    def __render_headed_lines(self, groups: list[HeadedLines]) -> None:
        """Lines under small headings, never folded: the talk settings on the Conversation page"""
        for group in groups:
            with gr.Column(elem_classes=["model-lines", "headed-lines"]):
                gr.HTML(f'<h4 class="headed-lines-title">{group.name}</h4>')
                for line in group.lines:
                    self.__render_settings_line(line)

    def __render_settings_line(self, line: SettingsLine) -> None:
        """One line: its name with its switch, then its boxes. While the switch is off, only the name and the switch show. A first box without a
        label is the one the line's name is about, so the ? behind the name explains it"""
        first_label, first = line.boxes[0]
        if line.switch is None and not first_label and not isinstance(first, ConfigValueBool):
            heading = f'<div class="model-line-heading"><span>{line.name}</span>{self.__box_help(first)}</div>'
        else:
            heading = self.__line_heading(line.name, line.switch)
        with gr.Row(elem_classes="model-line"):
            with gr.Column(elem_classes="model-line-name", min_width=0):
                gr.HTML(heading)
                if line.switch is not None:
                    self.__draw_on_a_line(line.switch)
            conditions = (line.switch.identifier,) if line.switch is not None else ()
            with gr.Column(elem_classes="model-line-right", min_width=0, visible=all(self.__condition_holds_now(c) for c in conditions)) as right:
                self.__render_small_boxes(line.boxes, line.stacked)
            if conditions:
                self.__show_columns_with_their_switch({conditions: [right]})

    def __render_small_boxes(self, boxes: tuple[tuple[str, ConfigValue], ...], stacked: bool = False) -> None:
        """Settings on a line, each with its label and its own ? in front of a box no wider than it needs. A tick box without a
        label shows its own name, and has the ? behind it. Another box without a label has them in the line's name (__render_settings_line). A text
        (an LLM Pool) takes the whole width, under its label"""
        with gr.Row(elem_classes=["model-line-small", "model-line-stacked"] if stacked else "model-line-small"):
            for label, setting in boxes:
                is_tick = isinstance(setting, ConfigValueBool)
                kind = self.__box_kind(setting)
                with gr.Column(elem_classes=["model-line-box", f"model-line-{kind}"], min_width=0):
                    if is_tick:
                        self.__draw_on_a_line(setting)
                        if label:
                            self.__config_value_to_ui_element[setting].label = label
                        gr.HTML(self.__box_help(setting))
                    else:
                        if label:
                            gr.HTML(f'<div class="model-line-label"><span>{label}</span>{self.__box_help(setting)}</div>')
                        self.__draw_on_a_line(setting)

    def __box_help(self, setting: ConfigValue) -> str:
        """The ? of one setting on a line. It says the default, as there is no Default button"""
        default = setting.default_value
        if isinstance(setting, ConfigValueBool):
            default = "On" if default else "Off"
        elif isinstance(setting, ConfigValueMultiSelection):
            default = ", ".join(default)
        elif isinstance(setting, ConfigValueSelection):
            default = setting.option_labels.get(default, default)
        return self.__line_help(setting.name, [(setting.name, f"{setting.description}\nDefault: {'empty' if default == '' else default}")])

    @staticmethod
    def __box_kind(setting: ConfigValue) -> str:
        """How wide style.css makes the setting's box on a line"""
        if isinstance(setting, ConfigValueBool):
            return "tick"
        if ConfigValueTag.tick_boxes in setting.tags or ConfigValueTag.radio_buttons in setting.tags:
            return "choices"
        if isinstance(setting, ConfigValueSelection):
            return "list" if max(map(len, setting.options)) <= LONGEST_CHOICE_IN_A_SMALL_LIST else "wide-list"
        return "text" if isinstance(setting, ConfigValueString) else "number"

    def __render_model_job(self, job: ModelJob) -> None:
        """One line: the job's name with its switch, then its service and its model side by side. The gear button opens its parameters and
        token count under them. While the switch says the job has no model of its own, these are hidden. Its small boxes always show"""
        with gr.Row(elem_classes="model-line"):
            with gr.Column(elem_classes="model-line-name", min_width=0):
                gr.HTML(self.__line_heading(job.name, job.switch, job.service, job.model))
                if job.switch is not None:
                    self.__draw_on_a_line(job.switch)
                if job.note_when is not None:
                    note = gr.Markdown(job.note, visible=self.__condition_holds_now(job.note_when), elem_classes="model-line-note")
                    self.__line_notes.setdefault((job.note_when,), []).append(note)
            conditions = shown_when_conditions(job.shown_when)
            with gr.Column(elem_classes="model-line-right", min_width=0):
                with gr.Column(elem_classes="model-line-boxes", min_width=0, visible=all(self.__condition_holds_now(c) for c in conditions)) as boxes:
                    with gr.Row(elem_classes="model-line-controls"):
                        with gr.Column(elem_classes="model-line-service", min_width=0):
                            self.__draw_on_a_line(job.service)
                        with gr.Column(elem_classes="model-line-model", min_width=0):
                            self.__draw_on_a_line(job.model) # after its service: the list of models depends on it
                        details_button = gr.Button("⚙", size="sm", elem_classes="model-line-gear") if job.details else None
                    if details_button is not None:
                        details_open = gr.State(False)
                        with gr.Column(visible=False) as details:
                            self.__render_settings(list(job.details))
                        details_button.click(open_or_close, details_open, [details_open, details], show_progress="hidden")
                if job.boxes:
                    self.__render_small_boxes(job.boxes)
            if conditions:
                self.__show_columns_with_their_switch({conditions: [boxes]})

    def __line_heading(self, name: str, *settings: ConfigValue | None) -> str:
        """The line's name with one ? that explains these settings: its switch, its service and its model. No ? when there are none"""
        explained = [(setting.name, setting.description) for setting in settings if setting is not None]
        return f'<div class="model-line-heading"><span>{name}</span>{self.__line_help(name, explained) if explained else ""}</div>'

    @staticmethod
    def __line_help(name: str, explained: list[tuple[str, str]]) -> str:
        """A ? on a line. *explained*: (name, description) of each setting it is for"""
        help_text = "".join(f"<p><b>{setting}</b><br>{(description or '').strip().replace(chr(10), '<br>')}</p>" for setting, description in explained)
        return f"""
        <div class="tooltip-container" role="tooltip" aria-label="{name} help">
            <span class="tooltip-icon" tabindex="0">?</span>
            <div class="tooltip-content-left">{help_text}</div>
        </div>
        """

    def __draw_on_a_line(self, config_value: ConfigValue) -> None:
        """Draws only the setting's control, without its box, name and help: the line it is on has those"""
        self.__on_a_line = True
        try:
            config_value.accept_visitor(self)
        finally:
            self.__on_a_line = False

    def __create_control_on_a_line(self, setting: SettingConfig) -> None:
        """The control and its own buttons (Update). No Default button"""
        config_value = setting.config_value
        with gr.Row(equal_height=True, elem_classes="setting-controls"):
            input_ui = setting.create_input(config_value)
            if setting.additional_buttons:
                input_ui.scale = 999
                self.__create_buttons(config_value, setting.create_input, input_ui, gr.Markdown(None), setting.additional_buttons)
        if config_value.identifier in WHO_STILL_SPEAKS_KEYS: # filled in by __grey_out_talk_settings, as it also depends on the ticked boxes
            self.__right_now_lines[config_value.identifier] = gr.Markdown("", elem_classes="right-now-line")
        error_message = self.__construct_initial_error_message(config_value)
        self.__setup_event_handlers(config_value, input_ui, error_message, setting.update_on_change, setting.update_on_submit, setting.update_on_blur)
        self.__identifier_to_config_value[config_value.identifier] = config_value
        self.__config_value_to_ui_element[config_value] = input_ui

    def __condition_holds_now(self, condition: str) -> bool:
        return condition_holds(condition, self.__current_value(condition))

    def __render_settings_in_columns(self, settings: list[ConfigValue],
                                     headed_lines: dict[str, list[HeadedLines]] | None = None) -> dict[tuple[str, ...], list[gr.Column]]:
        """Settings drawn in order. Those that only show while a switch is on or a list has a choice picked (shown_when) are kept in a column
        of their own, which those settings show and hide. Settings in a row with the same conditions share the column, so two can share a row.
        A switch's headed lines come right under it, in a column of their own too.
        Returns the columns, for __show_columns_with_their_switch once every setting is drawn"""
        columns_by_switch: dict[tuple[str, ...], list[gr.Column]] = {}
        open_column: gr.Column | None = None
        shown_when: tuple[str, ...] = ()
        for cf in settings:
            conditions = shown_when_conditions(cf.shown_when)
            if conditions != shown_when:
                self.__close_shown_when_column(open_column)
                open_column, shown_when = None, conditions
                if shown_when:
                    open_column = gr.Column(visible=all(condition_holds(c, self.__current_value(c)) for c in shown_when))
                    open_column.__enter__()
                    columns_by_switch.setdefault(shown_when, []).append(open_column)
            cf.accept_visitor(self)
            self.__embed_after_setting(cf)
            if headed_lines and cf.identifier in headed_lines:
                with gr.Column(visible=self.__condition_holds_now(cf.identifier)) as lines_column:
                    self.__render_headed_lines(headed_lines[cf.identifier])
                columns_by_switch.setdefault((cf.identifier,), []).append(lines_column)
        self.__close_shown_when_column(open_column)
        return columns_by_switch

    def __render_stt_page(self, config_value: ConfigValueGroup) -> bool:
        """The Speech-to-Text page: Talking, then Service, each a fold (open at first) with a line on what it is for. Settings sit side by side.
        Service ends with the Test button. False for any other group"""
        if config_value.identifier != "STT" or self.__config_loader is None:
            return False
        config_loader = self.__config_loader
        parts: dict[str, list[ConfigValue]] = {STT_TALKING_PART: [], STT_SERVICE_PART: []}
        for cf in config_value.value:
            if not cf.is_hidden:
                parts.setdefault(cf.shown_in or STT_SERVICE_PART, []).append(cf)
        columns_by_switch: dict[tuple[str, ...], list[gr.Column]] = {}
        with gr.Column(elem_classes="stt-page"): # style.css dims the settings greyed out here
            if config_value.description:
                gr.Markdown(config_value.description)
            for part, description in ((STT_TALKING_PART, STT_TALKING_DESCRIPTION), (STT_SERVICE_PART, STT_SERVICE_DESCRIPTION)):
                with gr.Accordion(label=part, open=True):
                    gr.Markdown(description)
                    for conditions, columns in self.__render_settings_in_columns(parts[part]).items():
                        columns_by_switch.setdefault(conditions, []).extend(columns)
                    if self.__pending_shared_setting is not None: # a part's last setting stays in it
                        self.__create_single_setting(self.__pending_shared_setting)
                        self.__pending_shared_setting = None
                    if self.__last_row_group is not None: # so does a part's last row
                        self.__render_row_group(self.__last_row_group)
                        self.__last_row_group = None
                    if part == STT_SERVICE_PART:
                        render_stt_test(config_loader, lambda: getattr(_game_manager_ref, "stt", None) if _game_manager_ref is not None else None)
            self.__show_columns_with_their_switch(columns_by_switch)
            self.__grey_out_stt_settings()
        return True

    def __grey_out_stt_settings(self) -> None:
        """On the Speech-to-Text page, settings that can't change anything are greyed out (not hidden, so the pairs stay side by side), as soon
        as the page loads and after each change: PTT Hotkey while Enable PTT is off, Refresh Frequency while Proactive Mode is off, and
        Catch First Names unless the chosen service takes the names as separate words"""
        def ui_of(identifier: str) -> Any:
            component = self.__config_value_to_ui_element.get(self.__setting(identifier))
            return component if component is not None and hasattr(component, "_id") else None

        root = gr.context.Context.root_block
        for target, switch in GREYED_UNLESS_ON.items():
            target_ui, switch_ui = ui_of(target), ui_of(switch)
            if target_ui is None or switch_ui is None:
                continue
            def stt_greying(on):
                return gr.update(interactive=bool(on))
            switch_ui.change(stt_greying, switch_ui, target_ui, show_progress="hidden")
            if root is not None:
                root.load(stt_greying, switch_ui, target_ui, show_progress="hidden")

        names_ui = ui_of("stt_first_names")
        lists = [ui_of(identifier) for identifier in ("stt_service", "stt_online_service", "stt_custom_format")]
        if names_ui is None or any(ui is None for ui in lists):
            return
        def stt_names_greying(service, online_service, custom_format):
            return gr.update(interactive=takes_name_list(service, online_service, custom_format))
        for list_ui in lists:
            list_ui.change(stt_names_greying, lists, names_ui, show_progress="hidden")
        if root is not None:
            root.load(stt_names_greying, lists, names_ui, show_progress="hidden")

    def __render_every_npc(self, config_loader: ConfigLoader, part: str, settings: list[ConfigValue], key_panel: Callable[[Any], None] | None,
                           key_missing: bool, shown_model_ui: Any, model_settings_uis: list[ModelSettingsUI], used_model: tuple | None = None,
                           edit_ui: Any = None) -> None:
        """A service's Global settings for <service> (folded; open while *key_missing*), with *key_panel* drawing Your key at its top. For
        an online service, the model's own settings follow (see __render_model_settings)"""
        models = ServiceModels.of(part)
        with gr.Column(elem_id=sound_part_id(part)):
            if models is None or used_model is None or edit_ui is None:
                with gr.Accordion(every_npc_part(part), open=key_missing) as fold:
                    if key_panel is not None:
                        key_panel(fold)
                    self.__render_settings(settings)
            else:
                model_settings_uis.append(self.__render_model_settings(config_loader, part, models, settings, shown_model_ui, used_model,
                                                                       edit_ui, key_panel, key_missing))

    def __render_model_settings(self, config_loader: ConfigLoader, part: str, models: ServiceModels, settings: list[ConfigValue],
                                shown_model_ui: Any, used_model: tuple, edit_ui: Any, key_panel: Callable[[Any], None] | None = None,
                                key_missing: bool = False) -> ModelSettingsUI:
        """An online service's Global settings for <service> (folded): Your key (folded, drawn by *key_panel*) and the settings for every
        model (Audio tags, Directions, Volume), hidden when the Model it speaks with (*used_model*, next to TTS Service) skips them.
        Then Settings for <model> (folded) for the model picked next to Settings for (*edit_ui*): Use <model> for <service> when the
        service speaks with another, the settings each model keeps its own value of, and Settings Mantella doesn't have yet (folded)"""
        style = ServiceStyle(config_loader, part)
        used = models.picked(config_loader)
        shown = style.shown_model() or used
        per_model_names = {setting.name for setting in style.per_model_settings()}
        extra = EXTRA_REQUESTS.get(part)
        extra_cf = next((cf for cf in settings if extra is not None and cf.identifier == extra.name), None)
        for_every_model = [cf for cf in settings if cf.identifier != models.setting and cf.identifier not in per_model_names]
        per_model = [cf for cf in settings if cf.identifier in per_model_names and cf is not extra_cf]
        every_model_columns: dict[str, Any] = {}
        columns: dict[str, Any] = {}

        def in_column(cf: ConfigValue, model: ServiceModel, found: dict[str, Any]) -> None:
            with gr.Column(visible=model.takes(cf.identifier)) as column:
                self.__render_settings([cf])
            found[cf.identifier] = column

        def in_rows(row_settings: list[ConfigValue], model: ServiceModel, found: dict[str, Any]) -> None: # two to a row (two_by_two)
            for row in two_by_two(row_settings):
                with gr.Row():
                    for i, cf in enumerate(row):
                        self.__second_in_row = i > 0
                        in_column(cf, model, found)
                self.__second_in_row = False

        extra_intro_ui = None
        with gr.Accordion(every_npc_part(part), open=key_missing) as fold:
            if key_panel is not None:
                key_panel(fold)
            in_rows(for_every_model, used, every_model_columns)
        with gr.Accordion(ModelSettingsUI.heading(shown), open=False) as heading_ui:
            use_btn = gr.Button(ModelSettingsUI.use_label(part, shown), size="sm", visible=shown.id != used.id)
            in_rows(per_model, shown, columns)
            shared_ui = None
            if part == OPENROUTER_GROUP: # HeyGen's models: the HeyGen section's Similarity and Expressiveness, shared with it
                section = {name: self.__config_value_to_ui_element.get(self.__identifier_to_config_value.get(name))
                           for name in ("heygen_similarity", "heygen_expressiveness")}
                shared_ui = SharedSettingsUI(config_loader, shown.id, {n: c for n, c in section.items() if c is not None})
            if extra_cf is not None:
                with gr.Accordion(EXTRA_REQUEST_LABEL, open=False, elem_classes="voice-clips-subsection"):
                    extra_intro_ui = gr.Markdown(ModelSettingsUI.extra_intro(part, shown))
                    in_column(extra_cf, shown, columns)
        values = {cf.identifier: self.__config_value_to_ui_element.get(cf) for cf in [*per_model, *([extra_cf] if extra_cf else [])]}
        used_ui, note_ui, _ = used_model
        ui = ModelSettingsUI(config_loader, part, used_ui, note_ui, every_model_columns, edit_ui, heading_ui, extra_intro_ui, use_btn, columns,
                             {name: component for name, component in values.items() if component is not None}, shown_model_ui)
        ui.wire()
        if shared_ui is not None and hasattr(edit_ui, "_id"):
            shared_ui.wire(edit_ui)
        return ui

    def __render_folded_part(self, name: str, settings: list[ConfigValue], intro: str | None = None):
        """Settings in a part of the page that starts folded, e.g. XTTS or Advanced, under its intro line if it has one"""
        if self.__pending_shared_setting is not None: # a setting from above doesn't share a row with this part's first
            self.__create_single_setting(self.__pending_shared_setting)
            self.__pending_shared_setting = None
        with gr.Accordion(label=name, open=False):
            if intro:
                gr.Markdown(intro)
            self.__render_settings(settings)

    def __render_settings(self, settings: list[ConfigValue]):
        """Settings drawn where the page is now. A setting waiting to share a row, and row groups, stay here.
        Settings that only show while another has a value (shown_when) get a column of their own, as in a section. Those with the same
        conditions share it, so they can share a row"""
        columns_by_switch: dict[tuple[str, ...], list[gr.Column]] = {}
        for conditions, together in itertools.groupby(settings, key=lambda cf: shown_when_conditions(cf.shown_when)):
            column = None
            if conditions:
                self.__finish_rows() # the settings above don't belong in the column
                column = gr.Column(visible=all(self.__condition_holds_now(c) for c in conditions))
                column.__enter__()
                columns_by_switch.setdefault(conditions, []).append(column)
            for cf in together:
                cf.accept_visitor(self)
            self.__close_shown_when_column(column)
        self.__finish_rows()
        self.__show_columns_with_their_switch(columns_by_switch)

    def __finish_rows(self) -> None:
        """Draws the settings that still wait for others to share their row with, where the page is now"""
        if self.__pending_shared_setting is not None:
            self.__create_single_setting(self.__pending_shared_setting)
            self.__pending_shared_setting = None
        self.__last_row_group = None
        for group_id in list(self.__row_groups.keys()):
            self.__render_row_group(group_id)

    def __close_shown_when_column(self, column: gr.Column | None):
        """Ends a column of settings that only show while a switch is on. Its last settings stay in it"""
        if column is None:
            return
        self.__finish_rows()
        column.__exit__(None, None, None)

    def __embed_after_setting(self, config_value: ConfigValue) -> None:
        """Controls drawn right under a setting: the Key box under the Online Service list, and under Custom Service's Model and Time Limit"""
        if self.__config_loader is None or config_value.identifier not in ("stt_online_service", "stt_custom_timeout"):
            return
        def refresh_running_key():
            if _game_manager_ref is not None and hasattr(_game_manager_ref, "refresh_stt_key"):
                _game_manager_ref.refresh_stt_key()
        def llm_api() -> str:
            setting = self.__setting("llm_api")
            return str(setting.value) if setting is not None else ""
        if config_value.identifier == "stt_online_service":
            render_key_box(self.__config_value_to_ui_element.get(config_value), refresh_running_key, llm_api)
        else:
            render_key_box(None, refresh_running_key, llm_api, custom=True)

    def __current_value(self, condition: str) -> Any:
        """The value of the setting a shown_when condition looks at"""
        setting = self.__setting(condition.partition("=")[0])
        return setting.value if setting is not None else None

    def __setting(self, identifier: str) -> ConfigValue | None:
        """A setting by its identifier, also before it is drawn"""
        setting = self.__identifier_to_config_value.get(identifier)
        if setting is None and self.__config_loader is not None:
            try:
                setting = self.__config_loader.definitions.get_config_value_definition(identifier)
            except Exception:
                setting = None
        return setting

    def __show_columns_with_their_switch(self, columns_by_switch: dict[tuple[str, ...], list[Any]]):
        """Shows the settings that depend on switches and lists while every condition holds, and hides them otherwise"""
        for conditions, columns in columns_by_switch.items():
            components = []
            for condition in conditions:
                switch = self.__identifier_to_config_value.get(condition.partition("=")[0])
                components.append(self.__config_value_to_ui_element.get(switch) if switch else None)
            if any(component is None or not hasattr(component, "_id") for component in components):
                continue
            def show_or_hide(*values, conditions=conditions, count=len(columns)):
                visible = all(condition_holds(c, v) for c, v in zip(conditions, values))
                # Gradio takes a single output's value as it is, so one column gets a single update, not a list of one
                updates = [gr.update(visible=visible)] * count
                return updates[0] if count == 1 else updates
            for component in dict.fromkeys(components): # each setting once, even when two conditions look at it
                component.change(show_or_hide, components, columns, show_progress="hidden")

    def __link_action_lists(self, group: ConfigValueGroup):
        """The Actions section: a click or Default in Actions: Global Settings changes every kind's list, and one in a kind's list shows
        again what is on in every list"""
        every = next((cf for cf in group.value if isinstance(cf, ConfigValueAllActionTicks)), None)
        if every is None:
            return
        every_ui = self.__config_value_to_ui_element.get(every)
        kind_uis = [self.__config_value_to_ui_element.get(kind) for kind in every.kinds]
        if every_ui is None or any(ui is None or not hasattr(ui, "_id") for ui in [every_ui, *kind_uis]):
            return

        def every_list() -> list[Any]:
            return [gr.update(value=every.value)] + [gr.update(value=kind.value) for kind in every.kinds]

        def on_every_ticks(ticked: list[str] | None) -> list[Any]:
            self.__on_change(every, list(ticked or []))
            return every_list()

        def on_every_default() -> list[Any]:
            every.reset()
            return every_list()

        every_ui.input(on_every_ticks, every_ui, [every_ui, *kind_uis], show_progress="hidden")
        every_default = self.__action_list_defaults.get(every.identifier)
        if every_default is not None and hasattr(every_default, "_id"):
            every_default.click(on_every_default, None, [every_ui, *kind_uis], show_progress="hidden")

        for kind, kind_ui in zip(every.kinds, kind_uis):
            def on_kind_ticks(ticked: list[str] | None, kind=kind) -> list[Any]:
                self.__on_change(kind, kind.resolve_ticks(list(kind.value), list(ticked or [])))
                return [gr.update(value=kind.value), gr.update(value=every.value)]

            def on_kind_default(kind=kind) -> list[Any]:
                self.__on_change(kind, list(kind.default_value))
                return [gr.update(value=kind.value), gr.update(value=every.value)]

            kind_ui.input(on_kind_ticks, kind_ui, [kind_ui, every_ui], show_progress="hidden")
            kind_default = self.__action_list_defaults.get(kind.identifier)
            if kind_default is not None and hasattr(kind_default, "_id"):
                kind_default.click(on_kind_default, None, [kind_ui, every_ui], show_progress="hidden")

    def __grey_out_talk_settings(self, group: ConfigValueGroup):
        """The talk settings of each set in the section: "who still speaks", Replies in between and Extra rounds are greyed out (not hidden)
        while they can't change anything (conversation_definitions.greyed_choices), as soon as the page loads and after each change"""
        identifiers = {value.identifier for value in group.value}
        for kind in [SHARED] + TALK_KINDS:
            keys = [talk_key(kind, setting) for setting in (WHO_MUST_SPEAK, AT_REPLY_LIMIT, REPLIES_IN_BETWEEN, EXTRA_ROUNDS)]
            if not set(keys) <= identifiers:
                continue
            components = [self.__config_value_to_ui_element.get(self.__identifier_to_config_value.get(key)) for key in keys]
            if any(component is None or not hasattr(component, "_id") for component in components):
                continue
            must_speak_ui, at_limit_ui, between_ui, rounds_ui = components
            outputs = [at_limit_ui, between_ui, rounds_ui]
            for trigger in (must_speak_ui.change, at_limit_ui.change, rounds_ui.change):
                trigger(talk_greying, [must_speak_ui, at_limit_ui, rounds_ui], outputs, show_progress="hidden")
            root = gr.context.Context.root_block
            if root is not None:
                root.load(talk_greying, [must_speak_ui, at_limit_ui, rounds_ui], outputs, show_progress="hidden")
            # The line under "who still speaks": who that is with the boxes ticked now
            line_ui = self.__right_now_lines.get(keys[1])
            if line_ui is not None:
                def describe(must_speak: list[str] | None, picked: str | None, kind=kind) -> str:
                    return who_still_speaks_now(kind, list(must_speak or []), picked or "")
                for trigger in (must_speak_ui.change, at_limit_ui.change) + ((root.load,) if root is not None else ()):
                    trigger(describe, [must_speak_ui, at_limit_ui], line_ui, show_progress="hidden")

    def visit_ConfigValueInt(self, config_value: ConfigValueInt):
        def create_input_component(raw_config_value: ConfigValue) -> gr.Number:
            config_value = typing.cast(ConfigValueInt, raw_config_value)
            return gr.Number(value=config_value.value,
                        precision=0,
                        show_label=False, 
                        container=False)
        
        self.__create_config_value_ui_element(config_value, create_input_component)

    def visit_ConfigValueFloat(self, config_value: ConfigValueFloat):
        def create_input_component(raw_config_value: ConfigValue) -> gr.Number | gr.Slider:
            config_value = typing.cast(ConfigValueFloat, raw_config_value)
            if ConfigValueTag.slider in config_value.tags:
                return gr.Slider(value=config_value.value, minimum=config_value.min_value, maximum=config_value.max_value, step=0.1,
                                 show_label=False, container=False)
            return gr.Number(value=config_value.value,
                    precision=2,
                    show_label=False, 
                    container=False,
                    step=0.1)
        
        self.__create_config_value_ui_element(config_value, create_input_component)

    def visit_ConfigValueBool(self, config_value: ConfigValueBool):
        if config_value.identifier in {
            "save_summary_now_also_save_inner_thoughts",
            "save_summary_now_also_save_personal_reflection",
            "enable_bio_section_filter_for_memory",
        }:
            return
        def create_input_component(raw_config_value: ConfigValue) -> gr.Checkbox:
            config_value = typing.cast(ConfigValueBool, raw_config_value)
            return gr.Checkbox(label = config_value.name,
                                    value=config_value.value,
                                    show_label=False, 
                                    container=False,elem_classes="checkboxelement")
        
        self.__create_config_value_ui_element(config_value, create_input_component)

    def visit_ConfigValueString(self, config_value: ConfigValueString):
        if config_value.identifier == "bio_sections_to_exclude":
            return
        def create_input_component(raw_config_value: ConfigValue) -> gr.Text:
            config_value = typing.cast(ConfigValueString, raw_config_value)
            
            # Special handling for real world timestamp - make it readonly
            if config_value.identifier == "real_world_timestamp":
                return gr.Text(
                    value=config_value.value,
                    show_label=False,
                    container=False,
                    max_lines=1,
                    interactive=False,
                    placeholder="Click 'Get Timestamp' to display current date and time"
                )
            
            # Special handling for example profile JSON - make it readonly
            if config_value.identifier == "example_profile_json":
                return gr.Text(
                    value=config_value.value,
                    show_label=False,
                    container=False,
                    lines=15,  # Show all the JSON
                    max_lines=15,
                    elem_classes="multiline-textbox",
                    interactive=False  # Make it readonly
                )
            
            # Special handling for profile parameters - always allow multi-line
            if config_value.identifier == "profile_parameters":
                return gr.Text(
                    value=config_value.value,
                    show_label=False,
                    container=False,
                    lines=10,  # Start with 10 lines for JSON input
                    max_lines=20,  # Allow up to 20 lines
                    elem_classes="multiline-textbox",
                    placeholder="Enter JSON parameters here...\nExample:\n{\n  \"temperature\": 0.8,\n  \"max_tokens\": 250\n}"
                )
            
            # Special handling for LLM pools - always allow multi-line
            if config_value.identifier in [
                "llm_pool_one_on_one",
                "llm_pool_multi_npc",
                "sequential_llm_pool_one_on_one",
                "sequential_llm_pool_multi_npc",
            ]:
                is_sequential = config_value.identifier.startswith("sequential_")
                pool_kind = "sequential " if is_sequential else ""
                pool_type = "one-on-one" if "one_on_one" in config_value.identifier else "multi-NPC"
                return gr.Text(
                    value=config_value.value,
                    show_label=False,
                    container=False,
                    lines=6 if self.__on_a_line else 8,  # the example below takes 6
                    max_lines=15,  # Allow up to 15 lines
                    elem_classes="multiline-textbox",
                    placeholder=f"Enter JSON array for {pool_kind}{pool_type} LLM pool...\nExample:\n[\n  {{\"service\": \"OpenRouter\", \"model\": \"deepseek/deepseek-chat\"}},\n  {{\"service\": \"OpenAI\", \"model\": \"gpt-4o-mini\"}}\n]"
                )
            
            # An online service's Settings Mantella doesn't have yet: fields written as JSON
            if config_value.identifier.endswith("_extra_request"):
                return gr.Text(value=config_value.value, show_label=False, container=False, lines=3, max_lines=12,
                               elem_classes="multiline-textbox", placeholder='{"speed": 1.1}')

            if config_value.identifier in STRETCHABLE_LISTS:
                # The same lines and max_lines: Gradio then leaves the height alone, so a stretched box stays stretched while typing
                return gr.Text(value=config_value.value, show_label=False, container=False, lines=STRETCHABLE_LIST_LINES,
                               max_lines=STRETCHABLE_LIST_LINES, elem_classes="multiline-textbox")

            count_rows = self.__count_rows_in_text(config_value.value)
            if PromptProfileManager.is_known_type(config_value.identifier):
                # A prompt: always a text area, so its tags, variables and sections can be coloured (also a one-line prompt, which grows as it wraps)
                return gr.Text(value=config_value.value,
                        show_label=False,
                        container=False,
                        lines=count_rows,
                        max_lines=max(20, count_rows),
                        elem_classes=["multiline-textbox", *prompt_box_classes(config_value.identifier)])
            if count_rows == 1:
                return gr.Text(value=config_value.value,
                        show_label=False, 
                        container=False,
                        max_lines=1)
            else:
                return gr.Text(value=config_value.value,
                        show_label=False, 
                        container=False,
                        lines= count_rows,
                        elem_classes="multiline-textbox")
        
        # Add reload button for character data reload functionality and model profile buttons
        additional_buttons = []
        if config_value.identifier == "reload_character_data":
            def on_reload_click() -> str:
                """Handle the reload character data button click"""
                global _game_manager_ref
                try:
                    # Log that the button was clicked
                    log.info("Attempting character data reload via UI button...")
                    
                    # Use the global game manager reference
                    if _game_manager_ref:
                        log.info("Game manager reference found. Calling reload_character_data()...")
                        success = _game_manager_ref.reload_character_data()
                        if success:
                            log.info("Character data reloaded successfully!")
                            return " Character data reloaded successfully!"
                        else:
                            log.error("reload_character_data() returned False.")
                            return " Reload failed. Check logs for details."
                    else:
                        log.warning("Button clicked, but game manager reference is not set. The game might not have been started.")
                        return " Game not started. Please start the game first."
                        
                except Exception as e:
                    log.error(f"Error during character data reload: {e}", exc_info=True)
                    return f" An error occurred: {str(e)}"

            additional_buttons.append(("Reload", on_reload_click))

        elif config_value.identifier == "save_summary_now":
            def on_save_summary_click() -> str:
                """Trigger summary/log saving without ending the current conversation."""
                global _game_manager_ref
                try:
                    if _game_manager_ref:
                        log.info("Manual summary trigger via UI button (will save summary/log if enabled)...")
                        ok = _game_manager_ref.save_summary_only()
                        if ok:
                            return " Summary/log save triggered (conversation continues)."
                        return " No active conversation to summarize."
                    else:
                        log.warning("Manual summary clicked, but game manager reference is not set. The game might not have been started.")
                        return " Game not started. Please start the game first."
                except Exception as e:
                    log.error(f"Error triggering summary-only via UI: {e}", exc_info=True)
                    return f" An error occurred: {str(e)}"

            additional_buttons.append(("Save Summary", on_save_summary_click))

        elif config_value.identifier == "save_inner_thoughts_now":
            def on_save_inner_thoughts_click() -> str:
                """Trigger private-thought saving without ending the current conversation."""
                global _game_manager_ref
                try:
                    if _game_manager_ref:
                        log.info("Manual inner-thoughts trigger via UI button...")
                        ok = _game_manager_ref.save_inner_thoughts_only()
                        if ok:
                            return " Inner thoughts save triggered (conversation continues)."
                        return " No active conversation to save thoughts for."
                    else:
                        log.warning("Manual inner thoughts clicked, but game manager reference is not set. The game might not have been started.")
                        return " Game not started. Please start the game first."
                except Exception as e:
                    log.error(f"Error triggering inner-thoughts save via UI: {e}", exc_info=True)
                    return f" An error occurred: {str(e)}"

            additional_buttons.append(("Save Inner Thoughts", on_save_inner_thoughts_click))

        elif config_value.identifier == "save_personal_reflection_now":
            def on_save_personal_reflection_click() -> str:
                """Trigger personal-reflection saving without ending the current conversation."""
                global _game_manager_ref
                try:
                    if _game_manager_ref:
                        log.info("Manual personal-reflection trigger via UI button...")
                        ok = _game_manager_ref.save_personal_reflection_only()
                        if ok:
                            return " Personal reflection save triggered (conversation continues)."
                        return " No active conversation to save personal reflections for."
                    else:
                        log.warning("Manual personal reflection clicked, but game manager reference is not set. The game might not have been started.")
                        return " Game not started. Please start the game first."
                except Exception as e:
                    log.error(f"Error triggering personal-reflection save via UI: {e}", exc_info=True)
                    return f" An error occurred: {str(e)}"

            additional_buttons.append(("Save Personal Reflection", on_save_personal_reflection_click))
        
        elif config_value.identifier == "real_world_timestamp":
            def on_get_timestamp_click() -> str:
                """Display the current real-world timestamp as Unix timestamp (seconds since epoch)."""
                from datetime import datetime, timezone
                try:
                    return str(int(datetime.now(timezone.utc).timestamp()))
                except Exception as e:
                    log.error(f"Error getting timestamp: {e}")
                    return f"Error: {str(e)}"
            additional_buttons.append(("Get Timestamp", on_get_timestamp_click))
        
        # Add model profile management buttons
        elif config_value.identifier == "profile_parameters":
            def on_save_profile_click() -> str:
                """Handle save profile button click"""
                log.info("Save Profile button clicked")
                try:
                    # Get values from profile config fields
                    service = self.__identifier_to_config_value.get("profile_selected_service", None)
                    model = self.__identifier_to_config_value.get("profile_selected_model", None)
                    parameters_json = self.__identifier_to_config_value.get("profile_parameters", None)
                    
                    models_log.debug(f"Profile save attempt - Service: {service.value if service else 'None'}, Model: {model.value if model else 'None'}")
                    
                    # Check if config values exist
                    if not all([service, model, parameters_json]):
                        models_log.error("Missing profile configuration fields")
                        return " Please select Service, Model, and enter Parameters"
                    
                    # Check if values are not empty/default
                    if not service.value or service.value.strip() == "":
                        models_log.error("Service not selected")
                        return " Please select a Service"
                    
                    if not model.value or model.value.strip() == "" or model.value == "Select a service first":
                        models_log.error("Model not selected") 
                        return " Please select a Model"
                    
                    # Handle empty parameters - allow empty JSON object as default
                    parameters_text = parameters_json.value.strip() if parameters_json.value else ""
                    if not parameters_text:
                        # Default to empty JSON object if no parameters provided
                        parameters_text = "{}"
                        parameters_json.value = parameters_text
                    
                    # Parse JSON parameters
                    try:
                        import json
                        parameters = json.loads(parameters_text)
                        if not isinstance(parameters, dict):
                            models_log.error("Parameters is not a JSON object")
                            return " Parameters must be a JSON object"
                    except json.JSONDecodeError as e:
                        models_log.error(f"JSON parsing error: {e}")
                        return f" Invalid JSON: {str(e)}"
                    
                    # Create or update the profile
                    success = self.get_profile_manager().create_or_update_profile(
                        service.value,
                        model.value,
                        parameters
                    )
                    
                    if success:
                        models_log.info(f"Profile saved successfully for {service.value}/{model.value}")
                        # Update the parameters field with properly formatted JSON
                        formatted_json = json.dumps(parameters, indent=4)
                        parameters_json.value = formatted_json
                        return formatted_json
                    else:
                        models_log.error(f"Failed to save profile for {service.value}/{model.value}")
                        return " ❌ Failed to save profile. Check logs for details."
                        
                except Exception as e:
                    models_log.error(f"Error saving profile: {e}")
                    # Return current parameters unchanged on error
                    return f" ❌ Error: {str(e)}"
            
            def on_delete_profile_click() -> str:
                """Handle delete profile button click"""
                try:
                    service = self.__identifier_to_config_value.get("profile_selected_service", None)
                    model = self.__identifier_to_config_value.get("profile_selected_model", None)
                    
                    if not all([service, model]):
                        return " Please select Service and Model"
                    
                    # Map display names to short identifiers for profile ID
                    service_map = {
                        "OpenRouter": "or",
                        "NanoGPT": "nano", 
                        "OpenAI": "openai"
                    }
                    service_id = service_map.get(service.value, service.value.lower())
                    profile_id = f"{service_id}:{model.value}"
                    success = self.get_profile_manager().delete_profile(profile_id)
                    
                    if success:
                        models_log.info(f"Profile deleted successfully for {service.value}/{model.value}")
                        # Clear parameters to default
                        parameters_config = self.__identifier_to_config_value.get("profile_parameters")
                        if parameters_config:
                            default_json = """{
    "max_tokens": 5000,
    "temperature": 0.8,
    "top_p": 1.0,
    "frequency_penalty": 0.0,
    "presence_penalty": 0.0,
    "stop": ["#"]
}"""
                            parameters_config.value = default_json
                            return default_json
                    else:
                        models_log.error(f"Failed to delete profile for {service.value}/{model.value} (may not exist)")
                        # Return current parameters unchanged
                        parameters_config = self.__identifier_to_config_value.get("profile_parameters")
                        return parameters_config.value if parameters_config else ""
                        
                except Exception as e:
                    models_log.error(f"Error deleting profile: {e}")
                    # Return current parameters unchanged on error
                    parameters_config = self.__identifier_to_config_value.get("profile_parameters")
                    return parameters_config.value if parameters_config else ""
            
            additional_buttons.append(("Save", on_save_profile_click))
            additional_buttons.append(("Delete", on_delete_profile_click))
            
        self.__create_config_value_ui_element(config_value, create_input_component, False, True, True, additional_buttons)
    
    def __count_rows_in_text(self, text: str) -> int:
        count_CRLF = text.count("\r\n")
        count_newline = text.count("\n")
        return count_CRLF + (count_newline - count_CRLF) + 1

    def visit_ConfigValueSelection(self, config_value: ConfigValueSelection):
        # Define special handlers for different identifiers
        special_handlers: Dict[str, ModelConfig] = {
            "model": {
                "dependent_config": "llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "vision_model": {
                "dependent_config": "vision_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "multi_npc_model": {
                "dependent_config": "multi_npc_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "game_master_model": {
                "dependent_config": "game_master_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "game_master_decision_model": {
                "dependent_config": "game_master_decision_service",
                "model_list_getter": ClientBase.get_decision_model_list,
            },
            "summary_model": {
                "dependent_config": "summary_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "thoughts_model": {
                "dependent_config": "thoughts_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "reflection_model": {
                "dependent_config": "reflection_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "npc_event_model": {
                "dependent_config": "npc_event_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "fallback_model": {
                "dependent_config": "fallback_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "advanced_actions_model": {
                "dependent_config": "advanced_actions_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "proofread_model": {
                "dependent_config": "proofread_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "world_stories_writer_model": {
                "dependent_config": "world_stories_writer_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "world_stories_judge_model": {
                "dependent_config": "world_stories_judge_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "world_events_writer_model": {
                "dependent_config": "world_events_writer_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "world_events_judge_model": {
                "dependent_config": "world_events_judge_llm_api",
                "model_list_getter": ClientBase.get_model_list,
            },
            "profile_selected_model": {
                "dependent_config": "profile_selected_service",
                "model_list_getter": ClientBase.get_model_list,
            },
            "model_summaries": {
                "dependent_config": "llm_api",
                "model_list_getter": ClientBase.get_model_list,
            }
        }

        def update_model_list() -> gr.Dropdown:
            current_config = self.__identifier_to_config_value[config_value.identifier]
            handler = special_handlers.get(config_value.identifier)
            if handler:
                saved_service = llm_services.find(self.__identifier_to_config_value[handler["dependent_config"]].value)
                if saved_service is not None:
                    llm_services.ask(saved_service) # Update: ask the service again, never the list kept from earlier
            return create_input_component(current_config)

        stt_preset = next((p for p in ONLINE_PRESETS if p.model_setting == config_value.identifier), None)

        def update_speech_model_list() -> gr.Dropdown:
            """An online speech-to-text choice: the speech models its service lists, with the recommended ones first"""
            llm_api = self.__setting("llm_api")
            choices = speech_models(stt_preset, llm_api.value if llm_api is not None else "")
            return gr.Dropdown(value=config_value.value, choices=choices, multiselect=False, allow_custom_value=True, show_label=False, container=False)

        def create_input_component(raw_config_value: ConfigValue) -> gr.Dropdown:
            config_value = typing.cast(ConfigValueSelection, raw_config_value)
            

            
            # Handle special cases
            handler = special_handlers.get(config_value.identifier)
            if handler:
                service: str = self.__identifier_to_config_value[handler["dependent_config"]].value
                # Choose appropriate secret key file based on service and model type
                if config_value.identifier == 'vision_model':
                    secret_key_file = 'IMAGE_SECRET_KEY.txt'
                else:
                    from src.llm.key_file_resolver import key_file_resolver
                    # Use the first (primary) key file from the resolver
                    key_files = key_file_resolver.get_key_files_for_service(service, 'GPT_SECRET_KEY.txt')
                    secret_key_file = key_files[0] if key_files else 'GPT_SECRET_KEY.txt'
                default_model = 'openrouter/free'
                is_vision = True if config_value.identifier == 'vision_model' else False
                model_list = handler["model_list_getter"](service, secret_key_file, default_model, is_vision)
                selected_model = config_value.value
                
                # Leave an unselected summary-fallback model empty instead of replacing it with the default model
                if config_value.identifier in SUMMARY_FALLBACK_MODEL_IDS and not selected_model:
                    selected_model = None
                elif not model_list.is_model_in_list(selected_model):
                    selected_model = model_list.default_model
                    
                return gr.Dropdown(
                    value=selected_model,                        
                    choices=model_list.available_models,
                    multiselect=False,
                    allow_custom_value=model_list.allows_manual_model_input,
                    show_label=False,
                    container=False
                )
            

            
            # Default handling for non-special cases
            if config_value.identifier in ("tts_service", "tts_backup_service"):
                TTSDefinitions.refresh_voice_service_options(config_value) # the player's voice setups are listed too
            if config_value.identifier in SERVICE_SETTINGS:
                config_value.set_options(LLMServiceLists.choices()) # Your LLM services are listed too
            choices = config_value.options
            if config_value.option_labels:
                # (shown text, saved option): the dropdown shows the label, and the option is still what is saved. A saved value no
                # longer offered (a model that has ended) still shows its label
                shown = list(config_value.options)
                if config_value.value not in shown and config_value.value in config_value.option_labels:
                    shown.append(config_value.value)
                choices = [(config_value.option_labels.get(option, option), option) for option in shown]
            if ConfigValueTag.radio_buttons in config_value.tags:
                return gr.Radio(value=config_value.value, choices=choices, show_label=False, container=False)
            return gr.Dropdown(
                value=config_value.value,
                choices=choices,
                multiselect=False,
                allow_custom_value=config_value.allows_custom_value,
                show_label=False,
                container=False
            )

        # Add update button only for special cases
        additional_buttons: list[tuple[str, Callable[[], Any]]] = []
        if config_value.identifier in special_handlers:
            additional_buttons = [("Update", update_model_list)]
        elif stt_preset is not None and stt_preset.model_list: # ElevenLabs keeps its fixed list
            additional_buttons = [("Update", update_speech_model_list)]
        


        self.__create_config_value_ui_element(
            config_value,
            create_input_component,
            additional_buttons=additional_buttons
        )
        
        # Track model dependencies for later setup
        handler = special_handlers.get(config_value.identifier)
        if handler:
            self.__model_dependencies.append((config_value.identifier, handler["dependent_config"]))

    def visit_ConfigValueMultiSelection(self, config_value: ConfigValueMultiSelection):
        def create_input_component(raw_config_value: ConfigValue) -> Any:
            config_value = typing.cast(ConfigValueMultiSelection, raw_config_value)
            values: list[str | int | float] = []
            for s in config_value.value:
                values.append(s)
            if ConfigValueTag.tick_boxes in config_value.tags:
                return gr.CheckboxGroup(value=values, choices=config_value.options, show_label=False, container=False) # type: ignore
            return gr.Dropdown(value=values,                        
                choices=config_value.options, # type: ignore
                multiselect=True,
                allow_custom_value=False, 
                show_label=False,
                container=False)
            
        self.__create_config_value_ui_element(config_value, create_input_component)

    def visit_ConfigValuePath(self, config_value: ConfigValuePath):
        def on_pick_click() -> str | None:
            return config_value.show_file_or_path_picker_dialog()

        def create_input_component(raw_config_value: ConfigValue) -> gr.Text:
            config_value = typing.cast(ConfigValuePath, raw_config_value)
            return gr.Text(value=config_value.value, show_label=False, container=False, max_lines=1)
        
        self.__create_config_value_ui_element(config_value, create_input_component, True, True, True, [("Browse...", on_pick_click)])



def open_or_close(is_open: bool) -> tuple[bool, Any]:
    """The gear button of a line on the LLM page: opens its parameters and token count, or closes them again"""
    return not is_open, gr.update(visible=not is_open)


def talk_greying(must_speak: list[str] | None, at_reply_limit: str | None, extra_rounds: float | None) -> list[Any]:
    """Greys out "who still speaks", Replies in between and Extra rounds while they can't change anything"""
    greyed = greyed_choices(list(must_speak or []), at_reply_limit or "", extra_rounds)
    return [gr.update(interactive=not greyed[AT_REPLY_LIMIT]), gr.update(interactive=not greyed[REPLIES_IN_BETWEEN]),
            gr.update(interactive=not greyed[EXTRA_ROUNDS])]
