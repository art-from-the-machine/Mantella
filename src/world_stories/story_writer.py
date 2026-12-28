"""The writer: invents three versions of a new story, or of the next step of a story"""
from dataclasses import dataclass
from typing import Any, Callable

from src.config.config_loader import ConfigLoader
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_stories.story import DriveText, Story, StoryStep
from src.world_stories.story_checker import Finder, StoryChecker, Version
from src.world_stories.story_people import Character
from src.world_stories.story_requests import CREATION_PROMPT, STEP_PROMPT, RequestTooLong, StoryClient, StoryRequest
from src.world_stories.story_texts import CREATION_FORMAT, ENDING_SENTENCE, NOBODY, STEP_FORMAT, drives_text, form_text, steps_text

log = get_topic_logger(LogTopic.WORLD_STORIES)

WRITER = "World Stories Writer"
Describe = Callable[[Character], str] # A person as the requests show them: name, bio and memories
FinderFor = Callable[[list[Character]], Finder] # Shortened names are looked up among the people whose bios were sent


@dataclass
class CreationTask:
    main: Character
    others: list[Character]
    drives: list[DriveText]
    unavailable: list[str]
    player_name: str
    most_people: int
    shortest: int
    longest: int


@dataclass
class StepTask:
    story: Story
    steps: list[StoryStep] # The steps so far. Fewer than the story has if a step is written again
    step_number: int
    last_step: int
    this_day: int
    result_sentence: str # '' for the last possible step
    changes: str # Who has died or is traveling with the player
    people: list[Character] # Everybody who has been part of the story so far
    possible_new: list[Character] # Those the story mentions, then those who were drawn
    unavailable: list[str]
    player_name: str

    @property
    def is_last(self) -> bool:
        return self.step_number >= self.last_step

    @property
    def last_day(self) -> int:
        return self.steps[-1].day

    @property
    def days_since(self) -> int:
        return max(0, self.this_day - self.last_day)


class StoryWriter:
    def __init__(self, config: ConfigLoader, client: StoryClient | None, language: str, checker: StoryChecker):
        self.__config = config
        self.__client = client
        self.__language = language
        self.__checker = checker

    def invent_stories(self, task: CreationTask, describe: Describe, finder_for: FinderFor, is_cancelled: Callable[[], bool]) -> list[Version]:
        """The stories that passed the checks, at least one. Raises StoryRequestFailed if there is none"""
        request = StoryRequest(self.__config, self.__client, WRITER, CREATION_PROMPT, self.__config.world_stories_creation_prompt, CREATION_FORMAT, self.__language)
        values = {
            "player_name": task.player_name, "main_person": task.main.name, "most_people": str(task.most_people),
            "unavailable_people": ", ".join(task.unavailable) or NOBODY, "shortest": str(task.shortest), "longest": str(task.longest), "language": self.__language,
        }

        def build(others: list[Character]) -> str:
            return request.build(values, {"drives": drives_text(task.drives), "main_person_bio": describe(task.main), "people": self.__describe_all(others, describe)})

        prompt, others = self.__fit(request, build, task.others)
        find = finder_for([task.main, *others])
        return request.ask(prompt, lambda data: self.__read(data, "stories", lambda entry: self.__checker.check_story(entry, task.drives, task.main.name, find),
                                                            lambda version: version.fields["drive"]), is_cancelled)

    def invent_steps(self, task: StepTask, describe: Describe, finder_for: FinderFor, is_cancelled: Callable[[], bool]) -> list[Version]:
        """The versions of the next step that passed the checks, at least one"""
        request = StoryRequest(self.__config, self.__client, WRITER, STEP_PROMPT, self.__config.world_stories_step_prompt, STEP_FORMAT, self.__language)
        values = {
            "player_name": task.player_name, "step_number": str(task.step_number), "last_step": str(task.last_step), "last_day": str(task.last_day),
            "this_day": str(task.this_day), "days_since": str(task.days_since), "result": task.result_sentence or ENDING_SENTENCE,
            "unavailable_people": ", ".join(task.unavailable) or NOBODY, "language": self.__language,
        }

        def build(possible_new: list[Character]) -> str:
            return request.build(values, {"story": form_text(task.story), "steps": steps_text(task.steps), "changes": task.changes,
                                          "people": self.__describe_all(task.people, describe), "possible_new_people": self.__describe_all(possible_new, describe)})

        prompt, possible_new = self.__fit(request, build, task.possible_new)
        find = finder_for([*task.people, *possible_new])
        return request.ask(prompt, lambda data: self.__read(data, "versions", lambda entry: self.__checker.check_step(entry, task.step_number, task.is_last, find)), is_cancelled)

    @staticmethod
    def __describe_all(people: list[Character], describe: Describe) -> str:
        return "\n\n".join(describe(person) for person in people) or "Nobody."

    @staticmethod
    def __fit(request: StoryRequest, build: Callable[[list[Character]], str], suggested: list[Character]) -> tuple[str, list[Character]]:
        """Leaves out people who are only suggested, the last ones first, until the request fits the model. Never somebody who is part of the story"""
        kept = list(suggested)
        while True:
            prompt = build(kept)
            if request.fits(prompt):
                if len(kept) < len(suggested):
                    log.info(f"The request was too long for the {WRITER}, so {', '.join(person.name for person in suggested[len(kept):])} "
                             f"{'was' if len(suggested) - len(kept) == 1 else 'were'} not suggested")
                return prompt, kept
            if not kept:
                raise RequestTooLong(f"The bios and memories of the people in this story are too long for the {WRITER}. Choose a model that can read more, or give it a higher token limit.")
            kept.pop()

    @staticmethod
    def __read(data: Any, list_name: str, check: Callable[[Any], tuple[Version | None, list[str]]],
               unique: Callable[[Version], str] | None = None) -> tuple[list[Version] | None, list[str]]:
        """Checks each version by itself. Those that don't pass are left out

        Args:
            unique: something only one version may have, the drive of a new story
        """
        entries = data.get(list_name) if isinstance(data, dict) else None
        if not isinstance(entries, list) or not entries:
            return None, [f'The answer must have a list called "{list_name}" with three entries.']
        versions: list[Version] = []
        reasons: list[str] = []
        for entry in entries:
            version, problems = check(entry)
            if version is not None and unique and unique(version) in {unique(other) for other in versions}:
                version, problems = None, [f"There are two stories for the drive {unique(version)}. Write one story for each of the three drives."]
            if version is None:
                log.debug(f"One of the three versions was left out: {' '.join(problems)}")
                reasons += problems
            else:
                versions.append(version)
        return (versions, []) if versions else (None, list(dict.fromkeys(reasons)))
