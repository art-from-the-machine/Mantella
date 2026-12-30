"""Two in-game tests of the player in World Stories. The game plays them by itself, and MantellaSoftware runs as always. This script stands on
both sides of it:

- It is the AI service (story_stand_in.py). Nothing goes to a real one, so the test costs nothing, and the story is the same every time.
- It passes the messages of the game on to MantellaSoftware (game_link.py) and records them.
- It begins the test with a story about Hulda, with Mikael and Farengar in it.

Your playthrough stays as it is: the test has a World ID of its own, so its story and its memories are in a folder of their own.
MantellaSoftware listens on another port during the test, so nothing your own saves send reaches it.

People from a story who want to talk to the player (MantellaStoryTest.psc in Mantella-Spell, about 20 minutes). After the second step of the
story Hulda wants to talk to the player, after the third all three of them, and after the fourth nobody:

    python tests/ingame/story_player/story_player_ingame.py run --game "<Skyrim folder>"

A story that waits for the player (MantellaStoryWaitTest.psc, about 4 minutes). Its second step is only written once the player has not come:

    python tests/ingame/story_player/story_player_ingame.py waiting --game "<Skyrim folder>"

Then follow the steps it prints. The NPCs' lines are silent. At the end it prints PASS or FAIL for each check and puts your config.ini back.
If it stops halfway, "cleanup" does that. Nothing is deleted: what the test made is moved to another folder."""
import argparse
import glob
import os
import re
import shutil
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Callable

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from src.game_manager import GameStateManager # noqa: E402
from src.http.communication_constants import communication_constants as comm_consts # noqa: E402
from src.quest_tags.history import write_json # noqa: E402
from src.world_stories.story import DriveText, MemoryEntry, OtherPerson, PersonRef, Story, StoryStep # noqa: E402
from src.world_stories.story_store import FILE_NAME, Record # noqa: E402
from tests.ingame.actions.actions_ingame import is_mantella_running, settings_for_test as settings_for_actions, wait_for_mantella_to_stop # noqa: E402
from tests.ingame.silent_voice import start_silent_voice # noqa: E402
from tests.ingame.story_player.game_link import start_game_link # noqa: E402
from tests.ingame.story_player.story_stand_in import (GAME, GAME_MASTER, JUDGE, MODEL, NOTE, NPC, OTHER, SOMEBODY_COMES, STORY_WAITS, SUMMARY, WAITING, # noqa: E402
                                                      WISHES, WRITER, Entry, Recording, StoryPlan, judged_step, start_story_stand_in, written_step)
from tests.ingame.talk_settings.talk_settings_ingame import LOG_SETTINGS, TIME_FORMAT, Report, default_mantella_folder, read_log, write_settings # noqa: E402
from tests.world_stories.story_world import since_last_step # noqa: E402

BACKUP_FILE = "config.ini.bak-story-test" # In Mantella's folder: your config.ini before the test
RECORDING_FILE = "story_test_recording.jsonl" # In Mantella's folder: everything that happened
STAND_IN_PORT = 5123
GAME_PORT = 5124 # Where the game sends its messages during the test (MantellaStoryTest.TEST_PORT)
MANTELLA_PORT = 5125 # Where MantellaSoftware listens during the test
WORLD_ID = 987654 # MantellaStoryTest.TEST_WORLD. The game puts the player's name in front of it
MIDDLE_SAVE = "mps_middle" # MantellaStoryTest.MIDDLE_SAVE

HULDA = PersonRef("Hulda", "013BA3", "01A66E")
MIKAEL = PersonRef("Mikael", "01A670", "01A671")
FARENGAR = PersonRef("Farengar Secret-Fire", "013BBB", "01A67E")

