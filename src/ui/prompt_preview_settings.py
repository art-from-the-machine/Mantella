"""What the prompt preview shows as "With your current settings" and the model marked (yours): the situation conditions the settings on the page
make true right now, and the AI model each prompt goes to. The loaded settings only change with the next request from the game, so this
reads the page"""
from abc import ABC, abstractmethod
from typing import Any, Callable

from src.config.config_loader import ConfigLoader
from src.config.definitions.game_definitions import GameEnum
from src.tts.model_catalog import live_value
from src.tts.registry import voice_services
from src.tts.voice_tags import conditions_of

DIRECTOR = "director" # the prompt condition of Director Mode
DIRECTOR_MODE_SETTING = "multi_conversation_director_mode"
TURN_THOUGHTS = "turn_thoughts" # the prompt condition and the setting of Turn Thoughts
MODEL_NAME_END = " |" # a model list entry can carry details after its name ("name | context size"), as config_loader strips them

Read = Callable[[str], Any] # a setting's value as it is on the page, by its identifier


class IModelRule(ABC):
    @abstractmethod
    def model(self, read: Read) -> str:
        """The model the prompt goes to with these settings. Empty when the prompt isn't sent with them"""


class ModelSetting(IModelRule):
    """The model picked in one setting"""

    def __init__(self, setting: str) -> None:
        self.__setting = setting

    def model(self, read: Read) -> str:
        name = str(read(self.__setting) or "")
        return name.split(MODEL_NAME_END)[0].strip()


class Switched(IModelRule):
    """One rule while a switch is on, another while it is off"""

    def __init__(self, switch: str, on: IModelRule, off: IModelRule) -> None:
        self.__switch, self.__on, self.__off = switch, on, off

    def model(self, read: Read) -> str:
        return (self.__on if read(self.__switch) else self.__off).model(read)


class OwnModelOrSummary(IModelRule):
    """A memory task's own model, unless it follows the Summary model or has none (game_manager.create_thoughts_client)"""

    def __init__(self, use_summary_switch: str, own: str, summary: str) -> None:
        self.__use_summary_switch, self.__own, self.__summary = use_summary_switch, ModelSetting(own), ModelSetting(summary)

    def model(self, read: Read) -> str:
        own = "" if read(self.__use_summary_switch) else self.__own.model(read)
        return own or self.__summary.model(read)


class NotSent(IModelRule):
    def model(self, read: Read) -> str:
        return ""


SINGLE_NPC = ModelSetting("model")
MULTI_NPC = ModelSetting("multi_npc_model") # also chosen for prompts that go to the Single NPC Model when only one NPC takes part
GAME_MASTER = Switched("game_master_use_decision_model", ModelSetting("game_master_decision_model"), ModelSetting("game_master_model"))
DECISION_ONLY = Switched("game_master_use_decision_model", ModelSetting("game_master_decision_model"), NotSent())
EVENT_GENERATOR = ModelSetting("npc_event_model")
SUMMARY = ModelSetting("summary_model")

