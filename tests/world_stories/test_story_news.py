"""What the game hears about the people who want to talk to the player: the messages it shows, who can come, and the request that stays
open until there is something new. Also over the real web route, and in whole conversations of the real game manager"""
import asyncio
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from src.game_manager import GameStateManager
from src.http.communication_constants import communication_constants as comm_consts
from src.world_stories import game_messages
from src.world_stories.game_news import GameNews, NewsRequest, OpenRequests, WaitsInGame, wants_to_talk_message
from src.world_stories.story import Meeting, PersonRef
from tests.test_conversation_events_flow import HULDA, MIKAEL, NPC_LINE, YSOLDA, FakeGame, FakeModel, manager, model  # noqa: F401 (fixtures)
from tests.test_conversation_events_flow import PLAYER as PLAYER_PERSON
from tests.world_stories.story_world import MARE, PLAYER, WORLD_ID, FakeJudge, FakeWriter, World, is_nobody_expected
from tests.world_stories.test_story_messages import DAY, END, answers_message, day_message, models, turn_on  # noqa: F401 (fixtures)

ANNA, BJORN, CARLA, FREYA, GUNNAR = "Anna Longhair", "Bjorn Oakhand", "Carla Swift", "Freya Stone", "Gunnar Ash"
NEWS = comm_consts.KEY_REQUESTTYPE_WORLDSTORIES_NEWS
MESSAGES, NAMES, NEWS_ID, NUMBER, ASK = (comm_consts.KEY_WORLDSTORIES_MESSAGES, comm_consts.KEY_WORLDSTORIES_NAMES, comm_consts.KEY_WORLDSTORIES_NEWSID,
                                         comm_consts.KEY_WORLDSTORIES_NEWSNUMBER, comm_consts.KEY_WORLDSTORIES_ASKNEWS)
CAN_COME = {comm_consts.KEY_WORLDSTORIES_CANCOMEANDWAIT: True}


def news_message(news_id: str = "", number: int = 1, world_id: str = WORLD_ID):
    """As MantellaListenerScript.AskForStoryNews sends it"""
    return {comm_consts.KEY_REQUESTTYPE: NEWS, comm_consts.KEY_STARTCONVERSATION_WORLDID: world_id, NEWS_ID: news_id, NUMBER: number}


# --- The texts ---

@pytest.mark.parametrize("names,expected", [
    (["Jon"], "Jon wants to talk to you."), (["Jon", "Idolaf"], "Jon and Idolaf want to talk to you."),
    (["Jon", "Idolaf", "Olfina"], "Jon, Idolaf and Olfina want to talk to you."),
    (["Jon", "Idolaf", "Olfina", "Brenuin"], "Jon, Idolaf and 2 others want to talk to you."),
    (["Jon", "Idolaf", "Olfina", "Brenuin", "Ysolda"], "Jon, Idolaf and 3 others want to talk to you.")])
def test_names_are_merged_into_one_message(names, expected):
    assert wants_to_talk_message(names) == expected


def two_stories(world: World) -> None:
    """Anna and Bjorn want to talk because of the first one, and Freya because of a later one"""
    world.config.world_stories_days_shortest = world.config.world_stories_days_longest = 9
    world.judge.wants = {ANNA: "a", BJORN: "b"}
    world.with_story()
    world.day(12)
    world.judge.wants = {FREYA: "f"}
    world.start(FREYA)
    world.judge.wants = {}
    assert len(world.all) == 2


def test_several_stories_share_one_message_and_the_longest_wait_comes_first(world: World):
    two_stories(world)
    assert world.shown == [f"{ANNA}, {BJORN} and {FREYA} want to talk to you."]
    assert world.wanting == [ANNA, BJORN, FREYA]
    world.talk(ANNA)
    assert world.wanting == [BJORN, FREYA] and world.shown == [f"{BJORN} and {FREYA} want to talk to you."]
    world.talk(BJORN)
    world.talk(FREYA)
    assert world.shown == []


def test_who_can_come(world: World):
    two_stories(world)
    world.is_like(ANNA, dead=True)
    world.is_like(BJORN, follower=True) # With the player already, so nobody has to come. But they still want to talk
    world.is_like(FREYA, game_ref_id="0FFFFF")
    world.day(13)
    news = world.stories.news(WORLD_ID)
    assert news.can_come == (PersonRef(FREYA, world.person(FREYA).base_id, "0FFFFF"),)
    assert news.messages == (f"{BJORN} and {FREYA} want to talk to you.",)
    world.is_like(BJORN, follower=False)
    world.is_like(FREYA, exists=False)
    world.day(14)
    assert world.wanting == [BJORN] and world.shown == [f"{BJORN} wants to talk to you."]