# The checks MantellaStoryTest notes, by id. A check that never shows counts as failed: the test stopped before it
CHECKS = ["plugin-town", "plugin-distance", "plugin-other-town", "plugin-follower", "plugin-disabled", "plugin-village", "plugin-dungeon", "plugin-open-country",
          "nobody-yet", "message", "message-repeats", "sneaking", "comes", "walks-up", "message-pauses", "too-short", "once-a-day", "messages-off", "other-town",
          "next-day", "talked", "three-people", "one-at-a-time", "one-is-done", "one-per-arrival", "not-free", "from-afar", "fight",
          "older-save", "older-save-comes", "older-save-talked", "next-step"]
VISITS = 5 # How many conversations begin because somebody comes, at least
# Those of MantellaStoryWaitTest
WAITING_CHECKS = ["nobody-yet", "both-wait", "both-stand", "talked", "both-stay", "put-back", "waits-again", "other-meeting", "not-there", "at-jorrvaskr", "met",
                  "both-again", "follower", "days-over"]

START = comm_consts.KEY_REQUESTTYPE_STARTCONVERSATION
DAY, NEWS = comm_consts.KEY_REQUESTTYPE_WORLDSTORIES_DAY, comm_consts.KEY_REQUESTTYPE_WORLDSTORIES_NEWS
INITIATIVE, NPC_EVENT = comm_consts.KEY_REQUESTTYPE_NPCINITIATIVE, comm_consts.KEY_REQUESTTYPE_NPCEVENT


def settings_for_test(stand_in_port: int = STAND_IN_PORT, mantella_port: int = MANTELLA_PORT) -> dict[str, str]:
    """Every model is the stand-in, as in the test of the actions, but memories are saved and World Stories is on"""
    url = f"http://127.0.0.1:{stand_in_port}/v1"
    story_requests = {"world_stories_writer": WRITER, "world_stories_judge": JUDGE, "world_events_writer": OTHER, "world_events_judge": OTHER, "proofread": OTHER}
    settings = settings_for_actions(stand_in_port)
    settings.update({key: OTHER for key in settings if key.endswith("model") and settings[key] not in ("True", "False")})
    for name, model in story_requests.items():
        settings.update({f"{name}_llm_api": url, f"{name}_model": model, f"{name}_custom_token_count": "64000", f"apply_profile_{name}": "False"})
    settings.update({
        "model": NPC, "multi_npc_model": NPC, "summary_model": SUMMARY, "game_master_model": GAME_MASTER, "summary_custom_token_count": "64000",
        "port": str(mantella_port), "conversation_summary_enabled": "True", "proofread": "False", "world_events_enabled": "False",
        "world_stories_enabled": "True", "world_stories_at_once": "1", "world_stories_additional": "0", "world_stories_new_per_day": "0", # So no other story begins
        "world_stories_days_shortest": "2", "world_stories_days_longest": "2", "world_stories_pause_minutes": "0", "world_stories_most_steps": "6",
    })
    return settings


# Blank unless the player has written something, and then not found by write_settings
SETTINGS_TO_BLANK = {"world_stories_leave_out": "", "world_stories_want": ""}


# --- The story the test begins with ---

def first_story(day: int) -> Story:
    """It has had its first step the day before, and the second one is due the day after"""
    before = max(0, day - 1)
    step = StoryStep(before, "Hulda finds three empty barrels in the cellar of the Bannered Mare and asks Mikael about them.", memories=[
        MemoryEntry(HULDA, "Hulda found three empty barrels in her cellar. Mikael did not want to talk about them."),
        MemoryEntry(MIKAEL, "Hulda asked Mikael about three empty barrels in her cellar. Mikael did not want to talk about them."),
        MemoryEntry(FARENGAR, "Farengar Secret-Fire heard that three barrels were emptied in the Bannered Mare.")])
    return Story(number=1, title="The Empty Barrels", main=HULDA, drive=DriveText("test", "Test", "Hulda wants to know something"),
                 just_happened="Three barrels in the cellar are empty.", goal="Hulda wants to find out who emptied them.", reason="They were expensive.",
                 loses_if_fails="She has to pay for them herself.", obstacle="Nobody admits to it.", why_no_easy_way_out="Nobody has seen anything.",
                 others=[OtherPerson(MIKAEL, "Mikael wants to be left alone.", "He sings in the inn."), OtherPerson(FARENGAR, "Farengar needs a barrel.", "He buys things from the inn.")],
                 steps=[step], hold="whiterun_hold", last_step=6, next_step_day=day + 1, tag="")


