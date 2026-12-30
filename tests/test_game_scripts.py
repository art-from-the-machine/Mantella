"""Mistakes in the game's scripts (Mantella-Spell) that compile but fail in the game.
Needs the Mantella-Spell repository next to this one, or its path in MANTELLA_SPELL_PATH. Skipped without it"""
import glob
import os
import re

import pytest

from src.http.communication_constants import communication_constants

SPELL_PATH = os.environ.get("MANTELLA_SPELL_PATH", os.path.join(os.path.dirname(__file__), "..", "..", "Mantella-Spell"))
SCRIPTS = os.path.join(SPELL_PATH, "Scripts", "Source", "Mantella*.psc")
ARRAY_DECLARATION = re.compile(r"\b\w+\[\]\s+(\w+)", re.IGNORECASE)


def test_no_array_is_set_to_none_inside_a_function():
    """Assigning None to an array fails in the game ("Cannot cast from None to Actor[]"), and a local array declared "= None" then can't
    take an array at all, so it stays None. That is how Nearby and Random Events once found nobody nearby. A script variable declared
    "= None" is fine. Declare locals without "= None", and clear arrays with an array variable that is never assigned"""
    paths = glob.glob(SCRIPTS)
    if not paths:
        pytest.skip(f"Mantella-Spell not found at {os.path.abspath(SPELL_PATH)}. Set MANTELLA_SPELL_PATH to its folder")
    found = []
    for path in paths:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = [line.split(";")[0] for line in f.read().splitlines()]
        arrays = {name.lower() for line in lines for name in ARRAY_DECLARATION.findall(line)}
        for number, line in enumerate(lines, 1):
            match = re.match(r"\s+(?:\w+\[\]\s+)?(\w+)\s*=\s*none\s*$", line, re.IGNORECASE) # Indented: inside a function
            if match and match.group(1).lower() in arrays:
                found.append(f"{os.path.basename(path)}:{number}: {line.strip()}")
    assert not found, "Arrays set to None:\n" + "\n".join(found)


def _scripts_or_skip():
    paths = glob.glob(SCRIPTS)
    if not paths:
        pytest.skip(f"Mantella-Spell not found at {os.path.abspath(SPELL_PATH)}. Set MANTELLA_SPELL_PATH to its folder")
    return paths


def _code(name):
    """A script's lines without their comments"""
    with open(os.path.join(SPELL_PATH, "Scripts", "Source", name + ".psc"), encoding="utf-8", errors="replace") as f:
        return [line.split(";")[0].rstrip() for line in f.read().splitlines()]


def _function(script, name):
    """The lines inside a script's function or event, without comments"""
    lines = _code(script)
    start = next(i for i, line in enumerate(lines) if re.match(rf"\s*(?:[\w\[\]]+\s+)?(?:function|event)\s+{name}\s*\(", line, re.IGNORECASE))
    end = next(i for i in range(start + 1, len(lines)) if re.match(r"\s*end(?:function|event)\b", lines[i], re.IGNORECASE))
    return [line.strip() for line in lines[start + 1:end] if line.strip()]


SEND = "SKSE_HTTP.sendLocalhostHttpRequest("
ADD_HEARD_LINES = re.compile(r"(?:conversation\.)?AddHeardLines\(handle\)$", re.IGNORECASE)
HEARD_LINES_REQUESTS = [
    ("MantellaConversation", "StartConversation"),
    ("MantellaConversation", "RequestContinueConversation"),
    ("MantellaConversation", "sendRequestForPlayerInput"),
    ("MantellaConversation", "TrySendPendingEvent"),
    ("MantellaListenerScript", "RunNpcInitiativeCheck"),
    ("MantellaListenerScript", "RunNpcEventCheck"),
]


@pytest.mark.parametrize("script,function", HEARD_LINES_REQUESTS)
def test_heard_lines_come_right_before_the_final_send(script, function):
    """The plugin forgets the lines once handed over, so they are taken only when the request is sure to go: after the early returns,
    right before the send"""
    _scripts_or_skip()
    body = _function(script, function)
    sends = [i for i, line in enumerate(body) if line.startswith(SEND)]
    added = [i for i, line in enumerate(body) if ADD_HEARD_LINES.match(line)]
    assert sends and len(added) == 1, f"{script}.{function} needs exactly one AddHeardLines(handle)"
    assert added[0] == sends[-1] - 1, f"{script}.{function}: AddHeardLines must be the line right before the final send"
    assert added[0] > sends[0] or len(sends) == 1, f"{script}.{function}: never on the first (INIT) request"


TIMINGS_REQUESTS = ["StartConversation", "RequestContinueConversation", "sendRequestForPlayerInput"]


@pytest.mark.parametrize("function", TIMINGS_REQUESTS)
def test_the_games_timings_go_with_each_conversation_request(function):
    """Timings log at Full: the game's steps (Shout's searches, preparing people, adding them) go with the next request and are then
    forgotten. Put on right before the heard lines (only an endIf between: they are measured only at Full), so no early return keeps
    them back and the steps of the request itself are in"""
    _scripts_or_skip()
    body = _function("MantellaConversation", function)
    sends = [i for i, line in enumerate(body) if line.startswith(SEND)]
    added = [i for i, line in enumerate(body) if line == "AddTimings(handle)"]
    heard = next(i for i, line in enumerate(body) if ADD_HEARD_LINES.match(line))
    assert len(added) == 1 and added[0] < heard and all(line.lower() == "endif" for line in body[added[0] + 1:heard]),         f"MantellaConversation.{function}: AddTimings(handle) must come right before AddHeardLines(handle)"


TIMED_SCRIPTS = ["MantellaConversation", "MantellaShout", "MantellaEquipmentDescriber", "MantellaListenerScript"]
TIMING_FUNCTIONS = {"timingnow", "mssince", "settimingon", "addtiming"} # They check for Full themselves
CLOCK_USERS_BEFORE_TIMINGS = {"oneventscan", "takeeventscan", "addingameeventwithcooldown", # Not measuring: they keep how old something is,
                              "onplayerloadgame", "onupdate", "runnpcinitiativecheck", "runnpceventcheck", # or when the last check ran,
                              "takestorynews", "lookwhocomesonarrival", "startstoryvisit"} # or when somebody from a story can come, and came last
VOICE_CHECK_FUNCTIONS = {"checkline", "checklineend"} # Called only while the Voices log is at Full (voice checks)
FUNCTION_START = re.compile(r"\s*(?:[\w\[\]]+\s+)?(?:function|event)\s+(\w+)", re.IGNORECASE)
GUARD = re.compile(r"^if\s+(_?istimingon|measure|_?isvoicecheckon|checking)$", re.IGNORECASE) # The Timings log at Full, or the Voices log (voice checks)


@pytest.mark.parametrize("script", TIMED_SCRIPTS)
def test_nothing_is_measured_unless_the_timings_log_is_at_full(script):
    """Players who don't have the Timings log at Full pay nothing for it: every step added, clock read for a step, and time sent with a
    request sits inside "if _isTimingOn" (or "if isTimingOn", "if measure"), or in the timing functions, which check it themselves.
    The same for the voice checks, which read the clock only with the Voices log at Full: inside "if _isVoiceCheckOn" (or "if checking"),
    or in the functions only called then"""
    _scripts_or_skip()
    function = ""
    blocks: list[str] = []
    found = []
    for number, raw in enumerate(_code(script), 1):
        line = raw.strip()
        start = FUNCTION_START.match(raw)
        if start and not line.lower().startswith(("endfunction", "endevent")):
            function, blocks = start.group(1).lower(), []
            continue
        lower = line.lower()
        if re.match(r"if\b", lower):
            blocks.append(line)
        elif re.match(r"endif\b", lower) and blocks:
            blocks.pop()
        elif re.match(r"else(if)?\b", lower) and blocks:
            blocks[-1] = line # Another branch: no longer the guarded one
        is_timing = "AddTiming(" in line or "GetCurrentRealTime()" in line or "KEY_GAME_LINE_READY_MS" in line or "KEY_GAME_REQUEST_READY_MS" in line
        if not is_timing or function in TIMING_FUNCTIONS or function in CLOCK_USERS_BEFORE_TIMINGS or function in VOICE_CHECK_FUNCTIONS:
            continue
        if not any(GUARD.match(block) for block in blocks):
            found.append(f"{script}.psc:{number} ({function}): {line}")
    assert not found, "Measured even when the Timings log isn't at Full:\n" + "\n".join(found)


VOICE_CHECK_CALLS = re.compile(r"\b(CheckLine|CheckLineEnd|AddVoiceCheck|SetLineChecksOn|TakeLineReports)\(", re.IGNORECASE)


@pytest.mark.parametrize("script", ["MantellaConversation", "MantellaListenerScript"])
def test_voice_checks_run_only_with_the_voices_log_at_full(script):
    """The voice checks (why NPCs are silent) cost players nothing unless the Voices log is at Full: every check, and every call to
    MantellaSubtitles.dll's checks, sits inside "if _isVoiceCheckOn" (or "if checking", "if isOn || _isVoiceCheckOn" for the switch),
    or in the functions only called then"""
    _scripts_or_skip()
    guard = re.compile(r"^if\s+(_?isvoicecheckon|checking|ison \|\| _isvoicecheckon|_haslinecheckdll)$", re.IGNORECASE)
    function = ""
    blocks: list[str] = []
    found = []
    for number, raw in enumerate(_code(script), 1):
        line = raw.strip()
        start = FUNCTION_START.match(raw)
        if start and not line.lower().startswith(("endfunction", "endevent")):
            function, blocks = start.group(1).lower(), []
            continue
        lower = line.lower()
        if re.match(r"if\b", lower):
            blocks.append(line)
        elif re.match(r"endif\b", lower) and blocks:
            blocks.pop()
        elif re.match(r"else(if)?\b", lower) and blocks:
            blocks[-1] = line
        if not VOICE_CHECK_CALLS.search(line) or function in VOICE_CHECK_FUNCTIONS or function in {"addvoicecheck", "addvoicechecks"}:
            continue
        if not any(guard.match(block) for block in blocks):
            found.append(f"{script}.psc:{number} ({function}): {line}")
    assert not found, "Voice checks run with the Voices log below Full:\n" + "\n".join(found)


@pytest.mark.parametrize("function", ["StartConversation", "RequestContinueConversation", "sendRequestForPlayerInput", "TrySendPendingEvent", "EndConversation"])
def test_the_voice_checks_go_with_each_conversation_request(function):
    """The game's voice checks go with every request of a conversation, after its early returns (they are forgotten once taken)"""
    _scripts_or_skip()
    body = _function("MantellaConversation", function)
    sends = [i for i, line in enumerate(body) if line.startswith(SEND)]
    added = [i for i, line in enumerate(body) if line == "AddVoiceChecks(handle)"]
    assert len(added) == 1 and added[0] < sends[-1], f"{function} needs one AddVoiceChecks(handle) before its final send"
    assert not any(line.lower() == "return" for line in body[added[0]:sends[-1]]), f"{function}: a return after AddVoiceChecks loses the checks"


