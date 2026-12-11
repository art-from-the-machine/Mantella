"""Mistakes in the game's scripts (Mantella-Spell) that compile but fail in the game.
Needs the Mantella-Spell repository next to this one, or its path in MANTELLA_SPELL_PATH. Skipped without it"""
import glob
import os
import re

import pytest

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
                              "onplayerloadgame", "onupdate", "runnpcinitiativecheck", "runnpceventcheck"} # or when the last check ran
FUNCTION_START = re.compile(r"\s*(?:[\w\[\]]+\s+)?(?:function|event)\s+(\w+)", re.IGNORECASE)
GUARD = re.compile(r"^if\s+(_?istimingon|measure)$", re.IGNORECASE)


@pytest.mark.parametrize("script", TIMED_SCRIPTS)
def test_nothing_is_measured_unless_the_timings_log_is_at_full(script):
    """Players who don't have the Timings log at Full pay nothing for it: every step added, clock read for a step, and time sent with a
    request sits inside "if _isTimingOn" (or "if isTimingOn", "if measure"), or in the timing functions, which check it themselves"""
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
        is_timing = "AddTiming(" in line or "GetCurrentRealTime()" in line or "KEY_GAME_LINE_READY_MS" in line
        if not is_timing or function in TIMING_FUNCTIONS or function in CLOCK_USERS_BEFORE_TIMINGS:
            continue
        if not any(GUARD.match(block) for block in blocks):
            found.append(f"{script}.psc:{number} ({function}): {line}")
    assert not found, "Measured even when the Timings log isn't at Full:\n" + "\n".join(found)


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
    FillActorBasics writes them under the keys it is given, in its order: an empty key is left out. An older DLL gives 0, and Papyrus
    asks for each as before. Whose base it is, race, voice type, relationship and combat target stay in Papyrus"""
    _scripts_or_skip()
    full, nearby = _basics_keys("FullBasicsKeys"), _basics_keys("NearbyBasicsKeys")
    assert full == dict(enumerate(BASICS_KEYS))
    assert nearby == {i: key for i, key in enumerate(BASICS_KEYS) if key not in ("KEY_ACTOR_ISGHOST", "KEY_ACTOR_ISUNIQUE", "KEY_ACTOR_PLUGIN", "KEY_ACTOR_LOCALID")}
    clips = _function("MantellaConversation", "FullBasicsKeys")
    check = clips.index("if repository.IsVoiceClipsInstalled()") # Only with MantellaVoiceClips.dll, as before
    assert clips[check + 1] == "keys[9] = mConsts.KEY_ACTOR_PLUGIN" and clips[check + 2] == "keys[10] = mConsts.KEY_ACTOR_LOCALID"
    build = _function("MantellaConversation", "buildActorSetting")
    call = next(i for i, line in enumerate(build) if "SKSE_HTTP.FillActorBasics(handle, FullBasicsKeys(), actorToBuild, base, builtFrom" in line)
    assert build[call].endswith("== 1") and "actorName = FillActorBasicsOneByOne(handle, actorToBuild, base, builtFrom, isPlayerCharacter)" in build
    nearby_build = _function("MantellaConversation", "buildNearbySetting")
    assert any("SKSE_HTTP.FillActorBasics(handle, NearbyBasicsKeys(), npc, base, builtFrom" in line and line.endswith("!= 1")
               for line in nearby_build)
    for papyrus in (" ".join(build), " ".join(nearby_build)):
        assert "getrace()" in papyrus and "getrelationshiprank(PlayerRef)" in papyrus and "GetVoiceType()" in papyrus and "getcombattarget()" in papyrus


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
    lists = _function("MantellaConversation", "SetShoutNearbyAndBusy")
    assert "foundNames = SKSE_HTTP.GetDisplayNames(nearby)" in lists and "foundIds = SKSE_HTTP.GetFormIDs(nearby)" in lists
    assert "names[i + 1] = nearby[i].GetDisplayName()" in lists # An older SKSE_HTTP's way
    assert "string[] foundBusyNames = SKSE_HTTP.GetDisplayNames(busy)" in lists


def test_the_number_for_people_of_the_same_name_is_one_plugin_call_with_a_new_skse_http():
    """Counting asked the game for the name of everyone in the conversation, a frame each, for each person who joined"""
    _scripts_or_skip()
    add = _function("MantellaConversation", "AddActors")
    count = add.index("int nameCount = SKSE_HTTP.CountSameName(Participants, possibleNewActor)")
    assert add[count + 1] == "if nameCount == 0" # An older SKSE_HTTP.dll
    assert "if (currentActor.GetDisplayName() == possibleNewActor.GetDisplayName())" in add[count:]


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
             ("repository.shoutHearingDistance", "!repository.shoutExcludeFollowers", "repository.shoutRequireLineOfSight")]
    for rule in rules:
        assert any(all(part in line for part in rule) for line in why)
        assert any(all(part in line for part in rule) and "conversation.Participants" in line for line in plugin)


def test_the_search_for_people_nearby_is_one_plugin_call_with_a_new_skse_http():
    """Each check in Papyrus waited for the next frame, about 0.3 s a person. With an SKSE_HTTP.dll that has FindPeopleNearby, the checks
    run there in one call. An older DLL keeps the checks in Papyrus"""
    _scripts_or_skip()
    find = _function("MantellaShout", "FindNearbyAndBusyWith")
    check = next(i for i, line in enumerate(find) if line == "if SKSE_HTTP.HasFindPeopleNearby()")
    assert find[check + 1].startswith("return FindInPlugin(")
    assert any("MantellaActorChecks.UnavailableReason(npc, allowInCombat)" in line for line in find[check:]) # The older DLL's way
    plugin = _function("MantellaShout", "FindInPlugin")
    calls = [line for line in plugin if "SKSE_HTTP.FindPeopleNearby(" in line]
    assert len(calls) == 2 and calls[0].endswith("maxCount, false)") and calls[1].endswith("busyMax, true)")
    assert all("conversation.Participants" in line and "repository.giafac_Following" in line for line in calls)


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
    assert weather[weather.index("if readHour") + 1] == "keys[3] = mConsts.KEY_CONTEXT_TIME"
    call = weather.index("if SKSE_HTTP.FillWeatherAndHour(context, keys, PlayerRef) == 1")
    assert weather[call + 2] == "_initialTime = SKSE_HTTP.getInt(context, mConsts.KEY_CONTEXT_TIME, _initialTime)"
    assert "AddCurrentWeather(context)" in weather and "_initialTime = GetCurrentHourOfDay()" in weather # An older SKSE_HTTP's way
    assert weather[-1] == "SKSE_HTTP.setInt(context, mConsts.KEY_CONTEXT_TIME, _initialTime)" # The hour read last when it isn't read again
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
