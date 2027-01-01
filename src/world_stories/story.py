"""What World Stories keeps about a story: who is in it, what they want, and everything that has happened.

Plain data without any rules about the game or the language model, so it can be saved as JSON and tested by itself.
"""
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

GOES_ON = "goes on"
ENDS = "ends"
ENDINGS = (ENDS, "goal reached", "goal not reached") # The last two are only in saved stories, from before there was just one ending

# The state of an entry in somebody's memories
WAITING = "waiting" # Not in the memory file, but belongs there as soon as its step has happened
WRITTEN = "written"
GONE = "gone" # Was written, but is no longer there: the memories were shortened, or the player deleted it. Never written again

# Why somebody no longer waits for the player
TALKED = "talked"
NOT_COME = "not come" # The days are over
SKIPPED = "skipped" # Go On Without Me, or a button that writes the next step
PERSON_GONE = "person gone"
NOT_POSSIBLE = "not possible" # The add-on in the game is an older one now
MEETING_INSTEAD = "meeting instead" # One of them has agreed on a meeting with the action MeetAt since then
TRAVELS = "travels with the player" # The days are over, or a button was pressed, and everybody who waited is with the player anyway
MISSED = (NOT_COME, SKIPPED)

# Why a story ended without an ending of its own
MAIN_DIED = "died"
MAIN_GONE = "gone"
MAIN_LEFT_OUT = "left out"


def clean_name(name: Any) -> str:
    """A name for comparing: no difference between upper and lower case, kinds of apostrophes, or spaces"""
    return re.sub(r"\s+", " ", str(name or "").replace("’", "'").replace("‘", "'")).strip().casefold()


def has_added_family_name(written: Any, name: str) -> bool:
    """Whether a language model has added a family name to somebody who has only one name: "Tiffany Battle-Born" for Tiffany. Not "Tiffany and
    Cole" or "Tiffany the singer". Only for a name that nobody has, and only if it fits a single person"""
    words = str(written or "").split()
    return len(words) > 1 and " " not in clean_name(name) and clean_name(words[0]) == clean_name(name) and words[1][0].isupper()


_TITLE_RE = re.compile(r"^\s*(?:jarl|high king|high queen|king|queen|thane|lord|lady|captain|commander|general|legate|chief|steward|housecarl|court wizard)\s+(?=\S)",
                       re.IGNORECASE)
_JARL_BY_FIRST_NAME_RE = re.compile(r"^\s*jarl\s+\S+\s*$", re.IGNORECASE)


def without_title(name: Any) -> str:
    """From "Jarl Balgruuf the Greater" to "Balgruuf the Greater". The character list has some people with their title and others without it, and
    a language model can't know which. Only for a name that nobody has"""
    return _TITLE_RE.sub("", str(name or ""))


def is_jarl_by_first_name(written: Any) -> bool:
    """Such as "Jarl Balgruuf". Everybody calls the Jarls that, so it says who is meant. "Captain Hjalmar" doesn't: it could be made up"""
    return bool(_JARL_BY_FIRST_NAME_RE.match(str(written or "")))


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
class Waiter:
    """Somebody who waits for the player at a place"""
    person: PersonRef
    reason: str = "" # '' if the answer gave none
    is_missing: bool = False # The game can't bring them to the place
    was_with_player: bool = False # They traveled with the player when the waiting began or ended, so they did not wait in vain
    has_talked: bool = False # They have talked to the player, which ended the waiting for everybody

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Waiter":
        return Waiter(PersonRef.from_dict(data.get("person", {})), str(data.get("reason", "")), bool(data.get("is_missing", False)),
                      bool(data.get("was_with_player", False)), bool(data.get("has_talked", False)))