def test_the_player_leaves_the_hold(world: World):
    """They wait for the next visit. Whether the player is in their town is up to the game"""
    two_stories(world)
    world.day(13, hold="the_rift")
    assert world.wanting[:3] == [ANNA, BJORN, FREYA]


def test_the_same_news_have_the_same_id(world: World):
    two_stories(world)
    before = world.stories.news(WORLD_ID).id
    world.start_again()
    assert world.stories.news(WORLD_ID).id == before
    world.day(13)
    assert world.stories.news(WORLD_ID).id == before
    world.talk(ANNA)
    assert len({before, world.stories.news(WORLD_ID).id, GameNews().id, GameNews(is_over=True).id}) == 4


def test_a_playthrough_without_stories(world: World):
    assert world.stories.news("Other2") == GameNews() and world.stories.news("") == GameNews()
    assert world.stories.tell_conversation([PersonRef(ANNA)]) == []


# --- The form of the messages ---

def test_the_add_on_says_that_it_can_do_it():
    assert game_messages.can_people_come(CAN_COME)
    assert not game_messages.can_people_come({}) and not game_messages.can_people_come({comm_consts.KEY_WORLDSTORIES_CANCOMEANDWAIT: 1})
    assert not game_messages.can_people_come({"mantella_world_stories_can_people_come": True}) # From before people waited for the player


def test_the_reply_with_news():
    news = GameNews(("Jon wants to talk to you.",), (PersonRef("Jon", "00A001", "00B001"),))
    reply = game_messages.write_news(news_message(number=7), news)
    assert reply == {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_WORLDSTORIES, comm_consts.KEY_WORLDSTORIES_ASKQUESTS: False, NUMBER: 7, NEWS_ID: news.id, ASK: True,
                     MESSAGES: ["Jon wants to talk to you."], NAMES: ["Jon"], comm_consts.KEY_WORLDSTORIES_BASEIDS: ["00A001"], comm_consts.KEY_WORLDSTORIES_REFIDS: ["00B001"]}
    nothing = game_messages.write_news(news_message(), GameNews())
    assert MESSAGES not in nothing and NAMES not in nothing and nothing[ASK] is True and nothing[NEWS_ID]
    assert game_messages.write_news(news_message(), GameNews(is_over=True))[ASK] is False
    replaced = game_messages.write_news(news_message(), None)
    assert NUMBER not in replaced and NEWS_ID not in replaced and replaced[ASK] is False


WAITING_KEYS = (comm_consts.KEY_WORLDSTORIES_WAITNAMES, comm_consts.KEY_WORLDSTORIES_WAITBASEIDS, comm_consts.KEY_WORLDSTORIES_WAITREFIDS,
                comm_consts.KEY_WORLDSTORIES_WAITPLACES, comm_consts.KEY_WORLDSTORIES_WAITLINES)


def test_the_reply_with_people_who_wait():
    news = GameNews(waiting=(WaitsInGame(PersonRef("Jon", "00A001", "00B001"), "Skyrim.esm:01605E", "Meet Jon at The Bannered Mare"), WaitsInGame(PersonRef("Idolaf"), "", "Meet Idolaf")))
    reply = game_messages.write_news(news_message(), news)
    assert [reply[key] for key in WAITING_KEYS] == [["Jon", "Idolaf"], ["00A001", ""], ["00B001", ""], ["Skyrim.esm:01605E", ""], ["Meet Jon at The Bannered Mare", "Meet Idolaf"]]
    assert not any(key in game_messages.write_news(news_message(), GameNews()) for key in WAITING_KEYS) # The add-on can't read an empty list


def test_what_the_game_says_with_its_request():
    request = game_messages.read_news_request({**news_message("abc"), NAMES: ["Jon", "Idolaf"], comm_consts.KEY_WORLDSTORIES_BASEIDS: ["00A001", ""],
                                               comm_consts.KEY_WORLDSTORIES_REFIDS: ["00B001", ""], comm_consts.KEY_WORLDSTORIES_ANSWERS: ["brought", "at|Dragonsreach"],
                                               comm_consts.KEY_WORLDSTORIES_MEETINGS: ["1|80467|106107|Hulda|The Bannered Mare|a|reason ", "2|-33552384|0|Jon||"]})
    assert request.known_id == "abc" and request.answers == ((PersonRef("Jon", "00A001", "00B001"), "brought"), (PersonRef("Idolaf"), "at|Dragonsreach"))
    assert request.meetings == (Meeting(PersonRef("Hulda", "013A53", "019E7B"), "The Bannered Mare", "a|reason"), Meeting(PersonRef("Jon", "000800"), "", "", was_missed=True))
    assert game_messages.read_news_request(news_message()) == NewsRequest()


