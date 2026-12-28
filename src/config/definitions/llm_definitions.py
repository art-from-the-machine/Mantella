from enum import Enum, auto
from src.config.types.config_value_multi_selection import ConfigValueMultiSelection
from src.config.types.config_value import ConfigValue, ConfigValueTag
from src.config.types.config_value_float import ConfigValueFloat
from src.config.types.config_value_int import ConfigValueInt
from src.config.types.config_value_selection import ConfigValueSelection
from src.config.types.config_value_string import ConfigValueString
from src.config.types.config_value_bool import ConfigValueBool
from src.config import conversation_room
import json
from typing import Any

class NarrationHandlingEnum(Enum):
    CUT_NARRATIONS = auto()
    RESPECTIVE_CHARACTER_SPEAKS_NARRATION = auto()
    USE_NARRATOR = auto()
    DEACTIVATE_HANDLING_OF_NARRATIONS = auto()

    @property
    def display_name(self) -> str:
        return {
            self.CUT_NARRATIONS: "Cut narrations",
            self.RESPECTIVE_CHARACTER_SPEAKS_NARRATION: "Respective character speaks its narrations",
            self.USE_NARRATOR: "Use narrator",
            self.DEACTIVATE_HANDLING_OF_NARRATIONS: "Deactivate handling of narrations",
        }[self]

class AutoQuestTagOutcomesEnum(Enum):
    OFF = auto()
    STATIC = auto()
    DYNAMIC = auto()

    @property
    def display_name(self) -> str:
        return {
            self.OFF: "Off",
            self.STATIC: "Static",
            self.DYNAMIC: "Dynamic",
        }[self]

class NarrationIndicatorsEnum(Enum):
    PARANTHESES = auto()
    ASTERISKS = auto()
    BRACKETS = auto()

    @property
    def display_name(self) -> str:
        return {
            self.PARANTHESES: "()",
            self.ASTERISKS: "**",
            self.BRACKETS: "[]",
        }[self]

class DecensorPlacementEnum(Enum):
    AFTER_SYSTEM_PROMPT = auto()
    END_AS_ASSISTANT = auto()
    END_AS_SYSTEM = auto()

    @property
    def display_name(self) -> str:
        return {
            self.AFTER_SYSTEM_PROMPT: "After system prompt",
            self.END_AS_ASSISTANT: "End of request, as assistant",
            self.END_AS_SYSTEM: "End of request, as system",
        }[self]

# What a Custom Token Count is when the player hasn't set one. It was 4096 until December 2026, which made NPCs forget early with most
# models: config.ini moves a count still at the old default up once (ConfigLoader)
DEFAULT_TOKEN_COUNT = 64000
OLD_DEFAULT_TOKEN_COUNT = 4096
MIN_TOKEN_COUNT = 4096


