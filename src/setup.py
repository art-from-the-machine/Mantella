import configparser
import os
from typing import Hashable
import src.utils as utils
import pandas as pd
import sys
from src.config.config_loader import ConfigLoader
from src.config.definitions.game_definitions import GAME_TAB_SETTINGS, started_inside_game_folder
from src.logs.console_window import WINDOWS_TERMINAL_TIP, is_classic_console
from src.logs.log_setup import ILogSetup, MantellaLogSetup
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

log = get_topic_logger(LogTopic.STARTUP)

WRONG_START_MESSAGE = """Mantella was started the wrong way, so it stops here.
Started like this, it can't find the game's folders: NPCs would stay silent while their subtitles race by.

Close this window, then start Skyrim through SKSE. Mantella starts by itself with the game.
Game already running? In the game, go to Esc > System > Mod Configuration > Mantella > Advanced > Restart Mantella.exe."""


def wrong_start_message(is_exe: bool, arguments: list[str], exe_folder: str) -> str | None:
    """Mantella.exe started some other way than by the game (e.g. double-clicked in Mod Organizer 2's own mod folder) would read the game's
    folders from the Game tab, which can name the wrong mod's folder: the NPCs' lines go where the game doesn't look. It stops with
    WRONG_START_MESSAGE instead. Run from the source code (not the exe), the Game tab is used as before"""
    if not is_exe or "--integrated" in arguments or started_inside_game_folder(exe_folder):
        return None
    return WRONG_START_MESSAGE


def settings_problem_message(config: ConfigLoader) -> str:
    """Why Mantella can't start: each setting that is wrong and what is wrong with it, and for the Game tab's settings, how to avoid setting them"""
    lines = ["Mantella can't start until these settings are fixed:"]
    for identifier, problems in config.definitions.constraint_violations.items():
        try:
            name = config.definitions.get_config_value_definition(identifier).name
        except Exception:
            name = identifier
        for problem in problems:
            text = "\n    ".join(line.strip() for line in problem.strip().splitlines())
            lines.append(f"- {name}: {text}")
    if any(identifier in GAME_TAB_SETTINGS for identifier in config.definitions.constraint_violations):
        lines.append("Mantella finds the game and mod folders by itself when the game starts it, or when you start Mantella.exe from Mod Organizer 2. "
                     f"Started any other way, set them on the Game tab: http://localhost:{config.port}/ui")
    return "\n".join(lines)


class MantellaSetup:
    def __init__(self):
        self.save_folder = ""
        self.config = None
        self.language_info = {}

    def initialise(self, config_file, logging_file, language_file, version: str, log_setup: ILogSetup | None = None) -> tuple[ConfigLoader, dict[Hashable, str]]:
        '''Initialize Mantella with configuration, logging, and language settings'''
        self._set_cwd_to_exe_dir()
        self.log_setup = log_setup or MantellaLogSetup()
        self.log_setup.catch_early_problems() # The log only starts once the settings say what it shows
        self.save_folder = utils.get_my_games_directory(self._get_custom_user_folder())
        self.config = ConfigLoader(self.save_folder, config_file)
        self.log_setup.start(os.path.join(self.save_folder, logging_file), version, self.config.log_choices)
        self.config.use_log_setup(self.log_setup)
        self.config.log_loaded_settings()

        log.info(f'Mantella Remake v{version}')
        log.info(f'''Mantella.exe running in: 
    {os.getcwd()}
    config.ini, logging.log, and conversation histories available in:
    {self.save_folder}''')
        log.info(f'''Mantella currently running for {self.config.game.display_name}. Mantella mod files located in: 
    {self.config.mod_path}''')
        set_voice_folder = os.path.join(self.config.mod_path_base, "Sound", "Voice", "Mantella.esp")
        if os.path.normcase(os.path.normpath(self.config.mod_path)) != os.path.normcase(os.path.normpath(set_voice_folder)): # the same folder can be written with / or \
            log.info(f"NPC lines go in that mod's folder, not {self.config.mod_path_base} from the Game tab, as Mod Organizer 2 has the game play its voice files")
        if is_classic_console():
            log.info(WINDOWS_TERMINAL_TIP)
        if not self.config.have_all_config_values_loaded_correctly:
            log.error(settings_problem_message(self.config))

        # clean up old instances of exe runtime files
        utils.cleanup_mei(self.config.remove_mei_folders)
        utils.cleanup_tmp(self.config.save_folder+'data\\tmp')
        utils.cleanup_tmp(os.getenv('TMP')+'\\voicelines') # cleanup temp voicelines

        self.language_info = self._get_language_info(language_file, self.config.language)
        
        return self.config, self.language_info

    def _set_cwd_to_exe_dir(self):
        '''Set the current working directory to the executable's directory if running as exe'''
        if getattr(sys, 'frozen', False): # if exe and not Python script
            # change the current working directory to the executable's directory
            os.chdir(os.path.dirname(sys.executable))

    def _get_custom_user_folder(self) -> str:
        '''Find Mantella's saved data folder from configuration file if it exists'''
        file_name = "custom_user_folder.ini"
        if not os.path.exists(file_name):
            return ""

        user_folder_config = configparser.ConfigParser()
        try:
            user_folder_config.read(file_name, encoding='utf-8')
            
        except Exception as e:
            utils.play_error_sound()
            log.error(repr(e))
            log.error(f"Unable to read / open '{file_name}'. If you have recently edited this file, please try reverting to a previous version. This error is normally due to using special characters.")
            log.warning("Using default user folder in '../Documents/My Games/Mantella/'.")
            return ""      
        
        try:
            return user_folder_config.get("UserFolder","custom_user_folder")
        except Exception as e:
            utils.play_error_sound()
            log.error(f"Could not find option 'custom_user_folder' in section 'UserFolder' in '{file_name}'.")
            log.warning("Using default user folder in '../Documents/My Games/Mantella/'.")
            return ""

    def _get_language_info(self, file_name, language) -> dict[Hashable, str]:
        language_df = pd.read_csv(file_name)
        try:
            language_info: dict[Hashable, str] = language_df.loc[language_df['alpha2']==language].to_dict('records')[0]
            return language_info
        except:
            log.error(f"Could not load language '{language}'. Please set a valid language in config.ini\n")
            return {}