# The model each prompt goes to (game_manager.py builds the clients, output_manager.py picks the one for NPC replies).
# A prompt that is only part of another one goes to that one's model
PROMPT_MODELS: dict[str, IModelRule] = {
    "skyrim_prompt": SINGLE_NPC,
    "skyrim_npc_initiative_prompt": SINGLE_NPC,
    "skyrim_npc_initiative_opener": SINGLE_NPC,
    "decensor_handshake_prompt": SINGLE_NPC,
    "decensor_assistant_prompt": SINGLE_NPC,
    "skyrim_multi_npc_prompt": MULTI_NPC,
    "skyrim_multi_npc_director_prompt": MULTI_NPC,
    "skyrim_radiant_prompt": MULTI_NPC,
    "radiant_start_prompt": MULTI_NPC,
    "radiant_end_prompt": MULTI_NPC,
    "skyrim_game_master_npc_prompt": MULTI_NPC,
    "skyrim_shout_group_answer_note": MULTI_NPC,
    "skyrim_npc_event_wind_down_prompt": MULTI_NPC,
    "skyrim_game_master_prompt": GAME_MASTER,
    "skyrim_shout_decision_addressed_criteria": GAME_MASTER,
    "skyrim_shout_decision_event_part_criteria": GAME_MASTER,
    "skyrim_npc_initiative_decision_instructions": GAME_MASTER,
    "skyrim_npc_initiative_decision_npc_criteria": GAME_MASTER,
    "skyrim_npc_initiative_decision_nobody_criteria": GAME_MASTER,
    "skyrim_game_master_decision_instructions": DECISION_ONLY,
    "skyrim_game_master_decision_npc_criteria": DECISION_ONLY,
    "skyrim_game_master_decision_player_criteria": DECISION_ONLY,
    "skyrim_shout_decision_nearby_criteria": DECISION_ONLY,
    "skyrim_shout_decision_nobody_criteria": DECISION_ONLY,
    "skyrim_shout_decision_not_addressed_criteria": DECISION_ONLY,
    "skyrim_shout_decision_event_not_part_criteria": DECISION_ONLY,
    "skyrim_npc_event_generator_prompt": EVENT_GENERATOR,
    "skyrim_conversation_event_generator_prompt": EVENT_GENERATOR,
    "memory_prompt": SUMMARY,
    "resummarize_prompt": SUMMARY,
    "inner_monologue_prompt": OwnModelOrSummary("thoughts_use_summary_model", "thoughts_model", "summary_model"),
    "personal_reflection_prompt": OwnModelOrSummary("reflection_use_summary_model", "reflection_model", "summary_model"),
    "vision_prompt": Switched("custom_vision_model", ModelSetting("vision_model"), NotSent()),
    "advanced_actions_prompt": Switched("advanced_actions_own_model", ModelSetting("advanced_actions_model"), NotSent()),
    "proofread_prompt": Switched("proofread", ModelSetting("proofread_model"), NotSent()),
    "world_stories_creation_prompt": ModelSetting("world_stories_writer_model"), # Also sent while World Stories is off, by the buttons
    "world_stories_step_prompt": ModelSetting("world_stories_writer_model"),
    "world_stories_judge_prompt": ModelSetting("world_stories_judge_model"),
    "world_stories_waiting_prompt": ModelSetting("world_stories_judge_model"),
    "world_events_creation_prompt": ModelSetting("world_events_writer_model"), # Also sent while World Events is off, by the buttons
    "world_events_judge_prompt": ModelSetting("world_events_judge_model"),
    "world_stories_creation_format": ModelSetting("world_stories_writer_model"), # The answer formats follow their prompts
    "world_stories_step_format": ModelSetting("world_stories_writer_model"),
    "world_stories_judge_format": ModelSetting("world_stories_judge_model"),
    "world_stories_waiting_format": ModelSetting("world_stories_judge_model"),
    "world_events_creation_format": ModelSetting("world_events_writer_model"),
    "world_events_judge_format": ModelSetting("world_events_judge_model"),
}


class IPageSettings(ABC):
    @abstractmethod
    def conditions(self) -> frozenset[str]:
        """The situation conditions the settings make true now: director with Director Mode on, and the voice tag conditions of
        the TTS Service with its Audio tags and Directions as they are"""

    @abstractmethod
    def model_for(self, prompt_type: str) -> str:
        """The AI model this prompt goes to with the settings now. Empty when it isn't sent with them"""


class _LiveSettings:
    """The settings as they are on the page, read like the loaded config's attributes, for a voice service's voice_tags"""

    def __init__(self, config: ConfigLoader) -> None:
        self._config = config

    @property
    def definitions(self) -> Any:
        return self._config.definitions

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return live_value(self._config, name)


class PageSettings(IPageSettings):
    def __init__(self, config: ConfigLoader) -> None:
        self.__config = config

    def conditions(self) -> frozenset[str]:
        live = _LiveSettings(self.__config)
        found: set[str] = set()
        if live_value(self.__config, DIRECTOR_MODE_SETTING, False) and self.__config.game.base_game != GameEnum.FALLOUT4:
            found.add(DIRECTOR)
        if live_value(self.__config, TURN_THOUGHTS, True):
            found.add(TURN_THOUGHTS)
        service = voice_services.find(self.__config.chosen_voice_service_name())
        if service is not None and service.voice_tags is not None:
            try:
                found |= conditions_of(service.voice_tags(live))
            except Exception:
                pass # A service that can't say what it takes makes none of them true, as in a conversation (voice_tags.tags_for)
        return frozenset(found)

    def model_for(self, prompt_type: str) -> str:
        rule = PROMPT_MODELS.get(prompt_type)
        return rule.model(lambda setting: live_value(self.__config, setting)) if rule is not None else ""
