"""The judge: picks the best version, fixes what does not make sense in it, and writes what each person remembers of it"""
import random
from typing import Callable, Collection

from src.config.config_loader import ConfigLoader
from src.world_stories.player_choice import PLAYER_IDEA
from src.world_stories.story_checker import DaysAllowed, StoryChecker, Verdict, Version, VersionChecker
from src.world_stories.story_people import Character
from src.world_stories.story_requests import JUDGING, WORLD_STORIES, RequestTooLong, StoryClient, StoryRequest
from src.world_stories.story_texts import NOTHING_YET, creation_task, step_task, story_so_far_text, versions_text
from src.world_stories.story_writer import CreationTask, Describe, FinderFor, NewTask, StepTask

JUDGE = "World Stories Judge"
NEW_STORY = "new_story" # The condition of the prompt and of its answer format


class VersionJudge:
    """What the judges of World Stories and World Events have in common: picking one of the versions, in random order"""
    NAME = JUDGE
    TEXTS = WORLD_STORIES
    PROMPT = JUDGING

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

    @staticmethod
    def _idea_condition(task: NewTask) -> set[str]:
        """The judge gets the idea of the player, but not whom they selected: the versions were already checked for that"""
        return {PLAYER_IDEA} & task.choice.conditions

    def _pick(self, texts: dict[str, str], versions: list[Version], people: list[Character], describe: Describe, recheck, needed, allowed,
              is_cancelled: Callable[[], bool], player_name: str, may_want=None, days: DaysAllowed | None = None, conditions: Collection[str] = (),
              shown_apart: tuple[str, Describe] | None = None) -> Verdict:
        """
        Args:
            texts: the variables of the prompt besides the versions and the people
            recheck, needed, allowed, may_want, days: see check_verdict
            conditions: the conditions of the prompt that are true
            shown_apart: the variable that has some of the memories, and how people are described if the prompt has it
        """
        # In random order, as language models tend to prefer the first one in a list
        shuffled = self.__rng.sample(versions, len(versions))
        values = {"language": self.__language, "player_name": player_name}
        if days:
            values |= {"shortest": str(days.shortest), "longest": str(days.longest)}
        request = StoryRequest(self.__config, self.__client, self.NAME, self.PROMPT, values, conditions, self.TEXTS)
        if shown_apart and request.has(shown_apart[0]):
            describe = shown_apart[1]
        prompt = request.build({**texts, "versions": versions_text([version.fields for version in shuffled]), "people": "\n\n".join(describe(person) for person in people)})
        if not request.fits(prompt):
            raise RequestTooLong(f"The bios and memories of the people in this {self.TEXTS.subject} are too long for the {self.NAME}. Choose a model that can read more, or give it a higher token limit.")
        verdict = request.ask(prompt, lambda data: self.__checker.check_verdict(data, shuffled, recheck, needed, allowed, may_want, days), is_cancelled)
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
        return self._pick({"task": creation_task(task.main.name), "story_so_far": NOTHING_YET, "idea": task.choice.idea}, versions, people, describe,
                          lambda fields: self.__checker.check_story(fields, task.drives, task.main.name, find, task.choice),
                          # Some people of a new story only appear later, so they can have an entry, but need none. Whoever the player selected takes part in the first step
                          lambda version: [task.main.name, *task.choice.names],
                          everybody, is_cancelled, task.player_name, everybody, DaysAllowed(task.shortest, task.longest), {NEW_STORY} | self._idea_condition(task))

    def pick_step(self, task: StepTask, versions: list[Version], describe: Describe, describe_without_new: Describe, finder_for: FinderFor,
                  is_cancelled: Callable[[], bool]) -> Verdict:
        """
        Args:
            describe_without_new: without the memories that stand in task.changes
        """
        people = self._with_everybody(task.people, versions)
        find = finder_for(people)
        so_far = story_so_far_text(task.story, task.steps, task.changes, task.player_name)

        def takes_part(version: Version) -> list[str]:
            return [person.name for person in version.people]

        def in_story(version: Version) -> list[str]: # Also somebody from the story who has no part in this step
            return list(dict.fromkeys([*takes_part(version), *(person.name for person in task.people)]))
        return self._pick({"task": step_task(task.step_number, task.this_day, task.days_since, task.result_sentence), "story_so_far": so_far}, versions, people, describe,
                          lambda fields: self.__checker.check_step(fields, task.step_number, task.is_last, find),
                          takes_part, takes_part, is_cancelled, task.player_name, in_story, DaysAllowed(task.shortest, task.longest),
                          shown_apart=("story_so_far", describe_without_new))
