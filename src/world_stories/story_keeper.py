"""Keeps the stories and people's memories together: adds the entries of what has happened, takes them out when an older save is loaded,
and brings them back when their day comes again. Nothing here sends a request to the writer or the judge.
"""
from typing import Any, Callable

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.remember.memory_files_lock import memory_files_lock
from src.remember.npc_folder import NpcFolder
from src.world_stories.story import GONE, MAIN_DIED, MAIN_GONE, MAIN_LEFT_OUT, WAITING, WRITTEN, MemoryEntry, PersonRef, Story, StoryStep, is_among
from src.world_stories.story_context import StoryContext, WorldContext
from src.world_stories.story_people import Problem, StoryPeople
from src.world_stories.story_store import Record, StoryStore, WorldRecord, WorldStore

log = get_topic_logger(LogTopic.WORLD_STORIES)


def why_main_cannot_go_on(story: Story, people: StoryPeople) -> str:
    """Why a story ends because of its main person. '' if it doesn't"""
    character = people.find(story.main)
    if people.is_left_out(story.main):
        return MAIN_LEFT_OUT
    problem = people.problem_in_game(story.main)
    if problem == Problem.DEAD:
        return MAIN_DIED
    return MAIN_GONE if problem == Problem.NOT_IN_GAME or character is None else ""


def is_main_traveling(story: Story, people: StoryPeople) -> bool:
    return people.problem_in_game(story.main) == Problem.FOLLOWER