@pytest.mark.parametrize("values", [{comm_consts.KEY_WORLDSTORIES_MEETINGS: ["", "3|1|2|Hulda|x|y", "1|1|2||x|y", "1|2|3", None]},
                                    {NAMES: ["Jon"], comm_consts.KEY_WORLDSTORIES_ANSWERS: ["brought"]}, {comm_consts.KEY_WORLDSTORIES_MEETINGS: None, NAMES: None}])
def test_what_can_not_be_read_is_left_out(values):
    assert game_messages.read_news_request({**news_message(), **values}) == NewsRequest()


def test_the_names_of_the_holds():
    names = game_messages.read_hold_names({comm_consts.KEY_WORLDSTORIES_HOLDNAMES: ["92018|Fürstentum Weißlauf", "1|Nowhere", "x|y", "92016|"]})
    assert names["whiterun_hold"] == "Fürstentum Weißlauf" and names["eastmarch"] == "Eastmarch" and len(names) == 10
    assert game_messages.read_hold_names({})["whiterun_hold"] == "Whiterun Hold" # An older add-on doesn't send them


def test_the_place_in_the_context():
    assert game_messages.read_place_here({comm_consts.KEY_CONTEXT: {comm_consts.KEY_CONTEXT_STORYPLACE: "Skyrim.esm:01605E"}}) == "Skyrim.esm:01605E"
    assert game_messages.read_place_here({}) == game_messages.read_place_here({comm_consts.KEY_CONTEXT: {}}) == ""


@pytest.mark.parametrize("is_enabled,is_new,expected", [(True, True, True), (True, False, False), (False, True, False)])
def test_when_the_game_is_told_to_ask(world: World, is_enabled, is_new, expected):
    world.config.world_stories_enabled = is_enabled
    world.is_add_on_new = is_new
    reply = world.send_day(10)
    assert reply.asks_for_news is expected
    assert game_messages.write_reply(reply)[ASK] is expected
    assert not world.answer_questions(reply) or not reply.people or is_enabled


def test_a_day_that_cannot_be_read(world: World):
    assert not world.stories.on_day("", PLAYER, 10, can_people_come=True).asks_for_news
    assert not world.stories.on_day(WORLD_ID, PLAYER, None, can_people_come=True).asks_for_news


# --- The open request ---

def test_a_newer_request_ends_the_one_before():
    async def play():
        requests = OpenRequests()
        first = requests.open()
        waiting = asyncio.ensure_future(first.wait())
        await asyncio.sleep(0)
        second = requests.open()
        await asyncio.wait_for(waiting, 1)
        assert first.is_replaced and not second.is_replaced
        requests.close(first) # It must not close the newer one
        waiting = asyncio.ensure_future(second.wait())
        threading.Thread(target=requests.look_again).start()
        await asyncio.wait_for(waiting, 1)
        requests.close(second)
        requests.look_again() # Nobody waits
    asyncio.run(play())


def test_a_change_after_the_server_has_stopped():
    requests = OpenRequests()

    async def open_one():
        requests.open()
    asyncio.run(open_one())
    requests.look_again()


# --- The real game manager ---

def with_wish(models, **wants) -> None:  # noqa: F811
    models.judge.wants = {name.replace("_", " "): reason for name, reason in wants.items()}


GAME_WORLD = PLAYER_PERSON.name + "Test1" # The playthrough of FakeGame


def play_day(manager: GameStateManager, day: int, world_id: str = GAME_WORLD, **values):  # noqa: F811
    reply = first = manager.world_stories_day({**day_message(day), **CAN_COME, comm_consts.KEY_STARTCONVERSATION_WORLDID: world_id, comm_consts.KEY_WORLDSTORIES_PLAYERNAME: PLAYER_PERSON.name, **values})
    while NAMES in reply:
        reply = manager.world_stories_answers({**answers_message(reply, day), comm_consts.KEY_STARTCONVERSATION_WORLDID: world_id})
    assert manager.world_stories.wait_until_idle(20)
    return first


@pytest.fixture
def hulda_wants(manager: GameStateManager, default_config, models) -> GameStateManager:  # noqa: F811
    """Hulda is in a story, and wants to talk to the player"""
    turn_on(default_config, want="Hulda")
    with_wish(models, Hulda="She heard that the Prisoner can keep a secret")
    assert play_day(manager, 10)[ASK] is True
    models.judge.wants = {}
    assert [person.name for person in news_of(manager).can_come] == ["Hulda"]
    return manager


def news_of(manager: GameStateManager) -> GameNews:  # noqa: F811
    return manager.world_stories_news(news_message(world_id=GAME_WORLD))


def end(game: FakeGame) -> None:
    game.send(END)


TOLD = "Hulda wants to talk to Prisoner. Reason: She heard that the Prisoner can keep a secret"
REMEMBERS = "What Hulda remembers of it: Hulda remembers 1."