CHECK_AND_EVENT_REQUESTS = [("MantellaListenerScript", "RunNpcInitiativeCheck"), ("MantellaListenerScript", "RunNpcEventCheck"),
                            ("MantellaConversation", "TrySendPendingEvent")]


@pytest.mark.parametrize("script,function", CHECK_AND_EVENT_REQUESTS)
def test_the_games_timings_go_with_the_checks_and_the_events(script, function):
    """Timings log at Full: NPC Initiative's and NPC Event's checks, and the wheel's events, send the game's steps and how long it took to
    get them ready, measured only at Full"""
    _scripts_or_skip()
    body = _function(script, function)
    added = body.index("AddTimings(handle)")
    guard = max(i for i in range(added) if body[i] == "if _isTimingOn")
    between = body[guard + 1:added]
    opened = sum(1 for line in between if re.match(r"if", line, re.IGNORECASE))
    closed = sum(1 for line in between if re.match(r"endif", line, re.IGNORECASE))
    assert opened == closed, f"{function}: AddTimings is not inside if _isTimingOn"
    assert any("KEY_GAME_REQUEST_READY_MS" in line for line in body[guard:added])
    heard = next(i for i, line in enumerate(body) if ADD_HEARD_LINES.match(line))
    assert added < heard


def test_the_answers_of_npc_initiative_and_npc_events_keep_their_steps_for_the_start():
    """Their answers' steps (checking the people, starting the quest) are added just before StartConversation, which clears the steps of
    other starts"""
    _scripts_or_skip()
    start = _function("MantellaConversation", "StartConversation")
    assert "if !isRoomStart && !isNpcInitiative && !IsNpcEvent() && _isTimingOn" in start
    answer = _function("MantellaListenerScript", "OnNpcEventResult")
    assert answer.index('AddTiming("NPC Event\'s answer: getting ready to start", MsSince(startedAt))') < answer.index("conversation.StartConversation(participants)")
    approach = _function("MantellaListenerScript", "StartApproach")
    assert approach.index('AddTiming("NPC Initiative\'s answer: getting ready to start", MsSince(startedAt))') < approach.index("conversation.StartConversation(actors)")


def test_npc_initiative_and_npc_events_ask_the_game_once_for_everyone_with_a_new_skse_http():
    """Each check on each person waited for a frame: NPC Initiative's search about 0.3 s a person, the names and ids of everyone near an
    NPC Event two frames a person, and the checks on the people picked about 10 frames each. An older SKSE_HTTP.dll keeps the old way"""
    _scripts_or_skip()
    find = _function("MantellaListenerScript", "FindInitiativeCandidates")
    assert find[find.index("if FindInitiativeCandidatesInPlugin(maxCount, maxFollowers)") + 1] == "return"
    plugin = _function("MantellaListenerScript", "FindInitiativeCandidatesInPlugin")
    assert plugin[0] == "if !SKSE_HTTP.HasFindPeopleNearby()"
    assert "if everyone && everyone.Length >= 30" in plugin # A follower may be past the 30 the call gives: Papyrus looks itself
    candidate = _function("MantellaListenerScript", "IsInitiativeCandidate")
    assert 'if MantellaActorChecks.UnavailableReasonInOneCall(npc) != ""' in candidate
    reply = _function("MantellaListenerScript", "OnHttpReplyReceived")
    assert "at = _initiativeCandidateIds.Find(chosenRefId)" in reply and not any("GetFormID()" in line for line in reply)
    candidates = _function("MantellaListenerScript", "FindNpcEventCandidates")
    assert "ids = SKSE_HTTP.GetFormIDs(_eventCandidates)" in candidates and "names = SKSE_HTTP.GetDisplayNames(_eventCandidates)" in candidates
    assert "ids[i] = (_eventCandidates[i] as Form).GetFormID()" in candidates # An older SKSE_HTTP's way
    result = _function("MantellaListenerScript", "OnNpcEventResult")
    assert "string[] reasons = MantellaActorChecks.UnavailableReasons(participants)" in result
    assert sum("WhyNpcEventCantStart()" in line for line in result) == 1
    assert not any("IsAvailableNpc(" in line or "GetDisplayName()" in line for line in result)
    reasons = _function("MantellaActorChecks", "UnavailableReasons")
    assert "int[] codes = SKSE_HTTP.GetUnavailableReasons(people, allowInCombat)" in reasons
    assert "reasons[i] = UnavailableReason(people[i], allowInCombat)" in reasons


def test_the_wheels_events_and_shouts_lists_ask_the_game_once_for_everyone_with_a_new_skse_http():
    """Who is in the conversation is one list from the game, not a frame a person; the busy people's reasons, the ids and names of the
    people an event is about and Random's distances are one call each"""
    _scripts_or_skip()
    assert not any("Participants.HasForm(actors[i])" in line for line in _function("MantellaConversation", "NotInConversation"))
    assert "inConversation = Participants.ToArray()" in _function("MantellaConversation", "NotInConversation")
    lists = _function("MantellaConversation", "SetShoutLists")
    assert "busyReasons = MantellaActorChecks.UnavailableReasons(FirstActors(busy, busyCount), true)" in lists
    assert "cantJoinReasons = MantellaShout.CantJoinReasons(FirstActors(cantJoin, cantJoinCount), repository, self)" in lists
    nearby = _function("MantellaConversation", "AddEventNearby")
    assert "foundIds = SKSE_HTTP.GetFormIDs(nearby)" in nearby and "foundNames = SKSE_HTTP.GetDisplayNames(nearby)" in nearby
    assert "refids[i + 1] = (npc as Form).GetFormID()" in nearby # An older SKSE_HTTP's way
    find = _function("MantellaConversation", "FindEventNearby")
    assert "float[] measured = SKSE_HTTP.GetDistancesTo(PlayerRef, everyone)" in find
    assert "distance = PlayerRef.GetDistance(npc)" in find # An older SKSE_HTTP's way


def test_the_room_search_is_kept_where_starting_the_conversation_cant_reset_it():
    """Starting the conversation quest resets its script's values. Saying something to the room searches while the player types, before the
    quest starts, so what the search built was thrown away and everyone was built again at the start, about a second each. The search,
    what it built and the Timings log's switch and steps live on MantellaListenerScript, and the start takes what was built after the
    quest has started"""
    _scripts_or_skip()
    conversation = _code("MantellaConversation")
    kept_there = [line.strip() for line in conversation
                  if re.match(r"(?:\w+(?:\[\])?\s+)?_(roomScan\w*|timingSteps|timingMs|timingCount|lineFinishedAt)\b", line)
                  or re.match(r"\s*event\s+OnRoomScan\b", line, re.IGNORECASE)]
    assert not kept_there, "Kept on MantellaConversation, which its start resets:\n" + "\n".join(kept_there)
    assert any(re.match(r"\s*event\s+OnRoomScan\b", line, re.IGNORECASE) for line in _code("MantellaListenerScript"))
    say = _function("MantellaShout", "SayToRoomOnce")
    started = say.index("conversation.Start()")
    taken = next(i for i, line in enumerate(say) if "RoomScanBuiltActors()" in line)
    handed = next(i for i, line in enumerate(say) if line.startswith("conversation.SetRoomStart("))
    assert taken < started < handed
    assert "builtActors" in say[handed] and "builtHandles" in say[handed] and "playerHandle" in say[handed]
    set_room_start = _function("MantellaConversation", "SetRoomStart")
    assert "_nearbyBuiltActors = builtActors" in set_room_start and "_nearbyBuiltHandles = builtHandles" in set_room_start


def test_the_room_search_builds_only_the_basics_of_the_people_nearby_and_the_player_in_full():
    """The Game Master only needs the bios and memories of the people nearby: their clothes and spells took about a second a person to find.
    Someone who joins is built in full then, as only full actor settings are kept for joining. Saying something typed to the room also builds
    the player in full while they type, as the conversation starts with them"""
    _scripts_or_skip()
    scan = _function("MantellaListenerScript", "OnRoomScan")
    assert any("conversation.buildNearbySetting(nearby[i])" in line for line in scan)
    assert not any("buildActorSetting(nearby" in line for line in scan)
    assert any("conversation.buildActorSetting(PlayerRef)" in line for line in scan)
    assert any("StartRoomScan(true)" in line for line in _function("MantellaShout", "SayToRoomOnce"))
    nearby = _function("MantellaConversation", "buildNearbySetting")
    assert not any("AddEquipmentDescription" in line or "IsAGhost" in line for line in nearby)
    add = _function("MantellaConversation", "AddNewShoutActors")
    assert "int kept = built" in add
    assert "AddShoutSent(npc, kept)" in add and "built = buildNearbySetting(npc)" in add
    assert not any("_prebuiltActors" in line for line in _function("MantellaConversation", "GetRoomScanResult"))


def test_the_player_built_while_typing_to_the_room_is_not_built_again_right_after_the_start():
    """Everyone the start reuses is brought up to date on the next ticks, which builds them again in full. The player's details were built
    seconds before, while they typed, so building them again only held up the conversation's first turns"""
    _scripts_or_skip()
    start = _function("MantellaConversation", "SetRoomStart")
    assert "_freshPlayerHandle = playerHandle" in start
    array = _function("MantellaConversation", "BuildNpcsInConversationArray")
    check = next(i for i, line in enumerate(array) if line.startswith("if built != _freshPlayerHandle"))
    assert array[check + 1] == "stale[staleCount] = npc"
    assert "_freshPlayerHandle = 0" in _function("MantellaConversation", "ClearPrebuiltActors")


def test_the_basics_of_someone_nearby_ask_the_game_for_each_value_once():
    """Each call to the game waits for the next frame, so asking for the same name or base twice costs time for each person nearby"""
    _scripts_or_skip()
    nearby = " ".join(_function("MantellaConversation", "buildNearbySetting"))
    assert nearby.count("GetDisplayName()") == 1
    assert nearby.lower().count("getactorbase()") == 1
    assert nearby.count("builtFrom.GetName()") == 1
    assert "GetActorName(npc)" not in nearby
    assert "GetFactionRank(MantellaConversationParticipantsFaction)" in nearby # The number that tells people of the same name apart