@dataclass
class WaitingEnd:
    """Why and when somebody no longer waits for the player. After the last step, it has memories, like a step"""
    day: int
    how: str
    memories: list[MemoryEntry] = field(default_factory=list)
    is_waiting: bool = False # An older save was loaded in which they still wait
    hidden_at: int = 0 # The real time at which it was hidden. 0 if it isn't
    quest_outcomes: dict[str, dict[str, int]] = field(default_factory=dict) # Always empty: it can happen again whatever has changed
    number: int = 0 # Among those after the same step that have memories, for the mark in the memory files. 0 for the first one after the last step

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "WaitingEnd":
        return WaitingEnd(int(data.get("day", 0)), str(data.get("how", "")), [MemoryEntry.from_dict(entry) for entry in data.get("memories", [])],
                          bool(data.get("is_waiting", False)), int(data.get("hidden_at", 0)), number=int(data.get("number", 0)))

    def key(self, story: int, step: int) -> tuple[int, ...]:
        """What the entries are called in the memory files (story_mark.py)

        Args:
            step: the number of the step after which they waited
        """
        return (story, step, self.number) if self.number else (story, step + 1)


@dataclass
class AgreedDay:
    """Somebody has agreed with the player to meet them on a later day, without the action MeetAt. Mantella asks again on that day"""
    person: PersonRef
    day: int

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "AgreedDay":
        return AgreedDay(PersonRef.from_dict(data.get("person", {})), int(data.get("day", 0)))


@dataclass
class WaitsForPlayer:
    """People from a story who wait for the player after a step, and the story with them"""
    people: list[Waiter]
    day: int # On which it began
    place: str = "" # As the game names it. '' if nobody knows where they are
    place_id: str = "" # '' if they are not brought anywhere: they wait where they are anyway
    is_area: bool = False # The place is a town or a hold, and not a building
    received_day: int | None = None # When the game heard of it. The time they wait begins with it
    end: WaitingEnd | None = None
    is_meeting: bool = False # Agreed on with the action MeetAt. The game takes care of it, and it is only kept here if the player missed it
    hidden_at: int = 0 # The real time at which an older save hid it. 0 if none did
    round: int = 0 # Those from the same answer have the same number. Counted for each step
    is_agreed_day: bool = False # They have agreed on this day. Otherwise, they wait as long as the setting says
    hour: int | None = None # The hour they have agreed on, from 0 to 24
    over_day: int | None = None # When the game said that their time is over

    @staticmethod
    def from_dict(data: dict[str, Any], position: int = 0) -> "WaitsForPlayer":
        """position: which one after its step it is. In a file from before there were rounds, each one was an answer of its own"""
        received_day, end, hour, over_day = (data.get(name) for name in ("received_day", "end", "hour", "over_day"))
        return WaitsForPlayer([Waiter.from_dict(waiter) for waiter in data.get("people", [])], int(data.get("day", 0)), str(data.get("place", "")),
                              str(data.get("place_id", "")), bool(data.get("is_area", False)), None if received_day is None else int(received_day),
                              WaitingEnd.from_dict(end) if end else None, bool(data.get("is_meeting", False)), int(data.get("hidden_at", 0)),
                              int(data.get("round", position + 1)), bool(data.get("is_agreed_day", False)), None if hour is None else int(hour),
                              None if over_day is None else int(over_day))

    @property
    def is_hidden(self) -> bool:
        return bool(self.hidden_at)

    @property
    def is_open(self) -> bool:
        """Whether they wait now"""
        return not self.is_hidden and (self.end is None or self.end.is_waiting)

    @property
    def how_it_ended(self) -> str:
        """'' while they wait, and while an older save hides it"""
        return self.end.how if self.end and not self.is_hidden and not self.is_open else ""

    @property
    def was_missed(self) -> bool:
        return self.how_it_ended in MISSED

    @property
    def where(self) -> str:
        """"at The Bannered Mare", "in Whiterun", or '' """
        return f"{'in' if self.is_area else 'at'} {self.place}" if self.place else ""

    @property
    def names(self) -> list[str]:
        """Without those who travel with the player or can't be there, as long as there is anybody else"""
        apart = [waiter for waiter in self.people if not waiter.was_with_player] or self.people
        return [waiter.person.name for waiter in apart if not waiter.is_missing] or [waiter.person.name for waiter in apart]

    def has(self, person: PersonRef) -> bool:
        return any(waiter.person.is_same(person) for waiter in self.people)

    def bring_back(self, with_end: bool) -> None:
        """Its day has come again.

        Args:
            with_end: the step after it has come back as well, so they don't wait any more
        """
        if self.is_meeting and not with_end:
            return # The game knows whether there is a meeting in this save
        self.hidden_at = 0
        if with_end and self.end:
            self.end.is_waiting, self.end.hidden_at = False, 0


