from abc import ABC, abstractmethod
import json
import os
from pathlib import Path
from typing import Any
import pandas as pd
from src.conversation.conversation_log import conversation_log
from src.conversation.context import context as Context
from src.config.config_loader import ConfigLoader
from src.llm.sentence import Sentence
from src.games.external_character_info import external_character_info
from src.quest_tags.conditions import CheckList
import src.utils as utils
import sounddevice as sd
import soundfile as sf
import threading
import wave
import shutil
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_stories.places import Places

log = get_topic_logger(LogTopic.CHARACTERS)

class Gameable(ABC):
    """Abstract class for different implementations of games to support. 
    Make a subclass for every game that Mantella is supposed to support and implement this interface
    Anything that is specific to a certain game should end up in one of these subclasses.
    If there are new areas where a game specific handling is required, add new methods to this and implement them in all of the subclasses

    Args:
        ABC (_type_): _description_
    """
    MANTELLA_VOICE_FOLDER = "MantellaVoice00"

    @utils.time_it
    def __init__(self, config: ConfigLoader, path_to_character_df: str, mantella_game_folder_path: str):
        try:
            self.__character_df: pd.DataFrame = self.__get_character_df(path_to_character_df)
        except:
            log.error(f'Unable to read / open {path_to_character_df}. If you have recently edited this file, please try reverting to a previous version. This error is normally due to using special characters, or saving the CSV in an incompatible format.')
            input("Press Enter to exit.")
        
        self._is_vr: bool = config.game.is_vr
        self.places: Places = Places() # The indoor places of the game, once it has sent them
        if "voice_effect" not in self.__character_df.columns: # so an override file can set it: one NPC's voice effect
            self.__character_df["voice_effect"] = ""
        if "custom_voice" not in self.__character_df.columns: # so an override file can set it: the voice the voice services that copy voices use for one NPC
            self.__character_df["custom_voice"] = ""
        self.__override_files_by_name: dict[str, list[str]] = {} # The override files that changed or added each NPC, by lower case name
        # Where each row comes from, by its label in the character list (World Stories)
        self.__rows_of_original_game: set[Any] = set(self.__character_df.index[self.__character_df["author"].fillna("").astype(str).str.strip() == "Bethesda"]) if "author" in self.__character_df.columns else set()
        self.__rows_not_from_player: set[Any] = set(self.__character_df.index)
        self.__rows_with_bio_from_player: set[Any] = set()
        #Apply character overrides
        mod_overrides_folder = os.path.join(*[config.mod_path_base, self.extender_name, "Plugins","MantellaSoftware","data",f"{mantella_game_folder_path}","character_overrides"])
        self.__apply_character_overrides(mod_overrides_folder, self.__character_df.columns.values.tolist())
        self.__rows_not_from_player.update(self.__character_df.index)
        personal_overrides_folder = os.path.join(config.save_folder, f"data/{mantella_game_folder_path}/character_overrides")     
        self.__apply_character_overrides(personal_overrides_folder, self.__character_df.columns.values.tolist(), self.__rows_with_bio_from_player)

        self.__conversation_folder_path = config.save_folder + f"data/{mantella_game_folder_path}/conversations"
        self.__thoughts_folder_path = os.path.join(config.save_folder, f"data/{mantella_game_folder_path}/thoughts")
        self.__reflections_folder_path = os.path.join(config.save_folder, f"data/{mantella_game_folder_path}/reflections")
        conversation_log.game_path = self.__conversation_folder_path
    
    @property
    def character_df(self) -> pd.DataFrame:
        return self.__character_df

    def is_from_original_game(self, row: Any) -> bool:
        """Whether a row of the character list, by its label, is a character of the game itself and not of a mod"""
        return row in self.__rows_of_original_game

    def has_bio_from_player(self, row: Any) -> bool:
        """Whether the player wrote the bio in a row of the character list, by its label: in a personal override file, or as a new row while Mantella runs"""
        return row in self.__rows_with_bio_from_player or row not in self.__rows_not_from_player

    def resolve_npc_refid_by_name(self, name: str) -> str | None:
        """ShareConversation: the ref id of the NPC with this name in the character list. Only if exactly one has it, so guards and other
        shared names can't be mixed up"""
        matching_rows = self.__character_df.loc[self.__character_df['name'].astype(str).str.lower() == name.lower()]
        if matching_rows.shape[0] == 1:
            ref_id = str(matching_rows.iloc[0].get('ref_id', '') or '')
            if ref_id and ref_id.lower() != 'nan':
                return ref_id
            log.warning(f"NPC '{name}' found but has no ref_id in the character list")
        elif matching_rows.shape[0] > 1:
            log.warning(f"Several NPCs are called '{name}' ({matching_rows.shape[0]}): can't tell which one")
        else:
            log.warning(f"No NPC called '{name}' in the character list")
        return None
    
    @property
    def is_vr(self) -> bool:
        return self._is_vr
    
    @property
    @abstractmethod
    def game_name_in_filepath(self) -> str:
        """ Return the appropriate game name """
        pass
    
    @property
    @abstractmethod
    def extender_name(self) -> str:
        """ Return name of the appropriate script extender (SKSE/F4SE) """
        pass

    @abstractmethod
    def modify_sentence_text_for_game(self, text:str) -> str:
        """Modifies the text of a sentence before it is sent to the game."""
        pass

    @property
    def conversation_folder_path(self) -> str:
        return self.__conversation_folder_path

    @property
    def thoughts_folder_path(self) -> str:
        return self.__thoughts_folder_path

    @property
    def reflections_folder_path(self) -> str:
        return self.__reflections_folder_path

    @property
    def quest_check_list(self) -> CheckList:
        """The checks the game answers for quest tags. Empty for games without them"""
        return CheckList({})

    def get_quest_outcome_text(self, tag: str, slot: int) -> str | None:
        """The text of one quest tag outcome, or None if there is none"""
        return None

    def is_quest_tag_announced(self, tag: str) -> bool:
        """Whether a change of this quest tag is announced to everyone in a conversation (the `announce` column)"""
        return False

    def reload_bio_templates(self) -> tuple[str, str]:
        """Read the tag files again without ending a conversation. Returns the check list version before and after. Nothing to do for games without tags"""
        return "", ""

    def refresh_characters_with_tag(self, characters: list, tag: str, tag_outcomes: dict[str, tuple[int, int]] | None = None) -> list[str]:
        """Rebuild the bio and dynamic events of the NPCs here who have this tag. Returns their names. Nothing to do for games without tags"""
        return []

    @property
    @abstractmethod
    def image_path(self) -> str:
        """ Return the path to the image file created by in-game screenshots"""
        pass
    
    @utils.time_it
    def __get_character_df(self, file_name: str) -> pd.DataFrame:
        encoding = utils.get_file_encoding(file_name)
        character_df = pd.read_csv(file_name, engine='python', encoding=encoding)

        return character_df
    
    @abstractmethod
    def load_external_character_info(self, base_id: str, name: str, race: str, gender: int, actor_voice_model_name: str, tag_outcomes: dict[str, tuple[int, int]] | None = None,
                                     crowd_name: str = "")-> external_character_info:
        """This loads extra information about a character that can not be gained from the game. i.e. bios or voice_model_names for TTS

        Args:
            id (str): the id of the character to get the extra information from
            name (str): the name of the character to get the extra information from
            race (str): the race of the character to get the extra information from
            gender (int): the gender of the character to get the extra information from
            actor_voice_model_name (str): the ingame voice model name of the character to get the extra information from
            tag_outcomes (dict[str, tuple[int, int]] | None): the current outcome of each quest tag in the playthrough, and when it was first seen
            crowd_name (str): Skyrim only, for someone a mod or quest renamed: the name of the people built like them (Whiterun Guard),
                whose bio they use when they have none of their own. Only passed when the game sends it

        Returns:
            external_character_info: the missing information
        """
        pass    

    @abstractmethod
    def prepare_sentence_for_game(self, queue_output: Sentence, context_of_conversation: Context, config: ConfigLoader, topicID: int, isFirstLine: bool):
        """Does what ever is needed to play a sentence ingame

        Args:
            queue_output (sentence): the sentence to play
            context_of_conversation (context): the context of the conversation
            config (ConfigLoader): the current config
            topicID (int): the Mantella dialogue line to write to
            isFirstLine (bool): whether this is the first voiceline of a given response
        """
        pass

    @abstractmethod
    def is_sentence_allowed(self, text: str, count_sentence_in_text: int) -> bool:
        """Checks a sentence generated by the LLM for game specific stuff

        Args:
            text (str): the sentence text to check
            count_sentence_in_text (int): count of sentence in text

        Returns:
            bool: True if sentence is allowed, False otherwise
        """
        pass

    @abstractmethod
    def load_unnamed_npc(self, name: str, actor_race: str, actor_sex: int, ingame_voice_model:str) -> dict[str, Any]:
        """Loads a generic NPC if the NPC is not found in the CSV file

         Args:
            name (str): the name of the character
            race (str): the race of the character
            gender (int): the gender of the character
            ingame_voice_model (str): the ingame voice model name of the character

        Returns:
            dict[str, Any]: A dictionary containing NPC info (name, bio, voice_model, advanced_voice_model, voice_folder)
        """
        pass

    @abstractmethod
    def get_weather_description(self, weather_attributes: dict[str, Any]) -> str:
        """Returns a description of the current weather that can be used in the prompts

        Args:
            weather_attributes (dict[str, Any]): The json of weather attributes as transferred by the respective game

        Returns:
            str: A prose description of the weather for the LLM
        """
        pass

    @abstractmethod
    def find_best_voice_model(self, actor_race: str, actor_sex: int, ingame_voice_model: str, library_search:bool = True) -> str:
        """Returns the voice model which most closely matches the NPC

        Args:
            actor_race (str): The race of the NPC
            actor_sex (int): The sex of the NPC
            ingame_voice_model (str): The in-game voice model provided for the NPC

        Returns:
            str: The voice model which most closely matches the NPC
        """
        pass

    @utils.time_it
    def _get_matching_df_rows_matcher(self, base_id: str, character_name: str, race: str) -> pd.Series | None:
        character_name_lower = character_name.lower()
        race_lower = race.lower()
        
        full_id_len = 6
        full_id_search = base_id[-full_id_len:].lstrip('0')  # Strip leading zeros from the last 6 characters

        # Log raw inputs and normalized values used for matching
        log.debug(f"Character match input: name='{character_name}', base_id='{base_id}', race='{race}'")
        try:
            log.debug(f"Normalized values: name='{character_name_lower}', full_id_search='{full_id_search.lower()}', race='{race_lower}'")
        except Exception:
            pass

        # Function to remove leading zeros from hexadecimal ID strings
        def vectorized_remove_zeros(series):
            return series.fillna('').astype(str).str.lstrip('0')
        
        def vectorized_partial_id_match(series, length):
            str_series = series.fillna('').astype(str)
            # Create mask for strings long enough
            length_mask = str_series.str.len() >= length
            # Apply different logic based on length
            result = pd.Series('', index=series.index)  # Default to empty string
            result[length_mask] = str_series[length_mask].str[-length:].str.lstrip('0')
            result[~length_mask] = str_series[~length_mask].str.lstrip('0')
            return result.str.lower()

        df_id_cleaned = vectorized_remove_zeros(self.character_df['base_id']).str.lower()
        id_match = df_id_cleaned == full_id_search.lower()
        name_match = self.character_df['name'].astype(str).str.lower() == character_name_lower

        race_match = self.character_df['race'].astype(str).str.lower() == race_lower

        # Partial ID match with decreasing lengths
        partial_id_match = pd.Series(False, index=self.character_df.index)
        _attempted_partial_lengths = []
        for length in [5, 4, 3]:
            if partial_id_match.any():
                break
            partial_id_search = base_id[-length:].lstrip('0').lower()  # strip leading zeros from partial ID search
            partial_id_match = vectorized_partial_id_match(self.character_df['base_id'], length) == partial_id_search
            _attempted_partial_lengths.append(length)
        try:
            log.debug(f"Attempted partial ID lengths (in order): {_attempted_partial_lengths}")
        except Exception:
            pass

        ordered_matchers = {
            'name, ID, race': name_match & id_match & race_match, # match name, full ID, race (needed for Fallout 4 NPCs like Curie)
            'name, ID': name_match & id_match, # match name and full ID
            'name, partial ID, race': name_match & partial_id_match & race_match, # match name, partial ID, and race
            'name, partial ID': name_match & partial_id_match, # match name and partial ID
            'name, race': name_match & race_match, # match name and race
            'name': name_match, # match just name
            'ID': id_match # match just ID
        }

        # Log counts for each strategy to understand ambiguity or misses
        try:
            match_counts = { key: int(mask.sum()) for key, mask in ordered_matchers.items() }
            log.debug(f"Match counts by strategy: {match_counts}")
        except Exception:
            pass

        for matcher in ordered_matchers:
            view = self.character_df.loc[ordered_matchers[matcher]]
            if view.shape[0] == 1: #If there is exactly one match
                #log.info(f'Matched {character_name} in CSV by {matcher}')
                return ordered_matchers[matcher]
            
        log.debug(f"No unique match for name='{character_name}', base_id(last6)='{full_id_search}', race='{race}'. See debug match counts above.")
        return None

    @staticmethod
    def race_name(race: str) -> str:
        """The race as the character file names it ("Nord"), from the game's text for it ("[Race <NordRace (00013746)>]")"""
        try:
            return race.split('<')[1].split('Race ')[0]
        except Exception:
            return str(race)

    def _note_added_npc(self, name: str, file: str) -> None:
        """An NPC was added to an override file while Mantella runs, so the log names that file as where their bio comes from"""
        self.__note_override_file(name, file)

    @utils.time_it
    def find_character_info(self, base_id: str, character_name: str, race: str, gender: int, ingame_voice_model: str):
        log.debug(f"find_character_info input: name='{character_name}', base_id='{base_id}', race_raw='{race}', gender={gender}, ingame_voice_model='{ingame_voice_model}'")
        character_race = self.race_name(race)
        try:
            log.debug(f"find_character_info normalized race: '{character_race}'")
        except Exception:
            pass
        matcher = self._get_matching_df_rows_matcher(base_id, character_name, character_race)
        if isinstance(matcher, type(None)):
            log.debug(f"No unique CSV match for name='{character_name}', base_id='{base_id}', race='{character_race}'")
            log.info(f"Could not find {character_name} in {self.game_name_in_filepath}_characters.csv. Loading as a generic NPC.")
            character_info = self.load_unnamed_npc(character_name, character_race, gender, ingame_voice_model)
            is_generic_npc = True
        else:
            result = self.character_df.loc[matcher]
            character_info = result.to_dict('records')[0]
            override_files = self.__override_files_by_name.get(str(character_name).strip().lower(), [])
            bio_source = f"{self.game_name_in_filepath}_characters.csv" + (f" and the override file {', '.join(override_files)}" if override_files else "")
            log.info(f"The bio of {character_name} comes from {bio_source}")
            if (character_info['voice_model'] is None) or (pd.isnull(character_info['voice_model'])) or (character_info['voice_model'] == ''):
                character_info['voice_model'] = self.find_best_voice_model(race, gender, ingame_voice_model) 
            is_generic_npc = False                                   

        return character_info, is_generic_npc
    
    def __validate_override_match(self, matcher: pd.Series, override_base_id, override_race, override_name: str | None = None) -> pd.Series | None:
        """Validates that a matcher result actually matches the override's identifying fields.
        
        This prevents distinct overrides (e.g., two NPCs with same name but different IDs) from
        collapsing into a single row during override loading. Uses the same partial-ID matching
        logic as _get_matching_df_rows_matcher to ensure consistency.
        
        Args:
            matcher: Boolean series from _get_matching_df_rows_matcher
            override_base_id: base_id from the override entry (may be empty, any type)
            override_race: race from the override entry (may be empty, any type)
            override_name: name from the override entry (may be empty, any type)
            
        Returns:
            Validated matcher series, or None if validation fails
        """
        if isinstance(matcher, type(None)):
            return None
        
        # Coerce inputs to strings to handle JSON non-string values
        obid = str(override_base_id or "").strip()
        orace = str(override_race or "").strip()
        oname = str(override_name or "").strip()
            
        candidate_rows = self.character_df.loc[matcher]
        
        # Build a validation mask over the candidate rows
        validation_mask = pd.Series(True, index=candidate_rows.index)

        # Validate name if provided
        if oname:
            candidate_names = candidate_rows["name"].fillna("").astype(str).str.strip().str.lower()
            override_name_normalized = oname.lower()
            name_match_mask = candidate_names == override_name_normalized

            # If no candidate has this name, treat as "no match" so we can create a new row
            if not name_match_mask.any():
                try:
                    log.debug(
                        "Override validation: treating override as NEW row because no "
                        f"candidate name matches (override name='{oname}', "
                        f"candidates={candidate_names.unique().tolist()})"
                    )
                except Exception:
                    pass
                return None

            # Restrict candidates to rows whose name matches
            validation_mask &= name_match_mask

        # If override has no identifying info beyond name, accept the match as-is
        if not obid and not orace:
            # If we filtered by name, preserve that restriction
            if oname:
                validation_mask = validation_mask.reindex(matcher.index, fill_value=False)
                validated_matcher = matcher & validation_mask
                return validated_matcher if validated_matcher.any() else None
            return matcher
        
        # Validate base_id if provided - use same partial-ID logic as the matcher
        if obid:
            id_matched = False
            
            # Try full ID match (last 6 chars)
            override_id_normalized = obid[-6:].lstrip('0').lower()
            def normalize_df_id_full(val):
                if pd.isna(val):
                    return ""
                s = str(val)
                return s[-6:].lstrip('0').lower() if s else ""
            
            candidate_ids = candidate_rows['base_id'].apply(normalize_df_id_full)
            full_match_mask = (candidate_ids == override_id_normalized)
            
            if full_match_mask.any():
                validation_mask &= full_match_mask
                id_matched = True
            else:
                # Try partial ID matches with decreasing lengths (same as matcher)
                for length in [5, 4, 3]:
                    if len(obid) < length:
                        continue
                    override_partial = obid[-length:].lstrip('0').lower()
                    
                    def normalize_df_id_partial(val, ln=length):
                        if pd.isna(val):
                            return ""
                        s = str(val)
                        if len(s) >= ln:
                            return s[-ln:].lstrip('0').lower()
                        else:
                            return s.lstrip('0').lower()
                    
                    candidate_partial = candidate_rows['base_id'].apply(lambda v: normalize_df_id_partial(v, length))
                    partial_match_mask = (candidate_partial == override_partial)
                    
                    if partial_match_mask.any():
                        validation_mask &= partial_match_mask
                        id_matched = True
                        break
            
            # If ID was provided but no match found, reject
            if not id_matched:
                validation_mask = pd.Series(False, index=candidate_rows.index)
        
        # Validate race if provided
        if orace:
            override_race_normalized = orace.lower().strip()
            candidate_races = candidate_rows['race'].fillna('').astype(str).str.lower().str.strip()
            validation_mask &= (candidate_races == override_race_normalized)
        
        # If no candidates pass validation, treat as no match
        if not validation_mask.any():
            try:
                log.debug(f"Override validation failed: name match found but base_id/race mismatch. Override will be added as new row.")
            except Exception:
                pass
            return None
        
        # Fix mask alignment - reindex validation_mask to match full matcher index
        validation_mask = validation_mask.reindex(matcher.index, fill_value=False)
        validated_matcher = matcher & validation_mask
        return validated_matcher if validated_matcher.any() else None

    @utils.time_it
    def __note_override_file(self, name: Any, file: str) -> None:
        """For the log: which override files changed or added this NPC, each once"""
        files = self.__override_files_by_name.setdefault(str(name).strip().lower(), [])
        if file not in files:
            files.append(file)

    def __apply_character_overrides(self, overrides_folder: str, character_df_column_headers: list[str], rows_with_bio: set[Any] | None = None):
        """rows_with_bio: receives the labels of the rows whose bio one of these files wrote"""
        os.makedirs(overrides_folder, exist_ok=True)
        override_files: list[str] = os.listdir(overrides_folder)
        for file in override_files:
            try:
                filename, extension = os.path.splitext(file)
                full_path_file = os.path.join(overrides_folder,file)
                def _as_clean_str(v) -> str:
                    if v is None:
                        return ""
                    if pd.isna(v):
                        return ""
                    if not isinstance(v, str):
                        v = str(v)
                    return v.strip()

                def _append_csv(existing: str, incoming: str) -> str:
                    existing = _as_clean_str(existing)
                    incoming = _as_clean_str(incoming)
                    if not incoming:
                        return existing
                    if not existing:
                        return incoming
                    return f"{existing},{incoming}"

                if extension == ".json":
                    with open(full_path_file) as fp:
                        json_object = json.load(fp)
                        if isinstance(json_object, dict):#Otherwise it is already a list
                            json_object = [json_object]
                        for json_content in json_object:
                            content: dict[str, str] = json_content
                            # Ensure append-only `tags` can be consumed even if the base CSV didn't have the column yet
                            headers = list(character_df_column_headers)
                            if "tags" in content and "tags" not in headers:
                                headers.append("tags")
                                if "tags" not in self.character_df.columns:
                                    self.character_df["tags"] = ""
                            name = content.get("name", "")
                            base_id = content.get("base_id", "")
                            race = content.get("race", "")
                            matcher = self._get_matching_df_rows_matcher(base_id, name, race)
                            # Validate that the match actually corresponds to this override's identifying fields
                            matcher = self.__validate_override_match(matcher, base_id, race, name)
                            self.__note_override_file(name, file)
                            if isinstance(matcher, type(None)): #character not in csv, add as new row
                                row = []
                                for entry in headers:
                                    value = content.get(entry, "")
                                    row.append(value)
                                self.character_df.loc[len(self.character_df.index)] = row
                            else: #character is in csv, update row
                                if rows_with_bio is not None and _as_clean_str(content.get("bio")):
                                    rows_with_bio.update(self.character_df.loc[matcher].index)
                                for entry in headers:
                                    value = content.get(entry, None)
                                    if entry == "tags":
                                        incoming = _as_clean_str(value)
                                        if incoming:
                                            existing_series = self.character_df.loc[matcher, entry] if entry in self.character_df.columns else ""
                                            try:
                                                existing_value = existing_series.iloc[0]  # type: ignore[attr-defined]
                                            except Exception:
                                                existing_value = existing_series
                                            combined = _append_csv(existing_value, incoming)
                                            self.character_df.loc[matcher, entry] = combined
                                    else:
                                        # Default overwrite behavior (including `tags`)
                                        incoming = _as_clean_str(value)
                                        if incoming:
                                            self.character_df.loc[matcher, entry] = incoming
                elif extension == ".csv":
                    extra_df = self.__get_character_df(full_path_file)
                    # Ensure append-only `tags` can be consumed even if the base CSV didn't have the column yet
                    headers = list(character_df_column_headers)
                    if "tags" in extra_df.columns and "tags" not in headers:
                        headers.append("tags")
                        if "tags" not in self.character_df.columns:
                            self.character_df["tags"] = ""
                    for i in range(extra_df.shape[0]):#for each row in df
                        name = self.get_string_from_df(extra_df.iloc[i], "name")
                        base_id = self.get_string_from_df(extra_df.iloc[i], "base_id")
                        race = self.get_string_from_df(extra_df.iloc[i], "race")
                        matcher = self._get_matching_df_rows_matcher(base_id, name, race)
                        # Validate that the match actually corresponds to this override's identifying fields
                        matcher = self.__validate_override_match(matcher, base_id, race, name)
                        self.__note_override_file(name, file)
                        if isinstance(matcher, type(None)): #character not in csv, add as new row
                            row = []
                            for entry in headers:
                                value = self.get_string_from_df(extra_df.iloc[i], entry)
                                row.append(value)
                            self.character_df.loc[len(self.character_df.index)] = row
                        else: #character is in csv, update row
                            if rows_with_bio is not None and _as_clean_str(extra_df.iloc[i].get("bio")):
                                rows_with_bio.update(self.character_df.loc[matcher].index)
                            for entry in headers:
                                value = extra_df.iloc[i].get(entry, None)
                                if entry == "tags":
                                    incoming = _as_clean_str(value)
                                    if incoming:
                                        existing_series = self.character_df.loc[matcher, entry] if entry in self.character_df.columns else ""
                                        try:
                                            existing_value = existing_series.iloc[0]  # type: ignore[attr-defined]
                                        except Exception:
                                            existing_value = existing_series
                                        combined = _append_csv(existing_value, incoming)
                                        self.character_df.loc[matcher, entry] = combined
                                else:
                                    incoming = _as_clean_str(value)
                                    if incoming:
                                        self.character_df.loc[matcher, entry] = incoming
            except Exception as e:
                log.warning(f"Could not load character override file '{file}' in '{overrides_folder}'. Most likely there is an error in the formating of the file. Error: {e}")

    @utils.time_it
    def _create_all_voice_folders(self, mod_path: str, voice_folder_col: str):
        all_voice_folders = self.character_df[voice_folder_col]
        all_voice_folders = all_voice_folders.loc[all_voice_folders.notna()]
        example_folder = os.path.join(mod_path, self.MANTELLA_VOICE_FOLDER)
        set_of_voice_folders = set()
        for voice_folder in all_voice_folders:
            voice_folder = str.strip(voice_folder)
            if voice_folder and not set_of_voice_folders.__contains__(voice_folder):
                set_of_voice_folders.add(voice_folder)
                in_game_voice_folder_path = os.path.join(mod_path, voice_folder)
                if not os.path.exists(in_game_voice_folder_path):
                    os.mkdir(in_game_voice_folder_path)
                    for file_name in os.listdir(example_folder):
                        source_file_path = os.path.join(example_folder, file_name)
                        if os.path.isfile(source_file_path):
                            shutil.copy(source_file_path, in_game_voice_folder_path)

    @staticmethod
    @utils.time_it
    def get_string_from_df(iloc, column_name: str) -> str:
        entry = iloc.get(column_name, "")
        if pd.isna(entry): entry = ""
        elif not isinstance(entry, str): entry = str(entry)
        return entry        

    @staticmethod
    @utils.time_it
    def play_audio_async(filename: str, volume: float = 0.5):
        """
        Play audio file asynchronously with volume control
        
        Args:
            filename (str): Path to audio file
            volume (float): Volume multiplier (0.0 to 1.0)
        """
        def audio_thread():
            data, samplerate = sf.read(filename)
            data = data * volume
            sd.play(data, samplerate)
            
        thread = threading.Thread(target=audio_thread)
        thread.start()

    @staticmethod
    @utils.time_it
    def send_muted_voiceline_to_game_folder(audio_file: str, filename: str, voice_folder_path: str):
        """
        Save muted voiceline to game folder, keeping the audio duration of the original file
        
        Args:
            audio_file (str): Path to the audio file
            filename (str): Name of the audio file to save in the game folder
            voice_folder_path (str): Game path to save the muted audio file to
        """
        # Create a muted version of the wav file
        with wave.open(audio_file, 'rb') as wav_file:
            params = wav_file.getparams()
            frames = wav_file.readframes(wav_file.getnframes())
        
        # Create muted frames (all zeros) with same length as original
        muted_frames = b'\x00' * len(frames)

        # Save muted wav file to game folder
        with wave.open(os.path.join(voice_folder_path, f"{filename}.wav"), 'wb') as muted_wav:
            muted_wav.setparams(params)
            muted_wav.writeframes(muted_frames)

    @utils.time_it
    def hot_swap_settings(self, config: ConfigLoader) -> bool:
        """Attempts to hot-swap settings without reloading character data.
        
        Args:
            config: Updated config loader instance
            
        Returns:
            bool: True if hot-swap was successful, False otherwise
        """
        try:
            # Update VR setting
            self._is_vr = config.game.is_vr
            
            # Update conversation folder path
            mantella_game_folder_path = self.game_name_in_filepath.capitalize()
            self.__conversation_folder_path = config.save_folder + f"data/{mantella_game_folder_path}/conversations"
            self.__thoughts_folder_path = os.path.join(config.save_folder, f"data/{mantella_game_folder_path}/thoughts")
            self.__reflections_folder_path = os.path.join(config.save_folder, f"data/{mantella_game_folder_path}/reflections")
            conversation_log.game_path = self.__conversation_folder_path
            
            log.debug(f"{self.__class__.__name__} hot-swap completed successfully")
            return True
            
        except Exception as e:
            log.error(f"{self.__class__.__name__} hot-swap failed: {e}")
            return False
