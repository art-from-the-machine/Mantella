from abc import ABC, abstractmethod
from src.characters_manager import Characters
from src.character_manager import Character
from src.llm.message_thread import message_thread


class Remembering(ABC):
    @abstractmethod
    def get_prompt_text(self, npcs_in_conversation: Characters, world_id: str, include_private_thoughts: bool = True, conversation_start_ts: int | None = None,
                        include_heard_lines: bool = True, hide_player: bool = False) -> str:
        """ Generates a text that explains the previous interactions of the npcs with the player. 
            Text is passed as part of the prompt to the LLM

        Args:
            npcs_in_conversation (Characters): the NPCs in question
            include_private_thoughts: When False, omit saved private thoughts. Summary generation uses this.
            conversation_start_ts: When set, ignore summaries written since this time.
            include_heard_lines: When False, omit the lines the NPCs heard (Vanilla Dialogues). Summary generation uses this.
            hide_player: Director Mode: heard lines leave out menu talk with the player and that the player was there.

        Returns:
            str: a single text
        """
        pass

    @abstractmethod
    def get_character_summary(self, character: Character, world_id: str, conversation_start_ts: int | None = None, keep_latest_since: bool = False,
                              include_heard_lines: bool = True, hide_player: bool = False) -> str:
        """ Gets the summary for a specific character
        
        Args:
            character (Character): the character to get the summary for
            world_id (str): the world ID
            conversation_start_ts: When set, ignore summaries written since this time.
            keep_latest_since: With conversation_start_ts, still keep the newest summary written since then.
            include_heard_lines: When False, omit the lines the NPC heard (Vanilla Dialogues). Summary generation uses this.
            hide_player: Director Mode: heard lines leave out menu talk with the player and that the player was there.

        Returns:
            str: the summary text for this character, or empty string if no summary exists
        """
        pass

    @abstractmethod
    def get_private_thoughts_text(self, npcs_in_conversation: Characters, world_id: str) -> str:
        """Single-NPC {private_thoughts} fill. Empty for multi-NPC / radiant."""
        pass

    @abstractmethod
    def get_character_private_thought(self, character: Character, world_id: str) -> str:
        """Newest private thoughts for one character (count from config), or empty string."""
        pass

    @abstractmethod
    def get_character_personal_reflection(self, character: Character, world_id: str) -> str:
        """Latest personal reflection for one character, or empty string."""
        pass

    @abstractmethod
    def save_conversation_state(self, messages: message_thread, npcs_in_conversation: Characters, world_id: str, is_reload=False, save_timestamp: int | None = None, save_thoughts: bool | None = None, save_reflections: bool | None = None, conversation_start_ts: int | None = None, was_directed: bool = False,
                                day_stamp: str | None = None):
        """Saves the current state of the conversation.

        Args:
            messages (message_thread): The messages in the conversation
            npcs_in_conversation (Characters): the NPCs to save for
            save_thoughts: If set, overrides Save Private Thoughts for this save.
            save_reflections: If set, overrides Save Personal Reflection for this save.
            conversation_start_ts: When set, requests ignore summaries/thoughts/reflections written since this time.
            was_directed: The player directed the conversation (Director Mode), so the memory says they were not part of it.
            day_stamp: When it happened in the game, like '[Day 256, 10 at night]'. Always saved with the summary; None when the game sent no day.
        """
        pass

    def who_talked_long_enough(self, messages: message_thread, npcs_in_conversation: Characters) -> set[str]:
        """The names of the NPCs for whom the conversation is long enough for a summary, whether or not one is written"""
        return set()

    def share_conversation(self, messages: message_thread, npcs_in_conversation: Characters, world_id: str, pending_shares: list[tuple[str, str, str]],
                           saved_summaries: dict[str, str], conversation_start_ts: int | None = None, was_directed: bool = False,
                           day_stamp: str | None = None):
        """ShareConversation (Advanced Actions): when the conversation ends, each NPC it was shared with remembers it, told by the NPC who shared it

        Args:
            pending_shares (list[tuple[str, str, str]]): (who shares it, with whom, their ref id)
            saved_summaries (dict[str, str]): the summaries just saved, by NPC name. Empty with summaries off: the sharer's is written for the share only
            day_stamp: When it happened in the game, saved with the shared memory as with a summary
        """
        pass

    @abstractmethod
    def save_thoughts_only(self, messages: message_thread, npcs_in_conversation: Characters, world_id: str, save_timestamp: int | None = None, conversation_start_ts: int | None = None):
        """Generate and save private thoughts without writing a new conversation summary."""
        pass

    @abstractmethod
    def save_reflections_only(self, messages: message_thread, npcs_in_conversation: Characters, world_id: str, save_timestamp: int | None = None, conversation_start_ts: int | None = None):
        """Generate and save personal reflections without writing a new conversation summary."""
        pass