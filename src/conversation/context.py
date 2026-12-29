import fnmatch
import os
from typing import Any, Callable, Hashable, List, TYPE_CHECKING
import re
from src.conversation.action import Action
from src.http.communication_constants import communication_constants
from src.conversation.conversation_log import conversation_log
from src.characters_manager import Characters
from src.remember.remembering import Remembering
from src.heard_lines.heard_line import HeardLine
from src import utils
from src.utils import day_suffix, format_day_stamp, get_time_group
from src.character_manager import Character
from src.config.config_loader import ConfigLoader
from src.config.definitions.prompt_definitions import PromptDefinitions
from src.prompt_conditions import apply_model_conditions
from src.prompt_label import label_prompt
from src.llm.llm_client import LLMClient
from src.config.definitions.game_definitions import GameEnum
from src.lorebook_manager import LorebookManager
from src.prompt_profile_manager import PromptSectionError
from src.tts import voice_tags
from src.bio_section_filter import apply_bio_section_filter, should_filter_conversation_bios
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_prompt_logger, get_topic_logger

log = get_topic_logger(LogTopic.CONVERSATION)
ai_replies_log = get_topic_logger(LogTopic.AI_REPLIES)
ai_replies_prompt_log = get_prompt_logger(LogTopic.AI_REPLIES)
characters_log = get_topic_logger(LogTopic.CHARACTERS)
voices_log = get_topic_logger(LogTopic.VOICES)
_voice_tag_warnings: set[str] = set() # The prompts the player was already told don't mention voice tags: once each per run

NOBODY_DESCRIBED = "nobody" # {nearby_bios} when none of the people nearby the Game Master may pick are described

if TYPE_CHECKING:
    from src.conversation.bystanders import ShoutState
    from src.conversation.npc_event import NpcEvent


def append_reflection_to_bio(bio: str, character: Character, rememberer: Remembering, world_id: str, player_name: str | None) -> str:
    """Append the latest wrapped personal reflection after the filtered bio."""
    from src.remember.personal_reflection import wrap_personal_reflection
    reflection = wrap_personal_reflection(rememberer.get_character_personal_reflection(character, world_id))
    if not reflection:
        return bio
    reflection = utils.resolve_player_name_placeholder(reflection, player_name)
    if bio:
        return f"{bio.rstrip()}\n\n{reflection}"
    return reflection


def build_bios_and_summaries_text(characters: list[Character], config: ConfigLoader, rememberer: Remembering, world_id: str, player_name: str | None,
                                  contains_player: bool, include_memories: bool = True, always_multi_npc: bool = False, hide_player: bool = False) -> str:
    """Gets the bios and summaries combined for each character, the text of the {bios_and_summaries} prompt variable

    Args:
        player_name (str | None): fills {player_name} in the texts. None or empty for "the player"
        contains_player (bool): the player takes part, so the configured bio sections are filtered out
        always_multi_npc (bool): uses the multi-NPC layout even for a single character
        hide_player (bool): Director Mode: memories leave out the heard lines that tell about the player

    Returns:
        str: the bios and summaries paired together for each character
    """
    character_sections = []
    is_multi_npc = always_multi_npc or len(characters) > 1
    wrap_thought = None
    if include_memories and is_multi_npc:
        from src.remember.inner_monologue import wrap_private_thought
        wrap_thought = wrap_private_thought
    is_bio_filter_enabled = should_filter_conversation_bios(config, contains_player=contains_player)

    for character in characters:
        # Get the bio
        bio = utils.resolve_player_name_placeholder(character.bio, player_name)
        bio = apply_bio_section_filter(bio, character.name, config, enabled=is_bio_filter_enabled)
        bio = append_reflection_to_bio(bio, character, rememberer, world_id, player_name)

        # Get the summary for this specific character using the new interface method
        summary = ""
        if include_memories:
            summary = rememberer.get_character_summary(character, world_id, hide_player=hide_player)
            if summary:
                summary = utils.resolve_player_name_placeholder(summary, player_name)

        # Single NPC: private thoughts use {private_thoughts}. Multi-NPC: append to this memory.
        if not is_multi_npc:
            section = bio
            if summary:
                section += f"\n\nBelow is a summary of past events:\n{summary}"
        else:
            if include_memories and wrap_thought:
                thought = wrap_thought(rememberer.get_character_private_thought(character, world_id))
                if thought:
                    thought = utils.resolve_player_name_placeholder(thought, player_name)
                    summary = f"{summary}\n\n{thought}" if summary else thought
            section = f"[This is the beginning of {character.name}'s information, other people in the conversation should not be aware of these info, don't have access to these, and should not mention or comment on these info.]\n"
            section += f"[This is the beginning of {character.name}'s bio, other people in the conversation should not be aware of these info, don't have access to these, and should not mention or comment on these info.]\n{bio}\n[This is the end of {character.name}'s bio, other people in the conversation should not be aware of these info, don't have access to these, and should not mention or comment on these info.]"
            if summary:
                section += f"\n\n[This is the beginning of {character.name}'s memory, other people in the conversation should not be aware of these info, don't have access to these, and should not mention or comment on these info.]\n{summary}\n[This is the end of {character.name}'s memory, other people in the conversation should not be aware of these info, don't have access to these, and should not mention or comment on these info.]"
            section += f"\n[This is the end of {character.name}'s information, other people in the conversation should not be aware of these info, don't have access to these, and should not mention or comment on these info.]"

        character_sections.append(section)

    return "\n\n==========\n\n".join(character_sections)


class add_or_update_result:
    def __init__(self, added_npcs: List[Character], removed_npcs: List[Character]):
        self.added_npcs: List[Character]  = added_npcs
        self.removed_npcs: List[Character]  = removed_npcs