def conversations_folder(mantella_folder: str) -> str:
    return os.path.join(mantella_folder, "data", "Skyrim", "conversations")


def begin_story(mantella_folder: str, first_message: dict[str, Any]) -> None:
    """Writes the story into the folder of the test's playthrough, before MantellaSoftware hears of it for the first time"""
    world_id = GameStateManager.WORLD_ID_CLEANSE_REGEX.sub("", str(first_message[comm_consts.KEY_STARTCONVERSATION_WORLDID]))
    if not world_id.endswith(str(WORLD_ID)):
        raise ValueError(f"This is not the test's playthrough: {world_id}")
    path = os.path.join(conversations_folder(mantella_folder), world_id, FILE_NAME)
    if os.path.exists(path):
        raise ValueError(f"The test's playthrough has a story already: {path}")
    day = int(first_message[comm_consts.KEY_WORLDSTORIES_DAY])
    record = Record(player_name=str(first_message[comm_consts.KEY_WORLDSTORIES_PLAYERNAME]), next_number=2, stories=[first_story(day)])
    write_json(path, asdict(record))
    print(f"  (Day {day}: the test's story begins)")


# --- The results ---

def names_in(entry: Entry) -> tuple[str, list[str]]:
    """The player, and everybody else in a conversation that starts"""
    actors = entry.data.get(comm_consts.KEY_ACTORS) or []
    player = next((actor[comm_consts.KEY_ACTOR_NAME] for actor in actors if actor.get(comm_consts.KEY_ACTOR_ISPLAYER)), "")
    return player, [actor[comm_consts.KEY_ACTOR_NAME] for actor in actors if not actor.get(comm_consts.KEY_ACTOR_ISPLAYER)]


def noted(entries: list[Entry], note: str) -> int:
    """The place of a note. After the last one if it never came"""
    return next((i for i, entry in enumerate(entries) if entry.kind == NOTE and entry.what.lower() == note.lower()), len(entries))


def sent(entries: list[Entry], *types: str) -> int:
    return sum(entry.kind == GAME and entry.what in types for entry in entries)


def check_notes(entries: list[Entry], report: Report, checks: list[str] = CHECKS) -> None:
    """What the test in the game has found"""
    results: dict[str, str] = {}
    for entry in entries:
        found = re.match(r"(PASS|FAIL|SKIP) (\S+) ?(.*)", entry.what, re.IGNORECASE | re.DOTALL) if entry.kind == NOTE else None
        if found and not results.get(found.group(2).lower(), "").startswith("FAIL"):
            results[found.group(2).lower()] = f"{found.group(1).upper()} {found.group(3)}"
    for check_id in checks:
        result = results.pop(check_id, "FAIL never checked (the test stopped before it)")
        if result.startswith("SKIP"):
            report.info(f"{check_id}: not checked, {result[5:]}")
        else:
            report.check(result.startswith("PASS"), f"{check_id}: {result[5:]}")
    for check_id, result in results.items():
        report.check(False, f"{check_id}: unknown check: {result}")


def check_quiet_time(entries: list[Entry], report: Report) -> None:
    """While nobody wants to talk to the player, the game sends nothing for it apart from the one open request"""
    begins, ends = noted(entries, "quiet: begins"), noted(entries, "quiet: ends")
    if ends == len(entries):
        report.check(False, "quiet-time: never checked (the test stopped before it)")
        return
    quiet = entries[begins:ends]
    counts = Counter(entry.what for entry in quiet if entry.kind == GAME)
    report.check(1 <= counts[NEWS] <= 3 and not sent(quiet, START, INITIATIVE, NPC_EVENT) and not any(entry.kind == MODEL for entry in quiet),
                 f"quiet-time: while nobody wants to talk to you, one request stays open and nothing else happens: {dict(counts)}")


