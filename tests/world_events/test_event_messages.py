"""World Events in the running Mantella: the messages of the game, the game manager, the two models, and the settings"""
import threading
import time
from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.config.definitions.game_definitions import GameEnum
from src.config.definitions.world_definitions import WorldDefinitions, WorldEventsDefinitions
from src.config.definitions.world_event_prompts import EVENT_CREATION_PROMPT, EVENT_JUDGE_PROMPT
from src.game_manager import GameStateManager
from src.http.communication_constants import communication_constants as comm_consts
from src.llm import player2
from src.world_events.event_context import EventSettings
from src.world_events.world_events import WorldEvents
from src.world_stories import game_messages
from src.world_stories.daily_work import GameReply
from src.world_stories.story import PersonRef
from tests.test_conversation_events_flow import HULDA, YSOLDA, FakeGame, manager, model  # noqa: F401 (fixtures)
from tests.world_events.event_world import WORLD_ID, FakeEventJudge, FakeEventWriter, names_of
from tests.world_stories.story_world import PLAYER, FakeJudge, FakeWriter
from tests.world_stories.test_story_messages import END, answers_message, day_message, manager_send, play_day, put_models_in_place
from tests.world_stories.test_story_messages import turn_on as turn_on_stories

FEATURES = ["world_stories", "world_events"]


@pytest.fixture
def models(monkeypatch) -> Iterator[SimpleNamespace]:
    """The two models of World Stories and the two of World Events"""
    fakes = SimpleNamespace(world_stories_writer=FakeWriter(), world_stories_judge=FakeJudge(), world_events_writer=FakeEventWriter(), world_events_judge=FakeEventJudge(), asked_for=[])

    def get_model(key, label):
        fakes.asked_for.append(label)
        return getattr(fakes, key)
    for _ in put_models_in_place(monkeypatch, get_model):
        yield fakes


def turn_on_events(config, **values) -> None:
    for name, value in {"enabled": True, "at_once": 1, "additional": 0, "days_shortest": 1, "days_longest": 1, **values}.items():
        config.definitions.get_config_value_definition(f"world_events_{name}").value = value
    config.sync_world_events_settings_from_definitions()


def idle(manager: GameStateManager) -> bool:  # noqa: F811
    return manager.world_stories.wait_until_idle(20) and manager.world_events.wait_until_idle(20)


def events_of(manager: GameStateManager) -> list:  # noqa: F811
    with manager.world_events.store(WORLD_ID).reading() as record:
        return list(record.events)


def stories_of(manager: GameStateManager) -> list:  # noqa: F811
    with manager.world_stories.store(WORLD_ID).reading() as record:
        return list(record.stories)


# --- The game manager ---

def test_an_event_with_the_real_characters(manager: GameStateManager, default_config, models):  # noqa: F811
    turn_on_events(default_config)
    for day in (10, 11):
        play_day(manager_send(manager), day)
        assert idle(manager)
    events = events_of(manager)
    assert [event.day for event in events] == [10, 11] and all(event.hold == "whiterun_hold" for event in events)
    assert all(entry.state == "written" and entry.folder for event in events for entry in event.memories)
    assert models.asked_for == ["World Events Writer", "World Events Judge"] * 2 and not manager.world_stories.has_file(WORLD_ID)


def test_nothing_is_asked_while_both_are_off(manager: GameStateManager, models):  # noqa: F811
    assert manager.world_stories_day(day_message()) == game_messages.write_reply(GameReply())
    assert manager.world_stories_answers(answers_message({})) == game_messages.write_reply(GameReply())
    assert not models.asked_for


