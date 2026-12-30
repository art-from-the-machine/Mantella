"""What World Events keeps about an event: who is in it, what they wanted, how it ended, and what everybody remembers.

Plain data without any rules about the game or the language model, so it can be saved as JSON and tested by itself.
"""
from dataclasses import asdict, dataclass, field
from typing import Any

from src.world_stories.story import DriveText, MemoryEntry, OtherPerson, PersonRef, without_repeats


@dataclass
class Event:
    """One person's attempt to get something they want, which begins and ends on the same day"""
    number: int
    title: str
    main: PersonRef
    drive: DriveText
    just_happened: str
    goal: str
    reason: str
    loses_if_fails: str
    obstacle: str
    why_no_easy_way_out: str
    others: list[OtherPerson]
    what_happens: str
    hold: str
    day: int
    free_day: int # From this day on, another event can take its place
    memories: list[MemoryEntry] = field(default_factory=list)
    quest_outcomes: dict[str, dict[str, int]] = field(default_factory=dict) # Person -> quest tag -> outcome, when it was written
    created_at: int = 0
    suggested: list[PersonRef] = field(default_factory=list) # Who was suggested for it, for Write This Event Again
    drives_drawn: list[DriveText] = field(default_factory=list)
    tag: str | None = None # The one everybody who was suggested shares with the main person. '' if there was none
    idea: str = "" # What the player wrote for its beginning. Then it has no drive
    selected: list[PersonRef] = field(default_factory=list) # Whom the player selected besides the main person
    may_others_join: bool = True # False: only the selected people could take part
    is_waiting: bool = False # An older save was loaded, and its day has not come again yet
    hidden_at: int = 0 # The real time since when it waits. 0 if it doesn't
    version: int = 0 # Grows with every change. An answer is only used if this is still the number it was asked with

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Event":
        day = int(data["day"])
        return Event(
            number=int(data["number"]), title=str(data.get("title", "")), main=PersonRef.from_dict(data["main"]), drive=DriveText.from_dict(data.get("drive", {})),
            just_happened=str(data.get("just_happened", "")), goal=str(data.get("goal", "")), reason=str(data.get("reason", "")),
            loses_if_fails=str(data.get("loses_if_fails", "")), obstacle=str(data.get("obstacle", "")), why_no_easy_way_out=str(data.get("why_no_easy_way_out", "")),
            others=[OtherPerson.from_dict(other) for other in data.get("others", [])], what_happens=str(data.get("what_happens", "")), hold=str(data.get("hold", "")),
            day=day, free_day=int(data.get("free_day", day + 1)),
            memories=[MemoryEntry.from_dict(entry) for entry in data.get("memories", [])], quest_outcomes=dict(data.get("quest_outcomes", {})),
            created_at=int(data.get("created_at", 0)), suggested=[PersonRef.from_dict(person) for person in data.get("suggested", [])],
            drives_drawn=[DriveText.from_dict(drive) for drive in data.get("drives_drawn", [])], tag=None if data.get("tag") is None else str(data["tag"]),
            idea=str(data.get("idea", "")), selected=[PersonRef.from_dict(person) for person in data.get("selected", [])], may_others_join=bool(data.get("may_others_join", True)),
            is_waiting=bool(data.get("is_waiting", False)), hidden_at=int(data.get("hidden_at", 0)), version=int(data.get("version", 0)))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def people(self) -> list[PersonRef]:
        """Everybody who is part of it: the main person, the others, and everybody who remembers it"""
        return without_repeats([self.main, *(other.person for other in self.others), *(entry.person for entry in self.memories)])

    def takes_a_place(self, today: int) -> bool:
        """Whether no other event can take its place yet. One that waits for its day keeps it"""
        return self.is_waiting or today < self.free_day

    def entry_of(self, person: PersonRef) -> MemoryEntry | None:
        return next((entry for entry in self.memories if entry.person.is_same(person)), None)


@dataclass(frozen=True)
class EventOnDay:
    """An event as it is seen when somebody is needed for another one on a certain day: it only keeps people busy on its own day"""
    event: Event
    day: int

    @property
    def number(self) -> int:
        return self.event.number

    @property
    def title(self) -> str:
        return self.event.title

    @property
    def main(self) -> PersonRef:
        return self.event.main

    def people(self) -> list[PersonRef]:
        return self.event.people()

    def busy_people(self) -> list[PersonRef]:
        return self.event.people() if self.event.day == self.day else []

    def end_day(self) -> int | None:
        return self.event.day
