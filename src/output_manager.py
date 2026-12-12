import asyncio
from threading import Lock
import logging
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_prompt_logger, get_topic_logger
import os
import time
import unicodedata
import wave
import hashlib
import json
import re
from typing import Any, AsyncGenerator, Callable
from openai import APIConnectionError
from src.llm.output.sentence_accumulator import sentence_accumulator
from src.config.definitions.llm_definitions import NarrationHandlingEnum
from src.llm.output.max_count_sentences_parser import max_count_sentences_parser
from src.llm.output.drop_last_sentences import drop_last_sentences_buffer
from src.llm.output.sentence_length_parser import sentence_length_parser
from src.llm.output.actions_parser import actions_parser
from src.llm.output.change_character_parser import change_character_parser
from src.llm.output.thought_parser import thought_parser
from src.llm.output.narration_parser import narration_parser
from src.llm.output.output_parser import MarkedTextStateEnum, output_parser, sentence_generation_settings
from src.llm.output.sentence_end_parser import sentence_end_parser
from src.llm.output.voice_tags_parser import voice_tags_parser
from src.llm.sentence_content import SentenceTypeEnum, SentenceContent
from src.conversation.action import Action
from src.llm.sentence_queue import SentenceQueue
from src.config.config_loader import ConfigLoader
from src.llm.sentence import Sentence
from src import utils
from src.characters_manager import Characters
from src.character_manager import Character
from src.llm.message_thread import message_thread
from src.llm.ai_client import AIClient
from src.tts.ttsable import TTSable
from src.tts.synthesization_options import SynthesizationOptions
from src.random_llm_selector import RandomLLMSelector
from src.random_llm_selector import LLMSelection
from src.sequential_llm_selector import SequentialLLMSelector
from src.model_profile_manager import ModelProfileManager
from src.llm.client_base import ClientBase, FirstTokenTimeout, ProviderError, ToolCalls
from src.prompt_label import label_prompt
from src.config.definitions.prompt_definitions import PromptDefinitions
from src.prompt_errors import PromptConditionError
from src.llm.image_client import ImageClient, VisionCapture, image_manager_for
from src.image.image_manager import ImageManager
from src.llm.messages import AssistantMessage, Message, UserMessage
from src.actions.function_manager import FunctionManager
from src.actions.tool_request import ToolRequest
from src.actions.action_rules import LOOK
from src.llm.key_file_resolver import key_file_resolver
from src.llm.sonnet_cache_connector import SonnetCacheConnector
from src.llm import player2
from src.games.gameable import Gameable
from src.tts.ttsable import TTSable
from src.tts.clip_service import ClipVoiceService, NoSoundSymbols
from src.tts.registry import VoiceServiceInfo, normalize_service_name, serving_in_game, voice_services
from src.tts.voice_picker import VoicePick, VoiceSpeaker
from src.tts import voice_tags

log = get_topic_logger(LogTopic.AI_REPLIES)
raw_reply_log = get_prompt_logger(LogTopic.AI_REPLIES) # Shown at Prompt and replies (the default) and Full


def log_raw_reply(text: str):
    """The reply exactly as the LLM wrote it, deep grey in the window (see WindowFormatter) so it stands apart from the lines spoken"""
    raw_reply_log.info(text)
models_and_profiles_log = get_topic_logger(LogTopic.MODELS_AND_PROFILES)
voices_log = get_topic_logger(LogTopic.VOICES)
actions_log = get_topic_logger(LogTopic.ACTIONS)
timings_log = get_topic_logger(LogTopic.TIMINGS)

def describe_action(action: dict) -> str:
    """An action the AI model picked, in the log and in the note for the NPC's line: its name and details, e.g. MoveTo (target: Hulda)"""
    action_def = FunctionManager._actions.get(action.get('identifier', ''), {})
    name = action_def.get('name', action.get('identifier', ''))
    details = [f"{key}: {', '.join(map(str, value)) if isinstance(value, list) else value}" for key, value in action.get('arguments', {}).items()
               if key != 'source' and not key.endswith(('_id', '_succeeded')) and key != 'debug_message']
    return f"{name} ({'; '.join(details)})" if details else name


def join_names(names: list[str], word: str = "and") -> str:
    """Hulda, Mikael and Ysolda"""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} {word} {names[-1]}"


def action_note(config: ConfigLoader, picks: list[tuple[Character, dict]]) -> UserMessage:
    """Sent with the request for the line when the model picked actions without writing one, or a separate model picked them: what each NPC
    does, so the line fits. Never added to the conversation"""
    done_by: dict[str, list[str]] = {}
    for doer, action in picks:
        done_by.setdefault(doer.name, []).append(describe_action(action))
    done = " ".join(f"{name} does this now: {', '.join(actions)}." for name, actions in done_by.items())
    names = list(done_by)
    note = UserMessage(config, f"{done} Write what {join_names(names)} {'says' if len(names) == 1 else 'say'}.", "", True)
    note.is_director_message = True # Shown as narration, without the player's name
    return note


def look_messages(config: ConfigLoader, looker: Character, said: list[Sentence], is_multi_npc: bool) -> list[Message]:
    """Look: sent with the request asked again with the screenshot when the reply had already said something, so it goes on from there
    instead of saying it again. Never added to the conversation"""
    said = [s for s in said if s.text.strip() and s.content.sentence_type != SentenceTypeEnum.THOUGHT]
    if not said:
        return []
    reply_so_far = AssistantMessage(config)
    reply_so_far.is_multi_npc_message = is_multi_npc
    for sentence in said:
        reply_so_far.add_sentence(sentence)
    note = UserMessage(config, f"{looker.name} looks around. Go on from where the reply stopped, without saying again what was already said.", "", True)
    note.is_director_message = True
    return [reply_so_far, note]


class _RecordingQueue:
    """Passes the sentences on to the queue, and keeps the ones of this reply (Look: what the reply has already said)"""
    def __init__(self, queue: Any):
        object.__setattr__(self, "_queue", queue)
        object.__setattr__(self, "sentences", [])

    def put(self, sentence: Sentence):
        if sentence is not None:
            self.sentences.append(sentence)
        self._queue.put(sentence)

    def __getattr__(self, name: str):
        return getattr(self._queue, name)

    def __setattr__(self, name: str, value: Any):
        setattr(self._queue, name, value)