def test_one_reply_holds_the_questions_of_both(manager: GameStateManager, default_config, models):  # noqa: F811
    turn_on_stories(default_config, want="Hulda")
    turn_on_events(default_config, want="Ysolda, Hulda")
    reply = manager.world_stories_day(day_message())
    names = reply[comm_consts.KEY_WORLDSTORIES_NAMES]
    assert {"Hulda", "Ysolda"} == set(names) and len(names) == 2 and reply[comm_consts.KEY_WORLDSTORIES_ASKQUESTS] is True
    assert len(reply[comm_consts.KEY_WORLDSTORIES_BASEIDS]) == len(reply[comm_consts.KEY_WORLDSTORIES_REFIDS]) == 2
    for _ in range(10):
        if comm_consts.KEY_WORLDSTORIES_NAMES not in reply:
            break
        reply = manager.world_stories_answers(answers_message(reply))
    assert idle(manager) and len(stories_of(manager)) == len(events_of(manager)) == 1
    assert manager.world_stories.turn is manager.world_events.turn


@pytest.mark.parametrize("broken,other", [FEATURES, FEATURES[::-1]])
@pytest.mark.parametrize("method", ["on_day", "on_answers", "conversation_starts", "joined_conversation", "conversation_ended"])
def test_a_problem_in_one_never_stops_the_other(manager: GameStateManager, default_config, models, monkeypatch, broken, other, method):  # noqa: F811
    turn_on_stories(default_config)
    turn_on_events(default_config)
    monkeypatch.setattr(getattr(manager, broken), method, lambda *_: 1 / 0)
    called: list[int] = []
    works = getattr(getattr(manager, other), method)
    monkeypatch.setattr(getattr(manager, other), method, lambda *args: (called.append(1), works(*args))[1])
    game = FakeGame(manager)
    play_day(manager_send(manager), 10)
    game.start(HULDA)
    manager._GameStateManager__update_context({comm_consts.KEY_ACTORS: [HULDA.actor(), YSOLDA.actor()]})
    game.send(END)
    assert called and getattr(manager, other).wait_until_idle(20)
    assert len(stories_of(manager) if other == "world_stories" else events_of(manager)) == 1


def test_an_event_during_a_conversation_without_the_people_in_it(manager: GameStateManager, default_config, models):  # noqa: F811
    turn_on_events(default_config, want="Hulda")
    game = FakeGame(manager)
    game.start(HULDA)
    play_day(manager_send(manager), 10)
    assert idle(manager)
    [event] = events_of(manager)
    assert "Hulda" not in names_of(event) and all(entry.state == "written" for entry in event.memories)
    game.send(END)
    assert idle(manager) and len(models.world_events_writer.prompts) == 1 # Nothing had to wait


def test_an_event_from_an_older_save_waits_for_the_end_of_the_conversation(manager: GameStateManager, default_config, models):  # noqa: F811
    turn_on_events(default_config, want="Hulda", days_shortest=9, days_longest=9)
    send = manager_send(manager)
    play_day(send, 12)
    assert idle(manager)
    play_day(send, 10)
    assert idle(manager) and events_of(manager)[0].is_waiting
    game = FakeGame(manager)
    game.start(HULDA)
    play_day(send, 12)
    assert idle(manager) and events_of(manager)[0].is_waiting
    game.send(END)
    assert idle(manager)
    [event] = events_of(manager)
    assert not event.is_waiting and event.main.name == "Hulda" and len(models.world_events_writer.prompts) == 1


def test_somebody_who_joins_is_known_to_both(manager: GameStateManager, default_config, models):  # noqa: F811
    game = FakeGame(manager)
    game.start(HULDA)
    manager._GameStateManager__update_context({comm_consts.KEY_ACTORS: [HULDA.actor(), YSOLDA.actor()]})
    features = (manager.world_stories, manager.world_events)
    assert all(feature.context.conversation.has(PersonRef(name)) for feature in features for name in ("Hulda", "Ysolda"))
    game.send(END)
    assert not any(feature.context.conversation.is_running for feature in features)


