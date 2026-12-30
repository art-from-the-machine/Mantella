"""The messages of the game: their form, the route, the game manager, and the background thread"""
import threading
import time
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from src.config.definitions.game_definitions import GameEnum
from src.game_manager import GameStateManager
from src.http.communication_constants import communication_constants as comm_consts
from src.model_profile_manager import ModelProfileManager
from src.world_stories import game_messages
from src.world_stories.daily_work import DailyWork
from src.world_stories.story import PersonRef
from src.world_stories.world_stories import GameReply, WorldStories
from tests.test_conversation_events_flow import HULDA, YSOLDA, FakeGame, FakeModel, manager, model  # noqa: F401 (fixtures)
from tests.world_stories.story_world import PLAYER, WORLD_ID, FakeJudge, FakeWriter, World, names_in

DAY, ANSWERS = comm_consts.KEY_REQUESTTYPE_WORLDSTORIES_DAY, comm_consts.KEY_REQUESTTYPE_WORLDSTORIES_ANSWERS


def day_message(day=10, hold=0x00016772, **values):
    """As MantellaListenerScript.SendWorldStoriesDay sends it"""
    return {comm_consts.KEY_REQUESTTYPE: DAY, comm_consts.KEY_STARTCONVERSATION_WORLDID: WORLD_ID, comm_consts.KEY_WORLDSTORIES_PLAYERNAME: PLAYER,
            comm_consts.KEY_WORLDSTORIES_DAY: day, comm_consts.KEY_WORLDSTORIES_HOLD: hold, **values}


def answers_message(reply, day=10, flags=1, **values):
    """As MantellaListenerScript.AnswerWorldStories sends it, with the texts of MantellaQuestChecks.AskAboutPeople"""
    names = reply.get(comm_consts.KEY_WORLDSTORIES_NAMES, [])
    return {comm_consts.KEY_REQUESTTYPE: ANSWERS, comm_consts.KEY_STARTCONVERSATION_WORLDID: WORLD_ID, comm_consts.KEY_WORLDSTORIES_DAY: day,
            comm_consts.KEY_WORLDSTORIES_NAMES: names, comm_consts.KEY_WORLDSTORIES_BASEIDS: reply.get(comm_consts.KEY_WORLDSTORIES_BASEIDS, []),
            comm_consts.KEY_WORLDSTORIES_REFIDS: reply.get(comm_consts.KEY_WORLDSTORIES_REFIDS, []),
            comm_consts.KEY_WORLDSTORIES_ANSWERS: [f"{flags}|{ref_id}|{name}" for name, ref_id in zip(names, reply.get(comm_consts.KEY_WORLDSTORIES_REFIDS, []))], **values}


# --- The form of the messages ---

@pytest.mark.parametrize("value,expected", [(0x00016772, "016772"), (0x04016E2A, "016E2A"), (91762.0, "016672"), (0, ""), (None, ""), ("x", ""), (True, ""), (-16754174, "005A02")])
def test_the_hold(value, expected):
    assert game_messages.read_hold_id({comm_consts.KEY_WORLDSTORIES_HOLD: value}) == expected


@pytest.mark.parametrize("value,expected", [(10, 10), (0, 0), (10.0, 10), (-1, None), ("10", None), (None, None), (True, None)])
def test_the_day(value, expected):
    assert game_messages.read_day({comm_consts.KEY_WORLDSTORIES_DAY: value}) == expected


def answer(text: str):
    return game_messages.read_answers({comm_consts.KEY_WORLDSTORIES_NAMES: ["Anna"], comm_consts.KEY_WORLDSTORIES_BASEIDS: ["00A001"], comm_consts.KEY_WORLDSTORIES_REFIDS: [""],
                                       comm_consts.KEY_WORLDSTORIES_ANSWERS: [text]}, 10)


@pytest.mark.parametrize("message,expected", [({}, False), ({comm_consts.KEY_WORLDSTORIES_NOCONVERSATION: False}, False), ({comm_consts.KEY_WORLDSTORIES_NOCONVERSATION: True}, True)])
def test_a_save_without_a_conversation(message, expected):
    """An older add-on doesn't send it"""
    assert game_messages.is_without_conversation(message) is expected


