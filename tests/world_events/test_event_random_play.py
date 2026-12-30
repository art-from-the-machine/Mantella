"""Random play with World Stories and World Events at the same time: days, older saves, conversations, the buttons of both, and failures in any
order, also while a request is on its way. After every action, the stories, the events and the memory files have to fit together. The same
number always gives the same game, so a failure can be repeated"""
import pytest

from src.world_events import world_events
from src.world_events.event import Event
from src.world_stories import story_keeper, world_stories
from src.world_stories.names_in_game import NamesInGame
from src.world_stories.story import GONE, WAITING, WRITTEN
from tests.world_events.event_world import WORLD_ID, WorldWithBoth
from tests.world_stories.test_story_random_play import IDEA, NAMES, NO_SERVICE, RandomPlayer, check_ideas_in, check_memories, check_stories


class RandomPlayerOfBoth(RandomPlayer):
    """Presses the buttons for events more often than those for stories, which have a random play of their own"""
    ACTIONS = RandomPlayer.ACTIONS + ["start_event"] * 3 + ["event_again"] * 3 + ["delete_event", "change_event", "change_event_memory", "add_to_event", "remove_from_event",
                                                                              "event_service_fails", "event_service_fails", "leave_somebody_out", "start_event_with_idea", "start_event_with_idea"]
    DURING_A_REQUEST = RandomPlayer.DURING_A_REQUEST + ["event_again", "delete_event", "change_event", "change_event_memory", "add_to_event", "remove_from_event"]
    world: WorldWithBoth

    def __init__(self, world: WorldWithBoth, seed: int):
        world.config.world_events_additional = seed % 2
        world.config.world_events_at_once = 1 + seed % 3
        world.config.world_events_days_shortest = seed % 2
        world.config.world_events_days_longest = 1 + seed % 3
        world.config.world_events_pause_minutes = 0
        self.removed: set[tuple[int, str]] = set() # Who was taken out of which event by hand, so they have no memory of it
        super().__init__(world, seed)

    def act(self) -> None:
        self.world.event_writer.while_asking = self.world.event_judge.while_asking = self.interrupt if self.rng.random() < 0.35 else None
        super().act()
        self.world.event_writer.while_asking = self.world.event_judge.while_asking = None

    def interrupt(self) -> None:
        self.world.event_writer.while_asking = self.world.event_judge.while_asking = None
        super().interrupt()

    def event(self) -> Event | None:
        return self.rng.choice(self.world.all_events or [None])

    def event_number(self) -> int:
        event = self.event()
        return event.number if event else 1

    # --- Buttons ---

    def start_event(self) -> None:
        name = self.rng.choice(["", *NAMES])
        self.world.events.start_event(WORLD_ID, self.world.person(name) if name else None)

    def start_event_with_idea(self) -> None:
        self.world.events.start_event(WORLD_ID, *self.choice())

    def event_again(self) -> None:
        self.world.events.write_event_again(WORLD_ID, self.event_number())

    def delete_event(self) -> None:
        self.world.events.delete_event(WORLD_ID, self.event_number())

    def change_event(self) -> None:
        self.world.event_editor.change_text(WORLD_ID, self.event_number(), "what_happens", "changed")

    def change_event_memory(self) -> None:
        event = self.event()
        if event and event.memories:
            self.world.event_editor.change_memory(WORLD_ID, event.number, event.memories[0].person, f"changed {self.rng.random()}")

    def add_to_event(self) -> None:
        self.world.event_editor.add_person(WORLD_ID, self.event_number(), self.rng.choice(NAMES), "added")

    def remove_from_event(self) -> None:
        event = self.event()
        if event and len(event.memories) > 1:
            self.world.event_editor.remove_person(WORLD_ID, event.number, event.memories[-1].person)

    def event_service_fails(self) -> None:
        self.rng.choice([self.world.event_writer, self.world.event_judge]).answer_next(ConnectionError(NO_SERVICE))

    def leave_somebody_out(self) -> None:
        self.world.config.world_events_leave_out = self.rng.choice(["", *NAMES])


def check_events(events: list[Event], today: int, is_talking: bool) -> None:
    assert len({event.number for event in events}) == len(events)
    if not is_talking: # Otherwise, an event can wait for the end of the conversation
        assert [event.is_waiting for event in events] == [event.day > today for event in events], f"The events don't fit Day {today}: {[(event.number, event.day) for event in events]}"
    for day in {event.day for event in events}:
        people = [person.name for event in events if event.day == day for person in event.people()]
        assert len(people) == len(set(people)), f"Somebody is in two events on Day {day}"
    for event in events:
        assert event.is_waiting == bool(event.hidden_at) and event.free_day >= event.day
        assert event.idea in ("", IDEA) and bool(event.idea) == (not event.drive.name) == (not event.drives_drawn), f"Event {event.number} needs a drive or an idea"
        assert event.may_others_join or event.selected


def check_event_memories(events: list[Event], files: dict[str, list[int]], names: NamesInGame, is_talking: bool) -> None:
    """Every entry is in the file of the right person exactly once, and nothing else is"""
    expected: dict[str, list[int]] = {}
    for event in events:
        for entry in event.memories:
            if entry.state == WRITTEN:
                expected.setdefault(entry.name_in_file, []).append(event.number)
            if not is_talking:
                assert entry.state != GONE and (entry.state == WAITING) == event.is_waiting, f"{entry.person.name} has the wrong memory of event {event.number}"
                assert entry.state != WRITTEN or entry.name_in_file == (names.name_of(entry.person) or entry.person.name), f"The entry of {entry.person.name} is in the wrong file"
    if not is_talking:
        assert {name: sorted(entries) for name, entries in files.items()} == {name: sorted(entries) for name, entries in expected.items()}


def play(both: WorldWithBoth, seed: int, monkeypatch: pytest.MonkeyPatch, actions: int = 45) -> None:
    errors: list[str] = []
    for module in (world_stories, story_keeper, world_events):
        monkeypatch.setattr(module.log, "error", lambda message, *_, **__: errors.append(str(message)))
    player = RandomPlayerOfBoth(both, seed)
    for _ in range(actions):
        player.act()
        is_talking, last = bool(player.talking), "Last actions:\n" + "\n".join(player.done[-10:])
        assert all(error.endswith(NO_SERVICE) for error in errors), f"{errors}\n{last}"
        with both.store.reading() as stories, both.events.store(WORLD_ID).reading() as events:
            story_names, event_names = stories.names.copy(), events.names.copy()
            assert stories.current_day == events.current_day == player.day
        try:
            check_stories(both.all, player.day, is_talking)
            check_memories(both.all, both.entries_in_files(), story_names, is_talking)
            check_events(both.all_events, player.day, is_talking)
            check_event_memories(both.all_events, both.event_entries_in_files(), event_names, is_talking)
        except AssertionError as e:
            raise AssertionError(f"{e}\n{last}") from e
    assert not any("[Event " in prompt or "[Story " in prompt for prompt in both.every_prompt)
    check_ideas_in(both.writer.prompts + both.event_writer.prompts)


@pytest.mark.parametrize("seed", range(8))
def test_random_play(both: WorldWithBoth, seed, monkeypatch):
    play(both, seed, monkeypatch)
