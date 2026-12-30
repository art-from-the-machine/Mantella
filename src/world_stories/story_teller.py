"""Creates a story and writes its steps: collects what the writer needs, lets the judge pick, and saves the result.

Nothing is saved before the judge has picked a version, so a request that fails changes nothing.
"""
from dataclasses import dataclass
from typing import Any, Callable

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_stories.player_talks import how_waiting_ends
from src.world_stories.player_choice import NOTHING_CHOSEN, PlayerChoice
from src.world_stories.story import SKIPPED, DriveText, MemoryEntry, OtherPerson, PersonRef, Story, StoryStep, WaitsForPlayer, WantsToTalk
from src.world_stories.story_checker import StoryChecker, Verdict, Version
from src.world_stories.story_context import StoryBios, StoryContext
from src.world_stories.story_judge import StoryJudge
from src.world_stories.story_keeper import names_with
from src.world_stories.story_people import HOLD_NAMES, Character, Problem, StoryPeople
from src.world_stories.story_requests import RequestCancelled, StoryRequestFailed
from src.world_stories.story_store import Record, StoryStore, WorldRecord, WorldStore
from src.world_stories.story_texts import changes_text, since_last_step_text, waited_in_vain_text
from src.world_stories.story_writer import CreationTask, StepTask, StoryWriter

log = get_topic_logger(LogTopic.WORLD_STORIES)


@dataclass
class Beginning:
    """What Mantella has drawn for a new story, or for an event, and what the player chose"""
    main: Character
    others: list[Character] # Who is suggested, besides those the player selected
    hold: str # Where the people who can join later live
    drives: list[DriveText] # None if the player had an idea
    tag: str | None = "" # The one everybody who is suggested shares with the main person. '' if they come from the whole hold, None if not known any more
    replaces: int | None = None # The number of a story that is invented again from its first step, or of an event, with the same people
    choice: PlayerChoice = NOTHING_CHOSEN

    @property
    def people(self) -> list[Character]:
        """Everybody the request says something about"""
        return [self.main, *self.choice.people, *self.others]

    def drive_of(self, version: Version) -> DriveText:
        """The drive of the version that was picked. An empty one if the player had an idea"""
        return next((drive for drive in self.drives if drive.name == version.fields["drive"]), DriveText("", "", ""))

    def describe(self, a_kind: str) -> str:
        """For the log"""
        if self.replaces is not None:
            tag = "no new one, the same people as before"
        elif not self.choice.may_others_join:
            tag = "none, as only the selected people take part"
        else:
            tag = self.tag or f"{self.hold} (the whole hold, as {self.main.name} shares no tag for a place or group with anybody)"
        selected = f"Selected: {', '.join(self.choice.names)}. " if self.choice.people else ""
        beginning = f"Your idea: {self.choice.idea}" if self.choice.idea else f"Drives: {', '.join(drive.name for drive in self.drives)}"
        return (f"Inventing {a_kind} about {self.main.name}. Hold: {HOLD_NAMES.get(self.hold, 'unknown')}. Tag: {tag}. "
                f"{selected}Suggested: {', '.join(person.name for person in self.others) or 'nobody'}. {beginning}")


@dataclass(frozen=True)
class Ticket:
    """What the playthrough looked like when a request was sent. The answer is only used if it still looks like this"""
    times_gone_back: int
    number: int | None = None
    version: int = 0

    @staticmethod
    def of(record: WorldRecord, item: Any) -> "Ticket":
        """item: the story or event that is changed by the answer, None for a new one"""
        return Ticket(record.times_gone_back, item.number if item else None, item.version if item else 0)

    def is_valid(self, record: WorldRecord) -> bool:
        if record.times_gone_back != self.times_gone_back:
            return False
        item = record.item(self.number) if self.number is not None else None
        return self.number is None or (item is not None and item.version == self.version)

    def cancel_check(self, store: WorldStore) -> Callable[[], bool]:
        def is_cancelled() -> bool:
            with store.reading() as record:
                return not self.is_valid(record)
        return is_cancelled


def without(people: list[Character], names: list[str]) -> list[str]:
    return [name for name in names if name not in {person.name for person in people}]


