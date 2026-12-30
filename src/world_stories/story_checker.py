"""The checks that need no request: whether an answer has the right form, and whether everybody in it can be in a story.

Every check that fails gives one sentence, which is sent to the language model if it has to answer again.
"""
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from src.world_stories.player_choice import NOTHING_CHOSEN, PlayerChoice
from src.world_stories.story import ENDS, GOES_ON, DriveText, clean_name, has_added_family_name, without_title
from src.world_stories.story_people import Character, Problem

FORM_FIELDS = ("just_happened", "goal", "reason", "loses_if_fails", "obstacle", "why_no_easy_way_out", "first_step", "title")
OTHERS_AFTER = "why_no_easy_way_out" # The field of the form after which the others come
OTHER_FIELDS = ("name", "wants", "part_in_story")
STATUS = "story_status"
STEP_FIELDS = ("why_now", "what_happens", STATUS, "people")
JUDGE_FIELDS = ("why_best", "best", "problems", "fixed_version", "memories")
WANTS_TO_TALK = "wants_to_talk_to_player" # Not one of the needed fields: without it, nobody wants to
DAYS_UNTIL_NEXT = "days_until_next_step" # Neither is this one: without it, Mantella draws the day
NO_TEXT = ("empty", "null", "none", "nobody") # What some models write where a field should stay empty

# Finds whom a name means, or says why that person can't take part
Finder = Callable[[str], "Character | tuple[str, Problem]"]


@dataclass
class Version:
    """One of the three stories or steps the writer invented, with the names as the character list has them"""
    fields: dict[str, Any]
    people: list[Character] = field(default_factory=list) # Everybody who takes part, for a new story without the main person


@dataclass
class Verdict:
    """What the judge decided"""
    version: Version # The picked one, with the fixed fields
    memories: dict[str, str] # Name, as the version has it -> what this person remembers
    why_best: str = ""
    pros_and_cons: list[tuple[str, str, str]] = field(default_factory=list) # The number of the version, pros, cons
    problems: list[str] = field(default_factory=list)
    fixed_fields: dict[str, tuple[Any, Any]] = field(default_factory=dict) # Field -> before, after
    wants_to_talk: dict[str, str] = field(default_factory=dict) # Who wants to talk to the player afterwards -> why, '' if no reason was given
    days_until_next: int | None = None # When the next step happens. None if the judge gave no number


@dataclass(frozen=True)
class DaysAllowed:
    """The shortest and the longest time between two steps"""
    shortest: int
    longest: int

    def read(self, value: Any) -> int | None:
        """The number in an answer, or the nearest one that is allowed. None if there is none"""
        number = re.search(r"-?\d{1,9}", as_text(value)) # Nobody means more digits than that, and a number of any length would be slow to read
        return None if number is None else min(max(int(number.group()), self.shortest), self.longest)


def as_text(value: Any) -> str:
    """A field of an answer as text. '' for anything that is no text"""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return value.strip() if isinstance(value, str) else ""


def read_status(value: Any) -> str | None:
    text = re.sub(r"[^a-z ]", " ", as_text(value).casefold().replace("_", " "))
    text = re.sub(r"\s+", " ", text).strip()
    return text if text in (GOES_ON, ENDS) else None


def name_reader(names: list[str]) -> Callable[[Any], str | None]:
    """Finds which of these people a name in an answer means: by the full name, by a first name that only one of them has, or by somebody's only
    name with a family name added to it. If that finds nobody, the same without titles such as Jarl"""
    by_name = {clean_name(name): name for name in names}
    by_first_name: dict[str, list[str]] = {}
    for name in by_name.values():
        by_first_name.setdefault(clean_name(name).split(" ")[0], []).append(name)
    plain_names = [(clean_name(without_title(name)), name) for name in names]

    def read(value: Any) -> str | None:
        written = as_text(value)
        wanted, plain = clean_name(written), clean_name(without_title(written))
        if not wanted or wanted in by_name:
            return by_name.get(wanted)
        meant = (by_first_name.get(wanted) or [name for name in names if has_added_family_name(written, name)]
                 or [name for plain_name, name in plain_names if plain_name == plain]
                 or [name for plain_name, name in plain_names if plain_name.split(" ")[0] == plain]
                 or [name for name in names if has_added_family_name(without_title(written), without_title(name))])
        return meant[0] if len(meant) == 1 else None
    return read