def check_initiative(entries: list[Entry], report: Report) -> None:
    """NPC Initiative looks where nobody from a story comes. Where somebody does, they come first"""
    riverwood, inn, ends = (noted(entries, f"initiative: {place}") for place in ("Riverwood", "the inn", "ends"))
    if ends == len(entries):
        report.check(False, "initiative: never checked (the test stopped before it)")
        return
    in_inn = entries[inn:ends]
    visit = next((i for i, entry in enumerate(in_inn) if entry.kind == GAME and entry.what == START), len(in_inn))
    report.check(sent(entries[riverwood:inn], INITIATIVE) > 0, "initiative-elsewhere: NPC Initiative looks for somebody in Riverwood")
    report.check(visit < len(in_inn) and not sent(in_inn[:visit], INITIATIVE), "initiative-second: in the inn, the person from the story comes before NPC Initiative looks")


def check_visits(entries: list[Entry], report: Report) -> None:
    """Whoever comes knows what it is about from their first line on, and is told only once in a conversation"""
    starts = [i for i, entry in enumerate(entries) if entry.kind == GAME and entry.what == START]
    problems: list[str] = []
    for start, end in zip(starts, [*starts[1:], len(entries)]):
        player, names = names_in(entries[start])
        judged = next((entry for entry in reversed(entries[:start]) if entry.kind == MODEL and entry.what == JUDGE), None)
        requests = [entry.data["text"] for entry in entries[start:end] if entry.kind == MODEL and entry.what == NPC]
        if len(names) != 1 or judged is None or not requests:
            problems.append(f"a conversation with {names or 'nobody'} had {len(requests)} requests")
            continue
        wish = WISHES.get(judged_step(judged.data["text"]), {}).get(names[0], "")
        told = [f"{names[0]} wants to talk to {player}. Reason: {wish}", f"What {names[0]} remembers of it: {names[0]} remembers"]
        if not wish or any(request.count(text) != 1 for request in requests for text in told):
            problems.append(f"{names[0]} was not told once why they want to talk to {player}")
    report.check(len(starts) >= VISITS and not problems, f"visits: in {len(starts)} conversations, whoever came knew why {'. '.join(problems)}")


def check_memories(entries: list[Entry], report: Report) -> None:
    """The reason is not remembered a second time, and the story knows who has talked to the player and who has not"""
    summaries = [entry.data["text"] for entry in entries if entry.kind == MODEL and entry.what == SUMMARY]
    report.check(bool(summaries) and not any("remembers of it:" in text for text in summaries), f"summaries: {len(summaries)} conversations were remembered, without the reason why somebody came")
    written = {written_step(entry.data["text"]): entry.data["text"] for entry in entries if entry.kind == MODEL and entry.what == WRITER}
    player = next((names_in(entry)[0] for entry in entries if entry.kind == GAME and entry.what == START), "")
    lines, new_memories = since_last_step(written.get(3, ""))
    report.check(not lines and list(new_memories) == ["Hulda"], f"since-last-step-talked: the third step is told what is new for Hulda, as you have talked, and not that she could not find you: {lines} {new_memories}")
    lines, new_memories = since_last_step(written.get(4, ""))
    report.check(lines == [f"- Mikael and Farengar Secret-Fire wanted to talk to {player}, but could not find {player}."], f"since-last-step: the fourth step is told who could not find you: {lines or 'nobody'}")
    report.check(list(new_memories) == ["Hulda"], f"since-last-step-older-save: Hulda isn't among them, as you have talked again after loading the older save. That is new for her: {new_memories}")


