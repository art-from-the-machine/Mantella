"""The indoor places of the game: finding one by its name, getting the list from the game, and MeetAt, with which somebody agrees on a
meeting with the player (src/world_stories/places.py)"""
import json
import logging
import threading

import pytest
from fastapi.testclient import TestClient

from src.actions import function_manager
from src.actions.action_rules import is_meet_at_used
from src.actions.function_manager import FunctionManager
from src.config.definitions.action_definitions import ACTION_KINDS, GROUP, NPC_EVENT, actions_key
from src.game_manager import GameStateManager
from src.http.communication_constants import communication_constants as comm_consts
from src.world_stories import game_messages
from src.world_stories.daily_work import GameReply
from src.world_stories.places import Place, Places, clean_place_name
from src.world_stories.story_people import HOLD_NAMES
from tests.test_conversation_events_flow import HULDA, FakeGame, manager, model  # noqa: F401 (fixtures)
from tests.world_stories.test_story_messages import WORLD_ID, day_message, models, turn_on  # noqa: F401 (fixtures)

PLACES = comm_consts.KEY_REQUESTTYPE_WORLDSTORIES_PLACES
MARE = "Skyrim.esm:01605E"
# As MantellaQuestChecks.ListPlaces gives them
LIST = [f"{MARE}|The Bannered Mare|Whiterun Hold|Whiterun",
        "Skyrim.esm:0165A3|Dragonsreach|Whiterun Hold|Whiterun",
        "Skyrim.esm:016778|Hall of the Dead|Whiterun Hold|Whiterun",
        "Skyrim.esm:016DF1|Hall of the Dead|The Reach|Markarth",
        "Skyrim.esm:016789|Hall of the Dead|Eastmarch|Windhelm",
        "Skyrim.esm:0133C6|Sleeping Giant Inn|Whiterun Hold|Riverwood",
        "Skyrim.esm:01A2B3|Old Cabin||",
        "Skyrim.esm:01A2B4|Old Cabin|The Rift|",
        "Skyrim.esm:01A2B5|Old Cabin|Haafingar|Dragon Bridge",
        "Dragonborn.esm:01A574|Ulfr's House|Solstheim|",
        "My Inns.esp:000801|Hulda's Second-Best Inn|Whiterun Hold|Whiterun"]


@pytest.fixture
def places() -> Places:
    places = Places()
    places.take(LIST)
    return places


def places_message(places=tuple(LIST), **values):
    """As MantellaListenerScript.SendPlaces sends it"""
    return {comm_consts.KEY_REQUESTTYPE: PLACES, comm_consts.KEY_WORLDSTORIES_PLACES: list(places), **values}


# --- Finding a place by its name ---

@pytest.mark.parametrize("name", ["The Bannered Mare", "Bannered Mare", "the bannered mare", " THE  BANNERED MARE. ", '"Bannered Mare"', "The Bannered-Mare"])
def test_a_place_is_found_however_its_name_is_written(places, name):
    assert places.find(name) == Place(MARE, "The Bannered Mare", "Whiterun Hold", "Whiterun")


@pytest.mark.parametrize("name", ["Hulda's Second-Best Inn", "huldas second best inn", "The Hulda’s Second Best Inn"])
def test_a_place_of_a_mod(places, name):
    assert places.find(name).id == "My Inns.esp:000801"


@pytest.mark.parametrize("name", ["", "The", "Mare", "Whiterun", "The Bannered Mare in Whiterun", "The Winking Skeever", None])
def test_an_unknown_place(places, name):
    assert places.find(name) is None


@pytest.mark.parametrize("here,town", [("Markarth", "Markarth"), ("the reach", "Markarth"), ("Windhelm", "Windhelm"), ("Dragonsreach", "Whiterun"),
                                       ("Sleeping Giant Inn", "Whiterun"), ("The Reach", "Markarth")])
def test_the_same_name_twice_means_the_one_where_the_player_is(places, here, town):
    places.current = here
    assert places.find("Hall of the Dead").town == town


@pytest.mark.parametrize("here", ["", "Skyrim", "Bleak Falls Barrow", "Hall of the Dead"])
def test_the_same_name_twice_while_the_player_is_somewhere_else(places, here):
    """One that is in a town is meant rather than one in the wilderness"""
    places.current = here
    assert places.find("Hall of the Dead").town and places.find("Old Cabin").town == "Dragon Bridge"


def test_the_same_name_twice_in_the_hold_of_the_player(places):
    places.current = "The Rift"
    assert places.find("Old Cabin").hold == "The Rift"