def read_names_with_reasons(data: Any, names: list[str]) -> dict[str, str]:
    """A list in which every entry has a name and a reason, and which is usually empty. Language models write "nobody" in many ways: no field,
    null, an empty list or text, or an entry that says "none". None of these is the name of somebody, so all of them are left out

    Args:
        names: who can be in the list. Everybody else is left out as well
    """
    read_name = name_reader(names)
    found: dict[str, str] = {}
    for entry in data if isinstance(data, list) else [data]:
        name, reason = (read_name(entry.get("name")), as_text(entry.get("reason"))) if isinstance(entry, dict) else (read_name(entry), "")
        if name and name not in found:
            found[name] = "" if reason.casefold() in NO_TEXT else re.sub(r"\s+", " ", reason)
    return found


class VersionChecker:
    """The checks that World Stories and World Events both need"""

    def _check_form(self, data: Any, a_kind: str, form_fields: tuple[str, ...], told_in: str, drives: list[DriveText], main_person: str, find: Finder,
                    choice: PlayerChoice) -> tuple[dict[str, Any], list[Character], list[str]]:
        """The form of a new story or event, with its fields in the order of the form, as the judge sees it. Also returns the other people, and what is wrong

        Args:
            a_kind: "A story" or "An event"
            form_fields: every field that needs a text. The other people come after the field OTHERS_AFTER
            told_in: the one of them that tells what happens
            drives: none if the player had an idea. Then there is no field for it either
        """
        if not isinstance(data, dict):
            return {}, [], [f"{a_kind} does not have the fields that were asked for."]
        problems: list[str] = []
        name = as_text(data.get("title")) or a_kind
        fields: dict[str, Any] = {}
        if drives:
            drive = self.__read_drive(as_text(data.get("drive")), drives)
            if drive is None:
                problems.append(f"{name}: the drive must be one of {', '.join(drive.name for drive in drives)}.")
            fields["drive"] = drive.name if drive else ""
        others, people, other_problems = self.__check_others(data.get("others"), name, main_person, find)
        for field_name in form_fields:
            fields[field_name] = as_text(data.get(field_name))
            if field_name == OTHERS_AFTER:
                fields["others"] = others
        problems += [f"{name}: the field {field_name} is empty." for field_name in form_fields if not fields[field_name]]
        problems += other_problems
        problems += choice.problems_with(name, main_person, people, fields[told_in])
        return fields, people, problems

    @staticmethod
    def __read_drive(text: str, drives: list[DriveText]) -> DriveText | None:
        """"Pride", or "Pride: They cannot bear to look small." """
        wanted = clean_name(text).lstrip("- ")
        return next((drive for drive in drives if wanted == clean_name(drive.name)),
                    next((drive for drive in drives if re.match(rf"{re.escape(clean_name(drive.name))}\s*[:(-]", wanted)), None))

    def __check_others(self, data: Any, name: str, main_person: str, find: Finder) -> tuple[list[dict[str, str]], list[Character], list[str]]:
        others: list[dict[str, str]] = []
        people: list[Character] = []
        problems: list[str] = []
        for entry in data if isinstance(data, list) else []:
            if not isinstance(entry, dict) or not as_text(entry.get("name")):
                problems.append(f"{name}: one of the others has no name.")
                continue
            if clean_name(as_text(entry.get("name"))) == clean_name(main_person):
                continue # The main person is not one of the others
            found = find(as_text(entry.get("name")))
            if isinstance(found, tuple):
                problems.append(found[1].for_model(found[0]))
                continue
            if clean_name(found.name) == clean_name(main_person) or found.key in {person.key for person in people}:
                continue
            texts = {field_name: as_text(entry.get(field_name)) for field_name in OTHER_FIELDS[1:]}
            problems += [f"{name}: the field {field_name} of {found.name} is empty." for field_name, text in texts.items() if not text]
            others.append({"name": found.name, **texts})
            people.append(found)
        if not others and not problems:
            problems.append(f"{name}: nobody besides {main_person} takes part. There must be at least one other person.")
        return others, people, problems

    def check_verdict(self, data: Any, versions: list[Version], recheck: Callable[[dict[str, Any]], tuple[Version | None, list[str]]],
                      needed: Callable[[Version], list[str]], allowed: Callable[[Version], list[str]],
                      may_want: Callable[[Version], list[str]] | None = None, days: DaysAllowed | None = None) -> tuple[Verdict | None, list[str]]:
        """The answer of the judge.

        Args:
            versions: in the order in which the judge saw them
            recheck: the check the picked version has passed already, for the fixed one
            needed: whose memories a version must have
            allowed: whose memories a version can have. Entries for anybody else are ignored
            may_want: who can want to talk to the player after it. None if this is not asked. Nothing in this field makes an answer unusable
            days: how many days can pass until the next step. None if this is not asked. Nothing in this field makes an answer unusable either
        """
        if not isinstance(data, dict):
            return None, ["The answer must be one JSON object with the fields that were asked for."]
        problems = [f"The field {name} is missing." for name in JUDGE_FIELDS if name not in data]
        problems += ["The field why_best is empty."] if "why_best" in data and not as_text(data["why_best"]) else []
        number = re.search(r"\d+", as_text(data.get("best")))
        picked = versions[int(number.group()) - 1] if number and 1 <= int(number.group()) <= len(versions) else None
        if "best" in data and picked is None:
            problems.append(f"The field best must be the number of one of the versions, from 1 to {len(versions)}.")
        if picked is None:
            return None, problems

        fixed, changed, fix_problems = self.__apply_fixes(picked, data.get("fixed_version"), recheck)
        problems += fix_problems
        version = fixed or picked
        memories: dict[str, str] = {}
        read_name = name_reader(allowed(version))
        entries = data.get("memories")
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            name, text = read_name(entry.get("name")), re.sub(r"\s+", " ", as_text(entry.get("text"))).strip()
            if name and text and name not in memories:
                memories[name] = text
        if "memories" in data:
            problems += [f"The field memories has no text for {name}, who takes part in the version you picked." for name in needed(version) if name not in memories]
        if problems:
            return None, problems
        return Verdict(version, memories, as_text(data.get("why_best")), self.__read_pros_and_cons(data.get("pros_and_cons")),
                       [as_text(entry) for entry in data["problems"] if as_text(entry)] if isinstance(data["problems"], list) else [text for text in [as_text(data["problems"])] if text],
                       changed, read_names_with_reasons(data.get(WANTS_TO_TALK), may_want(version)) if may_want else {}, days.read(data.get(DAYS_UNTIL_NEXT)) if days else None), []

    def __apply_fixes(self, picked: Version, fixes: Any, recheck: Callable[[dict[str, Any]], tuple[Version | None, list[str]]]) \
            -> tuple[Version | None, dict[str, tuple[Any, Any]], list[str]]:
        """The picked version with the fields the judge changed. All others stay exactly as the writer wrote them"""
        if not fixes:
            return picked, {}, []
        if not isinstance(fixes, dict):
            return None, {}, ["The field fixed_version must be an object with the fields that you changed."]
        problems: list[str] = []
        fields = dict(picked.fields)
        for name, value in fixes.items():
            if name == STATUS or (name == "drive" and name not in fields):
                continue # Whether a story ends is up to the writer, an event has no status, and an idea of the player no drive. Not worth a second request
            if name not in fields:
                problems.append(f"The field {name} in fixed_version does not exist in the version you picked.")
            elif name == "drive" and clean_name(as_text(value)) != clean_name(fields["drive"]):
                problems.append("The drive must stay the same in fixed_version.")
            elif name == "people" and not self.__is_same_list(value, fields["people"]):
                problems.append("The people must stay the same in fixed_version.")
            elif name == "others" and not (isinstance(value, list) and all(isinstance(entry, dict) for entry in value)
                                           and self.__is_same_list([entry.get("name") for entry in value], [entry["name"] for entry in fields["others"]])):
                problems.append("The others must stay the same people in fixed_version.")
            elif name == "others":
                read_name = name_reader([entry["name"] for entry in fields[name]])
                texts = {read_name(entry.get("name")): {key: text for key, text in entry.items() if key in OTHER_FIELDS[1:] and as_text(text)} for entry in value}
                fields[name] = [{**entry, **texts[entry["name"]]} for entry in fields[name]]
            elif name not in ("drive", "people"):
                fields[name] = value
        if problems:
            return None, {}, problems
        fixed, recheck_problems = recheck(fields)
        if fixed is None:
            return None, {}, [f"The fixed version does not pass the checks. {problem}" for problem in recheck_problems]
        return fixed, {name: (picked.fields[name], value) for name, value in fixed.fields.items() if value != picked.fields[name]}, []

    @staticmethod
    def __is_same_list(names: Any, original: list[str]) -> bool:
        read_name = name_reader(original)
        return isinstance(names, list) and {read_name(name) for name in names} == set(original)

    @staticmethod
    def __read_pros_and_cons(data: Any) -> list[tuple[str, str, str]]:
        return [(as_text(entry.get("version")), as_text(entry.get("pros")), as_text(entry.get("cons"))) for entry in data if isinstance(entry, dict)] \
            if isinstance(data, list) else []


