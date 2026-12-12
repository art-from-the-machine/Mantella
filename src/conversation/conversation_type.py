from abc import ABC, abstractmethod
from src.config.config_loader import ConfigLoader
from src.config.definitions.game_definitions import GameEnum
from src.prompt_profile_manager import PromptSectionError
from src.character_manager import Character
from src.llm.message_thread import message_thread
from src.conversation.context import context as Context
from src.llm.messages import UserMessage
from src.actions.action_rules import actions_for, tool_actions_for
from src.config.definitions.action_definitions import DIRECTOR, GROUP, NPC_EVENT, ONE_ON_ONE, RADIANT, SHOUT
from src.conversation.action import Action
from src import utils
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

log = get_topic_logger(LogTopic.CONVERSATION)

class conversation_type(ABC):
    """Base class for different forms of conversations.
    """
    def __init__(self, config: ConfigLoader) -> None:
        super().__init__()
        self._config = config
    
    @abstractmethod
    def generate_prompt(self, context_for_conversation: Context, should_log: bool = False, messages_for_lorebook: message_thread | None = None) -> str:
        """Generates the text for the initial system_message. 

        Args:
            context_for_conversation (context): The context for the conversations. Provides tools to construct the prompt
            should_log (bool): Whether to log the generated prompt.

        Returns:
            str: the prompt as a text
        """
        pass

    @abstractmethod
    def adjust_existing_message_thread(self, prompt: str, message_thread_to_adjust: message_thread):
        """Adjusts a given message_thread to one needed for the conversation type

        Args:
            prompt (str): The new prompt to add
            message_thread_to_adjust (message_thread): The message_thread to adjust
        """
        pass
    
    def get_user_message(self, context_for_conversation: Context, messages: message_thread) -> UserMessage | None:
        """Gets the next user message for the conversation. Default implementation gets the input from the player

        Args:
            settings (context): the current context of the conversation
            stt (Transcriber): the transcriber to get the voice input
            messages (message_thread): the current messages of the conversation

        Returns:
            user_message: the text for the next user message
        """
        return None
    
    def should_end(self, context_for_conversation: Context, messages: message_thread) -> bool:
        """Called after a message has been generated. Allows the conversation_type to stop the conversation at any point

        Args:
            settings (context): the current context of the conversation
            messages (message_thread): the current messages of the conversation
            game_state (GameStateManager): the GameStateManager to make inquiries or send messages to Skyrim if needed

        Returns:
            bool: True if the conversation should end, False otherwise
        """
        return False

    def is_director_mode(self) -> bool:
        """True if the player directs the scene instead of taking part in it"""
        return False

    def action_kind(self) -> str:
        """Whose action switches apply (Conversation page, Actions section): the kind of conversation this is, however many people are in it"""
        return ONE_ON_ONE

    def npc_actions(self, context_for_conversation: Context) -> list[Action]:
        """The basic actions an NPC can take in this conversation. The prompt lists them, and only these are taken from an NPC's line"""
        return actions_for(self._config, self.action_kind())

    def tool_actions(self, context_for_conversation: Context) -> list[Action]:
        """With Advanced Actions on, the actions the AI model can pick with their details in this conversation. Empty while it is off"""
        return tool_actions_for(self._config, self.action_kind())