def test_a_conversation_starts_while_an_event_is_written(manager: GameStateManager, default_config, models):  # noqa: F811
    turn_on_events(default_config)
    is_writing, go_on = threading.Event(), threading.Event()

    def wait():
        is_writing.set()
        go_on.wait(20)
    models.world_events_writer.while_asking = wait
    play_day(manager_send(manager), 10)
    assert is_writing.wait(10)
    started_at = time.time()
    game = FakeGame(manager)
    game.start(HULDA)
    assert game.is_running and time.time() - started_at < 5
    go_on.set()
    game.send(END)
    assert idle(manager)
    [event] = events_of(manager)
    assert all(entry.state == "written" for entry in event.memories)


def test_the_quest_checks_are_read_once(manager: GameStateManager, default_config, models, monkeypatch):  # noqa: F811
    turn_on_stories(default_config)
    turn_on_events(default_config)
    reports = []
    tracker = manager._GameStateManager__quest_tags
    monkeypatch.setattr(tracker, "apply_report", lambda *args: reports.append(args[-1]))
    reply = manager.world_stories_day(day_message())
    manager.world_stories_answers(answers_message(reply, **{comm_consts.KEY_QUESTCHECKS_VERSION: "abc", comm_consts.KEY_QUESTCHECKS_RESULTS: [1.0]}))
    assert reports == [tracker.MOMENT_WORLD_STORIES]


def test_fallout_4_has_no_events(manager: GameStateManager, default_config):  # noqa: F811
    default_config.game = GameEnum.FALLOUT4
    manager._GameStateManager__set_up_world_stories()
    assert manager.world_events is None and manager.world_stories is None
    assert manager.world_stories_day(day_message()) == game_messages.write_reply(GameReply())
    assert manager.world_stories_answers(answers_message({})) == game_messages.write_reply(GameReply())


def test_world_events_that_cannot_be_started_do_not_stop_mantella(manager: GameStateManager, default_config, models, monkeypatch):  # noqa: F811
    monkeypatch.setattr(WorldEvents, "__init__", lambda *_, **__: 1 / 0)
    manager._GameStateManager__world_events = None
    manager._GameStateManager__set_up_world_stories()
    assert manager.world_events is None and manager.world_stories is not None
    turn_on_stories(default_config)
    play_day(manager_send(manager), 10)
    assert manager.world_stories.wait_until_idle(20) and len(stories_of(manager)) == 1


# --- The two models ---

def test_each_model_has_its_own_settings(manager: GameStateManager, default_config, monkeypatch):  # noqa: F811
    made = []
    monkeypatch.setattr(GameStateManager, "_GameStateManager__create_memory_task_client",
                        staticmethod(lambda label, api, llm, params, *args, **kwargs: made.append((label, llm, params["max_tokens"], args[-1], kwargs["response_timeout"]))))
    for key in ("world_stories_writer", "world_stories_judge", "world_events_writer", "world_events_judge"):
        default_config.definitions.get_config_value_definition(f"{key}_model").value = f"{key}/model"
    default_config.sync_world_stories_settings_from_definitions()
    default_config.sync_world_events_settings_from_definitions()
    for feature in (manager.world_stories, manager.world_events):
        feature.context.writer_client()
        feature.context.judge_client()
    assert [entry[:4] for entry in made] == [
        ("World Stories Writer", "world_stories_writer/model", 32000, player2.WORLD_STORIES), ("World Stories Judge", "world_stories_judge/model", 32000, player2.WORLD_STORIES),
        ("World Events Writer", "world_events_writer/model", 35000, player2.WORLD_EVENTS), ("World Events Judge", "world_events_judge/model", 35000, player2.WORLD_EVENTS)]
    assert all(entry[4] >= 300 for entry in made)


# --- The settings ---

def test_the_settings_that_come_with_mantella(default_config):
    settings = EventSettings.from_config(default_config)
    assert settings == EventSettings(is_enabled=False, events_at_once=3, additional_in_new_hold=2, most_new_per_day=None, people_suggested=7, shortest=1, longest=2, pause_minutes=0,
                                     want=[], leave_out=[])
    assert default_config.world_events_creation_prompt == EVENT_CREATION_PROMPT and default_config.world_events_judge_prompt == EVENT_JUDGE_PROMPT
    for key in (WorldEventsDefinitions.WRITER_KEY, WorldEventsDefinitions.JUDGE_KEY):
        assert getattr(default_config, f"{key}_llm") == "openrouter/free" and getattr(default_config, f"{key}_llm_api") == "OpenRouter" and getattr(default_config, f"{key}_llm_params") == {"max_tokens": 35000}