class StoryChecker(VersionChecker):
    def check_story(self, data: Any, drives: list[DriveText], main_person: str, find: Finder, choice: PlayerChoice = NOTHING_CHOSEN) -> tuple[Version | None, list[str]]:
        """One of the three new stories. Returns it, or the reasons why it is left out"""
        fields, people, problems = self._check_form(data, "A story", FORM_FIELDS, "first_step", drives, main_person, find, choice)
        return (None, problems) if problems else (Version(fields, people), [])

    def check_step(self, data: Any, step_number: int, is_last: bool, find: Finder) -> tuple[Version | None, list[str]]:
        """One of the three versions of a step"""
        if not isinstance(data, dict):
            return None, ["A version does not have the fields that were asked for."]
        problems: list[str] = []
        fields: dict[str, Any] = {name: as_text(data.get(name)) for name in ("why_now", "what_happens")}
        problems += [f"The field {name} is empty." for name, text in fields.items() if not text]
        status = read_status(data.get(STATUS))
        if status is None:
            problems.append(f'The field {STATUS} must be "{GOES_ON}" or "{ENDS}".')
        elif is_last and status == GOES_ON:
            problems.append(f"Step {step_number} is the last possible step, but the story goes on in this version. It must end with this step, "
                            f'so {STATUS} must be "{ENDS}".')
        people: list[Character] = []
        names = data.get("people")
        for entry in names if isinstance(names, list) else []:
            name = as_text(entry.get("name")) if isinstance(entry, dict) else as_text(entry)
            if not name:
                continue
            found = find(name)
            if isinstance(found, tuple):
                problems.append(found[1].for_model(found[0]))
            elif found.key not in {person.key for person in people}:
                people.append(found)
        if not people and not problems:
            problems.append("The field people is empty. At least one person must take part.")
        fields.update(story_status=status, people=[person.name for person in people])
        return (None, problems) if problems else (Version(fields, people), [])