class ChatManager:
    def __init__(self, config: ConfigLoader, tts: TTSable, client: AIClient, multi_npc_client: AIClient | None = None, api_file: str = "secret_keys.json", game: Gameable | None = None):
        self.__voice_seconds: float = 0.0 # voice time of the reply being generated, for the Timings line
        self.__config: ConfigLoader = config
        self.__tts: TTSable = tts
        self.__client: AIClient = client
        self.__multi_npc_client: AIClient | None = multi_npc_client
        self.__game_master_client: AIClient | None = None
        self.__api_file: str = api_file  # Store API file path for secret key resolution
        self.__is_generating: bool = False
        self.__stop_generation = asyncio.Event()
        self.__tts_access_lock = Lock()
        self.__is_first_sentence: bool = False
        self.__end_of_sentence_chars = ['.', '?', '!', ';', '。', '？', '！', '；', '：']
        self.__end_of_sentence_chars = [unicodedata.normalize('NFKC', char) for char in self.__end_of_sentence_chars]
        self.__per_character_clients: dict[str, AIClient] = {}  # Cache for per-character LLM clients
        self.__logged_tts_characters: set[str] = set()  # Track characters we've logged TTS info for in current response
        self.__per_service_tts: dict[str, TTSable] = {}  # Voice services other than the TTS Service, by name: per-NPC ones and the backup
        self.__game: Gameable | None = game
        
        # Store vision client reference independently to handle random selection and hot swaps
        self.__vision_client = getattr(client, '_image_client', None)
        # Show with Vision off: what takes the picture and what sends it, made the first time the player uses Show
        self.__picture_taker: ImageManager | None = None
        self.__show_client: ImageClient | None = None
        self.__random_selector = RandomLLMSelector()
        self.__sequential_selector = SequentialLLMSelector()

    def take_picture(self) -> VisionCapture | None:
        """Show: a picture of the game window right now, with the Vision settings. None if it couldn't be taken"""
        try:
            if self.__picture_taker is None:
                self.__picture_taker = image_manager_for(self.__config)
            image = self.__picture_taker.get_image()
        except Exception as e:
            utils.play_error_sound()
            log.error(f"Show: could not take a picture of the game: {e}")
            return None
        if not image:
            log.error("Show: could not take a picture of the game. Is the game window visible on screen?")
            return None
        return VisionCapture(image)

    def __picture_client(self) -> ImageClient | None:
        """Show: what adds the shown picture to a request. The Vision one when Vision is on"""
        if self.__vision_client:
            return self.__vision_client
        if self.__show_client is None:
            try:
                self.__show_client = ImageClient(self.__config, self.__api_file, 'IMAGE_SECRET_KEY.txt')
            except Exception as e:
                log.error(f"Show: could not set up sending the picture, so the NPCs answer without it: {e}")
                return None
        return self.__show_client

    def reset_sequential_llm_selection(self) -> None:
        """Start sequential pools from the first model. Called when a new conversation starts."""
        self.__sequential_selector.reset()

    def update_multi_npc_client(self, multi_npc_client: AIClient | None):
        """Update the multi-NPC client for hot swapping"""
        self.__multi_npc_client = multi_npc_client
        # If the multi-NPC client has a vision client, preserve it
        if multi_npc_client and getattr(multi_npc_client, '_image_client', None) and not self.__vision_client:
            self.__vision_client = multi_npc_client._image_client

    def update_game_master_client(self, game_master_client: AIClient | None):
        """Update the client that decides who speaks next in multi-NPC Game Master Mode"""
        self.__game_master_client = game_master_client

    @property
    def game_master_client(self) -> AIClient | None:
        return self.__game_master_client

    def update_primary_client(self, primary_client: AIClient):
        """Update the primary client for conversations (used for random LLM selection)"""
        self.__client = primary_client
        # Preserve or update vision client reference if the new primary client has vision
        if getattr(primary_client, '_image_client', None):
            self.__vision_client = primary_client._image_client
    
    def clear_per_character_client_cache(self):
        """Clear the per-character client cache to force recreation with new settings"""
        self.__per_character_clients.clear()
        log.debug("Cleared per-character LLM client cache")
    
    def _get_or_create_random_client(self, selection, player2_feature: str = player2.CONVERSATION) -> AIClient:
        """Get or create a cached client for random LLM selection.
        
        Args:
            selection: LLMSelection object with service, model, parameters, etc.
            player2_feature: with Player2, the Mantella feature the client's requests are for
            
        Returns:
            AIClient: Cached or newly created client for the selected LLM
        """
        # Create cache key based on service, model, and parameters hash (stable JSON encoding)
        params_json = json.dumps(selection.parameters or {}, sort_keys=True, separators=(",", ":"))
        params_hash = hashlib.md5(params_json.encode()).hexdigest()[:8]
        cache_key = f"random_{selection.service}_{selection.model}_{params_hash}_{player2_feature}"
        
        # Return cached client if available
        if cache_key in self.__per_character_clients:
            models_and_profiles_log.debug(f"Reusing cached random LLM client: {selection.service}/{selection.model}")    
            return self.__per_character_clients[cache_key]
        
        # Create new client
        try:
            selected_secret_key_files = key_file_resolver.get_key_files_for_service(selection.service, self.__api_file)
            client = ClientBase(
                selection.service,
                selection.model,
                selection.parameters,
                selection.token_count,
                selected_secret_key_files,
                response_timeout=self.__config.llm_response_timeout,
                player2_feature=player2_feature,
            )
            try:
                # Respect global config toggle for Sonnet prompt caching when using OpenRouter
                client._sonnet_cache_connector = SonnetCacheConnector(getattr(self.__config, 'sonnet_prompt_caching_enabled', False))
            except Exception as e:
                log.warning(f"Failed to attach Sonnet cache connector to random client: {e}")
            
            # Cache the client
            self.__per_character_clients[cache_key] = client
            models_and_profiles_log.info(f"Created and cached random LLM client: {selection.service}/{selection.model}")
            return client
            
        except Exception as e:
            models_and_profiles_log.error(f"Failed to create random LLM client for {selection.service}/{selection.model}: {e}")
            raise

    @staticmethod
    def _live_client_matches_selection(client: AIClient | None, selection: LLMSelection) -> bool:
        """True when the live client is already the selected service/model/params."""
        if client is None:
            return False
        service = getattr(client, "service_name", None)
        model = getattr(client, "model_name", None)
        params = getattr(client, "_request_params", None) or {}
        return (
            service == selection.service
            and model == selection.model
            and params == (selection.parameters or {})
        )

    def _get_client_for_pool_selection(self, selection: LLMSelection, is_multi_npc: bool) -> AIClient:
        """Reuse a live client only when it is actually the selected model; otherwise cache a new one.

        Per-conversation random selection can replace __client, so matching against
        config.ini defaults is not enough — the live client's service/model/params
        must match the pool pick.
        """
        candidates: list[AIClient] = []
        if is_multi_npc and self.__multi_npc_client is not None:
            candidates.append(self.__multi_npc_client)
        if self.__client is not None:
            candidates.append(self.__client)

        for client in candidates:
            if self._live_client_matches_selection(client, selection):
                models_and_profiles_log.debug(
                    f"Reusing live LLM client for pool selection: {selection.service}/{selection.model}"
                )
                return client
        return self._get_or_create_random_client(selection, player2.GROUP_CONVERSATION if is_multi_npc else player2.CONVERSATION)

    def _select_next_sequential_client(self, is_multi_npc: bool) -> AIClient | None:
        """Advance the sequential pool and return a client, skipping models that fail to construct."""
        if is_multi_npc:
            pool = getattr(self.__config, "sequential_llm_pool_multi_npc", []) or []
            select = self.__sequential_selector.select_next_from_multi_npc_pool
            fallback_service = self.__config.multi_npc_llm_api
            fallback_model = self.__config.multi_npc_llm
            fallback_params = self.__config.multi_npc_llm_params or {}
            fallback_token_count = self.__config.multi_npc_custom_token_count
        else:
            pool = getattr(self.__config, "sequential_llm_pool_one_on_one", []) or []
            select = self.__sequential_selector.select_next_from_one_on_one_pool
            fallback_service = self.__config.llm_api
            fallback_model = self.__config.llm
            fallback_params = self.__config.llm_params or {}
            fallback_token_count = self.__config.custom_token_count

        max_attempts = len(pool) if isinstance(pool, list) and pool else 1
        if isinstance(pool, str):
            try:
                parsed_pool = json.loads(pool)
                max_attempts = len(parsed_pool) if isinstance(parsed_pool, list) and parsed_pool else 1
            except Exception:
                max_attempts = 1
        for _ in range(max_attempts):
            selection = select(
                config=self.__config,
                fallback_service=fallback_service,
                fallback_model=fallback_model,
                fallback_params=fallback_params,
                fallback_token_count=fallback_token_count
            )
            if selection is None:
                return None
            try:
                profile_status = "with profile" if selection.from_profile else "without profile"
                client = self._get_client_for_pool_selection(selection, is_multi_npc)
                models_and_profiles_log.info(
                    f"Using per-request sequential LLM for {'multi-NPC' if is_multi_npc else 'one-on-one'}: "
                    f"{selection.service}/{selection.model} ({profile_status})"
                )
                return client
            except Exception as e:
                models_and_profiles_log.error(
                    f"Failed to create sequential LLM client for {selection.service}/{selection.model}, skipping to next: {e}"
                )
        return None

    def get_profile_client_for_request(
        self,
        base_client: AIClient,
        fallback_params: dict[str, Any],
        fallback_token_count: int,
        apply_profile: bool
    ) -> AIClient:
        """Choose one enabled profile for the base client's model for this request."""
        if not apply_profile:
            return base_client

        service = getattr(base_client, "service_name", None)
        model = getattr(base_client, "model_name", None)
        if not service or not model:
            return base_client

        profile_manager = ModelProfileManager()
        profile = profile_manager.select_profile(service, model, random_enabled=True)
        if profile is None:
            return base_client

        selection = LLMSelection(
            service=service,
            model=model,
            parameters=profile.parameters.copy(),
            token_count=fallback_token_count,
            from_profile=True
        )
        return self._get_or_create_random_client(selection, getattr(base_client, "player2_feature", player2.CONVERSATION))

    def _get_fallback_client(self) -> AIClient | None:
        """The Fallback model for a reply the LLM service rejected or didn't answer in time, or None when it is off or cannot be created"""
        config = self.__config
        if not config.fallback_llm_enabled:
            return None
        try:
            profile = None
            if config.apply_profile_fallback:
                profile = ModelProfileManager().select_profile(config.fallback_llm_api, config.fallback_llm, random_enabled=True)
            selection = LLMSelection(
                service=config.fallback_llm_api,
                model=config.fallback_llm,
                parameters=profile.parameters.copy() if profile else (config.fallback_llm_params or {}),
                token_count=config.fallback_custom_token_count,
                from_profile=profile is not None
            )
            return self._get_or_create_random_client(selection, player2.FALLBACK)
        except Exception as e:
            models_and_profiles_log.error(f"Could not use the Fallback model {config.fallback_llm_api}/{config.fallback_llm}: {e}")
            return None

    def _get_per_character_client(self, character: Character) -> AIClient:
        """Get or create a per-character LLM client based on the character's settings.
        
        Args:
            character: The character to get the client for
            
        Returns:
            AIClient: The appropriate LLM client for the character
        """
        # Check if per-character LLM overrides are enabled
        if not self.__config.allow_per_character_llm_overrides:
            return self.__client
        
        # Use cache key based on character ref_id and LLM settings
        cache_key = f"{character.ref_id}_{character.llm_service}_{character.llm_model}"
        
        # Return cached client if available
        if cache_key in self.__per_character_clients:
            return self.__per_character_clients[cache_key]
        
        # Check if character has any LLM override settings
        if not character.llm_service or not character.llm_model:
            # No override, use default client
            return self.__client
        
        # Create per-character client based on character's LLM settings
        try:
            from src.llm.service_provider import llm_service_factory
            
            # Get the appropriate service provider
            service_provider = llm_service_factory.get_provider(character.llm_service)
            if not service_provider:
                models_and_profiles_log.warning(f"Unknown LLM service '{character.llm_service}' for character {character.name}. Using default client.")
                return self.__client
            
            # Create client using the service provider
            per_char_client = service_provider.create_client(character.llm_model, self.__config)
            
            # Cache the client
            self.__per_character_clients[cache_key] = per_char_client
            models_and_profiles_log.info(f"Created per-character LLM client for {character.name} using {service_provider.get_display_name()} with model: {character.llm_model}")
            return per_char_client
            
        except Exception as e:
            models_and_profiles_log.error(f"Failed to create per-character LLM client for {character.name}: {e}. Using default client.")
            return self.__client
    
    @property
    def tts(self) -> TTSable:
        return self.__tts

    @property
    def game(self) -> Gameable | None:
        return self.__game
    
    @utils.time_it
    def hot_swap_settings(self, config: ConfigLoader, tts: TTSable, client: AIClient) -> bool:
        """Attempts to hot-swap settings without ending the conversation.
        
        Args:
            config: Updated config loader instance
            tts: Updated TTS instance
            client: Updated AI client instance
            
        Returns:
            bool: True if hot-swap was successful, False otherwise
        """
        try:
            # Update basic components
            self.stop_voice_services(keep=tts)
            self.__config = config
            self.__tts = tts
            self.__client = client
            # Reset per-service TTS cache (will be rebuilt lazily)
            self.__per_service_tts.clear()
            # Update vision client reference for hot swap
            self.__vision_client = getattr(client, '_image_client', None)
            self.__picture_taker = None # Show: made again with the new settings
            self.__show_client = None
            
            # Clear per-character client cache so they get recreated with new settings
            self.__per_character_clients.clear()

            # Clear TTS logging tracking
            self.__logged_tts_characters.clear()

            # Reset first sentence flag for new TTS instance
            self.__is_first_sentence = False
            
            log.info("ChatManager hot-swap completed successfully")
            return True
            
        except Exception as e:
            log.error(f"ChatManager hot-swap failed: {e}")
            return False
    
    def _parse_tts_service_str(self, value: str | None) -> VoiceServiceInfo | None:
        """A name from the tts_service column: piper, xtts, xvasynth or xva, a newer service, or one of the player's voice setups"""
        return voice_services.find(value)

    def __running_tts(self, service: VoiceServiceInfo) -> TTSable | None:
        """The service's instance if it is already made: the TTS Service's, or one made for an NPC or as the backup"""
        if service.name == getattr(self.__config, 'tts_service_name', None) or (service.legacy_enum is not None and service.legacy_enum == getattr(self.__config, 'tts_service', None)):
            return self.__tts
        return self.__per_service_tts.get(service.name)

    def _get_or_create_tts(self, service: VoiceServiceInfo) -> TTSable:
        running = self.__running_tts(service)
        if running is not None:
            return running
        try:
            instance = serving_in_game(voice_services.create(service, self.__config, self.__game))
            self.__per_service_tts[service.name] = instance
            return instance
        except Exception as e:
            voices_log.warning(f"Failed to initialize TTS service '{service.name}': {e}. Falling back to default TTS.")
            return self.__tts

    def conversation_ended(self) -> None:
        """Tells each voice service in use that the conversation ended"""
        for instance in {id(t): t for t in [self.__tts, *self.__per_service_tts.values()]}.values():
            if isinstance(instance, ClipVoiceService):
                instance.conversation_ended()

    def stop_voice_services(self, keep: TTSable | None = None) -> None:
        """Stops the voice programs Mantella started, except *keep*"""
        for instance in {id(t): t for t in [self.__tts, *self.__per_service_tts.values()]}.values():
            if instance is not keep:
                try:
                    instance.stop()
                except Exception as e:
                    voices_log.warning(f"Could not stop a voice service: {e}")

    def start_backup_voice_service(self) -> None:
        """When the game starts: the Backup Voice Service starts too when the TTS Service is a newer one, which can lose its connection,
        so it is ready the moment a line fails, instead of starting while the NPC waits. With Piper, XTTS or xVASynth, which rarely fail,
        it starts the first time a line needs it"""
        backup = voice_services.find(getattr(self.__config, 'tts_backup_service_name', None))
        if backup is None or not isinstance(self.__tts, ClipVoiceService) or self.__running_tts(backup) is not None:
            return
        self._get_or_create_tts(backup)

    def get_voices_ready(self, characters: list[Character], one_on_one: bool) -> None:
        """NPCs joined the conversation: the voice service that speaks for each asks the game for clips they have none of yet, so the
        clips arrive while the AI writes and their first line is in their own voice. A service on this PC makes their voices as soon as
        the clips arrive, in a group at a lower priority so it doesn't slow the lines being spoken; an online one only in a one-on-one
        conversation (*one_on_one*), where the NPC is sure to speak: in a group, cloning everyone ahead would use up voice slots on NPCs
        who may never speak. An NPC whose own voice service hasn't started yet is left to their first line"""
        for character in characters:
            if character.is_player_character:
                continue
            try:
                service = self._parse_tts_service_str(getattr(character, 'tts_service', None) or "")
                instance = self.__running_tts(service) if service is not None else self.__tts
                if isinstance(instance, ClipVoiceService):
                    instance.get_ready_for(VoiceSpeaker.from_character(character), instance.named_voice(character),
                                           make_ahead=one_on_one or not instance.info.runs_online, in_background=not one_on_one)
            except Exception as e:
                voices_log.warning(f"Could not get {character.name}'s voice ready: {e}")

    def __voice_chain(self, first: TTSable, with_backup: bool = True) -> list[TTSable | VoiceServiceInfo]:
        """Who speaks a line, in order, when the one before fails.
        A newer service or voice setup goes to the Backup Voice Service. An NPC's own Piper, XTTS or xVASynth goes to the TTS Service first, as it
        always did, then to the backup. A backup that isn't running yet stays a name, so it starts only when a line gets to it.
        *with_backup*: False for a line too short to change voices for (VERY_SHORT_LINE)"""
        chain: list[TTSable | VoiceServiceInfo] = [first]
        if not isinstance(first, ClipVoiceService) and first is not self.__tts:
            chain.append(self.__tts)
        backup = voice_services.find(getattr(self.__config, 'tts_backup_service_name', None)) if with_backup else None
        if backup is not None:
            running = self.__running_tts(backup)
            if running is None:
                chain.append(backup)
            elif all(running is not c for c in chain):
                chain.append(running)
        return chain

    @staticmethod
    def __service_name(entry: TTSable | VoiceServiceInfo) -> str:
        if isinstance(entry, VoiceServiceInfo):
            return entry.name
        return entry.info.name if isinstance(entry, ClipVoiceService) else type(entry).__name__

    def __log_voice(self, who: str, chain: list[TTSable | VoiceServiceInfo], speaker: TTSable) -> None:
        """TTS for Lydia: Pocket TTS speaks with voice type clip 'femaleeventoned'. If it fails: Piper
        A service with a model or tags says how it speaks: TTS for Lydia: Inworld (TTS-2, audio tags, directions) speaks with ..."""
        mode = speaker.info.mode_text(self.__config) if isinstance(speaker, ClipVoiceService) else ""
        mode = f" ({mode})" if mode else ""
        message = f"TTS for {who}: {self.__service_name(speaker)}{mode} speaks with {speaker.voice_in_use}"
        if speaker is chain[0] and len(chain) > 1:
            message += f". If it fails: {', '.join(self.__service_name(entry) for entry in chain[1:])}"
        voices_log.info(message)

    def __speak_with_chain(self, chain: list[TTSable | VoiceServiceInfo], speak: Any) -> tuple[str, TTSable]:
        """Same as __try_voice_services, and adds the time it took to this reply's voice time"""
        started_at = time.time()
        try:
            return self.__try_voice_services(chain, speak)
        finally:
            self.__voice_seconds += time.time() - started_at

    def __try_voice_services(self, chain: list[TTSable | VoiceServiceInfo], speak: Any) -> tuple[str, TTSable]:
        """Tries each voice service in turn. *speak* voices the line with one and returns the sound file. Returns the sound file and who spoke it"""
        error: Exception | None = None
        for i, entry in enumerate(chain):
            instance = self._get_or_create_tts(entry) if isinstance(entry, VoiceServiceInfo) else entry # the backup starts here, the first time a line needs it
            if isinstance(instance, ClipVoiceService):
                instance.stop_waiting = self.__stop_generation.is_set # a line waiting for its clips stops when the reply is stopped
            if any(instance is c for c in chain[:i]) and error is not None: # the backup couldn't start, so the TTS Service it fell back to failed already
                raise error
            try:
                audio_file = speak(instance)
                is_last = i == len(chain) - 1
                if not is_last and not (audio_file and os.path.exists(audio_file) and os.path.getsize(audio_file) > 0):
                    raise FileNotFoundError(f"Audio file not created or empty: {audio_file}")
                if i > 0:
                    voices_log.info(f"{self.__service_name(instance)} spoke the line with {instance.voice_in_use}")
                return audio_file, instance
            except Exception as e:
                if i == len(chain) - 1:
                    raise
                error = e
                name, why = self.__service_name(instance), str(e).rstrip(". ")
                why = why if why.startswith(name) else f"{name} failed: {why}"
                voices_log.warning(f"{why}. {self.__service_name(chain[i + 1])} speaks the line instead.")
        raise RuntimeError("No voice service to speak the line")

    @staticmethod
    def _speak_as_character(instance: TTSable, character: Character, text: str, synth_options: SynthesizationOptions, voice_text: str | None = None) -> str:
        """voice_text: the line with its sounds and directions ([laugh]), for a voice service that takes them"""
        if isinstance(instance, ClipVoiceService):
            return instance.synthesize(character.tts_voice_model, text, character.in_game_voice_model, character.csv_in_game_voice_model, character.voice_accent, synth_options,
                                       instance.named_voice(character), speaker=VoiceSpeaker.from_character(character), voice_text=voice_text)
        return instance.synthesize(character.tts_voice_model, text, character.in_game_voice_model, character.csv_in_game_voice_model, character.voice_accent, synth_options, instance.named_voice(character))

    def speak_test_line(self, service_name: str, voice_type: str, text: str, use_word_lists: bool = True, as_heard: bool = True,
                        ipa_word: tuple[str, str] | None = None) -> str:
        """The Test button: one line in a voice type's voice, from one voice service. Returns the sound file.
        *as_heard*: a newer service's line gets the voice's Pitch and the service's Volume, as in game; False leaves it as the service made it.
        *ipa_word*: (word, sound symbols) to say that word by, for Hear it fixed"""
        from src.tts.test_line import check_test_voice
        service = voice_services.find(service_name)
        if service is None:
            raise ValueError(f"There is no voice service called '{service_name}'.")
        instance = self._get_or_create_tts(service)
        gender = 1 if voice_type.lower().startswith("female") else 0
        with self.__tts_access_lock:
            if isinstance(instance, ClipVoiceService):
                out_path = os.path.join(os.getenv('TMP') or ".", "voicelines", "test_line.wav")
                os.makedirs(os.path.dirname(out_path), exist_ok=True)
                speaker = VoiceSpeaker(gender=gender, voice_type=voice_type)
                check_test_voice(instance, speaker)
                pick = instance.pick_voice(speaker)
                instance.voice_into(text, pick, out_path, use_word_lists, ipa_word, in_conversation=False)
                check_test_voice(instance, speaker) # refused during this press: the line was spoken in the built-in voice
                if as_heard:
                    instance.finish_line(out_path, pitch=instance.pitch_for(pick))
                return out_path
            if ipa_word is not None:
                raise NoSoundSymbols(f"{service_name} doesn't take sound symbols.")
            spaced = " ".join(part for part in re.findall(r"[A-Z][a-z]*", voice_type)) or voice_type # FemaleEvenToned -> Female Even Toned, as Piper and XTTS name voices
            return instance.synthesize(spaced, f" {text} ", voice_type, voice_type, self.__config.language, SynthesizationOptions(False, False))

    def speak_clip_test_line(self, service_name: str, pick: VoicePick, text: str) -> str:
        """Hear it speak, under Voice Clips: one line in the voice the service makes from one clip. Returns the sound file"""
        from src.tts.test_line import voice_from_clip
        service = voice_services.find(service_name)
        if service is None:
            raise ValueError(f"There is no voice service called '{service_name}'.")
        instance = self._get_or_create_tts(service)
        with self.__tts_access_lock:
            return voice_from_clip(instance, service_name, pick, text)

    @staticmethod
    def has_words(text: str) -> bool:
        """A letter or number in any language: "..." and "—" have none"""
        return any(character.isalnum() for character in text)

    VERY_SHORT_LINE = 3 # characters: a shorter line ("Ok", "Hm") isn't handed to the Backup Voice Service
    SILENT_SECONDS_PER_WORD = 0.4 # about how long a word takes to say, for a line shown with no voice
    SILENT_LINE_LEAST_SECONDS = 2.0
    LETTERS_PER_WORD = 6 # for languages written without spaces (Chinese, Japanese, Thai): about one word per 6 letters

    @classmethod
    def spoken_words(cls, text: str) -> float:
        """About how many words *text* has when said. Languages without spaces between words count by their letters, a Chinese or
        Japanese character as two, since each says more. For languages with spaces, it stays the number of words"""
        letters = sum(2 if unicodedata.east_asian_width(character) in ("W", "F") else 1 for character in text if character.isalnum())
        return max(len(text.split()), letters / cls.LETTERS_PER_WORD)

    @classmethod
    def silent_line(cls, text: str) -> tuple[str, float]:
        """A silent sound file about as long as *text* takes to say, for a line no voice service could speak: the game shows its
        subtitle that long and the conversation goes on. Returns the file and its length in seconds"""
        seconds = round(max(cls.SILENT_LINE_LEAST_SECONDS, cls.spoken_words(text) * cls.SILENT_SECONDS_PER_WORD) * 2) / 2 # to half a second, so files are reused
        path = os.path.join(os.getenv('TMP') or ".", "voicelines", f"silent_{int(seconds * 10)}.wav")
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            rate = 22050
            with wave.open(f"{path}.part", "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(rate)
                wav_file.writeframes(b"\x00\x00" * int(rate * seconds))
            os.replace(f"{path}.part", path)
        return path, seconds

    @utils.time_it
    def generate_sentence(self, content: SentenceContent) -> Sentence:
        """Generates the audio for a text and returns the corresponding sentence

        Args:
            text (str): the text to be voices
            character_to_talk (Character): the character to say the sentence
            is_system_generated_sentence (bool, optional): Is this sentence system generated? Defaults to False.

        Returns:
            Sentence | None: _description_
        """

        character_to_talk = content.speaker
        text = ' ' + content.text + ' '
        
        if not content.text.strip():
            # Nothing to say: only its actions go to the game (a reply can be only "Barter:")
            return Sentence(SentenceContent(character_to_talk, text, content.sentence_type, True, content.actions), "", 0)
        if not self.has_words(content.text):
            # "..." or "?": a voice service can't say it (Piper waits for a sound that never comes). It shows with no voice: with no sound
            # file at all, the game would play an old line in its place
            voices_log.debug(f"Not voicing a line with no words: '{content.text.strip()}'")
            try:
                silent_file, seconds = self.silent_line(content.text)
            except Exception as e:
                voices_log.warning(f"Could not make a silent stand-in for '{content.text.strip()}': {e}")
                silent_file, seconds = "", 0
            return Sentence(SentenceContent(character_to_talk, text, content.sentence_type, content.is_system_generated_sentence, content.actions), silent_file, seconds)
        # A line of one or two letters ("Ok", "Hm") is spoken like any other, but not by the Backup Voice Service: if the voice service
        # can't say it, it shows with no voice rather than the NPC's voice changing for one word
        with_backup = len(content.text.strip()) >= self.VERY_SHORT_LINE

        with self.__tts_access_lock:
            try:
                if self.__config.narration_handling == NarrationHandlingEnum.USE_NARRATOR and content.sentence_type == SentenceTypeEnum.NARRATION:
                    synth_options = SynthesizationOptions(False, self.__is_first_sentence)
                    narrator_voice = self.__config.narrator_voice
                    chain = self.__voice_chain(self.__tts, with_backup)
                    audio_file, speaker = self.__speak_with_chain(chain,
                        lambda tts: tts.synthesize(narrator_voice, text, narrator_voice, narrator_voice, "en", synth_options, narrator_voice))
                    self.__log_voice("narration", chain, speaker)
                else:
                    synth_options = SynthesizationOptions(character_to_talk.is_in_combat, self.__is_first_sentence)
                    # Determine per-character TTS, with fallback to default
                    audio_file = ""
                    requested_tts_service_str = getattr(character_to_talk, 'tts_service', None) or ""
                    selected_tts_service = self._parse_tts_service_str(requested_tts_service_str)

                    # Log error for invalid TTS service specification
                    if selected_tts_service is None and normalize_service_name(requested_tts_service_str):
                        voices_log.error(f"Invalid TTS service '{requested_tts_service_str}' specified for character {character_to_talk.name}. Valid options: piper, xtts, xvasynth, or {', '.join(voice_services.names())}. Using default TTS instead.")

                    # The NPC's own voice service first, then whoever speaks when it fails
                    first = self._get_or_create_tts(selected_tts_service) if selected_tts_service is not None else self.__tts
                    chain = self.__voice_chain(first, with_backup)
                    audio_file, speaker = self.__speak_with_chain(chain,
                        lambda tts: self._speak_as_character(tts, character_to_talk, text, synth_options, content.voice_text))
                    if character_to_talk.name not in self.__logged_tts_characters: # once per NPC per response
                        self.__log_voice(character_to_talk.name, chain, speaker)
                        self.__logged_tts_characters.add(character_to_talk.name)
            except Exception as e:
                # The line shows with no voice and the conversation goes on, instead of ending over one line
                utils.play_error_sound()
                try:
                    silent_file, seconds = self.silent_line(content.text)
                except Exception as silent_error:
                    # Without a sound file the game would play an old line in its place, so the conversation ends, as it did before
                    error_text = f"Text-to-Speech Error: {e}"
                    voices_log.error(f"{error_text}. The silent stand-in line couldn't be made either ({silent_error}), so the conversation ends.")
                    return Sentence(SentenceContent(character_to_talk, text, content.sentence_type, True), "", 0, error_text)
                voices_log.error(f"Text-to-Speech Error: {e}. The line shows without a voice.")
                return Sentence(SentenceContent(character_to_talk, text, content.sentence_type, content.is_system_generated_sentence, content.actions), silent_file, seconds)
            self.__is_first_sentence = False
            try:
                duration = utils.get_audio_duration(audio_file)
            except (FileNotFoundError, wave.Error) as e:
                voices_log.error(f"Could not get audio duration for {audio_file}: {e}")
                # Return sentence with zero duration so conversation can continue
                return Sentence(SentenceContent(character_to_talk, text, content.sentence_type, content.is_system_generated_sentence, content.actions), audio_file, 0)
            
            return Sentence(SentenceContent(character_to_talk, text, content.sentence_type, content.is_system_generated_sentence, content.actions), audio_file, duration)

    @utils.time_it
    def _queue_parsed_sentence(self, parsed_sentence: SentenceContent, drop_buffer: drop_last_sentences_buffer, blocking_queue: SentenceQueue) -> None:
        """Speech and narration go through TTS. Private thoughts are stored for the next request and never voiced."""
        if parsed_sentence.sentence_type == SentenceTypeEnum.THOUGHT:
            if parsed_sentence.text.strip():
                blocking_queue.put(Sentence(parsed_sentence, "", 0))
            return
        if self.__config.narration_handling == NarrationHandlingEnum.CUT_NARRATIONS and parsed_sentence.sentence_type == SentenceTypeEnum.NARRATION:
            return
        if not self.has_words(parsed_sentence.text):
            # "..." or "—": nothing to say, and a voice service can't speak it (Piper waits for a sound that never comes). Its actions still go to the game
            voices_log.debug(f"Skipping a line with no words: '{parsed_sentence.text.strip()}'")
            if not parsed_sentence.actions:
                return
            parsed_sentence = SentenceContent(parsed_sentence.speaker, "", parsed_sentence.sentence_type, True, parsed_sentence.actions)
        ready_sentence = drop_buffer.push(parsed_sentence)
        if ready_sentence:
            blocking_queue.put(self.generate_sentence(ready_sentence))

    def _parse_parser_chain(self, current_sentence: str, parser_chain: list[output_parser], settings: sentence_generation_settings, pending_sentence: SentenceContent | None, accumulator: sentence_accumulator, drop_buffer: drop_last_sentences_buffer, blocking_queue: SentenceQueue) -> tuple[SentenceContent | None, SentenceContent | None, bool]:
        """Parse one accumulator chunk. A remainder after a cut is parsed immediately so a thought marker is not left unspoken."""
        parsed_sentence: SentenceContent | None = None
        while current_sentence and current_sentence.strip():
            parsed_sentence = None
            started_len = len(current_sentence)
            for parser in parser_chain:
                if not parsed_sentence:
                    parsed_sentence, current_sentence = parser.cut_sentence(current_sentence, settings)
                # Drop a duplicate thought before the short-sentence merger can glue it onto the first thought.
                if parsed_sentence and parsed_sentence.sentence_type == SentenceTypeEnum.THOUGHT and settings.suppress_thought:
                    parsed_sentence = None
                    break
                if parsed_sentence:
                    parsed_sentence, pending_sentence = parser.modify_sentence_content(parsed_sentence, pending_sentence, settings)
                if settings.stop_generation:
                    break
            if parsed_sentence:
                self._queue_parsed_sentence(parsed_sentence, drop_buffer, blocking_queue)
                parsed_sentence = None
            if settings.stop_generation:
                return pending_sentence, None, True
            if not current_sentence or not str(current_sentence).strip() or len(current_sentence) >= started_len:
                if current_sentence and str(current_sentence).strip():
                    accumulator.refuse(current_sentence)
                break
        return pending_sentence, parsed_sentence, False

    def generate_response(self, messages: message_thread, characters: Characters, blocking_queue: SentenceQueue, actions: list[Action], single_speaker: Character | None = None,
                          tool_request: ToolRequest | None = None) -> bool:
        """Starts generating responses by the LLM for the current state of the input messages

        Args:
            messages (message_thread): _description_
            characters (Characters): _description_
            blocking_queue (SentenceQueue): _description_
            actions (list[Action]): the basic actions the NPC can start a line with
            single_speaker (Character | None): If set, only this character speaks. Generation stops when the LLM switches to another character.
            tool_request (ToolRequest | None): Advanced Actions: the actions the AI model can pick with their details

        Returns:
            bool: True if the NPC picked an action that answers back (e.g. CheckDirections): the reply has not ended, and goes on once the game's
                answer has arrived. Until then, nothing more is generated for it
        """
        if(not characters.last_added_character):
            return False
        self.__is_generating = True

        return asyncio.run(self.process_response(single_speaker or characters.last_added_character, blocking_queue, messages, characters, actions, single_speaker is not None,
                                                 tool_request))
    
    @utils.time_it
    def stop_generation(self):
        """Stops the current generation and only returns once this stop has been successful
        """
        self.__stop_generation.set()
        while self.__is_generating:
            time.sleep(0.01)
        self.__stop_generation.clear()
        return

    def __send_picked_actions(self, tool_calls: list[dict], speaker: Character, characters: Characters, tool_request: ToolRequest, blocking_queue: SentenceQueue,
                              tools: list[dict]) -> tuple[list[tuple[Character, dict]], bool]:
        """Advanced Actions: the actions the AI model picked go to the game, as a sentence without a line for each NPC who does some

        Args:
            speaker (Character): who does them, unless one reply speaks for several NPCs: then each action names who does it
            tools (list[dict]): the tools sent: an action whose tool wasn't sent (Look without a working Vision) does nothing

        Returns:
            tuple[list[tuple[Character, dict]], bool]: the actions sent with who does each, and whether one of them answers back (the reply
                waits for the game's answer)
        """
        sent_names = {t['function']['name'] for t in tools}
        tool_calls = [c for c in tool_calls if c.get('function', {}).get('name') in sent_names]
        picks = FunctionManager.read_tool_calls(tool_calls, speaker, characters, tool_request.game, tool_request.actions, tool_request.include_player,
                                                tool_request.free_places, tool_request.several_speakers)
        for doer, action in picks:
            if action.get('identifier') == LOOK:
                # Not sent to the game: the reply is asked for again with a screenshot (see process_response)
                actions_log.info(f"{doer.name} looks around")
                self.__look_requested = True
                self.__looker = doer
        picks = [(doer, action) for doer, action in picks if action.get('identifier') != LOOK and not self.__repeats_last_reply(doer, action, characters)]
        if not picks:
            return [], False
        actions_by_doer: dict[str, tuple[Character, list[dict]]] = {}
        for doer, action in picks:
            actions_log.info(f"Action: {describe_action(action)} ({doer.name})")
            actions_by_doer.setdefault(doer.name, (doer, []))[1].append(action)
        for doer, actions in actions_by_doer.values():
            blocking_queue.put(Sentence(SentenceContent(doer, "", SentenceTypeEnum.SPEECH, True, actions), "", 0))
        return picks, FunctionManager.any_action_requires_response([action for _, action in picks])

    @staticmethod
    def __repeats_last_reply(doer: Character, action: dict, characters: Characters) -> bool:
        """The NPC already did exactly this in their previous reply. The model doesn't see what it picked before, so it may pick the same
        again with each reply (opening the trade menu again and again). Asked for again after another reply, it is done again"""
        if FunctionManager._actions.get(action.get('identifier', ''), {}).get('allow_repeat', False):
            return False # Emote, MoveTo
        if action not in characters.get_last_reply_actions(doer.name):
            return False
        actions_log.info(f"{doer.name} already did {describe_action(action)} in their last reply. Not done again")
        return True

    def __pick_actions_with_own_model(self, messages: message_thread, speaker: Character, characters: Characters, tool_request: ToolRequest,
                                      tools: list[dict]) -> list[dict]:
        """Separate Model for Advanced Actions: that model picks the speaker's actions, before the speaker's own model writes the line. When
        one reply speaks for several NPCs, it picks for each of them"""
        client = self.__get_advanced_actions_client()
        if client is None or not tools:
            return []
        name = speaker.name
        if tool_request.several_speakers:
            name = join_names([c.name for c in characters.get_all_characters() if not c.is_player_character] or [speaker.name], "or")
        try:
            prompt_text = PromptDefinitions.apply_prompt_conditions("advanced_actions_prompt", self.__config.advanced_actions_prompt, None)
        except PromptConditionError as e:
            actions_log.error(f"{e} No actions are picked. Fix the Advanced Actions Prompt.")
            return []
        prompt = label_prompt(prompt_text.replace("{game}", self.__config.game.display_name).replace("{name}", name),
                              self.__config.prompt_profile_manager, "advanced_actions_prompt", speaker=name)
        actions_log.debug(f"The Advanced Actions model {client.model_name} picks {name}'s actions...")
        return client.request_tool_calls(messages.copy_with_system_message(prompt), tools, topic_log=get_topic_logger(LogTopic.ACTIONS))

    def __get_advanced_actions_client(self) -> AIClient | None:
        config = self.__config
        try:
            profile = ModelProfileManager().select_profile(config.advanced_actions_llm_api, config.advanced_actions_llm, random_enabled=True) \
                if config.apply_profile_advanced_actions else None
            selection = LLMSelection(
                service=config.advanced_actions_llm_api,
                model=config.advanced_actions_llm,
                parameters=profile.parameters.copy() if profile else (config.advanced_actions_llm_params or {}),
                token_count=config.advanced_actions_custom_token_count,
                from_profile=profile is not None
            )
            return self._get_or_create_random_client(selection, player2.ACTIONS)
        except Exception as e:
            actions_log.error(f"Could not use the Advanced Actions model {config.advanced_actions_llm_api}/{config.advanced_actions_llm}: {e}")
            return None

    async def __unless_stopped(self, call: Callable[[], Any], stopped_result: Any) -> Any:
        """Runs a call that waits for an AI model without streaming. When generation is stopped meanwhile, returns stopped_result
        right away: the call goes on in its own thread, and what it returns is thrown away"""
        task = asyncio.ensure_future(asyncio.to_thread(call))
        while not task.done():
            if self.__stop_generation.is_set():
                task.add_done_callback(lambda t: None if t.cancelled() else t.exception()) # Its error, if any, was logged by the call
                return stopped_result
            await asyncio.wait({task}, timeout=0.05)
        return task.result()

    async def __until_stopped(self, stream: AsyncGenerator[str | None, None]) -> AsyncGenerator[str | None, None]:
        """Passes the stream on until generation is stopped, also while still waiting for the LLM to answer. Closes the stream when done"""
        iterator = stream.__aiter__()
        try:
            while True:
                next_content = asyncio.ensure_future(iterator.__anext__())
                while not next_content.done():
                    if self.__stop_generation.is_set():
                        next_content.cancel()
                        await asyncio.wait({next_content}) # Lets the stream close its connection
                        return
                    await asyncio.wait({next_content}, timeout=0.05)
                try:
                    content = next_content.result()
                except StopAsyncIteration:
                    return
                yield content
        finally:
            # A reply left before its end (the line was cut short, or the NPC used Look) still holds its client until its stream is
            # closed. Left to the garbage collector, a Look asking the same client again right away would wait for it forever
            close = getattr(stream, "aclose", None)
            if close:
                await close()

    @utils.time_it
    async def process_response(self, active_character: Character, blocking_queue: SentenceQueue, messages : message_thread, characters: Characters, actions: list[Action], lock_speaker: bool = False,
                               tool_request: ToolRequest | None = None) -> bool:
        """Stream response from LLM one sentence at a time. Returns True if the reply waits for the game's answer to an action (see generate_response)"""

        raw_response: str = ''  # Track the raw response
        first_token = True
        turn_started_at = time.time()
        first_reply_seconds: float | None = None
        self.__voice_seconds = 0.0
        parsed_sentence: SentenceContent | None = None
        pending_sentence: SentenceContent | None = None
        self.__is_first_sentence = True
        is_multi_npc = characters.contains_multiple_npcs()
        max_response_sentences = self.__config.max_response_sentences_single if (not is_multi_npc or lock_speaker) else self.__config.max_response_sentences_multi
        drop_last_count = self.__config.drop_last_sentences_single if (not is_multi_npc or lock_speaker) else 0
        drop_buffer = drop_last_sentences_buffer(drop_last_count)
        max_retries = 5
        retries = 0
        # Show: the player showed the NPCs a picture with the line they reply to. It goes with this reply, also with Vision off
        shown = messages.shown_picture() if isinstance(messages, message_thread) else None
        picture_client = self.__picture_client() if shown else None
        showing = bool(shown and picture_client)
        picture_dropped = False # The model failed with the shown picture: asked again without any picture
        if showing:
            messages = messages.copy_with([]) # Only for this reply's requests: they send the shown picture, not a new one
            messages.vision_capture = shown
        # Look needs Vision working. Without it, an NPC starting its line with "Look:" just says the line, and the model doesn't get the tool.
        # Not needed when the player showed a picture: the NPC sees it already
        can_see = bool(self.__config.vision_enabled and self.__vision_client) and not showing
        look_tool = FunctionManager._actions.get(LOOK, {}).get('name', 'Look')
        if not can_see and any(a.identifier == LOOK for a in actions):
            actions = [a for a in actions if a.identifier != LOOK]
        tools = [t for t in (tool_request.tools if tool_request else []) if can_see or t['function']['name'] != look_tool]
        blocking_queue = _RecordingQueue(blocking_queue) # Look: what this reply has already said

        # Sounds and directions ([laugh], [say angrily]): while an NPC here speaks with a voice service that takes them,
        # square brackets hold those, not narration. They are taken out of every sentence's text and only reach that service
        tags_parser = voice_tags_parser(lambda speaker: voice_tags.tags_for(self.__config, speaker))             if voice_tags.conditions_for(self.__config, characters.get_all_characters()) else None
        narration_start, narration_end = self.__config.narration_start_indicators, self.__config.narration_end_indicators
        if tags_parser:
            narration_start = [c for c in narration_start if c != "["]
            narration_end = [c for c in narration_end if c != "]"]
        parser_chain: list[output_parser] = [
            thought_parser([active_character] if lock_speaker else characters.get_all_characters()),
            change_character_parser(characters, active_character if lock_speaker else None)]
        if self.__config.narration_handling != NarrationHandlingEnum.DEACTIVATE_HANDLING_OF_NARRATIONS:
            parser_chain.append(narration_parser(narration_start, narration_end, 
                                                 self.__config.speech_start_indicators, self.__config.speech_end_indicators))
        parser_chain.append(sentence_end_parser(keep_square_brackets=tags_parser is not None))
        if tags_parser:
            parser_chain.append(tags_parser)
        parser_chain.extend([
            actions_parser(actions, getattr(self.__config, 'all_actions', None), characters),
            sentence_length_parser(self.__config.number_words_tts),
            max_count_sentences_parser(
                max_response_sentences,
                not characters.contains_player_character(),
                getattr(self.__config, "read_thoughts_after_sentence_cap", False),
            )
        ])

        cut_indicators: set[str] = set()
        for parser in parser_chain:
            indicators = parser.get_cut_indicators()
            for i in indicators:
                cut_indicators.add(i)
        accumulator: sentence_accumulator = sentence_accumulator(list(cut_indicators), keep_square_brackets=tags_parser is not None)

        # Reset TTS logging tracking for new response
        self.__logged_tts_characters.clear()

        settings: sentence_generation_settings = sentence_generation_settings(active_character)
        awaits_answer = False # An action the NPC picked answers back: the reply goes on once the game's answer has arrived
        request_messages = messages # Changes for the second request, when the model only picked actions
        stream_tools: list[dict] | None = None # Advanced Actions: sent with the request, so the NPC's own model picks the actions
        # The actions the model picked, with who does each. If it wrote no line, it is asked again for one, without the tools, told what they do
        picked: list[tuple[Character, dict]] = []
        # The model picked actions, even ones that can't be done (someone not nearby) or were just done: without a line, it is asked again too
        tried_actions = False
        # Look: where it is offered, the NPC only gets a screenshot once it uses Look. Then the reply is asked for again, with one
        look_offered = can_see and (any(a.identifier == LOOK for a in actions) or any(t['function']['name'] == look_tool for t in tools))
        looking = False
        self.__look_requested = False
        self.__looker = active_character
        # Only one person speaks, and the model began with someone else's line before writing any of theirs: asked again once, told whose line it is
        asked_again_for_speaker = False
        if tool_request:
            if getattr(self.__config, "advanced_actions_own_model", False) is True:
                own_model_picks = await self.__unless_stopped(
                    lambda: self.__pick_actions_with_own_model(messages, active_character, characters, tool_request, tools), [])
                if own_model_picks:
                    picked, awaits_answer = self.__send_picked_actions(own_model_picks, active_character, characters, tool_request, blocking_queue, tools)
                    looking = self.__look_requested # The screenshot comes with the line's request right away
                    settings.looked = looking
                    if picked:
                        request_messages = messages.copy_with([action_note(self.__config, picked)]) # The line fits what the NPCs do
            else:
                stream_tools = tools or None
        try:
            current_sentence: str = ''
            # llm_logged = False  # Track if we've logged the LLM model for this response
            # Choose per-request pool clients once per request (outside retry loop).
            # Sequential pools take priority over random pools.
            selected_client_for_request: AIClient | None = None
            selected_multi_client_for_request: AIClient | None = None
            use_sequential = False
            used_fallback = False

            selector: RandomLLMSelector = getattr(self, "_ChatManager__random_selector", None) or RandomLLMSelector()
            self.__random_selector = selector
            sequential_selector: SequentialLLMSelector = getattr(self, "_ChatManager__sequential_selector", None) or SequentialLLMSelector()
            self.__sequential_selector = sequential_selector

            sequential_enabled = (
                (not is_multi_npc and getattr(self.__config, "sequential_llm_one_on_one_per_request_enabled", False))
                or (is_multi_npc and getattr(self.__config, "sequential_llm_multi_npc_per_request_enabled", False))
            )
            if sequential_enabled:
                try:
                    sequential_client = self._select_next_sequential_client(is_multi_npc)
                    if sequential_client is not None:
                        use_sequential = True
                        if is_multi_npc:
                            selected_multi_client_for_request = sequential_client
                        else:
                            selected_client_for_request = sequential_client
                except Exception as e:
                    models_and_profiles_log.error(f"Per-request sequential LLM selection failed, falling back to random/default client: {e}")

            if not use_sequential:
                # Handle one-on-one per-request randomization
                if (not is_multi_npc) and (hasattr(self.__config, 'random_llm_one_on_one_per_request_enabled') and self.__config.random_llm_one_on_one_per_request_enabled):
                    try:
                        selection = selector.select_random_llm_from_one_on_one_pool(
                            config=self.__config,
                            fallback_service=self.__config.llm_api,
                            fallback_model=self.__config.llm,
                            fallback_params=self.__config.llm_params or {},
                            fallback_token_count=self.__config.custom_token_count
                        )
                        if selection is not None:
                            profile_status = "with profile" if selection.from_profile else "without profile"
                            selected_client_for_request = self._get_client_for_pool_selection(selection, False)
                            models_and_profiles_log.info(f"Using per-request randomly selected LLM for one-on-one: {selection.service}/{selection.model} ({profile_status})")
                    except Exception as e:
                        models_and_profiles_log.error(f"Per-request random LLM selection failed, falling back to configured/default client: {e}")
                        selected_client_for_request = None

                # Handle multi-NPC per-request randomization
                elif is_multi_npc and (hasattr(self.__config, 'random_llm_multi_npc_per_request_enabled') and self.__config.random_llm_multi_npc_per_request_enabled):
                    try:
                        selection_multi = selector.select_random_llm_from_multi_npc_pool(
                            config=self.__config,
                            fallback_service=self.__config.multi_npc_llm_api,
                            fallback_model=self.__config.multi_npc_llm,
                            fallback_params=self.__config.multi_npc_llm_params or {},
                            fallback_token_count=self.__config.multi_npc_custom_token_count
                        )
                        if selection_multi is not None:
                            profile_status = "with profile" if selection_multi.from_profile else "without profile"
                            selected_multi_client_for_request = self._get_client_for_pool_selection(selection_multi, True)
                            models_and_profiles_log.info(f"Using per-request randomly selected LLM for multi-NPC: {selection_multi.service}/{selection_multi.model} ({profile_status})")
                    except Exception as e:
                        models_and_profiles_log.error(f"Per-request random LLM selection for multi-NPC failed, falling back to multi-NPC configured/default client: {e}")
                        selected_multi_client_for_request = None

            while retries < max_retries and not awaits_answer:
                try:
                    start_time = time.time()
                    # Select client based on conversation type and per-request selections
                    last_used_client: AIClient = self.__client
                    if is_multi_npc:
                        # Multi-NPC conversation: use per-request random client (if any), otherwise per-conversation multi-NPC client, else default
                        if selected_multi_client_for_request is not None:
                            current_client = selected_multi_client_for_request
                        elif self.__multi_npc_client:
                            current_client = self.__multi_npc_client
                        else:
                            # Fallback: use primary client if no multi-NPC client set
                            current_client = self.__client
                    else:
                        # One-on-one conversation: use selected random client (if any), otherwise per-character override, else default
                        if selected_client_for_request is not None:
                            current_client = selected_client_for_request
                        else:
                            per_char_client = self._get_per_character_client(active_character)
                            current_client = per_char_client if per_char_client != self.__client else self.__client

                    # Per-request random-model selection already chose its profile. All
                    # other conversation paths choose a profile here, once per LLM request.
                    if is_multi_npc and selected_multi_client_for_request is None:
                        current_client = self.get_profile_client_for_request(
                            current_client,
                            self.__config.multi_npc_llm_params or {},
                            self.__config.multi_npc_custom_token_count,
                            self.__config.apply_profile_multi_npc
                        )
                    elif not is_multi_npc and selected_client_for_request is None:
                        current_client = self.get_profile_client_for_request(
                            current_client,
                            self.__config.llm_params or {},
                            self.__config.custom_token_count,
                            self.__config.apply_profile_one_on_one
                        )
                    # Track last used client for logging/token counting
                    last_used_client = current_client

                    # Ensure vision client is available and up to date on the selected client
                    if not picture_dropped and (showing or (self.__config.vision_enabled and self.__vision_client)):
                        try:
                            # Show: the shown picture. Otherwise, where Look is offered, only once the NPC used it
                            image_client = picture_client if showing else (self.__vision_client if (looking or not look_offered) else None)
                            existing_image_client = getattr(current_client, '_image_client', None)
                            if existing_image_client is not image_client:
                                current_client._image_client = image_client
                        except Exception as e:
                            log.warning(f"Could not attach vision client to selected LLM client: {e}")
                    elif getattr(current_client, '_image_client', None) is not None:
                        current_client._image_client = None # A picture shown before isn't sent again, nor one the model failed with
                    # Log which LLM model is being used
                    if hasattr(current_client, 'model_name'):
                        log.info(f"[LLM: {current_client.model_name}]")
                    else:
                        log.info(f"[LLM: {type(current_client).__name__}]")
                    tool_argument = {"tools": stream_tools} if stream_tools else {} # Only when there are some: a client without them takes no tools
                    # The model sends the actions it picked after its text. When the line is cut short (Max Sentences per Response, or the model
                    # speaking for someone else), the rest is still read, without being said, so they aren't lost
                    reading_for_actions = False
                    reply_stream = self.__until_stopped(current_client.streaming_call(messages=request_messages, is_multi_npc=is_multi_npc, response_started_at=start_time, **tool_argument))
                    async for content in reply_stream:
                        if self.__stop_generation.is_set():
                            break
                        if not content:
                            continue
                        if isinstance(content, ToolCalls):
                            if tool_request:
                                tried_actions = True
                                sent, awaits_answer = self.__send_picked_actions(content, settings.current_speaker or active_character, characters, tool_request,
                                                                                 blocking_queue, stream_tools or [])
                                picked.extend(sent)
                            continue
                        if reading_for_actions:
                            continue

                        if first_token:
                            first_reply_seconds = time.time() - start_time
                            log.info(f"LLM took {round(first_reply_seconds, 5)} seconds to respond")
                            first_token = False
                        
                        raw_response += content
                        accumulator.accumulate(content)
                        while accumulator.has_next_sentence():
                            current_sentence = accumulator.get_next_sentence()
                            pending_sentence, parsed_sentence, stopped = self._parse_parser_chain(
                                current_sentence, parser_chain, settings, pending_sentence, accumulator, drop_buffer, blocking_queue
                            )
                            if stopped:
                                break
                        if settings.stop_generation:
                            # Not after a switch to someone else: what follows is their text, so the actions picked after it would be theirs too
                            if stream_tools and not settings.vision_requested and not settings.switched_away:
                                actions_log.debug("The line ends here. Reading the rest of the reply for the actions the model picked")
                                reading_for_actions = True
                                continue
                            break
                    await reply_stream.aclose() # Frees the client right away: a Look asks it again next
                    if settings.switched_away and lock_speaker and not asked_again_for_speaker and not self.__stop_generation.is_set()                             and not any(s.text.strip() for s in blocking_queue.sentences) and not pending_sentence and not drop_buffer.is_holding():
                        log.info(f"{active_character.name}'s line is asked for again: the model wrote someone else's instead ({raw_response.strip()[:80]})")
                        asked_again_for_speaker = True
                        settings.stop_generation = False
                        settings.switched_away = False
                        settings.current_speaker = active_character
                        settings.sentence_type = settings.unmarked_text
                        settings.current_text_state = MarkedTextStateEnum.UNMARKED
                        accumulator = sentence_accumulator(list(cut_indicators), keep_square_brackets=tags_parser is not None)
                        raw_response = ""
                        request_messages = request_messages.copy_with([UserMessage(self.__config, f"({active_character.name} speaks next.)", "", True)])
                        first_token = True
                        continue
                    # Not once the line was cut short: the reply is over
                    if (settings.vision_requested or self.__look_requested) and look_offered and not looking and not awaits_answer and not self.__stop_generation.is_set() \
                            and not reading_for_actions:
                        # The NPC used Look: asked again, with a screenshot of what the player sees. What it wrote after "Look:" is thrown away.
                        # What the reply said before goes with it, so it goes on from there
                        looker = settings.current_speaker if settings.vision_requested and settings.current_speaker else self.__looker
                        looking = True
                        settings.looked = True
                        settings.vision_requested = False
                        settings.stop_generation = False
                        accumulator = sentence_accumulator(list(cut_indicators), keep_square_brackets=tags_parser is not None)
                        said =blocking_queue.sentences + ([Sentence(pending_sentence, "", 0)] if pending_sentence else [])
                        request_messages = messages.copy_with(look_messages(self.__config, looker, said, is_multi_npc and not lock_speaker)
                                                              + ([action_note(self.__config, picked)] if picked else []))
                        stream_tools = None
                        first_token = True
                        continue
                    if tried_actions and stream_tools and not raw_response.strip() and not awaits_answer and not self.__stop_generation.is_set() and not settings.stop_generation:
                        # Models tend to either write a line or pick actions, so it is asked again for the line, now knowing what the NPC does.
                        # Also when none of them could be done: otherwise the NPC would say nothing, and their turn would be gone
                        if picked:
                            actions_log.debug(f"The model only picked actions. Asking it again for {active_character.name}'s line")
                        else:
                            actions_log.debug(f"The model only picked actions that weren't done. Asking it again for {active_character.name}'s line")
                        request_messages = messages.copy_with([action_note(self.__config, picked)] if picked else [])
                        stream_tools = None
                        first_token = True
                        continue
                    break #if the streaming_call() completed without exception, break the while loop
                            
                except FirstTokenTimeout as e:
                    utils.play_error_sound()
                    log.error(f"LLM API Error: {e}")
                    # Too slow is no answer either: the Fallback Model gets one try before the NPC gives up. Not when the reply already said
                    # something, or it would be said twice
                    fallback_client = None if used_fallback or raw_response.strip() or self.__stop_generation.is_set() else self._get_fallback_client()
                    if fallback_client is not None:
                        used_fallback = True
                        if is_multi_npc:
                            selected_multi_client_for_request = fallback_client
                        else:
                            selected_client_for_request = fallback_client
                        first_token = True
                        log.info(f"Asking the Fallback model {self.__config.fallback_llm_api}/{self.__config.fallback_llm} instead")
                        continue
                    error_response = "I can't find the right words at the moment."
                    new_sentence = self.generate_sentence(SentenceContent(active_character, error_response, SentenceTypeEnum.SPEECH, True))
                    blocking_queue.put(new_sentence)
                    break
                except ProviderError:
                    if showing and not used_fallback:
                        # Maybe the model can't read pictures, or it failed for another reason: asked again without it before the Fallback Model.
                        # The error sound was played already
                        log.warning(f"The request with the picture the player showed (Show) failed, so it is sent again without the picture. "
                                        f"If the model can't read pictures, pick one that does, or set up a Custom Vision Model in the Vision settings")
                        showing = False
                        picture_dropped = True
                        continue
                    fallback_client = None if used_fallback else self._get_fallback_client()
                    if fallback_client is None:
                        break # Already logged by the client. The reply stays empty
                    used_fallback = True
                    if is_multi_npc:
                        selected_multi_client_for_request = fallback_client
                    else:
                        selected_client_for_request = fallback_client
                    log.info(f"Asking the Fallback model {self.__config.fallback_llm_api}/{self.__config.fallback_llm} instead")
                except Exception as e:
                    retries += 1
                    utils.play_error_sound()
                    log.error(f"LLM API Error: {e}")

                    if use_sequential and retries < max_retries:
                        models_and_profiles_log.warning("Sequential LLM failed; skipping to the next model in the pool")
                        sequential_client = self._select_next_sequential_client(is_multi_npc)
                        if sequential_client is not None:
                            if is_multi_npc:
                                selected_multi_client_for_request = sequential_client
                            else:
                                selected_client_for_request = sequential_client
                            continue

                    error_response = "I can't find the right words at the moment."
                    new_sentence = self.generate_sentence(SentenceContent(active_character, error_response, SentenceTypeEnum.SPEECH, True))
                    blocking_queue.put(new_sentence)
                    if new_sentence.error_message: # If the error message itself has an error, just give up
                        break
                    
                    if retries >= max_retries:
                        log.info(f"Max retries reached ({retries}).")
                        break
                    
                    log.info('Retrying connection to API...')
                    time.sleep(5)

        except Exception as e:
            utils.play_error_sound()
            if isinstance(e, APIConnectionError):
                if (hasattr(e, 'code')) and (e.code in [401, 'invalid_api_key']): # incorrect API key
                    log.error(f"Invalid API key. Please ensure you have selected the right model for your service (OpenAI / OpenRouter) via the 'model' setting in MantellaSoftware/config.ini. If you are instead trying to connect to a local model, please ensure the service is running.")
                elif isinstance(e, UnboundLocalError):
                    log.error('No voice file generated for voice line. Please check your TTS service for errors. The reason for this error is often because a voice model could not be found.')
                else:
                    log.error(f"LLM API Error: {e}")
            else:
                log.error(f"LLM API Error: {e}")
        finally:
            # Stopped from outside (interrupted, ended, or the player spoke): what is left is thrown away, so it isn't voiced first.
            # Whoever stopped it waits for this, and clears the queue after
            stopped = self.__stop_generation.is_set()
            # Handle any remaining content
            if parsed_sentence and not stopped:
                self._queue_parsed_sentence(parsed_sentence, drop_buffer, blocking_queue)

            # Flush any trailing text that never reached a sentence-ending character.
            # Run it through the parser chain when it still contains a thought marker
            # so the marker is not spoken.
            if not settings.stop_generation and not stopped:
                leftover = accumulator.flush_remaining()
                if leftover and leftover.strip():
                    if "<<thought" in leftover.lower():
                        if pending_sentence:
                            self._queue_parsed_sentence(pending_sentence, drop_buffer, blocking_queue)
                            pending_sentence = None
                        pending_sentence, _, _ = self._parse_parser_chain(
                            leftover, parser_chain, settings, pending_sentence, accumulator, drop_buffer, blocking_queue
                        )
                    else:
                        final_sentence: SentenceContent | None = SentenceContent(
                            settings.current_speaker,
                            leftover,
                            settings.sentence_type,
                            False,
                        )
                        if tags_parser: # its sounds and directions too, or nothing when it is only those
                            final_sentence, _ = tags_parser.modify_sentence_content(final_sentence, None, settings)
                        if final_sentence is None:
                            pass
                        elif pending_sentence and pending_sentence.speaker == settings.current_speaker and pending_sentence.sentence_type == settings.sentence_type:
                            pending_sentence.append_other_sentence_content(final_sentence.text, [], final_sentence.voice_text)
                        else:
                            if pending_sentence:
                                self._queue_parsed_sentence(pending_sentence, drop_buffer, blocking_queue)
                                pending_sentence = None
                            self._queue_parsed_sentence(final_sentence, drop_buffer, blocking_queue)

            if pending_sentence and not stopped:
                self._queue_parsed_sentence(pending_sentence, drop_buffer, blocking_queue)
            for remaining_sentence in ([] if stopped else drop_buffer.flush()):
                blocking_queue.put(self.generate_sentence(remaining_sentence))
            raw_reply_text = None # Logged after the reply's last line, see Conversation.retrieve_sentence_from_queue
            if raw_reply_log.isEnabledFor(logging.INFO):
                try:
                    token_counter_client = last_used_client if 'last_used_client' in locals() and last_used_client else self.__client
                    raw_reply_text = f"Full raw response ({token_counter_client.get_count_tokens(raw_response)} tokens): {raw_response.strip()}"
                except Exception:
                    raw_reply_text = f"Full raw response: {raw_response.strip()}"
            if tool_request:
                # What each NPC who spoke or acted did in this reply, so the same isn't done again in their next one. Not for the line after
                # an answer, which can't pick actions: it is part of the same reply
                done: dict[str, list[dict]] = {}
                for sentence in blocking_queue.sentences:
                    if sentence and sentence.speaker and not sentence.speaker.is_player_character:
                        done.setdefault(sentence.speaker.name, [])
                for doer, action in picked:
                    done.setdefault(doer.name, []).append(action)
                characters.set_last_reply_actions(done)
            if awaits_answer and not self.__stop_generation.is_set():
                # The reply goes on with the game's answer: it has not ended yet
                actions_log.debug(f"{active_character.name}'s reply waits for the game's answer to the action")
                if raw_reply_text:
                    log_raw_reply(raw_reply_text)
            else:
                awaits_answer = False
                blocking_queue.is_more_to_come = False
                # This sentence is required to make sure there is one in case the game is already waiting for it
                # before the ChatManager realises there is not another message coming from the LLM
                end_of_reply = Sentence(SentenceContent(active_character,"",SentenceTypeEnum.SPEECH, True),"",0)
                end_of_reply.raw_reply_log = raw_reply_text
                blocking_queue.put(end_of_reply)
            if not stopped and first_reply_seconds is not None:
                # The AI and the voice overlap: the voice starts on the first sentence while the rest is still streaming
                timings_log.info(f"{active_character.name}'s reply took {time.time() - turn_started_at:.2f} s in total: "
                                 f"AI {first_reply_seconds:.2f} s until its first words, voice {self.__voice_seconds:.2f} s")
            self.__is_generating = False
        return awaits_answer