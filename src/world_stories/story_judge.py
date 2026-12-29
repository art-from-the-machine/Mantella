"""The judge: picks the best version, fixes what does not make sense in it, and writes what each person remembers of it"""
import random
import re
from typing import Callable

from src.config.config_loader import ConfigLoader
from src.world_stories.story_checker import StoryChecker, Verdict, Version, VersionChecker
from src.world_stories.story_people import Character
from src.world_stories.story_requests import JUDGE_PROMPT, WORLD_STORIES, RequestTooLong, StoryClient, StoryRequest
from src.world_stories.story_texts import JUDGE_FORMAT, NOTHING_YET, creation_task, step_task, story_so_far_text, versions_text
from src.world_stories.story_writer import CreationTask, Describe, FinderFor, StepTask

JUDGE = "World Stories Judge"


class VersionJudge:
    """What the judges of World Stories and World Events have in common: picking one of the versions, in random order"""
    NAME = JUDGE
    TEXTS = WORLD_STORIES
    PROMPT = JUDGE_PROMPT
    FORMAT = JUDGE_FORMAT

    def __init__(self, config: ConfigLoader, client: StoryClient | None, language: str, checker: VersionChecker, rng: random.Random):
        self.__config = config
        self.__client = client
        self.__language = language
        self.__checker = checker
        self.__rng = rng

    @staticmethod
    def _with_everybody(people: list[Character], versions: list[Version]) -> list[Character]:
        """Also those the writer brought in without having read their bio"""
        found = {person.key: person for person in people}
        for version in versions:
            for person in version.people:
                found.setdefault(person.key, person)
        return list(found.values())

    def _pick(self, texts: dict[str, str], versions: list[Version], people: list[Character], describe: Describe, recheck, needed, allowed,
              is_cancelled: Callable[[], bool], may_want=None, player_name: str | None = None) -> Verdict:
        """
        Args:
            texts: the variables of the prompt besides the versions and the people
            recheck, needed, allowed, may_want: see check_verdict
            player_name: None if the judge is told nothing about the player
        """
        # In random order, as language models tend to prefer the first one in a list
        shuffled = self.__rng.sample(versions, len(versions))
        request = StoryRequest(self.__config, self.__client, self.NAME, self.PROMPT, getattr(self.__config, self.PROMPT), self.FORMAT, self.__language, self.TEXTS, player_name or "")
        prompt = request.build({"language": self.__language, **({} if player_name is None else {"player_name": player_name})}, {
            **texts, "versions": versions_text([version.fields for version in shuffled]),
            "people": "\n\n".join(describe(person) for person in people)})
        if not request.fits(prompt):
            raise RequestTooLong(f"The bios and memories of the people in this {self.TEXTS.subject} are too long for the {self.NAME}. Choose a model that can read more, or give it a higher token limit.")
        verdict = request.ask(prompt, lambda data: self.__checker.check_verdict(data, shuffled, recheck, needed, allowed, may_want), is_cancelled)
        self.__log(verdict)
        return verdict

    @classmethod
    def __log(cls, verdict: Verdict) -> None:
        log = cls.TEXTS.log
        for number, pros, cons in verdict.pros_and_cons:
            log.debug(f"Version {number}. Pros: {pros} Cons: {cons}")
        log.debug(f"Why the judge picked this one: {verdict.why_best}")
        for problem in verdict.problems:
            log.debug(f"What the judge fixed: {problem}")
        for name, reason in verdict.wants_to_talk.items():
            log.debug(f"{name} wants to talk to the player: {reason}")
        for name, (before, after) in verdict.fixed_fields.items():
            log.debug(f"The field {name} before the fix: {before}\nThe field {name} after the fix: {after}")


class StoryJudge(VersionJudge):
    def __init__(self, config: ConfigLoader, client: StoryClient | None, language: str, checker: StoryChecker, rng: random.Random):
        super().__init__(config, client, language, checker, rng)
        self.__checker = checker

    def pick_story(self, task: CreationTask, versions: list[Version], describe: Describe, finder_for: FinderFor, is_cancelled: Callable[[], bool]) -> Verdict:
        people = self._with_everybody([task.main], versions) # Those who were suggested but not used are left out
        find = finder_for(people)

        def everybody(version: Version) -> list[str]:
            return [task.main.name, *(person.name for person in version.people)]
        return self._pick({"task": creation_task(task.main.name), "story_so_far": NOTHING_YET}, versions, people, describe,
                          lambda fields: self.__checker.check_story(fields, task.drives, task.main.name, find),
                          lambda version: [task.main.name], # Some people of a new story only appear later, so the others can have an entry, but need none
                          everybody, is_cancelled, everybody, task.player_name)

    def pick_step(self, task: StepTask, versions: list[Version], describe: Describe, finder_for: FinderFor, is_cancelled: Callable[[], bool]) -> Verdict:
        people = self._with_everybody(task.people, versions)
        find = finder_for(people)
        so_far = story_so_far_text(task.story, task.steps, re.sub(r"^## ", "### ", task.changes, flags=re.MULTILINE), task.player_name)

        def takes_part(version: Version) -> list[str]:
            return [person.name for person in version.people]

        def in_story(version: Version) -> list[str]: # Also somebody from the story who has no part in this step
            return list(dict.fromkeys([*takes_part(version), *(person.name for person in task.people)]))
        return self._pick({"task": step_task(task.step_number, task.this_day, task.days_since, task.result_sentence), "story_so_far": so_far}, versions, people, describe,
                          lambda fields: self.__checker.check_step(fields, task.step_number, task.is_last, find),
                          takes_part, takes_part, is_cancelled, in_story, task.player_name)