class LLMDefinitions:
    @staticmethod
    def get_llm_api_config_value() -> ConfigValue:
        description = """Selects the LLM service to connect to (either local or via an API).
        
            If you are connecting to a local service (KoboldCpp, textgenwebui etc), please ensure that the service is running and a model is loaded. Your LLM services from the Game page are in this list too: save any other online service, such as DeepSeek, or an AI program on your PC there once, with its own key. An address typed here is saved there for you.
            After selecting a service, select the model using the option below. Press the *Update* button to load a list of models available from the service.

            If you are using an API (OpenAI, OpenRouter, NanoGPT, etc) ensure you have the correct secret key set in the appropriate file for the respective service you are using:
            - OpenAI/OpenRouter: `GPT_SECRET_KEY.txt`
            - NanoGPT: `NANOGPT_SECRET_KEY.txt` (or `GPT_SECRET_KEY.txt` as fallback)
            Player2 needs no key: start the Player2 app and sign in. Leave the model at Picked in the Player2 app for the model chosen there (the free model unless you picked another), or pick one of Player2's models."""
        return ConfigValueSelection("llm_api","Single NPC LLM Service",description, "OpenRouter", ["OpenRouter", "OpenAI", "NanoGPT", "Player2", "KoboldCpp", "textgenwebui"], allows_free_edit=True, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])

    @staticmethod
    def get_model_config_value() -> ConfigValue:
        model_description = """Select the model to use. Press the *Update* button to load a list of models available from the service selected above.
                            The list does not provide all details about the models. For additional information please refer to the corresponding sites:
                            - OpenRouter: https://openrouter.ai/docs#models
                            - OpenAI: https://platform.openai.com/docs/models https://openai.com/api/pricing/"""
        return ConfigValueSelection("model","Single NPC Model",model_description,"openrouter/free",["Custom Model"], allows_values_not_in_options=True, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])
    
    
    @staticmethod
    def get_llm_priority_config_value() -> ConfigValue:
        description = """(OpenRouter only) Select the priority of choosing an LLM service provider:
                        - Balanced (default): Prioritize the provider with the lowest price which has not experienced recent outages.
                        - Price: Prioritize the provider with the lowest price, regardless of recent outages.
                        - Speed: Prioritize the provider with the fastest response times.
                        For more information: see here: https://openrouter.ai/docs/features/provider-routing"""
        return ConfigValueSelection("llm_priority", "Priority", description, "Balanced", ["Balanced", "Price", "Speed"], allows_free_edit=False)

    @staticmethod
    def get_max_response_sentences_single_config_value() -> ConfigValue:
        description = "The maximum number of sentences returned by the LLM on each response in a player<->NPC conversation. Lower this value to reduce waffling.\nNote: The setting 'Number Words TTS' in the Text-to-Speech tab takes precedence over this setting."
        return ConfigValueInt("max_response_sentences_single","Max Sentences per Response (Single NPC)", description, 4, 1, 999, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])
    
    @staticmethod
    def get_max_response_sentences_multi_config_value() -> ConfigValue:
        description = "The maximum number of sentences returned by the LLM on each response in a player<->multi-NPC conversation. Lower this value to reduce waffling.\nNote: The setting 'Number Words TTS' in the Text-to-Speech tab takes precedence over this setting."
        return ConfigValueInt("max_response_sentences_multi","Max Sentences per Response (Multi NPC)", description, 12, 1, 999, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])

    @staticmethod
    def get_llm_response_timeout_config_value() -> ConfigValue:
        description = """How long to wait (in seconds) for the first spoken token of an LLM response.
                    If that token has not arrived when this time is up, the request stops.
                    Applies to one-on-one, multi-NPC, summary, and vision requests.
                    Connecting to the service still times out after 5 seconds.
                    After the first spoken token, a silent gap of this many seconds still ends the reply."""
        return ConfigValueInt("llm_response_timeout", "LLM Response Timeout", description, 120, 1, 999, tags=[ConfigValueTag.advanced])

    @staticmethod
    def get_read_thoughts_after_sentence_cap_config_value() -> ConfigValue:
        description = """When enabled, turn-thought lines do not count toward Max Sentences per Response.
                    After the spoken cap is reached, later spoken lines are dropped, but generation continues so a trailing thought block can still be saved.
                    When disabled, every sentence counts, including thoughts. The sentence that reaches the cap is kept, and the rest of the reply is discarded and the stream stops."""
        return ConfigValueBool("read_thoughts_after_sentence_cap", "Read Turn Thoughts After Sentence Cap", description, True, tags=[ConfigValueTag.advanced])

    @staticmethod
    def get_turn_thoughts_config_value() -> ConfigValue:
        description = """After each reply, every NPC who spoke writes a short unspoken thought: how they feel about what just happened and what they will do next.
                    Nobody hears it. The NPC reads it again on the next turn and follows through on it.
                    When disabled, NPCs are not asked for thoughts: the turn thought part of the reply_format shared section is left out of every conversation prompt."""
        return ConfigValueBool("turn_thoughts", "Turn Thoughts", description, True)

    @staticmethod
    def get_turn_thoughts_to_keep_config_value() -> ConfigValue:
        description = """How many recent assistant replies keep their turn thoughts in the next live chat request.
                    Count assistant replies backward from the latest one. Player lines do not use a slot.
                    1 keeps thoughts only on the latest assistant reply. 0 sends no turn thoughts.
                    A group reply is kept or dropped as one message. Single-NPC and multi-NPC use this same number.
                    Summaries, inner thoughts, and personal reflections are unchanged.
                    With Enable Hot-Swap Settings on, a new value applies on the next request."""
        return ConfigValueInt("turn_thoughts_to_keep", "Turn Thoughts to Keep", description, 1, 0, 999, tags=[ConfigValueTag.advanced])

    @staticmethod
    def get_replace_braille_blank_config_value() -> ConfigValue:
        description = """When enabled, any Braille Blank character (U+2800) in the LLM's reply is replaced with a normal space.
                    Some models use this invisible character instead of a space, which can break sentence splitting and text-to-speech."""
        return ConfigValueBool("replace_braille_blank", "Replace Braille Blanks", description, False, tags=[ConfigValueTag.advanced])

    @staticmethod
    def get_drop_last_sentences_single_config_value() -> ConfigValue:
        description = """Number of sentences to drop from the end of each NPC response in a player<->NPC conversation.
                    Dropped sentences are not spoken and are not added to conversation history.
                    This is useful for removing trailing questions or filler that often appear at the end of LLM replies.
                    The response will always keep at least one sentence. Set to 0 to disable.
                    Only applies to single-NPC conversations and to each NPC reply in Multi-NPC Game Master Mode.
                    Warning: This can increase waiting time before the NPC starts speaking, because Mantella must generate extra N sentences before it knows which ones to drop. The higher the value, the greater the delay."""
        return ConfigValueInt("drop_last_sentences_single", "Drop Last Sentences", description, 0, 0, 999, tags=[ConfigValueTag.advanced])
    
    @staticmethod
    def get_custom_token_count_config_value() -> ConfigValue:
        description = """If the model chosen is not recognised by Mantella, the token count for the given model will default to this number.
                    If this is not the correct token count for your chosen model, you can change it here.
                    Keep in mind that if this number is greater than the actual token count of the model, then Mantella will crash if a given conversation exceeds the model's token limit."""
        return ConfigValueInt("custom_token_count","Single NPC Custom Token Count",description, DEFAULT_TOKEN_COUNT, MIN_TOKEN_COUNT, 9999999, tags=[ConfigValueTag.advanced], row_group="token_count_row")

    # How much of the AI model's room each part of a conversation may take (src/config/conversation_room.py corrects values
    # that don't work together). Each description ends with the same note on what the model's room is
    __ROOM_NOTE = """
                    The AI model's room is the model's own size when Mantella knows it, or else its Custom Token Count on this tab (Single NPC, or Multi-NPC & Radiant)."""

    @staticmethod
    def get_bios_and_memories_room_config_value() -> ConfigValue:
        description = """The AI model can only read a limited amount of text at once. With every reply, Mantella sends it the NPC's bio, the NPC's memories of past conversations, and the conversation so far.
                    This is how much of that room the bio and memories may take. The rest is left for the conversation.
                    If the bio and memories need more room, the NPC forgets past conversations for this talk. If it's still too much, they lose their bio too.""" + LLMDefinitions.__ROOM_NOTE
        return ConfigValueInt("bios_and_memories_room", "Bios and memories: up to (%)", description, conversation_room.BIOS_AND_MEMORIES_DEFAULT,
                              conversation_room.BIOS_AND_MEMORIES_LOW, conversation_room.BIOS_AND_MEMORIES_HIGH, tags=[ConfigValueTag.advanced])

    @staticmethod
    def get_summarize_conversation_at_config_value() -> ConfigValue:
        description = """In a very long conversation, once the text sent to the AI model fills this much of its room, the NPC pauses with a line like "Let me gather my thoughts." The older part of the talk is saved to the NPC's memories as a summary and taken out of the text sent to the model. Then the conversation carries on.
                    A lower number means this happens sooner. Each reply then sends less text, so it costs less and comes faster. The trade-off is that the NPC remembers less of the conversation word for word.""" + LLMDefinitions.__ROOM_NOTE
        return ConfigValueInt("summarize_conversation_at", "Summarize the conversation at (%)", description, conversation_room.SUMMARIZE_AT_DEFAULT,
                              conversation_room.SUMMARIZE_AT_LOW, conversation_room.SUMMARIZE_AT_HIGH, tags=[ConfigValueTag.advanced])

    @staticmethod
    def get_lines_kept_after_summarizing_config_value() -> ConfigValue:
        description = """In a very long conversation, the NPC pauses with a line like "Let me gather my thoughts," and the older part of the talk is saved to their memories as a summary.
                    The most recent lines aren't summarized. They stay exactly as they were said, up to this much of the AI model's room, so the NPC can still answer what you just said.""" + LLMDefinitions.__ROOM_NOTE
        return ConfigValueInt("lines_kept_after_summarizing", "Lines kept after summarizing (%)", description, conversation_room.LINES_KEPT_DEFAULT,
                              conversation_room.LINES_KEPT_LOW, conversation_room.LINES_KEPT_HIGH, tags=[ConfigValueTag.advanced])

    @staticmethod
    def get_shorten_memories_at_config_value() -> ConfigValue:
        description = """After each conversation, a summary is added to the NPC's memories. Over many conversations these pile up.
                    Once one NPC's memories fill this much of the summary model's room, they're rewritten into a shorter version. Small details from long ago may be lost.
                    The summary model's room is the model's own size when Mantella knows it, or else the Summary Custom Token Count on this tab."""
        return ConfigValueInt("shorten_memories_at", "Shorten memories at (%)", description, conversation_room.SHORTEN_MEMORIES_DEFAULT,
                              conversation_room.SHORTEN_MEMORIES_LOW, conversation_room.SHORTEN_MEMORIES_HIGH, tags=[ConfigValueTag.advanced])

    @staticmethod
    def get_wait_time_buffer_config_value() -> ConfigValue:
        description = """Time to wait (in seconds) before generating the next voiceline.
                        Mantella waits for the duration of a given voiceline's .wav file + an extra buffer to account for processing overhead.
                        If you are noticing that some voicelines are not being said in-game, try increasing this buffer."""
        return ConfigValueFloat("wait_time_buffer","Wait Time Buffer",description, 0, -999, 999,tags=[ConfigValueTag.advanced])
    
    @staticmethod
    def get_llm_params_config_value() -> ConfigValue:
        value = """{
                        "max_tokens": 5000,
                        "stop": ["#"]
                    }"""
        description = """Parameters passed as part of the request to the LLM.
                        A list of the most common parameters can be found here: https://openrouter.ai/docs/parameters.
                        Note that available parameters can vary per LLM provider."""
        return ConfigValueString("llm_params", "Single NPC Parameters", description, value, tags=[ConfigValueTag.basic], row_group="llm_params_row")

    @staticmethod
    def get_sonnet_prompt_caching_config_value() -> ConfigValue:
        description = (
            "(OpenRouter + Claude) Enable Anthropic prompt caching for Anthropic Claude models via OpenRouter."
        )
        return ConfigValueBool(
            "sonnet_prompt_caching_enabled",
            "Enable Claude Prompt Caching",
            description,
            False,
            tags=[ ConfigValueTag.share_row, ConfigValueTag.advanced],
        )

    @staticmethod
    def get_allow_per_character_llm_overrides_config_value() -> ConfigValue:
        description = """Allow per-character LLM model overrides for one-on-one conversations.
                        When enabled, individual characters can use different LLM models specified in the character CSV files.
                        You need to add two new columns in the main CSV file and override csv/json files:
                        - llm_service: specifies the service provider (e.g., "nano", "or", "openai", or the name of one of Your LLM services from the Game page, such as "DeepSeek").
                        - model: specifies the model name.
                        The global LLM settings will still be used as the default for characters without specific overrides."""
        return ConfigValueBool("allow_per_character_llm_overrides", "Allow Per-Character LLM Overrides", description, False, tags=[ConfigValueTag.share_row, ConfigValueTag.advanced])

    @staticmethod
    def get_enable_character_tag_reading_config_value() -> ConfigValue:
        description = """When enabled, character tags from the CSV files will be processed and used to expand character bios with additional template information.
                        When disabled, only the base character bio will be used without any tag-based expansions.
                        SETUP INSTRUCTIONS:
                        1. Create a new CSV file at: data\\Skyrim\\bio_templates\\bio_templates.csv
                        2. Add two columns to this file: 'tag' and 'description'
                        3. Add a new column 'tags_overwrite' to your main character CSV file (and any override files)
                        4. Add a new column 'tags' to your main character CSV file (and any override files)
                        HOW TO USE:
                        In bio_templates.csv, define tags and their descriptions like this:
                        tag,description
                        warrior,Known for exceptional combat prowess.
                        In your main character CSV file, add relevant tags to the 'tags_overwrite'/'tags' column for each character:
                        tags
                        warrior,mage                        
                        RUNTIME BEHAVIOR:
                        - 'tags' will be appended across stacked override files
                        - If 'tags_overwrite' is non-empty for a character, it takes precedence and becomes the ONLY effective tags for that character (ignores 'tags')
                        When character bios are rendered, the system will automatically inject the descriptions of all tags associated with that character into their bio.
                        NOTES:
                        - Multiple tags per character are supported (separate with commas)
                        - Tag descriptions are combined seamlessly into the final bio
                        - Tags are case-sensitive and must match exactly between the template file and character CSV
                        - Bios and bio templates may contain the exact placeholder {player_name}; it will be replaced with the current player's name, or with "the player" if no player is present."""
        return ConfigValueBool("enable_character_tag_reading", "Enable Character Tag Reading", description, True, tags=[ConfigValueTag.share_row, ConfigValueTag.advanced])

    @staticmethod
    def get_auto_quest_tag_outcomes_config_value() -> ConfigValue:
        description = """Bio template tags can list possible quest outcomes (the 'code_N' and 'potential_paste_N' columns, e.g. in the community bio templates CSV on Nexus).
                        Mantella checks these conditions in the game and gives NPCs who have the tag the text of the outcome that is true now.
                        Requires the MantellaQuestChecks.dll that comes with Mantella-Spell. A tag's 'description' is always used as well: the outcome is added to it.
                        - Off: outcomes are not checked. Normal tags keep working.
                        - Static: the outcome becomes part of the NPC's bio (under 'Additional info'). The NPC knows it, but isn't nudged to bring it up.
                        - Dynamic: the outcome becomes a dated memory, in order with the NPC's conversation summaries, and is listed as news until the NPC has a newer summary.
                          Outcomes that were already true the first time Mantella checked (e.g. quests finished before you installed this) go in the bio, as with Static.
                        A single tag can choose for itself with the 'outcome_mode' column ('static', 'dynamic' or 'off'; empty follows this setting), also in the Tag Editor. With this setting Off, no tag is checked.
                        Hand-written '- <timestamp>: text' lines in tag descriptions are not affected by this setting."""
        options = [e.display_name for e in AutoQuestTagOutcomesEnum]
        return ConfigValueSelection("auto_quest_tag_outcomes", "Auto Quest Tag Outcomes", description, AutoQuestTagOutcomesEnum.STATIC.display_name, options, corresponding_enums=list(AutoQuestTagOutcomesEnum), tags=[ConfigValueTag.share_row, ConfigValueTag.advanced])

    @staticmethod
    def get_apply_profile_one_on_one_config_value() -> ConfigValue:
        description = """Automatically apply saved LLM profile parameters for one-on-one conversations.
                        When enabled, if a profile exists for the selected model, its parameters will be used instead of the manually configured parameters.
                        When disabled, manually configured parameters will always be used."""
        return ConfigValueBool("apply_profile_one_on_one", "Apply Profile for One-on-One Conversations", description, False, tags=[], row_group="apply_profile_row")

    @staticmethod 
    def get_apply_profile_multi_npc_config_value() -> ConfigValue:
        description = """Automatically apply saved LLM profile parameters for multi-NPC conversations.
                        When enabled, if a profile exists for the selected multi-NPC model, its parameters will be used instead of the manually configured parameters.
                        When disabled, manually configured parameters will always be used."""
        return ConfigValueBool("apply_profile_multi_npc", "Apply Profile for Multi-NPC Conversations", description, False, tags=[], row_group="apply_profile_row")

    @staticmethod
    def get_apply_profile_summaries_config_value() -> ConfigValue:
        description = """Automatically apply saved LLM profile parameters for conversation summaries.
                        When enabled, if a profile exists for the selected summary model, its parameters will be used instead of the manually configured parameters.
                        When disabled, manually configured parameters will always be used."""
        return ConfigValueBool("apply_profile_summaries", "Apply Profile for Summaries", description, False, tags=[], row_group="apply_profile_row")

    #LLM output parsing options

    @staticmethod
    def get_narration_handling() -> ConfigValue:
        description = """How to handle narrations in the output of the LLM.
                                            - Cut narrations: Removes narrations from the output.
                                            - Respective character speaks its narrations: The currently active character will speak it's actions out aloud.
                                            - Use narrator: Narrations will be spoken by a special narrator. The voice model can be set by the config value 'Narrator voice' below.
                                            - Deactivate handling of narrations: Any narration or speech indicators will be ignored during parsing.
                                            
                                            Note: The seperation of narration and speech is experimental and may not work if the LLM output is not formatted well."""
        options = [e.display_name for e in NarrationHandlingEnum]
        return ConfigValueSelection("narration_handling", "Narration Handling", description, NarrationHandlingEnum.CUT_NARRATIONS.display_name, options, corresponding_enums=list(NarrationHandlingEnum), tags=[ConfigValueTag.advanced,ConfigValueTag.share_row])
    
    @staticmethod
    def get_narrator_voice() -> ConfigValue:
        description = """Which voice model to use if 'Narration Handling' is set to 'Use narrator'.
                        Must be a valid voice model from the current TTS. Same rules apply as for choosing a voice for the player."""
        return ConfigValueString("narrator_voice","Narrator voice",description,"", tags=[ConfigValueTag.advanced,ConfigValueTag.share_row])
    
    @staticmethod
    def get_narration_start_indicators() -> ConfigValue:
        description = """List of characters used to identify the start of narrations in the LLM output."""
        possible_characters = ["*","(","["]
        return ConfigValueMultiSelection("narration_start_indicators","Narration start indicators",description,possible_characters, possible_characters, tags=[ConfigValueTag.advanced,ConfigValueTag.share_row])

    @staticmethod
    def get_narration_end_indicators() -> ConfigValue:
        description = """List of characters used to identify the start of narrations in the LLM output."""
        possible_characters = ["*",")","]"]
        return ConfigValueMultiSelection("narration_end_indicators","Narration end indicators",description,possible_characters, possible_characters, tags=[ConfigValueTag.advanced,ConfigValueTag.share_row])

    @staticmethod
    def get_speech_start_indicators() -> ConfigValue:
        description = """List of characters used to identify the end of narrations in the LLM output."""
        possible_characters = ["\""]
        return ConfigValueMultiSelection("speech_start_indicators","Speech start indicators",description,possible_characters, possible_characters, tags=[ConfigValueTag.advanced,ConfigValueTag.share_row])

    @staticmethod
    def get_speech_end_indicators() -> ConfigValue:
        description = """List of characters used to identify the start of speech in the LLM output."""
        possible_characters = ["\""]
        return ConfigValueMultiSelection("speech_end_indicators","Speech end indicators",description,possible_characters, possible_characters, tags=[ConfigValueTag.advanced,ConfigValueTag.share_row])
    
    @staticmethod
    def get_narration_indicators() -> ConfigValue:
        description = """Which narration indicators to use for sentences identified as narrations.
                        If sentences get marked as narrations and are not cut, they will be surrounded by these narration indicators the next time they are fed back to the LLM.
                        This helps to keep the LLM consistent in its use of narration indicators."""
        options = [e.display_name for e in NarrationIndicatorsEnum]
        return ConfigValueSelection("narration_indicators", "Narration indicators to use", description, NarrationIndicatorsEnum.PARANTHESES.display_name, options, corresponding_enums=list(NarrationIndicatorsEnum), tags=[ConfigValueTag.advanced])

    # Summary LLM Configuration
    @staticmethod
    def get_summary_llm_api_config_value() -> ConfigValue:
        description = """Selects the LLM service to use for generating conversation summaries.
        
            If you are connecting to a local service (KoboldCpp, textgenwebui etc), please ensure that the service is running and a model is loaded. Your LLM services from the Game page are in this list too: save any other online service, such as DeepSeek, or an AI program on your PC there once, with its own key. An address typed here is saved there for you.
            After selecting a service, select the model using the option below. Press the *Update* button to load a list of models available from the service.

            If you are using an API (OpenAI, OpenRouter, etc) ensure you have the correct secret key set in `GPT_SECRET_KEY.txt` for the respective service you are using.
            
            By default, summaries use the same LLM as conversations. Configure this to use a different (potentially cheaper) model for summaries."""
        return ConfigValueSelection("summary_llm_api","Summary LLM Service",description, "OpenRouter", ["OpenRouter", "OpenAI", "NanoGPT", "Player2", "KoboldCpp", "textgenwebui"], allows_free_edit=True, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])

    @staticmethod
    def get_summary_model_config_value() -> ConfigValue:
        model_description = """Select the model to use for generating conversation summaries. Press the *Update* button to load a list of models available from the service selected above.
                            You can use a different (potentially cheaper) model for summaries than for conversations.
                            The list does not provide all details about the models. For additional information please refer to the corresponding sites:
                            - OpenRouter: https://openrouter.ai/docs#models
                            - OpenAI: https://platform.openai.com/docs/models https://openai.com/api/pricing/"""
        return ConfigValueSelection("summary_model","Summary Model",model_description,"openrouter/free",["Custom Model"], allows_values_not_in_options=True, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])
    
    @staticmethod
    def get_summary_custom_token_count_config_value() -> ConfigValue:
        description = """If the summary model chosen is not recognised by Mantella, the token count for the given model will default to this number.
                    If this is not the correct token count for your chosen model, you can change it here.
                    Keep in mind that if this number is greater than the actual token count of the model, then Mantella will crash if a given conversation exceeds the model's token limit."""
        return ConfigValueInt("summary_custom_token_count","Summary Custom Token Count",description, DEFAULT_TOKEN_COUNT, MIN_TOKEN_COUNT, 9999999, tags=[ConfigValueTag.advanced], row_group="token_count_row")

    @staticmethod
    def get_summary_llm_params_config_value() -> ConfigValue:
        description = """Parameters for the summary LLM model. These should be in JSON format.
                    Common parameters include temperature (0.0-2.0), top_p (0.0-1.0), frequency_penalty (0.0-1.0), presence_penalty (0.0-1.0).
                    Lower temperature values produce more consistent outputs, while higher values increase creativity."""
        default_params = json.dumps({"max_tokens": 5000, "temperature": 0.1, "top_p": 0.9}, indent=4)
        return ConfigValueString("summary_llm_params","Summary LLM Parameters",description, default_params, tags=[ConfigValueTag.basic], row_group="llm_params_row")

    # Private Thoughts / Personal Reflection LLM Configuration
    # key is "thoughts" or "reflection"; label is the display name used in the UI.
    @staticmethod
    def get_memory_task_use_summary_model_config_value(key: str, label: str) -> ConfigValue:
        description = f"""Use the active Summary model (service, model, parameters, token count and profile) for {label}.
                        Disable to use the dedicated {label} service, model and parameters configured below."""
        return ConfigValueBool(f"{key}_use_summary_model", f"Use Summary Model for {label}", description, True, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])

    @staticmethod
    def get_memory_task_llm_api_config_value(key: str, label: str, has_summary_option: bool = True, note: str = "") -> ConfigValue:
        """note: what this service is for, shown first"""
        when_own_model = f" when 'Use Summary Model for {label}' is disabled" if has_summary_option else ""
        first_lines = f"""{note}

            """ if note else ""
        description = f"""{first_lines}Selects the LLM service to use for {label}{when_own_model}.

            If you are connecting to a local service (KoboldCpp, textgenwebui etc), please ensure that the service is running and a model is loaded. Your LLM services from the Game page are in this list too: save any other online service, such as DeepSeek, or an AI program on your PC there once, with its own key. An address typed here is saved there for you.
            After selecting a service, select the model using the option below. Press the *Update* button to load a list of models available from the service.

            If you are using an API (OpenAI, OpenRouter, etc) ensure you have the correct secret key set in `GPT_SECRET_KEY.txt` for the respective service you are using."""
        return ConfigValueSelection(f"{key}_llm_api",f"{label} LLM Service",description, "OpenRouter", ["OpenRouter", "OpenAI", "NanoGPT", "Player2", "KoboldCpp", "textgenwebui"], allows_free_edit=True, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])

    @staticmethod
    def get_memory_task_model_config_value(key: str, label: str, has_summary_option: bool = True, default_model: str = "openrouter/free", note: str = "") -> ConfigValue:
        """note: what the player should know about this model before choosing one, shown first"""
        when_own_model = f" when 'Use Summary Model for {label}' is disabled" if has_summary_option else ""
        first_lines = f"""{note}
                            """ if note else ""
        model_description = f"""{first_lines}Select the model to use for {label}{when_own_model}. Press the *Update* button to load a list of models available from the service selected above.
                            The list does not provide all details about the models. For additional information please refer to the corresponding sites:
                            - OpenRouter: https://openrouter.ai/docs#models
                            - OpenAI: https://platform.openai.com/docs/models https://openai.com/api/pricing/"""
        return ConfigValueSelection(f"{key}_model",f"{label} Model",model_description,default_model,["Custom Model"], allows_values_not_in_options=True, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])

    @staticmethod
    def get_memory_task_custom_token_count_config_value(key: str, label: str, has_summary_option: bool = True) -> ConfigValue:
        description = f"""If the {label} model chosen is not recognised by Mantella, the token count for the given model will default to this number."""
        if has_summary_option:
            description += f"""
                    Only used when 'Use Summary Model for {label}' is disabled."""
        return ConfigValueInt(f"{key}_custom_token_count",f"{label} Custom Token Count",description, DEFAULT_TOKEN_COUNT, MIN_TOKEN_COUNT, 9999999, tags=[ConfigValueTag.advanced], row_group="memory_token_count_row")

    @staticmethod
    def get_memory_task_llm_params_config_value(key: str, label: str, has_summary_option: bool = True, default_params: dict[str, Any] | None = None) -> ConfigValue:
        when_own_model = f"""
                    Only used when 'Use Summary Model for {label}' is disabled.""" if has_summary_option else ""
        description = f"""Parameters for the {label} LLM model. These should be in JSON format.{when_own_model}
                    Common parameters include temperature (0.0-2.0), top_p (0.0-1.0), frequency_penalty (0.0-1.0), presence_penalty (0.0-1.0)."""
        params = json.dumps(default_params or {"max_tokens": 5000, "temperature": 0.1, "top_p": 0.9}, indent=4)
        return ConfigValueString(f"{key}_llm_params",f"{label} LLM Parameters",description, params, tags=[ConfigValueTag.basic], row_group="memory_llm_params_row")

    # Proofread What You Said: a separate LLM fixes clear mistakes in what the player said or typed before the NPCs get it
    PROOFREAD_KEY = "proofread"
    PROOFREAD_LABEL = "Proofreading"
    PROOFREAD_DEFAULT_MODEL = "google/gemini-3.1-flash-lite" # fast, so the NPCs barely wait for it
    PROOFREAD_DEFAULT_PARAMS: dict[str, Any] = {"max_tokens": 5000, "temperature": 0}
    PROOFREAD_DEFAULT_LINES = 6
    PROOFREAD_DEFAULT_TIMEOUT = 10
    PROOFREAD_SERVICE_NOTE = """Only used while Proofread What You Said is on (Other tab, Advanced part; off by default). It fixes clear mistakes in what you said or typed before the NPCs get it, such as "white run" for Whiterun, and keeps your own wording."""
    PROOFREAD_MODEL_NOTE = """Only used while Proofread What You Said is on (Other tab, Advanced part). Pick a fast model: each line you say or type costs one call to it, and the NPCs wait for it before they answer."""

    @staticmethod
    def get_proofread_config_value() -> ConfigValue:
        description = """A separate LLM fixes clear mistakes in what you said or typed before the NPCs get it: misheard or misspelled names like "white run" for Whiterun, typos, and filler like "um". It changes as little as it can, and the fixed words are your line everywhere.
                        Each line costs one call to the Proofreading Model on the Large Language Model tab, and the NPCs start writing a little later. A fast model keeps that wait short. Its instructions are the Proofreading Prompt on the Prompts tab.
                        Off: your words go to the NPCs as you said them."""
        return ConfigValueBool("proofread", "Proofread What You Said", description, False, tags=[ConfigValueTag.advanced])

    @staticmethod
    def get_proofread_lines_config_value() -> ConfigValue:
        description = """Proofread What You Said: how many of the latest conversation lines the proofreader reads, so it knows the names and what you're talking about.
                        Only lines where someone speaks count. Its prompt gets them as {recent_lines}."""
        return ConfigValueInt("proofread_lines", "Lines It Reads", description, LLMDefinitions.PROOFREAD_DEFAULT_LINES, 1, 99,
                              tags=[ConfigValueTag.advanced], row_group="proofread_row")

    @staticmethod
    def get_proofread_timeout_config_value() -> ConfigValue:
        description = """Proofread What You Said: the longest the NPCs wait for the proofread words, in seconds. After that, your words are sent as you said them."""
        return ConfigValueInt("proofread_timeout", "Give Up After", description, LLMDefinitions.PROOFREAD_DEFAULT_TIMEOUT, 1, 120,
                              tags=[ConfigValueTag.advanced], row_group="proofread_row")

    @staticmethod
    def get_apply_profile_memory_task_config_value(key: str, label: str, has_summary_option: bool = True) -> ConfigValue:
        when_own_model = f"""
                        Only used when 'Use Summary Model for {label}' is disabled; otherwise 'Apply Profile for Summaries' applies.""" if has_summary_option else ""
        description = f"""Automatically apply saved LLM profile parameters for {label}.{when_own_model}
                        When enabled, if a profile exists for the selected {label} model, its parameters will be used instead of the manually configured parameters."""
        return ConfigValueBool(f"apply_profile_{key}", f"Apply Profile for {label}", description, True, tags=[], row_group="apply_profile_row")

    @staticmethod
    def get_fallback_llm_enabled_config_value() -> ConfigValue:
        description = """When the LLM service returns an error before any text of an NPC's reply (e.g. the model's content filter blocks the request), ask the Fallback model below for that reply instead.
                        Applies to NPC replies in conversations only, not to summaries, the Game Master or the NPC Event Generator."""
        return ConfigValueBool("fallback_llm_enabled", "Use Fallback Model on LLM Errors", description, False, tags=[ConfigValueTag.basic])

    # Multi-NPC LLM Configuration
    @staticmethod
    def get_multi_npc_llm_api_config_value() -> ConfigValue:
        description = """Selects the LLM service to connect to for multi-NPC conversations (either local or via an API).
        
            If you are connecting to a local service (KoboldCpp, textgenwebui etc), please ensure that the service is running and a model is loaded. Your LLM services from the Game page are in this list too: save any other online service, such as DeepSeek, or an AI program on your PC there once, with its own key. An address typed here is saved there for you.
            After selecting a service, select the model using the option below. Press the *Update* button to load a list of models available from the service.

            If you are using an API (OpenAI, OpenRouter, NanoGPT, etc) ensure you have the correct secret key set in the appropriate file for the respective service you are using:
            - OpenAI/OpenRouter: `GPT_SECRET_KEY.txt`
            - NanoGPT: `NANOGPT_SECRET_KEY.txt` (or `GPT_SECRET_KEY.txt` as fallback)"""
        return ConfigValueSelection("multi_npc_llm_api","Multi-NPC & Radiant LLM Service",description, "OpenRouter", ["OpenRouter", "OpenAI", "NanoGPT", "Player2", "KoboldCpp", "textgenwebui"], allows_free_edit=True, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])

    @staticmethod
    def get_multi_npc_model_config_value() -> ConfigValue:
        model_description = """Select the model to use for multi-NPC conversations. Press the *Update* button to load a list of models available from the service selected above.
                            You can use a different model for multi-NPC conversations than for single-NPC conversations.
                            **Note:** This setting also applies to radiant conversations.
                            The list does not provide all details about the models. For additional information please refer to the corresponding sites:
                            - OpenRouter: https://openrouter.ai/docs#models
                            - OpenAI: https://platform.openai.com/docs/models https://openai.com/api/pricing/"""
        return ConfigValueSelection("multi_npc_model","Multi-NPC & Radiant Model",model_description,"openrouter/free",["Custom Model"], allows_values_not_in_options=True, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])
    
    @staticmethod
    def get_multi_npc_custom_token_count_config_value() -> ConfigValue:
        description = """If the multi-NPC model chosen is not recognised by Mantella, the token count for the given model will default to this number.
                    If this is not the correct token count for your chosen model, you can change it here.
                    Keep in mind that if this number is greater than the actual token count of the model, then Mantella will crash if a given conversation exceeds the model's token limit."""
        return ConfigValueInt("multi_npc_custom_token_count","Multi-NPC & Radiant Custom Token Count",description, DEFAULT_TOKEN_COUNT, MIN_TOKEN_COUNT, 9999999, tags=[ConfigValueTag.advanced], row_group="token_count_row")

    @staticmethod
    def get_multi_npc_llm_params_config_value() -> ConfigValue:
        description = """Parameters for the multi-NPC LLM model. These should be in JSON format.
                    Common parameters include temperature (0.0-2.0), top_p (0.0-1.0), frequency_penalty (0.0-1.0), presence_penalty (0.0-1.0).
                    Higher temperature values can help with more dynamic multi-character interactions."""
        default_params = json.dumps({"max_tokens": 5000, "temperature": 0.8, "top_p": 0.9}, indent=4)
        return ConfigValueString("multi_npc_llm_params","Multi-NPC & Radiant LLM Parameters",description, default_params, tags=[ConfigValueTag.basic], row_group="llm_params_row")

    @staticmethod
    def get_multi_npc_bios_only_config_value() -> ConfigValue:
        description = """Send only character bios to the LLM in single-NPC and multi-NPC conversations.
                        When enabled, conversation summaries are omitted from prompts. Other behaviors remain unchanged."""
        return ConfigValueBool("multi_npc_bios_only", "Send Only Bios (Single + Multi)", description, False, tags=[ConfigValueTag.share_row, ConfigValueTag.advanced])

    @staticmethod
    def get_memory_times_config_value() -> ConfigValue:
        description = """Each memory NPCs read starts with when it happened, like [Day 256, 10 at night].
                        It's always saved with the memory, so this works for memories saved before you turn it on."""
        return ConfigValueBool("memory_times", "Enable In-Game Date in Memory", description, True)

    @staticmethod
    def get_memory_times_count_days_config_value() -> ConfigValue:
        description = """NPCs see the day of each memory and today's day, so they know how many days ago it was.
                        Off: only the time of day, like [10 at night]."""
        return ConfigValueBool("memory_times_count_days", "Include Day Count", description, True)

    @staticmethod
    def get_memory_times_latest_only_config_value() -> ConfigValue:
        description = """Only the NPC's latest memory says when it happened."""
        return ConfigValueBool("memory_times_latest_only", "Latest Memory Only", description, True)

    @staticmethod
    def get_save_bios_for_new_npcs_config_value() -> ConfigValue:
        description = """The first time you talk to an NPC with no bio, their one-line bio is added to the Bio Editor so you can edit it.
                        Crowds that share a name, like Bandit or Whiterun Guard, are left out."""
        return ConfigValueBool("save_bios_for_new_npcs", "Save a bio for NPCs who don't have one", description, True)

    @staticmethod
    def get_enable_decensor_bypass_config_value() -> ConfigValue:
        description = """Add the decensor assistant commitment to conversation requests. Decensor Assistant Placement sets where it goes, and whether the user handshake is sent before it.
                        Edit both texts in the Prompts tab. An active Prompt Profile for either type replaces the Prompts tab text at runtime.
                        If a text the placement needs is empty, nothing is sent.
                        This applies to live NPC conversations only. Summaries, inner thoughts, personal reflections, and vision calls are unchanged."""
        return ConfigValueBool(
            "enable_decensor_bypass",
            "Enable Decensor Bypass",
            description,
            False,
            tags=[ConfigValueTag.advanced],
        )

    @staticmethod
    def get_decensor_assistant_placement_config_value() -> ConfigValue:
        description = """Where the decensor assistant commitment is sent when Enable Decensor Bypass is on.
                        - After system prompt: the user handshake and then the commitment as an assistant message, directly after the system prompt. The request stays system, user, assistant, then the conversation.
                        - End of request, as assistant: only the commitment, as the last message after the latest player input. The handshake is not sent. The model reads it as its own most recent reasoning. Some models continue it as the start of their reply, and some, such as Gemini, reject a request that ends with an assistant message.
                        - End of request, as system: the same, but sent as a system message. Use this if the model rejects a request that ends with an assistant message. Write the commitment as an instruction when you use this."""
        options = [e.display_name for e in DecensorPlacementEnum]
        return ConfigValueSelection(
            "decensor_assistant_placement",
            "Decensor Assistant Placement",
            description,
            DecensorPlacementEnum.AFTER_SYSTEM_PROMPT.display_name,
            options,
            corresponding_enums=list(DecensorPlacementEnum),
            tags=[ConfigValueTag.advanced],
        )

    @staticmethod
    def get_enable_bio_section_filter_config_value() -> ConfigValue:
        description = """Enable prompt-time filtering of selected top-level bio sections for single and multi-NPC conversations.
                        This does not modify character files and only affects what gets sent to the LLM.
                        Section names are matched case-insensitively against markdown headers in the form '## Section Name'.
                        Use the nested toggle below to also apply this filter when generating summaries, inner thoughts, and personal reflections."""
        return ConfigValueBool(
            "enable_bio_section_filter",
            "Enable Bio Section Filter (Single + Multi)",
            description,
            False,
        )

    @staticmethod
    def get_enable_bio_section_filter_for_memory_config_value() -> ConfigValue:
        description = """Also apply the bio section filter when generating conversation summaries, inner thoughts, and personal reflections (including Bio Editor Generate Reflection).
                        Uses the same exclude list as conversation prompts. Requires Enable Bio Section Filter to be on.
                        Does not apply to radiant (player-less) conversations.
                        This does not modify character files and only affects what gets sent to the LLM for those memory prompts."""
        return ConfigValueBool(
            "enable_bio_section_filter_for_memory",
            "Also Apply to Summary, Inner Thoughts, and Personal Reflection",
            description,
            False,
        )

    @staticmethod
    def get_bio_sections_to_exclude_config_value() -> ConfigValue:
        description = """Comma-separated list of top-level bio section names to exclude at prompt time.
                        Example: Personal History, Race
                        Only sections with markdown headers formatted as '## Section Name' are removed."""
        return ConfigValueString(
            "bio_sections_to_exclude",
            "Bio Sections to Exclude (comma-separated)",
            description,
            "",
            tags=[],
        )

    @staticmethod
    def get_multi_conversation_director_mode_config_value() -> ConfigValue:
        description = """Enable Director Mode for Skyrim conversations you start.
                        The player directs the scene instead of taking part in it: the player character is treated as not being there, and what the player types or says is sent as a scene direction, not as dialogue.
                        Applies to every conversation you are in: with one NPC or several, in Shout, when you say something to the room (it becomes a direction to whoever is around), and in NPC Events you joined.
                        Not to conversations an NPC started (NPC Initiative): you always speak in those.
                        With one NPC, the NPC answers each direction once and keeps the actions of a one-on-one conversation (follow, trade, ...). With several NPCs, they keep talking among themselves.
                        Send "." to let the NPCs keep talking without a new direction. There is no automatic greeting, and the player's input is not voiced.
                        Without Multi-NPC Game Master Mode, one LLM call writes the NPCs' lines using the Skyrim Multi-NPC Director Prompt.
                        With Multi-NPC Game Master Mode, and always in Shout, the Game Master only picks NPCs, using the {if director} parts of the Skyrim Game Master prompts.
                        Note: Radiant conversations are not affected."""
        return ConfigValueBool("multi_conversation_director_mode", "Multi Conversation Director Mode", description, False, tags=[ConfigValueTag.share_row])

    @staticmethod
    def get_multi_npc_game_master_mode_config_value() -> ConfigValue:
        description = """Enable Game Master Mode for Skyrim multi-NPC conversations.
                        When enabled, a separate Game Master LLM decides who speaks next (one of the NPCs, or the player).
                        Each NPC's reply is then generated on its own, with a prompt that only contains that NPC's bio and memories.
                        When disabled, multi-NPC conversations work as before: one LLM call writes the lines of all NPCs.
                        Can be combined with Multi Conversation Director Mode: the Game Master then only picks NPCs, and the player directs the scene.
                        Note: This only affects Skyrim multi-NPC conversations, not radiant or single-NPC conversations."""
        return ConfigValueBool("multi_npc_game_master_mode", "Multi-NPC Game Master Mode", description, True, tags=[ConfigValueTag.share_row])

    @staticmethod
    def get_multi_npc_game_master_director_max_npc_turns_config_value() -> ConfigValue:
        description = """The most NPC replies in a row before you can direct the scene again, in Director Mode (with Game Master Mode, or in Shout).
                        The Game Master never gives you the turn in this mode, so the NPCs reply until this limit, unless nobody is left who may speak.
                        Who still speaks once it is reached is set by the talk settings (Director Mode's own, or the shared ones in All Conversations).
                        The reaction to a Conversation, Nearby or Random Event uses that event's own Max NPC Turns per Player Turn instead."""
        return ConfigValueInt("multi_npc_game_master_director_max_npc_turns", "Max NPC Turns per Direction", description, 6, 1, 30, tags=[ConfigValueTag.share_row])

    @staticmethod
    def get_game_master_history_message_count_config_value() -> ConfigValue:
        description = """Game Master Mode only. How many of the latest conversation messages are sent to the Game Master when it decides who speaks next. 0 sends the whole conversation.
                        Each player line and each NPC's reply is one message.
                        Only what was said counts: notes about people joining or leaving, lines with only in-game events and scene directions are sent along for free, as long as they come after the oldest message sent.
                        Lines that do not fit the Game Master model's token limit are still dropped, oldest first."""
        return ConfigValueInt("game_master_history_message_count", "Game Master Message Limit", description, 0, 0, 999, tags=[ConfigValueTag.share_row])

    @staticmethod
    def get_game_master_include_turn_thoughts_config_value() -> ConfigValue:
        description = """Game Master Mode only. When enabled, the NPCs' turn thoughts are included in the conversation sent to the Game Master.
                        When disabled, the Game Master only sees what was said."""
        return ConfigValueBool("game_master_include_turn_thoughts", "Include Turn Thoughts for Game Master", description, False, tags=[ConfigValueTag.share_row])

    # Game Master LLM Configuration
    @staticmethod
    def get_game_master_llm_api_config_value() -> ConfigValue:
        description = """Selects the LLM service the Game Master uses to decide who speaks next in multi-NPC Game Master Mode.
            Only used when Multi-NPC Game Master Mode is enabled.

            If you are connecting to a local service (KoboldCpp, textgenwebui etc), please ensure that the service is running and a model is loaded. Your LLM services from the Game page are in this list too: save any other online service, such as DeepSeek, or an AI program on your PC there once, with its own key. An address typed here is saved there for you.
            After selecting a service, select the model using the option below. Press the *Update* button to load a list of models available from the service.

            If you are using an API (OpenAI, OpenRouter, NanoGPT, etc) ensure you have the correct secret key set in the appropriate file for the respective service you are using:
            - OpenAI/OpenRouter: `GPT_SECRET_KEY.txt`
            - NanoGPT: `NANOGPT_SECRET_KEY.txt` (or `GPT_SECRET_KEY.txt` as fallback)"""
        return ConfigValueSelection("game_master_llm_api","Game Master LLM Service",description, "OpenRouter", ["OpenRouter", "OpenAI", "NanoGPT", "Player2", "KoboldCpp", "textgenwebui"], allows_free_edit=True, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])

    @staticmethod
    def get_game_master_model_config_value() -> ConfigValue:
        model_description = """Select the model the Game Master uses to decide who speaks next. Press the *Update* button to load a list of models available from the service selected above.
                            Only used when Multi-NPC Game Master Mode is enabled. A small, fast model is usually enough.
                            The list does not provide all details about the models. For additional information please refer to the corresponding sites:
                            - OpenRouter: https://openrouter.ai/docs#models
                            - OpenAI: https://platform.openai.com/docs/models https://openai.com/api/pricing/"""
        return ConfigValueSelection("game_master_model","Game Master Model",model_description,"google/gemini-3.1-flash-lite",["Custom Model"], allows_values_not_in_options=True, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])

    @staticmethod
    def get_game_master_use_decision_model_config_value() -> ConfigValue:
        description = """Use a decision model instead of an LLM for the Game Master in multi-NPC Game Master Mode.
                        Decision models (e.g. perplexity/pplx-decider-v1.2) do not write text. They pick the next speaker from a fixed list of options and return a probability for each one. They are fast and cheap.
                        When enabled, the Game Master uses the Game Master Decision Model below through the Game Master Decision Service.
                        Game Master LLM Service, Game Master Model, Game Master LLM Parameters and Apply Profile for Game Master are then ignored."""
        return ConfigValueBool("game_master_use_decision_model", "Use Decision Model for Game Master", description, True, tags=[ConfigValueTag.basic])

    @staticmethod
    def get_game_master_decision_service_config_value() -> ConfigValue:
        description = """Selects the service the Game Master decision model runs on when Use Decision Model for Game Master is enabled.
                        To use a decision model running on your own computer, type the full address its server gives for decision requests, e.g. `http://localhost:8009/v1/systemone`. Mantella sends the same requests it sends to OpenRouter's decision models, so the server must accept them.
                        Ensure you have the correct secret key set in the appropriate file for the service:
                        - OpenRouter: `GPT_SECRET_KEY.txt`
                        - NanoGPT: `NANOGPT_SECRET_KEY.txt` (or `GPT_SECRET_KEY.txt` as fallback)"""
        return ConfigValueSelection("game_master_decision_service","Game Master Decision Service",description,"OpenRouter",["OpenRouter", "NanoGPT"], allows_free_edit=True, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])

    @staticmethod
    def get_game_master_decision_model_config_value() -> ConfigValue:
        description = """Select the decision model the Game Master uses when Use Decision Model for Game Master is enabled. Press the *Update* button to load the decision models available on the Game Master Decision Service.
                        For a decision model running on your own computer, type the model name its server expects. Set Game Master Custom Token Count to the model's token limit.
                        The instructions and the criteria for each option can be changed in the Game Master Decision prompts."""
        return ConfigValueSelection("game_master_decision_model","Game Master Decision Model",description,"perplexity/pplx-decider-v1.2",["perplexity/pplx-decider-v1.2"], allows_values_not_in_options=True, tags=[ConfigValueTag.basic, ConfigValueTag.share_row])

    @staticmethod
    def get_npc_initiative_threshold_config_value() -> ConfigValue:
        description = """NPC Initiative (enabled in the Mantella MCM): how sure the decision model must be before a nearby NPC walks up to the player and starts a conversation.
                        The check uses the Game Master Decision Service and Model. The NPC with the highest probability is chosen only if that probability is at least this value.
                        Ignored when Use Decision Model for Game Master is disabled: the Game Master LLM then picks an NPC or nobody directly."""
        return ConfigValueFloat("npc_initiative_threshold","NPC Initiative Threshold",description, 0.6, 0, 1)

    @staticmethod
    def get_game_master_addressed_threshold_config_value() -> ConfigValue:
        description = """With each decision, the decision model is also asked about each person whether the latest line was spoken to them
                        (after an event or a direction: whether they are part of it). It answers with a number from 0 to 1 for how sure it is.
                        Everyone at or above this value counts as spoken to. What follows from that is set by the talk settings below.
                        Raise it if people answer who were not spoken to. Lower it if people who were spoken to are missed.
                        Ignored when Use Decision Model for Game Master is disabled: the Game Master LLM then lists who was spoken to directly."""
        return ConfigValueFloat("game_master_addressed_threshold","Game Master Spoken To Threshold",description, 0.5, 0, 1)

    # The Watched NPC Event section's description on the Conversation page
    NPC_EVENT_DESCRIPTION = ("NPC Events (turned on in the Mantella MCM): every so often, an event generator invents a scene between some of the NPCs near you, "
                             "who then act it out while you watch. The scene always runs with the Game Master (Game Master Decision Service and Model, "
                             "or the Game Master LLM), also when Multi-NPC Game Master Mode is off.")

    @staticmethod
    def get_npc_event_max_participants_config_value() -> ConfigValue:
        description = """The most NPCs the event generator may put in a scene when it starts. Others nearby can still be drawn in later, as long as
                        Most People in Conversation (in the Shout section) allows it, or someone in the scene calls them by name."""
        return ConfigValueInt("npc_event_max_participants", "Max Participants", description, 3, 2, 10, tags=[ConfigValueTag.share_row])

    @staticmethod
    def get_npc_event_player_notice_delay_config_value() -> ConfigValue:
        description = """How many NPC lines the scene runs before the NPCs can notice the player nearby and draw them in.
                        After that, the player is only noticed while within the MCM hearing distance, not sneaking, and in sight if the MCM requires it."""
        return ConfigValueInt("npc_event_player_notice_delay", "Player Notice Delay", description, 3, 0, 50, tags=[ConfigValueTag.share_row])

    @staticmethod
    def get_npc_event_max_lines_without_player_config_value() -> ConfigValue:
        description = """The number of NPC lines after which the scene ends while the player has not joined. If the last line is said to the player while the NPCs can notice them, the player is drawn in instead.
                        Once the player joins, the scene goes on until the player ends it."""
        return ConfigValueInt("npc_event_max_lines_without_player", "Max Lines Without Player", description, 10, 2, 100, tags=[ConfigValueTag.share_row])

    @staticmethod
    def get_npc_event_wind_down_lines_config_value() -> ConfigValue:
        description = """For this many lines before Max Lines Without Player, the Skyrim NPC Event Wind-Down Prompt asks the NPCs to wrap the scene up.
                        0 stops the scene straight after the last line."""
        return ConfigValueInt("npc_event_wind_down_lines", "Wind-Down Lines", description, 2, 0, 20, tags=[ConfigValueTag.share_row])

    @staticmethod
    def get_game_master_custom_token_count_config_value() -> ConfigValue:
        description = """If the Game Master model chosen is not recognised by Mantella, the token count for the given model will default to this number.
                    Only used when Multi-NPC Game Master Mode is enabled."""
        return ConfigValueInt("game_master_custom_token_count","Game Master Custom Token Count",description, DEFAULT_TOKEN_COUNT, MIN_TOKEN_COUNT, 9999999, tags=[ConfigValueTag.advanced], row_group="token_count_row")

    @staticmethod
    def get_game_master_llm_params_config_value() -> ConfigValue:
        description = """Parameters for the Game Master LLM model. These should be in JSON format.
                    Only used when Multi-NPC Game Master Mode is enabled.
                    Common parameters include temperature (0.0-2.0), top_p (0.0-1.0), frequency_penalty (0.0-1.0), presence_penalty (0.0-1.0)."""
        default_params = json.dumps({"max_tokens": 5000, "temperature": 0.2}, indent=4)
        return ConfigValueString("game_master_llm_params","Game Master LLM Parameters",description, default_params, tags=[ConfigValueTag.basic], row_group="llm_params_row")

    @staticmethod
    def get_apply_profile_game_master_config_value() -> ConfigValue:
        description = """Automatically apply saved LLM profile parameters for the Game Master in multi-NPC Game Master Mode.
                        When enabled, if a profile exists for the selected Game Master model, its parameters will be used instead of the manually configured parameters.
                        When disabled, manually configured parameters will always be used."""
        return ConfigValueBool("apply_profile_game_master", "Apply Profile for Game Master", description, False, tags=[], row_group="apply_profile_row")