@dataclass
class Meeting:
    """Somebody has agreed to meet the player somewhere, with the action MeetAt. The game keeps it, and says so with its request for news"""
    person: PersonRef
    place: str
    reason: str = ""
    was_missed: bool = False # It is over, and the player did not come
    day: int | None = None # On which it begins. None if the add-on is an older one, which doesn't say it

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Meeting":
        day = data.get("day")
        return Meeting(PersonRef.from_dict(data.get("person", {})), str(data.get("place", "")), str(data.get("reason", "")), bool(data.get("was_missed", False)),
                       None if day is None else int(day))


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
    waitings: list[WaitsForPlayer] = field(default_factory=list) # Who has waited for the player after it. One for each place and time
    asks_who_waits: bool = False # The last step: the question whether somebody waits now has not been answered yet, or has to be asked again on an agreed day
    agreed: list[AgreedDay] = field(default_factory=list) # Who has agreed to meet the player on a later day. From the last answer
    due_day: int | None = None # On which the next step was due at first. None as long as that has not changed (Story.next_step_day)
    moved_day: int | None = None # When it has changed last
    known_until: int = 0 # The real time at which it was asked for. It doesn't know what people remember from later on. 0 if it was not saved yet

    @property
    def last_known(self) -> int | None:
        """Everything people remember from after this real time is new for the next step. None if it isn't known"""
        return self.known_until or min((entry.saved_at for entry in self.memories if entry.saved_at), default=None)

    @property
    def is_ending(self) -> bool:
        return self.status in ENDINGS

    @property
    def open_waitings(self) -> list[WaitsForPlayer]:
        """Who waits for the player now"""
        return [waiting for waiting in self.waitings if waiting.is_open]

    @property
    def missed_waitings(self) -> list[WaitsForPlayer]:
        """Who has waited for the player in vain"""
        return [waiting for waiting in self.waitings if waiting.was_missed]

    @property
    def last_round(self) -> int:
        """The number of the last answer. 0 if there was none"""
        return max((waiting.round for waiting in self.waitings), default=0)

    @property
    def has_hidden_waiting(self) -> bool:
        """Whether somebody waits for the player again as soon as its day has come. A meeting only does if the game says so"""
        return any(waiting.is_hidden and not waiting.is_meeting for waiting in self.waitings)

    @property
    def is_question_needed(self) -> bool:
        """Whether Mantella asks who waits for the player before the next step. Not after everybody from the last answer has waited in vain"""
        seen = [waiting for waiting in self.waitings if not waiting.is_hidden]
        last_round = max((waiting.round for waiting in seen), default=0)
        missed_meetings = [waiting for waiting in seen if waiting.is_meeting and waiting.was_missed]
        met = [waiting for waiting in seen if waiting.round == last_round and waiting.how_it_ended in (TALKED, MEETING_INSTEAD)
               and not any(missed.has(waiter.person) for missed in missed_meetings for waiter in waiting.people)]
        return not seen or bool(met)

    def has_agreed_day(self, today: int) -> bool:
        """Whether a day has come on which somebody has agreed to meet the player, so Mantella asks again"""
        return any(agreed.day <= today for agreed in self.agreed)

    def next_agreed_day(self, today: int) -> int | None:
        return min((agreed.day for agreed in self.agreed if agreed.day > today), default=None)

    def memory_number(self) -> int:
        """For the next WaitingEnd with memories"""
        numbers = [waiting.end.number for waiting in self.waitings if waiting.end and waiting.end.memories]
        return 0 if self.is_ending and not numbers else max(numbers, default=0) + 1

    def who_wants_to_talk(self) -> list[WantsToTalk]:
        """Who has not talked to the player yet, as far as this step is concerned. Before a next step, waiting for the player takes the place of
        wanting to talk to them. After the last step, whoever waits comes to the player first, but no longer once the waiting is over"""
        waited = [waiting for waiting in self.waitings if not waiting.is_hidden and not (self.is_ending and waiting.is_open)]
        return [wants for wants in self.wants_to_talk if wants.talked_day is None and not any(waiting.has(wants.person) for waiting in waited)]

    def entry_of(self, person: PersonRef) -> MemoryEntry | None:
        return next((entry for entry in self.memories if entry.person.is_same(person)), None)

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "StoryStep":
        due_day, moved_day = data.get("due_day"), data.get("moved_day")
        return StoryStep(int(data["day"]), str(data.get("what_happens", "")), str(data.get("why_now", "")), str(data.get("result_id", "")),
                         str(data.get("result_sentence", "")), str(data.get("status", GOES_ON)),
                         [MemoryEntry.from_dict(entry) for entry in data.get("memories", [])], bool(data.get("is_written_ahead", False)),
                         bool(data.get("is_waiting", False)), int(data.get("hidden_at", 0)), dict(data.get("quest_outcomes", {})),
                         [WantsToTalk.from_dict(wants) for wants in data.get("wants_to_talk", [])],
                         [WaitsForPlayer.from_dict(waiting, position) for position, waiting in enumerate(data.get("waitings", []))], bool(data.get("asks_who_waits", False)),
                         [AgreedDay.from_dict(agreed) for agreed in data.get("agreed", [])], None if due_day is None else int(due_day),
                         None if moved_day is None else int(moved_day), int(data.get("known_until", 0)))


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
    idea: str = "" # What the player wrote for its beginning. Then it has no drive
    selected: list[PersonRef] = field(default_factory=list) # Whom the player selected besides the main person
    may_others_join: bool = True # False: only the selected people could take part in the first step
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
            tag=None if data.get("tag") is None else str(data["tag"]), idea=str(data.get("idea", "")),
            selected=[PersonRef.from_dict(person) for person in data.get("selected", [])], may_others_join=bool(data.get("may_others_join", True)),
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

    def step_about_player(self) -> tuple[int, StoryStep] | None:
        """The step after which somebody can want to talk to the player or wait for them, with its number. Only the newest one counts: what comes
        after a step replaces what somebody wanted because of it. None in a story that was written ahead, as nothing they talk about could change it"""
        return None if any(step.is_written_ahead for step in self.waiting_steps()) else self.newest_step()

    def who_wants_to_talk(self) -> list[WantsToTalk]:
        """Who wants to talk to the player now, and has not yet"""
        step = self.step_about_player()
        return step[1].who_wants_to_talk() if step else []

    def open_waitings(self) -> list[WaitsForPlayer]:
        """Who waits for the player now. Nobody after the main person has died"""
        step = self.step_about_player()
        return step[1].open_waitings if step and self.cut_short_day is None else []

    def agreed_days(self) -> list[AgreedDay]:
        """Who has agreed to meet the player on a later day"""
        step = self.step_about_player()
        return step[1].agreed if step and self.cut_short_day is None else []

    def has_question_after_last_step(self) -> bool:
        """Whether Mantella still has to ask who waits for the player now that the story is over"""
        step = self.step_about_player()
        return bool(step and self.cut_short_day is None and step[1].is_ending and step[1].asks_who_waits)

    def busy_people(self) -> list[PersonRef]:
        """Who can't be part of another story now: everybody until this one is over, and then whoever still waits for the player or will"""
        if not self.is_over():
            return self.people()
        return [waiter.person for waiting in self.open_waitings() for waiter in waiting.people] + [agreed.person for agreed in self.agreed_days()]

    # --- When the next step is due ---

    def first_due_day(self) -> int:
        """The day on which the next step was due before a talk or a meeting with the player moved it. The limit for meetings counts from it"""
        due_day = self.steps[-1].due_day if self.steps else None
        return self.next_step_day if due_day is None else due_day

    def move_next_step(self, step: StoryStep, day: int, today: int) -> None:
        """The next step is due on another day, because of the player

        Args:
            step: the newest one that has happened
        """
        if step.due_day is None:
            step.due_day = self.next_step_day
        step.moved_day, self.next_step_day = today, day

    def texts(self) -> list[str]:
        """Every text of the story in which somebody could be mentioned"""
        return [self.just_happened, self.goal, self.reason, self.loses_if_fails, self.obstacle, self.why_no_easy_way_out,
                *(text for other in self.others for text in (other.wants, other.part_in_story)),
                *(text for step in self.steps for text in (step.why_now, step.what_happens))]