def check_waiting(entries: list[Entry], report: Report) -> None:
    """How often Mantella asks who waits, what the conversations are told about it, and what the story says about the player who didn't come"""
    asked = [i for i, entry in enumerate(entries) if entry.kind == MODEL and entry.what == WAITING]
    report.check(len(asked) == len(STORY_WAITS.waits), f"questions: Mantella asked {len(asked)} times who waits for you, instead of {len(STORY_WAITS.waits)}")
    starts = [i for i, entry in enumerate(entries) if entry.kind == GAME and entry.what == START]
    talks = [[entry.data["text"] for entry in entries[start:end] if entry.kind == MODEL and entry.what == NPC] for start, end in zip(starts, [*starts[1:], len(entries)])]
    report.check(len(talks) == 2 and all(talks), f"conversations: {len(talks)} conversations took place, instead of 2")
    player = names_in(entries[starts[0]])[0] if starts else ""
    waits_here = f"Farengar Secret-Fire and Mikael are waiting here for {player}. The reason of Farengar Secret-Fire: {STORY_WAITS.waits[0]['Farengar Secret-Fire']}"
    meets_here = f"Farengar Secret-Fire and {player} meet here now, as they had agreed."
    first, second = (talks[i] if i < len(talks) else [] for i in range(2))
    report.check(bool(first) and all(text.count(waits_here) == 1 for text in first) and not any(meets_here in text for text in first), "told-waiting: in the first conversation, he knew once why he waits there")
    report.check(any(meets_here in text for text in second) and not any("waiting here for" in text for text in second), "told-meeting: in the second one, he knew that you had agreed to meet there")
    written = [i for i, entry in enumerate(entries) if entry.kind == MODEL and entry.what == WRITER]
    steps = {written_step(entries[i].data["text"]) for i in written}
    report.check(steps == {2} and bool(asked) and written[0] > asked[-1], f"step: only the second step was written, after the last question: {sorted(steps)}")
    lines, new_memories = since_last_step(entries[written[-1]].data["text"] if written else "")
    in_vain = f"Mikael waited for {player} at The Bannered Mare, but {player} did not show up."
    report.check(not lines and in_vain in new_memories.get("Mikael", "") and "did not show up" not in new_memories.get("Farengar Secret-Fire", ""),
                 f"since-last-step: it is told that only Mikael waited in vain: {lines} {new_memories}")


def check_stand_in(entries: list[Entry], report: Report) -> None:
    problems = [f"{entry.what}: {entry.data['error']}" for entry in entries if entry.kind == MODEL and entry.data.get("error")]
    report.check(not problems, f"stand-in: the stand-in AI service understood every request {'. '.join(problems)}")


def check(entries: list[Entry]) -> Report:
    report = Report()
    check_notes(entries, report)
    check_quiet_time(entries, report)
    check_initiative(entries, report)
    check_visits(entries, report)
    check_memories(entries, report)
    check_stand_in(entries, report)
    return report


def check_story_waits(entries: list[Entry]) -> Report:
    report = Report()
    check_notes(entries, report, WAITING_CHECKS)
    check_waiting(entries, report)
    check_stand_in(entries, report)
    return report


# --- The two tests ---

@dataclass(frozen=True)
class GameTest:
    number: int # What storyTestRun is set to
    batch: str # The name of the batch file
    plan: StoryPlan
    settings: dict[str, str] # Other than those of settings_for_test
    check: Callable[[list[Entry]], Report]
    minutes: int
    who_is_needed: str
    what_it_does: str

    @property
    def batch_lines(self) -> list[str]:
        return ["set gamehour to 14", # The test keeps to this hour, so no day begins by itself in between
                "player.moveto 1A66E", # Next to Hulda in the Bannered Mare
                f"setpqv MantellaQuest storyTestRun {self.number}"] # MantellaListenerScript starts the test on its next tick


COMES = GameTest(1, "mps", SOMEBODY_COMES, {}, check, 20, "Hulda, Mikael,\n     Farengar and Orgnar are alive",
                 "moves you around, presses your sneak key, lets days pass and loads a save by\n     itself")