class pc_to_npc(conversation_type):
    """PC talks to a single NPC. The classic conversation"""
    def __init__(self, config: ConfigLoader) -> None:
        super().__init__(config)

    @utils.time_it
    def generate_prompt(self, context_for_conversation: Context, should_log: bool = False, messages_for_lorebook: message_thread | None = None) -> str:
        actions = self.npc_actions(context_for_conversation)
        if self._config.game.base_game == GameEnum.FALLOUT4:
            return context_for_conversation.generate_system_message(self._config.prompt, actions, should_log, messages_for_lorebook, None)
        if context_for_conversation.npc_initiative:
            return context_for_conversation.generate_system_message(self._config.npc_initiative_prompt, actions, should_log, messages_for_lorebook, "skyrim_npc_initiative_prompt",
                                                                    tools_offered=bool(self.tool_actions(context_for_conversation)))
        return context_for_conversation.generate_system_message(self._config.prompt, actions, should_log, messages_for_lorebook, "skyrim_prompt",
                                                                tools_offered=bool(self.tool_actions(context_for_conversation)))
    
    @utils.time_it
    def adjust_existing_message_thread(self, prompt: str, message_thread_to_adjust: message_thread):
        message_thread_to_adjust.modify_messages(prompt, multi_npc_conversation=False, remove_system_flagged_messages=True)
    
    @utils.time_it
    def get_user_message(self, context_for_conversation: Context, messages: message_thread) -> UserMessage | None:
        if len(messages) == 1 and context_for_conversation.npc_initiative:
            opener = self.__get_npc_initiative_opener(context_for_conversation)
            if opener:
                return opener
        if len(messages) == 1 and context_for_conversation.config.automatic_greeting:
            player_character: Character | None = context_for_conversation.npcs_in_conversation.get_player_character()
            if player_character:
                for actor in context_for_conversation.npcs_in_conversation.get_all_characters():
                    if not actor.is_player_character:
                        message = UserMessage(context_for_conversation.config, f"{context_for_conversation.language['hello']} {actor.name}.", player_character.name, True)
                        message.is_multi_npc_message = False
                        return message
            return None
        else:
            return super().get_user_message(context_for_conversation, messages)

    def __get_npc_initiative_opener(self, context_for_conversation: Context) -> UserMessage | None:
        """The narration that starts a conversation the NPC started. None if it can not be built"""
        player_character: Character | None = context_for_conversation.npcs_in_conversation.get_player_character()
        npcs = context_for_conversation.get_characters_excluding_player().get_all_characters()
        if not player_character or not npcs:
            return None
        try:
            text = self._config.prompt_profile_manager.resolve_prompt("skyrim_npc_initiative_opener", self._config.npc_initiative_opener)
        except PromptSectionError as e:
            log.error(str(e))
            log.error("NPC Initiative opener could not be built. Fix the active Skyrim NPC Initiative Opener prompt profile.")
            return None
        text = text.replace("{name}", npcs[0].name).replace("{player_name}", player_character.name)
        message = UserMessage(context_for_conversation.config, text, player_character.name, True)
        message.is_director_message = True # Narration, not something the player says
        message.is_multi_npc_message = False
        return message

class multi_npc(conversation_type):
    """Group conversation between the PC and multiple NPCs. With Director Mode on, also a directed conversation with only one NPC"""
    def __init__(self, config: ConfigLoader, can_direct: bool = True) -> None:
        """
        Args:
            can_direct (bool): False for a conversation an NPC started (NPC Initiative): the player always speaks in it, also with Director Mode on
        """
        super().__init__(config)
        self._can_direct = can_direct

    @staticmethod
    def is_director_enabled(config: ConfigLoader) -> bool:
        """Multi Conversation Director Mode is on. Skyrim only, as the director prompts only exist for Skyrim"""
        return bool(config.multi_conversation_director_mode) and config.game.base_game != GameEnum.FALLOUT4

    def is_director_mode(self) -> bool:
        """The player directs this conversation: Director Mode is on and an NPC didn't start it"""
        return self._can_direct and multi_npc.is_director_enabled(self._config)

    def action_kind(self) -> str:
        return DIRECTOR if self.is_director_mode() else GROUP

    @utils.time_it
    def generate_prompt(self, context_for_conversation: Context, should_log: bool = False, messages_for_lorebook: message_thread | None = None) -> str:
        actions = self.npc_actions(context_for_conversation)
        if self.is_director_mode():
            return context_for_conversation.generate_system_message(self._config.multi_npc_director_prompt, actions, should_log, messages_for_lorebook, "skyrim_multi_npc_director_prompt",
                                                                    conditions={"director"}, # The player isn't in the scene, for a player's own {if director} blocks
                                                                    tools_offered=bool(self.tool_actions(context_for_conversation)))
        prompt_type = None if self._config.game.base_game == GameEnum.FALLOUT4 else "skyrim_multi_npc_prompt"
        return context_for_conversation.generate_system_message(self._config.multi_npc_prompt, actions, should_log, messages_for_lorebook, prompt_type,
                                                                tools_offered=bool(self.tool_actions(context_for_conversation)))
    
    @utils.time_it
    def adjust_existing_message_thread(self, prompt: str, message_thread_to_adjust: message_thread):
        message_thread_to_adjust.modify_messages(prompt, True, True)

    @utils.time_it
    def get_user_message(self, context_for_conversation: Context, messages: message_thread) -> UserMessage | None:
        if self.is_director_mode():
            return None # The player is not part of the conversation, so there is no greeting from them
        if len(messages) == 1 and context_for_conversation.config.automatic_greeting:
            player_character: Character | None = context_for_conversation.npcs_in_conversation.get_player_character()
            if player_character:
                message = UserMessage(context_for_conversation.config, f"{context_for_conversation.language['hello']} {context_for_conversation.get_character_names_as_text(should_include_player=False)}.", player_character.name, True)
                message.is_multi_npc_message = True
                return message
            return None
        else:
            return super().get_user_message(context_for_conversation, messages)

