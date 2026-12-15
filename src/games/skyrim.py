import os
import shutil
from typing import Any, List, Tuple

import pandas as pd
from src.conversation.context import context as Context
from src.character_manager import Character
from src.config.config_loader import ConfigLoader
from src.llm.sentence import Sentence
from src.games.external_character_info import external_character_info
from src.games.gameable import Gameable
from src.games import new_npc_bios, voice_checks
import src.utils as utils
from src.config.definitions.tts_definitions import TTSEnum
from src.bio_template_manager import BioTemplateManager, effective_tags, split_tags
from src.config.definitions.llm_definitions import AutoQuestTagOutcomesEnum
from src.quest_tags.conditions import CheckList, build_ref_to_base_map
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

log = get_topic_logger(LogTopic.CONVERSATION)
characters_log = get_topic_logger(LogTopic.CHARACTERS)
actions_log = get_topic_logger(LogTopic.ACTIONS)


def _filled(value: Any) -> str:
    """A skyrim_characters.csv cell as text: an empty one is '' (pandas reads it as nan, a number)"""
    if value is None or pd.isna(value):
        return ''
    text = str(value).strip()
    return '' if text.lower() == 'nan' else text


class Skyrim(Gameable):
    DIALOGUELINE1_FILENAME = "MantellaDi_MantellaDialogu_00001D8B_1"
    DIALOGUELINE2_FILENAME = "MantellaDi_MantellaDialogu_0018B644_1"

    #Weather constants
    KEY_CONTEXT_WEATHER_ID = "mantella_weather_id"
    KEY_CONTEXT_WEATHER_CLASSIFICATION = "mantella_weather_classification"
    WEATHER_CLASSIFICATIONS = ["The weather is pleasant.",
                              "The sky is cloudy.",
                              "It is rainy.",
                              "It is snowing."]

    def __init__(self, config: ConfigLoader):
        super().__init__(config, 'data/Skyrim/skyrim_characters.csv', "Skyrim")
        self.__tts_service: TTSEnum = config.tts_service
        self.__image_analysis_filepath = ""

        # Initialize bio template manager with override support
        # Use resolve_path() to handle packaged exe correctly
        bio_templates_path = os.path.join(utils.resolve_path(), 'data', 'Skyrim', 'bio_templates')
        characters_log.debug(f"Skyrim: Initializing BioTemplateManager with path: {bio_templates_path}")
        self.__bio_templates_path = bio_templates_path
        self.__bio_template_manager = BioTemplateManager(bio_templates_path, config)
        self.__config = config
        try:
            voice_checks.log_voice_folder(config.mod_path, getattr(config, "mod_path_base", config.mod_path), self.MANTELLA_VOICE_FOLDER,
                                          [self.DIALOGUELINE1_FILENAME, self.DIALOGUELINE2_FILENAME], getattr(config, "is_run_integrated", False))
        except Exception:
            log.exception("Voice checks: couldn't look at the folder NPC lines are written into")

        # Quest tag conditions, turned into the list of checks the game answers
        self.__check_list = CheckList(self.__bio_template_manager.get_outcome_codes(), build_ref_to_base_map(self.character_df))
        self.__check_list.log_unreadable()
        self.__empty_check_list = CheckList({})

        try:
            weather_file = 'data/Skyrim/skyrim_weather.csv'
            encoding = utils.get_file_encoding(weather_file)
            self.__weather_table: pd.DataFrame = pd.read_csv(weather_file, engine='python', encoding=encoding)
        except:
            log.error(f'Unable to read / open "data/Skyrim/skyrim_weather.csv". If you have recently edited this file, please try reverting to a previous version. This error is normally due to using special characters, or saving the CSV in an incompatible format.')
            input("Press Enter to exit.")

        try:
            # The animations the Emote action (Advanced Actions) can play: the ones marked with x in the enabled column
            idles_file = 'data/Skyrim/skyrim_idles.csv'
            encoding = utils.get_file_encoding(idles_file)
            self.__idles_table: pd.DataFrame = pd.read_csv(idles_file, engine='python', encoding=encoding)
        except Exception:
            log.warning(f'Unable to read / open "data/Skyrim/skyrim_idles.csv". The Emote action will not be available.')
            self.__idles_table = pd.DataFrame()

    @property
    def extender_name(self) -> str:
        return 'SKSE'
    
    @property
    def game_name_in_filepath(self) -> str:
        return 'skyrim'

    @property
    def image_path(self) -> str:
        return self.__image_analysis_filepath
       
    def modify_sentence_text_for_game(self, text:str) -> str:
        skyrim_max_character = 500
        if len(text) > skyrim_max_character:
            abbreviated = text[0:skyrim_max_character-3] + "..."
            return abbreviated
        else:
            return text

    def expand_bio_with_tags(self, base_bio: str, tags_string: str, tag_outcomes: dict[str, tuple[int, int]] | None = None) -> str:
        """Append static tag-template text to a raw bio, matching in-game character load."""
        return self.__bio_template_manager.expand_bio_with_tags(base_bio, tags_string, tag_outcomes)

    def extract_dynamic_events(self, tags_string: str, tag_outcomes: dict[str, tuple[int, int]] | None = None) -> List[Tuple[int, str]]:
        """Timestamped tag-event lines, matching what in-game character load stores for the memory timeline."""
        return self.__bio_template_manager.extract_dynamic_events(tags_string, tag_outcomes)

    @property
    def quest_check_list(self) -> CheckList:
        """Empty when Auto Quest Tag Outcomes is Off or tag reading is disabled, so the game checks nothing"""
        if self.__config.enable_character_tag_reading and self.__config.auto_quest_tag_outcomes != AutoQuestTagOutcomesEnum.OFF:
            return self.__check_list
        return self.__empty_check_list

    def get_quest_outcome_text(self, tag: str, slot: int) -> str | None:
        return self.__bio_template_manager.get_outcome_text(tag, slot)

    def is_quest_tag_announced(self, tag: str) -> bool:
        return tag not in self.__bio_template_manager.no_announce

    def reload_bio_templates(self) -> tuple[str, str]:
        """Read the bio template files again and rebuild the quest checks, without ending a conversation (the Tag Editor's Save).

        The new manager and check list replace the old ones in one step each, so a conversation running
        on another thread never sees a half-loaded tag list. The game gets the new check list at the next
        conversation start, like after Reload Character Data. Unreadable conditions aren't logged again here.

        Returns:
            The version of the check list the game should have, before and after
        """
        old_version = self.quest_check_list.version
        manager = BioTemplateManager(self.__bio_templates_path, self.__config)
        check_list = CheckList(manager.get_outcome_codes(), build_ref_to_base_map(self.character_df))
        self.__bio_template_manager = manager
        self.__check_list = check_list
        return old_version, self.quest_check_list.version

    def refresh_characters_with_tag(self, characters: list[Character], tag: str, tag_outcomes: dict[str, tuple[int, int]] | None = None) -> list[str]:
        """Rebuild the bio and dynamic events of the NPCs here who have this tag, from the tag files as they are now.

        Used after the Tag Editor saves, so NPCs in a running conversation use the new text from their next reply.
        Returns the names of the NPCs that were rebuilt.
        """
        refreshed: list[str] = []
        for character in characters:
            if character.is_player_character or character.is_generic_npc:
                continue
            try:
                character_info, is_generic_npc = self.find_character_info(character.base_id, character.name, character.race, character.gender, character.in_game_voice_model)
            except Exception as e:
                characters_log.warning(f"Tag Editor: could not look up {character.name} to refresh their tags: {e}")
                continue
            if is_generic_npc:
                continue
            npc_tags = effective_tags(character_info.get("tags", ""), character_info.get("tags_overwrite", ""))
            if tag not in split_tags(npc_tags):
                continue
            character.bio = self.expand_bio_with_tags(character_info["bio"], npc_tags, tag_outcomes)
            # Also when there are none now, so removed events don't linger
            character.set_custom_character_value('mantella_dynamic_tag_events', self.extract_dynamic_events(npc_tags, tag_outcomes))
            refreshed.append(character.name)
        return refreshed

    @utils.time_it
    def load_external_character_info(self, base_id: str, name: str, race: str, gender: int, ingame_voice_model: str, tag_outcomes: dict[str, tuple[int, int]] | None = None,
                                     crowd_name: str = "") -> external_character_info:
        character_info, is_generic_npc = self.find_character_info(base_id, name, race, gender, ingame_voice_model)
        if is_generic_npc and crowd_name:
            crowd = self.crowd_bio(name, crowd_name, base_id, self.race_name(race), character_info['bio'])
            if crowd:
                character_info = {**character_info, **crowd}
                characters_log.info(f"{name} has no bio of their own, so they use the bio of {crowd_name}")
        actor_voice_model_name = ingame_voice_model.split('<')[1].split(' ')[0]

        # Process bio with tags if they exist
        base_bio = character_info["bio"]
        # `tags` accumulates across overrides; `tags_overwrite`, when set, fully replaces it
        npc_tags = effective_tags(character_info.get("tags", ""), character_info.get("tags_overwrite", ""))

        expanded_bio = self.expand_bio_with_tags(base_bio, npc_tags, tag_outcomes)

        # Extract dynamic tag events (timestamped event lines) for the memory timeline
        dynamic_tag_events = self.__bio_template_manager.extract_dynamic_events(npc_tags, tag_outcomes)

        # Handle pandas NaN values in CSV
        tts_service_value = character_info.get('tts_service', '')
        if pd.isna(tts_service_value) or str(tts_service_value).strip().lower() == 'nan':
            tts_service_value = ''

        llm_service_value = character_info.get('llm_service', '')
        if pd.isna(llm_service_value) or str(llm_service_value).strip().lower() == 'nan':
            llm_service_value = ''

        llm_model_value = character_info.get('model', '')
        if pd.isna(llm_model_value) or str(llm_model_value).strip().lower() == 'nan':
            llm_model_value = ''

        voice_effect_value = character_info.get('voice_effect', '')
        if pd.isna(voice_effect_value) or str(voice_effect_value).strip().lower() == 'nan':
            voice_effect_value = ''

        # The voice cells too: an empty one reached the voice services as nan, a number, and broke the NPC's lines (Redoran Guard, no advanced_voice_model)
        voice_accent_value = character_info.get('voice_accent', None)
        return external_character_info(name, is_generic_npc, expanded_bio, actor_voice_model_name, _filled(character_info['voice_model']), _filled(character_info['skyrim_voice_folder']),
                                       _filled(character_info['advanced_voice_model']), None if voice_accent_value is None else _filled(voice_accent_value),
                                       tts_service_value, llm_service_value, llm_model_value, dynamic_tag_events=dynamic_tag_events, voice_effect=str(voice_effect_value).strip(),
                                       custom_voice=_filled(character_info.get('custom_voice', '')))
    
    @utils.time_it
    def find_best_voice_model(self, actor_race: str | None, actor_sex: int | None, ingame_voice_model: str, library_search:bool = True) -> str:
        voice_model = ''


        actor_voice_model = ingame_voice_model
        if '(' in actor_voice_model and ')' in actor_voice_model:
            actor_voice_model_id = actor_voice_model.split('(')[1].split(')')[0]
        else:
            actor_voice_model_id = actor_voice_model  
        if '<' in actor_voice_model:
            actor_voice_model_name = actor_voice_model.split('<')[1].split(' ')[0]
        else:
            actor_voice_model_name = actor_voice_model 
        #Filtering out endsdiwth Race because depending on the source of the method call it may be present.
        if actor_race and 'Race <' in actor_race:
            actor_race = actor_race.split('Race <', 1)[1].split(' ')[0]
            if actor_race.endswith('Race'):
                actor_race = actor_race[:actor_race.rfind('Race')].strip()
        else:
            actor_race = actor_race

        if self.__tts_service == TTSEnum.XVASYNTH: 
            male_voice_model_dictionary=Skyrim.MALE_VOICE_MODELS_XVASYNTH
            female_voice_model_dictionary = Skyrim.FEMALE_VOICE_MODELS_XVASYNTH
        elif self.__tts_service == TTSEnum.PIPER:
            male_voice_model_dictionary=Skyrim.MALE_VOICE_MODELS_PIPERTTS
            female_voice_model_dictionary = Skyrim.FEMALE_VOICE_MODELS_PIPERTTS
        else: #Assume XTTS or another voice model that is not yet implemented at this time
            male_voice_model_dictionary=Skyrim.MALE_VOICE_MODELS_XTTS
            female_voice_model_dictionary = Skyrim.FEMALE_VOICE_MODELS_XTTS


        if library_search:
            for key in Skyrim.VOICE_MODEL_IDS:
                # using endswith because sometimes leading zeros are ignored
                if actor_voice_model_id.endswith(key):
                    voice_model = Skyrim.VOICE_MODEL_IDS[key]
                    return voice_model
            # if voice_model not found in the voice model ID list, search for it in skyrim_characters.csv
            voice_model = self.__first_filled('skyrim_voice_folder', actor_voice_model_name, 'voice_model')
        
        if voice_model == '':
            voice_model = self.dictionary_match(female_voice_model_dictionary, male_voice_model_dictionary, actor_race, actor_sex)

        return voice_model
    
    def __first_filled(self, match_column: str, value: str, wanted_column: str) -> str:
        """The wanted column of the first skyrim_characters.csv row whose match column is value. Rows that leave the wanted column
        empty are skipped: Dremora Merchant has the DLC2MaleDarkElfCynical voice folder but no voice model. '' when no row has one"""
        try:
            rows = self.character_df.loc[self.character_df[match_column].astype(str).str.lower() == str(value).lower(), wanted_column]
        except KeyError:
            return ''
        return next((str(found).strip() for found in rows if not pd.isna(found) and str(found).strip()), '')

    def dictionary_match(self, female_voice_model_dictionary: dict, male_voice_model_dictionary: dict, actor_race: str | None, actor_sex: int | None) -> str:
        if actor_race is None:
            actor_race = "Nord"
        if actor_sex is None:
            actor_sex = 0
        modified_race_key = actor_race + "Race"
        
        if actor_sex == 1:
            voice_model = female_voice_model_dictionary.get(modified_race_key, 'Female Nord')
        else:
            voice_model = male_voice_model_dictionary.get(modified_race_key, 'Male Nord')

        return voice_model

    @utils.time_it
    def load_unnamed_npc(self, name: str, actor_race: str, actor_sex: int, ingame_voice_model:str) -> dict[str, Any]:
        """Load generic NPC if character cannot be found in skyrim_characters.csv"""
        # unknown == I couldn't find the IDs for these voice models

        voice_model = self.find_best_voice_model(actor_race, actor_sex, ingame_voice_model)

        # search for relavant skyrim_voice_folder for voice_model, else assume it is simply the voice_model name without spaces
        skyrim_voice_folder = self.__first_filled('voice_model', voice_model, 'skyrim_voice_folder') or voice_model.replace(' ','')
        
        character_info = {
            'name': name,
            'bio': f'You are a {"male" if actor_sex==0 else "female"} {actor_race if actor_race.lower() != name.lower() else ""} {name}.',
            'voice_model': voice_model,
            'advanced_voice_model': '',
            'voice_accent': 'en',
            'skyrim_voice_folder': skyrim_voice_folder,
        }

        return character_info

    def crowd_bio(self, name: str, crowd_name: str, base_id: str, race_name: str, one_line: str) -> dict[str, str] | None:
        """The bio of someone a mod or quest renamed ("Njordunn the Fox, Whiterun Guard"), from the people built like them (Whiterun Guard):
        the one line they'd get, then that bio, with its tags. The row is the one an NPC called crowd_name with the same base and race
        gets, so a renamed Imperial soldier gets the row for their kind of soldier. None when there's no such row, or it has no bio"""
        crowd_name = (crowd_name or "").strip()
        if not crowd_name or crowd_name.lower() == name.strip().lower():
            return None
        matcher = self._get_matching_df_rows_matcher(base_id, crowd_name, race_name)
        if matcher is None:
            return None
        row = self.character_df.loc[matcher].iloc[0]
        if _filled(row.get('name', '')).lower() != crowd_name.lower(): # found by the ID alone: another person's row
            return None
        bio = _filled(row.get('bio', ''))
        if not bio:
            return None
        return {'bio': f"{one_line}\n{crowd_name}: {bio}", 'tags': _filled(row.get('tags', '')), 'tags_overwrite': _filled(row.get('tags_overwrite', ''))}

    def save_bio_for_new_npc(self, name: str, base_id: str, ref_id: str, race: str, gender: int, ingame_voice_model: str, path: str,
                             own_name: bool = False, crowd_name: str = "") -> bool:
        """Save the short bio an NPC with no bio gets ("You are a female Breton Aveline.") to the override file at path, and add them to the
        character list now, so they load from it and show up in the Bio Editor. False when they have a bio by now or the file already has them.
        own_name: a mod or quest named this one person, but their base is shared by many (every Whiterun guard). They're saved without
        the base ID, so they're found by their name alone and no other guard can get their bio by the shared ID.
        crowd_name: the name of the people built like them (Whiterun Guard). The bio they got from them is what's saved, with its tags,
        since their own row is used from then on.
        Raises if the file can't be read or written"""
        race_name = self.race_name(race)
        if self._get_matching_df_rows_matcher(base_id, name, race_name) is not None: # added since they were loaded, e.g. in the Bio Editor
            return False
        if own_name and (self.character_df['name'].astype(str).str.strip().str.lower() == name.strip().lower()).any():
            # A name that's on the character list already (Bandit, Hired Thug) is a crowd's, not this person's
            characters_log.info(f"{name} has a name that's already on the character list, so no bio was saved for them")
            return False
        info = self.load_unnamed_npc(name, race_name, gender, ingame_voice_model)
        crowd = self.crowd_bio(name, crowd_name, base_id, race_name, info['bio']) if crowd_name else None
        # The voice model is left empty: it's picked for the voice service in use each time, as for NPCs with no bio
        entry = {
            'name': name,
            'base_id': '' if own_name else base_id,
            'race': race_name,
            'bio': crowd['bio'] if crowd else info['bio'],
            'gender': 'Male' if gender == 0 else 'Female',
            'ref_id': ref_id,
            'skyrim_voice_folder': info['skyrim_voice_folder'],
            'voice_accent': info['voice_accent'],
        }
        for column in ('tags', 'tags_overwrite'): # only when there are some, so a file without these columns isn't rewritten for nothing
            if crowd and crowd[column]:
                entry[column] = crowd[column]
        if not new_npc_bios.add_entry(path, entry):
            return False
        df = self.character_df
        with new_npc_bios._write_lock: # the Bio Editor adds rows here too, under the same lock, so two new rows can't take the same place
            new_index = int(df.index.max()) + 1 if len(df.index) else 0 # past the last row, so no row is written over
            df.loc[new_index] = [entry.get(str(column), '') for column in df.columns]
        self._note_added_npc(name, os.path.basename(path))
        return True

    @utils.time_it
    def prepare_sentence_for_game(self, queue_output: Sentence, context_of_conversation: Context, config: ConfigLoader, topicID: int, isFirstLine: bool = False):
        """Save voicelines and subtitles to the correct game folders"""

        audio_file = queue_output.voice_file
        if not os.path.exists(audio_file):
            voice_checks.note_no_voice_file(queue_output.speaker.name, topicID, audio_file)
            return
        
        mod_folder = config.mod_path
        speaker: Character = queue_output.speaker

        if config.save_audio_data_to_character_folder:
            voice_folder_path = os.path.join(mod_folder, queue_output.speaker.in_game_voice_model)
            if not os.path.exists(voice_folder_path):
                log.warning(f"{voice_folder_path} has been created for the first time. Please restart Skyrim to interact with this NPC.")
                log.info("Creating voice folders...")
                self._create_all_voice_folders(mod_folder, "skyrim_voice_folder")
        else:
            voice_folder_path = os.path.join(mod_folder, self.MANTELLA_VOICE_FOLDER)
        os.makedirs(voice_folder_path, exist_ok=True)

        filename = self.DIALOGUELINE1_FILENAME
        if topicID == 2:
            filename = self.DIALOGUELINE2_FILENAME
        destination = os.path.join(voice_folder_path, f"{filename}.wav")
        checking = voice_checks.is_voice_checks_on()
        before = voice_checks.describe_file(destination) if checking else ""
        if not config.save_audio_data_to_character_folder and not os.path.exists(destination):
            voice_checks.note_voice_file_missing(destination)

        is_muted = config.fast_response_mode and isFirstLine
        if is_muted:
            self.play_audio_async(audio_file, volume=config.fast_response_mode_volume/100)
            self.send_muted_voiceline_to_game_folder(audio_file, filename, voice_folder_path)
        else:
            shutil.copyfile(audio_file, destination)

        lip = "none made for this line: the one already there stays"
        try:
            shutil.copyfile(audio_file.replace(".wav", ".lip"), os.path.join(voice_folder_path, f"{filename}.lip"))
            lip = "copied"
        except Exception as e:
            # only warn on failure
            pass
        if checking:
            voice_checks.log_voice_file_written(speaker.name, topicID, audio_file, destination, before, is_muted, lip)
        
        try:
            #os.remove(audio_file)
            os.remove(audio_file.replace(".wav", ".lip"))
        except Exception as e:
            # only warn on failure
            pass

        log.debug(f"{speaker.name} should speak")

    @utils.time_it
    def hot_swap_settings(self, config: ConfigLoader) -> bool:
        """Attempts to hot-swap settings without reloading character data.
        
        Args:
            config: Updated config loader instance
            
        Returns:
            bool: True if hot-swap was successful, False otherwise
        """
        try:
            # Update base game settings first
            if not super().hot_swap_settings(config):
                return False
            
            # Update Skyrim specific settings
            self.__tts_service = config.tts_service
            self.__config = config
            # Note: __image_analysis_filepath is empty for Skyrim, no update needed
            
            log.debug("Skyrim hot-swap completed successfully")
            return True
            
        except Exception as e:
            log.error(f"Skyrim hot-swap failed: {e}")
            return False

    @utils.time_it
    def is_sentence_allowed(self, text: str, count_sentence_in_text: int) -> bool:
        if ('assist' in text) and (count_sentence_in_text > 0):
            log.debug(f"'assist' keyword found. Ignoring sentence: {text.strip()}")
            return False
        return True
    
    def __playable_idles(self) -> pd.DataFrame:
        """The rows of data/Skyrim/skyrim_idles.csv Emote can play: marked with x in the enabled column, with a form ID of Skyrim.esm. An ID
        starting with xx belongs to another plugin, which the game script can't load"""
        if self.__idles_table.empty:
            return self.__idles_table
        table = self.__idles_table
        enabled = table['enabled'].astype(str).str.lower().str.strip() == 'x'
        readable = table['id'].astype(str).str.strip().str.fullmatch(r'[0-9a-fA-F]{1,8}')
        return table.loc[enabled & readable]

    def get_enabled_idle_names(self) -> list[str]:
        """The animations Emote can play: the idle names with at least one playable row (see __playable_idles)"""
        playable = self.__playable_idles()
        return [] if playable.empty else playable['idle_name'].unique().tolist()

    def resolve_idle_id(self, idle_name: str) -> int | None:
        """The form ID of an idle name's animation, a random one of its playable rows if there are several. None if there is none"""
        playable = self.__playable_idles()
        if playable.empty:
            return None
        matched = playable.loc[playable['idle_name'].astype(str).str.lower() == idle_name.lower()]
        if matched.shape[0] < 1:
            return None
        idle_id = int(str(matched.sample(n=1).iloc[0]['id']).strip(), 16)
        actions_log.debug(f"Resolved idle name '{idle_name}' to ID {idle_id}")
        return idle_id

    @utils.time_it
    def get_weather_description(self, weather_attributes: dict[str, Any]) -> str:
        if weather_attributes.__contains__(self.KEY_CONTEXT_WEATHER_ID):
            weather_id: str = weather_attributes[self.KEY_CONTEXT_WEATHER_ID]
            weather_id = utils.convert_to_skyrim_hex_format(weather_id)
            id_match = self.__weather_table['id'].astype(str).str.lower() == weather_id.lower()
            view = self.__weather_table.loc[id_match]
            if view.shape[0] == 1: #If there is exactly one match
                records = view.to_dict('records')[0]
                return records["description"]
        if weather_attributes.__contains__(self.KEY_CONTEXT_WEATHER_CLASSIFICATION):
            weather_classification: int = weather_attributes[self.KEY_CONTEXT_WEATHER_CLASSIFICATION]
            if weather_classification >= 0 and weather_classification < len(self.WEATHER_CLASSIFICATIONS):
                return self.WEATHER_CLASSIFICATIONS[weather_classification]
        return ""


    MALE_VOICE_MODELS_XVASYNTH: dict[str, str] = {
        'ArgonianRace': 'Male Argonian',
        'BretonRace': 'Male Even Toned',
        'DarkElfRace': 'Male Dunmer',
        'HighElfRace': 'Male Elf Haughty',
        'ImperialRace': 'Male Even Toned',
        'KhajiitRace': 'Male Khajiit',
        'NordRace': 'Male Nord',
        'OrcRace': 'Male Orc',
        'RedguardRace': 'Male Even Toned',
        'WoodElfRace': 'Male Young Eager',
    }
    FEMALE_VOICE_MODELS_XVASYNTH: dict[str, str]  = {
        'ArgonianRace': 'Female Argonian',
        'BretonRace': 'Female Even Toned',
        'DarkElfRace': 'Female Dark Elf',
        'HighElfRace': 'Female Elf Haughty',
        'ImperialRace': 'Female Even Toned',
        'KhajiitRace': 'Female Khajiit',
        'NordRace': 'Female Nord',
        'OrcRace': 'Female Orc',
        'RedguardRace': 'Female Sultry',
        'WoodElfRace': 'Female Young Eager',
    }
    MALE_VOICE_MODELS_XTTS: dict[str, str] = {
        'ArgonianRace': 'Male Argonian',
        'BretonRace': 'Male Even Toned',
        'DarkElfRace': 'Male Dark Elf',
        'HighElfRace': 'Male Elf Haughty',
        'ImperialRace': 'Male Even Toned',
        'KhajiitRace': 'Male Khajiit',
        'NordRace': 'Male Nord',
        'OrcRace': 'Male Orc',
        'RedguardRace': 'Male Even Toned',
        'WoodElfRace': 'Male Young Eager',
    }
    FEMALE_VOICE_MODELS_XTTS: dict[str, str]  = {
        'ArgonianRace': 'Female Argonian',
        'BretonRace': 'Female Even Toned',
        'DarkElfRace': 'Female Dark Elf',
        'HighElfRace': 'Female Elf Haughty',
        'ImperialRace': 'Female Even Toned',
        'KhajiitRace': 'Female Khajiit',
        'NordRace': 'Female Nord',
        'OrcRace': 'Female Orc',
        'RedguardRace': 'Female Sultry',
        'WoodElfRace': 'Female Young Eager',
    }
    MALE_VOICE_MODELS_PIPERTTS: dict[str, str] = {
        'ArgonianRace': 'Male Argonian',
        'BretonRace': 'Male Even Toned',
        'DarkElfRace': 'Male Dark Elf',
        'HighElfRace': 'Male Elf Haughty',
        'ImperialRace': 'Male Even Toned',
        'KhajiitRace': 'Male Khajiit',
        'NordRace': 'Male Nord',
        'OrcRace': 'Male Orc',
        'RedguardRace': 'Male Even Toned',
        'WoodElfRace': 'Male Young Eager',
    }
    FEMALE_VOICE_MODELS_PIPERTTS: dict[str, str]  = {
        'ArgonianRace': 'Female Argonian',
        'BretonRace': 'Female Even Toned',
        'DarkElfRace': 'Female Dark Elf',
        'HighElfRace': 'Female Elf Haughty',
        'ImperialRace': 'Female Even Toned',
        'KhajiitRace': 'Female Khajiit',
        'NordRace': 'Female Nord',
        'OrcRace': 'Female Orc',
        'RedguardRace': 'Female Sultry',
        'WoodElfRace': 'Female Young Eager',
    }



    VOICE_MODEL_IDS = {
        '0002992B':	'Dragon',
        '2470000': 'Male Dark Elf Commoner',
        '18469': 'Male Dark Elf Cynical',
        '00013AEF':	'Female Argonian',
        '00013AE3':	'Female Commander',
        '00013ADE':	'Female Commoner',
        '00013AE4':	'Female Condescending',
        '00013AE5': 'Female Coward',
        '00013AF3':	'Female Dark Elf',
        'unknown': 'Female Dark Elf Commoner',
        '00013AF1':	'Female Elf Haughty',
        '00013ADD':	'Female Even Toned',
        '00013AED':	'Female Khajiit',
        '00013AE7':	'Female Nord',
        '00013AE2':	'Female Old Grumpy',
        '00013AE1':	'Female Old Kindly',
        '00013AEB':	'Female Orc',
        '00013BC3':	'Female Shrill',
        '00012AE0':	'Female Sultry',
        'unknown': 'Female Vampire',
        '00013ADC':	'Female Young Eager',
        '00013AEE':	'Male Argonian',
        'unknown': 'Male Bandit',
        '00013ADA':	'Male Brute',
        '00013AD8':	'Male Commander',
        '00013AD3': 'Male Commoner',
        '000EA266': 'Male Commoner Accented',
        '00013AD9':	'Male Condescending',
        '00013ADB':	'Male Coward',
        '00013AF2':	'Male Dark Elf Commoner',
        'unknown': 'Male Dark Elf Cynical',
        '00013AD4':	'Male Drunk',
        '00013AF0':	'Male Elf Haughty',
        '00013AD2':	'Male Even Toned',
        '000EA267':	'Male Even Toned Accented',
        '000AA8D3':	'Male Guard', # not in csv
        '00013AEC':	'Male Khajiit',
        '00013AE6':	'Male Nord',
        '000E5003':	'Male Nord Commander',
        '00013AD7':	'Male Old Grumpy',
        '00013AD6':	'Male Old Kindly',
        '00013AEA':	'Male Orc',
        '00013AD5':	'Male Sly Cynical',
        '0001B55F':	'Male Soldier',
        'unknown': 'Male Vampire',
        'unknown': 'Male Warlock',
        '00012AD1':	'Male Young Eager',
    }