def test_a_whole_conversation(hulda_wants: GameStateManager, model: FakeModel, monkeypatch):  # noqa: F811
    """The person brings it up, it is not remembered a second time, and the message is gone afterwards"""
    game = FakeGame(hulda_wants)
    game.start(HULDA)
    game.say("What is it?")
    assert TOLD in model.npc_requests[0] and REMEMBERS in model.npc_requests[0]
    for text in ("Tell me more.", "I will help you.", "Goodbye then"):
        game.say(text)
    assert model.npc_requests[-1].count(TOLD) == 1 # Once, and it stays in the conversation
    summaries = []
    request_call = model.request_call
    monkeypatch.setattr(model, "request_call", lambda messages, topic_log=None: (summaries.append(str(messages.get_openai_messages())), request_call(messages, topic_log))[1])
    end(game)
    assert summaries and "What is it?" in summaries[-1] and TOLD not in summaries[-1] and REMEMBERS not in summaries[-1]
    assert is_nobody_expected(news_of(hulda_wants))
    game.start(HULDA)
    game.say("Hello again")
    assert all("wants to talk to Prisoner" not in request for request in model.npc_requests[-1:])


def test_the_person_speaks_first(hulda_wants: GameStateManager, model: FakeModel):  # noqa: F811
    """They have walked up to the player, so the very first request says why"""
    game = FakeGame(hulda_wants)
    send = game.send
    game.send = lambda request: send({**request, comm_consts.KEY_STARTCONVERSATION_NPCINITIATIVE: True} # type: ignore[method-assign]
                                     if request[comm_consts.KEY_REQUESTTYPE] == comm_consts.KEY_REQUESTTYPE_STARTCONVERSATION else request)
    game.start(HULDA)
    assert game.lines and TOLD in model.npc_requests[0] and REMEMBERS in model.npc_requests[0]


def test_a_conversation_that_is_too_short(hulda_wants: GameStateManager, model: FakeModel):  # noqa: F811
    game = FakeGame(hulda_wants)
    game.start(HULDA)
    end(game)
    assert [person.name for person in news_of(hulda_wants).can_come] == ["Hulda"]
    game.start(HULDA)
    game.say("What is it?")
    assert TOLD in model.npc_requests[-1] # Again


def test_a_conversation_with_somebody_else_and_somebody_who_joins(hulda_wants: GameStateManager, model: FakeModel):  # noqa: F811
    game = FakeGame(hulda_wants)
    game.start(YSOLDA)
    game.say("Hello")
    assert all(TOLD not in request for request in model.npc_requests)
    game.participants.append(HULDA)
    game.actors_updated = True
    for text in ("Come here, Hulda", "What is it?", "I see"):
        game.say(text)
    assert TOLD in model.npc_requests[-1] and model.npc_requests[-1].count(TOLD) == 1
    end(game)
    assert is_nobody_expected(news_of(hulda_wants))


def test_a_conversation_the_player_is_not_part_of(hulda_wants: GameStateManager, model: FakeModel):  # noqa: F811
    game = FakeGame(hulda_wants)
    game.participants = [HULDA, MIKAEL]
    game.is_running = True
    hulda_wants.start_conversation({comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_STARTCONVERSATION, comm_consts.KEY_STARTCONVERSATION_WORLDID: GAME_WORLD,
                                    comm_consts.KEY_ACTORS: game.actors(), comm_consts.KEY_CONTEXT: game.context(), comm_consts.KEY_INPUTTYPE: comm_consts.KEY_INPUTTYPE_TEXT})
    for _ in range(8):
        hulda_wants.continue_conversation(game.continue_request())
    end(game)
    assert all(TOLD not in request for request in model.npc_requests)
    assert [person.name for person in news_of(hulda_wants).can_come] == ["Hulda"]


def test_the_player_directs_the_conversation(hulda_wants: GameStateManager, model: FakeModel, monkeypatch):  # noqa: F811
    """Director Mode: the player is not part of the scene"""
    monkeypatch.setattr("src.conversation.conversation.Conversation.hides_player", lambda self: True)
    game = FakeGame(hulda_wants)
    game.start(HULDA)
    game.say("They look at each other")
    assert all(TOLD not in request for request in model.npc_requests)


def test_a_conversation_that_is_saved_in_several_parts(hulda_wants: GameStateManager, model: FakeModel):  # noqa: F811
    """Save Summary Now, and nothing more is said afterwards"""
    game = FakeGame(hulda_wants)
    game.start(HULDA)
    for text in ("What is it?", "Tell me more.", "I will help you."):
        game.say(text)
    talk = hulda_wants.active_conversation
    talk.save_summary_only()
    assert talk.talked_with == {"Hulda"}
    assert [person.name for person in news_of(hulda_wants).can_come] == ["Hulda"] # The conversation is still running
    end(game)
    assert is_nobody_expected(news_of(hulda_wants))