class multi_npc_game_master(multi_npc):
    """Group conversation between the PC and multiple NPCs where a Game Master LLM decides who speaks next.
    Each NPC's reply is generated with a prompt that only contains that NPC. Skyrim only."""
    def __init__(self, config: ConfigLoader, can_direct: bool = True) -> None:
        super().__init__(config, can_direct)

    @staticmethod
    def is_enabled(config: ConfigLoader) -> bool:
        return config.multi_npc_game_master_mode and config.game.base_game != GameEnum.FALLOUT4

    @utils.time_it
    def generate_prompt(self, context_for_conversation: Context, should_log: bool = False, messages_for_lorebook: message_thread | None = None) -> str:
        # Never sent as is: each request builds its own prompt. Stored in the message thread, where its size
        # decides when the conversation is reloaded, so it should match the largest prompt that is sent.
        # Not logged: the Game Master logs each prompt when it is sent, so logging it here too would log it twice
        return self.generate_game_master_prompt(context_for_conversation, messages_for_lorebook)

    def prompt_conditions(self, context_for_conversation: Context, prompt_type: str) -> set[str]:
        """The conditions that are true for the conditional blocks of this prompt now ({if director}, {if shout}, ...).
        Each conversation type passes the situation as the player sees it, never how the code runs it

        Args:
            prompt_type (str): the prompt being built: the Game Master Prompt or the Game Master NPC Prompt. The Decision Nearby
                Criteria get theirs from Shout or the NPC Event (nearby_criteria)
        """
        return {"director"} if self.is_director_mode() else set()

    @utils.time_it
    def generate_npc_prompt(self, context_for_conversation: Context, speaker: Character, messages_for_lorebook: message_thread | None = None, should_log: bool = False) -> str:
        prompt_type = "skyrim_game_master_npc_prompt"
        return context_for_conversation.generate_system_message(self._config.game_master_npc_prompt, self.npc_actions(context_for_conversation), should_log,
                                                                messages_for_lorebook, prompt_type, focus_character=speaker,
                                                                conditions=self.prompt_conditions(context_for_conversation, prompt_type),
                                                                tools_offered=bool(self.tool_actions(context_for_conversation)))

    @utils.time_it
    def generate_game_master_prompt(self, context_for_conversation: Context, messages_for_lorebook: message_thread | None = None, should_log: bool = False) -> str:
        actions = self.npc_actions(context_for_conversation)
        prompt_type = "skyrim_game_master_prompt"
        return context_for_conversation.generate_system_message(self._config.game_master_prompt, actions, should_log, messages_for_lorebook, prompt_type,
                                                                conditions=self.prompt_conditions(context_for_conversation, prompt_type))

class npc_event(multi_npc_game_master):
    """An NPC Event acted out by its participants, with or without the player. Always runs with a Game Master,
    also when Game Master Mode is disabled. The player is a bystander until they join, after which it is a normal conversation. Skyrim only."""
    def __init__(self, config: ConfigLoader) -> None:
        super().__init__(config)

    @staticmethod
    def is_enabled(config: ConfigLoader) -> bool:
        return config.game.base_game != GameEnum.FALLOUT4

    def is_director_mode(self) -> bool:
        return False # The player watches. Once they join, it is a Shout conversation, which follows Director Mode

    def prompt_conditions(self, context_for_conversation: Context, prompt_type: str) -> set[str]:
        return {"npc_event"}

    def action_kind(self) -> str:
        return NPC_EVENT

    @utils.time_it
    def get_user_message(self, context_for_conversation: Context, messages: message_thread) -> UserMessage | None:
        return None # No greeting: the first speaker opens the scene from the event