WAITS = GameTest(6, "mpw", STORY_WAITS, {"world_stories_days_shortest": "1", "world_stories_days_longest": "1", "world_stories_days_waits": "2"}, check_story_waits, 4,
                 "Hulda, Mikael\n     and Farengar are alive and don't follow you", "moves you around, talks and lets days pass by itself")


# --- Setting up and putting back ---

def playthroughs_of_test(mantella_folder: str) -> list[str]:
    """The folders of the test's playthrough"""
    return glob.glob(os.path.join(glob.escape(conversations_folder(mantella_folder)), f"*{WORLD_ID}"))


def default_old_files_folder(mantella_folder: str) -> str:
    recycle_folder = os.path.join(os.path.expanduser("~"), "Desktop", "recycle-bin-for-ai")
    return recycle_folder if os.path.isdir(recycle_folder) else os.path.join(mantella_folder, "story_test_old")


def default_saves_folder() -> str:
    return os.path.join(os.path.expanduser("~"), "Documents", "My Games", "Skyrim Special Edition", "Saves")


def put_away(paths: list[str], old_files_folder: str) -> list[str]:
    """Moves files and folders to a new folder in there, below the path they had, with a line for each in its log.txt. Never deletes or
    overwrites anything. Returns where they are now"""
    paths = [os.path.abspath(path) for path in paths if os.path.exists(path)]
    if not paths:
        return []
    base = target = os.path.join(old_files_folder, f"{datetime.now():%Y-%m-%d_%H%M}_Mantella-story-test")
    number = 1
    while os.path.exists(target):
        number += 1
        target = f"{base}_{number}"
    moved: list[str] = []
    for path in paths:
        drive, rest = os.path.splitdrive(path)
        new_path = os.path.join(target, drive.rstrip(":").strip("\\/") or "root", rest.lstrip("\\/"))
        os.makedirs(os.path.dirname(new_path), exist_ok=True)
        shutil.move(path, new_path)
        with open(os.path.join(old_files_folder, "log.txt"), "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().strftime(TIME_FORMAT)} {path} -> {new_path}\n")
        moved.append(new_path)
    return moved