def test_the_same_name_in_two_towns_of_one_hold():
    places = Places()
    places.take(["a:1|Farmhouse|Whiterun Hold|Riverwood", "a:2|Farmhouse|Whiterun Hold|Rorikstead", "a:3|Frostfruit Inn|Whiterun Hold|Rorikstead"])
    for here, expected in [("Rorikstead", "a:2"), ("Frostfruit Inn", "a:2"), ("Riverwood", "a:1"), ("Whiterun Hold", "a:1")]:
        places.current = here
        assert places.find("Farmhouse").id == expected


def test_a_building_whose_name_exists_twice_does_not_say_where_the_player_is(places):
    places.take([*LIST, "a:1|Old Shack|The Rift|Riften", "a:2|Old Shack|The Reach|Markarth"])
    places.current = "Hall of the Dead"
    assert places.find("Old Shack").id == "a:1" # Simply the first one


def test_no_list_yet():
    places = Places()
    assert not places.are_known and len(places) == 0 and places.find("The Bannered Mare") is None


@pytest.mark.parametrize("lines", [[], ["", "x", "a|b", "|The Bannered Mare||", "Skyrim.esm:01605E|...||", None, 5]])
def test_a_list_that_cannot_be_read_changes_nothing(places, lines):
    places.take(lines)
    assert places.find("The Bannered Mare") and len(places) == len(LIST)
    empty = Places()
    empty.take(lines)
    assert not empty.are_known


def test_a_newer_list_replaces_the_one_before(places):
    places.take([LIST[1]])
    assert len(places) == 1 and places.find("The Bannered Mare") is None


def test_the_cleaned_name():
    assert clean_place_name("The") == "the" and clean_place_name("Jorrvaskr's _Yard_") == "jorrvaskrs yard"


# --- For somebody in a story: their hold and their town count, and not where the player is ---

HOLD_NAMES_IN_GAME = {**HOLD_NAMES, "reach": "The Reach"}


@pytest.fixture
def story_places() -> Places:
    places = Places()
    places.take(LIST, HOLD_NAMES_IN_GAME)
    places.current = "Whiterun"
    return places


@pytest.mark.parametrize("hold,towns,town", [("eastmarch", ["windhelm"], "Windhelm"), ("eastmarch", [], "Windhelm"), ("", ["markarth"], "Markarth"), ("whiterun_hold", ["windhelm"], "Windhelm")])
def test_the_same_name_twice_means_the_one_where_they_live(story_places, hold, towns, town):
    assert story_places.find("Hall of the Dead", hold, towns).town == town


def test_a_place_in_another_hold_is_found_too(story_places):
    assert story_places.find("Ulfr's House", "whiterun_hold", ["whiterun"]).hold == "Solstheim" and story_places.find("Old Mill", "whiterun_hold") is None


def test_the_places_of_a_hold(story_places):
    """Each name once, in order. The hold is known by what the game calls it"""
    story_places.take([*LIST, "a:1|Dragonsreach|Whiterun Hold|"], HOLD_NAMES_IN_GAME)
    assert story_places.names_in("whiterun_hold") == ["Dragonsreach", "Hall of the Dead", "Hulda's Second-Best Inn", "Sleeping Giant Inn", "The Bannered Mare"]
    assert story_places.names_in("solstheim") == ["Ulfr's House"] and story_places.names_in("") == story_places.names_in("nowhere") == []
    german = Places()
    german.take(["a:1|Zur Beflaggten Mähre|Fürstentum Weißlauf|Weißlauf"], {"whiterun_hold": "Fürstentum Weißlauf"})
    assert german.names_in("whiterun_hold") == ["Zur Beflaggten Mähre"] and german.find("zur beflaggten mähre", "whiterun_hold")
    assert Places().names_in("whiterun_hold") == []


def test_the_town_somebody_lives_in(story_places):
    assert story_places.town_among(["bannered_mare", "riverwood", "whiterun"]) == "Riverwood" and story_places.town_among(["the_companions"]) == ""


def test_waiting_for_a_list_that_is_on_its_way(places):
    """And not for one nobody has asked for, one that is there, or a second time for one that never came"""
    places.wait_until_known(60)
    late = Places()
    late.wait_until_known(60)
    late.asked()
    threading.Timer(0.05, lambda: late.take(LIST)).start()
    late.wait_until_known(10)
    assert late.are_known
    never = Places()
    never.asked()
    never.wait_until_known(0.01)
    never.wait_until_known(60)
    assert not never.are_known


def test_a_list_that_cannot_be_read_ends_the_waiting():
    places = Places()
    places.asked()
    places.take([])
    places.wait_until_known(60)
    assert not places.are_known


@pytest.mark.parametrize("why", ["", "World Stories is off", "nobody would remember a talk", "an older add-on"])
def test_the_list_is_also_asked_for_because_of_stories(manager: GameStateManager, default_config, models, why):  # noqa: F811
    """MeetAt isn't ticked anywhere"""
    if why != "World Stories is off":
        turn_on(default_config)
    default_config.world_stories_talks_are_remembered = why != "nobody would remember a talk"
    message = day_message(**{} if why == "an older add-on" else {**CAN_MEET, comm_consts.KEY_WORLDSTORIES_CANCOMEANDWAIT: True})
    assert manager.world_stories_day(message)[comm_consts.KEY_WORLDSTORIES_ASKPLACES] is (not why)