def test_a_save_without_the_conversation_is_loaded(hulda_wants: GameStateManager, model: FakeModel):  # noqa: F811
    game = FakeGame(hulda_wants)
    game.start(HULDA)
    for text in ("What is it?", "Tell me more.", "I will help you."):
        game.say(text)
    play_day(hulda_wants, 10, **{comm_consts.KEY_WORLDSTORIES_NOCONVERSATION: True})
    game.start(YSOLDA) # Saves the memories of the one before
    end(game)
    assert [person.name for person in news_of(hulda_wants).can_come] == ["Hulda"]


# --- Somebody waits, in the real game manager ---

LIST = [f"{MARE}|The Bannered Mare|Whiterun Hold|Whiterun", "Skyrim.esm:0165A3|Dragonsreach|Whiterun Hold|Whiterun"]


@pytest.fixture
def hulda_waits(manager: GameStateManager, default_config, models) -> GameStateManager:  # noqa: F811
    """Hulda is in a story, and waits for the player at the Bannered Mare"""
    turn_on(default_config, want="Hulda")
    assert play_day(manager, 10)[comm_consts.KEY_WORLDSTORIES_ASKPLACES] is True
    manager.world_stories_places({comm_consts.KEY_WORLDSTORIES_PLACES: LIST, comm_consts.KEY_WORLDSTORIES_HOLDNAMES: ["92018|Whiterun Hold"]})
    models.judge.waiting.waits, models.judge.waiting.place = {"Hulda": "The Prisoner has promised to be there"}, "Bannered Mare"
    assert play_day(manager, 11)[comm_consts.KEY_WORLDSTORIES_ASKPLACES] is False
    models.judge.waiting.waits = {}
    assert news_of(manager).messages == ("Hulda is waiting for you at The Bannered Mare.",)
    return manager


WAITS = "Hulda is waiting here for Prisoner. Reason: The Prisoner has promised to be there"


def test_a_whole_conversation_at_the_place(hulda_waits: GameStateManager, model: FakeModel, monkeypatch):  # noqa: F811
    game = FakeGame(hulda_waits)
    monkeypatch.setattr(FakeGame, "context", staticmethod(lambda: {comm_consts.KEY_CONTEXT_LOCATION: "The Bannered Mare", comm_consts.KEY_CONTEXT_TIME: 12,
                                                                   comm_consts.KEY_CONTEXT_INGAMEEVENTS: [], comm_consts.KEY_CONTEXT_STORYPLACE: MARE}))
    game.start(HULDA)
    game.say("Here I am")
    assert WAITS in model.npc_requests[0] and REMEMBERS in model.npc_requests[0]
    for text in ("Tell me more.", "I will help you."):
        game.say(text)
    assert model.npc_requests[-1].count(WAITS) == 1
    end(game)
    assert is_nobody_expected(news_of(hulda_waits))


@pytest.mark.parametrize("lines", [("Here I am",), ("Here I am", "Tell me more.", "I will help you.")], ids=["too short", "long enough"])
def test_a_conversation_at_the_place_with_summaries_off(hulda_waits: GameStateManager, model: FakeModel, default_config, monkeypatch, lines):  # noqa: F811
    """The setting only decides whether a summary is written. She waits all the same, and no longer once they have talked"""
    default_config.conversation_summary_enabled = False
    game = FakeGame(hulda_waits)
    monkeypatch.setattr(FakeGame, "context", staticmethod(lambda: {comm_consts.KEY_CONTEXT_LOCATION: "The Bannered Mare", comm_consts.KEY_CONTEXT_TIME: 12,
                                                                   comm_consts.KEY_CONTEXT_INGAMEEVENTS: [], comm_consts.KEY_CONTEXT_STORYPLACE: MARE}))
    game.start(HULDA)
    for text in lines:
        game.say(text)
    assert WAITS in model.npc_requests[0]
    end(game)
    assert is_nobody_expected(news_of(hulda_waits)) == (len(lines) > 1)


def test_a_conversation_somewhere_else(hulda_waits: GameStateManager, model: FakeModel):  # noqa: F811
    game = FakeGame(hulda_waits)
    game.start(HULDA)
    game.say("Hello")
    assert "Hulda is waiting for Prisoner at The Bannered Mare. Reason: The Prisoner has promised to be there" in model.npc_requests[0] and WAITS not in model.npc_requests[0]


