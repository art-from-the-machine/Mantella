"""Creates an event: the writer invents three versions, the judge picks the best one, fixes it, and writes what everybody remembers.

Nothing is saved before the judge has picked a version, so a request that fails changes nothing.
"""
import random
from dataclasses import dataclass
from typing import Callable

from src.config.config_loader import ConfigLoader
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_events.event import Event
from src.world_events.event_checker import STATUS, EventChecker
from src.world_events.event_context import EventBios, EventContext
from src.world_events.event_store import EventRecord, EventStore
from src.world_events.event_texts import EVENT_FORMAT, EVENT_JUDGE_FORMAT, event_task
from src.world_stories.story import DriveText, MemoryEntry, OtherPerson, PersonRef
from src.world_stories.story_checker import Verdict, Version
from src.world_stories.story_judge import VersionJudge
from src.world_stories.story_people import Character
from src.world_stories.story_requests import RequestCancelled, RequestTexts, StoryClient, StoryRequest, StoryRequestFailed
from src.world_stories.story_teller import Beginning, Ticket, without
from src.world_stories.story_texts import NOBODY, drives_text
from src.world_stories.story_writer import Describe, FinderFor, VersionWriter

log = get_topic_logger(LogTopic.WORLD_EVENTS)

EVENT_PROMPT = "world_events_creation_prompt"
EVENT_JUDGE_PROMPT = "world_events_judge_prompt"
WORLD_EVENTS = RequestTexts("World Events", "event", "events", "35,000", log)


@dataclass
class EventTask:
    main: Character
    others: list[Character]
    drives: list[DriveText]
    unavailable: list[str]
    player_name: str
    most_people: int


class EventWriter(VersionWriter):
    """Invents three versions of an event, one for each drive"""
    NAME = "World Events Writer"
    TEXTS = WORLD_EVENTS

    def __init__(self, config: ConfigLoader, client: StoryClient | None, language: str, checker: EventChecker):
        self.__config = config
        self.__client = client
        self.__language = language
        self.__checker = checker

    def invent(self, task: EventTask, describe: Describe, finder_for: FinderFor, is_cancelled: Callable[[], bool]) -> list[Version]:
        """The events that passed the checks, at least one. Raises StoryRequestFailed if there is none"""
        request = StoryRequest(self.__config, self.__client, self.NAME, EVENT_PROMPT, self.__config.world_events_creation_prompt, EVENT_FORMAT, self.__language, self.TEXTS)
        values = {"player_name": task.player_name, "main_person": task.main.name, "most_people": str(task.most_people),
                  "unavailable_people": ", ".join(task.unavailable) or NOBODY, "language": self.__language}

        def build(others: list[Character]) -> str:
            return request.build(values, {"drives": drives_text(task.drives), "main_person_bio": describe(task.main), "people": self._describe_all(others, describe)})

        prompt, others = self._fit(request, build, task.others)
        find = finder_for([task.main, *others])
        return request.ask(prompt, lambda data: self._read(data, "events", lambda entry: self.__checker.check_event(entry, task.drives, task.main.name, find),
                                                            lambda version: version.fields["drive"]), is_cancelled)


class EventJudge(VersionJudge):
    """Picks one of the versions, fixes it, and writes what everybody in it remembers"""
    NAME = "World Events Judge"
    TEXTS = WORLD_EVENTS
    PROMPT = EVENT_JUDGE_PROMPT
    FORMAT = EVENT_JUDGE_FORMAT

    def __init__(self, config: ConfigLoader, client: StoryClient | None, language: str, checker: EventChecker, rng: random.Random):
        super().__init__(config, client, language, checker, rng)
        self.__checker = checker

    def pick(self, task: EventTask, versions: list[Version], describe: Describe, finder_for: FinderFor, is_cancelled: Callable[[], bool]) -> Verdict:
        people = self._with_everybody([task.main], versions) # Those who were suggested but not used are left out
        find = finder_for(people)

        def everybody(version: Version) -> list[str]:
            return [task.main.name, *(person.name for person in version.people)]
        return self._pick({"task": event_task(task.main.name)}, versions, people, describe,
                          lambda fields: self.__checker.check_event(fields, task.drives, task.main.name, find), everybody, everybody, is_cancelled)