def test_the_full_details_of_someone_ask_the_game_for_each_value_once():
    """Building the person who joins is on the way to the first answer. Each call to the game waits for a frame, and the ghost check
    alone took eight: with a new SKSE_HTTP it is one call, and an older one keeps the Papyrus check"""
    _scripts_or_skip()
    build = " ".join(_function("MantellaConversation", "buildActorSetting"))
    one_by_one = " ".join(_function("MantellaConversation", "FillActorBasicsOneByOne")) # An older SKSE_HTTP.dll's way
    assert build.lower().count("getactorbase()") == 1
    assert build.lower().count("getleveledactorbase()") == 1
    assert "GetDisplayName()" not in build and one_by_one.count("GetDisplayName()") == 1
    assert "GetActorName(" not in build + one_by_one
    assert "SKSE_HTTP.GhostCheck(actorToBuild)" in one_by_one and "IsAGhost(actorToBuild)" in one_by_one
    assert "AddEquipmentDescription(handle, actorToBuild, isPlayerCharacter, repository, measure, base)" in build


BASICS_KEYS = ["KEY_ACTOR_BASEID", "KEY_ACTOR_REFID", "KEY_ACTOR_NAME", "KEY_ACTOR_ISPLAYER", "KEY_ACTOR_GENDER", "KEY_ACTOR_ISGHOST",
               "KEY_ACTOR_ISUNIQUE", "KEY_ACTOR_HASOWNNAME", "KEY_ACTOR_CROWDNAME", "KEY_ACTOR_PLUGIN", "KEY_ACTOR_LOCALID", "KEY_ACTOR_ISINCOMBAT"]


def _basics_keys(function):
    keys = {}
    for line in _function("MantellaConversation", function):
        found = re.match(r"keys\[(\d+)\] = mConsts\.(\w+)$", line)
        if found:
            keys[int(found.group(1))] = found.group(2)
    return keys


def test_the_plain_values_of_someone_are_one_plugin_call_with_a_new_skse_http():
    """Ids, name, sex, ghost, one of a kind, own name, voice clip ids and in combat took a frame each, about 0.2 s a person. SKSE_HTTP's
    FillActorBasics writes them under the keys it is given, in its order: an empty key is left out. A newer one also takes the race, the
    relationship rank, the voice type and whether they fight the player (16 keys); an older one gives 0 for 16 keys, and is asked again
    with 12. With none, Papyrus asks for each as before. Whose base it is stays in Papyrus"""
    _scripts_or_skip()
    extras = {12: "KEY_ACTOR_RACE", 13: "KEY_ACTOR_RELATIONSHIPRANK", 14: "KEY_ACTOR_VOICETYPE", 15: "KEY_ACTOR_ISENEMY"}
    full, nearby = _basics_keys("FullBasicsKeys"), _basics_keys("NearbyBasicsKeys")
    assert full == dict(enumerate(BASICS_KEYS))
    assert nearby == {i: key for i, key in enumerate(BASICS_KEYS) if key not in ("KEY_ACTOR_ISGHOST", "KEY_ACTOR_ISUNIQUE", "KEY_ACTOR_PLUGIN", "KEY_ACTOR_LOCALID")}
    assert _basics_keys("NewBasicsKeys") == extras
    new_keys = _function("MantellaConversation", "NewBasicsKeys")
    assert new_keys[:3] == ["if _basicsWithoutExtras", "return new string[12]", "endIf"] and "string[] keys = new string[16]" in new_keys
    for function in ("FullBasicsKeys", "NearbyBasicsKeys"):
        keys = _function("MantellaConversation", function)
        assert "string[] keys = NewBasicsKeys()" in keys and any("Length != BasicsKeyCount()" in line for line in keys)
    clips = _function("MantellaConversation", "FullBasicsKeys")
    check = clips.index("if repository.IsVoiceClipsInstalled()") # Only with MantellaVoiceClips.dll, as before
    assert clips[check + 1] == "keys[9] = mConsts.KEY_ACTOR_PLUGIN" and clips[check + 2] == "keys[10] = mConsts.KEY_ACTOR_LOCALID"
    fill = _function("MantellaConversation", "FillBasics")
    assert fill == [
        "int filled = SKSE_HTTP.FillActorBasics(handle, BasicsKeys(isNearby), npc, base, builtFrom, MantellaConversationParticipantsFaction)",
        "if filled == 0 && !_basicsWithoutExtras",
        "_basicsWithoutExtras = true",
        "filled = SKSE_HTTP.FillActorBasics(handle, BasicsKeys(isNearby), npc, base, builtFrom, MantellaConversationParticipantsFaction)",
        "endIf",
        "return filled",
    ]
    assert "_basicsWithoutExtras = false" in _function("MantellaConversation", "RegisterForConversationEvents") # A newer DLL after a load
    build = _function("MantellaConversation", "buildActorSetting")
    call = build.index("int filled = FillBasics(handle, false, actorToBuild, base, builtFrom)")
    assert build[call + 1] == "if filled != 0"
    assert "actorName = FillActorBasicsOneByOne(handle, actorToBuild, base, builtFrom, isPlayerCharacter)" in build
    assert "AddActorExtras(handle, actorToBuild, filled)" in build
    nearby_build = _function("MantellaConversation", "buildNearbySetting")
    call = nearby_build.index("int filled = FillBasics(handle, true, npc, base, builtFrom)")
    assert nearby_build[call + 1].startswith("if filled == 0") and "AddActorExtras(handle, npc, filled)" in nearby_build
    for papyrus in (" ".join(build), " ".join(nearby_build)):
        assert "getrace()" not in papyrus.lower() and "getvoicetype()" not in papyrus.lower()


def test_the_race_and_the_rest_from_skse_http_are_checked_against_the_games_own_first():
    """The race and the voice type must be the text Papyrus makes of them, as MantellaSoftware reads the editor ID out of it to pick voices
    and bios. So for the first people each game session, the game is asked too and its answers are kept: only after they matched for
    ActorExtrasChecksNeeded people are SKSE_HTTP's used alone. Once they differ, the game is asked for everyone until the next save load"""
    _scripts_or_skip()
    extras = _function("MantellaConversation", "AddActorExtras")
    assert extras[:12] == [
        "int checks = -1",
        "if filled == 2",
        "if _actorExtrasTrusted",
        "return",
        "endIf",
        "checks = Listener.ActorExtrasChecks()",
        "if checks >= ActorExtrasChecksNeeded()",
        "_actorExtrasTrusted = true",
        "return",
        "endIf",
        "endIf",
        "string raceText = npc.GetRace() as string",
    ]
    assert "int rank = npc.GetRelationshipRank(PlayerRef)" in extras and "string voiceTypeText = npc.GetVoiceType() as string" in extras
    assert "bool isEnemy = npc.GetCombatTarget() == PlayerRef" in extras
    compare = extras.index("if checks >= 0") # Being checked. -1: they differed once this session, or SKSE_HTTP didn't write them
    assert any(line.startswith("Listener.NoteActorExtrasCheck(same, ") for line in extras[compare:])
    assert extras[-4:] == [ # The game's own answers are what is sent
        "SKSE_HTTP.setString(handle, mConsts.KEY_ACTOR_RACE, raceText)",
        "SKSE_HTTP.setInt(handle, mConsts.KEY_ACTOR_RELATIONSHIPRANK, rank)",
        "SKSE_HTTP.setString(handle, mConsts.KEY_ACTOR_VOICETYPE, voiceTypeText)",
        "SKSE_HTTP.setBool(handle, mConsts.KEY_ACTOR_ISENEMY, isEnemy)",
    ]
    assert _function("MantellaConversation", "ActorExtrasChecksNeeded") == ["return 8"] # Not a variable: an older save would have it at 0
    note = _function("MantellaListenerScript", "NoteActorExtrasCheck")
    assert note[:3] == ["if _actorExtrasChecks < 0", "return", "endIf"]
    assert "_actorExtrasChecks += 1" in note and "_actorExtrasChecks = -1" in note
    assert any(line.startswith("_actorExtrasChecks = 0") for line in _function("MantellaListenerScript", "OnPlayerLoadGame"))


def test_people_are_built_together_in_one_call_to_the_game_and_one_by_one_when_skse_http_cant():
    """Each person was about five calls to the game, each waiting for the next frame: about 0.15 s a person. SKSE_HTTP.BuildActorsDetails
    reads everyone's at once. Someone it leaves out (someone leveled, or everyone with an older SKSE_HTTP.dll) is built as before, and so is
    everyone once the base it took differed from the game's own"""
    _scripts_or_skip()
    batch = _function("MantellaConversation", "BuildActorSettings")
    checks = batch.index("int checks = Listener.ActorBatchChecks()")
    assert batch[checks + 2] == "if checks >= 0"
    call = next(i for i, line in enumerate(batch) if line.startswith("batch = SKSE_HTTP.BuildActorsDetails("))
    assert "FullBasicsKeys()" in batch[call] and "EquipmentDescriber.BatchTracking(repository)" in batch[call]
    assert "MantellaEquipmentDescriber.SPELL_CAP()" in batch[call]
    assert "bool isBatch = batch && batch.Length == count" in batch # An older SKSE_HTTP.dll gives nothing
    built_alone = batch.index("handle = buildActorSetting(npc)")
    assert batch[built_alone - 5] == "elseIf npc" # Everyone SKSE_HTTP left out
    assert "FinishActorSetting(handle, npc)" in batch
    # The base it took is checked against the game's own for the first people each session; once it differs, the rest are built one by one
    assert "if handle != 0 && checks >= 0 && checks < ActorExtrasChecksNeeded()" in batch
    assert "bool same = base && base == npc.GetLeveledActorBase() && baseId == builtId" in batch
    differed = next(i for i, line in enumerate(batch) if line.startswith("Listener.NoteActorBatchCheck(false, "))
    assert batch[differed + 1:differed + 4] == ["checks = -1", "isBatch = false", "handle = 0"]
    # What buildActorSetting adds after the game's values
    finish = _function("MantellaConversation", "FinishActorSetting")
    assert finish[0] == "AddActorExtras(handle, npc, 2)"
    assert "AddCustomPCValues(customActorValuesHandle, npc)" in finish
    assert finish[-1] == "SKSE_HTTP.setNestedDictionary(handle, mConsts.KEY_ACTOR_CUSTOMVALUES, customActorValuesHandle)"
    build = _function("MantellaConversation", "buildActorSetting")
    assert "SKSE_HTTP.setNestedDictionary(handle, mConsts.KEY_ACTOR_CUSTOMVALUES, customActorValuesHandle)" in build
    note = _function("MantellaListenerScript", "NoteActorBatchCheck")
    assert note[:3] == ["if _actorBatchChecks < 0", "return", "endIf"]
    assert "_actorBatchChecks += 1" in note and "_actorBatchChecks = -1" in note
    assert any(line.startswith("_actorBatchChecks = 0") for line in _function("MantellaListenerScript", "OnPlayerLoadGame"))
    # SKSE_HTTP writes what AddEquipmentDescription writes, under the same keys and options
    keys = _function("MantellaEquipmentDescriber", "BatchKeys")
    assert 'keys[8] = "Spells"' in keys and "keys[7] = Equipment" in keys
    describe = _function("MantellaEquipmentDescriber", "AddEquipmentDescription")
    assert 'SKSE_HTTP.setStringArray(equipmentHandle, "Spells", _spells)' in describe
    assert "SKSE_HTTP.setNestedDictionary(handle, Equipment, equipmentHandle)" in describe
    tracking = _function("MantellaEquipmentDescriber", "BatchTracking")
    assert tracking[:2] == ["bool[] npc = GetTargetSlotTrackingOptions(repository)", "bool[] player = GetPlayerSlotTrackingOptions(repository)"]
    assert "both[i] = npc[i]" in tracking and "both[i + 7] = player[i]" in tracking


