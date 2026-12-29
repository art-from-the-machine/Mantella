"""What World Stories keeps about a story: who is in it, what they want, and everything that has happened.

Plain data without any rules about the game or the language model, so it can be saved as JSON and tested by itself.
"""
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

GOES_ON = "goes on"
GOAL_REACHED = "goal reached"
GOAL_NOT_REACHED = "goal not reached"
ENDINGS = (GOAL_REACHED, GOAL_NOT_REACHED)

# The state of an entry in somebody's memories
WAITING = "waiting" # Not in the memory file, but belongs there as soon as its step has happened
WRITTEN = "written"
GONE = "gone" # Was written, but is no longer there: the memories were shortened, or the player deleted it. Never written again

# Why a story ended without an ending of its own
MAIN_DIED = "died"
MAIN_GONE = "gone"
MAIN_LEFT_OUT = "left out"


def clean_name(name: Any) -> str:
    """A name for comparing: no difference between upper and lower case, kinds of apostrophes, or spaces"""
    return re.sub(r"\s+", " ", str(name or "").replace("’", "'").replace("‘", "'")).strip().casefold()


def clean_id(identifier: Any) -> str:
    """The last six digits of an identifier, as everywhere in Mantella. '' for an empty cell"""
    text = str(identifier or "").strip().upper()
    if text.endswith(".0"):
        text = text[:-2]
    if text.startswith("0X"):
        text = text[2:]
    if not text or not re.fullmatch(r"[0-9A-F]+", text):
        return ""
    if text.startswith("FE") and len(text) == 8: # A light plugin: only the last three digits are its own
        text = text[-3:]
    return text[-6:].rjust(6, "0")


@dataclass(frozen=True)
class PersonRef:
    """A character. The name and the identifiers are always compared together: characters of different mods often share an identifier"""
    name: str
    base_id: str = ""
    ref_id: str = ""

    @staticmethod
    def of(name: Any, base_id: Any = "", ref_id: Any = "") -> "PersonRef":
        return PersonRef(str(name or "").strip(), clean_id(base_id), clean_id(ref_id))

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "PersonRef":
        return PersonRef.of(data.get("name"), data.get("base_id"), data.get("ref_id"))

    @property
    def key(self) -> str:
        return f"{clean_name(self.name)}|{self.base_id or self.ref_id}"

    def is_same(self, other: "PersonRef") -> bool:
        if clean_name(self.name) != clean_name(other.name):
            return False
        if self.base_id and other.base_id:
            return self.base_id == other.base_id
        if self.ref_id and other.ref_id:
            return self.ref_id == other.ref_id
        return True


def is_among(person: PersonRef, people: Iterable[PersonRef]) -> bool:
    return any(person.is_same(other) for other in people)


def without_repeats(people: Iterable[PersonRef]) -> list[PersonRef]:
    found: list[PersonRef] = []
    for person in people:
        if not is_among(person, found):
            found.append(person)
    return found


@dataclass
class MemoryEntry:
    """What one person remembers of a step"""
    person: PersonRef
    text: str
    state: str = WAITING
    saved_at: int = 0 # The real time in the memory file. The same one each time, so the entry returns to its old place
    folder: str = "" # The memory folder it was written into
    is_changed: bool = False # The player changed the text, and the memory file doesn't have it yet
    name_in_file: str = "" # What the game called them then. The memory file is named after it

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "MemoryEntry":
        return MemoryEntry(PersonRef.from_dict(data.get("person", {})), str(data.get("text", "")), str(data.get("state", WAITING)),
                           int(data.get("saved_at", 0)), str(data.get("folder", "")), bool(data.get("is_changed", False)), str(data.get("name_in_file", "")))


@dataclass
class WantsToTalk:
    """Somebody who wants to talk to the player after a step, because of what happened in it"""
    person: PersonRef
    reason: str = "" # '' if the judge gave none
    talked_day: int | None = None # The day on which they have talked. None as long as they haven't

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "WantsToTalk":
        talked_day = data.get("talked_day")
        return WantsToTalk(PersonRef.from_dict(data.get("person", {})), str(data.get("reason", "")), None if talked_day is None else int(talked_day))


@dataclass
class StoryStep:
    day: int
    what_happens: str
    why_now: str = ""
    result_id: str = "" # '' for the beginning and for the last possible step, which roll no dice
    result_sentence: str = ""
    status: str = GOES_ON
    memories: list[MemoryEntry] = field(default_factory=list)
    is_written_ahead: bool = False # Written with Write to the End
    is_waiting: bool = False # Its day has not come yet, or not again since an older save was loaded
    hidden_at: int = 0 # The real time at which an older save hid it. 0 if none did
    quest_outcomes: dict[str, dict[str, int]] = field(default_factory=dict) # Person -> quest tag -> outcome, when it was written
    wants_to_talk: list[WantsToTalk] = field(default_factory=list) # Who wants to talk to the player after it

    @property
    def is_ending(self) -> bool:
        return self.status in ENDINGS

    def entry_of(self, person: PersonRef) -> MemoryEntry | None:
        return next((entry for entry in self.memories if entry.person.is_same(person)), None)

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "StoryStep":
        return StoryStep(int(data["day"]), str(data.get("what_happens", "")), str(data.get("why_now", "")), str(data.get("result_id", "")),
                         str(data.get("result_sentence", "")), str(data.get("status", GOES_ON)),
                         [MemoryEntry.from_dict(entry) for entry in data.get("memories", [])], bool(data.get("is_written_ahead", False)),
                         bool(data.get("is_waiting", False)), int(data.get("hidden_at", 0)), dict(data.get("quest_outcomes", {})),
                         [WantsToTalk.from_dict(wants) for wants in data.get("wants_to_talk", [])])