class EventTeller:
    def __init__(self, get_context: Callable[[], EventContext]):
        self.__get_context = get_context
        self.__checker = EventChecker()

    def create(self, store: EventStore, beginning: Beginning, is_by_itself: bool = False) -> Event:
        """Invents an event. Raises StoryRequestFailed if nothing came of it

        Args:
            is_by_itself: Mantella starts it, so it counts for Most New Events per Day
        """
        context = self.__get_context()
        with store.reading() as record:
            replaced = self.__replaced(record, beginning)
            ticket = Ticket.of(record, replaced)
            player_name = record.player_name
            people = context.people_for(record, store, is_by_itself, day=self.day_of(record, replaced))
        bios = EventBios(context, store, people, beginning.replaces)
        task = EventTask(beginning.main, beginning.others, beginning.drives, without([beginning.main, *beginning.others], people.unavailable_names(beginning.hold, beginning.replaces)),
                         player_name, context.settings.people_suggested)
        writer = EventWriter(context.config, context.writer_client(), context.language, self.__checker)
        judge = EventJudge(context.config, context.judge_client(), context.language, self.__checker, context.rng)
        finder_for = context.finder_for(people, beginning.replaces)
        is_cancelled = ticket.cancel_check(store)
        log.info(beginning.describe("an event"))
        versions = writer.invent(task, bios.describe, finder_for, is_cancelled)
        verdict = judge.pick(task, versions, bios.describe, finder_for, is_cancelled)
        with store.changing() as record:
            if not ticket.is_valid(record):
                raise RequestCancelled("The event has changed in the meantime.")
            return self.__save(store, record, beginning, verdict, is_by_itself)

    @staticmethod
    def day_of(record: EventRecord, replaced: Event | None) -> int:
        """An event happens today. One that is written again while it waits for its day keeps that day"""
        today = record.current_day or 0
        return max(replaced.day, today) if replaced and replaced.is_waiting else today

    @staticmethod
    def __replaced(record: EventRecord, beginning: Beginning) -> Event | None:
        if beginning.replaces is None:
            return None
        event = record.item(beginning.replaces)
        if event is None:
            raise RequestCancelled("The event no longer exists.")
        return event

    def __save(self, store: EventStore, record: EventRecord, beginning: Beginning, verdict: Verdict, is_by_itself: bool) -> Event:
        context = self.__get_context()
        settings = context.settings
        old, today, now = self.__replaced(record, beginning), record.current_day or 0, context.now()
        day = self.day_of(record, old)
        everybody = [beginning.main, *verdict.version.people]
        self.__check_nobody_is_in_two(record, [character.person for character in everybody], day, beginning.replaces)
        fields, outcomes = verdict.version.fields, context.quest_outcomes(store)
        drive = next(drive for drive in beginning.drives if drive.name == fields["drive"])
        event = Event(
            number=old.number if old else record.next_number, title=fields["title"], main=beginning.main.person, drive=drive, just_happened=fields["just_happened"],
            goal=fields["goal"], reason=fields["reason"], loses_if_fails=fields["loses_if_fails"], obstacle=fields["obstacle"], why_no_easy_way_out=fields["why_no_easy_way_out"],
            others=[OtherPerson(character.person, other["wants"], other["part_in_story"]) for character, other in zip(verdict.version.people, fields["others"])],
            what_happens=fields["what_happens"], hold=beginning.hold, day=day, free_day=day + context.rng.randint(settings.shortest, settings.longest), status=fields[STATUS],
            memories=[MemoryEntry(character.person, verdict.memories[character.name]) for character in everybody],
            quest_outcomes={character.key: context.outcomes_of(character, outcomes) for character in everybody}, created_at=now,
            suggested=[character.person for character in beginning.others], drives_drawn=beginning.drives, tag=beginning.tag,
            is_waiting=day > today, hidden_at=now if day > today else 0, version=old.version + 1 if old else 1)
        if old:
            for entry in old.memories:
                record.forget_entry(old, entry)
            record.events[record.events.index(old)] = event
        else:
            record.next_number += 1
            record.events.append(event)
            if is_by_itself:
                if record.new_events_day != today:
                    record.new_events_day, record.new_events = today, 0
                record.new_events += 1
        record.drives_used.append(drive.id)
        log.debug(f"Day {day}: {event.title} ({event.status}). {event.main.name}: {event.goal}\n{event.what_happens}")
        return event

    @staticmethod
    def __check_nobody_is_in_two(record: EventRecord, persons: list[PersonRef], day: int, except_event: int | None) -> None:
        """While the event was being written, a new day may have come, or somebody may have been added to another event by hand"""
        for event in record.events:
            if event.number == except_event or event.day != day:
                continue
            for person in persons:
                if any(person.is_same(other) for other in event.people()):
                    raise StoryRequestFailed(f"{person.name} has become part of another event on the same day in the meantime: {event.title}.")