def test_the_npc_checks_the_event_build_the_joins_and_the_refresh_build_people_together():
    """Every place that built several people one after another builds them in one call. Someone already built is kept as before"""
    _scripts_or_skip()
    for script, name, call in (
        ("MantellaListenerScript", "RunNpcInitiativeCheck", "int[] actorHandles = conversation.BuildActorSettings(people)"),
        ("MantellaListenerScript", "BuildNpcEventActors", "int[] everyone = conversation.BuildActorSettings(people)"),
        ("MantellaConversation", "BuildNpcsInConversationArray", "int[] fresh = BuildActorSettings(missing, missingCount)"),
        ("MantellaConversation", "RefreshStaleActors", "int[] fresh = BuildActorSettings(people)"),
        ("MantellaConversation", "BuildUnlessBuilt", "int[] fresh = BuildActorSettings(missing, missingCount)"),
    ):
        lines = _function(script, name)
        assert call in lines, name
        assert not any("buildActorSetting(" in line for line in lines), name
    for name in ("RunNpcInitiativeCheck", "BuildNpcEventActors"):
        assert "people[0] = PlayerRef" in _function("MantellaListenerScript", name) # The player first, as before
    assert "handles[i] = BuiltHandle(people[i])" in _function("MantellaConversation", "BuildUnlessBuilt")
    event = _function("MantellaConversation", "OnEventBuild")
    assert event.index("int[] eventHandles = BuildUnlessBuilt(forEvent)") < event.index("int[] shoutHandles = BuildUnlessBuilt(forShout)")
    # Taken and cleared with no call in between, so someone listed meanwhile is taken by the next round
    refresh = _function("MantellaConversation", "RefreshStaleActors")
    taken = refresh.index("Form[] taken = _staleActors")
    assert refresh[taken + 1] == "_staleActors = _noForms"


def test_npc_initiatives_start_uses_the_details_its_check_built():
    """The check built the player's and every candidate's actor settings, and the start built the player's and the chosen one's again:
    about 0.8 s. As an NPC Event's start, it takes them from the check. Someone whose kept settings are no longer theirs is built anew"""
    _scripts_or_skip()
    check = _function("MantellaListenerScript", "RunNpcInitiativeCheck")
    assert check.index("people[0] = PlayerRef") < check.index("int[] actorHandles = conversation.BuildActorSettings(people)")
    assert check.index("int[] actorHandles = conversation.BuildActorSettings(people)") < check.index("_initiativeHandles = actorHandles")
    answer = _function("MantellaListenerScript", "OnHttpReplyReceived")
    assert answer[-1] == "StartApproach(chosen, builtActors, builtHandles, false, startedAt, checkMs)"
    approach = _function("MantellaListenerScript", "StartApproach")
    started = approach.index("conversation.Start()") # Its values reset at each start
    assert started < approach.index("conversation.SetNpcInitiative()") < approach.index("conversation.SetNpcInitiativeBuilt(builtActors, builtHandles)") \
        < approach.index("conversation.StartConversation(actors)")
    assert "builtHandles[1] = _initiativeHandles[at + 1]" in answer and "builtHandles[0] = _initiativeHandles[0]" in answer
    assert "if _initiativeHandles && _initiativeHandles.Length > at + 1" in answer
    conversation = _function("MantellaConversation", "StartConversation")
    assert "if !isRoomStart && !isNpcInitiative && !IsNpcEvent()" in conversation
    added = conversation.index("AddActors(actorsToStartConversationWith)")
    assert conversation[added + 1:added + 4] == ["if isNpcInitiative", "ClearPrebuiltActors()", "endIf"]
    assert _function("MantellaConversation", "SetNpcInitiativeBuilt") == ["_prebuiltActors = builtActors", "_prebuiltHandles = builtHandles"]
    assert any("HandleIfTheirs(npc, _prebuiltHandles[i])" in line for line in _function("MantellaConversation", "BuiltHandle"))


def test_people_brought_in_by_shout_walk_over_once_the_request_is_out():
    """Walking over changes nothing in the request, and took about half a second for five people before it. They are checked to
    still be in the conversation, as it may have ended meanwhile"""
    _scripts_or_skip()
    add = _function("MantellaConversation", "AddShoutActors")
    request = add.index("RequestContinueConversation(buildNewNearby = false)")
    walk = add.index("WalkOverToPlayer(added, true)")
    assert request < walk
    assert "added = JoinAllByShouting(joiners)" in add
    assert "Form[] added = AddActors(joiners, walkOver = false)" in _function("MantellaConversation", "JoinAllByShouting")
    walker = _function("MantellaConversation", "WalkOverToPlayer")
    assert "elseIf afterRequest && (!IsRunning() || _hasBeenStopped)" in walker
    assert any("(!afterRequest || Participants.HasForm(npc))" in line for line in walker)


def test_shouts_search_every_5_seconds_waits_while_people_are_added():
    """It ran alongside the adding and slowed it down. A save made while people were added doesn't keep it waiting"""
    _scripts_or_skip()
    add = _function("MantellaConversation", "AddShoutActors")
    assert add[0] == "_isAddingByShout = true"
    assert add.index("_isAddingByShout = false") == add.index("RequestContinueConversation(buildNewNearby = false)") + 1
    refresh = _function("MantellaConversation", "RefreshShoutNearby")
    check = refresh.index("elseIf fromTick && _isAddingByShout")
    assert refresh[check + 1] == "return"
    assert "_isAddingByShout = false" in _function("MantellaConversation", "RegisterForConversationEvents")


def test_what_someone_wears_and_their_spells_are_one_plugin_call_each_with_a_new_skse_http():
    """In Papyrus each worn item and each spell took a frame or more (about half a second for 13 spells). An older SKSE_HTTP gives an
    empty list for a function it doesn't have, which keeps the Papyrus way"""
    _scripts_or_skip()
    describe = _function("MantellaEquipmentDescriber", "AddEquipmentDescription")
    assert "if !AddEquipmentInPlugin(equipmentHandle, actorToDescribeEquipmentOf, trackingOptions)" in describe
    assert "AddEquipmentOneByOne(equipmentHandle, actorToDescribeEquipmentOf, trackingOptions)" in describe
    check = next(i for i, line in enumerate(describe) if line.startswith("_spells = SKSE_HTTP.GetCastableSpellNames("))
    assert describe[check + 1] == "if !_spells || _spells.Length != SPELL_CAP()"
    assert describe[check + 2] == "_spells = GetSpellListFromActor(actorToDescribeEquipmentOf)"
    in_plugin = _function("MantellaEquipmentDescriber", "AddEquipmentInPlugin")
    assert "string[] names = SKSE_HTTP.GetEquippedNames(actorToDescribeEquipmentOf, _armorSlots)" in in_plugin
    assert "if !names || names.Length != 7" in in_plugin


def test_the_names_for_shouts_lists_are_one_plugin_call_with_a_new_skse_http():
    """The names and ids of everyone nearby took two calls a person, 0.8 s for 24 people, after the player pressed Enter"""
    _scripts_or_skip()
    lists = _function("MantellaConversation", "SetShoutLists")
    assert "foundNames = SKSE_HTTP.GetDisplayNames(nearby)" in lists and "foundIds = SKSE_HTTP.GetFormIDs(nearby)" in lists
    assert "names[i + 1] = nearby[i].GetDisplayName()" in lists # An older SKSE_HTTP's way
    assert "busyNames = NamesOfFirst(busy, busyCount)" in lists and "cantJoinNames = NamesOfFirst(cantJoin, cantJoinCount)" in lists
    names = _function("MantellaConversation", "NamesOfFirst")
    assert "string[] found = SKSE_HTTP.GetDisplayNames(actors)" in names
    assert "names[i] = actors[i].GetDisplayName()" in names # An older SKSE_HTTP's way


def test_the_number_for_people_of_the_same_name_is_one_plugin_call_with_a_new_skse_http():
    """Counting asked the game for the name of everyone in the conversation, a frame each, for each person who joined"""
    _scripts_or_skip()
    add = _function("MantellaConversation", "AddActors")
    count = add.index("int nameCount = SKSE_HTTP.CountSameName(Participants, possibleNewActor)")
    assert add[count + 1] == "if nameCount == 0" # An older SKSE_HTTP.dll
    assert "if (currentActor.GetDisplayName() == possibleNewActor.GetDisplayName())" in add[count:]


def test_a_bard_who_joins_a_conversation_stops_performing():
    """The lines of somebody in a scene wait until the song is over. Before they walk over, which nobody does in a scene. It doesn't wait for the
    song to end, as a text box can be open while the conversation starts, and then the game stands still"""
    _scripts_or_skip()
    add = _function("MantellaConversation", "AddActors")
    stop = add.index("MantellaActorChecks.StopPerforming(newActor)")
    assert add[stop - 1] == "if newActor != PlayerRef" and stop < add.index("WalkOverToPlayer(actorsAdded)")
    performing = _function("MantellaActorChecks", "IsPerforming")
    assert performing[0] == "Scene current = npc.GetCurrentScene()" and "0x00074A55" in performing[-1] and "0x0006E53F" in performing[-1] # No other quest's scenes