def setup(game_folder: str, mantella_folder: str, test: GameTest = COMES) -> str:
    """Returns why the test can't begin. '' if it can"""
    config_path, backup_path = os.path.join(mantella_folder, "config.ini"), os.path.join(mantella_folder, BACKUP_FILE)
    if os.path.exists(backup_path) or playthroughs_of_test(mantella_folder):
        return "The last test was not put away. Run cleanup first."
    shutil.copyfile(config_path, backup_path)
    settings = {**settings_for_test(), **test.settings, **LOG_SETTINGS}
    missing = write_settings(config_path, settings)
    write_settings(config_path, SETTINGS_TO_BLANK)
    # Newer than your config.ini: Mantella only writes them once you change a setting. It reads them from any section, also the last one
    with open(config_path, "a", encoding="utf-8") as f:
        f.write("".join(f"\n{key} = {settings[key]}\n" for key in missing))
    with open(os.path.join(game_folder, f"{test.batch}.txt"), "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(test.batch_lines) + "\n")
    return ""


def cleanup(game_folder: str | None, mantella_folder: str, saves_folder: str, old_files_folder: str, makes_save: bool = True) -> None:
    config_path, backup_path = os.path.join(mantella_folder, "config.ini"), os.path.join(mantella_folder, BACKUP_FILE)
    paths = [*playthroughs_of_test(mantella_folder), os.path.join(mantella_folder, RECORDING_FILE), *glob.glob(os.path.join(glob.escape(saves_folder), f"{MIDDLE_SAVE}.*"))]
    if game_folder:
        paths += [os.path.join(game_folder, f"{test.batch}.txt") for test in (COMES, WAITS)]
    has_backup = os.path.exists(backup_path)
    if has_backup:
        wait_for_mantella_to_stop(mantella_folder)
        paths.append(config_path) # The test's settings
    moved = put_away(paths, old_files_folder)
    if has_backup:
        shutil.copyfile(backup_path, config_path)
        moved += put_away([backup_path], old_files_folder)
        print("Put your config.ini back.")
    for path in moved:
        print(f"Moved to {path}")
    if makes_save and not any(MIDDLE_SAVE in path for path in moved):
        print(f"There was no save named {MIDDLE_SAVE} in {saves_folder}. If the test made it somewhere else, for example in the profile of Mod Organizer, you can delete it in the game.")


def print_errors(mantella_folder: str, since: datetime) -> None:
    errors = [text.splitlines()[0] for level, text in read_log(mantella_folder, since) if level in ("ERROR", "CRITICAL") and text]
    if errors:
        print(f"\n{len(errors)} errors in Mantella's log during the test (may be unrelated):")
        for error in errors[:10]:
            print(f"  {error}")


def run(test: GameTest, game_folder: str, mantella_folder: str, saves_folder: str, old_files_folder: str) -> bool:
    while is_mantella_running(mantella_folder):
        print("Mantella is running. Close its window, then press Enter here.")
        input()
    problem = setup(game_folder, mantella_folder, test)
    if problem:
        print(problem)
        return False
    since = datetime.now().replace(microsecond=0)
    recording = Recording(os.path.join(mantella_folder, RECORDING_FILE))
    servers: list[Any] = []
    try:
        try:
            servers.append(start_story_stand_in(STAND_IN_PORT, recording, test.plan))
            servers.append(start_silent_voice())
            servers.append(start_game_link(GAME_PORT, MANTELLA_PORT, recording, lambda message: begin_story(mantella_folder, message)))
        except OSError as e:
            print(f"A part of the test can't start ({e}). Is another in-game test still running?")
            return False
        print(f"""Saved your config.ini as {BACKUP_FILE}, and set up Mantella for the test. No real AI service is used.
Now:
  1. Start the new version of Mantella.
  2. Start the game with the new version of the add-on, and load a normal save (not an autosave or a quicksave) in which {test.who_is_needed}. Don't save during the test.
  3. Type in the console: bat {test.batch}
  4. Close the console and don't touch anything. The test {test.what_it_does}. Keep the game window active. It takes about {test.minutes} minutes, and what it does appears here.
  5. When a box in the game says that it is done, press Enter here.
""")
        input()
        report = test.check(recording.entries)
        print_errors(mantella_folder, since)
        print(f"\n{'All checks passed' if report.passed else 'Some checks FAILED'}")
        print("\nNow load the save you began with, or close the game. Close Mantella. Then press Enter here to put your config.ini back.")
        input()
        return report.passed
    finally:
        for server in servers:
            server.shutdown()
        cleanup(game_folder, mantella_folder, saves_folder, old_files_folder, makes_save=test is COMES)


def main():
    parser = argparse.ArgumentParser(description="In-game test of the player in World Stories")
    parser.add_argument("command", choices=["run", "waiting", "cleanup"], help="run: people who want to talk to the player. waiting: a story that waits for the player")
    parser.add_argument("--game", help="Skyrim's folder, where the console reads batch files")
    parser.add_argument("--mantella-folder", default=default_mantella_folder(), help="Mantella's user folder (default: Documents/My Games/Mantella)")
    parser.add_argument("--saves", default=default_saves_folder(), help="Where the game saves, to put the test's own save away (default: Documents/My Games/Skyrim Special Edition/Saves)")
    parser.add_argument("--old-files-folder", help="Where everything the test made is moved to at the end")
    args = parser.parse_args()
    old_files_folder = args.old_files_folder or default_old_files_folder(args.mantella_folder)
    if args.command == "cleanup":
        cleanup(args.game, args.mantella_folder, args.saves, old_files_folder)
        return
    if not args.game:
        parser.error(f"{args.command} needs --game")
    sys.exit(0 if run(WAITS if args.command == "waiting" else COMES, args.game, args.mantella_folder, args.saves, old_files_folder) else 1)


if __name__ == "__main__":
    main()