def test_every_setting_of_the_page_reaches_world_events(default_config):
    turn_on_events(default_config, at_once=5, additional=4, new_per_day=6, people=8, days_shortest=2, days_longest=9, pause_minutes=15, want="Hulda, Ysolda", leave_out="Nazeem;Belethor")
    settings = EventSettings.from_config(default_config)
    assert settings == EventSettings(True, 5, 4, 6, 8, 2, 9, 15, ["Hulda", "Ysolda"], ["Nazeem", "Belethor"])


def test_world_events_has_its_own_of_every_setting(default_config):
    """The same ones as World Stories, except for those about steps, and about waiting for the player"""
    story_settings, event_settings = ([definitions.get_enabled_config_value(), *definitions.get_settings_part().settings] for definitions in (WorldDefinitions, WorldEventsDefinitions))
    stories, events = {value.identifier for value in story_settings}, {value.identifier for value in event_settings}
    assert not stories & events
    only_stories = ("world_stories_most_steps", "world_stories_people_step", "world_stories_days_waits")
    renamed = {name.replace("world_stories_", "world_events_").replace("people_new", "people") for name in stories if name not in only_stories}
    assert events == renamed
    names = [value.name for value in story_settings + event_settings]
    assert len(names) == len(set(names)) # Nobody mixes them up in the search or in the log
    before = EventSettings.from_config(default_config)
    turn_on_stories(default_config, at_once=9, want="Hulda", leave_out="Nazeem", pause_minutes=7)
    assert EventSettings.from_config(default_config) == before


@pytest.mark.parametrize("values,expected", [({"days_shortest": 5, "days_longest": 2}, (5, 5)), ({"days_shortest": 0, "days_longest": 0}, (0, 0)), ({"days_shortest": -3, "days_longest": -1}, (0, 0))])
def test_the_limits_of_the_time_between_events(default_config, values, expected):
    for name, value in values.items():
        setattr(default_config, f"world_events_{name}", value)
    settings = EventSettings.from_config(default_config)
    assert (settings.shortest, settings.longest) == expected


# --- The route ---

@pytest.fixture
def client(server, default_mantella_route, default_config, models) -> TestClient:
    turn_on_events(default_config)
    server._setup_routes([default_mantella_route])
    return TestClient(server.app)


def test_the_route_answers_the_daily_message(client: TestClient, default_mantella_route):
    def send(message):
        response = client.post("/mantella", json=message)
        assert response.status_code == 200
        return response.json()
    play_day(send, 10)
    manager = default_mantella_route._mantella_route__game  # noqa: F811
    assert idle(manager) and len(events_of(manager)) == 1
    with manager.world_events.store(WORLD_ID).reading() as record:
        assert record.player_name == PLAYER


def test_a_new_game_manager_goes_on_with_the_same_events(client: TestClient, default_mantella_route):
    """Otherwise, two of them would write into the same file. Both features still take turns"""
    client.post("/mantella", json=day_message())
    before = default_mantella_route._mantella_route__game
    default_mantella_route._setup_route()
    after = default_mantella_route._mantella_route__game
    assert after is not before and after.world_events is before.world_events and after.world_stories is before.world_stories
    assert after.world_events.turn is after.world_stories.turn


def test_settings_that_are_loaded_again_during_a_conversation(manager: GameStateManager, models):  # noqa: F811
    game = FakeGame(manager)
    game.start(HULDA)
    context = manager.world_events.context
    manager._GameStateManager__set_up_world_stories()
    assert manager.world_events.context is not context and manager.world_events.context.conversation.has(PersonRef("Hulda"))