class MemoryKeeper:
    """Makes the memory files match what has happened, for World Stories and for World Events. While a conversation is running, the memories
    of the people in it stay as they are"""
    LOG = log

    def __init__(self, get_context: Callable[[], WorldContext]):
        self.__get_context = get_context
        self.__to_shorten: dict[str, tuple[PersonRef, str]] = {} # The memory files an entry was added to: path -> the person, and their name in the game

    def go_back(self, store: Any, day: int) -> None:
        """An older save was loaded"""
        raise NotImplementedError

    def settle(self, store: Any) -> list[str]:
        """Brings back what an older save has hidden, if its day has come again. Returns what happened, for the World tab"""
        raise NotImplementedError

    # --- What is different after an older save was loaded ---

    def _have_talked(self, store: WorldStore, people: StoryPeople, persons: list[PersonRef], since: int) -> bool:
        return any(self.__get_context().memory_file(store, people, person).newest_conversation() > since for person in persons)

    def _why_not_again(self, store: WorldStore, happening: Any, people: StoryPeople, quests_count: bool) -> str:
        """What is different now, so a step or an event can't happen as it was written. '' if nothing is"""
        for entry in happening.memories:
            character = people.find(entry.person)
            if character is None:
                return f"{entry.person.name} is no longer in the character list."
            problem = people.left_out_problem if people.is_left_out(entry.person) else people.problem_in_game(entry.person)
            if problem:
                return people.explain(character, problem)
            if quests_count:
                before = happening.quest_outcomes.get(entry.person.key, {})
                now = self.__get_context().outcomes_of(character, self.__get_context().quest_outcomes(store))
                if before != now:
                    return f"A quest that {entry.person.name} knows about is at a different point now."
        return ""

    # --- The memory files ---

    def sync(self, store: WorldStore) -> bool:
        """Makes the memory files match what has happened: removes, adds and changes entries. False if somebody's have to wait for the end of a conversation"""
        with memory_files_lock:
            with store.reading() as record:
                if not record.removals and not any(self.__is_behind(record, happening, entry) for _, happening in record.happenings() for entry in happening.memories):
                    return True
            with store.changing() as record:
                context = self.__get_context()
                people = context.people_for(record, store)
                is_complete = not any(context.is_in_conversation(people, removal.person) for removal in record.removals)
                record.removals = [removal for removal in record.removals if context.is_in_conversation(people, removal.person) or not self.__try(removal.person, lambda: self.__get_context().memory_file(
                    store, people, removal.person, removal).remove(*removal.key))]
                for key, happening in record.happenings():
                    for entry in happening.memories:
                        if not self.__is_behind(record, happening, entry):
                            continue
                        if context.is_in_conversation(people, entry.person):
                            is_complete = False
                        else:
                            self.__try(entry.person, lambda: self.__sync_entry(store, people, key, happening, entry))
        return is_complete

    @staticmethod
    def wait_until_written() -> None:
        """When somebody joins a conversation: returns once a change that has already begun is complete"""
        with memory_files_lock:
            pass

    @classmethod
    def __try(cls, person: PersonRef, change: Callable[[], object]) -> bool:
        """A memory file that can't be changed now is tried again with the next check, and doesn't stop the others"""
        try:
            change()
            return True
        except OSError as e:
            cls.LOG.error(f"The memories of {person.name} could not be changed: {e}")
            return False

    @staticmethod
    def __has_other_name(name_in_game: str, entry: MemoryEntry) -> bool:
        """Whether an entry is in the file of a name that the game doesn't use for this person"""
        return bool(name_in_game and entry.name_in_file) and NpcFolder.base_name(name_in_game) != NpcFolder.base_name(entry.name_in_file)

    @classmethod
    def __is_behind(cls, record: WorldRecord, happening: Any, entry: MemoryEntry) -> bool:
        if entry.state == WRITTEN:
            return happening.is_waiting or entry.is_changed or cls.__has_other_name(record.names.name_of(entry.person), entry)
        return entry.state == WAITING and not happening.is_waiting

    def __sync_entry(self, store: WorldStore, people: StoryPeople, key: tuple[int, ...], happening: Any, entry: MemoryEntry) -> None:
        context = self.__get_context()
        if entry.state == WRITTEN and not happening.is_waiting and self.__has_other_name(people.name_in_game(entry.person), entry):
            text = context.memory_file(store, people, entry.person, entry).remove(*key)
            if text is None: # The memories were shortened, or the player deleted it
                entry.state = GONE
                return
            entry.text = entry.text if entry.is_changed else text or entry.text
            entry.state = WAITING # If it can't be written into the other file now, it is tried again
        if entry.state == WAITING:
            file = context.memory_file(store, people, entry.person) # Not where it was before: they may have another name in the game now
            entry.saved_at = entry.saved_at or context.now()
            file.add(*key, day=happening.day, saved_at=entry.saved_at, text=entry.text)
            entry.state, entry.folder, entry.is_changed = WRITTEN, context.memories.folder_name(file), False
            entry.name_in_file = context.name_and_ref_id(people, entry.person)[0]
            self.__to_shorten[file.path] = (entry.person, people.name_in_game(entry.person))
            return
        file = context.memory_file(store, people, entry.person, entry)
        if entry.is_changed:
            entry.is_changed = False
            if not file.change(*key, text=entry.text):
                entry.state = GONE
                return
        if happening.is_waiting:
            text = file.remove(*key)
            if text is None: # The memories were shortened, or the player deleted it
                entry.state = GONE
            else:
                entry.text, entry.state = text or entry.text, WAITING

    def _text_in_file(self, store: WorldStore, people: StoryPeople, key: tuple[int, ...], entry: MemoryEntry) -> str | None:
        """What this person remembers now, as the player may have changed it in the Bio Editor. None if it is no longer there"""
        if entry.state != WRITTEN or entry.is_changed:
            return None if entry.state == GONE else entry.text
        return self.__get_context().memory_file(store, people, entry.person, entry).text_of(*key)

    @property
    def has_to_shorten(self) -> bool:
        """Whether something was added to a memory file since they were looked at the last time. Not for the people in a conversation"""
        conversation = self.__get_context().conversation
        return any(not conversation.has(person, name_in_game) for person, name_in_game in list(self.__to_shorten.values()))

    def shorten_memories(self) -> None:
        """Shortens the memories that have become too long, with the model for the summaries. Only on the background thread, as it can take a while"""
        conversation = self.__get_context().conversation
        for path, (person, name_in_game) in list(self.__to_shorten.items()):
            if conversation.has(person, name_in_game):
                continue # After the conversation
            del self.__to_shorten[path]
            try:
                self.__get_context().rememberer().shorten_memories_if_too_long(person.name, path, lambda: not conversation.has(person, name_in_game))
            except Exception as e:
                self.LOG.error(f"The memories of {person.name} could not be shortened: {e}")


