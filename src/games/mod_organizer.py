"""Which mod's voice files the game plays, when the mods are in Mod Organizer 2 and Mantella wasn't started by the game.

Mantella writes each NPC line over a voice file in the mod's folder. Started by the game, it writes into the game's own Data folder, so it
always writes over the file the game plays. Started any other way (from its source code), it only knows the folder on the Game tab. With
two mods that have these files (the original Mantella under Mantella Remake), the game plays the one higher in Mod Organizer 2's order, so
NPCs would say that mod's stand-in ("Safe travels") for every line. Read-only: nothing of Mod Organizer 2's is changed.
"""
import glob
import os
import re

INI_FILE = "ModOrganizer.ini"
LINE_FILES = os.path.join("Sound", "Voice", "Mantella.esp", "MantellaVoice00", "MantellaDi_*.wav") # The files NPC lines are written over


def has_line_files(mod_folder: str) -> bool:
    return bool(glob.glob(os.path.join(glob.escape(mod_folder), LINE_FILES)))


def _selected_profile(ini_path: str) -> str | None:
    """The profile's name, written as selected_profile=@ByteArray(Default), or without @ByteArray in older versions"""
    with open(ini_path, encoding="utf-8", errors="replace") as file:
        found = re.search(r'(?m)^selected_profile="?(?:@ByteArray\((.*)\)|(.*?))"?\s*$', file.read())
    return (found.group(1) or found.group(2)) if found else None


def mod_with_played_voice_files(mod_folder: str) -> str | None:
    """The folder of the mod whose voice files the game plays: Mod Organizer 2's Overwrite folder, else the enabled mod highest in its
    order that has them. *mod_folder*: the folder set on the Game tab. None when that folder isn't one of Mod Organizer 2's mods, or its
    files can't be read: the folder set is used then"""
    if not mod_folder:
        return None
    mods = os.path.dirname(os.path.abspath(mod_folder))
    organizer = os.path.dirname(mods)
    try:
        profile = _selected_profile(os.path.join(organizer, INI_FILE))
        if not profile:
            return None
        with open(os.path.join(organizer, "profiles", profile, "modlist.txt"), encoding="utf-8-sig") as file:
            lines = file.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    # The list's first mod wins over the ones below it. "+" is an enabled mod, "-" a disabled one or a separator
    enabled = [os.path.join(mods, line[1:].strip()) for line in lines if line.startswith("+")]
    for folder in [os.path.join(organizer, "overwrite"), *enabled]:
        if has_line_files(folder):
            return folder
    return None