def test_the_list_comes_with_the_names_of_the_holds(manager: GameStateManager):  # noqa: F811
    manager.world_stories_places(places_message(["a:1|Zur Beflaggten Mähre|Fürstentum Weißlauf|Weißlauf"], **{comm_consts.KEY_WORLDSTORIES_HOLDNAMES: ["92018|Fürstentum Weißlauf"]}))
    assert manager.game.places.names_in("whiterun_hold") == ["Zur Beflaggten Mähre"]


# --- Getting the list from the game ---

def turn_on_meet_at(config, *kinds) -> None:
    config.advanced_actions_enabled = True
    for kind in ACTION_KINDS:
        setattr(config, actions_key(kind), ["MeetAt"] if kind in (kinds or ACTION_KINDS) else [])


CAN_MEET = {comm_consts.KEY_WORLDSTORIES_CANMEET: True}


def asks_for_places(manager, **values) -> bool:  # noqa: F811
    return manager.world_stories_day(day_message(**values))[comm_consts.KEY_WORLDSTORIES_ASKPLACES]


def test_the_list_is_asked_for_until_it_is_there(manager: GameStateManager, default_config):  # noqa: F811
    turn_on_meet_at(default_config)
    assert asks_for_places(manager, **CAN_MEET) and asks_for_places(manager, **CAN_MEET)
    assert manager.world_stories_places(places_message()) == game_messages.write_reply(GameReply())
    assert manager.game.places.find("Bannered Mare").id == MARE
    assert not asks_for_places(manager, **CAN_MEET)


def test_the_list_comes_with_the_questions_of_world_stories(manager: GameStateManager, default_config, models):  # noqa: F811
    turn_on(default_config)
    turn_on_meet_at(default_config)
    reply = manager.world_stories_day(day_message(**CAN_MEET))
    assert reply[comm_consts.KEY_WORLDSTORIES_ASKPLACES] and reply[comm_consts.KEY_WORLDSTORIES_NAMES]


@pytest.mark.parametrize("why", ["older add-on", "Advanced Actions off", "not ticked", "only where the NPCs don't know the player is there"])
def test_the_list_is_not_asked_for(manager: GameStateManager, default_config, why):  # noqa: F811
    turn_on_meet_at(default_config, *([NPC_EVENT] if why.startswith("only") else []))
    if why == "Advanced Actions off":
        default_config.advanced_actions_enabled = False
    elif why == "not ticked":
        for kind in ACTION_KINDS:
            setattr(default_config, actions_key(kind), ["TravelTo"])
    assert is_meet_at_used(default_config) is (why == "older add-on")
    assert not asks_for_places(manager, **({} if why == "older add-on" else CAN_MEET))


def test_one_kind_of_conversation_is_enough(default_config):
    turn_on_meet_at(default_config, GROUP)
    assert is_meet_at_used(default_config)


@pytest.mark.parametrize("values", [{comm_consts.KEY_WORLDSTORIES_PLACES: None}, {comm_consts.KEY_WORLDSTORIES_PLACES: "x"}, {comm_consts.KEY_WORLDSTORIES_PLACES: []}])
def test_a_message_without_a_list(manager: GameStateManager, values):  # noqa: F811
    assert manager.world_stories_places(places_message(**values)) == game_messages.write_reply(GameReply())
    assert not manager.game.places.are_known


def test_mantella_knows_where_the_player_is(manager: GameStateManager):  # noqa: F811
    game = FakeGame(manager)
    game.start(HULDA)
    manager._GameStateManager__update_context({comm_consts.KEY_CONTEXT: {comm_consts.KEY_CONTEXT_LOCATION: "Whiterun"}})
    assert manager.game.places.current == "Whiterun"


# --- MeetAt: what Mantella understands and sends ---

@pytest.fixture
def meet(manager: GameStateManager, default_config):  # noqa: F811
    """Reads a call of the model like in a conversation, and returns what the game gets"""
    FunctionManager.load_all_actions()
    turn_on_meet_at(default_config)
    FunctionManager._last_tool_calls = []

    def read(**values):
        arguments = {"source": ["Hulda"], "place": "the bannered mare", "days_from_now": 1, "hour": 20, "reason": "To talk about the inn.", **values}
        calls = [{"function": {"name": "MeetAt", "arguments": json.dumps({key: value for key, value in arguments.items() if value is not None})}}]
        actions = FunctionManager.parse_function_calls(calls, None, manager.game)
        return actions[0]["arguments"] if actions else None
    return read