class StoryKeeper(MemoryKeeper):
    """While a conversation is running, the stories of the people in it stay as they are, like their memories"""

    def __init__(self, get_context: Callable[[], StoryContext]):
        super().__init__(get_context)
        self.__get_context = get_context

    # --- Days ---

    def go_back(self, store: StoryStore, day: int) -> None:
        """An older save was loaded: later steps are taken out of people's memories, until their day comes again"""
        self.forget_what_changed(store) # What was hidden by an even earlier change of the day
        with store.changing() as record:
            hidden = sum(1 for story in record.stories for step in story.steps if step.day > day and not step.is_waiting)
            log.info(f"An older save was loaded, so it is Day {day} again. {hidden} later step{'' if hidden == 1 else 's'} of stories "
                     f"wait{'s' if hidden == 1 else ''} until {'its' if hidden == 1 else 'their'} day comes again")
            record.go_back_to(day, self.__get_context().now())
        self.sync(store)

    def forget_what_changed(self, store: StoryStore) -> None:
        """After an older save was loaded: if somebody from a story has had a conversation since then, its later steps are deleted, as the
        player does something different this time. So are stories that begin later and share somebody with it. Steps that were written with
        Write to the End stay as they are"""
        context = self.__get_context()
        with store.reading() as record:
            if not record.has_hidden():
                return
            people = context.people_for(record, store)
            has_talked: list[int] = []
            for story in record.stories:
                hidden_at = [step.hidden_at for step in story.steps if step.is_waiting and step.hidden_at]
                hidden_at += [waiting.hidden_at for step in story.steps if not step.is_waiting for waiting in step.waitings if waiting.is_hidden]
                if hidden_at and not any(step.is_written_ahead for step in story.waiting_steps()) and self._have_talked(store, people, story.people(), hidden_at[0]):
                    has_talked.append(story.number)
        if not has_talked:
            return
        with store.changing() as record:
            for number in has_talked:
                story = record.story(number)
                if not story: # Deleted with an earlier one
                    continue
                log.info(f"Somebody from {story.title} has had a conversation since the older save was loaded, so its later steps are written anew when they are due")
                self.change_from(record, story)

    def has_talked(self, record: Record, story: Story) -> None:
        """Somebody has just talked to the player as the story expected. If an older save was loaded before, the later steps don't know of it. They
        are written anew at once, as forget_what_changed only notices a conversation with a summary"""
        hidden = [step for step in story.waiting_steps() if step.hidden_at]
        hidden += [step for step in story.steps if not step.is_waiting and any(waiting.is_hidden for waiting in step.waitings)]
        if hidden and story.step_about_player():
            log.info(f"Somebody has talked to {record.player_name} since the older save was loaded, so the later steps of {story.title} are written anew when they are due")
            self.change_from(record, story)

    def change_from(self, record: Record, story: Story, first: int | None = None) -> None:
        """The story goes on differently from this position on. What begins later with somebody from it may build on an ending that no longer
        happens, so it is deleted"""
        members = story.people()
        self.cut_waiting_steps(record, story, first)
        for later in record.later_stories_with(members, story.number):
            log.info(f"{later.title} is deleted as well, as it begins later and shares somebody with {story.title}")
            record.delete_story(later)

    @staticmethod
    def cut_waiting_steps(record: Record, story: Story, first: int | None = None) -> None:
        """Deletes the steps whose day has not come, from the first of them or from the given position on. The next step is then due on
        the day of the first deleted one, or on the day on which somebody began to wait for the player before it"""
        position = next((position for position, step in enumerate(story.steps) if step.is_waiting), len(story.steps)) if first is None else first
        days = [step.day for step in story.steps[position:position + 1]]
        if position:
            before = story.steps[position - 1]
            days += [waiting.day for waiting in before.waitings if waiting.is_hidden]
            days += [before.due_day] if before.due_day is not None and before.moved_day is None else [] # What moved the step has not happened yet
        record.cut_steps(story, position)
        if story.steps:
            record.drop_hidden_waitings(story, len(story.steps))
        if days:
            story.next_step_day = max(min(days), record.current_day or 0)

    def settle(self, store: StoryStore) -> list[str]:
        """Brings back every step whose day has come, unless the world is different now. Then writes what is missing into people's memories.
        A story with somebody who is in a conversation waits until it is over: what they talk about can change it. So do the stories that begin
        later and share somebody with it, as they are deleted if it changes (forget_what_changed), and nobody can be in two stories.

        Returns:
            what happened, for the World tab
        """
        self.forget_what_changed(store)
        with store.reading() as record:
            day = record.current_day
            is_any_due = day is not None and any(self.__has_something_due(story, day) for story in record.stories)
        notes: list[str] = []
        if is_any_due and day is not None:
            with store.changing() as record:
                people = self.__get_context().people_for(record, store)
                in_waiting_stories: list[PersonRef] = []
                for story in sorted(record.stories, key=lambda story: (story.steps[0].day, story.number) if story.steps else (0, story.number)):
                    if story not in record.stories or not self.__has_something_due(story, day):
                        continue # The first happens if an earlier one has changed
                    begins_later = story.steps[0].is_waiting and any(is_among(person, in_waiting_stories) for person in story.people())
                    if begins_later or self.__get_context().who_is_in_conversation(people, story):
                        in_waiting_stories += story.people()
                    elif earlier := self.__unfinished_before(record, story, people):
                        log.info(f"{story.title} is deleted, as it began after {earlier.title}, which is not over any more, and shares somebody with it")
                        record.delete_story(story)
                    else:
                        notes += self.__bring_back(store, record, story, people, day)
        self.sync(store)
        return notes

    @staticmethod
    def __has_something_due(story: Story, day: int) -> bool:
        """Whether the day of a step, or of people who wait for the player, has come again"""
        return any((step.is_waiting and step.day <= day) or (step.has_hidden_waiting and not step.is_waiting and
                                                              any(waiting.is_hidden and waiting.day <= day for waiting in step.waitings)) for step in story.steps)

    @staticmethod
    def __unfinished_before(record: Record, story: Story, people: StoryPeople) -> Story | None:
        """For an unfinished story that has not begun again: an earlier one with somebody from it that is unfinished as well. Its main person
        had died, for example, and is alive in the older save. The two could not go on side by side"""
        if not story.steps[0].is_waiting or story.is_fully_written():
            return None
        return next((other for other in record.running() if other is not story and other.steps and not other.steps[0].is_waiting and not other.is_fully_written()
                     and not why_main_cannot_go_on(other, people) and any(is_among(person, other.people()) for person in story.people())), None)

    def __bring_back(self, store: StoryStore, record: Record, story: Story, people: StoryPeople, day: int) -> list[str]:
        notes: list[str] = []
        for position, step in enumerate(story.steps):
            if not step.is_waiting:
                self.__bring_back_waitings(step, day)
                continue
            if step.day > day:
                break
            for waiting in story.steps[position - 1].waitings if position else []:
                waiting.bring_back(with_end=True) # This step came after it
            main_problem = why_main_cannot_go_on(story, people)
            if main_problem:
                self.cut_waiting_steps(record, story, position)
                if story in record.stories:
                    notes.append(self.cut_short(story, main_problem, day))
                break
            reason = self._why_not_again(store, step, people, quests_count=not step.is_written_ahead and bool(step.hidden_at))
            if reason:
                log.info(f"Step {position + 1} of {story.title} doesn't come back: {reason} It is written anew")
                self.change_from(record, story, position)
                break
            was_hidden = bool(step.hidden_at)
            step.is_waiting, step.hidden_at = False, 0
            self.__bring_back_waitings(step, day)
            story.version += 1
            notes.append(f"step {position + 1} of {story.title} has happened" + (" again" if was_hidden else ""))
        return notes

    @staticmethod
    def __bring_back_waitings(step: StoryStep, day: int) -> None:
        """Whoever waited for the player from this day on waits again. How it ended depends on what the player does this time"""
        came_back = [waiting for waiting in step.waitings if waiting.is_hidden and waiting.day <= day and not waiting.is_meeting]
        for waiting in came_back:
            waiting.bring_back(with_end=False)
        for waiting in step.open_waitings: # Whoever began to wait after it was over. So it is over again
            if waiting.end and any(later.round > waiting.round and later.day >= waiting.end.day for later in came_back):
                waiting.bring_back(with_end=True)

    @staticmethod
    def cut_short(story: Story, reason: str, day: int) -> str:
        """The story ends at once. Everybody remembers what happened until then"""
        story.cut_short_day, story.cut_short_reason = day, reason
        story.version += 1
        why = {MAIN_DIED: f"{story.main.name} has died", MAIN_GONE: f"{story.main.name} is no longer in the game",
               MAIN_LEFT_OUT: f"{story.main.name} is not part of stories any more"}[reason]
        log.info(f"{story.title} has ended, because {why}")
        return f"{story.title} has ended, because {why}"

    def text_in_file(self, store: StoryStore, people: StoryPeople, story: Story, number: int, entry: MemoryEntry) -> str | None:
        """What this person remembers of a step now, as the player may have changed it in the Bio Editor. None if it is no longer there"""
        return self._text_in_file(store, people, (story.number, number), entry)


def names_with(people: StoryPeople, persons: list[PersonRef], problem: Problem) -> list[str]:
    return [person.name for person in persons if people.problem_in_game(person) == problem]
