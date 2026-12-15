"""Voice checks, while the Voices log is at Full: what happens to each NPC line on its way to the player, to find out why NPCs are silent
while their subtitles race by.

Mantella writes each line over a voice file in Mantella-Spell's folder (Sound\\Voice\\Mantella.esp\\MantellaVoice00), and the game plays
it from there while the NPC has the MantellaVoice00 voice type. If the game reads another copy of that file, or looks in another folder,
the NPC is silent and the subtitle only shows for a moment. Logged here: the folder at startup, each file Mantella writes (what it was
before and after), and what the game itself found (MantellaConversation's voice checks and MantellaSubtitles.dll's), which the game
sends with its next request

How to read them, for one line. Match the program's "written at" entry with the game's "Line N by ..." entries by speaker and topic:
- "has no voice file": the voice service made nothing for the line, so the old file plays.
- The game's "Before Say" file (size, time) differs from the program's "after": the game reads another copy of Mantella-Spell (installed
  twice, or the program writes into a folder the game doesn't use). A .fuz or .xwm the game can open plays instead of the .wav too.
- The game's file matches, but "voice type then" isn't MantellaVoice00, or the voice file it picked is in another folder: the voice type
  wasn't in place when the line began (switched back too early, or "read back" shows another mod changed it).
- "Never began", or the speaker's other lines (a scene, the game's own dialogue) began meanwhile: the NPC was busy and Say was dropped or
  cut off.
- "Heard for" about 1070 ms (the length of Mantella-Spell's own placeholder files), or the length of the line before: the game played
  an old copy it kept, not the new file.
- MantellaSubtitles.dll's "no sound (invalid handle)" and "no response read" mean nothing: a game where voices work reads the same.
  Compare instead with a working game: there the talking check sees the NPC talking about 100 ms after Say, and each line is "heard
  for" about its own length. A line the talking check never sees, that lasts far longer than its length, wasn't voiced.
- No .lip file next to the .wav doesn't silence a line: a working game with the .lip files taken away still voiced every line.
- 16, 24 and 44.1 kHz .wav files all play: the sample rate doesn't silence a line either.
- Body not loaded, or far from the player: the line plays but can't be heard.
- "NPC speaking too long" or a long "waited" with the talking check never seeing them stop: the 30 second waits between lines; a slow
  "0.01 s wait" means the game's scripts are busy, which slows every check."""
import logging
import os
import sys
from datetime import datetime
from typing import Any

import soundfile as sf

from src.http.communication_constants import communication_constants as comm_consts
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

voices_log = get_topic_logger(LogTopic.VOICES)

VOICE_FILE_KINDS = (".wav", ".lip", ".fuz", ".xwm") # The game plays a .fuz or .xwm too, if it finds one with the line's name

_warned_missing: set[str] = set() # Voice files already warned about this session


def is_voice_checks_on() -> bool:
    """The Voices log is at Full. The game is told with each init reply and the replies when a save loads, and checks its lines only then"""
    return voices_log.isEnabledFor(logging.DEBUG)


def clock(timestamp: float) -> str:
    """A time of day with milliseconds, as the game's logs and MantellaSubtitles.dll write them"""
    return datetime.fromtimestamp(timestamp).strftime("%H:%M:%S.%f")[:-3]


def describe_file(path: str) -> str:
    """One file: its size, when it last changed and, for a .wav, how long it plays. "missing" if it isn't there"""
    try:
        stat = os.stat(path)
    except OSError:
        return "missing"
    text = f"{stat.st_size} bytes, changed at {clock(stat.st_mtime)}"
    if path.lower().endswith(".wav"):
        try:
            info = sf.info(path)
            text += f", {info.duration:.2f} s, {info.samplerate} Hz, {info.channels} channel(s), {info.subtype}"
        except Exception as error:
            text += f", not readable as a wav ({error})"
    return text


def how_started(is_run_integrated: bool) -> str:
    if "--integrated" in sys.argv:
        return "started by the game"
    if is_run_integrated:
        return "not started by the game, but from inside the game's Data folder"
    return "not started by the game: the folders come from the Game tab"