def test_the_request_of_the_game_starts_the_days(hulda_waits: GameStateManager):  # noqa: F811
    news = news_of(hulda_waits)
    hulda_waits.world_stories_news_request({**news_message(news.id, world_id=GAME_WORLD), NAMES: ["Hulda"], comm_consts.KEY_WORLDSTORIES_BASEIDS: [news.waiting[0].person.base_id],
                                            comm_consts.KEY_WORLDSTORIES_REFIDS: [news.waiting[0].person.ref_id], comm_consts.KEY_WORLDSTORIES_ANSWERS: ["at|Dragonsreach"]})
    waits = hulda_waits.world_stories.who_waits(GAME_WORLD, 1)[0].waits
    assert waits.received_day == 11 and waits.place == "Dragonsreach" and news_of(hulda_waits).messages == ("Hulda is waiting for you at Dragonsreach.",)


def test_the_places_are_only_asked_for_if_they_are_needed(manager: GameStateManager, default_config, models):  # noqa: F811
    asks = comm_consts.KEY_WORLDSTORIES_ASKPLACES
    assert manager.world_stories_day({**day_message(), **CAN_COME})[asks] is False # World Stories is off
    turn_on(default_config)
    assert manager.world_stories_day(day_message())[asks] is False # An older add-on
    default_config.conversation_summary_enabled = False # Makes no difference
    assert manager.world_stories_day({**day_message(), **CAN_COME})[asks] is True


def test_the_game_asks_for_news_if_somebody_still_waits_there(manager: GameStateManager, default_config, models):  # noqa: F811
    """World Stories was turned off, so the line in the journal has to go"""
    has_waiting = {comm_consts.KEY_WORLDSTORIES_HASWAITING: True}
    assert manager.world_stories_day({**day_message(), **CAN_COME, **has_waiting})[ASK] is True
    assert news_of(manager) == GameNews(is_over=True)


def test_max_count_events_and_ignored_events_do_not_drop_it(hulda_wants: GameStateManager, model: FakeModel, default_config):  # noqa: F811
    default_config.max_count_events = 0
    game = FakeGame(hulda_wants)
    game.start(HULDA)
    game.say("What is it?")
    assert TOLD in model.npc_requests[0]


def test_an_error_never_stops_a_conversation(hulda_wants: GameStateManager, model: FakeModel, monkeypatch):  # noqa: F811
    monkeypatch.setattr(hulda_wants.world_stories, "tell_conversation", lambda *_: 1 / 0)
    game = FakeGame(hulda_wants)
    game.start(HULDA)
    game.say("Hello")
    assert game.lines and NPC_LINE in game.lines[-1][1]


def test_the_story_events_stay_in_the_conversation_editor(hulda_wants: GameStateManager, model: FakeModel):  # noqa: F811
    game = FakeGame(hulda_wants)
    game.start(HULDA)
    game.say("What is it?")
    talk = hulda_wants.active_conversation
    text = talk.get_conversation_as_json()
    assert "She heard that the Prisoner can keep a secret" in text
    talk.apply_conversation_from_json(text)
    game.say("Go on")
    assert model.npc_requests[-1].count(TOLD) == 1


# --- Over the real web route ---

class RealRoute:
    """The game's requests to the web server, all in one event loop, as the server handles them"""

    def __init__(self, app, manager_of):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://mantella", timeout=30)
        self.__manager_of = manager_of

    @property
    def stories(self):
        return self.__manager_of().world_stories

    async def send(self, message):
        response = await self.client.post("/mantella", json=message)
        assert response.status_code == 200
        return response.json()

    async def day(self, day: int, **values):
        reply = first = await self.send({**day_message(day), **CAN_COME, **values})
        while NAMES in reply:
            reply = await self.send(answers_message(reply, day))
        assert await asyncio.to_thread(self.stories.wait_until_idle, 20)
        return first

    def ask(self, news_id: str = "", number: int = 1) -> asyncio.Future:
        return asyncio.ensure_future(self.send(news_message(news_id, number)))

    async def still_waits(self, request: asyncio.Future) -> bool:
        await asyncio.sleep(0.4)
        return not request.done()


@pytest.fixture
def route(server, default_mantella_route, default_config, models):  # noqa: F811
    """play(test) runs a test with RealRoute"""
    turn_on(default_config, at_once=1, days_shortest=1, days_longest=1)
    server._setup_routes([default_mantella_route])

    def play(test):
        async def run():
            real = RealRoute(server.app, lambda: default_mantella_route._mantella_route__game)
            try:
                await asyncio.wait_for(test(real), 60)
            finally:
                await real.client.aclose()
        asyncio.run(run())
    return play