class context:
    """Holds the context of a conversation
    """
    @utils.time_it
    def __init__(self, world_id: str, config: ConfigLoader, client: LLMClient, rememberer: Remembering, language: dict[Hashable, str]) -> None:
        self.__world_id = world_id
        self.__hourly_time = config.hourly_time
        self.__prev_game_time: tuple[str | None, str] | None = None
        self.__npcs_in_conversation: Characters = Characters()
        self.__config: ConfigLoader = config
        self.__client: LLMClient = client
        self.__rememberer: Remembering = rememberer
        self.__language: dict[Hashable, str] = language
        self.__weather: str = ""
        self.__custom_context_values: dict[str, Any] = {}
        self.__ingame_time: int = 12
        self.__ingame_day: int | None = None # Whole days passed in the game, sent with the hour
        self.__ingame_events: list[str] = []
        self.__heard_dialogue: list[HeardLine] = [] # Vanilla Dialogues: lines heard nearby, waiting for the next message. Apart from the in-game events
        self.__story_events: list[str] = [] # World Stories: why somebody wants to talk to the player, waiting for the next message
        self.__vision_hints: str = ''
        self.__have_actors_changed: bool = False
        self.npc_initiative: bool = False # The NPC walked up to the player: their first reply uses the NPC Initiative Prompt until the player answers
        self.started_by_npc: bool = False # The NPC walked up to the player (NPC Initiative). Kept for the whole conversation: Director Mode never applies to it
        # True while nothing about the player may reach the NPCs (Director Mode): the player directs the conversation, or watches an NPC Event.
        # The conversation sets it, to read its current type each time
        self.hides_player: Callable[[], bool] = lambda: False
        self.npc_event: "NpcEvent | None" = None # The conversation acts out an NPC Event. Kept for the whole conversation, whoever joins
        self.shout: "ShoutState | None" = None # The player is shouting: anyone nearby can answer or join in. Set while Shout is on
        self.__game: GameEnum = config.game
        game_folder_name = "Fallout4" if self.__game.base_game == GameEnum.FALLOUT4 else "Skyrim"
        lorebook_base_path = os.path.join(utils.resolve_path(), "data", game_folder_name, "lorebook")
        self.__lorebook_manager = LorebookManager(lorebook_base_path, config, game_folder_name)

        self.__prev_location: str | None = None
        if self.__game.base_game == GameEnum.FALLOUT4:
            self.__location: str = 'the Commonwealth'
        else:
            self.__location: str = "Skyrim"

    @property
    def world_id(self) -> str:
        return self.__world_id

    @property
    def npcs_in_conversation(self) -> Characters:
        return self.__npcs_in_conversation
    
    @property
    def config(self) -> ConfigLoader:
        return self.__config

    @utils.time_it
    def hot_swap_settings(self, config: ConfigLoader, client: LLMClient, rememberer: Remembering) -> bool:
        """Attempts to hot-swap settings without ending the conversation.
        
        Args:
            config: Updated config loader instance
            client: Updated LLM client instance
            rememberer: Updated rememberer instance
            
        Returns:
            bool: True if hot-swap was successful, False otherwise
        """
        try:
            # Update basic components
            self.__config = config
            self.__client = client
            self.__rememberer = rememberer
            
            # Update config-derived values
            self.__hourly_time = config.hourly_time
            self.__game = config.game
            game_folder_name = "Fallout4" if self.__game.base_game == GameEnum.FALLOUT4 else "Skyrim"
            lorebook_base_path = os.path.join(utils.resolve_path(), "data", game_folder_name, "lorebook")
            self.__lorebook_manager = LorebookManager(lorebook_base_path, config, game_folder_name)
            
            # Update game-specific location if game changed
            if self.__game.base_game == GameEnum.FALLOUT4:
                default_location = 'the Commonwealth'
            else:
                default_location = "Skyrim"
                
            # Only update location if it's currently the default
            if self.__location in ['the Commonwealth', 'Skyrim']:
                self.__location = default_location
            
            log.debug("Context hot-swap completed successfully")
            return True
            
        except Exception as e:
            log.error(f"Context hot-swap failed: {e}")
            return False

    @property
    def prompt_multinpc(self) -> str:
        return self.__config.multi_npc_prompt
    
    @property
    def location(self) -> str:
        return self.__location

    @property
    def weather(self) -> str:
        return self.__weather
    
    @property
    def language(self) -> dict[Hashable, str]:
        return self.__language
    
    @location.setter
    def location(self, value: str):
        self.__location = value

    @property
    def ingame_time(self) -> int:
        return self.__ingame_time
    
    @ingame_time.setter
    def ingame_time(self, value: int):
        self.__ingame_time = value

    @property
    def ingame_day(self) -> int | None:
        """Whole days passed in the game, as last sent with the hour. None until the game sends it (Fallout 4 never does)"""
        return self.__ingame_day

    def set_end_time(self, hour: int | None, day: int | None):
        """The hour and the day the conversation ended, for the memories saved now. Adds no event"""
        if hour is not None:
            self.__ingame_time = hour
        if day is not None:
            self.__ingame_day = day

    def get_day_stamp(self) -> str | None:
        """When the memories saved now happened, like '[Day 256, 10 at night]'. None when the game sent no day"""
        if self.__ingame_day is None:
            return None
        return format_day_stamp(self.__ingame_day, self.__ingame_time)

    def __get_nearby_text(self) -> str:
        """The {nearby} prompt variable: the people near the conversation the Game Master may draw in, Shout's (NPC Events run in Shout too).
        While the player watches an NPC Event, the player too, once the people in the scene can notice them"""
        shout_state = self.shout
        if not shout_state:
            return ""
        participant_names = [c.name for c in self.__npcs_in_conversation.get_all_characters()]
        noticed_player = self.npc_event.noticed_player(self.__config, participant_names) if self.npc_event else None
        return shout_state.nearby_text(self.__config, participant_names, [noticed_player] if noticed_player else None)

    @property
    def have_actors_changed(self) -> bool:
        return self.__have_actors_changed
    
    @have_actors_changed.setter
    def have_actors_changed(self, value: bool):
        self.__have_actors_changed = value

    @property
    def vision_hints(self) -> dict[Hashable, str]:
        return self.__vision_hints
    
    @utils.time_it
    def set_vision_hints(self, names: str, distances: str):
        def get_category(distance):
            if distance < 150:
                return "very close"
            elif distance < 500:
                return "close"
            elif distance < 1000:
                return "medium distance"
            elif distance < 2500:
                return "far"
            else:
                return "very far"
        
        names = [x.strip('[]') for x in names.split(',')]
        distances = [float(x.strip('[]')) for x in distances.split(',')]

        pairs = sorted(zip(distances, names))
        descriptions = [f"{name} ({get_category(dist)})" for dist, name in pairs]
        self.__vision_hints = "Characters currently in view: " + ", ".join(descriptions)

    @utils.time_it
    def get_custom_context_value(self, key: str) -> Any | None:
        if self.__custom_context_values.__contains__(key):
            return self.__custom_context_values[key]
        return None

    def __is_ignored_event(self, event: Any) -> bool:
        """True if the event matches a pattern in the Ignored In-Game Events setting"""
        patterns = self.__config.ingame_events_filter
        if not patterns:
            return False
        text = str(event).strip().lower()
        return any(fnmatch.fnmatchcase(text, p) for p in patterns)

    def __add_ingame_event(self, event: str):
        """Adds an event unless the Ignored In-Game Events setting filters it out.
        This covers events Mantella creates itself (combat, location, time, etc), not only the ones sent by the game"""
        if not self.__is_ignored_event(event):
            self.__ingame_events.append(event)

    def add_ingame_event(self, event: str):
        """Adds an event Mantella creates itself, unless the Ignored In-Game Events setting filters it out"""
        self.__add_ingame_event(event)

    @utils.time_it
    def get_context_ingame_events(self) -> list[str]:
        return self.__ingame_events
    
    @utils.time_it
    def clear_context_ingame_events(self):
        self.__ingame_events.clear()

    def add_heard_dialogue(self, lines: list[HeardLine]):
        """Vanilla Dialogues: Skyrim's own lines heard by people in the conversation. Never cut by Max Count Events or matched
        by Ignored In-Game Events: they are dialogue, not events"""
        self.__heard_dialogue.extend(lines)

    def get_heard_dialogue(self) -> list[HeardLine]:
        return list(self.__heard_dialogue)

    def clear_heard_dialogue(self):
        self.__heard_dialogue.clear()

    def add_story_events(self, events: list[str]):
        """World Stories: why somebody in the conversation wants to talk to the player. Never cut by Max Count Events or matched by
        Ignored In-Game Events: without it, they wouldn't know what they came for"""
        self.__story_events.extend(events)

    def take_story_events(self) -> list[str]:
        """Those that wait for the next message. They are part of it from now on"""
        events, self.__story_events = self.__story_events, []
        return events

    @utils.time_it
    def add_or_update_characters(self, new_list_of_npcs: list[Character]) -> add_or_update_result:
        added_npcs: List[Character] = []
        removed_npcs: List[Character] = []
        for npc in new_list_of_npcs:
            if not self.__npcs_in_conversation.contains_character(npc):
                self.__npcs_in_conversation.add_or_update_character(npc)
                #self.__ingame_events.append(f"{npc.name} has joined the conversation")
                self.__have_actors_changed = True
                added_npcs.append(npc)
            else:
                self.__update_ingame_events_on_npc_change(npc)
                self.__npcs_in_conversation.add_or_update_character(npc)
        for npc in self.__npcs_in_conversation.get_all_characters():
            if not npc in new_list_of_npcs:
                removed_npcs.append(npc)
                self.__remove_character(npc)
        return add_or_update_result(added_npcs, removed_npcs)
    
    @utils.time_it
    def remove_character(self, npc: Character):
        if self.__npcs_in_conversation.contains_character(npc):
            self.__remove_character(npc)
    
    @utils.time_it
    def __remove_character(self, npc: Character):
        self.__npcs_in_conversation.remove_character(npc)
        self.__add_ingame_event(f"{npc.name} has left the conversation.")
        self.__have_actors_changed = True

    @utils.time_it
    def get_time_group(self) -> str:
        return get_time_group(self.__ingame_time)
    
    @utils.time_it
    def update_context(self, location: str | None, in_game_time: int | None, custom_ingame_events: list[str] | None, weather: str, custom_context_values: dict[str, Any],
                       in_game_day: int | None = None):
        if in_game_day is not None:
            self.__ingame_day = in_game_day

        def _apply_structured_context_events(events: list[str]):
            """Best-effort parsing of structured context events to keep system prompt variables fresh.

            Some game integrations send context changes (e.g., location/time/weather) as in-game events
            but do not update the dedicated context fields on every request. Since the system prompt
            variables ({location}/{time}/{weather}) read from the stored context values, we interpret
            Mantella-formatted event strings as authoritative updates.
            """
            if not events:
                return

            location_re = re.compile(r"^\s*The location is now\s+(?P<loc>.+?)\s*\.?\s*$", re.IGNORECASE)
            time_re = re.compile(r"^\s*The time is\s+(?P<hour>\d{1,2})\s+(?P<group>.+?)\s*\.?\s*$", re.IGNORECASE)
            weather_re = re.compile(r"^\s*The weather\b.*", re.IGNORECASE)

            for raw in events:
                if not raw or not isinstance(raw, str):
                    continue
                event = raw.strip()

                m_loc = location_re.match(event)
                if m_loc:
                    new_loc = m_loc.group("loc").strip()
                    if new_loc:
                        self.__location = new_loc
                        # Keep prev_location aligned to avoid repeated "location is now" events.
                        self.__prev_location = new_loc
                    continue

                m_time = time_re.match(event)
                if m_time:
                    try:
                        hour12 = int(m_time.group("hour"))
                        group = m_time.group("group").strip().lower()
                        # Infer 24h time from Mantella's time-group wording.
                        if "midnight" in group:
                            self.__ingame_time = 0
                        else:
                            hour12 = hour12 % 12  # 12 -> 0 (helps noon/midnight-ish edge cases)
                            if any(k in group for k in ["afternoon", "evening", "at night", "night"]):
                                self.__ingame_time = hour12 + 12
                            else:
                                self.__ingame_time = hour12
                        # Keep prev_game_time aligned so we don't repeatedly re-emit the time-change event.
                        in_game_time_twelve_hour = self.__ingame_time - 12 if self.__ingame_time > 12 else self.__ingame_time
                        if self.__hourly_time:
                            self.__prev_game_time = str(in_game_time_twelve_hour), get_time_group(self.__ingame_time)
                        else:
                            self.__prev_game_time = None, get_time_group(self.__ingame_time)
                    except Exception:
                        pass
                    continue

                # Weather is often already a complete sentence (e.g., "The weather is pleasant.")
                if weather_re.match(event):
                    if event != self.__weather:
                        self.__weather = event

        self.__custom_context_values = custom_context_values
        if custom_ingame_events and self.__config.ingame_events_filter:
            custom_ingame_events = [e for e in custom_ingame_events if not self.__is_ignored_event(e)]
        if custom_ingame_events:
            _apply_structured_context_events(custom_ingame_events)

        if location:
            if location != '':
                self.__location = location
            else:
                if self.__game.base_game == GameEnum.FALLOUT4:
                    self.__location: str = 'the Commonwealth'
                else:
                    self.__location: str = "Skyrim"
            if self.__prev_location is None:
                # Emit initial location so it appears in conversation history.
                self.__prev_location = self.__location
                self.__add_ingame_event(f"The location is now {self.__location}.")
            elif self.__location != self.__prev_location:
                self.__prev_location = self.__location
                self.__add_ingame_event(f"The location is now {location}.")
        
        if in_game_time is not None:
            self.__ingame_time = in_game_time
            in_game_time_twelve_hour = in_game_time - 12 if in_game_time > 12 else in_game_time
            if self.__hourly_time:
                current_time: tuple[str | None, str] = str(in_game_time_twelve_hour), get_time_group(in_game_time)
            else:
                current_time: tuple[str | None, str] = None, get_time_group(in_game_time)

            if (current_time != self.__prev_game_time) and (self.__prev_game_time != None):
                self.__prev_game_time = current_time
                if self.__hourly_time:
                    self.__add_ingame_event(f"The time is {current_time[0]} {current_time[1]}.")
                else:
                    self.__add_ingame_event(f"The conversation now takes place {current_time[1]}.")

        if weather != self.__weather:
            if self.__weather != "":
                self.__add_ingame_event(weather)
            self.__weather = weather

        self.__vision_hints = ''
        if self.get_custom_context_value(communication_constants.KEY_CONTEXT_CUSTOMVALUES_VISION_HINTSNAMEARRAY) and self.get_custom_context_value(communication_constants.KEY_CONTEXT_CUSTOMVALUES_VISION_HINTSDISTANCEARRAY):
            self.set_vision_hints(
                str(self.get_custom_context_value(communication_constants.KEY_CONTEXT_CUSTOMVALUES_VISION_HINTSNAMEARRAY)), 
                str(self.get_custom_context_value(communication_constants.KEY_CONTEXT_CUSTOMVALUES_VISION_HINTSDISTANCEARRAY)))
            if not self.hides_player(): # Director Mode: what the player's character can see is not part of the scene
                self.__add_ingame_event(self.__vision_hints)

        if custom_ingame_events:
            self.__ingame_events.extend(custom_ingame_events)
    
    @utils.time_it
    def __update_ingame_events_on_npc_change(self, npc: Character):
        current_stats: Character = self.__npcs_in_conversation.get_character_by_name(npc.name)
        is_player_hidden = self.hides_player() # Director Mode: the player is not part of the scene, so no event is about them
        #Is in Combat
        if current_stats.is_in_combat != npc.is_in_combat and not (npc.is_player_character and is_player_hidden):
            name = 'The player' if npc.is_player_character else npc.name
            if npc.is_in_combat:
                self.__add_ingame_event(f"{name} is now in combat!")
            else:
                self.__add_ingame_event(f"{name} is no longer in combat.")
        #update custom  values
        try:
            if (current_stats.get_custom_character_value("mantella_actor_pos_x") is not None and
                npc.get_custom_character_value("mantella_actor_pos_x") is not None and
                current_stats.get_custom_character_value("mantella_actor_pos_x") != npc.get_custom_character_value("mantella_actor_pos_x")):
                current_stats.set_custom_character_value("mantella_actor_pos_x", npc.get_custom_character_value("mantella_actor_pos_x"))

            if (current_stats.get_custom_character_value("mantella_actor_pos_y") is not None and
                npc.get_custom_character_value("mantella_actor_pos_y") is not None and
                current_stats.get_custom_character_value("mantella_actor_pos_y") != npc.get_custom_character_value("mantella_actor_pos_y")):
                current_stats.set_custom_character_value("mantella_actor_pos_y", npc.get_custom_character_value("mantella_actor_pos_y"))
        except Exception as e:
            log.warning(f"Updating custom values failed: {e}")
        if not npc.is_player_character and not is_player_hidden:
            player_name = "the player"
            player = self.__npcs_in_conversation.get_player_character()
            if player:
                player_name = player.name
            #Is attacking player
            if current_stats.is_enemy != npc.is_enemy:
                if npc.is_enemy: 
                    # TODO: review if pronouns can be replaced with "they"
                    self.__add_ingame_event(f"{npc.name} is attacking {player_name}. This is either because {npc.personal_pronoun_subject} is an enemy or {player_name} has attacked {npc.personal_pronoun_object} first.")
                else:
                    self.__add_ingame_event(f"{npc.name} is no longer attacking {player_name}.")
            #Relationship rank
            if current_stats.relationship_rank != npc.relationship_rank:
                trust = self.__get_trust(npc)
                self.__add_ingame_event(f"{player_name} is now {trust} to {npc.name}.")
    
    @staticmethod
    def format_listing(listing: list[str]) -> str:
        """Returns a list of string concatenated by ',' and 'and' to be used in a text

        Args:
            listing (list[str]): the list of strings

        Returns:
            str: A natural language listing. Returns an empty string if listing is empty, returns the the string if length of listing is 1
        """
        if len(listing) == 0:
            return ""
        elif len(listing) == 1:
            return listing[0]
        else:
            return ', '.join(listing[:-1]) + ' and ' + listing[-1]
       
    @utils.time_it
    def __get_trust(self, npc: Character) -> str:
        """Calculates the trust of a NPC towards the player

        Args:
            npc (Character): the NPC to calculate the trust for

        Returns:
            str: a natural text representing the trust
        """
        # BUG: this measure includes radiant conversations, 
        # so "trust" is accidentally increased even when an NPC hasn't spoken with the player
        trust_level = conversation_log.get_conversation_log_length(npc, self.__world_id)
        trust = 'a stranger'
        if npc.relationship_rank == 0:
            if trust_level < 1:
                trust = 'a stranger'
            elif trust_level < 10:
                trust = 'an acquaintance'
            elif trust_level < 50:
                trust = 'a friend'
            elif trust_level >= 50:
                trust = 'a close friend'
        elif npc.relationship_rank == 4:
            trust = 'a lover'
        elif npc.relationship_rank > 0:
            trust = 'a friend'
        elif npc.relationship_rank < 0:
            trust = 'an enemy'
        return trust
    
    @utils.time_it
    def __get_trusts(self, characters: Characters | None = None) -> str:
        """Calculates the trust towards the player for all NPCs in the conversation

        Args:
            player_name (str, optional): _description_. Defaults to "". The name of the player, if empty string treated as if the player is not in the conversation

        Returns:
            str: A combined natural text describing their relationship towards the player, empty if there is no player 
        """
        # if player_name == "" or len(self.__npcs_in_conversation) < 1:
        #     return ""
        
        relationships = []
        for npc in (characters or self.get_characters_excluding_player()).get_all_characters():
            trust = self.__get_trust(npc)
            relationships.append(f"{trust} to {npc.name}")
        
        return context.format_listing(relationships)
       
    @utils.time_it
    def get_character_names_as_text(self, should_include_player: bool) -> str:
        """Gets the names of the NPCs in the conversation as a natural language list

        Args:
            player_name (str, optional): _description_. Defaults to "". The name of the player, if empty string, does not include the player into the list

        Returns:
            str: text containing the names of the NPC concatenated by ',' and 'and'
        """
        keys: list[str] = []
        if should_include_player:
            keys = self.npcs_in_conversation.get_all_names()
        else:
            keys = self.get_characters_excluding_player().get_all_names()
        return context.format_listing(keys)
    
    def _resolve_bio_player_name(self, bio: str) -> str:
        """Replace exact occurrences of {player_name} in a bio string.

        If a player character is present, use their name; otherwise use
        the literal text "the player". Matching is exact and case-sensitive.
        """
        player = self.__npcs_in_conversation.get_player_character()
        return utils.resolve_player_name_placeholder(bio, player.name if player else None)

    def _filter_bio_sections_for_prompt(self, bio: str, character_name: str) -> str:
        """Filter configured top-level markdown bio sections for prompt rendering."""
        enabled = should_filter_conversation_bios(
            self.__config,
            contains_player=self.__npcs_in_conversation.contains_player_character(),
        )
        return apply_bio_section_filter(bio, character_name, self.__config, enabled=enabled)

    def _append_reflection_to_bio(self, bio: str, character: Character) -> str:
        """Append the latest wrapped personal reflection after the filtered bio."""
        player = self.__npcs_in_conversation.get_player_character()
        return append_reflection_to_bio(bio, character, self.__rememberer, self.__world_id, player.name if player else None)

    @utils.time_it
    def __get_bios_text(self, characters: Characters | None = None) -> str:
        """Gets the bios of all characters in the conversation

        Returns:
            str: the bios concatenated together into a single string
        """
        bio_descriptions = []
        for character in (characters or self.get_characters_excluding_player()).get_all_characters():
            resolved_bio = self._resolve_bio_player_name(character.bio)
            resolved_bio = self._filter_bio_sections_for_prompt(resolved_bio, character.name)
            resolved_bio = self._append_reflection_to_bio(resolved_bio, character)
            if len(self.__npcs_in_conversation) == 1:
                bio_descriptions.append(resolved_bio)
            else:
                # Add clear delimiters around each character's bio for multi-NPC conversations
                bio_with_delimiters = f"[This is the beginning of {character.name}'s bio]\n{resolved_bio}\n[This is the end of {character.name}'s bio]"
                bio_descriptions.append(bio_with_delimiters)
        return "\n\n==========\n\n".join(bio_descriptions)
    
    @utils.time_it
    def __get_bios_and_summaries_text(self, include_memories: bool = True, characters: Characters | None = None, always_multi_npc: bool = False) -> str:
        """Gets the bios and summaries combined for each character in the conversation

        Args:
            always_multi_npc (bool): uses the multi-NPC layout even for a single character, so private thoughts are included

        Returns:
            str: the bios and summaries paired together for each character
        """
        player = self.__npcs_in_conversation.get_player_character()
        return build_bios_and_summaries_text(
            (characters or self.get_characters_excluding_player()).get_all_characters(),
            self.__config,
            self.__rememberer,
            self.__world_id,
            player.name if player else None,
            self.__npcs_in_conversation.contains_player_character(),
            include_memories,
            always_multi_npc,
            hide_player=self.hides_player(),
        )

    @utils.time_it
    def get_npc_equipment_snapshot(self) -> str:
        """Returns a snapshot of all NPC equipment descriptions for comparison purposes.
        
        Returns:
            str: Concatenated equipment descriptions (same format as __get_npc_equipment_text)
        """
        return self.__get_npc_equipment_text()
    
    @utils.time_it
    def get_player_equipment_snapshot(self) -> str:
        """Returns a snapshot of player equipment description for comparison purposes.
        
        Returns:
            str: Player equipment description
        """
        player: Character | None = self.__npcs_in_conversation.get_player_character()
        if player:
            return player.equipment.get_equipment_description(player.name)
        return ""
    
    @utils.time_it
    def __get_npc_equipment_text(self) -> str:
        """Gets the equipment description of all npcs in the conversation

        Returns:
            str: the equipment descriptions concatenated together into a single string
        """
        equipment_descriptions = []
        for character in self.get_characters_excluding_player().get_all_characters():
                equipment_descriptions.append(character.equipment.get_equipment_description(character.name, getattr(self.__config, "advanced_actions_enabled", False) is True))
        return " ".join(equipment_descriptions)
    
    @utils.time_it
    def __get_action_texts(self, actions: list[Action], tools_offered: bool = False) -> str:
        """Generates the prompt text for the available actions

        Args:
            actions (list[Action]): the list of possible actions. Already filtered for conversation type and config choices
            tools_offered (bool): Advanced Actions: the AI model gets actions as tools with this prompt. Without any here, the basic ones are listed

        Returns:
            str: the text for the {actions} variable
        """
        if tools_offered and getattr(self.__config, "advanced_actions_enabled", False) is True:
            # The AI model gets the actions as tools instead. With a separate model picking them, the NPC's model only speaks
            return "" if getattr(self.__config, "advanced_actions_own_model", False) is True else "Use tools to perform actions where appropriate."
        result = ""
        for a in actions:
            if a.prompt_text:
                text = a.prompt_text.format(key=a.keyword).strip()
                if not text.endswith((".", "!", "?")): # Some end with the quoted keyword: without a full stop the next one would run on
                    text += "."
                result += text + " "
        if result and len(self.get_characters_excluding_player()) > 1:
            # Each line starts with the speaker's name here, so the action comes after it
            result += "Both the action prefix and NPC name need colons to be valid, e.g. 'CharacterName: Action: Lead the way.' "
        return result

    def __build_lorebook_text(
        self,
        prompt_template: str,
        variable_values: dict[str, str],
        messages_for_lorebook = None,
    ) -> str:
        """Build lorebook block from prompt variables + conversation history."""
        mentioned_variables = {
            match.group(1).strip()
            for match in re.finditer(r"\{([^{}]+)\}", prompt_template)
        }
        excluded_variables = {
            "bio",
            "bios",
            "conversation_summary",
            "conversation_summaries",
            "bios_and_summaries",
            "private_thoughts",
            "private_thought",
            "lorebook",
        }

        search_texts: list[str] = []
        for variable in mentioned_variables:
            if variable in excluded_variables:
                continue
            value = variable_values.get(variable, "")
            if value:
                search_texts.append(value)

        if messages_for_lorebook:
            try:
                history_messages = messages_for_lorebook.get_talk_only(include_system_generated_messages=True)
                history_text = messages_for_lorebook.transform_to_text(history_messages)
                if history_text.strip():
                    search_texts.append(history_text)
            except Exception as e:
                characters_log.warning(f"Could not gather conversation history for lorebook scan: {e}")
        
        # Include latest context-level in-game/custom events directly so they
        # can trigger lore entries even before they are persisted into history.
        try:
            if self.__ingame_events:
                events_text = "\n".join(str(ev) for ev in self.__ingame_events if str(ev).strip())
                if events_text:
                    search_texts.append(events_text)
        except Exception as e:
            characters_log.warning(f"Could not gather context events for lorebook scan: {e}")

        return self.__lorebook_manager.render_lorebook_entries(search_texts)

    @staticmethod
    def __fill_prompt(prompt: str, **values) -> str:
        try:
            return prompt.format(**values)
        except KeyError as error:
            missing = error.args[0] if error.args else "unknown"
            raise PromptSectionError(str(missing)) from error
        except ValueError:
            raise PromptSectionError("unmatched brace")

    @staticmethod
    def __warn_if_voice_tags_untold(prompt_type: str, prompt: str, conditions: set[str]) -> None:
        """Audio tags or Directions on for a voice here, but the prompt doesn't tell the AI about voice tags: they'd never be used.
        Said once per prompt. *prompt*: with its shared sections expanded"""
        if prompt_type in _voice_tag_warnings or not conditions & {voice_tags.AUDIO_TAGS, voice_tags.DIRECTIONS}:
            return
        if PromptDefinitions.has_voice_tag_part(prompt):
            return
        _voice_tag_warnings.add(prompt_type)
        names = {identifier: name for identifier, name, _allowed in PromptDefinitions.get_prompt_profile_types()}
        voices_log.warning(f"Audio tags or Directions are on, but your {names.get(prompt_type, prompt_type)} doesn't tell the AI about voice tags, "
                           "so NPCs won't use them. Add {reply_format} to it, or set it back to Default.")

    # The variables cheap_prompt_values fills: no memories, bios or lorebook to read
    CHEAP_PROMPT_VARIABLES: frozenset[str] = frozenset({"player_name", "names", "names_w_player", "all_names_without_player", "game", "language",
                                                        "location", "weather", "time", "time_group"})

    def cheap_prompt_values(self) -> dict[str, str]:
        """The values of CHEAP_PROMPT_VARIABLES, worked out as generate_system_message does, without reading memories or changing anything.
        For a prompt that needs only these and is sent while the NPCs wait (Proofread What You Said)"""
        player = self.__npcs_in_conversation.get_player_character()
        time = self.__ingame_time - 12 if self.__ingame_time > 12 else self.__ingame_time
        all_names_without_player = self.get_character_names_as_text(False)
        return {
            "player_name": player.name if player else "",
            "names": all_names_without_player,
            "names_w_player": self.get_character_names_as_text(True),
            "all_names_without_player": all_names_without_player,
            "game": self.__game.display_name,
            "language": self.__language["language"],
            "location": self.__location,
            "weather": self.__weather,
            "time": str(time),
            "time_group": get_time_group(self.__ingame_time) + day_suffix(self.__config, self.__ingame_day),
        }

    @utils.time_it
    def generate_system_message(self, prompt: str, actions_for_prompt: list[Action], should_log: bool = False, messages_for_lorebook = None, prompt_type: str | None = None,
                                focus_character: Character | None = None, conditions: set[str] | None = None, tools_offered: bool = False,
                                extra_values: dict[str, str] | None = None) -> str:
        """Fills the variables in the prompt with the values calculated from the context

        Args:
            prompt (str): The conversation specific system prompt to fill
            actions_for_prompt (list[Action]): The list of actions to include in the prompt
            should_log (bool): Whether to log the generated prompt. Defaults to False.
                The filled-in prompt is also logged after the active prompt profile changes.
            focus_character (Character | None): If set, name, names, bios, trust, summaries and private thoughts only cover this NPC.
                all_names_without_player, names_w_player and equipment still cover everyone in the conversation.
            conditions (set[str] | None): for a merged prompt, the conditions of its conditional blocks that are true now ({if shout}, ...)
            tools_offered (bool): Advanced Actions: the AI model gets actions as tools with this prompt, so {actions} says to use them
            extra_values (dict[str, str] | None): variables only this prompt has, such as the Proofreading Prompt's {recent_lines}

        Returns:
            str: the filled prompt
        """
        player: Character | None = self.__npcs_in_conversation.get_player_character()
        player_name = ""
        player_description = self.__config.player_character_description
        player_equipment = ""
        if player:
            player_name = player.name
            player_equipment = player.equipment.get_equipment_description(player.name)
            game_sent_description = player.get_custom_character_value(communication_constants.KEY_ACTOR_PC_DESCRIPTION)
            if game_sent_description and game_sent_description != "":
                player_description = game_sent_description
        name = ""
        if self.npcs_in_conversation.last_added_character:
            name = self.npcs_in_conversation.last_added_character.name
        prompt_characters = self.get_characters_excluding_player()
        if focus_character:
            name = focus_character.name
            prompt_characters = Characters()
            prompt_characters.add_or_update_character(focus_character)
        all_names_without_player = self.get_character_names_as_text(False)
        names = focus_character.name if focus_character else all_names_without_player
        names_w_player = self.get_character_names_as_text(True)
        bios = self.__get_bios_text(prompt_characters)
        include_memories = not self.__config.multi_npc_bios_only
        # The Game Master's prompts have no {private_thoughts}, so they get each NPC's private thoughts this way, also with one NPC in the conversation
        is_game_master_prompt = prompt_type in PromptDefinitions.GAME_MASTER_PROMPT_TYPES
        bios_and_summaries = self.__get_bios_and_summaries_text(include_memories=include_memories, characters=prompt_characters, always_multi_npc=is_game_master_prompt)
        trusts = self.__get_trusts(prompt_characters)
        equipment = self.__get_npc_equipment_text()
        location = self.__location
        self.__prev_location = location
        weather = self.__weather
        time = self.__ingame_time - 12 if self.__ingame_time > 12 else self.__ingame_time
        time_group = get_time_group(self.__ingame_time)
        if self.__hourly_time:
            self.__prev_game_time = str(time), time_group
        else:
            self.__prev_game_time = None, time_group
        time_group += day_suffix(self.__config, self.__ingame_day) # ' on Day 260' with In-Game Date in Memory and Include Day Count on
        conversation_summaries = ""
        private_thoughts = ""
        is_single_npc = len(prompt_characters) == 1
        if include_memories:
            conversation_summaries = self.__rememberer.get_prompt_text(prompt_characters, self.__world_id, hide_player=self.hides_player())
            if conversation_summaries:
                conversation_summaries = self._resolve_bio_player_name(conversation_summaries)
            if is_single_npc:
                private_thoughts = self.__rememberer.get_private_thoughts_text(prompt_characters, self.__world_id)
                if private_thoughts:
                    private_thoughts = self._resolve_bio_player_name(private_thoughts)
        actions = self.__get_action_texts(actions_for_prompt, tools_offered)
        event = self.npc_event.text if self.npc_event else ""
        nearby = self.__get_nearby_text()
        # Sounds, moods, directions and word styles in square brackets, for an NPC whose voice service takes them ({if audio_tags}, {if moods},
        # {if directions}, {if word_styles})
        speakers = prompt_characters.get_all_characters()
        voice_sounds = voice_tags.sounds_text(self.__config, speakers)
        voice_moods = voice_tags.moods_text(self.__config, speakers)
        voice_styles = voice_tags.styles_text(self.__config, speakers)
        conditions = set(conditions or ()) | voice_tags.conditions_for(self.__config, speakers)
        if getattr(self.__config, "turn_thoughts", True): # The Turn Thoughts switch: {if turn_thoughts} in {reply_format}
            conditions.add("turn_thoughts")
        variable_values = {
            "player_name": player_name,
            "player_description": player_description,
            "player_equipment": player_equipment,
            "name": name,
            "names": names,
            "all_names_without_player": all_names_without_player,
            "names_w_player": names_w_player,
            "bio": bios,
            "bios": bios,
            "trust": trusts,
            "equipment": equipment,
            "location": location,
            "weather": weather,
            "time": str(time),
            "time_group": time_group,
            "language": self.__language["language"],
            "conversation_summary": conversation_summaries,
            "conversation_summaries": conversation_summaries,
            "bios_and_summaries": bios_and_summaries,
            "private_thoughts": private_thoughts,
            "private_thought": private_thoughts,
            "actions": actions,
            "game": self.__game.display_name,
            "event": event,
            "nearby": nearby,
            "voice_sounds": voice_sounds,
            "voice_moods": voice_moods,
            "voice_styles": voice_styles,
        }
        extra_values = dict(extra_values or {})
        variable_values.update(extra_values)
        # Proofread What You Said: not a prompt NPCs reply with, so it says nothing about voice tags, and it doesn't take the log of the next NPC prompt
        is_proofread_prompt = prompt_type == PromptDefinitions.PROOFREAD_PROMPT_TYPE
        if prompt_type:
            prompt = self.__config.prompt_profile_manager.resolve_prompt(prompt_type, prompt)
            if not is_proofread_prompt:
                self.__warn_if_voice_tags_untold(prompt_type, prompt, conditions)
        # The conditional blocks are always applied, also when no conditions were passed, so no {if ...} tag reaches the LLM. The model
        # blocks are kept for when the request is made
        prompt = PromptDefinitions.apply_prompt_conditions(prompt_type, prompt, conditions)
        # Searched after the shared sections are expanded and the branches are chosen: the variables in the text that is actually sent
        lorebook_text = self.__build_lorebook_text(prompt, variable_values, messages_for_lorebook)
        # Reads every nearby person's memories, so it is only built for a prompt that uses it (the Game Master Prompt in Shout or when saying something to the room)
        nearby_bios = self.__get_nearby_bios_text(player_name) if "{nearby_bios}" in prompt else ""

        game_name = variable_values["game"]
        removal_content: list[tuple[str, str, str, str]] = [
            (bios, conversation_summaries, bios_and_summaries, private_thoughts),
            (bios, conversation_summaries, bios_and_summaries, ""),
            (bios, "", "", ""),
            ("", "", "", ""),
        ]
        have_bios_been_dropped = False
        have_summaries_been_dropped = False
        bios_and_memories_room = self.__config.conversation_room.bios_and_memories # the player's 'Bios and memories: up to'
        most_tokens = int(round(self.__client.token_limit * bios_and_memories_room, 0))
        ai_replies_log.debug(f'Maximum size of prompt is {self.__client.token_limit} x {bios_and_memories_room} = {most_tokens} tokens.')
        for step, content in enumerate(removal_content):
            result = self.__fill_prompt(
                prompt,
                player_name = player_name,
                player_description = player_description,
                player_equipment = player_equipment,
                game=game_name,
                name=name,
                names=names,
                all_names_without_player=all_names_without_player,
                names_w_player = names_w_player,
                bio=content[0],
                bios=content[0], 
                trust=trusts,
                equipment = equipment,
                location=location,
                weather = weather,
                time=time,
                time_group=time_group,
                language=self.__language['language'], 
                conversation_summary=content[1],
                conversation_summaries=content[1],
                bios_and_summaries=content[2],
                private_thoughts=content[3],
                private_thought=content[3],
                actions = actions,
                lorebook=lorebook_text,
                event=event,
                nearby=nearby,
                voice_sounds=voice_sounds,
                voice_moods=voice_moods,
                voice_styles=voice_styles,
                nearby_bios=nearby_bios if step < 2 else "", # Dropped along with the memories when the prompt is too long, also when nobody is in the conversation yet
                **extra_values,
                )
            if self.__client.is_too_long(result, bios_and_memories_room):
                if content[0] != "":
                    have_summaries_been_dropped = True
                else:
                    have_bios_been_dropped = True
            else:
                break
        
        # So the log can say which prompt each request sent
        labeled = label_prompt(result, self.__config.prompt_profile_manager, prompt_type, conditions,
                               focus_character.name if focus_character else "") if prompt_type else None
        should_log_prompt = should_log or (not is_proofread_prompt and self.__config.consume_log_next_system_prompt())
        if should_log_prompt:
            # The model blocks ({if model has ...}) are chosen when the request is made. The log shows the text this conversation's model gets
            model = self.__client.model_name
            shown = apply_model_conditions(result, model)
            for_model = f", as {model} gets it" if shown != result else ""
            name = f" for {labeled.label}" if labeled is not None else ""
            ai_replies_prompt_log.info(f'Prompt{name} ({self.__client.get_count_tokens(shown)} tokens{for_model}): {shown.strip()}')
        if have_summaries_been_dropped and have_bios_been_dropped:
            log.warning(f'Both the bios and summaries of the NPCs selected could not fit into the maximum prompt size of {most_tokens} tokens. NPCs will not remember previous conversations and will have limited knowledge of who they are.')
        elif have_summaries_been_dropped:
            log.warning(f'The summaries of the NPCs selected could not fit into the maximum prompt size of {most_tokens} tokens. NPCs will not remember previous conversations.')
        if nearby_bios and nearby_bios != NOBODY_DESCRIBED and step >= 2:
            log.warning(f'The bios and memories of the people nearby could not fit into the maximum prompt size of {most_tokens} tokens. The Game Master only knows their names.')
        return labeled if labeled is not None else result
    
    def __get_nearby_bios_text(self, player_name: str) -> str:
        """Shout: the bios and memories of the people nearby the Game Master may pick, the text of the {nearby_bios} prompt variable"""
        from src.conversation.bystanders import ShoutState
        shout_state = self.shout
        if not isinstance(shout_state, ShoutState):
            return ""
        participant_names = [c.name for c in self.__npcs_in_conversation.get_all_characters()]
        characters = shout_state.characters_for_game_master(self.__config, participant_names)
        if not characters:
            return NOBODY_DESCRIBED
        return build_bios_and_summaries_text(characters, self.__config, self.__rememberer, self.__world_id, player_name or None,
                                             contains_player=True, include_memories=True, always_multi_npc=True, hide_player=self.hides_player())

    @utils.time_it
    def get_characters_excluding_player(self) -> Characters:
        new_characters = Characters()
        for actor in self.__npcs_in_conversation.get_all_characters():
            if not actor.is_player_character:
                new_characters.add_or_update_character(actor)
        return new_characters
    