class StoryTeller:
    def __init__(self, get_context: Callable[[], StoryContext], can_anybody_talk: Callable[[StoryStore], bool]):
        """
        Args:
            can_anybody_talk: whether people from a story can come to the player in this playthrough. If not, nobody wants to
        """
        self.__get_context = get_context
        self.__can_anybody_talk = can_anybody_talk
        self.__checker = StoryChecker()

    # --- A new story ---

    def create(self, store: StoryStore, new_story: Beginning, is_by_itself: bool = False) -> Story:
        """Invents a story with its first step. Raises StoryRequestFailed if nothing came of it

        Args:
            is_by_itself: Mantella starts it, so it counts for Most New Stories per Day
        """
        context = self.__get_context()
        settings, asked_at = context.settings, context.now()
        with store.reading() as record:
            replaced = record.story(new_story.replaces) if new_story.replaces is not None else None
            ticket = Ticket.of(record, replaced)
            player_name = record.player_name
        people = context.people(store, is_by_itself)
        bios = StoryBios(context, store, people, replaced)
        task = CreationTask(new_story.main, new_story.choice, new_story.others, new_story.drives,
                            without(new_story.people, people.unavailable_names(new_story.hold, new_story.replaces)), player_name, settings.people_for_new_story, settings.shortest, settings.longest)
        writer, judge = self.__writer_and_judge()
        finder_for = context.finder_for(people, new_story.replaces)
        is_cancelled = ticket.cancel_check(store)
        log.info(new_story.describe("a story"))
        versions = writer.invent_stories(task, bios.describe, finder_for, is_cancelled)
        verdict = judge.pick_story(task, versions, bios.describe, finder_for, is_cancelled)
        with store.changing() as record:
            self.__check_still_wanted(record, ticket)
            return self.__save_story(store, record, new_story, verdict, is_by_itself, asked_at)

    def __save_story(self, store: StoryStore, record: Record, new_story: Beginning, verdict: Verdict, is_by_itself: bool, asked_at: int) -> Story:
        context = self.__get_context()
        settings = context.settings
        fields, now, today = verdict.version.fields, context.now(), record.current_day or 0
        self.__check_nobody_is_in_two(record, [new_story.main.person, *(person.person for person in verdict.version.people)], new_story.replaces)
        old = record.story(new_story.replaces) if new_story.replaces is not None else None
        day = max(old.steps[0].day, today) if old and old.steps and old.steps[0].is_waiting else today
        is_ahead = bool(old and old.steps and old.steps[0].is_written_ahead)
        drive, choice = new_story.drive_of(verdict.version), new_story.choice
        step = self.__make_step(store, record, fields["first_step"], fields["just_happened"], verdict, [new_story.main, *verdict.version.people], day, today, is_ahead)
        step.known_until = asked_at
        story = Story(
            number=old.number if old else record.next_number, title=fields["title"], main=new_story.main.person, drive=drive, just_happened=fields["just_happened"],
            goal=fields["goal"], reason=fields["reason"], loses_if_fails=fields["loses_if_fails"], obstacle=fields["obstacle"],
            why_no_easy_way_out=fields["why_no_easy_way_out"],
            others=[OtherPerson(person.person, other["wants"], other["part_in_story"]) for person, other in zip(verdict.version.people, fields["others"])],
            steps=[step], hold=new_story.hold, last_step=old.last_step if old else settings.most_steps, created_at=now,
            next_step_day=day + self.__days_until_next(verdict),
            suggested=[person.person for person in new_story.others], drives_drawn=new_story.drives, tag=new_story.tag,
            idea=choice.idea, selected=[person.person for person in choice.people], may_others_join=choice.may_others_join, version=old.version + 1 if old else 1)
        if old:
            record.forget_steps(old)
            record.stories[record.stories.index(old)] = story
        else:
            record.next_number += 1
            record.stories.append(story)
            if is_by_itself:
                if record.new_stories_day != today:
                    record.new_stories_day, record.new_stories = today, 0
                record.new_stories += 1
        if drive.id:
            record.drives_used.append(drive.id)
        log.debug(f"Day {day}: {story.title} has begun. {story.main.name}: {story.goal}\nStep 1: {step.what_happens}")
        return story

    # --- The next step ---

    def write_step(self, store: StoryStore, number: int, offered: list[Character] | None = None, is_ahead: bool = False, replaces_step: int | None = None,
                   is_by_itself: bool = False) -> Story:
        """Writes the next step of a story. Raises StoryRequestFailed if nothing came of it

        Args:
            offered: people from the hold in the order in which they were drawn, if the game was asked about them. Otherwise, they are drawn now
            is_ahead: for Write to the End. The step happens on the day that was drawn for it, and not today
            replaces_step: writes this step again. It and all later ones are only deleted when the new one is there
            is_by_itself: in the check of a day, so nobody joins who is in a conversation
        """
        context = self.__get_context()
        settings, asked_at = context.settings, context.now()
        with store.reading() as record:
            original = record.story(number)
            if original is None:
                raise RequestCancelled("The story no longer exists.")
            story = Story.from_dict(original.to_dict()) # Stays as it is now while the language models are writing
            ticket = Ticket.of(record, story)
            player_name, today = record.player_name, record.current_day or 0
        kept = len(story.steps) if replaces_step is None else replaces_step - 1
        steps, step_number = story.steps[:kept], kept + 1
        replaced = story.steps[kept] if replaces_step is not None else None
        last_step = step_number if story.ends_next and replaced is None else max(story.last_step, step_number)
        result = None if step_number >= last_step else context.dice.roll([step.result_id for step in steps])
        is_on_its_own_day = is_ahead or (replaced is not None and replaced.is_waiting)
        this_day = max(replaced.day if replaced else story.next_step_day, today) if is_on_its_own_day else today

        people = context.people(store, is_by_itself)
        members = story.people(kept)
        in_story = [character for character in (people.find(person) for person in members) if character]
        mentioned = people.who_can(people.mentioned_in([text for text in self.__texts_until(story, kept)], story.hold, members), except_story=number)
        drawn = offered if offered is not None else people.draw_for_step(story, [], context.rng)
        drawn = people.who_can([character for character in drawn if character.key not in {person.key for person in [*mentioned, *in_story]}], settings.people_for_step, number)
        gone = names_with(people, members, Problem.NOT_IN_GAME) + [person.name for person in members if people.is_left_out(person) or people.find(person) is None]
        dead, followers = names_with(people, members, Problem.DEAD), names_with(people, members, Problem.FOLLOWER)
        # Somebody who has died or travels with the player since then was not looking for them all the time
        did_not_find_player = [wants.person.name for wants in steps[-1].who_wants_to_talk() if wants.person.name not in dead + gone + followers] \
            if self.__can_anybody_talk(store) else []
        skips_waiting = replaced is None # A button writes the step although somebody waits for the player
        # A step whose day hasn't come again yet only happens if the player doesn't come to whoever still waits
        in_vain = [waiting for waiting in steps[-1].waitings if waiting.was_missed or (waiting.is_open and how_waiting_ends(waiting, people, SKIPPED) == SKIPPED)]
        bios = StoryBios(context, store, people, story, kept, in_story)
        new_memories = bios.new_memories()
        changes = "\n\n".join(text for text in (since_last_step_text(did_not_find_player, self.__waited_but_not_in(new_memories, in_vain, player_name), new_memories, player_name),
                                                changes_text(dead, followers, player_name)) if text)
        task = StepTask(story, steps, step_number, last_step, this_day, result.sentence if result else "", changes, in_story,
                        [*mentioned, *drawn], without([], list(dict.fromkeys(people.unavailable_names(story.hold, number) + dead + gone))), player_name, settings.shortest, settings.longest)
        writer, judge = self.__writer_and_judge()
        finder_for = context.finder_for(people, number)
        is_cancelled = ticket.cancel_check(store)
        log.info(f"Writing step {step_number} of {story.title} for Day {this_day}. Result: {result.name if result else 'the ending'}. "
                 f"Could join: {', '.join(person.name for person in task.possible_new) or 'nobody'}")
        versions = writer.invent_steps(task, bios.describe, bios.describe_without_new, finder_for, is_cancelled)
        verdict = judge.pick_step(task, versions, bios.describe, bios.describe_without_new, finder_for, is_cancelled)
        with store.changing() as record:
            self.__check_still_wanted(record, ticket)
            saved = record.story(number)
            assert saved is not None # The ticket is valid, so it exists
            self.__check_nobody_is_in_two(record, [person.person for person in verdict.version.people], number)
            if replaced is not None:
                record.cut_steps(saved, kept)
            else:
                record.drop_hidden_waitings(saved, kept) # A button was pressed before their day has come again
            for waits in saved.open_waitings() if skips_waiting else []:
                record.end_waiting(saved, waits, how_waiting_ends(waits, people, SKIPPED))
            now_today = record.current_day or 0
            day = max(this_day, now_today) if is_on_its_own_day else now_today # Otherwise, it happens on the day on which the answer arrives
            step = self.__make_step(store, record, verdict.version.fields["what_happens"], verdict.version.fields["why_now"], verdict, verdict.version.people, day, now_today,
                                    is_ahead or bool(replaced and replaced.is_written_ahead), in_story)
            step.status, step.known_until = verdict.version.fields["story_status"], asked_at
            step.result_id, step.result_sentence = (result.id, result.sentence) if result else ("", "")
            step.asks_who_waits = step.is_ending and not step.is_written_ahead and self.__can_anybody_talk(store)
            saved.steps.append(step)
            saved.ends_next = False
            saved.version += 1
            if not step.is_ending:
                saved.next_step_day = day + self.__days_until_next(verdict)
            log.debug(f"Day {day}: step {step_number} of {saved.title}{' (the ending)' if step.is_ending else ''}: {step.what_happens}")
            return saved

    def __days_until_next(self, verdict: Verdict) -> int:
        """The judge chooses when the next step happens. Without a number in its answer, it is drawn"""
        if verdict.days_until_next is not None:
            log.debug(f"The judge chose when the next step happens. Days until then: {verdict.days_until_next}")
            return verdict.days_until_next
        context = self.__get_context()
        days = context.dice.days_until_next(context.settings.shortest, context.settings.longest)
        log.debug(f"The judge did not say when the next step happens, so it was drawn. Days until then: {days}")
        return days

    @staticmethod
    def __waited_but_not_in(new_memories: list[tuple[str, str]], in_vain: list[WaitsForPlayer], player_name: str) -> list[str]:
        """Who waited for the player in vain, one sentence for each place. Without those whose new memories say the same. Nobody remembers it yet if
        a button writes the step while they still wait, or any more if the player deleted it or the memories were shortened"""
        remembered = "\n".join(memories for _, memories in new_memories)
        missing = [(waiting.where, [name for name in waiting.names if waited_in_vain_text([name], waiting.where, player_name) not in remembered]) for waiting in in_vain]
        return [waited_in_vain_text(names, where, player_name) for where, names in missing if names]

    @staticmethod
    def __texts_until(story: Story, kept: int) -> list[str]:
        shortened = Story.from_dict(story.to_dict())
        del shortened.steps[kept:]
        return shortened.texts()

    # --- Inside ---

    def __writer_and_judge(self) -> tuple[StoryWriter, StoryJudge]:
        context = self.__get_context()
        return (StoryWriter(context.config, context.writer_client(), context.language, self.__checker),
                StoryJudge(context.config, context.judge_client(), context.language, self.__checker, context.rng))

    def __make_step(self, store: StoryStore, record: Record, what_happens: str, why_now: str, verdict: Verdict, people: list[Character], day: int, today: int, is_ahead: bool,
                    others_in_story: list[Character] | None = None) -> StoryStep:
        """
        Args:
            people: everybody who takes part in the step
            others_in_story: who else can want to talk to the player after it
        """
        context = self.__get_context()
        outcomes = context.quest_outcomes(store)
        with_entry = [person for person in people if person.name in verdict.memories]
        return StoryStep(day, what_happens, why_now, memories=[MemoryEntry(person.person, verdict.memories[person.name]) for person in with_entry],
                         is_written_ahead=is_ahead, is_waiting=day > today,
                         quest_outcomes={person.key: context.outcomes_of(person, outcomes) for person in with_entry},
                         wants_to_talk=[] if is_ahead or not self.__can_anybody_talk(store) else self.__who_wants_to_talk(verdict, [*people, *(others_in_story or [])]))

    @staticmethod
    def __who_wants_to_talk(verdict: Verdict, people: list[Character]) -> list[WantsToTalk]:
        by_name: dict[str, Character] = {}
        for person in people:
            by_name.setdefault(person.name, person)
        return [WantsToTalk(by_name[name].person, reason) for name, reason in verdict.wants_to_talk.items() if name in by_name]

    @staticmethod
    def __check_still_wanted(record: Record, ticket: Ticket) -> None:
        if not ticket.is_valid(record):
            raise RequestCancelled("The story has changed in the meantime.")

    @staticmethod
    def __check_nobody_is_in_two(record: Record, persons: list[PersonRef], except_story: int | None) -> None:
        for story in record.stories:
            for person in persons:
                if story.number != except_story and any(person.is_same(other) for other in story.busy_people()):
                    raise StoryRequestFailed(f"{person.name} has become part of another story in the meantime: {story.title}.")
