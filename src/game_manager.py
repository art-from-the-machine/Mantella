import json
import os
import re
import threading
from typing import Any, Callable, Hashable, TYPE_CHECKING
import regex
from src.config.definitions.llm_definitions import NarrationHandlingEnum
from src.llm.summary_client import SummaryLLMCLient
from src.games.equipment import Equipment, EquipmentItem
from src.games.external_character_info import external_character_info
from src.games.gameable import Gameable
from src.llm.sentence import Sentence
from src.llm.sentence_content import has_action
from src.actions.action_rules import LISTEN, is_meet_at_used
from src.actions.function_manager import FunctionManager
from src.output_manager import ChatManager
from src.remember.remembering import Remembering
from src.remember.summaries import Summaries
from src.remember.inner_monologue import InnerMonologue
from src.remember.personal_reflection import PersonalReflection
from src.config.config_loader import ConfigLoader
from src.llm.llm_client import LLMClient
from src.conversation.conversation import Conversation
from src.proofread import LineProofreader, LlmLineProofreader, NoLineProofreader
from src.conversation.answer_again_wait import AnswerAgainWait
from src.conversation.conversation_type import multi_npc_game_master
from src.conversation.context import context as Context
from src.character_manager import Character
import src.utils as utils
from src.http.communication_constants import communication_constants as comm_consts
from src.stt import Transcriber
from src.stt_backends import names as stt_names
from src.config.definitions.prompt_definitions import PromptDefinitions
from src.config.definitions.game_definitions import GameEnum
from src.games.fallout4 import Fallout4
from src.games.skyrim import Skyrim
from src.games import new_npc_bios
from src.llm.sonnet_cache_connector import SonnetCacheConnector
from src.llm import player2
from src.quest_tags.tracker import QuestTagTracker
from src.conversation.shout_timer import FirstLineTimer, ShoutTimer, GAME_CHECK_READY, GAME_EVENT_READY, reading_ms, request_ready_ms
from src.heard_lines.heard_lines_receiver import GameHeardLinesReceiver, HeardLinesReceiver
from src.heard_lines.heard_lines_store import HeardLinesStore, JsonHeardLinesStore
from src.heard_lines.heard_lines_text import HeardLinesText, PlainHeardLinesText
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger, show_players_line, spoken_line
from src.world_events.event_context import EventContext
from src.world_events.world_events import WorldEvents
from src.world_stories import game_messages
from src.world_stories.daily_work import DailyWork, GameReply
from src.world_stories.game_news import GameNews
from src.world_stories.story import PersonRef
from src.world_stories.story_context import StoryContext, WorldContext
from src.world_stories.world_stories import WorldStories

log = get_topic_logger(LogTopic.CONVERSATION)
actions_log = get_topic_logger(LogTopic.ACTIONS)
game_master_log = get_topic_logger(LogTopic.GAME_MASTER)
models_and_profiles_log = get_topic_logger(LogTopic.MODELS_AND_PROFILES)
memories_log = get_topic_logger(LogTopic.MEMORIES)
vanilla_dialogues_log = get_topic_logger(LogTopic.VANILLA_DIALOGUES)
ingame_events_log = get_topic_logger(LogTopic.INGAME_EVENTS)
quest_tags_log = get_topic_logger(LogTopic.QUEST_TAGS)
characters_log = get_topic_logger(LogTopic.CHARACTERS)
ai_replies_log = get_topic_logger(LogTopic.AI_REPLIES)
microphone_log = get_topic_logger(LogTopic.MICROPHONE)
startup_log = get_topic_logger(LogTopic.STARTUP)

STORY_RESPONSE_TIMEOUT = 300 # Seconds. Three long versions of a story or an event take a model a minute or more

if TYPE_CHECKING:
    from src.conversation.bystanders import EventPerson
    from src.conversation.npc_event import NpcEvent
    from src.llm.ai_client import AIClient
    from src.llm.client_base import ClientBase

class CharacterDoesNotExist(Exception):
    """Exception raised when NPC name cannot be found in skyrim_characters.csv/fallout4_characters.csv"""
    pass