class shout(multi_npc_game_master):
    """Shout: anyone near the player can answer them or join in. Always runs with a Game Master, also when Game Master Mode
    is disabled and when the player talks to only one NPC. The Game Master may pick someone nearby, who joins and speaks next.
    Follows Director Mode, also with one NPC or nobody in the conversation yet (a direction said to the room). Skyrim only."""
    def __init__(self, config: ConfigLoader, can_direct: bool = True) -> None:
        super().__init__(config, can_direct)

    @staticmethod
    def is_enabled(config: ConfigLoader) -> bool:
        return config.game.base_game != GameEnum.FALLOUT4

    def prompt_conditions(self, context_for_conversation: Context, prompt_type: str) -> set[str]:
        # The NPC prompt is always 'shout': whoever speaks has been added to the conversation by then, so nothing is said to the room
        if prompt_type != "skyrim_game_master_npc_prompt" and shout.is_said_to_room(context_for_conversation):
            conditions = {"say_to_room"}
        else:
            conditions = {"shout"}
        if self.is_director_mode():
            conditions.add("director")
        return conditions

    def action_kind(self) -> str:
        return DIRECTOR if self.is_director_mode() else SHOUT

    @staticmethod
    def is_said_to_room(context_for_conversation: Context) -> bool:
        """Just saying something: the player is alone in the conversation, so what they say is said to whoever is around"""
        return len(context_for_conversation.get_characters_excluding_player()) == 0

    @utils.time_it
    def get_user_message(self, context_for_conversation: Context, messages: message_thread) -> UserMessage | None:
        if shout.is_said_to_room(context_for_conversation):
            return None # Nobody to greet: the player says something to the room first
        return super().get_user_message(context_for_conversation, messages)

class radiant(conversation_type):
    """ Conversation between two NPCs without the player"""
    def __init__(self, config: ConfigLoader) -> None:
        super().__init__(config)
        self.__user_start_prompt = config.radiant_start_prompt
        self.__user_end_prompt = config.radiant_end_prompt
        self.__prompt_unusable = False

    @property
    def prompt_unusable(self) -> bool:
        return self.__prompt_unusable

    def mark_prompt_unusable(self) -> None:
        self.__prompt_unusable = True

    def action_kind(self) -> str:
        return RADIANT

    @utils.time_it
    def generate_prompt(self, context_for_conversation: Context, should_log: bool = False, messages_for_lorebook: message_thread | None = None) -> str:
        actions = self.npc_actions(context_for_conversation)
        prompt_type = None if self._config.game.base_game == GameEnum.FALLOUT4 else "skyrim_radiant_prompt"
        return context_for_conversation.generate_system_message(self._config.radiant_prompt, actions, should_log, messages_for_lorebook, prompt_type,
                                                                conditions={"radiant"} if prompt_type else None, # Without the player, for a player's own {if radiant} blocks
                                                                tools_offered=bool(self.tool_actions(context_for_conversation)))
    
    @utils.time_it
    def adjust_existing_message_thread(self, prompt: str, message_thread_to_adjust: message_thread):
        message_thread_to_adjust.modify_messages(prompt, True, True)
    
    @utils.time_it
    def get_user_message(self, context_for_conversation: Context, messages: message_thread) -> UserMessage | None:        
        text = ""
        prompt_type = ""
        if len(messages) == 1:
            text = self.__user_start_prompt
            prompt_type = "radiant_start_prompt"
        elif len(messages) == 3:
            text = self.__user_end_prompt
            prompt_type = "radiant_end_prompt"
        else:
            return None
        try:
            text = self._config.prompt_profile_manager.resolve_prompt(prompt_type, text)
        except PromptSectionError as e:
            log.error(str(e))
            self.mark_prompt_unusable()
            return None
        reply = UserMessage(context_for_conversation.config, text, "", True)
        reply.is_multi_npc_message = False # Don't flag these as multi-npc messages. Don't want a 'Player:' in front of the instruction messages
        return reply
    
    def should_end(self, context_for_conversation: Context, messages: message_thread) -> bool:
        if self.__prompt_unusable:
            return True
        return len(messages) > 4