def test_whether_the_people_picked_by_shout_can_still_join_is_one_plugin_call_with_a_new_skse_http():
    """The checks took about a quarter of a second a person in Papyrus, before anyone was added. Why someone can't join is still worked
    out in Papyrus, only for them, and for everyone with an older SKSE_HTTP.dll. The plugin's checks follow the same rules as WhyCantJoin"""
    _scripts_or_skip()
    add = _function("MantellaConversation", "AddShoutActors")
    assert "canJoin = MantellaShout.CheckCanJoin(picked, repository, self)" in add
    assert "bool isChecked = canJoin && canJoin.Length == total" in add
    check = add.index("elseIf !isChecked || canJoin[r] != 1")
    assert add[check + 1].startswith("reason = MantellaShout.WhyCantJoin(npc, repository, self)")
    assert "int at = idsNow.Find(refid)" in add # Found by the ids taken with Shout's list, not by asking each person for theirs
    why = _function("MantellaShout", "WhyCantJoin")
    plugin = _function("MantellaShout", "CheckCanJoin")
    rules = [("repository.npcEventHearingDistance", "repository.npcEventIncludeFollowers"),
             ("JoinDistance(repository)", "!repository.shoutExcludeFollowers", "JoinRequiresSight(repository)")]
    for rule in rules:
        assert any(all(part in line for part in rule) for line in why)
        assert any(all(part in line for part in rule) and "conversation.Participants" in line for line in plugin)


def test_the_search_for_people_nearby_is_one_plugin_call_with_a_new_skse_http():
    """Each check in Papyrus waited for the next frame, about 0.3 s a person. With an SKSE_HTTP.dll that has FindPeopleNearby, the checks
    run there in one call. An older DLL keeps the checks in Papyrus"""
    _scripts_or_skip()
    find = _function("MantellaShout", "FindJoiningAndNearby")
    check = next(i for i, line in enumerate(find) if line == "if SKSE_HTTP.HasFindPeopleNearby()")
    assert find[check + 1].startswith("return FindInPlugin(")
    assert any("MantellaActorChecks.UnavailableReason(npc, allowInCombat)" in line for line in find[check:]) # The older DLL's way
    plugin = _function("MantellaShout", "FindInPlugin")
    calls = [line for line in plugin if "SKSE_HTTP.FindPeopleNearby(" in line]
    # Who can join, who is busy, and everyone nearby, for those who can't join
    assert len(calls) == 3 and calls[0].endswith("maxCount, false)") and calls[1].endswith("busyMax, true)") and calls[2].endswith("maxCount, false)")
    assert all("conversation.Participants" in line and "repository.giafac_Following" in line for line in calls)
    assert "joinMeters * METER_UNITS(), allowInCombat, includeFollowers" in calls[0] and "joinSight" in calls[0]
    assert all("nearbyRadius, allowInCombat, nearbyFollowers" in line and "nearbySight" in line for line in calls[1:])


def test_shouts_who_is_nearby_and_who_can_join_are_apart():
    """The Shout Mode page's Who Is Nearby (Hearing Distance, Must Be in Sight) decides who the NPCs know is around, Who Can Join (Joining
    Distance, its own Must Be in Sight, Include Followers) who of them can answer. Joining never reaches past nearby, and a save from before
    the split (no Hearing Distance of its own yet) finds the same people as before"""
    _scripts_or_skip()
    shout = _function("MantellaShout", "FindNearbyForShout")
    assert "if !IsNearbyWiderThanJoining(repository)" in shout # Then as before: one list, nobody nearby who can't join
    assert any(line.startswith("return FindJoiningAndNearby(") and "NearbyDistance(repository), true, repository.shoutNearbyRequireLineOfSight" in line
               for line in shout) # Followers are always nearby, even when they can't join
    assert "MantellaShout.FindNearbyForShout(repository, self, busy, cantJoin)" in " ".join(_function("MantellaConversation", "RefreshShoutNearby"))
    assert _function("MantellaShout", "NearbyDistance") == ["if repository.shoutNearbyDistance > 0", "return repository.shoutNearbyDistance",
                                                          "endIf", "return repository.shoutHearingDistance"]
    join = _function("MantellaShout", "JoinDistance")
    assert "if repository.shoutHearingDistance > nearbyMeters" in join and "return nearbyMeters" in join
    assert _function("MantellaShout", "JoinRequiresSight") == ["return repository.shoutRequireLineOfSight || repository.shoutNearbyRequireLineOfSight"]
    # Everything that decides who joins uses Who Can Join, never the stored values directly
    for script in ("MantellaShout", "MantellaConversation", "MantellaListenerScript"):
        direct = [line.strip() for line in _code(script) if "repository.shoutHearingDistance" in line or "repository.shoutRequireLineOfSight" in line]
        if script == "MantellaShout":
            direct = [line for line in direct if line not in ("return repository.shoutHearingDistance", "if repository.shoutHearingDistance > nearbyMeters",
                                                              "return repository.shoutRequireLineOfSight || repository.shoutNearbyRequireLineOfSight")]
        assert not direct, f"{script} reads Who Can Join's settings directly:\n" + "\n".join(direct)
    # The Papyrus way finds those who can't join in the same pass, and cuts them to what Most People Listed leaves
    find = _function("MantellaShout", "FindJoiningAndNearby")
    assert "Actor[] scanned = MantellaActorChecks.FindNearbyActors(player, nearbyMeters * METER_UNITS())" in find
    assert "while cantJoinCount > 0 && count + cantJoinCount > maxCount" in find
    reasons = _function("MantellaShout", "CantJoinReasons")
    assert "float[] distances = SKSE_HTTP.GetDistancesTo(player, people)" in reasons
    assert "reasons[i] = WhyCantJoinHere(people[i], repository, conversation, joinMeters, includeFollowers, joinSight)" in reasons # An older DLL
    send = _function("MantellaConversation", "AddShoutValues")
    assert "SKSE_HTTP.setStringArray(handle, mConsts.KEY_SHOUT_CANTJOIN_NAMES, cantJoinNames)" in send


def test_shouts_two_notes_turn_on_and_off_apart():
    """Show Messages was one switch for both of Shout's notes in the top left corner. Show Who Can Join switches the note listing who can
    join, Show Who Joins (the old setting) the notes when someone joins or can't. A save that had Show Messages on gets both on"""
    _scripts_or_skip()
    shown = _function("MantellaConversation", "SetShoutLists")
    assert any(line.startswith("if repository.showShoutCanJoinList &&") for line in shown)
    assert not any("showShoutMessages" in line for line in shown)
    joins = [line for line in _function("MantellaConversation", "AddShoutActors") if "repository.showShout" in line]
    assert joins and all(line == "if repository.showShoutMessages" for line in joins)
    assert "showShoutCanJoinList = showShoutMessages" in _function("MantellaRepository", "assignDefaultSettings")


def test_the_games_details_for_each_line_are_a_few_plugin_calls_with_a_new_skse_http():
    """Every line the player says waited 0.8 to 1.3 s for the game's details: three calls for each person in the conversation (in a
    fight or not), two for each of the five people nearby for NPC actions, and about six for the weather and the hour, each waiting for
    the next frame. With an SKSE_HTTP.dll that has them, each is one call. An older DLL gives 0, and Papyrus asks for each as before"""
    _scripts_or_skip()
    anger = _function("MantellaConversation", "UpdateNpcsInConversationArray")
    assert anger[0] == "if SKSE_HTTP.SetInCombatFlags(_actorHandles, _actorHandleActors, mConsts.KEY_ACTOR_ISINCOMBAT) != 1"
    assert "SKSE_HTTP.setBool(_actorHandles[i], mConsts.KEY_ACTOR_ISINCOMBAT, actorToBuild.IsInCombat())" in anger
    # Who each handle is for: Participants, as they were when the handles were built
    build = _function("MantellaConversation", "BuildNpcsInConversationArray")
    assert "Actor npc = Participants.GetAt(i) as Actor" in build and "actors[i] = npc" in build and "_actorHandleActors = actors" in build

    weather = _function("MantellaConversation", "AddWeatherAndHour")
    assert ["keys[0] = mConsts.KEY_CONTEXT_WEATHER", "keys[1] = mConsts.KEY_CONTEXT_WEATHER_ID",
            "keys[2] = mConsts.KEY_CONTEXT_WEATHER_CLASSIFICATION"] == weather[weather.index("if addWeather") + 1:weather.index("if addWeather") + 4]
    assert weather[weather.index("if readHour") + 1:weather.index("if readHour") + 3] == [
        "keys[3] = mConsts.KEY_CONTEXT_TIME", "keys[4] = mConsts.KEY_CONTEXT_DAY"]
    call = weather.index("if SKSE_HTTP.FillWeatherAndHour(context, keys, PlayerRef) == 1")
    assert weather[call + 2:call + 4] == ["_initialTime = SKSE_HTTP.getInt(context, mConsts.KEY_CONTEXT_TIME, _initialTime)",
                                          "_initialDay = SKSE_HTTP.getInt(context, mConsts.KEY_CONTEXT_DAY, _initialDay)"]
    # An older SKSE_HTTP's way: the hour and the day from one read of the game time
    assert "AddCurrentWeather(context)" in weather and "float gameTime = Utility.GetCurrentGameTime()" in weather
    assert "_initialDay = Math.Floor(gameTime)" in weather and "_initialTime = Math.Floor((gameTime - _initialDay) * 24)" in weather
    # The hour and the day read last when they aren't read again
    assert weather[-2:] == ["SKSE_HTTP.setInt(context, mConsts.KEY_CONTEXT_TIME, _initialTime)",
                            "SKSE_HTTP.setInt(context, mConsts.KEY_CONTEXT_DAY, _initialDay)"]
    details = _function("MantellaConversation", "BuildContextDetails")
    assert ("AddWeatherAndHour(context, isConversationStart || repository.playerTrackingOnWeatherChange, "
            "isConversationStart || repository.playerTrackingOnTimeChange)") in details

    nearby = _function("MantellaConversation", "AddNearbyActorsContext")
    assert ["keys[0] = mConsts.KEY_CONTEXT_NEARBYACTORS", 'keys[1] = "name"', 'keys[2] = "distance"'] ==         nearby[nearby.index("string[] keys = new string[3]") + 1:nearby.index("string[] keys = new string[3]") + 4]
    call = nearby.index("if SKSE_HTTP.FillNearbyForActions(context, keys, nearbyActors, PlayerRef) == 1")
    assert nearby[call + 1] == "return searchMs"
    assert "int[] nearbyActorHandles = BuildNearbyActorsContext(nearbyActors)" in nearby # An older SKSE_HTTP's way
    old = " ".join(_function("MantellaConversation", "BuildNearbyActorsContext"))
    assert 'SKSE_HTTP.setString(actorHandle, "name", nearbyActor.GetDisplayName())' in old and 'SKSE_HTTP.setFloat(actorHandle, "distance"' in old