def test_a_meeting(manager: GameStateManager, meet):  # noqa: F811
    manager.game.places.take(LIST)
    assert meet() == {"source": ["Hulda"], "place": "The Bannered Mare", "place_id": MARE, "place_succeeded": True, "places_missing": False, "days_from_now": 1, "hour": 20,
                      "reason": "To talk about the inn."}


def test_an_unknown_place_still_reaches_the_game_which_says_so(manager: GameStateManager, meet):  # noqa: F811
    manager.game.places.take(LIST)
    sent = meet(place="The Winking Skeever")
    assert sent["place"] == "The Winking Skeever" and sent["place_id"] == "" and sent["place_succeeded"] is False and sent["places_missing"] is False


def test_without_a_list_the_game_is_asked_for_it(manager: GameStateManager, meet):  # noqa: F811
    sent = meet()
    assert sent["place_succeeded"] is False and sent["places_missing"] is True
    manager.game.places.take(LIST)
    assert meet()["place_id"] == MARE # The same call again, once the list is there


@pytest.mark.parametrize("has_list,line", [
    (True, "Hulda can't meet you at Old Mill: there is no building with that name in the game"),
    (False, "Mantella doesn't have the game's list of buildings yet. The game sends it now, and then Mantella looks up Old Mill")])
def test_the_log_says_who_cannot_come_where_and_why(manager: GameStateManager, meet, caplog, has_list, line):  # noqa: F811
    manager.game.places.take(LIST if has_list else [])
    with caplog.at_level(logging.INFO, logger=function_manager.log.name):
        meet(place="Old Mill")
    assert line in [record.getMessage() for record in caplog.records]


@pytest.mark.parametrize("name,place_id,written", [("the bannered mare", MARE, "The Bannered Mare"), ("Old Mill", "", "Old Mill"), (None, "", "")])
def test_the_list_comes_with_the_place_of_a_meeting(manager: GameStateManager, caplog, name, place_id, written):  # noqa: F811
    """The meeting was agreed on before the list was there"""
    question = {comm_consts.KEY_WORLDSTORIES_PLACENAME: name, comm_consts.KEY_WORLDSTORIES_PLACENUMBER: 12}
    with caplog.at_level(logging.WARNING):
        reply = manager.world_stories_places(places_message(**question))
    assert reply == game_messages.write_reply(GameReply()) | {comm_consts.KEY_WORLDSTORIES_PLACENUMBER: 12, comm_consts.KEY_WORLDSTORIES_PLACEID: place_id,
                                                             comm_consts.KEY_WORLDSTORIES_PLACENAME: written}
    assert manager.game.places.are_known and ("there is no building with that name" in caplog.text) is (not place_id)


@pytest.mark.parametrize("written,read", [("20", 20), (20.0, 20), ("20.0", 20), (0, 0), ("8 PM", None), ("", None), ([20], None)])
def test_an_hour_the_model_writes_in_another_way(manager: GameStateManager, meet, written, read):  # noqa: F811
    """The game says that the time could not be read, if it is missing"""
    manager.game.places.take(LIST)
    assert meet(hour=written).get("hour") == read


def test_the_same_meeting_is_not_agreed_on_twice_in_a_row(manager: GameStateManager, meet):  # noqa: F811
    manager.game.places.take(LIST)
    assert meet() and meet() is None and meet(hour=21)


# --- Through the web route ---

@pytest.fixture
def send(server, default_mantella_route, default_config):
    server._setup_routes([default_mantella_route])
    client = TestClient(server.app)

    def post(message):
        return client.post("/mantella", json=message).json()
    post(day_message()) # The first one loads the settings
    turn_on_meet_at(default_config)
    return post


def test_the_list_over_the_route(send):
    assert send(day_message(**CAN_MEET))[comm_consts.KEY_WORLDSTORIES_ASKPLACES] is True
    assert send(places_message()) == game_messages.write_reply(GameReply())
    assert send(day_message(**CAN_MEET))[comm_consts.KEY_WORLDSTORIES_ASKPLACES] is False


def test_the_place_of_a_meeting_over_the_route(send):
    reply = send(places_message(**{comm_consts.KEY_WORLDSTORIES_PLACENAME: "dragonsreach", comm_consts.KEY_WORLDSTORIES_PLACENUMBER: 5}))
    assert reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_WORLDSTORIES and reply[comm_consts.KEY_WORLDSTORIES_PLACEID] == "Skyrim.esm:0165A3"


def test_the_list_stays_when_the_settings_load_anew(send, default_mantella_route):
    send(places_message())
    before = default_mantella_route._mantella_route__game
    default_mantella_route._setup_route()
    after = default_mantella_route._mantella_route__game
    assert after is not before and after.game.places.find("Bannered Mare").id == MARE
