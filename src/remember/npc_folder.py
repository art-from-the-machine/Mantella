import os
import re
import src.utils as utils


class NpcFolder:
    """Which folder holds an NPC's memories (summaries, heard lines) in one playthrough.
    The 'Name - ref_id' folder when it exists, else the older 'Name' folder when only that exists, else a new 'Name - ref_id' folder.
    Everything kept for an NPC must use the same choice: writing into a new 'Name - ref_id' folder next to an older 'Name' one would
    make the summaries switch to the new, empty folder"""

    def __init__(self, conversation_folder_path: str):
        self.__conversation_folder_path: str = conversation_folder_path

    @staticmethod
    def base_name(name: str) -> str:
        """The name without the number the game adds to repeated names ("Whiterun Guard 2" -> "Whiterun Guard")"""
        return utils.remove_trailing_number(name)

    def path(self, world_id: str, name: str, ref_id: str) -> str:
        """ref_id: '' for somebody the player has never met and whose ref id isn't known (World Stories). The folder then only has the name,
        so they find it when the player talks to them for the first time. A folder with name and ref id is used if there is exactly one"""
        base_name = NpcFolder.base_name(name)
        if not ref_id:
            return self.__path_without_ref_id(world_id, base_name)
        name_ref_path = self.__folder(world_id, f'{base_name} - {ref_id}')
        if os.path.exists(name_ref_path):
            return name_ref_path
        name_path = self.__folder(world_id, base_name)
        if os.path.exists(name_path):
            return name_path
        return name_ref_path

    def __path_without_ref_id(self, world_id: str, base_name: str) -> str:
        world_folder = os.path.join(self.__conversation_folder_path, world_id)
        folder_names = os.listdir(world_folder) if os.path.isdir(world_folder) else []
        pattern = re.compile(re.escape(base_name) + r" - [0-9A-F]{6}", re.IGNORECASE)
        with_ref_id = [folder_name for folder_name in folder_names if pattern.fullmatch(folder_name)]
        return self.__folder(world_id, with_ref_id[0] if len(with_ref_id) == 1 and base_name not in folder_names else base_name)

    def __folder(self, world_id: str, folder_name: str) -> str:
        return os.path.join(self.__conversation_folder_path, world_id, folder_name).replace(os.sep, '/')