def test_whether_the_quest_tag_and_vanilla_dialogue_plugins_are_loaded_is_asked_once_a_conversation():
    """It was asked with every line and every request. A plugin can't be added while the game runs, and it is asked again after a save
    load, as a save can be loaded into a game started with other plugins"""
    _scripts_or_skip()
    for function, installed, check in (("AddQuestCheckResults", "_questChecksInstalled", "repository.IsQuestChecksInstalled()"),
                                       ("AddHeardLines", "_heardLinesInstalled", "repository.IsHeardLinesInstalled()")):
        body = _function("MantellaConversation", function)
        asked = body.index(f"if {installed} == 0")
        assert body[asked + 2] == f"if {check}" and body[asked + 5] == f"{installed} = installed"
        assert body.index(f"if {installed} != 1") > asked
        assert f"{installed} = 0" in _function("MantellaConversation", "RegisterForConversationEvents")


def test_the_text_box_gathers_the_games_details_for_the_line_while_the_player_types():
    """After Enter, the line only adds the events, which can happen while the player types. The gathering runs on another thread, as
    the text box holds the one that opened it. If it hasn't begun or runs on, the line gathers the details itself, as before"""
    _scripts_or_skip()
    box = _function("MantellaConversation", "GetPlayerTextInput")
    assert box.index("StartLineDetails()") < box.index('UIExtensions.OpenMenu("UITextEntryMenu")')
    assert box[-1] == "_lineDetailsId += 1" # Closed without a line: what is gathered is unused
    start = _function("MantellaConversation", "StartLineDetails")
    assert start[0] == "_lineDetailsId += 1" and start[1] == "if _hasBeenStopped || _isEarlyTurn"
    assert "ModEvent.Create(LINE_DETAILS_EVENT())" in " ".join(start)
    assert 'RegisterForModEvent(LINE_DETAILS_EVENT(),"OnLineDetails")' in _function("MantellaConversation", "RegisterForConversationEvents")
    gather = _function("MantellaConversation", "OnLineDetails")
    assert "UpdateNpcsInConversationArray()" in gather and "int context = BuildContextDetails(addNearby = false)" in gather
    # The search for people nearby is timed apart: the game finishes it once the box closes, so its time counts the typing too
    assert gather.index("int detailsMs = MsSince(startedAt)") < gather.index("int searchMs = AddNearbyActorsContext(context, addTiming = false)")
    assert gather.index("int searchMs = AddNearbyActorsContext(context, addTiming = false)") < gather.index("_isGatheringLineDetails = false")
    search = _function("MantellaConversation", "AddNearbyActorsContext")
    assert search[search.index("if addTiming") + 1] == 'AddTiming("Finding up to 5 people nearby for NPC actions", searchMs)'
    assert "if addNearby" in _function("MantellaConversation", "BuildContextDetails")
    assert not any("Event" in line and ("AddEventsToContext" in line or "ClearIngameEvent" in line) for line in gather)
    assert gather.index("_lineDetailsContext = context") < gather.index("_lineDetailsDoneId = detailsId")
    # One at a time: the people nearby for NPC actions are found by starting and stopping a quest, so two at once can find nobody.
    # A box closed without a line leaves one running for a moment
    assert gather.index("WaitForLineDetailsGathering()") < gather.index("_isGatheringLineDetails = true")
    assert gather.index("_isGatheringLineDetails = true") < gather.index("int context = BuildContextDetails(addNearby = false)") < gather.index("_isGatheringLineDetails = false")
    assert _function("MantellaConversation", "BuildContext")[0] == "WaitForLineDetailsGathering()"
    assert "_isGatheringLineDetails = false" in _function("MantellaConversation", "RegisterForConversationEvents")

    line = _function("MantellaConversation", "sendRequestForPlayerInput")
    take = line.index("gathered = TakeLineDetails()")
    assert line[take - 1] == "if updateContext" # Only the line typed in the box has any: TakeLineDetails is used once
    assert line.index("if gathered == 0 && repository.targetTrackingAngerState") > take
    used = line.index("if gathered != 0")
    assert line[used + 1:used + 5] == ["AddEventsToContext(gathered)", "_contextHandle = gathered", "elseIf updateContext", "BuildContext()"]
    context = _function("MantellaConversation", "BuildContext")
    assert context[1:] == ["int context = BuildContextDetails(isConversationStart)", "AddEventsToContext(context)", "_contextHandle = context"]


def test_a_typed_line_said_to_the_room_goes_with_the_start_when_mantella_takes_it():
    """The line goes with the start, so Mantella needn't wait for the player's turn: that took another request and reply. Only when the
    init reply said Mantella takes it, so an older Mantella still gets the line with the player's turn"""
    _scripts_or_skip()
    start = _function("MantellaConversation", "StartConversation")
    check = start.index('if roomLine != "" && Listener.StartTakesLine()')
    assert start[check + 1].startswith("SKSE_HTTP.setString(handle, mConsts.KEY_STARTCONVERSATION_PLAYERLINE, roomLine)")
    otherwise = start.index("else", check)
    assert start[otherwise + 1].startswith("_roomLine = roomLine") and start[otherwise + 2] == "_isRoomFirstTurn = true"
    replies = _function("MantellaConversation", "OnHttpReplyReceived")
    assert any("Listener.SetStartTakesLine(SKSE_HTTP.getBool(typedDictionaryHandle, mConsts.KEY_STARTTAKESLINE, false))" in line for line in replies)


def test_start_conversation_sends_no_heard_lines_with_the_init_request():
    _scripts_or_skip()
    body = _function("MantellaConversation", "StartConversation")
    first_send = next(i for i, line in enumerate(body) if line.startswith(SEND))
    assert not any(ADD_HEARD_LINES.match(line) for line in body[:first_send + 1])


def test_the_old_vanilla_dialogue_plugin_is_no_longer_called():
    paths = _scripts_or_skip()
    assert not os.path.exists(os.path.join(SPELL_PATH, "Scripts", "Source", "MantellaVanillaDialogue.psc"))
    found = []
    for path in paths:
        with open(path, encoding="utf-8", errors="replace") as f:
            for number, line in enumerate(f.read().splitlines(), 1):
                if re.search(r"MantellaVanillaDialogue|IsVanillaDialogueInstalled", line.split(";")[0]):
                    found.append(f"{os.path.basename(path)}:{number}: {line.strip()}")
    assert not found, "Still uses the old plugin:\n" + "\n".join(found)


def test_every_heard_lines_plugin_call_checks_the_plugin_is_installed():
    """Calling a native function of a plugin that isn't loaded logs an error in the game on every call"""
    paths = _scripts_or_skip()
    found = []
    for path in paths:
        name = os.path.splitext(os.path.basename(path))[0]
        if name == "MantellaHeardLines":
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = [line.split(";")[0] for line in f.read().splitlines()]
        function_start = 0
        for number, line in enumerate(lines):
            if re.match(r"\s*(?:\w+\s+)?function\s+\w+\s*\(", line, re.IGNORECASE):
                function_start = number
            if re.search(r"\bMantellaHeardLines\.\w+\(", line, re.IGNORECASE):
                if not any(re.search(r"IsHeardLinesInstalled\(\)", earlier, re.IGNORECASE) for earlier in lines[function_start:number]):
                    found.append(f"{name}.psc:{number + 1}: {line.strip()}")
    assert not found, "MantellaHeardLines called without IsHeardLinesInstalled():\n" + "\n".join(found)


def _most_options(lines):
    """The most options AddOption can add on any one path through these lines (if / elseIf / else blocks)"""
    total = 0
    i = 0
    while i < len(lines):
        line = lines[i].lower()
        if re.match(r"\w+\s*=\s*addoption\(", line):
            total += 1
        elif line.startswith("if "):
            branches, current, depth, has_else = [], [], 1, False
            i += 1
            while depth:
                inner = lines[i].lower()
                if inner.startswith("if "):
                    depth += 1
                elif inner.startswith("endif"):
                    depth -= 1
                if depth == 1 and (inner.startswith("elseif ") or inner.startswith("else")):
                    branches.append(current)
                    current = []
                    has_else = has_else or inner.startswith("else") and not inner.startswith("elseif")
                elif depth:
                    current.append(lines[i])
                i += 1
            branches.append(current)
            if not has_else:
                branches.append([])
            total += max(_most_options(branch) for branch in branches)
            continue
        i += 1
    return total


def test_the_wheel_never_gets_more_than_8_options():
    """The wheel has 8 places. A 9th option would be written outside the actions array"""
    _scripts_or_skip()
    body = _function("MantellaWheel", "Open")
    most = _most_options(body)
    assert 0 < most <= 8, f"The wheel can get {most} options"


def test_an_events_box_opens_before_the_game_asks_to_go_on_and_is_waited_for_after():
    """Nearby, Random and Conversation Events: the game asks to go on as Show What Happened opens, so whoever joins is added and their first
    line written while the player reads. The hold is set before the request, so no reply can be played before it, and always let go"""
    _scripts_or_skip()
    body = _function("MantellaConversation", "OnConversationEventResult")
    hold = body.index("_holdForEventText = true")
    opened = body.index("OpenEventText(kind, text)")
    request = body.index("RequestContinueConversation()")
    waited = body.index("WaitForEventText()")
    assert hold < opened < request < waited
    assert not any(line == "return" or line.startswith("return ") for line in body[hold:waited])
    assert "_holdForEventText = false" in _function("MantellaConversation", "WaitForEventText")


def test_a_line_the_players_turn_or_the_end_waits_for_the_events_box_but_joining_doesnt():
    _scripts_or_skip()
    body = _function("MantellaConversation", "ContinueConversation")
    hold = next(line for line in body if line.startswith("if _holdForEventText"))
    assert body.index(hold) == 0
    for reply_type in ["KEY_REPLYTYPE_NPCTALK", "KEY_REPLYTYPE_NPCACTION", "KEY_REPLYTYPE_PLAYERTALK", "KEY_REPLYTYPE_ENDCONVERSATION", "KEY_REQUESTTYPE_TTS"]:
        assert f"nextAction == mConsts.{reply_type}" in hold
    assert "SHOUT_ADDACTOR" not in hold
    assert body[1].startswith("WaitForEventTextClosed(")


