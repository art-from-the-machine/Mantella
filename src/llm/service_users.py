"""Where one of Your LLM services is still used, besides the LLM Service lists: the LLM pools (random and sequential) and characters'
llm_service column. Remove service is refused while anything uses it, as a pool or a character would otherwise ask an address that
is gone. Model profiles don't count: a profile only holds settings for a service's model and never picks a service by itself"""
from __future__ import annotations

import json
import os
from typing import Any, Callable

import pandas as pd

from src.bio_template_manager import file_encoding
from src.config.definitions.game_definitions import GameEnum
from src.llm.llm_services import normalized

POOL_SETTINGS = ("llm_pool_one_on_one", "llm_pool_multi_npc", "sequential_llm_pool_one_on_one", "sequential_llm_pool_multi_npc")
NAMED_CHARACTERS = 3 # Remove service names this many characters, then says how many more


def pools_using(definitions: Any, name: str) -> list[str]:
    """The LLM pools with an entry for the service, by their setting names"""
    found = []
    for identifier in POOL_SETTINGS:
        try:
            setting = definitions.get_config_value_definition(identifier)
            entries = json.loads(setting.value or "[]")
        except Exception:
            continue
        if isinstance(entries, list) and any(isinstance(entry, dict) and normalized(entry.get("service")) == normalized(name) for entry in entries):
            found.append(setting.name)
    return found


def character_files(config: Any) -> list[str]:
    """Every file that can give a character an llm_service: the game's character list, then the mods' and the player's override folders"""
    game = getattr(getattr(config, "game", None), "base_game", GameEnum.SKYRIM)
    folder = "Fallout4" if game == GameEnum.FALLOUT4 else "Skyrim"
    files = [f"data/{folder}/{folder.lower()}_characters.csv"]
    extender = "F4SE" if game == GameEnum.FALLOUT4 else "SKSE"
    for base, parts in ((getattr(config, "mod_path_base", ""), (extender, "Plugins", "MantellaSoftware")), (getattr(config, "save_folder", ""), ())):
        overrides = os.path.join(str(base or ""), *parts, "data", folder, "character_overrides")
        if base and os.path.isdir(overrides):
            files.extend(os.path.join(overrides, file) for file in sorted(os.listdir(overrides)))
    return files


def characters_using(files: list[str], name: str) -> list[str]:
    """The characters whose llm_service is the service, in the order found, each once. A file that can't be read is skipped"""
    found: list[str] = []
    for path in files:
        for row in _rows(path):
            character = str(row.get("name") or "").strip()
            if character and character not in found and normalized(row.get("llm_service")) == normalized(name):
                found.append(character)
    return found


def characters_text(characters: list[str]) -> str:
    """How Remove service names the characters: "Lydia's character file", "the character files of Lydia, Serana and 4 more" """
    if len(characters) == 1:
        return f"{characters[0]}'s character file"
    named = characters[:NAMED_CHARACTERS]
    more = len(characters) - len(named)
    names = named + [f"{more} more"] if more else named
    return "the character files of " + ", ".join(names[:-1]) + " and " + names[-1]


def where_used(definitions: Any, name: str, files: Callable[[], list[str]]) -> list[str]:
    """The pools and the characters (as one entry) that use the service"""
    found = pools_using(definitions, name)
    characters = characters_using(files(), name)
    if characters:
        found.append(characters_text(characters))
    return found


def _rows(path: str) -> list[dict]:
    try:
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            return []
        extension = os.path.splitext(path)[1].lower()
        if extension == ".csv":
            table = pd.read_csv(path, engine="python", encoding=file_encoding(path), dtype=str)
            if "llm_service" not in table.columns:
                return []
            return table.fillna("").to_dict("records")
        if extension == ".json":
            with open(path, "r", encoding="utf-8-sig") as fp:
                content = json.load(fp)
            items = content if isinstance(content, list) else [content]
            return [item for item in items if isinstance(item, dict)]
    except Exception:
        pass
    return []