def test_an_answer_about_a_person():
    missing = answer("0||")[0]
    assert not missing.exists and missing.person == PersonRef("Anna", "00A001") and missing.game_ref_id == ""
    far_away = answer("3||Anna | the Red")[0]
    assert far_away.exists and far_away.is_dead and far_away.is_hidden is None and far_away.game_name == "Anna | the Red"
    near = answer("57|0AB123|Anna")[0]
    assert near.is_hidden and near.is_follower and not near.is_dead and near.game_ref_id == "0AB123"
    assert answer("17||Anna")[0].is_hidden is False


@pytest.mark.parametrize("text", ["", "x|1|Anna", "1", "1|2", None])
def test_answers_that_cannot_be_read_are_left_out(text):
    assert answer(text) == []


def test_lists_that_do_not_fit_together():
    message = {comm_consts.KEY_WORLDSTORIES_NAMES: ["Anna", "Bjorn"], comm_consts.KEY_WORLDSTORIES_BASEIDS: ["1"], comm_consts.KEY_WORLDSTORIES_REFIDS: ["1", "2"],
               comm_consts.KEY_WORLDSTORIES_ANSWERS: ["1||A", "1||B"]}
    assert game_messages.read_answers(message, 10) == [] and game_messages.read_answers({}, 10) == []


def test_the_reply():
    empty = game_messages.write_reply(GameReply())
    assert empty == {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_WORLDSTORIES, comm_consts.KEY_WORLDSTORIES_ASKQUESTS: False, comm_consts.KEY_WORLDSTORIES_ASKNEWS: False,
                     comm_consts.KEY_WORLDSTORIES_ASKPLACES: False}
    reply = game_messages.write_reply(GameReply([PersonRef("Anna", "00A001", "00B001"), PersonRef("Bjorn")], True))
    assert reply[comm_consts.KEY_WORLDSTORIES_NAMES] == ["Anna", "Bjorn"] and reply[comm_consts.KEY_WORLDSTORIES_BASEIDS] == ["00A001", ""]
    assert reply[comm_consts.KEY_WORLDSTORIES_REFIDS] == ["00B001", ""] and reply[comm_consts.KEY_WORLDSTORIES_ASKQUESTS] is True


# --- The game manager ---

def put_models_in_place(monkeypatch, get_model: Callable[[str, str], Any]) -> Iterator[None]:
    """A game manager writes in a thread of its own, which can go on after the test, such as with a day whose questions were never answered. By
    then, the real models would be back. So whatever is still planned is dropped, while the made-up ones are in place"""
    features: list[DailyWork] = []
    wake = DailyWork._DailyWork__wake

    def remember_and_wake(self):
        if self not in features:
            features.append(self)
        wake(self)
    monkeypatch.setattr(DailyWork, "_DailyWork__wake", remember_and_wake)
    monkeypatch.setattr(GameStateManager, "_GameStateManager__get_story_client", lambda self, key, label: get_model(key, label))
    yield
    for feature in features:
        with feature._DailyWork__changed:
            feature._DailyWork__jobs.clear()
            feature._DailyWork__to_settle.clear()
            feature._DailyWork__check = feature._DailyWork__after_conversation = None
        assert feature.wait_until_idle(20), f"{feature.NAME} still works after the test"


@pytest.fixture
def models(monkeypatch) -> Iterator[SimpleNamespace]:
    """The Writer and the Judge of a real game manager"""
    fakes = SimpleNamespace(writer=FakeWriter(), judge=FakeJudge(), asked_for=[])

    def get_model(key, label):
        fakes.asked_for.append(label)
        return fakes.writer if key == "world_stories_writer" else fakes.judge
    for _ in put_models_in_place(monkeypatch, get_model):
        yield fakes


def turn_on(config, **values) -> None:
    for name, value in {"enabled": True, "at_once": 1, "additional": 0, "days_shortest": 1, "days_longest": 1, **values}.items():
        config.definitions.get_config_value_definition(f"world_stories_{name}").value = value
    config.sync_world_stories_settings_from_definitions()


