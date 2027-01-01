from src.conversation.action import Action
from src.config.types.config_value import ConfigValue, ConfigValueTag
from src.config.types.config_value_bool import ConfigValueBool
from src.config.types.config_value_int import ConfigValueInt
from src.config.types.config_value_string import ConfigValueString
from src.config.types.config_value_selection import ConfigValueSelection
from src.config.types.config_value_multi_selection import ConfigValueMultiSelection
from src.config.definitions.game_definitions import is_in_fallout4_folder
from src.heard_lines.vanilla_dialogue_lists import CHATTER_QUESTS_FILE, LISTS_FOLDER, MENU_CHOICES_FILE, STORY_QUESTS_FILE
import src.utils as utils
import os


def _shipped_list_note(file_name: str) -> str:
    """Where the player can read Mantella's own list, for a Vanilla Dialogues setting's description"""
    return f"To see Mantella's whole list, open {os.path.join(LISTS_FOLDER, file_name)} next to Mantella.exe. Don't edit it: Mantella's updates replace it."


class OtherDefinitions:
    @staticmethod
    def get_show_first_time_setup_config_value() -> ConfigValue:
        return ConfigValueBool("first_time_setup","","Show Setup Guide on Startup",True, [], True)
    
    @staticmethod
    def get_automatic_greeting_config_value() -> ConfigValue:
        automatic_greeting_description = """Should a conversation be started with an automatic greeting from the LLM / NPC.
                                        - If enabled: Conversations are always started by the LLM.
                                        - If disabled: The LLM will not respond until the player speaks first."""
        return ConfigValueBool("automatic_greeting","Automatic Greeting",automatic_greeting_description,False)
    
    @staticmethod
    def get_max_count_events_config_value() -> ConfigValue:
        max_count_events_description = """Maximum number of in-game events that are sent to the LLM per player message. 
                                    If the maximum number is reached, the oldest events will be dropped.
                                    Increasing this number will cost more prompt tokens and lead to the context limit being reached faster."""
        return ConfigValueInt("max_count_events","Max Count Events",max_count_events_description,5,0,999999,tags=[ConfigValueTag.advanced,ConfigValueTag.share_row])
    
    @staticmethod
    def get_events_refresh_time_config_value() -> ConfigValue:
        max_count_events_description = """Determines how much time (in seconds) can pass between the last NPC's response and the player's input before in-game events need to be refreshed.
                                        Note that updating in-game events increases response times. If the player responds before this set number in seconds, response times will be reduced.
                                        Increase this value to allow more time for the player to respond before events need to be refreshed. Decrease this value to make in-game events more up to date."""
        return ConfigValueInt("events_refresh_time","Time to Wait before Updating Events",max_count_events_description,10,0,999999,tags=[ConfigValueTag.advanced,ConfigValueTag.share_row])
    
    @staticmethod
    def get_ingame_events_filter_config_value() -> ConfigValue:
        description = """In-game events that NPCs should never hear about, e.g. spells cast by other mods, or combat notices like *now in combat*. Separate multiple patterns with commas.
                        IMPORTANT: Just typing a spell name like Flame Cloak does NOT work. Write *Flame Cloak* instead.
                        How patterns work:
                        - A pattern is compared to the WHOLE event text, ignoring upper / lower case. Events are full sentences, for example:
                            Lydia casted the spell Flame Cloak
                            A bandit hit Lydia with Flame Cloak
                        - * stands for any text (including none), so put * on both sides of a name to match it anywhere in the event.
                        - ? stands for exactly one character.
                        How * and ? match, using the event Lydia casted the spell Flame Cloak:
                        - *Cloak* matches: Cloak is somewhere in the event.
                        - *Flame Cloak matches: the event ends with Flame Cloak.
                        - Lydia* matches: the event starts with Lydia.
                        - *Flame Cl?ak* matches: ? stands for the o.
                        - Flame* does NOT match: the event starts with Lydia, not Flame.
                        - *Frost Cloak* does NOT match: the event does not contain Frost Cloak.
                        Examples:
                        - *Flame Cloak* ignores every event that mentions Flame Cloak (casting it, getting hit by it, etc).
                        - *Flame* ignores every event that mentions anything with Flame in its name (Flames, Flame Cloak, Conjure Flame Atronach, etc).
                        - Flame Cloak (no *) ignores NOTHING, because no event is only the words Flame Cloak.
                        - *Flame Cloak*, *Oakflesh* ignores both spells.
                        To see the exact text of events, look for the lines after In-game events since previous exchange in Mantella's log."""
        return ConfigValueString("ingame_events_filter","Ignored In-Game Events",description,"",tags=[ConfigValueTag.advanced])

    @staticmethod
    def get_heard_lines_days_kept_config_value() -> ConfigValue:
        description = """How many in-game days NPCs remember Skyrim's own lines they heard, such as a scene in a tavern or the player's talk in the dialogue menu."""
        return ConfigValueInt("heard_lines_days_kept","Vanilla Dialogue Memory (Days)",description,3,1,30,tags=[ConfigValueTag.share_row])

    @staticmethod
    def get_heard_lines_most_per_npc_config_value() -> ConfigValue:
        description = """The most lines each NPC remembers. Older lines are forgotten first.
                        Also the most lines NPCs pick up at once from a scene playing nearby during a conversation.
                        Higher numbers cost more prompt tokens."""
        return ConfigValueInt("heard_lines_most_per_npc","Most Vanilla Dialogue Lines per NPC",description,30,1,200,tags=[ConfigValueTag.share_row])

    @staticmethod
    def get_heard_lines_menu_only_config_value() -> ConfigValue:
        description = f"""Choices you pick in Skyrim's dialogue menu that NPCs don't remember. Some choices aren't real talk: they only open something, like the follower commands, a shop or a mod's settings.
                        Mantella already ignores I want you to.. and Goodbye. (Remove from Mantella conversation), and updates its own list. Add yours here.
                        {_shipped_list_note(MENU_CHOICES_FILE)}
                        When you pick one of these, neither your choice nor the NPC's reply to it is remembered, also by everyone nearby. Only that one reply is left out: if the choice opens more choices, like I want you to.. opening Wait here, what you pick next and the reply to it are kept as usual, unless that choice is on the list too. Scenes NPCs play out with each other are never left out by this list.
                        Type each choice as your dialogue menu shows it, with the same punctuation (the two dots in I want you to..). Capital letters don't matter. Put a comma or a new line between choices, and use * for any text: Rent a room* catches "Rent a room (10 gold)" and "Rent a room (25 gold)".
                        Put - in front of a choice to remember it after all, even when Mantella's own list ignores it: -I want you to.."""
        return ConfigValueString("heard_lines_menu_only","Ignored Dialogue Menu Choices",description,"")

    @staticmethod
    def get_heard_lines_menu_talk_config_value() -> ConfigValue:
        description = """NPCs remember the talk in Skyrim's dialogue menu: the choices you pick and what they answer, and what an NPC says when they walk up and start talking to you.
                        Turn it off and they only remember scenes. Lines already remembered stay until they are forgotten."""
        return ConfigValueBool("heard_lines_menu_talk","Remember Dialogue Menu Talk",description,True,tags=[ConfigValueTag.share_row])

    @staticmethod
    def get_heard_lines_scenes_config_value() -> ConfigValue:
        description = """NPCs remember the scenes they play out, like Irileth and Proventus arguing in front of the Jarl, and the lines NPCs say to you outside the dialogue menu, like Ralof on the cart to Helgen.
                        Turn it off and they only remember the dialogue menu talk. Lines already remembered stay until they are forgotten."""
        return ConfigValueBool("heard_lines_scenes","Remember Scenes",description,True,tags=[ConfigValueTag.share_row])

    @staticmethod
    def get_heard_lines_ignored_npcs_config_value() -> ConfigValue:
        description = """NPCs whose Skyrim lines are never remembered: nothing they say, and nothing said to them. Handy for followers with a lot of their own dialogue, like Serana.
                        They still remember other people's scenes they overhear.
                        Type each name as it shows in game, with a comma or a new line between names. Capital letters don't matter. Use * for any text: Serana* catches every NPC whose name starts with Serana."""
        return ConfigValueString("heard_lines_ignored_npcs","Ignored NPCs",description,"")

    @staticmethod
    def get_heard_lines_npcs_meet_config_value() -> ConfigValue:
        description = """NPCs remember the small talk Skyrim starts when two NPCs come across each other, usually in town: Carlotta and Olfina bickering over prices, guards chatting, the Riften market. It repeats every day.
                        Quest scenes are never left out by this, even when two NPCs meeting starts them: scenes from a quest in your journal, from one that only happens once, or that only play at certain steps of a quest (Enmon and Mena missing their daughter after The Heart of Dibella) are always remembered.
                        Turn it on if NPCs forget a scene you wanted them to remember, and Mantella's log says it starts when two NPCs meet. Lines already remembered stay until they are forgotten."""
        return ConfigValueBool("heard_lines_npcs_meet","Remember Scenes When NPCs Meet",description,False,tags=[ConfigValueTag.share_row])

    @staticmethod
    def get_heard_lines_story_quests_config_value() -> ConfigValue:
        description = f"""Quests whose scenes NPCs always remember, even with Remember Scenes When NPCs Meet off. For quest scenes that start when two NPCs meet, like the guests' talk at the Thalmor Embassy party.
                        Mantella already keeps a list of them, and updates it. Add yours here.
                        {_shipped_list_note(STORY_QUESTS_FILE)}
                        Type each quest's ID, with a comma or a new line between them. Capital letters don't matter. Use * for any text: MQ201Party* catches every quest whose ID starts with MQ201Party. Put - in front of one of Mantella's to take it off its list: -MQ201Party*.
                        To keep just one scene of a quest, type the scene instead, like Dragonborn.esm:03A320 (Drovas missing Varona). A scene always wins over its quest on the other list.
                        To find a scene's quest ID or the scene, set Vanilla Dialogues to Full in the Log part of the Other tab: each scene line in Mantella's log ends with its quest and its scene."""
        return ConfigValueString("heard_lines_story_quests","Quests That Aren't Background Chatter",description,"")

    @staticmethod
    def get_heard_lines_chatter_quests_config_value() -> ConfigValue:
        description = f"""Quests whose scenes NPCs never remember: everyday talk that repeats, which isn't small talk from two NPCs meeting.
                        Mantella already keeps a checked list of them, like Heimskr preaching, the bards' songs and the innkeeper's greeting, and updates it. Add yours here.
                        {_shipped_list_note(CHATTER_QUESTS_FILE)}
                        Type each quest's ID, with a comma or a new line between them. Capital letters don't matter. Use * for any text. Put - in front of one of Mantella's to take it off its list: -BardSongs, or -* to remember all of them.
                        To leave out just one scene of a quest, type the scene instead, like Skyrim.esm:092A31 (Mikael singing in the Bannered Mare). A scene always wins over its quest on the other list.
                        Quests That Aren't Background Chatter wins when you put the same quest or scene on both. To find a scene's quest ID or the scene, set Vanilla Dialogues to Full in the Log part of the Other tab: each scene line in Mantella's log ends with its quest and its scene."""
        return ConfigValueString("heard_lines_chatter_quests","Quests That Are Background Chatter",description,"")

    @staticmethod
    def get_hourly_time_config_value() -> ConfigValue:
        description = """If enabled, NPCs will be made aware of the time every in-game hour. Otherwise, time updates will be less granular (eg 'The conversation now takes place in the morning' / 'at night' etc).
                        To remove mentions of the hour entirely, prompts also need to be edited from 'The time is {time} {time_group}.' to 'The conversation takes place {time_group}.'"""
        return ConfigValueBool("hourly_time","Report In-Game Time Hourly",description,False,tags=[ConfigValueTag.advanced])
    
    #Player Character
    @staticmethod
    def get_player_character_description() -> ConfigValue:
        player_character_description_description = """A description of your player character in-game. This is sent to the LLM as part of the prompt using the '{player_description}' variable.
                                                    This is not meant to be a bio but rather a description how the NPC(s) perceive the player character when they speak to them.
                                                    e.g. 'A tall man with long red hair.'
                                                    If the in-game MCM offers to set this option the text sent from the game takes precendence over this."""
        return ConfigValueString("player_character_description","Player Character Description",player_character_description_description,"",tags=[ConfigValueTag.advanced])

    @staticmethod
    def get_voice_player_input() -> ConfigValue:
        voice_player_input_description = """Should the input of the player (both by text or voice) be spoken by the player character in-game?
                                            Can be used for immersion or to fill the initial gap between input and reply.
                                            Use the 'Player Voice Model' setting to select the voice model of the TTS for the player character."""
        return ConfigValueBool("voice_player_input","Voice Player Input",voice_player_input_description,False,tags=[ConfigValueTag.advanced,ConfigValueTag.share_row])
    
    @staticmethod
    def get_player_voice_model() -> ConfigValue:
        player_voice_model_description = """The voice model for the player character to use if 'Voice player input' is activated."""
        return ConfigValueString("player_voice_model","Player Voice Model",player_voice_model_description,"",tags=[ConfigValueTag.advanced,ConfigValueTag.share_row])
    
    #HTTP
    @staticmethod
    def get_port_config_value() -> ConfigValue:
        return ConfigValueInt("port","Port","The port for the Mantella HTTP server to use.",4999, 0, 65535, tags=[ConfigValueTag.advanced,ConfigValueTag.share_row])
    
    @staticmethod
    def get_save_audio_data_to_character_folder_config_value() -> ConfigValue:
        description = """Whether to save audio data to an NPC's voice folder instead of MantellaVoice00 (Fallout 4 only).
                        Enable this value if voicelines are not being played in-game."""
        # Skyrim ignores it (see Skyrim.prepare_sentence_for_game), so its settings page doesn't show it
        is_hidden = not is_in_fallout4_folder(utils.resolve_path())
        return ConfigValueBool("save_audio_data_to_character_folder", "Save Game Audio to Character Folder", description, False, is_hidden=is_hidden, tags=[ConfigValueTag.advanced])
    
    @staticmethod
    def get_hot_swap_enabled_config_value() -> ConfigValue:
        description = """Whether to enable hot-swapping settings during active conversations.
                        If enabled: Settings changes (LLM model settings, prompts) will be applied without ending conversations.
                        If disabled: Settings changes will end the current conversation and restart (classic behavior)."""
        return ConfigValueBool("hot_swap_enabled", "Enable Hot-Swap Settings", description, True, tags=[ConfigValueTag.advanced])
    
    @staticmethod
    def get_conversation_summary_enabled_config_value() -> ConfigValue:
        description = """Whether to generate and save conversation summaries when conversations end.
                        If enabled: Summaries will be generated and saved to help NPCs remember past conversations.
                        If disabled: No summaries will be generated, conversations will end without sending summary requests to the LLM."""
        return ConfigValueBool("conversation_summary_enabled", "Enable Conversation Summaries", description, True, row_group="memory_saving_row")

    @staticmethod
    def get_inner_monologue_enabled_config_value() -> ConfigValue:
        description = """Whether to generate and save a private inner monologue when a conversation ends and a summary is saved.
                        Requires Enable Conversation Summaries to be on. If summaries are off, thoughts are not saved even if this is on.
                        If enabled: after a summary is written, the NPC also records a first-person private thought.
                        If disabled: summaries still save (when enabled), but no new private thoughts are written.
                        Whether saved thoughts appear in the next conversation prompt is controlled separately by Send Private Thoughts to LLM.
                        Save Summary Now has its own Inner Thoughts toggle and does not use this setting."""
        return ConfigValueBool("inner_monologue_enabled", "Save Private Thoughts", description, False, row_group="memory_saving_row")

    @staticmethod
    def get_inner_monologue_load_count_config_value() -> ConfigValue:
        description = """How many of the most recent private thoughts are sent to the conversation LLM.
                        Newest means the thought blocks with the highest ts= Unix timestamps in the latest thought file (same real-world clock as summaries). If no ts= markers exist, the last blocks in the file are used.
                        Thoughts are sent oldest first, so the newest thought sits closest to the conversation.
                        This does not change whether new thoughts are saved — that is controlled by Save Private Thoughts.
                        - 1: send only the most recent private thought (default).
                        - 0: do not send private thoughts to the conversation LLM, even if thought files already exist.
                        Older thoughts remain on disk. All of them are used as {previous_thoughts} when generating a new thought."""
        return ConfigValueInt(
            "inner_monologue_load_count",
            "Send Private Thoughts to LLM",
            description,
            1,
            0,
            50,
            tags=[ConfigValueTag.advanced],
        )

    @staticmethod
    def get_personal_reflection_enabled_config_value() -> ConfigValue:
        description = """Whether to generate and save a personal reflection when a conversation ends and a summary is saved.
                        Personal reflections are long-term (bio + past summaries), unlike private thoughts which focus on the latest conversation.
                        If enabled: after a summary is written, the NPC also records a first-person personal reflection, as long as that NPC already has summaries.
                        A conversation that is too short to summarize does not write a new reflection.
                        If disabled: summaries still save (when enabled), but no new personal reflections are written.
                        Whether saved reflections appear in the next conversation prompt is controlled separately by Send Personal Reflection to LLM.
                        Manual Save Personal Reflection Now and Bio Editor Generate still work when this is off.
                        Save Summary Now has its own Personal Reflection toggle and does not use this setting."""
        return ConfigValueBool("personal_reflection_enabled", "Save Personal Reflection", description, False, row_group="memory_saving_row")

    @staticmethod
    def get_personal_reflection_load_mode_config_value() -> ConfigValue:
        description = """Only the most recent personal reflection is sent to the conversation LLM — never the full history of older reflections.
                        Latest means the reflection block with the highest ts= Unix timestamp in the latest reflection file (same real-world clock as summaries). If no ts= markers exist, the last block in the file is used.
                        This does not change whether new reflections are saved — that is controlled by Save Personal Reflection.
                        - Latest: send only the most recent personal reflection at the end of the NPC's bio (default).
                        - None: do not send personal reflections to the conversation LLM, even if reflection files already exist.
                        Older reflections remain on disk. They are used only as {previous_reflection} when generating a new reflection, not during chat."""
        return ConfigValueSelection(
            "personal_reflection_load_mode",
            "Send Personal Reflection to LLM",
            description,
            "Latest",
            ["Latest", "None"],
            tags=[ConfigValueTag.advanced],
        )

    @staticmethod
    def get_random_llm_one_on_one_enabled_config_value() -> ConfigValue:
        return ConfigValueBool(
            identifier="random_llm_one_on_one_enabled",
            name="Enable Per-Conversation Random LLM Selection (One-on-One)",
            description="Enable random LLM selection from the one-on-one pool for each new one-on-one conversation.",
            default_value=False,
            tags=["random_llm", "conversation", ConfigValueTag.share_row, ConfigValueTag.advanced]
        )

    @staticmethod
    def get_random_llm_multi_npc_enabled_config_value() -> ConfigValue:
        return ConfigValueBool(
            identifier="random_llm_multi_npc_enabled",
            name="Enable Per-Conversation Random LLM Selection (Multi-NPC)",
            description="Enable random LLM selection from the multi-NPC pool for each new multi-NPC conversation.",
            default_value=False,
            tags=["random_llm", "conversation", ConfigValueTag.share_row, ConfigValueTag.advanced]
        )

    @staticmethod
    def get_random_llm_one_on_one_per_request_enabled_config_value() -> ConfigValue:
        return ConfigValueBool(
            identifier="random_llm_one_on_one_per_request_enabled",
            name="Enable Per-Request Random LLM (One-on-One)",
            description=(
                "When enabled, every request in one-on-one conversations uses a randomly selected LLM "
                "from the one-on-one pool. This overrides per-character LLM overrides for that request."
            ),
            default_value=False,
            tags=["random_llm", "conversation", ConfigValueTag.share_row, ConfigValueTag.advanced],
            row_group="random_llm_per_request_row",
        )

    @staticmethod
    def get_random_llm_multi_npc_per_request_enabled_config_value() -> ConfigValue:
        return ConfigValueBool(
            identifier="random_llm_multi_npc_per_request_enabled",
            name="Enable Per-Request Random LLM (Multi-NPC)",
            description=(
                "When enabled, every request in multi-NPC conversations uses a randomly selected LLM "
                "from the multi-NPC pool. This overrides the per-conversation multi-NPC model selection."
            ),
            default_value=False,
            tags=["random_llm", "conversation", ConfigValueTag.share_row, ConfigValueTag.advanced],
            row_group="random_llm_per_request_row",
        )

    @staticmethod
    def get_llm_pool_one_on_one_config_value() -> ConfigValue:
        return ConfigValueString(
            identifier="llm_pool_one_on_one",
            name="LLM Pool (One-on-One)",
            description="JSON array of LLM models for random selection in one-on-one conversations. Edit this JSON directly to manage your pool.\n\nExample format:\n[\n  {\"service\": \"OpenRouter\", \"model\": \"deepseek/deepseek-chat\"},\n  {\"service\": \"OpenRouter\", \"model\": \"anthropic/claude-3-haiku\"},\n  {\"service\": \"OpenAI\", \"model\": \"gpt-4o-mini\"},\n  {\"service\": \"NanoGPT\", \"model\": \"gpt-4\"}\n]",
            default_value="[]",
            tags=["random_llm", "conversation", "pool", ConfigValueTag.share_row, ConfigValueTag.advanced],
            row_group="llm_pool_row",
        )

    @staticmethod
    def get_llm_pool_multi_npc_config_value() -> ConfigValue:
        return ConfigValueString(
            identifier="llm_pool_multi_npc",
            name="LLM Pool (Multi-NPC)",
            description="JSON array of LLM models for random selection in multi-NPC conversations. Edit this JSON directly to manage your pool.\n\nExample format:\n[\n  {\"service\": \"OpenRouter\", \"model\": \"meta-llama/llama-3.1-8b-instruct\"},\n  {\"service\": \"OpenRouter\", \"model\": \"anthropic/claude-3-sonnet\"},\n  {\"service\": \"NanoGPT\", \"model\": \"gpt-4o\"}\n]",
            default_value="[]",
            tags=["random_llm", "conversation", "pool", ConfigValueTag.share_row, ConfigValueTag.advanced],
            row_group="llm_pool_row",
        )

    @staticmethod
    def get_sequential_llm_one_on_one_per_request_enabled_config_value() -> ConfigValue:
        return ConfigValueBool(
            identifier="sequential_llm_one_on_one_per_request_enabled",
            name="Enable Per-Request Sequential LLM (One-on-One)",
            description=(
                "When enabled, every request in one-on-one conversations uses the next LLM "
                "from the sequential one-on-one pool, in listed order, wrapping around after the last model. "
                "This takes priority over per-request random LLM selection. "
                "If a model fails, the next model in the pool is tried. The position resets at the start of each new conversation."
            ),
            default_value=False,
            tags=["sequential_llm", "conversation", ConfigValueTag.share_row],
            row_group="sequential_llm_per_request_row",
        )

    @staticmethod
    def get_sequential_llm_multi_npc_per_request_enabled_config_value() -> ConfigValue:
        return ConfigValueBool(
            identifier="sequential_llm_multi_npc_per_request_enabled",
            name="Enable Per-Request Sequential LLM (Multi-NPC)",
            description=(
                "When enabled, every request in multi-NPC conversations uses the next LLM "
                "from the sequential multi-NPC pool, in listed order, wrapping around after the last model. "
                "This takes priority over per-request random LLM selection. "
                "If a model fails, the next model in the pool is tried. The position resets at the start of each new conversation."
            ),
            default_value=False,
            tags=["sequential_llm", "conversation", ConfigValueTag.share_row],
            row_group="sequential_llm_per_request_row",
        )

    @staticmethod
    def get_sequential_llm_pool_one_on_one_config_value() -> ConfigValue:
        return ConfigValueString(
            identifier="sequential_llm_pool_one_on_one",
            name="Sequential LLM Pool (One-on-One)",
            description="JSON array of LLM models to iterate through in order for one-on-one conversations. Edit this JSON directly to manage your pool.\n\nExample format:\n[\n  {\"service\": \"OpenRouter\", \"model\": \"deepseek/deepseek-chat\"},\n  {\"service\": \"OpenRouter\", \"model\": \"anthropic/claude-3-haiku\"},\n  {\"service\": \"OpenAI\", \"model\": \"gpt-4o-mini\"}\n]",
            default_value="[]",
            tags=["sequential_llm", "conversation", "pool", ConfigValueTag.share_row],
            row_group="sequential_llm_pool_row",
        )

    @staticmethod
    def get_sequential_llm_pool_multi_npc_config_value() -> ConfigValue:
        return ConfigValueString(
            identifier="sequential_llm_pool_multi_npc",
            name="Sequential LLM Pool (Multi-NPC)",
            description="JSON array of LLM models to iterate through in order for multi-NPC conversations. Edit this JSON directly to manage your pool.\n\nExample format:\n[\n  {\"service\": \"OpenRouter\", \"model\": \"meta-llama/llama-3.1-8b-instruct\"},\n  {\"service\": \"OpenRouter\", \"model\": \"anthropic/claude-3-sonnet\"},\n  {\"service\": \"NanoGPT\", \"model\": \"gpt-4o\"}\n]",
            default_value="[]",
            tags=["sequential_llm", "conversation", "pool", ConfigValueTag.share_row],
            row_group="sequential_llm_pool_row",
        )

    @staticmethod
    def get_reload_character_data_config_value() -> ConfigValue:
        description = """Reload character CSV files and overrides from disk to pick up any changes.
                        This refreshes character data that is cached in memory.
                        Note: If there is an active conversation, it will be ended before reloading."""
        return ConfigValueString("reload_character_data", "Reload Character Data", description, "")

    @staticmethod
    def get_save_summary_now_config_value() -> ConfigValue:
        description = """Trigger saving a conversation summary (and log) without ending the active conversation.
                        Useful if the game crashes and Mantella doesn't receive the normal end-conversation event.
                        Use the toggles below this button to also write Inner Thoughts and/or Personal Reflection with this save.
                        Those toggles are only for this button; they do not change conversation-end behavior.
                        Note: When the conversation later ends normally, another summary may be generated again."""
        return ConfigValueString("save_summary_now", "Save Summary Now", description, "")

    @staticmethod
    def get_save_summary_now_also_save_inner_thoughts_config_value() -> ConfigValue:
        description = """When Save Summary Now is clicked, also generate and save Inner Thoughts for NPCs in the conversation.
                        This is independent of Save Private Thoughts, which only controls conversation-end saves.
                        Manual Save Inner Thoughts still works on its own."""
        return ConfigValueBool(
            "save_summary_now_also_save_inner_thoughts",
            "Also Save Inner Thoughts",
            description,
            True,
        )

    @staticmethod
    def get_save_summary_now_also_save_personal_reflection_config_value() -> ConfigValue:
        description = """When Save Summary Now is clicked, also generate and save Personal Reflections for NPCs that already have summaries.
                        This is independent of Save Personal Reflection, which only controls conversation-end saves.
                        Manual Save Personal Reflection and Bio Editor Generate still work on their own."""
        return ConfigValueBool(
            "save_summary_now_also_save_personal_reflection",
            "Also Save Personal Reflection",
            description,
            True,
        )

    @staticmethod
    def get_save_inner_thoughts_now_config_value() -> ConfigValue:
        description = """Trigger saving private inner thoughts without ending the active conversation, and without writing a new summary.
                        Useful if you want to capture the NPC's current unspoken take on the talk so far.
                        Note: When the conversation later ends normally, another thought may be generated again."""
        return ConfigValueString("save_inner_thoughts_now", "Save Inner Thoughts Now", description, "")

    @staticmethod
    def get_save_personal_reflection_now_config_value() -> ConfigValue:
        description = """Trigger saving personal reflections for every NPC in the active conversation without ending it, and without writing a new summary.
                        Uses each NPC's bio and existing summaries (including any already on file). NPCs with no summaries are skipped.
                        Note: When the conversation later ends normally, another reflection may be generated again if Save Personal Reflection is on."""
        return ConfigValueString("save_personal_reflection_now", "Save Personal Reflection Now", description, "")

    @staticmethod
    def get_real_world_timestamp_config_value() -> ConfigValue:
        description = """Display the current real-world date and time. Click 'Get Timestamp' to update the display with the current Unix timestamp (seconds since epoch)."""
        return ConfigValueString("real_world_timestamp", "Real World Timestamp", description, "")