class GameStateManager:
    WORLD_ID_CLEANSE_REGEX: regex.Pattern = regex.compile('[^A-Za-z0-9]+')

    @utils.time_it
    def __init__(self, game: Gameable, chat_manager: ChatManager, config: ConfigLoader, language_info: dict[Hashable, str], client: LLMClient, summary_client:SummaryLLMCLient, stt_api_file: str, api_file: str,
                 world_stories: WorldStories | None = None, world_events: WorldEvents | None = None):
        """
        Args:
            world_stories (WorldStories | None): the one of the game manager this one replaces. It may be writing a story, so it goes on with the new settings
            world_events (WorldEvents | None): the same for World Events
        """
        self.__game: Gameable = game
        self.__config: ConfigLoader = config
        self.__language_info: dict[Hashable, str] = language_info 
        self.__client: LLMClient = client
        self.__chat_manager: ChatManager = chat_manager
        
        # Create separate LLM client for summaries if different settings are configured
        from src.llm.client_base import ClientBase
        from src.llm.key_file_resolver import key_file_resolver
        summary_client = GameStateManager.create_summary_client(config, api_file)
        
        # Create separate LLM client for multi-NPC conversations if different settings are configured
        if (config.multi_npc_llm_api != config.llm_api or 
            config.multi_npc_llm != config.llm or 
            config.multi_npc_llm_params != config.llm_params or 
            config.multi_npc_custom_token_count != config.custom_token_count):
            # Create separate client for multi-NPC conversations with different settings
            multi_npc_secret_key_files = key_file_resolver.get_key_files_for_service(config.multi_npc_llm_api, api_file)
            
            # Apply profile parameters if enabled and profile exists
            multi_npc_llm_params = config.multi_npc_llm_params
            if config.apply_profile_multi_npc:
                try:
                    from src.model_profile_manager import ModelProfileManager
                    profile_manager = ModelProfileManager()
                    multi_npc_llm_params = profile_manager.apply_profile_to_params(
                        service=config.multi_npc_llm_api,
                        model=config.multi_npc_llm,
                        fallback_params=config.multi_npc_llm_params
                    )
                    
                    # Log profile application for multi-NPC
                    has_profile = profile_manager.has_profile(config.multi_npc_llm_api, config.multi_npc_llm)
                    if has_profile:
                        models_and_profiles_log.info(f"Applied profile for multi-NPC conversations: {config.multi_npc_llm_api}/{config.multi_npc_llm}")
                        models_and_profiles_log.debug(f"Multi-NPC Profile Parameters: {multi_npc_llm_params}")
                    else:
                        models_and_profiles_log.info(f"No profile found for multi-NPC {config.multi_npc_llm_api}/{config.multi_npc_llm}, using manual parameters: {multi_npc_llm_params}")
                        
                except Exception as e:
                    models_and_profiles_log.error(f"Error applying profile for multi-NPC conversations: {e}")
                    multi_npc_llm_params = config.multi_npc_llm_params
            else:
                models_and_profiles_log.debug(f"Multi-NPC Parameters (manual): {multi_npc_llm_params}")
            
            multi_npc_client = ClientBase(
                config.multi_npc_llm_api,
                config.multi_npc_llm,
                multi_npc_llm_params,
                config.multi_npc_custom_token_count,
                multi_npc_secret_key_files,
                response_timeout=config.llm_response_timeout,
                player2_feature=player2.GROUP_CONVERSATION,
            )
            self._attach_sonnet_cache(multi_npc_client, config, "multi-NPC client (diff settings)")
        elif config.apply_profile_multi_npc:
            # Same settings as main LLM but profile application is enabled for multi-NPC
            # Create a separate client with profile-applied parameters
            multi_npc_secret_key_files = key_file_resolver.get_key_files_for_service(config.llm_api, api_file)
            
            multi_npc_llm_params = config.llm_params
            try:
                from src.model_profile_manager import ModelProfileManager
                profile_manager = ModelProfileManager()
                multi_npc_llm_params = profile_manager.apply_profile_to_params(
                    service=config.llm_api,
                    model=config.llm,
                    fallback_params=config.llm_params
                )
                
                # Log profile application for multi-NPC (same model as main)
                has_profile = profile_manager.has_profile(config.llm_api, config.llm)
                if has_profile:
                    models_and_profiles_log.info(f"Applied profile for multi-NPC conversations (same model as main): {config.llm_api}/{config.llm}")
                    models_and_profiles_log.debug(f"Multi-NPC Profile Parameters (same model): {multi_npc_llm_params}")
                else:
                    models_and_profiles_log.info(f"No profile found for multi-NPC {config.llm_api}/{config.llm}, using manual parameters: {multi_npc_llm_params}")
                    
            except Exception as e:
                models_and_profiles_log.error(f"Error applying profile for multi-NPC conversations: {e}")
                multi_npc_llm_params = config.llm_params
            
            multi_npc_client = ClientBase(
                config.llm_api,
                config.llm,
                multi_npc_llm_params,
                config.custom_token_count,
                multi_npc_secret_key_files,
                response_timeout=config.llm_response_timeout,
                player2_feature=player2.GROUP_CONVERSATION,
            )
            self._attach_sonnet_cache(multi_npc_client, config, "multi-NPC client (profiled main settings)")
        else:
            # Use the same client for multi-NPC conversations
            multi_npc_client = None
        
        # Update chat manager with multi-NPC client
        chat_manager.update_multi_npc_client(multi_npc_client)
        chat_manager.update_game_master_client(GameStateManager.create_game_master_client(config, api_file))
        
        # Clear per-character client cache to force recreation with new settings
        chat_manager.clear_per_character_client_cache()
            
        thoughts_client = GameStateManager.create_thoughts_client(config, api_file, summary_client)
        reflection_client = GameStateManager.create_reflection_client(config, api_file, summary_client)
        self.__rememberer: Remembering = self._create_rememberer(game, config, client, summary_client, thoughts_client, reflection_client)

        self.__talk: Conversation | None = None
        self.__talk_left_behind: Conversation | None = None # The same one, once a save from before it was loaded
        self.__voices_readied: tuple[Conversation | None, set[str]] = (None, set()) # the NPCs whose voices were got ready, in which conversation
        self.__bios_saved_for_new_npcs: set[tuple[str, str]] = set() # NPCs with no bio whose bio was saved (or tried) this session, by name and base ID
        self.__heard_lines_world_id: str | None = None # Vanilla Dialogues: the playthrough of the latest request that named one
        self.__heard_lines_waiting: list[Any] = [] # Vanilla Dialogues: hand-overs that came before any request named a playthrough
        self.__npc_initiative_client: "ClientBase | None" = None # Created on the first NPC Initiative check
        # Proofread What You Said: the client, kept between conversations so its connection stays open, and the settings it was made with
        self.__proofread_client: "ClientBase | None" = None
        self.__proofread_client_settings: tuple | None = None
        self.__npc_event_clients: "dict[int, AIClient]" = {} # The event generator, by model profile slot (0 for no profile). Created on first use
        self.__npc_event_count: int = 0 # Gives each event its id
        self.__pending_npc_event: "NpcEvent | None" = None # The latest event, until the game starts the conversation that acts it out
        self.__conversation_start_count: int = 0 # A change cancels the NPC Initiative and NPC Event checks that are still running
        self.__event_cancel_count: int = 0 # A change cancels a Conversation, Nearby or Random Event being generated (the player ended the conversation)
        # How often the game ended a conversation, and how many of those ends have been handled. An end is handled once the requests
        # before it are done (see stop_conversation_now)
        self.__ends_requested: int = 0
        self.__ends_handled: int = 0
        self.__answer_again_wait: AnswerAgainWait = AnswerAgainWait()
        self.__mic_input: bool = False
        self.__mic_ptt: bool = False # push-to-talk
        self.__stt_api_file: str = stt_api_file
        self.__api_file: str = api_file
        self.__stt: Transcriber | None = None
        self.__first_line: bool = True
        self.__start_line_reply: dict[str, Any] | None = None # The reply to the line that came with the start, for the game's first continue request
        self.__automatic_greeting: bool = config.automatic_greeting
        self.__conv_has_narrator: bool = config.narration_handling == NarrationHandlingEnum.USE_NARRATOR
        self.__should_reload: bool = False
        self.__quest_tags: QuestTagTracker = QuestTagTracker()
        self.__world_stories: WorldStories | None = world_stories
        self.__world_events: WorldEvents | None = world_events
        # World Stories and World Events write one after another, so each reads what the other has added to the memories
        self.__world_turn = next((feature.turn for feature in (world_stories, world_events) if feature), None) or threading.RLock()
        self.__set_up_world_stories()
        self.__reload_present_npcs: bool = False # Set while a catch-up changed quest tags, so NPCs in the conversation get their bios rebuilt

    @property
    def game(self) -> Gameable:
        """Get the current game instance"""
        return self.__game

    @property
    def active_conversation(self) -> Conversation | None:
        """The running conversation, or None"""
        return self.__talk

    @property
    def world_stories(self) -> WorldStories | None:
        """The people who live through their own stories. None for Fallout 4"""
        return self.__world_stories

    @property
    def world_events(self) -> WorldEvents | None:
        """The things that happen to people in a single day. None for Fallout 4"""
        return self.__world_events

    def __set_up_world_stories(self) -> None:
        """World Stories and World Events, at the start, and when the settings or the characters were loaded again"""
        if self.__config.game.base_game == GameEnum.FALLOUT4:
            self.__world_stories = self.__world_events = None
            return
        self.__world_stories = self.__set_up_world_feature(self.__world_stories, WorldStories, StoryContext, "world_stories")
        self.__world_events = self.__set_up_world_feature(self.__world_events, WorldEvents, EventContext, "world_events")
        self.__config.on_setting_changed = self.__world_stories_setting_changed

    def __set_up_world_feature(self, running: Any, feature: type[DailyWork], context_type: type[WorldContext], key: str) -> Any:
        """Returns the one that was running, with a new context, or a new one

        Args:
            key: how the settings of its two models begin
        """
        try:
            context = context_type(self.__config, self.__game, self.__language_info["language"], lambda: self.__rememberer,
                                   lambda: self.__get_story_client(f"{key}_writer", f"{feature.NAME} Writer"),
                                   lambda: self.__get_story_client(f"{key}_judge", f"{feature.NAME} Judge"))
            if running:
                running.replace_context(context)
                return running
            return feature(context, turn=self.__world_turn)
        except Exception as e: # Never stops Mantella from starting
            feature.LOG.error(f"{feature.NAME} could not be started: {e}", exc_info=True)
            return running

    def __with_world_features(self, work: Callable[[DailyWork], GameReply | None]) -> list[GameReply]:
        """Does something with World Stories and with World Events. A problem in one of them never stops the other. Returns their questions to the game"""
        replies: list[GameReply] = []
        for feature in (self.__world_stories, self.__world_events):
            if feature:
                try:
                    reply = work(feature)
                    if reply:
                        replies.append(reply)
                except Exception as e:
                    feature.LOG.error(f"{feature.NAME} ran into a problem with a message of the game: {e}", exc_info=True)
        return replies

    def __get_story_client(self, key: str, label: str) -> "ClientBase | None":
        """The model that writes the stories or events, or the one that picks the best version. Made anew each time, as a button may be the
        first to use changed settings or a new key"""
        config = self.__config
        player2_feature = player2.WORLD_EVENTS if key.startswith("world_events") else player2.WORLD_STORIES
        try:
            return GameStateManager.__create_memory_task_client(
                label, getattr(config, f"{key}_llm_api"), getattr(config, f"{key}_llm"), getattr(config, f"{key}_llm_params"),
                getattr(config, f"{key}_custom_token_count"), getattr(config, f"apply_profile_{key}"), config, self.__api_file, "", player2_feature,
                response_timeout=max(config.llm_response_timeout, STORY_RESPONSE_TIMEOUT), picks_enabled_profile=True)
        except Exception as e:
            models_and_profiles_log.error(f"Could not create the {label} LLM client: {e}")
            return None

    def world_stories_day(self, input_json: dict[str, Any]) -> dict[str, Any]:
        """The daily message of the game, which it also sends when a save loads. Answered at once: the stories and events are written in the background"""
        is_without_conversation = game_messages.is_without_conversation(input_json)
        if is_without_conversation:
            self.__talk_left_behind = self.__talk # The save is from before it. Its memories are saved when the next conversation starts
        world_id, player_name = self.__get_world_id(input_json), str(input_json.get(comm_consts.KEY_WORLDSTORIES_PLAYERNAME, ""))
        day, hold_id = game_messages.read_day(input_json), game_messages.read_hold_id(input_json)
        can_people_come = game_messages.can_people_come(input_json)
        replies = self.__with_world_features(lambda feature: feature.on_day(world_id, player_name, day, hold_id, is_without_conversation, can_people_come))
        # MeetAt needs the places, also while World Stories and World Events are off. So does the question who in a story waits for the player
        can_people_wait = can_people_come and self.__config.world_stories_enabled and self.__config.world_stories_talks_are_remembered
        needs_places = not self.__game.places.are_known and ((game_messages.can_meet(input_json) and is_meet_at_used(self.__config)) or can_people_wait)
        if needs_places:
            self.__game.places.asked()
        # If people still wait in this save, the game hears that they no longer do, also after World Stories was turned off
        has_waiting = game_messages.has_waiting(input_json)
        return game_messages.write_reply(game_messages.merge_replies([*replies, GameReply(asks_for_news=has_waiting, wants_places=needs_places)]))

    def world_stories_places(self, input_json: dict[str, Any]) -> dict[str, Any]:
        """The indoor places of the game, also those from mods, after Mantella asked for them. The game also sends them by itself for a meeting
        that was agreed on before the list was there, and learns which place was meant"""
        self.__game.places.take(game_messages.read_places(input_json), game_messages.read_hold_names(input_json))
        WorldStories.LOG.debug(f"The game knows {len(self.__game.places)} indoor places where people can meet")
        name = game_messages.read_place_question(input_json)
        if name is None:
            return game_messages.write_reply(GameReply())
        place = self.__game.places.find(name)
        if not place:
            actions_log.warning(f"Nobody can meet you at {name}: there is no building with that name in the game")
        return game_messages.write_place(input_json, place)

    def world_stories_answers(self, input_json: dict[str, Any]) -> dict[str, Any]:
        """What the game knows about the people World Stories and World Events asked about, and the quest checks. Both get all the answers"""
        replies: list[GameReply] = []
        day = game_messages.read_day(input_json)
        if (self.__world_stories or self.__world_events) and day is not None:
            world_id = self.__get_world_id(input_json)
            if not self.__talk or self.__talk is self.__talk_left_behind: # Otherwise, the player's next line brings what has changed, so the NPCs are told about it
                self.__quest_tags.apply_report(self.__game, world_id, input_json, QuestTagTracker.MOMENT_WORLD_STORIES)
            answers = game_messages.read_answers(input_json, day)
            replies = self.__with_world_features(lambda feature: feature.on_answers(world_id, day, answers))
        return game_messages.write_reply(game_messages.merge_replies(replies))

    def __conversation_is_over(self) -> None:
        """After its memories were saved"""
        remembered_by = self.__talk.remembered_by if self.__talk else set()
        self.__talk = self.__talk_left_behind = None
        self.__with_world_features(lambda feature: feature.conversation_ended(remembered_by))

    def world_stories_news_request(self, input_json: dict[str, Any]) -> None:
        """The game's request for news has arrived. Once for each, before looking for news"""
        if self.__world_stories:
            self.__world_stories.request_for_news(self.__get_world_id(input_json), game_messages.read_news_request(input_json))

    def world_stories_news(self, input_json: dict[str, Any]) -> GameNews:
        """What the game shows and does now, because of the people in stories who want to talk to the player or wait for them"""
        return self.__world_stories.news(self.__get_world_id(input_json)) if self.__world_stories else GameNews(is_over=True)

    def __world_stories_setting_changed(self) -> None:
        """A setting was changed on the settings page. The game hears about it at once, if it matters for the people who want to talk to the player"""
        if self.__world_stories:
            self.__config.sync_who_can_come_from_definitions()
            self.__world_stories.settings_changed()

    def __tell_conversation_who_wants_to_talk(self, people: list[PersonRef], place_here: str) -> None:
        """World Stories: why somebody in the conversation wants to talk to the player or waits for them. Not in one without the player, where they
        could not talk to them

        Args:
            people: everybody in it besides the player, as the game names them
            place_here: the ID of the building the player is in, if somebody from a story waits for them there
        """
        talk = self.__talk
        if not self.__world_stories or not talk or talk.hides_player() or not talk.context.npcs_in_conversation.get_player_character():
            return
        try:
            talk.context.add_story_events(self.__world_stories.tell_conversation(people, place_here))
        except Exception as e: # Never stops a conversation
            WorldStories.LOG.error(f"World Stories could not look at who wants to talk to the player: {e}", exc_info=True)

    def _attach_sonnet_cache(self, client: Any, config: ConfigLoader, client_context: str) -> None:
        """Attach the Sonnet cache connector to a client when applicable."""
        if not client or not getattr(config, 'sonnet_prompt_caching_enabled', False):
            return
        try:
            client._sonnet_cache_connector = SonnetCacheConnector(True)
        except Exception as e:
            ai_replies_log.warning(f"Failed to attach Sonnet cache connector to {client_context}: {e}")

    def _create_rememberer(self, game: Gameable, config: ConfigLoader, client: LLMClient, summary_client, thoughts_client=None, reflection_client=None) -> Summaries:
        inner_monologue = InnerMonologue(game, config, client, self.__language_info['language'], thoughts_client)
        personal_reflection = PersonalReflection(game, config, client, self.__language_info['language'], reflection_client)
        # Vanilla Dialogues: the lines NPCs heard. Built with the rememberer, so new settings and a new game folder reach both
        self.__heard_lines_store: HeardLinesStore = JsonHeardLinesStore(game, config)
        self.__heard_lines_text: HeardLinesText = PlainHeardLinesText()
        self.__heard_lines_receiver: HeardLinesReceiver = GameHeardLinesReceiver(config, self.__heard_lines_store)
        return Summaries(
            game,
            config,
            client,
            self.__language_info['language'],
            summary_client,
            inner_monologue=inner_monologue,
            personal_reflection=personal_reflection,
            heard_lines_store=self.__heard_lines_store,
            heard_lines_text=self.__heard_lines_text,
        )

    def __take_heard_lines(self, input_json: dict[str, Any], conversation: Conversation | None):
        """Vanilla Dialogues: the lines the game caught since its last request. Taken first, before anything can turn the request
        away, as the game hands each line over once. Without a conversation (a start, the NPC checks), every line is kept as a heard line"""
        # Continue, player line and event requests name no world: without a conversation, their lines go to the last playthrough seen
        if conversation:
            self.__heard_lines_world_id = conversation.context.world_id
        elif comm_consts.KEY_STARTCONVERSATION_WORLDID in input_json:
            self.__heard_lines_world_id = self.__get_world_id(input_json)
        hand_over = input_json.get(comm_consts.KEY_HEARDLINES)
        if self.__heard_lines_world_id is None:
            # Mantella started over in the middle of a conversation: the game goes on with it, and its requests name no playthrough.
            # The lines wait for one that does (the next start or NPC check), instead of going into a "default" playthrough nobody plays
            if hand_over:
                self.__heard_lines_waiting.append(hand_over)
                vanilla_dialogues_log.info("Vanilla Dialogues: heard lines arrived before the game named the playthrough. They wait for the next request that names it")
            return
        waiting, self.__heard_lines_waiting = self.__heard_lines_waiting, []
        for text in waiting: # Older than this request's lines, and from a conversation that is no longer running: kept as heard lines
            self.__receive_heard_lines(text, self.__heard_lines_world_id, None)
        if hand_over:
            self.__receive_heard_lines(hand_over, self.__heard_lines_world_id, conversation)

    def __receive_heard_lines(self, hand_over: Any, world_id: str, conversation: Conversation | None):
        try:
            self.__heard_lines_receiver.receive(hand_over, world_id, conversation)
        except Exception as e:
            vanilla_dialogues_log.error(f"Vanilla Dialogues: could not handle the heard lines: {e}")

    def stop_voice_services(self) -> None:
        """Before Mantella starts over with new settings: stops the voice programs it started"""
        self.__chat_manager.stop_voice_services()

    @property
    def chat_manager(self) -> ChatManager:
        return self.__chat_manager

    @property
    def stt(self) -> Transcriber | None:
        """The speech-to-text in use, while the microphone is on"""
        return self.__stt

    def refresh_stt_key(self) -> None:
        """A key was saved in the Key box: speech-to-text uses it from the next line"""
        if self.__stt:
            self.__stt.refresh_key(self.__config)

    @utils.time_it
    def hot_swap_settings(self, game: Gameable, chat_manager: ChatManager, config: ConfigLoader, llm_client: LLMClient, secret_key_file: str, image_secret_key_file: str) -> bool:
        """Attempts to hot-swap settings without ending active conversations.
        
        Args:
            game: Updated game instance
            chat_manager: Updated chat manager instance
            config: Updated config loader instance
            llm_client: Updated LLM client instance
            secret_key_file: Updated secret key file
            image_secret_key_file: Updated image secret key file
            
        Returns:
            bool: True if hot-swap was successful, False otherwise
        """
        try:
            # Update LLM client with hot-swapping
            llm_client_success = self.__client.hot_swap_settings(config, secret_key_file, image_secret_key_file)
            if not llm_client_success:
                log.warning("LLM client hot-swap failed, using new client")
                self.__client = llm_client
            
            # Update basic components
            self.__game = game
            self.__config = config
            if self.__chat_manager is not chat_manager:
                self.__chat_manager.stop_voice_services(keep=chat_manager.tts) # a voice program Mantella started for the old settings
            self.__chat_manager = chat_manager

            # Update config-derived values
            self.__automatic_greeting = config.automatic_greeting
            self.__conv_has_narrator = config.narration_handling == NarrationHandlingEnum.USE_NARRATOR
            
            # Create separate LLM client for summaries if different settings are configured
            from src.llm.client_base import ClientBase
            from src.llm.key_file_resolver import key_file_resolver
            summary_client = GameStateManager.create_summary_client(config, secret_key_file, log_prefix="Hot-swap: ")
            
            # Create separate LLM client for multi-NPC conversations if different settings are configured
            if (config.multi_npc_llm_api != config.llm_api or 
                config.multi_npc_llm != config.llm or 
                config.multi_npc_llm_params != config.llm_params or 
                config.multi_npc_custom_token_count != config.custom_token_count):
                # Create separate client for multi-NPC conversations with different settings
                multi_npc_secret_key_files = key_file_resolver.get_key_files_for_service(config.multi_npc_llm_api, secret_key_file)
                
                # Apply profile parameters if enabled and profile exists
                multi_npc_llm_params = config.multi_npc_llm_params
                if config.apply_profile_multi_npc:
                    try:
                        from src.model_profile_manager import ModelProfileManager
                        profile_manager = ModelProfileManager()
                        multi_npc_llm_params = profile_manager.apply_profile_to_params(
                            service=config.multi_npc_llm_api,
                            model=config.multi_npc_llm,
                            fallback_params=config.multi_npc_llm_params
                        )
                        
                        # Log profile application for multi-NPC (hot-swap)
                        has_profile = profile_manager.has_profile(config.multi_npc_llm_api, config.multi_npc_llm)
                        if has_profile:
                            models_and_profiles_log.info(f"Hot-swap: Applied profile for multi-NPC conversations: {config.multi_npc_llm_api}/{config.multi_npc_llm}")
                            models_and_profiles_log.debug(f"Hot-swap Multi-NPC Profile Parameters: {multi_npc_llm_params}")
                        else:
                            models_and_profiles_log.info(f"Hot-swap: No profile found for multi-NPC {config.multi_npc_llm_api}/{config.multi_npc_llm}, using manual parameters: {multi_npc_llm_params}")
                            
                    except Exception as e:
                        models_and_profiles_log.error(f"Error applying profile for multi-NPC conversations: {e}")
                        multi_npc_llm_params = config.multi_npc_llm_params
                else:
                    models_and_profiles_log.debug(f"Hot-swap Multi-NPC Parameters (manual): {multi_npc_llm_params}")
                
                multi_npc_client = ClientBase(
                    config.multi_npc_llm_api,
                    config.multi_npc_llm,
                    multi_npc_llm_params,
                    config.multi_npc_custom_token_count,
                    multi_npc_secret_key_files,
                    response_timeout=config.llm_response_timeout,
                    player2_feature=player2.GROUP_CONVERSATION,
                )
                self._attach_sonnet_cache(multi_npc_client, config, "multi-NPC hot-swap client (diff settings)")
            elif config.apply_profile_multi_npc:
                # Same settings as main LLM but profile application is enabled for multi-NPC
                # Create a separate client with profile-applied parameters
                multi_npc_secret_key_files = key_file_resolver.get_key_files_for_service(config.llm_api, secret_key_file)
                
                multi_npc_llm_params = config.llm_params
                try:
                    from src.model_profile_manager import ModelProfileManager
                    profile_manager = ModelProfileManager()
                    multi_npc_llm_params = profile_manager.apply_profile_to_params(
                        service=config.llm_api,
                        model=config.llm,
                        fallback_params=config.llm_params
                    )
                    
                    # Log profile application for multi-NPC (same model as main - hot-swap)
                    has_profile = profile_manager.has_profile(config.llm_api, config.llm)
                    if has_profile:
                        models_and_profiles_log.info(f"Hot-swap: Applied profile for multi-NPC conversations (same model as main): {config.llm_api}/{config.llm}")
                        models_and_profiles_log.debug(f"Hot-swap Multi-NPC Profile Parameters (same model): {multi_npc_llm_params}")
                    else:
                        models_and_profiles_log.info(f"Hot-swap: No profile found for multi-NPC {config.llm_api}/{config.llm}, using manual parameters: {multi_npc_llm_params}")
                        
                except Exception as e:
                    models_and_profiles_log.error(f"Error applying profile for multi-NPC conversations: {e}")
                    multi_npc_llm_params = config.llm_params
                
                multi_npc_client = ClientBase(
                    config.llm_api,
                    config.llm,
                    multi_npc_llm_params,
                    config.custom_token_count,
                    multi_npc_secret_key_files,
                    response_timeout=config.llm_response_timeout,
                    player2_feature=player2.GROUP_CONVERSATION,
                )
                self._attach_sonnet_cache(multi_npc_client, config, "multi-NPC hot-swap client (profiled main settings)")
            else:
                # Use the same client for multi-NPC conversations
                multi_npc_client = None
            
            # Update rememberer with new config and summary client
            thoughts_client = GameStateManager.create_thoughts_client(config, secret_key_file, summary_client, log_prefix="Hot-swap: ")
            reflection_client = GameStateManager.create_reflection_client(config, secret_key_file, summary_client, log_prefix="Hot-swap: ")
            self.__rememberer = self._create_rememberer(game, config, self.__client, summary_client, thoughts_client, reflection_client)
            
            # Update chat manager with multi-NPC client
            chat_manager.update_multi_npc_client(multi_npc_client)
            chat_manager.update_game_master_client(GameStateManager.create_game_master_client(config, secret_key_file, log_prefix="Hot-swap: "))
            self.__npc_initiative_client = None # Recreated with the new settings on the next check
            self.__npc_event_clients = {}
            self.__proofread_client = None # Recreated with the new settings when the next conversation starts
            self.__set_up_world_stories()
            if self.__talk and (self.__talk.context.npc_event or self.__talk.context.shout):
                self.__ensure_game_master_client()
            
            # Clear per-character client cache to force recreation with new settings
            chat_manager.clear_per_character_client_cache()

            # Update STT settings (hot-swap) if a transcriber exists
            try:
                if self.__stt:
                    # Try in-place hot swap first
                    stt_in_place = False
                    if hasattr(self.__stt, 'hot_swap_settings'):
                        stt_in_place = self.__stt.hot_swap_settings(config)
                    if not stt_in_place:
                        # Rebuild transcriber on heavy changes
                        was_listening = False
                        try:
                            was_listening = self.__stt.is_listening
                        except Exception:
                            was_listening = False
                        try:
                            self.__stt.stop_listening()
                        except Exception:
                            pass
                        self.__stt = Transcriber(config, self.__stt_api_file, self.__api_file)
                        # Do not auto-start listening; the conversation loop will restart it as needed
                        if was_listening:
                            microphone_log.info("Rebuilt STT transcriber due to hot-swap; listening will restart on next tick.")
            except Exception as e:
                log.error(f"Failed to hot-swap STT settings: {e}")
            
            # If there's an active conversation, update it with new settings
            if self.__talk:
                # Determine which client to use for the conversation
                # If random selection is enabled, don't override with the main client
                conversation_client = self.__client  # Default to main client
                
                # Check if random selection is enabled for both conversation types
                try:
                    from src.random_llm_selector import RandomLLMSelector
                    from src.llm.client_base import ClientBase
                    from src.llm.key_file_resolver import key_file_resolver
                    random_selector = RandomLLMSelector()
                    
                    # Random selection for one-on-one conversations
                    if config.random_llm_one_on_one_enabled:
                        # Get a new random selection for this hot-swap
                        llm_selection = random_selector.select_random_llm_for_conversation(
                            conversation_type="one_on_one",
                            config=config,
                            fallback_service=config.llm_api,
                            fallback_model=config.llm,
                            fallback_params=config.llm_params,
                            fallback_token_count=config.custom_token_count
                        )
                        
                        # Create new client with random selection
                        selected_secret_key_files = key_file_resolver.get_key_files_for_service(llm_selection.service, secret_key_file)
                        
                        conversation_client = ClientBase(
                            llm_selection.service,
                            llm_selection.model,
                            llm_selection.parameters,
                            llm_selection.token_count,
                            selected_secret_key_files,
                            response_timeout=config.llm_response_timeout,
                        )
                        self._attach_sonnet_cache(conversation_client, config, "random one-on-one hot-swap client")
                        
                        profile_status = "with profile" if llm_selection.from_profile else "without profile"
                        models_and_profiles_log.info(f"Hot-swap: Using randomly selected LLM for one-on-one conversation: {llm_selection.service}/{llm_selection.model} ({profile_status})")
                    
                    # Random selection for multi-NPC conversations
                    if config.random_llm_multi_npc_enabled:
                        # Get a new random selection for multi-NPC hot-swap
                        multi_npc_selection = random_selector.select_random_llm_for_conversation(
                            conversation_type="multi_npc",
                            config=config,
                            fallback_service=config.multi_npc_llm_api,
                            fallback_model=config.multi_npc_llm,
                            fallback_params=config.multi_npc_llm_params,
                            fallback_token_count=config.multi_npc_custom_token_count
                        )
                        
                        # Create new multi-NPC client with random selection
                        multi_npc_secret_key_files = key_file_resolver.get_key_files_for_service(multi_npc_selection.service, secret_key_file)
                        
                        multi_npc_conversation_client = ClientBase(
                            multi_npc_selection.service,
                            multi_npc_selection.model,
                            multi_npc_selection.parameters,
                            multi_npc_selection.token_count,
                            multi_npc_secret_key_files,
                            response_timeout=config.llm_response_timeout,
                            player2_feature=player2.GROUP_CONVERSATION,
                        )
                        self._attach_sonnet_cache(multi_npc_conversation_client, config, "random multi-NPC hot-swap client")
                        # Update the chat manager with the randomly selected multi-NPC client
                        chat_manager.update_multi_npc_client(multi_npc_conversation_client)
                        
                        profile_status = "with profile" if multi_npc_selection.from_profile else "without profile"
                        models_and_profiles_log.info(f"Hot-swap: Using randomly selected LLM for multi-NPC conversation: {multi_npc_selection.service}/{multi_npc_selection.model} ({profile_status})")
                        
                except Exception as e:
                    models_and_profiles_log.error(f"Error in random LLM selection during hot-swap, using main client: {e}")
                    conversation_client = self.__client
                
                # Update the chat manager with the conversation client
                if conversation_client != self.__client:
                    chat_manager.update_primary_client(conversation_client)
                
                success = self.__talk.hot_swap_settings(
                    config=config,
                    llm_client=conversation_client,
                    chat_manager=chat_manager,
                    rememberer=self.__rememberer,
                    stt=self.__stt
                )
                if not success:
                    return False
            
            log.debug("GameStateManager hot-swap completed successfully")
            return True
            
        except Exception as e:
            log.error(f"GameStateManager hot-swap failed: {e}")
            return False

    ###### react to calls from the game #######
    @utils.time_it
    def start_conversation(self, input_json: dict[str, Any], ends_before: int | None = None) -> dict[str, Any]:
        """See __start_conversation"""
        is_after_check = bool(input_json.get(comm_consts.KEY_STARTCONVERSATION_NPCINITIATIVE)) or bool(input_json.get(comm_consts.KEY_NPCEVENT_ID))
        self.__first_line_timer().start_arrived(is_after_check)
        reply = self.__start_conversation(input_json, ends_before)
        self.__first_line_timer().start_replied(reply)
        return reply

    def __start_conversation(self, input_json: dict[str, Any], ends_before: int | None = None) -> dict[str, Any]:
        """
        Args:
            ends_before (int | None): ends_requested when the request arrived. Those ends are for the conversation before, which ends here
                if they haven't been handled yet. An end that arrived after this request is for the new conversation, and still ends it
        """
        self.__take_heard_lines(input_json, None) # Lines from before a conversation are never "nearby, now"
        self.__conversation_start_count += 1 # Any NPC Initiative check still running is no longer needed
        if ends_before is not None and self.__ends_requested > ends_before:
            # The game ended this conversation while the request waited for the ones before. It was told so already, and the end
            # was for this conversation, so it is not started. The last conversation's end is handled by its own end request
            log.info("The conversation was ended before it started")
            return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_ENDCONVERSATION}
        self.__ends_handled = max(self.__ends_handled, self.__ends_requested if ends_before is None else ends_before)
        # The game ended the last conversation and its end has not been handled yet. Or the game and server are out of sync
        # due to some previous error -> close conversation and start a new one
        if self.__talk:
            self.__talk.end()
        self.__conversation_is_over()
        self.__start_line_reply = None

        self.__chat_manager.reset_sequential_llm_selection()

        world_id = self.__get_world_id(input_json)
        # Before anybody's memories are read: an older save may have been loaded
        day, people = self.__read_day(input_json.get(comm_consts.KEY_CONTEXT) or {}), game_messages.read_people(input_json)
        self.__with_world_features(lambda feature: feature.conversation_starts(world_id, day, people))

        if input_json.__contains__(comm_consts.KEY_INPUTTYPE):
            self.process_stt_setup(input_json)
        
        # Create conversation context to determine conversation type
        context_for_conversation = Context(world_id, self.__config, self.__client, self.__rememberer, self.__language_info)
        # Set before the first system prompt is built, which happens in __update_context below
        context_for_conversation.npc_initiative = bool(input_json.get(comm_consts.KEY_STARTCONVERSATION_NPCINITIATIVE, False))
        context_for_conversation.started_by_npc = context_for_conversation.npc_initiative
        event_id = int(input_json.get(comm_consts.KEY_NPCEVENT_ID, 0))
        pending_event, self.__pending_npc_event = self.__pending_npc_event, None
        if event_id:
            if pending_event and pending_event.id == event_id and self.__ensure_game_master_client():
                context_for_conversation.npc_event = pending_event
                game_master_log.info(f"NPC Event {event_id} starts: {pending_event.text}")
            else:
                game_master_log.warning(f"NPC Event {event_id} could not be started. Without the Game Master model the start fails, otherwise the NPCs have a radiant conversation instead.")
        
        # Determine LLM client to use based on random selection settings
        conversation_llm_client = self.__client  # Default to main client
        
        # Check random LLM selection for both conversation types
        try:
            from src.random_llm_selector import RandomLLMSelector
            from src.llm.client_base import ClientBase
            from src.llm.key_file_resolver import key_file_resolver
            random_selector = RandomLLMSelector()
            
            # Random selection for one-on-one conversations
            if self.__config.random_llm_one_on_one_enabled:
                llm_selection = random_selector.select_random_llm_for_conversation(
                    conversation_type="one_on_one",
                    config=self.__config,
                    fallback_service=self.__config.llm_api,
                    fallback_model=self.__config.llm,
                    fallback_params=self.__config.llm_params,
                    fallback_token_count=self.__config.custom_token_count
                )
                
                # Always use the random selection result if random selection is enabled
                # Even if it's the same as current config, create a new client to ensure proper setup
                selected_secret_key_files = key_file_resolver.get_key_files_for_service(llm_selection.service, self.__api_file)
                
                # Create client for this conversation
                conversation_llm_client = ClientBase(
                    llm_selection.service,
                    llm_selection.model,
                    llm_selection.parameters,
                    llm_selection.token_count,
                    selected_secret_key_files,
                    response_timeout=self.__config.llm_response_timeout,
                )
                self._attach_sonnet_cache(conversation_llm_client, self.__config, "random one-on-one client")
                
                profile_status = "with profile" if llm_selection.from_profile else "without profile"
                models_and_profiles_log.info(f"Using randomly selected LLM for one-on-one conversation: {llm_selection.service}/{llm_selection.model} ({profile_status})")
            
            # Random selection for multi-NPC conversations
            if self.__config.random_llm_multi_npc_enabled:
                multi_npc_selection = random_selector.select_random_llm_for_conversation(
                    conversation_type="multi_npc",
                    config=self.__config,
                    fallback_service=self.__config.multi_npc_llm_api,
                    fallback_model=self.__config.multi_npc_llm,
                    fallback_params=self.__config.multi_npc_llm_params,
                    fallback_token_count=self.__config.multi_npc_custom_token_count
                )
                
                # Create a new multi-NPC client for this conversation
                multi_npc_secret_key_files = key_file_resolver.get_key_files_for_service(multi_npc_selection.service, self.__api_file)
                
                multi_npc_conversation_client = ClientBase(
                    multi_npc_selection.service,
                    multi_npc_selection.model,
                    multi_npc_selection.parameters,
                    multi_npc_selection.token_count,
                    multi_npc_secret_key_files,
                    response_timeout=self.__config.llm_response_timeout,
                    player2_feature=player2.GROUP_CONVERSATION,
                )
                
                self._attach_sonnet_cache(multi_npc_conversation_client, self.__config, "random multi-NPC client")
                
                # Update the chat manager with the randomly selected multi-NPC client
                self.__chat_manager.update_multi_npc_client(multi_npc_conversation_client)
                
                profile_status = "with profile" if multi_npc_selection.from_profile else "without profile"
                models_and_profiles_log.info(f"Using randomly selected LLM for multi-NPC conversation: {multi_npc_selection.service}/{multi_npc_selection.model} ({profile_status})")
                    
        except Exception as e:
            models_and_profiles_log.error(f"Error in random LLM selection, using default clients: {e}")
            conversation_llm_client = self.__client
        
        # Update the chat manager to use the conversation-specific client
        if conversation_llm_client != self.__client:
            self.__chat_manager.update_primary_client(conversation_llm_client)
        
        self.__talk = Conversation(context_for_conversation, self.__chat_manager, self.__rememberer, conversation_llm_client, self.__stt, self.__mic_input, self.__mic_ptt,
                                   heard_lines_text=self.__heard_lines_text, heard_lines_store=self.__heard_lines_store,
                                   proofreader=self.__make_proofreader())
        self.__talk.warm_up_proofreading()
        # Just saying something and NPC Events: the conversation starts already shouting. Applied before the first
        # conversation type is chosen, so it starts as a Shout conversation, and before anything is said, so people who join heard it all
        if not self.__apply_shout(input_json):
            self.__talk.end()
            self.__conversation_is_over()
            return self.error_message("This conversation needs the Game Master model. Set it up in Mantella's settings")
        timer = self.__shout_timer()
        start_line = str(input_json.get(comm_consts.KEY_STARTCONVERSATION_PLAYERLINE, "") or "").strip()
        if timer and (start_line or comm_consts.KEY_GAME_LINE_READY_MS in input_json):
            # Saying something typed to the room: the wait starts now. The line came with this request, or an older game sends it with a later one
            timer.start(int(input_json.get(comm_consts.KEY_GAME_LINE_READY_MS, 0)), waits_for_line=not start_line)
        # Quest tag changes are recorded before the NPCs are loaded, so NPCs with the tag know them in this conversation
        start_context: dict[str, Any] = input_json.get(comm_consts.KEY_CONTEXT, {})
        self.__quest_tags.apply_report(self.__game, world_id, start_context, QuestTagTracker.MOMENT_START)
        self.__update_context(input_json)
        self.__try_preload_voice_model()
        self.__talk.start_conversation()
        player_line = self.__take_start_line(start_line, input_json) if start_line else ""

        reply: dict[str, Any] = {
            comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTTYPE_STARTCONVERSATIONCOMPLETED,
            comm_consts.KEY_STARTCONVERSATION_USENARRATOR: self.__conv_has_narrator,
            comm_consts.KEY_GAMEMASTERMODE: multi_npc_game_master.is_enabled(self.__config)}
        if player_line:
            reply[comm_consts.KEY_PLAYER_LINE] = player_line
        if self.__quest_tags.is_game_list_out_of_date(self.__game, start_context):
            # The game hands the list to its check plugin and sends fresh answers with its next continue request (the catch-up)
            reply[comm_consts.KEY_QUESTCHECKS_LIST] = self.__quest_tags.get_check_list_payload(self.__game)
        self.__note_shout_reply(reply)
        return reply

    def __make_proofreader(self) -> LineProofreader:
        """Proofread What You Said for a new conversation. Its client is made again only when its settings changed"""
        config = self.__config
        if not config.proofread:
            return NoLineProofreader()
        settings = (config.proofread_llm_api, config.proofread_llm, json.dumps(config.proofread_llm_params, sort_keys=True, default=str),
                    config.proofread_custom_token_count, config.apply_profile_proofread, config.proofread_timeout, config.llm_response_timeout)
        if self.__proofread_client is None or settings != self.__proofread_client_settings:
            self.__proofread_client = GameStateManager.create_proofread_client(config, self.__api_file)
            self.__proofread_client_settings = settings
        if self.__proofread_client is None:
            return NoLineProofreader()
        return LlmLineProofreader(self.__proofread_client, config)

    def __take_start_line(self, line: str, input_json: dict[str, Any]) -> str:
        """Saying something typed to the room: the line came with the start, so it is taken now, as when the player's turn comes. The game
        asks to continue next. A reply that has something for the game, such as the player's voiced line, goes back to that request

        Returns:
            str: the player's line as the NPCs got it, for the start reply (Show What You Said shows it once, when the start reply arrives)"""
        line_json = {comm_consts.KEY_REQUESTTYPE_PLAYERINPUT: line,
                     comm_consts.KEY_CONTINUECONVERSATION_TOPICINFOFILE: input_json.get(comm_consts.KEY_CONTINUECONVERSATION_TOPICINFOFILE, 1)}
        reply = self.__handle_player_input(line_json, details_applied=True)
        player_line = str(reply.pop(comm_consts.KEY_PLAYER_LINE, "") or "")
        is_plain = reply.get(comm_consts.KEY_REPLYTYPE) == comm_consts.KEY_REPLYTYPE_NPCTALK and comm_consts.KEY_REPLYTYPE_NPCTALK not in reply
        if not is_plain:
            self.__start_line_reply = reply
        return player_line

    def __first_line_timer(self) -> FirstLineTimer:
        """Timings log at Full: from an NPC Initiative or NPC Event check, or a Conversation, Nearby or Random Event, to the first line it
        brings. Made on first use"""
        timer = getattr(self, "_GameStateManager__first_line_timer_made", None)
        if timer is None:
            timer = FirstLineTimer()
            self.__first_line_timer_made = timer
        return timer

    def __shout_timer(self) -> ShoutTimer | None:
        """Timings log at Full: the timer of the wait for the first answer while shouting. None while not shouting"""
        from src.conversation.bystanders import ShoutState
        shout_state = self.__talk.context.shout if self.__talk else None
        return shout_state.timer if isinstance(shout_state, ShoutState) else None

    def __player_name(self) -> str:
        player = self.__talk.context.npcs_in_conversation.get_player_character() if self.__talk else None
        return player.name if player else ""

    def __note_shout_reply(self, reply: dict[str, Any]):
        """The reply is going out: a step of the wait for the first answer while shouting, or its end"""
        timer = self.__shout_timer()
        if timer and timer.is_running:
            timer.reply_sent(reply, self.__player_name())

    @utils.time_it
    def continue_conversation(self, input_json: dict[str, Any]) -> dict[str, Any]:
        # Taken first: when nobody answers a line said to the room, the conversation is gone by the time the reply goes out
        timer = self.__shout_timer()
        player_name = self.__player_name()
        request_type = str(input_json.get(comm_consts.KEY_REQUESTTYPE, ""))
        if timer:
            timer.request_arrived(request_type)
        self.__first_line_timer().request_arrived(request_type, reading_ms(input_json))
        reply = self.__continue_conversation(input_json)
        if timer and timer.is_running:
            timer.reply_sent(reply, player_name)
        self.__first_line_timer().reply_sent(reply, player_name)
        return reply

    def __continue_conversation(self, input_json: dict[str, Any]) -> dict[str, Any]:
        self.__take_heard_lines(input_json, self.__talk)
        if(not self.__talk ):
            return self.error_message("No running conversation.")
        if self.__talk.is_stopping: # The game ended it after sending this request
            return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_ENDCONVERSATION}

        self.__talk.mark_playback_started()

        # comm_consts.KEY_INPUTTYPE is passed when the mic settings have been changed in the MCM since beginning the conversation
        # If this happens, switch the STT settings to match the new input type
        if input_json.__contains__(comm_consts.KEY_INPUTTYPE):
            self.process_stt_setup(input_json)
            self.__talk.set_mic_setup(self.__stt, self.__mic_input, self.__mic_ptt) # The running conversation listens from the next turn

        if self.__should_reload:
            self.__talk.reload_conversation()
            self.__should_reload = False

        topicInfoID: int = int(input_json.get(comm_consts.KEY_CONTINUECONVERSATION_TOPICINFOFILE,1))

        event = self.__talk.context.npc_event
        if event:
            event.apply_game_update(input_json.get(comm_consts.KEY_NPCEVENT_PLAYERNOTICEABLE))
        is_shout_unavailable = not self.__apply_shout(input_json)
        # The catch-up: answers to a check list the start reply just sent. Recorded, never announced
        changes, _ = self.__quest_tags.apply_report(self.__game, self.__talk.context.world_id, input_json, QuestTagTracker.MOMENT_CATCHUP)
        self.__reload_present_npcs = len(changes) > 0
        try:
            self.__update_context(input_json)
        finally:
            self.__reload_present_npcs = False
        timer = self.__shout_timer()
        if timer:
            timer.request_read()
        # The game's answer to an action that answers back came with this request's events: the NPC goes on with it
        self.__talk.resume_after_action()
        if self.__start_line_reply is not None:
            # The line said to the room came with the start: the first continue request gets what it brought, as the player's input request did
            reply, self.__start_line_reply = self.__start_line_reply, None
            return reply

        while True:
            replyType, sentence_to_play = self.__talk.continue_conversation()
            if replyType == comm_consts.KEY_REQUESTTYPE_TTS:
                # if player input is detected mid-response, immediately process the player input
                reply = self.player_input({"mantella_context": {}, "mantella_player_input": "", "mantella_request_type": "mantella_player_input"})
                self.__first_line = False # since the NPC is already speaking in-game, setting this to True would just cause two voicelines to play at once
                continue # continue conversation with new player input (ie call self.__talk.continue_conversation() again)
            else:
                reply: dict[str, Any] = {comm_consts.KEY_REPLYTYPE: replyType}
                break
        if replyType == comm_consts.KEY_REPLYTYPE_PLAYERTALK:
            self.__talk.prepare_proofreading() # Ready while the player talks or types

        if is_shout_unavailable:
            reply[comm_consts.KEY_SHOUT_UNAVAILABLE] = True
        shout_state = self.__talk.context.shout
        if replyType == comm_consts.KEY_REPLYTYPE_SHOUT_ADDACTOR and shout_state and shout_state.pending_add:
            reply[comm_consts.KEY_SHOUT_ADDACTOR_REFIDS] = [person.refid for person in shout_state.pending_adds()]
        if event and replyType == comm_consts.KEY_REPLYTYPE_NPCEVENT_ADDACTOR and event.pending_add:
            reply[comm_consts.KEY_NPCEVENT_ADDACTOR_REFID] = event.pending_add.refid
        elif event and replyType == comm_consts.KEY_REPLYTYPE_ENDCONVERSATION:
            # The scene is over. The game only cleans up on its side, so the conversation ends here and its summaries are saved
            game_master_log.info("NPC Event ended")
            if not self.__talk.has_already_ended:
                self.__talk.end()
            self.__conversation_is_over()
            return reply
        if replyType == comm_consts.KEY_REPLYTYPE_ENDCONVERSATION and self.__talk.ended_unanswered:
            # Just saying something and nobody answered. The game only cleans up on its side, so the conversation ends here
            self.__talk.end()
            self.__conversation_is_over()
            return reply

        if replyType == comm_consts.KEY_REPLYTYPE_NPCACTION and sentence_to_play:
            # Actions without a line. The game does them for the speaker, then asks to continue: with its answer if one of them answers back
            show_players_line()
            reply[comm_consts.KEY_REPLYTYPE_NPCACTION] = {
                comm_consts.KEY_ACTOR_SPEAKER: sentence_to_play.speaker.name,
                comm_consts.KEY_ACTOR_ACTIONS: sentence_to_play.actions,
                comm_consts.KEY_ACTOR_ACTIONS_REQUIRE_RESPONSE: FunctionManager.any_action_requires_response(sentence_to_play.actions),
            }
            reply[comm_consts.KEY_GAMEMASTERMODE] = multi_npc_game_master.is_enabled(self.__config)
            return reply
        if sentence_to_play:
            if not sentence_to_play.error_message:
                spoken_line(log, sentence_to_play.speaker.name, sentence_to_play.text)
                self.__game.prepare_sentence_for_game(sentence_to_play, self.__talk.context, self.__config, topicInfoID, self.__first_line)                        
                reply[comm_consts.KEY_REPLYTYPE_NPCTALK] = self.sentence_to_json(sentence_to_play, topicInfoID)
                self.__first_line = False

                if has_action(sentence_to_play.actions, comm_consts.ACTION_RELOADCONVERSATION):
                    # Reload on next continue, but first inform the player that a reload will happen with the "gather thoughts" voiceline
                    self.__should_reload = True
            else:
                self.__talk.end()
                return self.error_message(sentence_to_play.error_message)        
        reply[comm_consts.KEY_GAMEMASTERMODE] = multi_npc_game_master.is_enabled(self.__config) # The game needs it for the events, and it can change mid-conversation
        return reply

    @utils.time_it
    def player_input(self, input_json: dict[str, Any]) -> dict[str, Any]:
        self.__first_line_timer().stop() # The player spoke first: what follows is their line's
        self.__take_heard_lines(input_json, self.__talk)
        if(not self.__talk ):
            return self.error_message("No running conversation.")
        if self.__talk.is_stopping: # The game ended it after sending this request
            return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_ENDCONVERSATION}
        # Shout can't be used without a Game Master: the line is still handled as a private one, and the game switches Shout off again
        is_shout_unavailable = not self.__apply_shout(input_json)
        timer = self.__shout_timer()
        has_line = bool(str(input_json.get(comm_consts.KEY_REQUESTTYPE_PLAYERINPUT, "")).strip())
        line_ready_ms = int(input_json.get(comm_consts.KEY_GAME_LINE_READY_MS, 0))
        if timer and has_line:
            timer.player_line_arrived(line_ready_ms)
        elif timer:
            # The microphone: the wait starts once the player has stopped speaking (Conversation.process_player_input)
            timer.stop()
        reply = self.__handle_player_input(input_json)
        if is_shout_unavailable:
            reply[comm_consts.KEY_SHOUT_UNAVAILABLE] = True
        self.__note_shout_reply(reply)
        return reply

    def conversation_event(self, input_json: dict[str, Any]) -> dict[str, Any]:
        """See __conversation_event"""
        kind = str(input_json.get(comm_consts.KEY_EVENT_KIND, "")).lower()
        title = {"conversation": "Conversation Event", "nearby": "Nearby Event"}.get(kind, "Random Event")
        self.__first_line_timer().started(title, "the event", GAME_EVENT_READY, request_ready_ms(input_json))
        reply = self.__conversation_event(input_json)
        self.__first_line_timer().answered("Mantella: writing what happens", bool(reply.get(comm_consts.KEY_EVENT_RESULT)), "nothing happened", is_check=False)
        return reply

    def __conversation_event(self, input_json: dict[str, Any]) -> dict[str, Any]:
        """Conversation, Nearby and Random Events, picked on the Conversation Wheel during the player's turn. The event generator writes
        something that happens, which is added to the conversation as narration. Then the Game Master picks who reacts first.
        Needs Game Master Mode. Uses the NPC Event Generator model, also when NPC Events are off.
        Never replies with an error: any failure means nothing happened, and it is the player's turn again"""
        nothing = {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_CONVERSATIONEVENT, comm_consts.KEY_EVENT_RESULT: False,
                   comm_consts.KEY_GAMEMASTERMODE: multi_npc_game_master.is_enabled(self.__config)}
        talk = self.__talk
        self.__take_heard_lines(input_json, talk)
        if not talk:
            return nothing
        talk.forget_event_picked()
        cancel_count = self.__event_cancel_count
        is_cancelled = lambda: self.__event_cancel_count != cancel_count or self.__talk is not talk or talk.is_stopping
        try:
            from src.conversation.context import build_bios_and_summaries_text
            from src.conversation.npc_event import generate_conversation_event
            from src.conversation.bystanders import ShoutState
            self.__apply_shout(input_json)
            self.__update_context(input_json)
            kind = str(input_json.get(comm_consts.KEY_EVENT_KIND, "")).lower() # Papyrus can change a string's case: "random" arrives as "Random"
            if not multi_npc_game_master.is_enabled(self.__config):
                game_master_log.warning("Events need Game Master Mode")
                return nothing
            if not self.__ensure_game_master_client():
                game_master_log.error("Events need the Game Master model. Set up the Game Master LLM Service and Game Master Model.")
                return nothing
            context = talk.context
            player = context.npcs_in_conversation.get_player_character()
            player_name = player.name if player else ""
            player_description = self.__config.player_character_description
            if player and player.get_custom_character_value(comm_consts.KEY_ACTOR_PC_DESCRIPTION):
                player_description = player.get_custom_character_value(comm_consts.KEY_ACTOR_PC_DESCRIPTION)
            members = context.get_characters_excluding_player().get_all_characters()
            # Nearby and Random: the people nearby the game found, nearest first (Random: the NPCs in the conversation too). Only the nearest
            # (Most People Described) get their bios and memories: those in the conversation are loaded already, Shout has those it was sent
            # (the game sends them only once), and the game sent the others in full
            shout_characters = context.shout.characters if isinstance(context.shout, ShoutState) else {}
            loaded: dict[int, Character] = {}
            for actor_json in input_json.get(comm_consts.KEY_EVENT_NEARBY_ACTORS, []):
                character = self.load_character(actor_json, context.world_id)
                if character:
                    loaded[int(actor_json[comm_consts.KEY_ACTOR_REFID])] = character
            members_by_ref_id = {npc.ref_id: npc for npc in members}
            refids = input_json.get(comm_consts.KEY_EVENT_NEARBY_REFIDS, [])
            for refid in refids:
                member = members_by_ref_id.get(utils.mask_load_order(utils.convert_to_skyrim_hex_format(str(refid))))
                if member:
                    loaded[int(refid)] = member
                elif int(refid) not in loaded and int(refid) in shout_characters:
                    loaded[int(refid)] = shout_characters[int(refid)]
            people = self.__label_nearby(refids, input_json.get(comm_consts.KEY_EVENT_NEARBY_NAMES, []), {refid: c.name for refid, c in loaded.items()})
            hides_player = talk.is_directed() # Director Mode: the player is not part of the scene, so the event is never about them
            if hides_player and player:
                people = [person for person in people if person.ref_id != player.ref_id]
            if kind == "conversation":
                names = [npc.name for npc in members]
                described = members
            else:
                names = [person.name for person in people]
                max_described = max(0, int(input_json.get(comm_consts.KEY_EVENT_MAXDESCRIBED, 6)))
                described = [loaded[person.refid] for person in people[:max_described] if person.refid in loaded]
            includes_player = bool(getattr(self.__config, f"{kind}_event_include_player", False))
            if includes_player and player_name and not hides_player:
                names.append(player_name)
            # The people who join because of it were busy with it: they heard nothing said before it, whether Include Me is on or not.
            # Not in Director Mode, which has its own rules
            newcomers_start_at_event = kind in ("nearby", "random") and bool(player_name) and not hides_player
            bios_and_summaries = build_bios_and_summaries_text(described, self.__config, self.__rememberer, context.world_id, player_name or None,
                                                               contains_player=True, always_multi_npc=True, hide_player=hides_player)
            history_lines = talk.event_history_lines() if bool(getattr(self.__config, f"{kind}_event_send_history", False)) else []
            hint = str(input_json.get(comm_consts.KEY_EVENT_HINT, "")).strip()
            game_master_log.info(f"Event ({kind}) about: {', '.join(names) or 'nobody'}. With bios and memories: {', '.join(c.name for c in described) or 'nobody'}."
                            + (f" Hint: {hint}" if hint else ""))
            text = generate_conversation_event(self.__config, self.__get_npc_event_client(), kind, names, player_name, player_description,
                                               context.location, context.ingame_time, context.weather, bios_and_summaries, hint, history_lines, is_cancelled,
                                               hides_player=hides_player, day=context.ingame_day)
            if is_cancelled():
                game_master_log.info("Event cancelled: the conversation ended")
                return nothing
            if not text:
                return nothing
            members_ref_ids = set(members_by_ref_id)
            nearby = [person for person in people if person.ref_id not in members_ref_ids]
            nearby_characters = {refid: character for refid, character in loaded.items() if character.ref_id not in members_ref_ids}
            talk.add_event(text, kind, self.__shout_settings(input_json), nearby, nearby_characters, newcomers_start_at_event=newcomers_start_at_event)
            return {**nothing, comm_consts.KEY_EVENT_RESULT: True, comm_consts.KEY_EVENT_TEXT: text}
        except Exception as e:
            game_master_log.error(f"Event failed: {e}")
            return nothing

    def __handle_player_input(self, input_json: dict[str, Any], details_applied: bool = False) -> dict[str, Any]:
        """
        Args:
            details_applied (bool): the game's details for the line (people, context, quest checks) were already taken, as when the line
                said to the room came with the start
        """
        
        self.__first_line = True
        
        player_text: str = input_json.get(comm_consts.KEY_REQUESTTYPE_PLAYERINPUT, '')
        details_follow = bool(input_json.get(comm_consts.KEY_PLAYERINPUT_DETAILSFOLLOW, False))
        if not details_follow and not details_applied:
            quest_events = self.__get_quest_tag_announcements(input_json)
            self.__update_context(input_json, quest_events)
        updated_player_text, update_events, player_spoken_sentence = self.__talk.process_player_input(player_text, details_follow)
        if updated_player_text is None:
            # The player picked an event on the Conversation Wheel instead of speaking. Still their turn: the game sends the event now
            return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_PLAYERTALK}
        if update_events:
            return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REQUESTTYPE_TTS, comm_consts.KEY_TRANSCRIBE: updated_player_text}
        if not updated_player_text.strip():
            # Nothing was said: Answer again in the conversation editor ended the wait for the player's voice, or took the "." they typed.
            # The NPCs' new answer is being written, and the game asks for it with its next request
            return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_NPCTALK}

        npcs_in_conversation = self.__talk.context.npcs_in_conversation
        keyword_action = self.__talk.keyword_action(updated_player_text)
        if keyword_action and keyword_action.identifier == LISTEN:
            # Saying "listen" gives the player more time for their next line. Never sent to the game, and the NPCs still hear it
            self.__talk.listen_longer()
        elif keyword_action and npcs_in_conversation.last_added_character:
            # The player response is just the name of an action the NPCs can use here: force the action to trigger
            # (the game does it with the last NPC who spoke)
            speaker = npcs_in_conversation.last_added_character
            # Another mod's action gets its details as when the NPC starts a line with it, or its mod does nothing
            return self.__with_player_line({comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_NPCACTION,
                    comm_consts.KEY_REPLYTYPE_NPCACTION: {
                        'mantella_actor_speaker': speaker.name,
                        'mantella_actor_actions': [FunctionManager.keyword_action(keyword_action.identifier, speaker, npcs_in_conversation)],
                        }
                    }, updated_player_text)

        # if the player response is not an action command, return a regular player reply type
        if player_spoken_sentence:
            topicInfoID: int = int(input_json.get(comm_consts.KEY_CONTINUECONVERSATION_TOPICINFOFILE,1))
            self.__game.prepare_sentence_for_game(player_spoken_sentence, self.__talk.context, self.__config, topicInfoID, self.__first_line)
            self.__first_line = False
            # Voice Player Input: the voiced line shows the same words as its own subtitle, so Show What You Said doesn't show them too.
            # Its timed subtitle would also take the voiced line's subtitle away early, as they have the same speaker and words
            return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_NPCTALK,
                    comm_consts.KEY_REPLYTYPE_NPCTALK: self.sentence_to_json(player_spoken_sentence, topicInfoID)}
        else:
            return self.__with_player_line({comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_NPCTALK}, updated_player_text)

    @staticmethod
    def __with_player_line(reply: dict[str, Any], player_text: str) -> dict[str, Any]:
        """Adds the player's line as the NPCs got it, for Show What You Said. Not for "." (Answer again, or letting the NPCs go on)"""
        line = player_text.strip()
        if line and line != ".":
            reply[comm_consts.KEY_PLAYER_LINE] = line
        return reply

    def quest_check_list(self) -> dict[str, Any]:
        """The quest tag checks the game should answer. Requested once when a save loads"""
        payload = self.__quest_tags.get_check_list_payload(self.__game)
        quest_tags_log.debug(f"Quest tags: sent {len(payload[comm_consts.KEY_QUESTCHECKS_FUNCTIONS])} checks (version {payload[comm_consts.KEY_QUESTCHECKS_VERSION]})")
        return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_QUESTCHECKLIST, comm_consts.KEY_QUESTCHECKS_LIST: payload}

    def interrupt_conversation(self, input_json: dict[str, Any] | None = None) -> bool:
        """Interrupt hotkey. Called while another request may still be running.
        Also sent when the player picks a Conversation, Nearby or Random Event: the NPCs stop and a wait for the player to speak ends,
        so the game can send the event during the player's turn. And when the player ends the conversation while one is being generated

        Returns:
            bool: True for the interrupt hotkey when there is something to interrupt: the game gets the player's turn right away
                (see player_turn_reply), without waiting for the request still running
        """
        input_json = input_json or {}
        if input_json.get(comm_consts.KEY_EVENT_CANCEL):
            self.__event_cancel_count += 1
        talk = self.__talk # Can be set to None by a request that ends the conversation
        if not talk:
            return False
        if input_json.get(comm_consts.KEY_EVENT_KIND):
            talk.request_interrupt()
            talk.stop_waiting_for_player()
            return False
        if input_json.get(comm_consts.KEY_EVENT_CANCEL):
            talk.request_interrupt()
            return False
        return talk.interrupt_now()

    def player_turn_reply(self) -> dict[str, Any]:
        """The interrupt hotkey's answer to the request the game is still waiting for: it is the player's turn"""
        return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_PLAYERTALK,
                comm_consts.KEY_GAMEMASTERMODE: multi_npc_game_master.is_enabled(self.__config)}

    @property
    def ends_requested(self) -> int:
        """How often the game has ended a conversation so far. A start request takes this when it arrives (see start_conversation)"""
        return self.__ends_requested

    @property
    def player_speaks_first(self) -> bool:
        """A conversation the player starts gives them the first turn: Automatic Greeting is off. The game then lets the player type or
        speak while it is still gathering the details for the start"""
        return not self.__automatic_greeting

    def listen_before_start(self, input_json: dict[str, Any], ends_before: int | None = None) -> dict[str, Any]:
        """The player's turn came before the conversation started. The microphone starts listening now, so nothing the player says is
        missed. The player's input request after the start picks up what they said

        Args:
            ends_before (int | None): ends_requested when the request arrived. A conversation ended since then doesn't listen
        """
        reply = {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_LISTENINGBEFORESTART}
        if ends_before is not None and self.__ends_requested > ends_before:
            return reply
        self.process_stt_setup(input_json)
        if not self.__mic_input or not self.__stt:
            return reply
        names = stt_names.build(
            getattr(self.__config, "stt_names_prompt", PromptDefinitions.STT_NAMES_PROMPT),
            [name for name in input_json.get(comm_consts.KEY_LISTEN_NAMES, []) if name],
            [],
            "",
            input_json.get(comm_consts.KEY_LISTEN_PLAYERNAME, ""),
            first_names=bool(getattr(self.__config, "stt_first_names", False)),
        )
        self.__stt.stop_listening() # A fresh recording: nothing from before this conversation
        self.__stt.start_listening(names.hint, names.names)
        microphone_log.info("Listening before the conversation has started")
        return reply

    def stop_conversation_now(self):
        """The game ended the conversation. Called while another request may still be running: whatever it waits for stops,
        so it is done right away. The conversation itself ends after it, in end_requested_conversation"""
        self.__ends_requested += 1
        self.__event_cancel_count += 1 # A Conversation, Nearby or Random Event being generated is not needed anymore
        self.__answer_again_wait.end()
        talk = self.__talk # Can be set to None by a request that ends the conversation
        if talk:
            talk.stop_now()

    def end_requested_conversation(self, input_json: dict[str, Any] | None = None):
        """Ends the conversation the game ended (see stop_conversation_now) once the requests before have been handled, and saves
        what the NPCs remember of it. Nothing if a conversation the player started meanwhile has already ended it.
        input_json: the game's end request, with the hour and the day the conversation ended"""
        if self.__ends_handled < self.__ends_requested:
            self.end_conversation(input_json or {})

    def show_picture(self) -> dict[str, Any]:
        """Show hotkey or wheel option. Called while another request may still be running: takes a picture of the game right now,
        which goes with the player's next line. Only in a conversation the player is in"""
        talk = self.__talk # Can be set to None by a request that ends the conversation
        taken = False
        if talk and talk.can_be_shown():
            picture = talk.output_manager.take_picture()
            taken = picture is not None and talk.show_picture(picture)
        return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_SHOWRECEIVED, comm_consts.KEY_SHOW_TAKEN: taken}

    @utils.time_it
    def end_conversation(self, input_json: dict[str, Any]) -> dict[str, Any]:
        self.__first_line_timer().stop()
        self.__ends_handled = self.__ends_requested
        self.__answer_again_wait.end()
        if(self.__talk):
            # The hour and the day the conversation ended, for when its memories happened
            end_context = input_json.get(comm_consts.KEY_CONTEXT)
            if isinstance(end_context, dict):
                hour = end_context.get(comm_consts.KEY_CONTEXT_TIME)
                self.__talk.context.set_end_time(int(hour) if isinstance(hour, (int, float)) else None, self.__read_day(end_context))
            self.__talk.end()
        elif self.__stt:
            self.__stt.stop_listening() # Listening since before a start that was ended before it started (listen_before_start)
        self.__conversation_is_over() # Also after a start that failed

        startup_log.info('Conversations not starting when you select an NPC? See here:')
        startup_log.info('https://art-from-the-machine.github.io/Mantella/pages/issues_qna')
        startup_log.info('Waiting for player to select an NPC...')
        return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_ENDCONVERSATION}

    def npc_initiative_check(self, input_json: dict[str, Any]) -> dict[str, Any]:
        """See __npc_initiative_check"""
        self.__first_line_timer().started("NPC Initiative", "the check", GAME_CHECK_READY, request_ready_ms(input_json))
        reply = self.__npc_initiative_check(input_json)
        self.__first_line_timer().answered("Mantella: deciding who approaches", bool(reply.get(comm_consts.KEY_NPCINITIATIVE_CHOSEN_REFID)),
                                         "nobody approaches", is_check=True)
        return reply

    def __npc_initiative_check(self, input_json: dict[str, Any]) -> dict[str, Any]:
        """Decides whether one of the nearby NPCs in the request walks up to the player and starts a conversation.
        Runs alongside the other requests. Starting a conversation cancels it.
        Never replies with an error: any failure means nobody (refid 0)"""
        self.__take_heard_lines(input_json, None) # Only sent while no conversation runs
        chosen_refid = 0
        start_count = self.__conversation_start_count
        is_cancelled = lambda: self.__conversation_start_count != start_count
        try:
            from src.conversation.context import build_bios_and_summaries_text
            from src.conversation.npc_initiative import InitiativeCandidate, choose_initiator
            world_id = self.__get_world_id(input_json)
            player_name = ""
            candidates: list[InitiativeCandidate] = []
            characters: list[Character] = []
            for actor_json in input_json.get(comm_consts.KEY_ACTORS, []):
                if is_cancelled():
                    break
                character = self.load_character(actor_json, world_id)
                if not character:
                    continue
                if character.is_player_character:
                    player_name = character.name
                    continue
                candidates.append(InitiativeCandidate(character.name, int(actor_json[comm_consts.KEY_ACTOR_REFID])))
                characters.append(character)
            # The same text as {bios_and_summaries} in the Skyrim Multi-NPC Prompt. The approach leads to a conversation with the player,
            # so bios are filtered as in one. Memories are always included, so the check can find a reason to approach
            bios_and_summaries = build_bios_and_summaries_text(characters, self.__config, self.__rememberer, world_id, player_name,
                                                               contains_player=True, always_multi_npc=True)
            context_json: dict[str, Any] = input_json.get(comm_consts.KEY_CONTEXT, {})
            location = str(context_json.get(comm_consts.KEY_CONTEXT_LOCATION, "Skyrim"))
            hour = int(context_json.get(comm_consts.KEY_CONTEXT_TIME, 12))
            day = self.__read_day(context_json)
            game_master_log.info(f"NPC Initiative check in {location}: {', '.join(c.name for c in candidates) or 'no candidates'}")
            if not is_cancelled():
                chosen = choose_initiator(self.__config, self.__get_npc_initiative_client(), candidates, player_name, location, hour,
                                          bios_and_summaries, is_cancelled,
                                          bool(input_json.get(comm_consts.KEY_NPCINITIATIVE_SKIPTHRESHOLD, False)), day=day)
                if chosen:
                    chosen_refid = chosen.refid
            if is_cancelled():
                game_master_log.info("NPC Initiative check cancelled: a conversation was started")
                chosen_refid = 0
        except Exception as e:
            game_master_log.error(f"NPC Initiative check failed: {e}")
        return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_NPCINITIATIVE, comm_consts.KEY_NPCINITIATIVE_CHOSEN_REFID: chosen_refid}

    def __get_npc_initiative_client(self) -> "ClientBase | None":
        """The Game Master decision model or LLM, also when Game Master Mode is disabled. Also the Game Master of NPC Events"""
        if not self.__npc_initiative_client:
            try:
                self.__npc_initiative_client = GameStateManager.__create_game_master_settings_client(self.__config, self.__api_file, "NPC Initiative: ")
            except Exception as e:
                game_master_log.error(f"Could not create the NPC Initiative client from the Game Master settings: {e}")
        return self.__npc_initiative_client

    def __ensure_game_master_client(self) -> bool:
        """NPC Events and Shout always run with a Game Master. While Game Master Mode is disabled, the chat manager has no Game Master client,
        so it gets the one NPC Initiative uses. Other conversations still check Game Master Mode before using it

        Returns:
            bool: False if no Game Master client could be created
        """
        if not self.__chat_manager.game_master_client:
            self.__chat_manager.update_game_master_client(self.__get_npc_initiative_client())
        return self.__chat_manager.game_master_client is not None

    def __shout_settings(self, input_json: dict[str, Any]) -> dict[str, Any]:
        """The Shout settings for each request (see ShoutState.apply_settings): from the Conversation page, except Most People Described,
        which the game sends, as it also decides whose details it sends"""
        return {
            "max_people": self.__config.shout_max_people,
            "max_described": input_json.get(comm_consts.KEY_SHOUT_MAXDESCRIBED),
            "newcomers_remember": self.__config.shout_newcomers_remember,
            "max_answering": self.__config.shout_max_answering,
        }

    def __apply_shout(self, input_json: dict[str, Any]) -> bool:
        """Shout: what the game sends with each continue and player input request. Switches Shout on or off,
        and passes on the Shout Mode settings and the people the game sees near the player

        Returns:
            bool: False if the player switched Shout on but it can't be used, as no Game Master client could be created
        """
        if not self.__talk or comm_consts.KEY_SHOUT_ENABLED not in input_json:
            return True
        context = self.__talk.context
        settings = self.__shout_settings(input_json)
        is_switched_on = False
        if bool(input_json[comm_consts.KEY_SHOUT_ENABLED]):
            if not context.shout:
                if not self.__ensure_game_master_client():
                    game_master_log.error("Shout needs the Game Master model. Set up the Game Master LLM Service and Game Master Model.")
                    return False
                self.__talk.start_shout(settings)
                is_switched_on = True
        elif context.shout:
            self.__talk.stop_shout()
        shout_state = context.shout
        if not shout_state:
            return True
        shout_state.apply_settings(settings)
        # Their bios and memories go into the Game Master's prompt. The game sends each person once, when they first come near
        loaded_names: list[str] = []
        for actor_json in input_json.get(comm_consts.KEY_SHOUT_NEARBY_ACTORS, []):
            character = self.load_character(actor_json, context.world_id)
            if character:
                shout_state.characters[int(actor_json[comm_consts.KEY_ACTOR_REFID])] = character
                loaded_names.append(character.name)
        if loaded_names:
            game_master_log.info(f"Shout: new nearby: {', '.join(loaded_names)} (bios and memories sent)")
        # The game starts both lists with a 0 and an empty name, so they are never empty and "nobody nearby" still arrives.
        # No list while the game is still looking, right after Shout was switched on: the last one is kept
        if comm_consts.KEY_SHOUT_NEARBY_REFIDS in input_json:
            shout_state.update_nearby(self.__label_nearby(input_json[comm_consts.KEY_SHOUT_NEARBY_REFIDS], input_json.get(comm_consts.KEY_SHOUT_NEARBY_NAMES, [])))
            shout_state.update_busy(input_json.get(comm_consts.KEY_SHOUT_BUSY_NAMES, []), input_json.get(comm_consts.KEY_SHOUT_BUSY_REASONS, []))
            shout_state.update_cant_join(input_json.get(comm_consts.KEY_SHOUT_CANTJOIN_NAMES, []), input_json.get(comm_consts.KEY_SHOUT_CANTJOIN_REASONS, []))
        elif is_switched_on:
            shout_state.is_nearby_known = False
        failed_refids = input_json.get(comm_consts.KEY_SHOUT_ADDFAILED_REFIDS, [])
        failed_reasons = input_json.get(comm_consts.KEY_SHOUT_ADDFAILED_REASONS, [])
        for index, refid in enumerate(failed_refids):
            shout_state.apply_add_failed(int(refid), str(failed_reasons[index]) if index < len(failed_reasons) else "")
        return True

    @staticmethod
    def __label_nearby(refids: list[Any], names: list[Any], known_names: dict[int, str] | None = None) -> "list[EventPerson]":
        """The people nearby the game sent, nearest first, each with a unique label: people with the same name get 'Name (2)', 'Name (3)', ...
        A refid of 0 matches nobody and is left out

        Args:
            known_names (dict[int, str] | None): by refid, the names of the people loaded from their full actor settings, used instead of the
                game's name so they match their bios
        """
        from src.conversation.bystanders import EventPerson
        from src.conversation.npc_initiative import InitiativeCandidate, label_candidates
        known_names = known_names or {}
        candidates = [InitiativeCandidate(known_names.get(int(refid), str(name)), int(refid)) for refid, name in zip(refids, names) if int(refid) != 0]
        return [EventPerson(label, c.refid, utils.mask_load_order(utils.convert_to_skyrim_hex_format(str(c.refid))))
                for label, c in label_candidates(candidates).items()]

    def npc_event_check(self, input_json: dict[str, Any]) -> dict[str, Any]:
        """See __npc_event_check"""
        self.__first_line_timer().started("NPC Event", "the check", GAME_CHECK_READY, request_ready_ms(input_json))
        reply = self.__npc_event_check(input_json)
        self.__first_line_timer().answered("Mantella: writing the scene", bool(reply.get(comm_consts.KEY_NPCEVENT_ID)), "no scene", is_check=True)
        return reply

    def __npc_event_check(self, input_json: dict[str, Any]) -> dict[str, Any]:
        """Asks the event generator to invent a scene between some of the NPCs near the player.
        The request names everyone nearby (NPC Event Hearing Distance, at most Most People Listed), nearest first. Only the nearest
        (Most People Described) are also sent in full, so only they get their bios and memories in the generator's prompt.
        The game then starts a conversation with the participants and the event's id, and they act the scene out.
        Runs alongside the other requests. Starting a conversation cancels it.
        Never replies with an error: any failure means no event (id 0)"""
        self.__take_heard_lines(input_json, None) # Only sent while no conversation runs
        no_event = {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_NPCEVENT, comm_consts.KEY_NPCEVENT_ID: 0, comm_consts.KEY_NPCEVENT_PARTICIPANT_REFIDS: []}
        start_count = self.__conversation_start_count
        is_cancelled = lambda: self.__conversation_start_count != start_count
        try:
            from src.conversation.context import build_bios_and_summaries_text
            from src.conversation.npc_event import EventPerson, NpcEvent, generate_event
            if not (self.__chat_manager.game_master_client or self.__get_npc_initiative_client()):
                # The scene runs in Shout, which needs a Game Master, so it could not start. No event is generated for nothing
                game_master_log.error("NPC Events need the Game Master model. Set up the Game Master LLM Service and Game Master Model.")
                return no_event
            world_id = self.__get_world_id(input_json)
            player: EventPerson | None = None
            described: dict[int, Character] = {} # The nearest people, sent in full. By refid
            for actor_json in input_json.get(comm_consts.KEY_ACTORS, []):
                if is_cancelled():
                    break
                character = self.load_character(actor_json, world_id)
                if not character:
                    continue
                refid = int(actor_json[comm_consts.KEY_ACTOR_REFID])
                if character.is_player_character:
                    player = EventPerson(character.name, refid, character.ref_id)
                    continue
                described[refid] = character
            people = self.__label_nearby(input_json.get(comm_consts.KEY_NPCEVENT_NEARBY_REFIDS, []), input_json.get(comm_consts.KEY_NPCEVENT_NEARBY_NAMES, []),
                                         {refid: character.name for refid, character in described.items()})
            # The same text as {bios_and_summaries} in the Skyrim Multi-NPC Prompt. The player is not part of the scene, so bios are filtered as without them
            bios_and_summaries = build_bios_and_summaries_text(list(described.values()), self.__config, self.__rememberer, world_id, player.name if player else None,
                                                               contains_player=False, always_multi_npc=True)
            context_json: dict[str, Any] = input_json.get(comm_consts.KEY_CONTEXT, {})
            location = str(context_json.get(comm_consts.KEY_CONTEXT_LOCATION, "Skyrim"))
            hour = int(context_json.get(comm_consts.KEY_CONTEXT_TIME, 12))
            weather = self.__game.get_weather_description(context_json[comm_consts.KEY_CONTEXT_WEATHER]) if comm_consts.KEY_CONTEXT_WEATHER in context_json else ""
            game_master_log.info(f"NPC Event check in {location}: {', '.join(p.name for p in people) or 'no candidates'}. "
                            f"With bios and memories: {', '.join(c.name for c in described.values()) or 'nobody'}")
            result = None
            hint = str(input_json.get(comm_consts.KEY_EVENT_HINT, "")).strip()
            if hint:
                game_master_log.info(f"NPC Event hint: {hint}")
            if not is_cancelled():
                result = generate_event(self.__config, self.__get_npc_event_client(), people, player.name if player else "", location, hour,
                                        weather, bios_and_summaries, is_cancelled, hint, day=self.__read_day(context_json))
            if is_cancelled():
                game_master_log.info("NPC Event check cancelled: a conversation was started")
                return no_event
            if not result:
                return no_event
            participants, text = result
            self.__npc_event_count += 1
            self.__pending_npc_event = NpcEvent(id=self.__npc_event_count, text=text, player=player)
            return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_NPCEVENT, comm_consts.KEY_NPCEVENT_ID: self.__npc_event_count,
                    comm_consts.KEY_NPCEVENT_PARTICIPANT_REFIDS: [person.refid for person in participants], comm_consts.KEY_EVENT_TEXT: text}
        except Exception as e:
            game_master_log.error(f"NPC Event check failed: {e}")
            return no_event

    def __get_npc_event_client(self) -> "AIClient | None":
        """The event generator, from its own model settings.
        Like one-on-one conversations, picks one of the model's enabled profiles for each request"""
        config = self.__config
        profile = None
        if config.apply_profile_npc_event:
            try:
                from src.model_profile_manager import ModelProfileManager
                profile = ModelProfileManager().select_profile(config.npc_event_llm_api, config.npc_event_llm, random_enabled=True)
            except Exception as e:
                game_master_log.error(f"Error applying profile for NPC Event Generator: {e}")
        slot = profile.slot if profile else 0
        if slot not in self.__npc_event_clients:
            try:
                from src.llm.client_base import ClientBase
                from src.llm.key_file_resolver import key_file_resolver
                params = profile.parameters.copy() if profile else config.npc_event_llm_params
                models_and_profiles_log.debug(f"NPC Events: NPC Event Generator Parameters ({f'profile {slot}' if profile else 'manual'}): {params}")
                self.__npc_event_clients[slot] = ClientBase(
                    config.npc_event_llm_api,
                    config.npc_event_llm,
                    params,
                    config.npc_event_custom_token_count,
                    key_file_resolver.get_key_files_for_service(config.npc_event_llm_api, self.__api_file),
                    response_timeout=config.llm_response_timeout,
                    player2_feature=player2.NPC_EVENTS,
                )
            except Exception as e:
                game_master_log.error(f"Could not create the NPC Event generator client: {e}")
        return self.__npc_event_clients.get(slot)

    def __get_world_id(self, input_json: dict[str, Any]) -> str:
        world_id = "default"
        if input_json.__contains__(comm_consts.KEY_STARTCONVERSATION_WORLDID):
            world_id = input_json[comm_consts.KEY_STARTCONVERSATION_WORLDID]
            world_id = self.WORLD_ID_CLEANSE_REGEX.sub("", world_id)
        return world_id

    @staticmethod
    def create_summary_client(config: ConfigLoader, api_file: str, log_prefix: str = "") -> "ClientBase | None":
        """Build a summary LLM client from config, or None to reuse the main LLM client."""
        from src.llm.client_base import ClientBase
        from src.llm.key_file_resolver import key_file_resolver

        if (config.summary_llm_api != config.llm_api or
            config.summary_llm != config.llm or
            config.summary_llm_params != config.llm_params or
            config.summary_custom_token_count != config.custom_token_count):
            summary_secret_key_files = key_file_resolver.get_key_files_for_service(config.summary_llm_api, api_file)

            summary_llm_params = config.summary_llm_params
            if config.apply_profile_summaries:
                try:
                    from src.model_profile_manager import ModelProfileManager
                    profile_manager = ModelProfileManager()
                    summary_llm_params = profile_manager.apply_profile_to_params(
                        service=config.summary_llm_api,
                        model=config.summary_llm,
                        fallback_params=config.summary_llm_params
                    )

                    has_profile = profile_manager.has_profile(config.summary_llm_api, config.summary_llm)
                    if has_profile:
                        models_and_profiles_log.info(f"{log_prefix}Applied profile for summaries: {config.summary_llm_api}/{config.summary_llm}")
                        models_and_profiles_log.debug(f"{log_prefix}Summary Profile Parameters: {summary_llm_params}")
                    else:
                        models_and_profiles_log.info(f"{log_prefix}No profile found for summaries {config.summary_llm_api}/{config.summary_llm}, using manual parameters: {summary_llm_params}")

                except Exception as e:
                    models_and_profiles_log.error(f"Error applying profile for summaries: {e}")
                    summary_llm_params = config.summary_llm_params
            else:
                models_and_profiles_log.debug(f"{log_prefix}Summary Parameters (manual): {summary_llm_params}")

            return ClientBase(
                config.summary_llm_api,
                config.summary_llm,
                summary_llm_params,
                config.summary_custom_token_count,
                summary_secret_key_files,
                response_timeout=config.llm_response_timeout,
                player2_feature=player2.SUMMARIES,
            )

        if config.apply_profile_summaries:
            summary_secret_key_files = key_file_resolver.get_key_files_for_service(config.llm_api, api_file)

            summary_llm_params = config.llm_params
            try:
                from src.model_profile_manager import ModelProfileManager
                profile_manager = ModelProfileManager()
                summary_llm_params = profile_manager.apply_profile_to_params(
                    service=config.llm_api,
                    model=config.llm,
                    fallback_params=config.llm_params
                )

                has_profile = profile_manager.has_profile(config.llm_api, config.llm)
                if has_profile:
                    models_and_profiles_log.info(f"{log_prefix}Applied profile for summaries (same model as main): {config.llm_api}/{config.llm}")
                    models_and_profiles_log.debug(f"{log_prefix}Summary Profile Parameters (same model): {summary_llm_params}")
                else:
                    models_and_profiles_log.info(f"{log_prefix}No profile found for summaries {config.llm_api}/{config.llm}, using manual parameters: {summary_llm_params}")

            except Exception as e:
                models_and_profiles_log.error(f"Error applying profile for summaries: {e}")
                summary_llm_params = config.llm_params

            return ClientBase(
                config.llm_api,
                config.llm,
                summary_llm_params,
                config.custom_token_count,
                summary_secret_key_files,
                response_timeout=config.llm_response_timeout,
                player2_feature=player2.SUMMARIES,
            )

        return None

    @staticmethod
    def create_thoughts_client(config: ConfigLoader, api_file: str, summary_client: "ClientBase | None", log_prefix: str = "") -> "ClientBase | None":
        """Client for private thoughts: the summary client unless a dedicated model is configured."""
        if config.thoughts_use_summary_model or not config.thoughts_llm:
            return summary_client
        return GameStateManager.__create_memory_task_client(
            "private thoughts", config.thoughts_llm_api, config.thoughts_llm, config.thoughts_llm_params,
            config.thoughts_custom_token_count, config.apply_profile_thoughts, config, api_file, log_prefix, player2.THOUGHTS)

    @staticmethod
    def create_reflection_client(config: ConfigLoader, api_file: str, summary_client: "ClientBase | None", log_prefix: str = "") -> "ClientBase | None":
        """Client for personal reflections: the summary client unless a dedicated model is configured."""
        if config.reflection_use_summary_model or not config.reflection_llm:
            return summary_client
        return GameStateManager.__create_memory_task_client(
            "personal reflections", config.reflection_llm_api, config.reflection_llm, config.reflection_llm_params,
            config.reflection_custom_token_count, config.apply_profile_reflection, config, api_file, log_prefix, player2.REFLECTIONS)

    @staticmethod
    def create_game_master_client(config: ConfigLoader, api_file: str, log_prefix: str = "") -> "ClientBase | None":
        """Client that decides who speaks next in multi-NPC Game Master Mode. None while the mode is disabled."""
        if not config.multi_npc_game_master_mode:
            return None
        try:
            return GameStateManager.__create_game_master_settings_client(config, api_file, log_prefix)
        except Exception as e:
            game_master_log.error(f"{log_prefix}Could not create the Game Master LLM client. Multi-NPC conversations will run without the Game Master: {e}")
            return None

    @staticmethod
    def __create_game_master_settings_client(config: ConfigLoader, api_file: str, log_prefix: str) -> "ClientBase":
        """Client from the Game Master settings: the decision model or the Game Master LLM. Also used by NPC Initiative."""
        if config.game_master_use_decision_model:
            from src.llm.client_base import ClientBase
            from src.llm.key_file_resolver import key_file_resolver
            service = config.game_master_decision_service
            game_master_log.info(f"{log_prefix}Game Master: using decision model {config.game_master_decision_model} on {service}")
            # Loads the context sizes of the decision models, used as the client's token limit
            ClientBase.get_decision_model_list(service, api_file)
            # Decision models are called through the service's Decisions API, so no LLM parameters or profiles apply
            return ClientBase(
                service,
                config.game_master_decision_model,
                None,
                config.game_master_custom_token_count,
                key_file_resolver.get_key_files_for_service(service, api_file),
                response_timeout=config.llm_response_timeout,
                player2_feature=player2.GAME_MASTER,
            )
        return GameStateManager.__create_memory_task_client(
            "Game Master", config.game_master_llm_api, config.game_master_llm, config.game_master_llm_params,
            config.game_master_custom_token_count, config.apply_profile_game_master, config, api_file, log_prefix, player2.GAME_MASTER)

    @staticmethod
    def create_proofread_client(config: ConfigLoader, api_file: str, log_prefix: str = "") -> "ClientBase | None":
        """Client for Proofread What You Said. None while it is off. It keeps its connection between lines, and gives up after Give Up
        After, or the LLM Response Timeout when that is shorter. A failed request isn't sent again: the player's words are used instead"""
        if not config.proofread or not config.proofread_llm:
            return None
        try:
            return GameStateManager.__create_memory_task_client(
                "Proofreading", config.proofread_llm_api, config.proofread_llm, config.proofread_llm_params,
                config.proofread_custom_token_count, config.apply_profile_proofread, config, api_file, log_prefix, player2.PROOFREAD,
                response_timeout=min(config.llm_response_timeout, config.proofread_timeout), keep_connection=True, fail_fast=True)
        except Exception as e:
            models_and_profiles_log.error(f"{log_prefix}Could not create the Proofreading LLM client. Your words are sent as you said them: {e}")
            return None

    @staticmethod
    def __create_memory_task_client(task_name: str, llm_api: str, llm: str, llm_params: dict[str, Any] | None,
                                    custom_token_count: int, apply_profile: bool, config: ConfigLoader,
                                    api_file: str, log_prefix: str, player2_feature: str,
                                    response_timeout: float | None = None, keep_connection: bool = False,
                                    fail_fast: bool = False, picks_enabled_profile: bool = False) -> "ClientBase":
        """
        Args:
            response_timeout (float | None): seconds to wait for the LLM. None: the LLM Response Timeout
            keep_connection (bool): the client keeps its connection between requests (ClientBase, keep_connection)
            fail_fast (bool): a failed request isn't sent again (ClientBase, fail_fast)
            picks_enabled_profile (bool): one of the model's enabled profiles, by their weights, as in conversations. False: always Profile 1
        """
        from src.llm.client_base import ClientBase
        from src.llm.key_file_resolver import key_file_resolver

        params = llm_params
        if apply_profile:
            try:
                from src.model_profile_manager import ModelProfileManager
                profile_manager = ModelProfileManager()
                params = profile_manager.apply_profile_to_params(service=llm_api, model=llm, fallback_params=llm_params, random_enabled=picks_enabled_profile)
                if profile_manager.has_profile(llm_api, llm):
                    models_and_profiles_log.info(f"{log_prefix}Applied profile for {task_name}: {llm_api}/{llm}")
                    models_and_profiles_log.debug(f"{log_prefix}{task_name} Profile Parameters: {params}")
                else:
                    models_and_profiles_log.info(f"{log_prefix}No profile found for {task_name} {llm_api}/{llm}, using manual parameters: {params}")
            except Exception as e:
                models_and_profiles_log.error(f"Error applying profile for {task_name}: {e}")
                params = llm_params
        else:
            models_and_profiles_log.debug(f"{log_prefix}{task_name} Parameters (manual): {params}")

        return ClientBase(
            llm_api,
            llm,
            params,
            custom_token_count,
            key_file_resolver.get_key_files_for_service(llm_api, api_file),
            response_timeout=config.llm_response_timeout if response_timeout is None else response_timeout,
            player2_feature=player2_feature,
            keep_connection=keep_connection,
            fail_fast=fail_fast,
        )

    def refresh_summary_client_from_ui_config(self) -> None:
        """Apply the latest UI settings needed for memory saves without clearing other pending config changes."""
        self.__config.sync_summary_llm_settings_from_definitions()
        self.__config.sync_bio_section_filter_settings_from_definitions()
        self.__config.sync_save_summary_now_toggles_from_definitions()
        self.__config.sync_prompt_values_from_definitions()
        summary_client = GameStateManager.create_summary_client(self.__config, self.__api_file)
        thoughts_client = GameStateManager.create_thoughts_client(self.__config, self.__api_file, summary_client)
        reflection_client = GameStateManager.create_reflection_client(self.__config, self.__api_file, summary_client)
        memories_log.debug(
            f"Refreshing summary client for manual save: "
            f"{self.__config.summary_llm_api}/{self.__config.summary_llm}"
        )

        if isinstance(self.__rememberer, Summaries):
            self.__rememberer.update_summary_client(summary_client, self.__client, thoughts_client, reflection_client)
        if self.__talk:
            self.__talk.update_summary_client(summary_client, self.__client, thoughts_client, reflection_client)

    @utils.time_it
    def save_summary_only(self) -> bool:
        """Trigger summary/log saving without ending the active conversation.

        Returns:
            bool: True if a conversation existed and the save was triggered, False otherwise.
        """
        if not self.__talk:
            return False
        # UI model changes update definitions immediately but do not hot-swap clients until
        # the next game request. Refresh the summary client here so Save Summary Now respects
        # the currently selected summary model without affecting other pending config changes.
        try:
            self.refresh_summary_client_from_ui_config()
        except Exception as e:
            memories_log.error(f"Failed to refresh summary client before manual save: {e}", exc_info=True)
        self.__talk.save_summary_only()
        return True

    @utils.time_it
    def save_inner_thoughts_only(self) -> bool:
        """Trigger private-thought saving without ending the active conversation.

        Returns:
            bool: True if a conversation existed and the save was triggered, False otherwise.
        """
        if not self.__talk:
            return False
        try:
            self.refresh_summary_client_from_ui_config()
        except Exception as e:
            memories_log.error(f"Failed to refresh summary client before manual inner-thoughts save: {e}", exc_info=True)
        self.__talk.save_inner_thoughts_only()
        return True

    @utils.time_it
    def save_personal_reflection_only(self) -> bool:
        """Trigger personal-reflection saving without ending the active conversation.

        Returns:
            bool: True if a conversation existed and the save was triggered, False otherwise.
        """
        if not self.__talk:
            return False
        try:
            self.refresh_summary_client_from_ui_config()
        except Exception as e:
            memories_log.error(f"Failed to refresh summary client before manual personal-reflection save: {e}", exc_info=True)
        self.__talk.save_personal_reflection_only()
        return True

    def get_conversation_as_json(self) -> str | None:
        """Get the current conversation as lossless JSON for the live editor. Returns None if no active conversation."""
        if not self.__talk:
            return None
        return self.__talk.get_conversation_as_json()

    def apply_conversation_from_json(self, json_str: str) -> bool:
        """Apply edited JSON back to the live conversation. Returns True on success."""
        if not self.__talk:
            return False
        return self.__talk.apply_conversation_from_json(json_str)

    def undo_last_conversation_round(self) -> bool | None:
        """Undo the last player talk round in the live conversation.

        Returns None if there is no active conversation, True if a round was removed,
        False if there was no real player turn to undo.
        """
        if not self.__talk:
            return None
        return self.__talk.undo_last_round()

    def undo_last_npc_reply(self) -> bool | None:
        """Undo the last NPC reply, keeping the last player message.

        Returns None if there is no active conversation, True if a reply was removed,
        False if there was nothing after the last player turn to remove.
        """
        if not self.__talk:
            return None
        return self.__talk.undo_last_npc_reply()

    def answer_again(self) -> str | None:
        """Answer again in the conversation editor: the last NPC reply is removed and the NPCs answer again.

        Returns None if there is no active conversation, otherwise what happens (see Conversation.answer_again).
        """
        if not self.__talk:
            return None
        result = self.__talk.answer_again()
        if result in (Conversation.ANSWER_AFTER_DOT, Conversation.ANSWER_AFTER_PUSH_TO_TALK) and self.__answer_again_wait.answer():
            # The player types or uses push to talk, and the game waits for this (see wait_for_answer_again): it sends "." right away
            return Conversation.ANSWERING_AGAIN
        return result

    def wait_for_answer_again(self):
        """The game waits for Answer again, as the player's turn begins. Called in the server's event loop

        Returns:
            asyncio.Future: True once Answer again is clicked, False if the wait ends without it
        """
        return self.__answer_again_wait.wait()

    def end_answer_again_wait(self):
        """The game sent something else, or the conversation ended: the game's wait for Answer again is over"""
        self.__answer_again_wait.end()

    def undo_last_user_message(self) -> bool | None:
        """Remove the last message if it is a real player UserMessage.

        Returns None if there is no active conversation, True if the last user
        message was removed, False if the last message is not a player turn.
        """
        if not self.__talk:
            return None
        return self.__talk.undo_last_user_message()
    
    def process_stt_setup(self, input_json: dict[str, Any]):
        '''Process the STT setup (mic / text / push-to-talk) based on the settings passed in the input JSON'''
        if input_json[comm_consts.KEY_INPUTTYPE] in (comm_consts.KEY_INPUTTYPE_MIC, comm_consts.KEY_INPUTTYPE_PTT):
            self.__mic_input = True
            # only init Transcriber if mic input is enabled
            if not self.__stt:
                self.__stt = Transcriber(self.__config, self.__stt_api_file, self.__api_file)
            self.__mic_ptt = input_json[comm_consts.KEY_INPUTTYPE] == comm_consts.KEY_INPUTTYPE_PTT # Switching back turns push-to-talk off
        else:
            self.__mic_input = False
            self.__mic_ptt = False
            if self.__stt:
                self.__stt.stop_listening()
                self.__stt = None

    ####### JSON constructions #########

    @utils.time_it
    def character_to_json(self, character_to_jsonfy: Character) -> dict[str, Any]:
        return {
            comm_consts.KEY_ACTOR_BASEID: character_to_jsonfy.base_id,
            comm_consts.KEY_ACTOR_NAME: character_to_jsonfy.name,
        }
    
    @utils.time_it
    def sentence_to_json(self, sentence_to_prepare: Sentence, topicID: int) -> dict[str, Any]:
        return {
            comm_consts.KEY_ACTOR_SPEAKER: sentence_to_prepare.speaker.name,
            comm_consts.KEY_ACTOR_LINETOSPEAK: self.__abbreviate_text(sentence_to_prepare.text.strip()),
            comm_consts.KEY_ACTOR_ISNARRATION: sentence_to_prepare.is_narration,
            comm_consts.KEY_ACTOR_VOICEFILE: sentence_to_prepare.voice_file,
            comm_consts.KEY_ACTOR_DURATION: sentence_to_prepare.voice_line_duration,
            comm_consts.KEY_ACTOR_ACTIONS: sentence_to_prepare.actions,
            comm_consts.KEY_CONTINUECONVERSATION_TOPICINFOFILE: topicID
        }
    
    def __abbreviate_text(self, text_to_abbreviate: str) -> str:
        return self.__game.modify_sentence_text_for_game(text_to_abbreviate)

    ##### utils #######

    def __get_quest_tag_announcements(self, input_json: dict[str, Any]) -> list[str]:
        """Records quest tag changes found when the player speaks, and returns the announced ones, for the in-game events.
        __update_context adds them last, so the Max Count Events limit never cuts them, and they go through the Ignored In-Game Events filter"""
        if not self.__talk or comm_consts.KEY_CONTEXT not in input_json:
            return []
        context_json: dict[str, Any] = input_json[comm_consts.KEY_CONTEXT]
        _, announced = self.__quest_tags.apply_report(self.__game, self.__talk.context.world_id, context_json, QuestTagTracker.MOMENT_PLAYER_INPUT)
        player = self.__talk.context.npcs_in_conversation.get_player_character()
        return self.__quest_tags.get_announcements(self.__game, announced, player.name if player else None)

    def __without_player_events(self, ingame_events: list[str]) -> list[str]:
        """Director Mode: the player is not part of the scene, so the game's events about them are left out:
        those naming the player's character, or "the player" (the game's wording when the MCM doesn't use the player's name)"""
        context = self.__talk.context
        player = context.npcs_in_conversation.get_player_character()
        player_name = player.name if player else (context.npc_event.player.name if context.npc_event and context.npc_event.player else "") # Watching an NPC Event
        patterns = [r"\bthe player\b"] + ([rf"\b{re.escape(player_name)}\b"] if player_name.strip() else [])
        kept = []
        for event in ingame_events:
            if any(re.search(pattern, str(event), re.IGNORECASE) for pattern in patterns):
                ingame_events_log.debug(f"Director Mode: left out an event about the player: {event}")
            else:
                kept.append(event)
        return kept

    @utils.time_it
    def __update_context(self,  json: dict[str, Any], quest_events: list[str] | None = None):
        """Updates the conversation with what the game sent

        Args:
            quest_events (list[str] | None): quest tag announcements, added after the game's events. Kept in Director Mode too
        """
        if self.__talk:
            if json.__contains__(comm_consts.KEY_ACTORS):
                people = game_messages.read_people(json)
                self.__with_world_features(lambda feature: feature.joined_conversation(people)) # Before anybody's memories are read
                actors_in_json: list[Character] = []
                loaded_from: list[tuple[dict[str, Any], Character]] = []
                for actorJson in json[comm_consts.KEY_ACTORS]:
                    if comm_consts.KEY_ACTOR_BASEID in actorJson:
                        actor: Character | None = self.load_character(actorJson, self.__talk.context.world_id)
                        if actor:
                            actors_in_json.append(actor)
                            loaded_from.append((actorJson, actor))
                self.__talk.add_or_update_character(actors_in_json)
                self.__tell_conversation_who_wants_to_talk(people, game_messages.read_place_here(json))
                self.__get_voices_ready(actors_in_json)
                self.__save_bios_for_new_npcs(loaded_from)
            
            location = None
            time = None
            ingame_events = None
            weather = ""
            custom_context_values: dict[str, Any] = {}
            day: int | None = None
            if json.__contains__(comm_consts.KEY_CONTEXT):
                if comm_consts.KEY_CONTEXT_NPCS_NEARBY in json[comm_consts.KEY_CONTEXT]:
                    # Who Advanced Actions can name besides the people in the conversation (AddToConversation, Attack...)
                    self.__talk.context.npcs_in_conversation.set_nearby_npcs(json[comm_consts.KEY_CONTEXT][comm_consts.KEY_CONTEXT_NPCS_NEARBY])
                if json[comm_consts.KEY_CONTEXT].__contains__(comm_consts.KEY_CONTEXT_LOCATION):
                    location: str = json[comm_consts.KEY_CONTEXT].get(comm_consts.KEY_CONTEXT_LOCATION, None)
                
                if json[comm_consts.KEY_CONTEXT].__contains__(comm_consts.KEY_CONTEXT_TIME):
                    time: int = json[comm_consts.KEY_CONTEXT][comm_consts.KEY_CONTEXT_TIME]
                day = self.__read_day(json[comm_consts.KEY_CONTEXT])

                if json[comm_consts.KEY_CONTEXT].__contains__(comm_consts.KEY_CONTEXT_INGAMEEVENTS):
                    ingame_events: list[str] = json[comm_consts.KEY_CONTEXT][comm_consts.KEY_CONTEXT_INGAMEEVENTS]
                
                if json[comm_consts.KEY_CONTEXT].__contains__(comm_consts.KEY_CONTEXT_WEATHER):
                    weather = self.__game.get_weather_description(json[comm_consts.KEY_CONTEXT][comm_consts.KEY_CONTEXT_WEATHER])

                if json[comm_consts.KEY_CONTEXT].__contains__(comm_consts.KEY_CONTEXT_CUSTOMVALUES):
                    custom_context_values = json[comm_consts.KEY_CONTEXT][comm_consts.KEY_CONTEXT_CUSTOMVALUES]
            if ingame_events and self.__talk.hides_player():
                ingame_events = self.__without_player_events(ingame_events)
            if quest_events:
                ingame_events = list(ingame_events or []) + quest_events
            if location:
                self.__game.places.current = location
            self.__talk.update_context(location, time, ingame_events, weather, custom_context_values, day)

    @staticmethod
    def __read_day(context_json: dict[str, Any]) -> int | None:
        """The whole days passed in the game, as the game sends them with the hour. None when it sends none (Fallout 4, older game scripts)"""
        day = context_json.get(comm_consts.KEY_CONTEXT_DAY)
        return int(day) if isinstance(day, (int, float)) and not isinstance(day, bool) else None

    @utils.time_it # Timings log at Full: part of loading who joined, before the reply that lets them speak
    def __get_voices_ready(self, actors: list[Character]) -> None:
        """NPCs who joined the conversation: their clips are asked for now, once per conversation, so their first line can be in their own voice"""
        talk = self.__talk
        if talk is None:
            return
        if self.__voices_readied[0] is not talk:
            self.__voices_readied = (talk, set())
        readied = self.__voices_readied[1]
        # The player too when Voice Player Input gave them a voice, or their first line is said in a stand-in while their clips come
        joined = [a for a in actors if (not a.is_player_character or a.tts_voice_model) and a.ref_id + a.name not in readied]
        if not joined:
            return
        readied.update(a.ref_id + a.name for a in joined)
        try:
            talk.output_manager.get_voices_ready(joined, one_on_one=not talk.context.npcs_in_conversation.contains_multiple_npcs())
        except Exception as e: # their first line still gets their voice ready, as before
            log.warning(f"Could not get the voices of {', '.join(a.name for a in joined)} ready: {e}")

    @utils.time_it # Timings log at Full: part of loading who joined, before the reply that lets them speak
    def __save_bios_for_new_npcs(self, loaded_from: list[tuple[dict[str, Any], Character]]):
        """The first time the player talks to a one-of-a-kind NPC with no bio, save the short bio they got to the Bio Editor's file,
        so they show up there. Skyrim only. Also an NPC a mod or quest gave a name of their own ("Njordunn the Fox, Whiterun Guard"), saved
        without their shared base ID. Skips NPCs shared by many (Bandit), and everyone when the game doesn't say who is one of a kind (an older add-on)"""
        if not isinstance(self.__game, Skyrim) or not self.__talk or not self.__talk.context.npcs_in_conversation.get_player_character():
            return
        try:
            if not self.__config.definitions.get_bool_value(new_npc_bios.SETTING):
                return
            path = new_npc_bios.bio_editor_file(self.__config.definitions.get_string_value("bio_override_csv_path"),
                                                os.path.join(self.__config.save_folder, "data", "Skyrim", "character_overrides"))
        except Exception as e:
            characters_log.warning(f"Could not find the Bio Editor's file to save bios for NPCs who have none: {e}")
            return
        for actor_json, actor in loaded_from:
            if actor.is_player_character or not actor.is_generic_npc or comm_consts.KEY_ACTOR_ISUNIQUE not in actor_json:
                continue
            name = str(actor_json[comm_consts.KEY_ACTOR_NAME])
            if not name.strip(): # no name to save them under, or to find them by
                continue
            key = (name.lower(), actor.base_id)
            if key in self.__bios_saved_for_new_npcs: # tried once this session, saved or not
                continue
            self.__bios_saved_for_new_npcs.add(key)
            is_unique = bool(actor_json.get(comm_consts.KEY_ACTOR_ISUNIQUE, False))
            raw_base_id = utils.convert_to_skyrim_hex_format(str(actor_json[comm_consts.KEY_ACTOR_BASEID]))
            # A base ID made while the game runs is different each time, so a row with it wouldn't find them again
            keeps_base_id = is_unique and not raw_base_id.startswith("FF")
            renamed = not keeps_base_id and bool(actor_json.get(comm_consts.KEY_ACTOR_HASOWNNAME, False))
            # A renamed person the game made while it runs (a spawned bandit) is gone once they die, and the next one gets a new name
            # (Real Names - Extended), so a row for them would never be used again. Townsfolk keep their name and their reference
            raw_ref_id = utils.convert_to_skyrim_hex_format(str(actor_json[comm_consts.KEY_ACTOR_REFID]))
            own_name = renamed and not raw_ref_id.startswith("FF")
            if not keeps_base_id and not own_name:
                reason = "is one of many alike, like Bandit or Whiterun Guard" if not is_unique and not renamed else "was made while the game runs"
                characters_log.info(f"{name} {reason}, so no bio was saved for them")
                continue
            try:
                if self.__game.save_bio_for_new_npc(name, actor.base_id, actor.ref_id, actor.race, actor.gender,
                                                    str(actor_json[comm_consts.KEY_ACTOR_VOICETYPE]), path, own_name=own_name,
                                                    crowd_name=str(actor_json.get(comm_consts.KEY_ACTOR_CROWDNAME, "") or "").strip()):
                    characters_log.info(f"{name} had no bio, so their short bio was saved to {path}. Edit it in the Bio Editor")
            except Exception as e:
                characters_log.warning(f"Could not save a bio for {name} to {path}, so the file was left as it was: {e}")

    @utils.time_it
    def load_character(self, json: dict[str, Any], world_id: str | None = None) -> Character | None:
        """Loads a character from the game's actor JSON. *world_id* is the playthrough, for its quest tag outcomes. None for an empty one"""
        if not json.get(comm_consts.KEY_ACTOR_REFID) and not json.get(comm_consts.KEY_ACTOR_NAME):
            # The game sent nobody in this place (no reference, no name), as once when a save made while a conversation started was loaded
            log.warning("The game sent an empty person, who is left out")
            return None
        try:
            base_id: str = utils.convert_to_skyrim_hex_format(str(json[comm_consts.KEY_ACTOR_BASEID]))
            ref_id: str = utils.convert_to_skyrim_hex_format(str(json[comm_consts.KEY_ACTOR_REFID]))

            # ignore plugin ID at the start of the ref ID as this can vary by load order
            ref_id = utils.mask_load_order(ref_id)
            base_id = utils.mask_load_order(base_id)

            character_name: str = str(json[comm_consts.KEY_ACTOR_NAME])
            gender: int = int(json[comm_consts.KEY_ACTOR_GENDER])
            race: str = str(json[comm_consts.KEY_ACTOR_RACE])
            actor_voice_model: str = str(json[comm_consts.KEY_ACTOR_VOICETYPE])
            ingame_voice_model: str = actor_voice_model.split('<')[1].split(' ')[0]
            is_in_combat: bool = bool(json[comm_consts.KEY_ACTOR_ISINCOMBAT])
            is_enemy: bool = bool(json[comm_consts.KEY_ACTOR_ISENEMY])
            relationship_rank: int = int(json[comm_consts.KEY_ACTOR_RELATIONSHIPRANK])
            custom_values: dict[str, Any] = {}
            if json.__contains__(comm_consts.KEY_ACTOR_CUSTOMVALUES):
                custom_values = json[comm_consts.KEY_ACTOR_CUSTOMVALUES]
                if not custom_values:
                    custom_values: dict[str, Any] = {}
            equipment = Equipment({})
            if json.__contains__(comm_consts.KEY_ACTOR_EQUIPMENT):
                equipment = Equipment(self.__convert_to_equipment_item_dictionary(json[comm_consts.KEY_ACTOR_EQUIPMENT]))
            is_generic_npc: bool = False
            bio: str = ""
            tts_voice_model: str = ""
            csv_in_game_voice_model: str = ""
            advanced_voice_model: str = ""
            voice_accent: str = ""
            tts_service: str = ""
            llm_service: str = ""
            llm_model: str = ""
            is_player_character: bool = bool(json[comm_consts.KEY_ACTOR_ISPLAYER])
            plugin: str = str(json.get(comm_consts.KEY_ACTOR_PLUGIN, "") or "")
            local_id: str = f"{int(json[comm_consts.KEY_ACTOR_LOCALID]) & 0xFFFFFF:08X}" if plugin and json.get(comm_consts.KEY_ACTOR_LOCALID) else ""
            is_ghost: bool = bool(json.get(comm_consts.KEY_ACTOR_ISGHOST, False))
            voice_effect: str = ""
            custom_voice: str = ""
            if self.__talk and self.__talk.contains_character(ref_id) and not (self.__reload_present_npcs and not is_player_character):
                already_loaded_character: Character | None = self.__talk.get_character(ref_id)
                if already_loaded_character:
                    bio = already_loaded_character.bio
                    # Carry over previously loaded values
                    tts_voice_model = already_loaded_character.tts_voice_model
                    csv_in_game_voice_model = already_loaded_character.csv_in_game_voice_model
                    advanced_voice_model = already_loaded_character.advanced_voice_model
                    voice_accent = already_loaded_character.voice_accent
                    tts_service = getattr(already_loaded_character, 'tts_service', "")
                    voice_effect = getattr(already_loaded_character, 'voice_effect', "")
                    custom_voice = getattr(already_loaded_character, 'custom_voice', "")
                    llm_service = already_loaded_character.llm_service
                    llm_model = already_loaded_character.llm_model
                    is_generic_npc = already_loaded_character.is_generic_npc
                    # Carry over dynamic tag events from previous load
                    prev_dynamic = already_loaded_character.get_custom_character_value('mantella_dynamic_tag_events')
                    if prev_dynamic is not None:
                        custom_values['mantella_dynamic_tag_events'] = prev_dynamic
            elif not is_player_character :#If this is not the player and the character has not already been loaded. Also used by the NPC Initiative check, outside a conversation
                tag_outcomes = self.__quest_tags.get_outcomes(self.__game, world_id) if world_id else None
                # Someone a mod or quest renamed: the name of the people built like them, whose bio they get when they have none. Only Skyrim's add-on sends it
                crowd_name = str(json.get(comm_consts.KEY_ACTOR_CROWDNAME, "") or "").strip()
                external_info: external_character_info = self.__game.load_external_character_info(base_id, character_name, race, gender, actor_voice_model, tag_outcomes,
                                                                                                   **({"crowd_name": crowd_name} if crowd_name else {}))
                
                bio = external_info.bio
                tts_voice_model = external_info.tts_voice_model
                csv_in_game_voice_model = external_info.csv_in_game_voice_model
                advanced_voice_model = external_info.advanced_voice_model
                voice_accent = external_info.voice_accent
                tts_service = getattr(external_info, 'tts_service', "")
                voice_effect = getattr(external_info, 'voice_effect', "")
                custom_voice = getattr(external_info, 'custom_voice', "")
                llm_service = external_info.llm_service
                llm_model = external_info.llm_model
                is_generic_npc = external_info.is_generic_npc
                # Store dynamic tag events so the memory system can merge them into the timeline
                if external_info.dynamic_tag_events or self.__reload_present_npcs:
                    custom_values['mantella_dynamic_tag_events'] = external_info.dynamic_tag_events
                if is_generic_npc:
                    character_name = external_info.name
                    ingame_voice_model = external_info.ingame_voice_model
            elif self.__talk and is_player_character and self.__voices_player(custom_values):
                tts_voice_model = self.__get_player_voice_model(custom_values.get(comm_consts.KEY_ACTOR_PC_VOICEMODEL))

            return Character(base_id,
                            ref_id,
                            character_name,
                            gender,
                            race,
                            is_player_character,
                            bio,
                            is_in_combat,
                            is_enemy,
                            relationship_rank,
                            is_generic_npc,
                            ingame_voice_model,
                            tts_voice_model,
                            csv_in_game_voice_model,
                            advanced_voice_model,
                            voice_accent,
                            equipment,
                            custom_values,
                            tts_service,
                            llm_service,
                            llm_model,
                            plugin,
                            local_id,
                            is_ghost,
                            voice_effect,
                            custom_voice)
        except CharacterDoesNotExist:                 
            log.info('Restarting...')
            return None 
        
    def error_message(self, message: str) -> dict[str, Any]:
        show_players_line() # the line the error answers, if it wasn't shown yet
        return {
                comm_consts.KEY_REPLYTYPE: "error",
                "mantella_message": message
            }
    
    def __voices_player(self, custom_values: dict[str, Any]) -> bool:
        """Voice Player Input: the MCM's switch when the game sends it, else the web UI's, as the conversation decides it"""
        game_value = custom_values.get(comm_consts.KEY_ACTOR_PC_VOICEPLAYERINPUT)
        return bool(self.__config.voice_player_input if game_value is None else game_value)

    @utils.time_it
    def __get_player_voice_model(self, game_value: Any) -> str:
        """The MCM's Player Voice Model, else the web UI's: an empty MCM box no longer hides the web UI's"""
        chosen = str(game_value or "").strip()
        return chosen or str(self.__config.player_voice_model or "").strip()
    
    @utils.time_it
    def __convert_to_equipment_item_dictionary(self, input_dict: dict[str, Any]) -> dict[str, EquipmentItem]:
        result: dict[str, EquipmentItem] = {}
        if input_dict:
            for slot, itemname in input_dict.items():
                result[slot] = EquipmentItem(itemname)
        return result

    @utils.time_it
    def __try_preload_voice_model(self):
        '''
        If the conversation has the following conditions:

        1. Single NPC (ie only one possible voice model to load)
        2. The player is not the first to speak (ie there is no player voice model)
        3. The conversation does not have a narrator (ie their is no narrator voice model)

        Then pre-load the NPC's voice model
        '''
        is_npc_speaking_first: bool = self.__automatic_greeting or self.__talk.context.npc_initiative

        if not self.__talk.context.npcs_in_conversation.contains_multiple_npcs() and is_npc_speaking_first and not self.__conv_has_narrator:
            character_to_talk = self.__talk.context.npcs_in_conversation.last_added_character
            if character_to_talk:
                self.__talk.output_manager.tts.change_voice(
                    character_to_talk.tts_voice_model, 
                    character_to_talk.in_game_voice_model, 
                    character_to_talk.csv_in_game_voice_model, 
                    self.__talk.output_manager.tts.named_voice(character_to_talk),
                    character_to_talk.voice_accent,
                    voice_gender=character_to_talk.gender, 
                    voice_race=character_to_talk.race
                )
            else:
                return self.error_message("Could not load initial character to talk to. Please try again.")

    @utils.time_it
    def reload_character_data(self) -> bool:
        """Reload character CSV files and overrides from disk.
        
        This method will:
        1. End any active conversation
        2. Create a new game instance to reload character data from disk
        3. Update the rememberer with the new game instance
        
        Returns:
            bool: True if reload was successful, False otherwise
        """
        try:
            # End any active conversation first
            if self.__talk:
                log.info("Ending active conversation for character data reload...")
                self.__talk.end()
                self.__conversation_is_over()
                log.info("Active conversation ended.")
            
            # Create a new game instance to reload character data
            characters_log.info("Reloading character data from disk...")
            if self.__config.game.base_game == GameEnum.FALLOUT4:
                self.__game = Fallout4(self.__config)
            else:
                self.__game = Skyrim(self.__config)
            
            # Update the rememberer with the new game instance
            summary_client = GameStateManager.create_summary_client(self.__config, self.__api_file)
            thoughts_client = GameStateManager.create_thoughts_client(self.__config, self.__api_file, summary_client)
            reflection_client = GameStateManager.create_reflection_client(self.__config, self.__api_file, summary_client)
            self.__rememberer = self._create_rememberer(self.__game, self.__config, self.__client, summary_client, thoughts_client, reflection_client)
            self.__set_up_world_stories()
            
            characters_log.info("Character data reload completed successfully.")
            return True
            
        except Exception as e:
            log.error(f"Error during character data reload: {e}")
            return False