def test_people_joining_while_an_events_box_is_open_dont_wait_for_it_to_close():
    """The game doesn't start a quest while it is paused, so restarting the quest that holds the people talking waited until the player
    closed Show What Happened (4 seconds once), and their first line was only written then. It is left until the box is closed instead"""
    _scripts_or_skip()
    body = _function("MantellaConversation", "CauseReassignmentOfParticipantAlias")
    assert body[0] == 'if _holdForEventText && UI.IsMenuOpen("MessageBoxMenu")'
    # Set, then looked at again with no call in between, so WaitForEventText can't clear the hold unseen
    assert body[1:4] == ["_isParticipantsQuestRestartDue = true", "if _holdForEventText", "return false"]
    assert body[-2:] == ["RestartParticipantsQuest()", "return true"]
    waited = _function("MantellaConversation", "WaitForEventText")
    cleared = waited.index("_holdForEventText = false")
    assert waited[cleared + 1] == "if _isParticipantsQuestRestartDue"
    assert waited[cleared + 2] == "_isParticipantsQuestRestartDue = false"
    assert waited[cleared + 3] == "if IsRunning() && !_hasBeenStopped"
    assert "RestartParticipantsQuest()" in waited[cleared + 4:]
    # Ending the conversation stops the quest, and nothing starts it again afterwards: _hasBeenStopped is set first, then the clean-up
    assert "_hasBeenStopped = true" in _function("MantellaConversation", "EndConversation")
    ended = _function("MantellaConversation", "CleanupConversation")
    assert ended.index("_isParticipantsQuestRestartDue = false") < ended.index("MantellaConversationParticipantsQuest.Stop()")
    # Joining and leaving go through the check
    callers = [line for line in _code("MantellaConversation") if "RestartParticipantsQuest()" in line and "Function" not in line]
    assert len(callers) == 2
    for name in ["AddActors", "RemoveActors"]:
        assert any("CauseReassignmentOfParticipantAlias()" in line for line in _function("MantellaConversation", name))


def test_the_day_is_sent_with_the_hour_and_with_the_end():
    """In-Game Date in Memory: the whole days passed go with every hour sent, also for NPC Initiative and NPC Events, and the end request
    carries the hour and the day the conversation ended, so its memories say when they happened. Not after a save load, whose time isn't it"""
    _scripts_or_skip()
    check = _function("MantellaListenerScript", "AddCheckWeatherAndHour")
    assert "string[] keys = new string[5]" in check
    assert ["keys[3] = consts.KEY_CONTEXT_TIME", "keys[4] = consts.KEY_CONTEXT_DAY"] == check[check.index("keys[3] = consts.KEY_CONTEXT_TIME"):
                                                                                              check.index("keys[3] = consts.KEY_CONTEXT_TIME") + 2]
    assert "SKSE_HTTP.setInt(context, consts.KEY_CONTEXT_DAY, day)" in check # An older SKSE_HTTP's way
    ended = _function("MantellaConversation", "EndConversation")
    sent = ended.index("if sendEndTime")
    assert ended[sent + 1:sent + 4] == ["int context = SKSE_HTTP.createDictionary()", "AddWeatherAndHour(context, false, true)",
                                        "SKSE_HTTP.setNestedDictionary(handle, mConsts.KEY_CONTEXT, context)"]
    assert ended.index("SKSE_HTTP.sendLocalhostHttpRequest(handle, repository.HttpPort, mConsts.HTTP_ROUTE_MAIN)") > sent
    assert _function("MantellaConversation", "EndAfterSaveLoad")[0] == "EndConversation(false)"


def test_an_npc_line_clears_the_listening_note():
    """Answer again in the conversation editor answers the request that listened for the player's voice with an NPC line. The note
    "Listening..." (repeated every 10 seconds) must stop then, as the NPCs have the turn"""
    _scripts_or_skip()
    lines = [line.strip() for line in _code("MantellaConversation")]
    start = next(i for i, line in enumerate(lines) if re.match(r"elseIf\s*\(\s*nextAction == mConsts\.KEY_REPLYTYPE_NPCTALK\s*\)$", line, re.IGNORECASE))
    end = next(i for i in range(start + 1, len(lines)) if lines[i].lower().startswith("elseif"))
    assert "ClearRepeatingMessage()" in lines[start + 1:end]


def test_the_typed_turn_waits_for_answer_again_only_with_a_mantella_that_takes_it():
    """While the player types or uses push to talk, the game sends one request that waits for Answer again in the conversation editor.
    An older MantellaSoftware replies to it with an error, which ends the conversation, so it is sent only when the init reply says so"""
    _scripts_or_skip()
    give_turn = _function("MantellaConversation", "GivePlayerTheTurn")
    assert give_turn.index("WaitForAnswerAgain()") == give_turn.index('ShowRepeatingMessage("Awaiting player input...")') + 1
    assert "WaitForAnswerAgain()" in _function("MantellaConversation", "EndEarlyTurn")
    wait = _function("MantellaConversation", "WaitForAnswerAgain")
    assert "!Listener.AnswerAgainWaits()" in wait[0] and "_isEarlyTurn" in wait[0]
    assert any("KEY_REQUESTTYPE_WAITFORANSWERAGAIN" in line for line in wait)
    init = [line.strip() for line in _code("MantellaConversation") if "SetAnswerAgainWaits(" in line]
    assert init and "KEY_ANSWERAGAIN_WAITS, false" in init[0]


def test_answer_again_from_the_editor_sends_a_dot_only_during_the_players_turn():
    """The reply to the wait makes the game send "." as if typed. Not if the player's line, an event or the end went out first.
    A line still being typed in the text box then isn't sent"""
    _scripts_or_skip()
    answer = _function("MantellaConversation", "AnswerAgainFromEditor")
    assert "!_does_accept_player_input" in answer[0]
    assert answer.index("_does_accept_player_input = False") < answer.index('sendRequestForPlayerInput(".", updateContext=True)')
    text_box = _function("MantellaConversation", "GetPlayerTextInput")
    assert any("_does_accept_player_input)" in line and line.lower().startswith("if") for line in text_box)
    replies = _function("MantellaConversation", "OnHttpReplyReceived")
    at = next(i for i, line in enumerate(replies) if "mConsts.KEY_REPLYTYPE_ANSWERAGAIN" in line)
    assert replies[at + 1] == "AnswerAgainFromEditor()"


def test_the_daily_message_of_world_stories_is_sent_during_a_conversation_too():
    """The stories go on meanwhile. Nothing in it may depend on a conversation, and it has to come again the next day"""
    _scripts_or_skip()
    assert _function("MantellaListenerScript", "OnUpdateGameTime") == ["SendWorldStoriesDay()"]
    send = _function("MantellaListenerScript", "SendWorldStoriesDay")
    assert not any("IsRunning()" in line or line.lower() == "return" for line in send)
    assert any(line.startswith("RegisterForSingleUpdateGameTime(") for line in send) and send[-1].startswith(SEND)


def test_loading_a_save_tells_world_stories_whether_a_conversation_is_running():
    """MantellaSoftware may know one from after the save. The game has to look before it ends the one in the save, whose end request says it"""
    _scripts_or_skip()
    load = _function("MantellaListenerScript", "OnPlayerLoadGame")
    looks = next(i for i, line in enumerate(load) if line.startswith("bool isWithoutConversation = !conversation.IsRunning()"))
    assert looks < load.index("conversation.EndAfterSaveLoad()") < load.index("SendWorldStoriesDay(isWithoutConversation)")
    assert any("consts.KEY_WORLDSTORIES_NOCONVERSATION, isWithoutConversation" in line for line in _function("MantellaListenerScript", "SendWorldStoriesDay"))


def test_the_replies_to_world_stories_dont_touch_the_conversation():
    _scripts_or_skip()
    replies = _function("MantellaConversation", "OnHttpReplyReceived")
    at = next(i for i, line in enumerate(replies) if "mConsts.KEY_REPLYTYPE_WORLDSTORIES" in line)
    assert replies[at + 1] == "None"
    assert at < next(i for i, line in enumerate(replies) if line.startswith("ContinueConversation("))
    listener = _function("MantellaListenerScript", "OnHttpReplyReceived")
    at = next(i for i, line in enumerate(listener) if "consts.KEY_REPLYTYPE_WORLDSTORIES" in line)
    assert listener[at + 1:at + 3] == ["AnswerWorldStories(typedDictionaryHandle, consts)", "return"]
    assert not any("IsRunning()" in line for line in listener[:at])


# --- World Stories: people who want to talk to the player ---

WORLD_STORIES_KEYS = re.compile(r"^\s*string property (KEY_\w*WORLDSTORIES\w*) = \"([^\"]+)\"", re.IGNORECASE)


def test_the_keys_of_world_stories_are_the_same_in_the_game_and_in_mantella():
    _scripts_or_skip()
    in_game = {match.group(1): match.group(2) for match in map(WORLD_STORIES_KEYS.match, _code("MantellaConstants")) if match}
    in_mantella = {name: value for name, value in vars(communication_constants).items() if "WORLDSTORIES" in name}
    assert in_game == in_mantella and "KEY_WORLDSTORIES_NEWSNUMBER" in in_game


def test_the_daily_message_says_whether_people_can_come_and_wait():
    """And whether somebody waits in this save, so Mantella says so if they no longer do"""
    _scripts_or_skip()
    day = _function("MantellaListenerScript", "SendWorldStoriesDay")
    assert "bool canMeet = MantellaMeetings.CanMeet()" in day and "SKSE_HTTP.setBool(handle, consts.KEY_WORLDSTORIES_CANMEET, canMeet)" in day
    assert "SKSE_HTTP.setBool(handle, consts.KEY_WORLDSTORIES_CANCOMEANDWAIT, canMeet && repository.CanStoryPeopleCome())" in day
    assert "SKSE_HTTP.setBool(handle, consts.KEY_WORLDSTORIES_HASWAITING, (meetings && meetings.IsStoryExpectingPlayer()) || (journal && journal.HasStories()))" in day
    assert _function("MantellaRepository", "CanStoryPeopleCome") == [f'return SKSE.GetPluginVersion("MantellaQuestChecks") >= {(1 << 24) + (2 << 16)}'] # 1.2.0


def _callers(function):
    """In which functions of the listener script this one is called"""
    name, found = "", []
    for raw in _code("MantellaListenerScript"):
        start = FUNCTION_START.match(raw)
        if start and not raw.strip().lower().startswith(("endfunction", "endevent")):
            name = start.group(1)
        elif re.search(rf"\b{function}\(", raw):
            found.append(name)
    return found


def test_news_are_only_asked_for_when_mantella_says_so_and_never_at_intervals():
    """Mantella answers the request once there is something new. The game asks after the daily message, after each answer, and when a meeting
    is agreed on or over while Mantella wants to be asked"""
    _scripts_or_skip()
    assert _callers("AskForStoryNews") == ["AnswerWorldStories", "OnMeetingsChanged", "TakeStoryNews"]
    for function in ("AnswerWorldStories", "TakeStoryNews"):
        body = _function("MantellaListenerScript", function)
        assert "KEY_WORLDSTORIES_ASKNEWS, false)" in body[body.index("AskForStoryNews(consts)") - 1]
    assert _function("MantellaListenerScript", "OnMeetingsChanged")[:3] == ["if _isWaitingForNews", "AskForStoryNews(conversation.mConsts)", "endIf"]
    assert 'RegisterForModEvent(MantellaMeetings.CHANGED_EVENT(), "OnMeetingsChanged")' in _function("MantellaListenerScript", "OnPlayerLoadGame")
    take = _function("MantellaListenerScript", "TakeStoryNews")
    assert take.index("AskForStoryNews(consts)") < take.index("_isWaitingForNews = false") # World Stories was turned off