async def first_wish(route: RealRoute, models) -> tuple[str, dict]:  # noqa: F811
    """The main person of the first story wants to talk to the player. Returns their name and the news"""
    change = models.judge.good_answer

    def main_wants(prompt):
        answer = change(prompt)
        answer["wants_to_talk_to_player"] = [{"name": answer["memories"][0]["name"], "reason": "a reason"}]
        return answer
    models.judge.good_answer = main_wants
    await route.day(10)
    models.judge.good_answer = change
    news = await route.ask()
    return news[NAMES][0], news


def test_the_request_waits_until_a_step_is_written(route, models):  # noqa: F811
    async def test(real: RealRoute):
        assert (await real.day(10))[ASK] is True
        nothing = await real.ask()
        assert MESSAGES not in nothing and nothing[ASK] is True # After a save was loaded, the game has no news, so it is answered at once
        request = real.ask(nothing[NEWS_ID], 2)
        assert await real.still_waits(request)
        with real.stories.store(WORLD_ID).reading() as record:
            name = record.stories[0].main.name
        models.judge.wants = {name: "a reason"}
        await real.day(11)
        news = await asyncio.wait_for(request, 5)
        assert news[MESSAGES] == [f"{name} wants to talk to you."] and news[NAMES] == [name] and news[NUMBER] == 2 and news[ASK] is True
        assert len(news[comm_consts.KEY_WORLDSTORIES_REFIDS]) == len(news[comm_consts.KEY_WORLDSTORIES_BASEIDS]) == 1 # Empty for people whose IDs nobody has written down
        assert await real.still_waits(real.ask(news[NEWS_ID], 3))
        end_all(real)
    route(test)


def end_all(real: RealRoute) -> None:
    """So no request is left open at the end of a test"""
    real.stories._WorldStories__open_requests.open()


def test_every_change_is_heard_at_once(route, models, default_config):  # noqa: F811
    """A conversation, deleting, an older save, and settings that are changed on the page. Nothing of it is sent by the game"""
    def change_setting(name, value):
        default_config.definitions.get_config_value_definition(name).value = value

    async def test(real: RealRoute):
        name, news = await first_wish(real, models)

        async def hears(change, *args) -> dict:
            nonlocal news
            request = real.ask(news[NEWS_ID])
            assert await real.still_waits(request)
            started_at = time.time()
            await asyncio.to_thread(change, *args)
            news = await asyncio.wait_for(request, 5)
            assert time.time() - started_at < 3
            return news
        assert MESSAGES not in await hears(change_setting, "world_stories_leave_out", name)
        assert (await hears(change_setting, "world_stories_leave_out", ""))[NAMES] == [name]
        over = await hears(change_setting, "world_stories_enabled", False)
        assert over[ASK] is False and MESSAGES not in over
        change_setting("world_stories_enabled", True)
        news = await real.ask(news[NEWS_ID])
        assert news[NAMES] == [name]

        def talk():
            stories, person = real.stories, PersonRef(name)
            stories.conversation_starts(WORLD_ID, 10, [person])
            assert stories.tell_conversation([person])
            stories.conversation_ended([name])
        assert MESSAGES not in await hears(talk)

        request = real.ask(news[NEWS_ID])
        await real.day(9, **{comm_consts.KEY_WORLDSTORIES_NOCONVERSATION: True}) # An older save, from before the story
        news = await asyncio.wait_for(request, 5)
        assert MESSAGES not in news and comm_consts.KEY_WORLDSTORIES_JOURNALNUMBERS not in news
        request = real.ask(news[NEWS_ID])
        await real.day(10) # They have not talked yet
        news = await asyncio.wait_for(request, 5)
        assert news[NAMES] == [name] and news[comm_consts.KEY_WORLDSTORIES_JOURNALNUMBERS] == ["1"]
        assert MESSAGES not in await hears(real.stories.delete_story, WORLD_ID, 1)
        end_all(real)
    route(test)


