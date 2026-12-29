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
from src.world_stories.game_news import GameNews, OpenRequests, wants_to_talk_message
from src.world_stories.story import PersonRef
from tests.test_conversation_events_flow import HULDA, MIKAEL, NPC_LINE, YSOLDA, FakeGame, FakeModel, manager, model  # noqa: F401 (fixtures)
from tests.test_conversation_events_flow import PLAYER as PLAYER_PERSON
from tests.world_stories.story_world import PLAYER, WORLD_ID, FakeJudge, FakeWriter, World
from tests.world_stories.test_story_messages import DAY, END, answers_message, day_message, models, turn_on  # noqa: F401 (fixtures)

ANNA, BJORN, CARLA, FREYA, GUNNAR = "Anna Longhair", "Bjorn Oakhand", "Carla Swift", "Freya Stone", "Gunnar Ash"
NEWS = comm_consts.KEY_REQUESTTYPE_WORLDSTORIES_NEWS
MESSAGES, NAMES, NEWS_ID, NUMBER, ASK = (comm_consts.KEY_WORLDSTORIES_MESSAGES, comm_consts.KEY_WORLDSTORIES_NAMES, comm_consts.KEY_WORLDSTORIES_NEWSID,
                                         comm_consts.KEY_WORLDSTORIES_NEWSNUMBER, comm_consts.KEY_WORLDSTORIES_ASKNEWS)
CAN_COME = {comm_consts.KEY_WORLDSTORIES_CANCOME: True}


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
    assert not game_messages.can_people_come({}) and not game_messages.can_people_come({comm_consts.KEY_WORLDSTORIES_CANCOME: 1})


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
    assert news_of(hulda_wants) == GameNews()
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
    assert news_of(hulda_wants) == GameNews()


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
    assert talk.remembered_by == {"Hulda"}
    assert [person.name for person in news_of(hulda_wants).can_come] == ["Hulda"] # The conversation is still running
    end(game)
    assert news_of(hulda_wants) == GameNews()


def test_a_save_without_the_conversation_is_loaded(hulda_wants: GameStateManager, model: FakeModel):  # noqa: F811
    game = FakeGame(hulda_wants)
    game.start(HULDA)
    for text in ("What is it?", "Tell me more.", "I will help you."):
        game.say(text)
    play_day(hulda_wants, 10, **{comm_consts.KEY_WORLDSTORIES_NOCONVERSATION: True})
    game.start(YSOLDA) # Saves the memories of the one before
    end(game)
    assert [person.name for person in news_of(hulda_wants).can_come] == ["Hulda"]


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
        assert news[comm_consts.KEY_WORLDSTORIES_REFIDS][0] or news[comm_consts.KEY_WORLDSTORIES_BASEIDS][0] # Some have only one of them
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
        assert MESSAGES not in await hears(change_setting, "conversation_summary_enabled", False)
        assert (await hears(change_setting, "conversation_summary_enabled", True))[NAMES] == [name]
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
        await real.day(9, **{comm_consts.KEY_WORLDSTORIES_NOCONVERSATION: True}) # An older save, in which they have not talked yet
        await real.day(10)
        news = await asyncio.wait_for(request, 5)
        assert news[NAMES] == [name]
        assert MESSAGES not in await hears(real.stories.delete_story, WORLD_ID, 1)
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
    async def test(real: RealRoute):
        assert (await real.ask())[ASK] is False # Before anything else was sent, so Mantella has not loaded its settings yet
        await real.day(10)
        monkeypatch.setattr(GameStateManager, "world_stories_news", lambda *_: 1 / 0)
        reply = await real.ask()
        assert reply[ASK] is False and reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_WORLDSTORIES
    route(test)


def test_nothing_is_sent_while_world_stories_is_off(manager: GameStateManager, models):  # noqa: F811
    """No request stays open then, and none is sent to a language model"""
    reply = manager.world_stories_day({**day_message(), **CAN_COME})
    assert reply == game_messages.write_reply(game_messages.merge_replies([])) and reply[ASK] is False
    assert not models.asked_for