def test_the_news_and_the_request_say_who_waits():
    """How that works is checked in tests/world_stories/test_story_meetings.py"""
    _scripts_or_skip()
    take = _function("MantellaListenerScript", "TakeStoryNews")
    assert take.index("meetings.TakeStoryPeople(news)") < next(i for i, line in enumerate(take) if line.startswith("_storyNewsId = ")) # The ID says that the game has all of it
    assert take.index("_isWaitingForNews = false") < take.index("meetings.WaitForStoryPeople()") # Lets everybody go once World Stories is off
    ask = _function("MantellaListenerScript", "AskForStoryNews")
    assert ask.index("meetings.AddToNewsRequest(handle)") < ask.index("if number == _storyNewsNumber") < next(i for i, line in enumerate(ask) if SEND in line)


def test_whoever_waits_where_the_player_is_does_not_walk_up_to_them():
    _scripts_or_skip()
    visit = _function("MantellaListenerScript", "StartStoryVisit")
    assert visit.index("elseIf meetings && meetings.SpotOf(people[i])") < visit.index("visitor = people[i]")


def test_every_context_says_where_somebody_waits():
    """Without asking the game anything"""
    _scripts_or_skip()
    assert _function("MantellaConversation", "AddStoryPlace") == ['if repository.storyPlaceHere != ""', "SKSE_HTTP.setString(context, mConsts.KEY_CONTEXT_STORYPLACE, repository.storyPlaceHere)", "endIf"]
    assert "AddStoryPlace(context)" in _function("MantellaConversation", "BuildContextDetails")
    created = [line.strip() for line in _code("MantellaConversation")].index("_contextHandle = SKSE_HTTP.createDictionary()") # The other one, for a line without the player's
    assert "AddStoryPlace(_contextHandle)" in [line.strip() for line in _code("MantellaConversation")][created:created + 20]
    in_game = re.search(r'KEY_CONTEXT_STORYPLACE = "([^"]+)"', "\n".join(_code("MantellaConstants")))
    assert in_game and in_game.group(1) == communication_constants.KEY_CONTEXT_STORYPLACE


def test_the_reply_to_an_earlier_request_for_news_is_ignored():
    """Also to one from before a save was loaded, as the numbers begin anew somewhere else"""
    _scripts_or_skip()
    ask = _function("MantellaListenerScript", "AskForStoryNews")
    assert ask[:2] == ["_storyNewsNumber += 1", "int number = _storyNewsNumber"] and any("KEY_WORLDSTORIES_NEWSNUMBER, number" in line for line in ask)
    take = _function("MantellaListenerScript", "TakeStoryNews")
    assert "KEY_WORLDSTORIES_NEWSNUMBER, 0) != _storyNewsNumber" in take[0] and take[1] == "return"
    load = _function("MantellaListenerScript", "OnPlayerLoadGame")
    assert load.index("ForgetStoryNews()") < load.index("SendWorldStoriesDay(isWithoutConversation)")
    forget = _function("MantellaListenerScript", "ForgetStoryNews")
    assert {"_storyMessages = _noCheckStrings", "_storyNames = _noCheckStrings", '_storyNewsId = ""', "_storyVisitDueAt = 0.0"} <= set(forget)
    assert any(line.startswith("_storyNewsNumber = Utility.RandomInt(") for line in forget)


def test_nothing_is_looked_for_while_nobody_wants_to_talk_to_the_player():
    """Arriving somewhere asks the plugin only if somebody wants to come, the ticks only if a visit is due, and neither sends a request"""
    _scripts_or_skip()
    assert _callers("MantellaQuestChecks.FindWhoCanCome") == ["StartStoryVisit"]
    visit = _function("MantellaListenerScript", "StartStoryVisit")
    assert visit[0] == "if !DoesSomebodyWantToCome()" and visit.index("return false") < next(i for i, line in enumerate(visit) if "FindWhoCanCome" in line)
    assert sorted(_callers("TryStoryVisit")) == ["LookWhoComesOnArrival", "OnUpdate"]
    assert any(line.startswith("elseIf _storyVisitDueAt > 0.0 && now >= _storyVisitDueAt && TryStoryVisit()") for line in _function("MantellaListenerScript", "OnUpdate"))
    assert _function("MantellaListenerScript", "RememberWhoTalksToPlayer")[:2] == ["if !DoesSomebodyWantToCome()", "return"]
    for function in ("LookWhoComesOnArrival", "StartStoryVisit", "ShowStoryMessage", "RememberWhoTalksToPlayer"):
        assert not any(SEND in line for line in _function("MantellaListenerScript", function))


def test_the_person_from_a_story_comes_before_npc_initiative():
    """On arrival and on a tick. NPC Initiative's own switch only decides about NPC Initiative"""
    _scripts_or_skip()
    assert _callers("LookWhoComesOnArrival") == ["OnLocationChange", "OnMenuClose"]
    arrival = _function("MantellaListenerScript", "LookWhoComesOnArrival")
    story = next(i for i, line in enumerate(arrival) if "TryStoryVisit()" in line)
    assert arrival[story + 1] == "return" and story < arrival.index("TryNpcInitiative()")
    assert arrival[arrival.index("TryNpcInitiative()") - 1] == "if canInitiative"
    tick = _function("MantellaListenerScript", "OnUpdate")
    assert next(i for i, line in enumerate(tick) if "TryStoryVisit()" in line) < next(i for i, line in enumerate(tick) if "TryNpcInitiative()" in line)
    visit = "\n".join([line for name in ("TryStoryVisit", "StartStoryVisit", "StartApproach") for line in _function("MantellaListenerScript", name)])
    assert "npcInitiativeEnabled" not in visit and "CanPlayerBeApproached()" in visit and "MantellaActorChecks.UnavailableReasons(people)" in visit


def test_each_person_from_a_story_comes_at_most_once_a_day():
    """Whoever talks to the player counts as well: they are saved only after the conversation, and would come once more until then"""
    _scripts_or_skip()
    visit = _function("MantellaListenerScript", "StartStoryVisit")
    assert visit.index("RememberStoryVisitor(visitor)") < next(i for i, line in enumerate(visit) if line.startswith("StartApproach("))
    assert "if _storyVisitors.Find(people[i]) >= 0" in visit
    tick = _function("MantellaListenerScript", "OnUpdate")
    assert tick.index("if conversation.IsPlayerInConversation()") < tick.index("RememberWhoTalksToPlayer()") < tick.index("if conversation.IsNpcEvent() && !conversation.IsEnding()")


def test_somebody_from_a_story_walks_up_whatever_the_settings_about_walking_are():
    _scripts_or_skip()
    approach = _function("MantellaListenerScript", "StartApproach")
    assert approach.index("conversation.Start()") < approach.index("conversation.SetStoryVisit()") < approach.index("conversation.StartConversation(actors)")
    assert approach[approach.index("conversation.SetStoryVisit()") - 1] == "if isFromStory"
    walk = _function("MantellaConversation", "WalkOverToPlayer")
    assert walk[0] == "if !_isStoryVisit && (repository.NPCWalkOverOff || !repository.NPCPackage)"
    start = _function("MantellaConversation", "StartConversation")
    assert start.index("AddActors(actorsToStartConversationWith)") < start.index("_isStoryVisit = false") # Whoever joins later follows the settings


def test_the_messages_of_world_stories():
    """Every ten seconds, not during a conversation or a fight, and not with Show Story Messages off. People come all the same"""
    _scripts_or_skip()
    show = _function("MantellaListenerScript", "ShowStoryMessage")
    assert "elseIf repository.hideStoryMessages || conversation.IsRunning() || PlayerRef.IsInCombat()" in show
    assert _callers("ShowStoryMessage") == ["OnUpdate"]
    assert not any("hideStoryMessages" in line for name in ("StartStoryVisit", "LookWhoComesOnArrival", "OnUpdate") for line in _function("MantellaListenerScript", name))
    assert 'mcm.oid_showStoryMessages = mcm.AddToggleOption("Show Story Messages", !repository.hideStoryMessages)' in _function("MantellaMCM_WorldSettings", "LeftColumn")


def test_somebody_from_the_other_end_of_the_town_is_put_near_the_player():
    """Only with a plugin that finds a spot where the player doesn't see them appear, and only once the player can be approached. If there is
    no such spot, they can come another time on the same day"""
    _scripts_or_skip()
    assert _function("MantellaRepository", "CanStoryPeopleComeFromAfar") == [f'return SKSE.GetPluginVersion("MantellaQuestChecks") >= {(1 << 24) + (3 << 16)}'] # 1.3.0
    visit = _function("MantellaListenerScript", "StartStoryVisit")
    anywhere = visit.index("distance = 0.0")
    assert visit[anywhere - 1] == "if repository.CanStoryPeopleComeFromAfar()"
    put = next(i for i, line in enumerate(visit) if "!PutNearPlayer(visitor)" in line)
    assert "distance == 0.0 && (!visitor.Is3DLoaded() || " in visit[put] and visit[put + 2] == "return false"
    assert visit.index("if !visitor || !CanPlayerBeApproached()") < put < visit.index("RememberStoryVisitor(visitor)")
    assert _callers("PutNearPlayer") == ["StartStoryVisit"]


# --- Meetings ---

def test_meetings_begin_with_the_game_and_with_each_save():
    """How a meeting works is checked in tests/world_stories/test_story_meetings.py"""
    _scripts_or_skip()
    load = _function("MantellaListenerScript", "OnPlayerLoadGame")
    assert load[load.index("meetings.OnGameLoaded()") - 1] == "if meetings" # None with an older Mantella.esp
    answer = _function("MantellaListenerScript", "AnswerWorldStories")
    assert "KEY_WORLDSTORIES_ASKPLACES, false)" in answer[answer.index("MantellaMeetings.Get().SendPlaces()") - 1]
    assert _callers("SendPlaces") == ["AnswerWorldStories"]


def test_meetings_look_at_nothing_on_a_timer():
    _scripts_or_skip()
    code = [line.strip() for line in _code("MantellaMeetings")]
    assert not any(re.search(r"RegisterForUpdate(?:GameTime)?\(", line) and "Unregister" not in line for line in code)
    tries = code.index("RegisterForSingleUpdate(10.0)")
    soon = code.index("RegisterForSingleUpdate(0.1)") # Once, after somebody new waits because of a story: the player may be there already
    assert code[tries - 1] == "if triesAgain" and code[soon - 1] == 'if place != ""' and sum("RegisterForSingleUpdate(" in line for line in code) == 2