@dataclass
class OtherPerson:
    person: PersonRef
    wants: str
    part_in_story: str

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "OtherPerson":
        return OtherPerson(PersonRef.from_dict(data.get("person", {})), str(data.get("wants", "")), str(data.get("part_in_story", "")))


@dataclass
class DriveText:
    """A drive as it was when the story began, so a later change by the player doesn't reach it"""
    id: str
    name: str
    sentence: str

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "DriveText":
        return DriveText(str(data.get("id", "")), str(data.get("name", "")), str(data.get("sentence", "")))


@dataclass
class Story:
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
    steps: list[StoryStep]
    hold: str
    last_step: int # The last possible step, always the ending
    next_step_day: int = 0
    created_at: int = 0
    suggested: list[PersonRef] = field(default_factory=list) # Who was suggested for it, for Write This Step Again next to the first step
    drives_drawn: list[DriveText] = field(default_factory=list)
    tag: str | None = None # The one everybody who was suggested shares with the main person. '' if there was none, None if it was not saved yet
    ends_next: bool = False # End This Story was pressed: the next step is the last one
    cut_short_day: int | None = None # The day on which it ended because the main person can't go on
    cut_short_reason: str = ""
    version: int = 0 # Grows with every change. An answer is only used if this is still the number it was asked with

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Story":
        cut_short_day = data.get("cut_short_day")
        return Story(
            number=int(data["number"]), title=str(data.get("title", "")), main=PersonRef.from_dict(data["main"]),
            drive=DriveText.from_dict(data.get("drive", {})), just_happened=str(data.get("just_happened", "")), goal=str(data.get("goal", "")),
            reason=str(data.get("reason", "")), loses_if_fails=str(data.get("loses_if_fails", "")), obstacle=str(data.get("obstacle", "")),
            why_no_easy_way_out=str(data.get("why_no_easy_way_out", "")), others=[OtherPerson.from_dict(other) for other in data.get("others", [])],
            steps=[StoryStep.from_dict(step) for step in data.get("steps", [])], hold=str(data.get("hold", "")), last_step=int(data.get("last_step", 6)),
            next_step_day=int(data.get("next_step_day", 0)), created_at=int(data.get("created_at", 0)),
            suggested=[PersonRef.from_dict(person) for person in data.get("suggested", [])],
            drives_drawn=[DriveText.from_dict(drive) for drive in data.get("drives_drawn", [])], ends_next=bool(data.get("ends_next", False)),
            tag=None if data.get("tag") is None else str(data["tag"]),
            cut_short_day=None if cut_short_day is None else int(cut_short_day), cut_short_reason=str(data.get("cut_short_reason", "")),
            version=int(data.get("version", 0)))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def people(self, number_of_steps: int | None = None) -> list[PersonRef]:
        """Everybody who is part of the story: the main person, the others in the form, and everybody with an entry from it.
        number_of_steps: only count the entries of the first steps"""
        steps = self.steps if number_of_steps is None else self.steps[:number_of_steps]
        return without_repeats([self.main, *(other.person for other in self.others), *(entry.person for step in steps for entry in step.memories)])

    def is_over(self) -> bool:
        """Whether its ending has happened. A step whose day has not come yet has not happened"""
        if self.cut_short_day is not None:
            return True
        return bool(self.steps) and self.steps[-1].is_ending and not self.steps[-1].is_waiting

    def is_fully_written(self) -> bool:
        return self.cut_short_day is not None or (bool(self.steps) and self.steps[-1].is_ending)

    def end_day(self) -> int | None:
        if self.cut_short_day is not None:
            return self.cut_short_day
        return self.steps[-1].day if self.is_over() else None

    def waiting_steps(self) -> list[StoryStep]:
        return [step for step in self.steps if step.is_waiting]

    def newest_step(self) -> tuple[int, StoryStep] | None:
        """The last step that has happened, with its number"""
        return next(((number, step) for number, step in reversed(list(enumerate(self.steps, start=1))) if not step.is_waiting), None)

    def who_wants_to_talk(self) -> list[WantsToTalk]:
        """Who wants to talk to the player now, and has not yet. Only the newest step counts: what comes after a step replaces what somebody
        wanted because of it. Nobody does in a story that was written ahead, as nothing they talk about could change it"""
        newest = self.newest_step()
        if newest is None or any(step.is_written_ahead for step in self.waiting_steps()):
            return []
        return [wants for wants in newest[1].wants_to_talk if wants.talked_day is None]

    def texts(self) -> list[str]:
        """Every text of the story in which somebody could be mentioned"""
        return [self.just_happened, self.goal, self.reason, self.loses_if_fails, self.obstacle, self.why_no_easy_way_out,
                *(text for other in self.others for text in (other.wants, other.part_in_story)),
                *(text for step in self.steps for text in (step.why_now, step.what_happens))]