def play_day(send, day: int) -> None:
    """The daily message, and answers until nothing more is asked"""
    reply = send(day_message(day))
    for _ in range(10):
        assert reply[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_WORLDSTORIES
        if comm_consts.KEY_WORLDSTORIES_NAMES not in reply:
            return
        reply = send(answers_message(reply, day))
    raise AssertionError("The questions never end")


def manager_send(manager: GameStateManager):
    return lambda message: manager.world_stories_day(message) if message[comm_consts.KEY_REQUESTTYPE] == DAY else manager.world_stories_answers(message)


def test_a_story_with_the_real_characters(manager: GameStateManager, default_config, models):
    turn_on(default_config)
    play_day(manager_send(manager), 10)
    stories = manager.world_stories
    assert stories.wait_until_idle(20)
    play_day(manager_send(manager), 11)
    assert stories.wait_until_idle(20)
    with stories.store(WORLD_ID).reading() as record:
        story = record.stories[0]
        assert [step.day for step in story.steps] == [10, 11] and story.hold == "whiterun_hold"
        assert record.player_name == PLAYER
        assert all(entry.state == "written" and entry.folder for step in story.steps for entry in step.memories)
    assert models.asked_for.count("World Stories Writer") == models.asked_for.count("World Stories Judge") == 2


def test_nothing_is_asked_while_the_feature_is_off(manager: GameStateManager, models):
    assert manager.world_stories_day(day_message()) == game_messages.write_reply(GameReply())
    assert manager.world_stories_answers(answers_message({})) == game_messages.write_reply(GameReply())
    assert not models.asked_for


END = {comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_ENDCONVERSATION}


def test_a_story_begins_during_a_conversation_without_the_people_in_it(manager: GameStateManager, default_config, models):
    turn_on(default_config, want="Hulda")
    game = FakeGame(manager)
    game.start(HULDA)
    stories = manager.world_stories
    play_day(manager_send(manager), 10)
    assert stories.wait_until_idle(20)
    with stories.store(WORLD_ID).reading() as record:
        assert len(record.stories) == 1
        assert "Hulda" not in {person.name for person in record.stories[0].people()}
        assert all(entry.state == "written" for entry in record.stories[0].steps[0].memories)
    assert "Hulda" not in [name for name in names_in(models.writer.prompts[0], "## Other People that might get involved")]
    game.send(END)
    assert stories.wait_until_idle(20) and len(models.writer.prompts) == 1 # Nothing had to wait


def test_the_story_of_somebody_in_the_conversation_waits_for_its_end(manager: GameStateManager, default_config, models):
    turn_on(default_config, want="Hulda")
    stories = manager.world_stories
    play_day(manager_send(manager), 10)
    assert stories.wait_until_idle(20)
    game = FakeGame(manager)
    game.start(HULDA)
    play_day(manager_send(manager), 11)
    assert stories.wait_until_idle(20) and len(models.writer.prompts) == 1
    with stories.store(WORLD_ID).reading() as record:
        assert record.stories[0].main.name == "Hulda" and len(record.stories[0].steps) == 1
    game.send(END)
    assert stories.wait_until_idle(20) and len(models.writer.prompts) == 2
    with stories.store(WORLD_ID).reading() as record:
        assert [step.day for step in record.stories[0].steps] == [10, 11]
        assert all(entry.state == "written" for step in record.stories[0].steps for entry in step.memories)


def test_somebody_who_joins_is_known_before_their_memories_are_read(manager: GameStateManager, default_config, models, monkeypatch):
    turn_on(default_config)
    game = FakeGame(manager)
    game.start(HULDA)
    order = []
    joined, load = manager.world_stories.joined_conversation, manager.load_character
    monkeypatch.setattr(manager.world_stories, "joined_conversation", lambda people: (order.append([person.name for person in people]), joined(people)))
    monkeypatch.setattr(manager, "load_character", lambda *args: (order.append("load"), load(*args))[1])
    manager._GameStateManager__update_context({comm_consts.KEY_ACTORS: [HULDA.actor(), YSOLDA.actor()]})
    assert order[0] == ["Hulda", "Ysolda"] and "load" in order[1:]
    assert manager.world_stories.context.conversation.has(PersonRef("Ysolda"))
    game.send(END)
    assert not manager.world_stories.context.conversation.is_running


def test_quests_are_not_checked_during_a_conversation(manager: GameStateManager, default_config, models, monkeypatch):
    """Otherwise the change would be known already when the player's next line brings it, and the NPCs would not be told"""
    turn_on(default_config)
    FakeGame(manager).start(HULDA)
    reports = []
    monkeypatch.setattr(manager._GameStateManager__quest_tags, "apply_report", lambda *args: reports.append(args))
    reply = manager.world_stories_day(day_message())
    assert reply[comm_consts.KEY_WORLDSTORIES_ASKQUESTS] is False and reply[comm_consts.KEY_WORLDSTORIES_NAMES]
    # The answer to a question from before the conversation
    manager.world_stories_answers(answers_message(reply, **{comm_consts.KEY_QUESTCHECKS_VERSION: "abc", comm_consts.KEY_QUESTCHECKS_RESULTS: [1.0]}))
    assert not reports


def test_a_save_from_before_the_conversation_is_loaded(manager: GameStateManager, default_config, models, monkeypatch):
    """Quests are checked again, and the conversation is still saved when the next one starts"""
    turn_on(default_config)
    game = FakeGame(manager)
    game.start(HULDA)
    talk = manager._GameStateManager__talk
    ends, reports = [], []
    end = talk.end
    monkeypatch.setattr(talk, "end", lambda *args, **kwargs: (ends.append(talk), end(*args, **kwargs))[1])
    tracker = manager._GameStateManager__quest_tags
    apply_report = tracker.apply_report
    monkeypatch.setattr(tracker, "apply_report", lambda *args: (reports.append(args[-1]), apply_report(*args))[1])
    report = {comm_consts.KEY_QUESTCHECKS_VERSION: "abc", comm_consts.KEY_QUESTCHECKS_RESULTS: [1.0]}
    reply = manager.world_stories_day(day_message(**{comm_consts.KEY_WORLDSTORIES_NOCONVERSATION: True}))
    assert reply[comm_consts.KEY_WORLDSTORIES_ASKQUESTS] is True
    manager.world_stories_answers(answers_message(reply, **report))
    assert reports == [tracker.MOMENT_WORLD_STORIES] and not ends
    game.start(YSOLDA)
    assert ends == [talk] and manager.world_stories.context.conversation.has(PersonRef("Ysolda"))
    reports.clear()
    manager.world_stories_answers(answers_message({}, **report))
    assert not reports # The new conversation is running


def test_the_people_in_a_conversation():
    def actor(name, base_id=0x0100A001, ref_id=0x0100B001, is_player=False):
        return {comm_consts.KEY_ACTOR_NAME: name, comm_consts.KEY_ACTOR_BASEID: base_id, comm_consts.KEY_ACTOR_REFID: ref_id, comm_consts.KEY_ACTOR_ISPLAYER: is_player}
    message = {comm_consts.KEY_ACTORS: [actor("Dova", 7, 0x14, True), actor("Anna"), actor("Bjorn", -0x1FFF57FE, -0x1FF123FF), actor("", 0, 0), actor("Copy", 0x0100A003, 0)]}
    people = game_messages.read_people(message)
    assert [person.name for person in people] == ["Anna", "Bjorn", "Copy"]
    assert people[0] == PersonRef("Anna", "00A001", "00B001") and people[2] == PersonRef("Copy", "00A003", "")
    assert people[1].base_id == "00A802" # Light plugins and high load orders arrive as negative numbers
    assert game_messages.read_people({}) == [] and game_messages.read_people({comm_consts.KEY_ACTORS: None}) == []


def test_a_conversation_starts_while_a_step_is_written(manager: GameStateManager, default_config, models):
    turn_on(default_config)
    is_writing, go_on = threading.Event(), threading.Event()

    def wait():
        is_writing.set()
        go_on.wait(20)
    models.writer.while_asking = wait
    play_day(manager_send(manager), 10)
    assert is_writing.wait(10)
    started_at = time.time()
    game = FakeGame(manager)
    game.start(HULDA)
    assert game.is_running and time.time() - started_at < 5
    go_on.set()
    end = time.time() + 10
    while not models.judge.prompts and time.time() < end:
        time.sleep(0.02)
    game.send({comm_consts.KEY_REQUESTTYPE: comm_consts.KEY_REQUESTTYPE_ENDCONVERSATION})
    assert manager.world_stories.wait_until_idle(20)
    with manager.world_stories.store(WORLD_ID).reading() as record:
        assert len(record.stories) == 1
        assert all(entry.state == "written" for entry in record.stories[0].steps[0].memories)


def test_fallout_4_has_no_stories(manager: GameStateManager, default_config, monkeypatch):
    default_config.game = GameEnum.FALLOUT4
    manager._GameStateManager__set_up_world_stories()
    assert manager.world_stories is None
    assert manager.world_stories_day(day_message()) == game_messages.write_reply(GameReply())


def test_the_quest_checks_reach_the_record(manager: GameStateManager, default_config, models, monkeypatch):
    turn_on(default_config)
    reports = []
    tracker = manager._GameStateManager__quest_tags
    monkeypatch.setattr(tracker, "apply_report", lambda game, world_id, report, moment: reports.append((world_id, report[comm_consts.KEY_QUESTCHECKS_VERSION], moment)))
    reply = manager.world_stories_day(day_message())
    assert reply[comm_consts.KEY_WORLDSTORIES_ASKQUESTS] is True
    manager.world_stories_answers(answers_message(reply, **{comm_consts.KEY_QUESTCHECKS_VERSION: "abc", comm_consts.KEY_QUESTCHECKS_RESULTS: [1.0]}))
    assert reports == [(WORLD_ID, "abc", tracker.MOMENT_WORLD_STORIES)]


# --- The two models ---

def test_the_models_that_come_with_mantella(default_config):
    for key in ("world_stories_writer", "world_stories_judge"):
        assert getattr(default_config, f"{key}_llm") == "openrouter/free" and getattr(default_config, f"{key}_llm_api") == "OpenRouter"
        assert getattr(default_config, f"{key}_llm_params") == {"max_tokens": 32000}


def test_each_model_has_its_own_settings(manager: GameStateManager, default_config, monkeypatch):
    made = []
    monkeypatch.setattr(GameStateManager, "_GameStateManager__create_memory_task_client", staticmethod(lambda label, api, llm, params, *args, **kwargs: made.append((label, llm, kwargs))))
    default_config.definitions.get_config_value_definition("world_stories_writer_model").value = "writer/model"
    default_config.definitions.get_config_value_definition("world_stories_judge_model").value = "judge/model"
    default_config.sync_world_stories_settings_from_definitions()
    context = manager.world_stories.context
    context.writer_client()
    context.judge_client()
    assert [(label, llm) for label, llm, _ in made] == [("World Stories Writer", "writer/model"), ("World Stories Judge", "judge/model")]
    assert all(kwargs["response_timeout"] >= 300 for _, _, kwargs in made)


@pytest.mark.parametrize("enabled,weights,expected", [([True], [1.0], {1}), ([False, True], [1.0, 1.0], {2}), ([True, True], [1.0, 1.0], {1, 2}), ([True, True], [1.0, 0.0], {1}),
                                                      ([False, False], [1.0, 1.0], {1})])
def test_the_enabled_profiles_of_the_model_are_used(manager: GameStateManager, default_config, monkeypatch, tmp_path, enabled, weights, expected):
    """As in conversations. If none is enabled, Profile 1"""
    storage = str(tmp_path / "model_profiles.json")
    ModelProfileManager(storage).save_profile_slots("OpenRouter", "some/model", [{"max_tokens": slot} for slot in range(1, len(enabled) + 1)], enabled, weights)
    monkeypatch.setattr("src.model_profile_manager.ModelProfileManager", lambda: ModelProfileManager(storage))
    monkeypatch.setattr("src.llm.client_base.ClientBase", lambda api, llm, params, *args, **kwargs: params)
    for key in ("writer", "judge"):
        default_config.definitions.get_config_value_definition(f"world_stories_{key}_llm_api").value = "OpenRouter"
        default_config.definitions.get_config_value_definition(f"world_stories_{key}_model").value = "some/model"
    default_config.sync_world_stories_settings_from_definitions()
    context = manager.world_stories.context
    for get_client in (context.writer_client, context.judge_client):
        assert {get_client()["max_tokens"] for _ in range(40)} == expected
    default_config.apply_profile_world_stories_writer = False
    assert context.writer_client()["max_tokens"] == 32000


# --- The route ---

@pytest.fixture
def client(server, default_mantella_route, default_config, models) -> TestClient:
    turn_on(default_config)
    server._setup_routes([default_mantella_route])
    return TestClient(server.app)


def test_the_route_answers_the_daily_message(client: TestClient, default_mantella_route, models):
    def send(message):
        response = client.post("/mantella", json=message)
        assert response.status_code == 200
        return response.json()
    play_day(send, 10)
    stories = default_mantella_route._mantella_route__game.world_stories
    assert stories.wait_until_idle(20)
    with stories.store(WORLD_ID).reading() as record:
        assert len(record.stories) == 1


@pytest.mark.parametrize("message", [
    {comm_consts.KEY_REQUESTTYPE: DAY}, {comm_consts.KEY_REQUESTTYPE: ANSWERS}, day_message(day="?", hold=[]), day_message(day=None),
    {**answers_message({}), comm_consts.KEY_WORLDSTORIES_NAMES: 5}, {**day_message(), comm_consts.KEY_STARTCONVERSATION_WORLDID: None}])
def test_a_faulty_message_never_gives_an_error(client: TestClient, message):
    """The game would end a running conversation"""
    response = client.post("/mantella", json=message)
    assert response.status_code == 200
    assert response.json()[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_WORLDSTORIES
    assert comm_consts.KEY_WORLDSTORIES_NAMES not in response.json()


def test_an_error_inside_never_gives_an_error(client: TestClient, monkeypatch):
    monkeypatch.setattr(GameStateManager, "world_stories_day", lambda *_: 1 / 0)
    assert client.post("/mantella", json=day_message()).json()[comm_consts.KEY_REPLYTYPE] == comm_consts.KEY_REPLYTYPE_WORLDSTORIES


def test_a_new_game_manager_goes_on_with_the_same_stories(client: TestClient, default_mantella_route):
    """Otherwise, two of them would write into the same file"""
    client.post("/mantella", json=day_message())
    before = default_mantella_route._mantella_route__game
    default_mantella_route._setup_route()
    after = default_mantella_route._mantella_route__game
    assert after is not before and after.world_stories is before.world_stories


# --- The background thread ---

@pytest.fixture
def threaded(world: World) -> World:
    world.stories = WorldStories(world.make_context())
    return world


def test_days_that_arrive_during_a_check_lead_to_one_more(threaded: World):
    world = threaded
    world.config.world_stories_additional = 0
    is_writing, go_on = threading.Event(), threading.Event()

    def wait():
        is_writing.set()
        go_on.wait(10)
    world.writer.while_asking = wait
    world.answer_questions(world.send_day(10))
    assert is_writing.wait(5)
    for day in (11, 12, 13):
        world.answer_questions(world.send_day(day))
    world.writer.while_asking = None
    go_on.set()
    assert world.stories.wait_until_idle()
    assert len(world.writer.prompts) <= 2
    assert world.story.steps[0].day == 13 # The day on which the answer arrived


def test_a_check_waits_for_the_game_without_a_new_message(threaded: World):
    world = threaded
    world.stories.replace_context(world.make_context())
    world.send_day(10)
    assert not world.stories.wait_until_idle(0.2) or not world.all
    world.time += 61
    world.stories.conversation_starts(WORLD_ID, 10)
    world.stories.conversation_ended()
    end = time.time() + 5
    while not world.all and time.time() < end:
        time.sleep(0.02)
    assert len(world.all) == 1


def test_many_things_at_once(threaded: World):
    """Days, conversations, buttons and changes from several threads: nobody waits forever, and the memories fit the story in the end"""
    world = threaded
    world.config.world_stories_most_steps = 60
    world.answer_questions(world.send_day(10))
    assert world.stories.wait_until_idle()
    errors: list[Exception] = []

    def run(work):
        try:
            for number in range(15):
                work(number)
        except Exception as e:
            errors.append(e)

    def days(number):
        world.answer_questions(world.send_day(11 + number))
        time.sleep(0.01)

    def talks(_):
        world.stories.conversation_starts(WORLD_ID, None, [world.person("Anna Longhair")])
        world.stories.joined_conversation([world.person("Bjorn Oakhand")])
        time.sleep(0.01)
        world.stories.conversation_ended()

    def changes(number):
        world.editor.stories(WORLD_ID)
        world.stories.change(WORLD_ID, 1, lambda _, story: setattr(story, "title", f"Title {number}"))
        time.sleep(0.01)
    threads = [threading.Thread(target=run, args=(work,)) for work in (days, talks, changes)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
        assert not thread.is_alive()
    assert not errors
    assert world.stories.wait_until_idle()
    for story in world.all:
        for person in story.people():
            expected = [number for number, step in enumerate(story.steps, start=1) if step.entry_of(person)]
            assert world.steps_in_memory(person.name, story.number) == expected