def log_voice_folder(mod_path: str, mod_path_base: str, voice_folder: str, file_names: list[str], is_run_integrated: bool) -> None:
    """At startup: the folder Mantella writes NPC lines into and what is in it, at Full. Warns, whatever the log choice, when the voice
    files Mantella-Spell puts there are missing: then the game reads Mantella-Spell's files from another folder"""
    folder = os.path.join(mod_path, voice_folder)
    missing = [name + ".wav" for name in file_names if not os.path.exists(os.path.join(folder, name + ".wav"))
               and os.path.join(folder, name + ".wav") not in _warned_missing] # Once a session: saving the settings sets up the game again
    if missing:
        _warned_missing.update(os.path.join(folder, name) for name in missing)
        voices_log.warning(f"Mantella-Spell's voice files are missing from {folder} ({', '.join(missing)}). Mantella writes NPC lines over "
                           "them, and the game plays them from there. If NPCs are silent while their subtitles race by, the game reads "
                           "Mantella-Spell from another folder: check that Mantella-Spell is installed only once.")
    if not is_voice_checks_on():
        return
    lines = [f"Voice checks: Mantella writes NPC lines into {folder}",
             f"Mantella.exe was {how_started(is_run_integrated)}, from {os.getcwd()}",
             f"Mantella.esp in {mod_path_base}: {'yes' if os.path.exists(os.path.join(mod_path_base, 'Mantella.esp')) else 'NO'}"]
    for name in file_names:
        for kind in VOICE_FILE_KINDS:
            lines.append(f"{name}{kind}: {describe_file(os.path.join(folder, name + kind))}")
    try:
        plugins = sorted(entry for entry in os.listdir(mod_path_base) if entry.lower().startswith("mantella") and entry.lower().endswith((".esp", ".esm", ".esl")))
        lines.append(f"Mantella plugins in that Data folder: {', '.join(plugins) or 'none'}")
    except OSError as error:
        lines.append(f"Couldn't list the Data folder: {error}")
    try:
        # Folders named after other voice types (Save Audio Data to Character Folder) with the same file names: used while an NPC keeps its own voice type
        others = [entry for entry in os.listdir(mod_path) if entry != voice_folder and os.path.isdir(os.path.join(mod_path, entry))
                  and any(os.path.exists(os.path.join(mod_path, entry, name + kind)) for name in file_names for kind in VOICE_FILE_KINDS)]
        lines.append(f"Other voice folders in {mod_path} with these file names: {len(others)}" + (f" ({', '.join(sorted(others)[:20])})" if others else ""))
    except OSError as error:
        lines.append(f"Couldn't list {mod_path}: {error}")
    voices_log.debug("\n    ".join(lines))


def note_voice_file_missing(destination: str) -> None:
    """The file a line is written over wasn't there before. Warned once a session for each file"""
    if destination in _warned_missing:
        return
    _warned_missing.add(destination)
    voices_log.warning(f"Mantella-Spell's voice file wasn't in its place before Mantella wrote an NPC line there: {destination}. "
                       "If NPCs are silent while their subtitles race by, the game reads Mantella-Spell from another folder: check that "
                       "Mantella-Spell is installed only once.")


def note_no_voice_file(speaker: str, topic_id: int, audio_file: str) -> None:
    """At Full: a line with no voice file to write, so the file already there plays (or the last line's, if it is still the same)"""
    if is_voice_checks_on():
        voices_log.debug(f"Voice check: {speaker}'s line (topic {topic_id}) has no voice file ({audio_file or 'none made'}), so nothing was "
                         "written for the game: it plays the file already there")


def log_voice_file_written(speaker: str, topic_id: int, source: str, destination: str, before: str, is_muted: bool, lip: str) -> None:
    """At Full: one line written for the game, so the game's own checks of what it played can be compared with it"""
    if not is_voice_checks_on():
        return
    kind = " (a silent copy: Fast Response Mode plays the line from Mantella)" if is_muted else ""
    voices_log.debug(f"Voice check: {speaker}'s line (topic {topic_id}) written at {clock(datetime.now().timestamp())}{kind}\n"
                     f"    from: {source} ({describe_file(source)})\n"
                     f"    over: {destination}\n"
                     f"    before: {before}\n"
                     f"    after: {describe_file(destination)}\n"
                     f"    lip file: {lip}")


def log_game_voice_checks(received_json: dict[str, Any] | None) -> None:
    """What the game found about its lines since its last request, if the request carries it"""
    if not received_json:
        return
    checks = received_json.get(comm_consts.KEY_GAME_VOICE_CHECKS)
    if not checks or not isinstance(checks, list):
        return
    voices_log.debug("Voice checks from the game:\n" + "\n".join(f"    {check}" for check in checks))