def test_somebody_waits_and_the_game_hears_every_change(route, models):  # noqa: F811
    """What the game says with its request can change the news, and is then answered at once. So is the button"""
    async def test(real: RealRoute):
        assert (await real.day(10))[comm_consts.KEY_WORLDSTORIES_ASKPLACES] is True
        await real.send({comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_WORLDSTORIES_PLACES, comm_consts.KEY_WORLDSTORIES_PLACES: LIST})
        nothing = await real.ask()
        with real.stories.store(WORLD_ID).reading() as record:
            name = record.stories[0].main.name
        request = real.ask(nothing[NEWS_ID])
        assert await real.still_waits(request)
        models.judge.waiting.waits, models.judge.waiting.place = {name: "a reason"}, "Dragonsreach"
        await real.day(11)
        news = await asyncio.wait_for(request, 5)
        models.judge.waiting.waits = {}
        waiting_names, base_ids, ref_ids, places, lines = (news[key] for key in WAITING_KEYS)
        assert waiting_names == [name] and places == ["Skyrim.esm:0165A3"] and lines == [f"Meet {name} at Dragonsreach"] and NAMES not in news

        def waits():
            return real.stories.who_waits(WORLD_ID, 1)[0].waits
        assert waits().received_day is None
        about_them = {NAMES: waiting_names, comm_consts.KEY_WORLDSTORIES_BASEIDS: base_ids, comm_consts.KEY_WORLDSTORIES_REFIDS: ref_ids}
        news = await asyncio.wait_for(real.send({**news_message(news[NEWS_ID]), **about_them, comm_consts.KEY_WORLDSTORIES_ANSWERS: ["at|Whiterun"]}), 5)
        assert waits().received_day == 11 and news[MESSAGES] == [f"{name} is waiting for you in Whiterun."] and news[WAITING_KEYS[3]] == [""]
        request = asyncio.ensure_future(real.send({**news_message(news[NEWS_ID]), **about_them, comm_consts.KEY_WORLDSTORIES_ANSWERS: ["at|Riverwood"]}))
        assert await real.still_waits(request)
        await asyncio.to_thread(real.stories.go_on_without_me, WORLD_ID, 1)
        news = await asyncio.wait_for(request, 10)
        assert MESSAGES not in news and WAITING_KEYS[0] not in news
        assert await asyncio.to_thread(real.stories.wait_until_idle, 20)
        end_all(real)
    route(test)


def test_a_newer_request_takes_the_place_of_an_older_one(route, models):  # noqa: F811
    """After a save was loaded. The game waits for the newer one, and ignores the reply to the older one"""
    async def test(real: RealRoute):
        await real.day(10)
        news_id = (await real.ask())[NEWS_ID]
        older = real.ask(news_id, 1)
        assert await real.still_waits(older)
        newer = real.ask(news_id, 2)
        reply = await asyncio.wait_for(older, 5)
        assert NUMBER not in reply and reply[ASK] is False and reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_WORLDSTORIES
        assert await real.still_waits(newer)
        end_all(real)
    route(test)


def test_other_requests_are_answered_meanwhile(route, models):  # noqa: F811
    """The open request holds up nothing, above all no conversation"""
    async def test(real: RealRoute):
        await real.day(10)
        request = real.ask((await real.ask())[NEWS_ID])
        assert await real.still_waits(request)
        reply = await asyncio.wait_for(real.send({comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_INIT}), 20)
        assert reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTTYPE_INITCOMPLETED
        assert not request.done()
        end_all(real)
    route(test)


def test_the_settings_are_loaded_again_while_a_request_is_open(route, models, default_mantella_route):  # noqa: F811
    async def test(real: RealRoute):
        name, news = await first_wish(real, models)
        request = real.ask(news[NEWS_ID])
        assert await real.still_waits(request)
        await asyncio.to_thread(default_mantella_route._setup_route)
        assert await real.still_waits(request) # Nothing has changed for the game
        await asyncio.to_thread(real.stories.delete_story, WORLD_ID, 1)
        assert MESSAGES not in await asyncio.wait_for(request, 5)
        end_all(real)
    route(test)


def test_mantella_was_closed_and_opened(route, models, default_mantella_route):  # noqa: F811
    """The game asks again after its next daily message. If nothing has changed, it waits"""
    async def test(real: RealRoute):
        name, news = await first_wish(real, models)
        game = default_mantella_route._mantella_route__game
        game._GameStateManager__world_stories = None
        game._GameStateManager__set_up_world_stories()
        assert await real.still_waits(real.ask(news[NEWS_ID]))
        end_all(real)
        assert (await real.ask())[NAMES] == [name]
        assert (await real.day(10))[ASK] is True
    route(test)


def test_a_problem_never_gives_an_error(route, models, monkeypatch, default_mantella_route):  # noqa: F811
    """And no news, so the game keeps the stories in its journal and the people who wait"""
    no_news = game_messages.write_news({}, None)

    async def test(real: RealRoute):
        assert await real.ask() == no_news # Before anything else was sent, so Mantella has not loaded its settings yet
        await real.day(10)
        for function in ("world_stories_news", "world_stories_news_request"):
            with monkeypatch.context() as broken:
                broken.setattr(GameStateManager, function, lambda *_: 1 / 0)
                assert await real.ask() == no_news
        assert no_news[ASK] is False and no_news[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_WORLDSTORIES and NUMBER not in no_news
        assert NUMBER in await real.ask()
    route(test)


def test_nothing_is_sent_while_world_stories_is_off(manager: GameStateManager, models):  # noqa: F811
    """No request stays open then, and none is sent to a language model"""
    reply = manager.world_stories_day({**day_message(), **CAN_COME})
    assert reply == game_messages.write_reply(game_messages.merge_replies([])) and reply[ASK] is False
    assert not models.asked_for
