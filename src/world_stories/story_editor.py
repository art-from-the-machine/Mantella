"""Changing a story by hand on the World tab. No request is needed for it, and nobody checks the texts"""

from src.world_stories.editable_list import ChangeRefused
from src.world_stories.story import GONE, WRITTEN, MemoryEntry, PersonRef, Story, StoryStep
from src.world_stories.story_people import Problem
from src.world_stories.story_store import Record
from src.world_stories.world_stories import WorldStories

FORM_FIELDS = ("just_happened", "goal", "reason", "loses_if_fails", "obstacle", "why_no_easy_way_out")
OTHER_FIELDS = ("wants", "part_in_story")


class StoryEditor:
    def __init__(self, world_stories: WorldStories):
        self.__world_stories = world_stories

    # --- Reading ---

    def stories(self, world_id: str) -> list[Story]:
        """Copies of all stories, the newest first"""
        if not self.__world_stories.has_stories(world_id):
            return []
        with self.__world_stories.store(world_id).reading() as record:
            return [Story.from_dict(story.to_dict()) for story in sorted(record.stories, key=lambda story: story.number, reverse=True)]

    def last_message(self, world_id: str) -> str:
        if not self.__world_stories.has_stories(world_id):
            return ""
        with self.__world_stories.store(world_id).reading() as record:
            return record.last_message

    def story(self, world_id: str, number: int) -> Story | None:
        """A copy of a story. What people remember is read from their memories, as the player may have changed it in the Bio Editor"""
        story = next((story for story in self.stories(world_id) if story.number == number), None)
        if story is None:
            return None
        world_stories = self.__world_stories
        store = world_stories.store(world_id)
        people = world_stories.context.people(store)
        for step_number, step in enumerate(story.steps, start=1):
            for entry in step.memories:
                text = world_stories.keeper.text_in_file(store, people, story, step_number, entry)
                if text is None:
                    entry.state = GONE
                else:
                    entry.text = text
        return story

    # --- Changing ---

    @staticmethod
    def __cleaned(text: str) -> str:
        cleaned = (text or "").strip()
        if not cleaned:
            raise ChangeRefused("This text can't be empty.")
        return cleaned

    @staticmethod
    def __step(story: Story, step_number: int) -> StoryStep:
        if not 1 <= step_number <= len(story.steps):
            raise ChangeRefused("This step no longer exists.")
        return story.steps[step_number - 1]

    @staticmethod
    def __entry(step: StoryStep, person: PersonRef) -> MemoryEntry:
        entry = step.entry_of(person)
        if entry is None:
            raise ChangeRefused(f"{person.name} is no longer part of this step.")
        return entry

    def change_title(self, world_id: str, number: int, text: str) -> None:
        title = " ".join(self.__cleaned(text).split())
        self.__world_stories.change(world_id, number, lambda _, story: setattr(story, "title", title))

    def change_form(self, world_id: str, number: int, field: str, text: str) -> None:
        if field not in FORM_FIELDS:
            raise ValueError(field)
        cleaned = self.__cleaned(text)
        self.__world_stories.change(world_id, number, lambda _, story: setattr(story, field, cleaned))

    def change_other(self, world_id: str, number: int, person: PersonRef, field: str, text: str) -> None:
        """What one of the others wants, or their part in the story"""
        if field not in OTHER_FIELDS:
            raise ValueError(field)
        cleaned = self.__cleaned(text)

        def make_change(_: Record, story: Story) -> None:
            other = next((other for other in story.others if other.person.is_same(person)), None)
            if other is None:
                raise ChangeRefused(f"{person.name} is no longer part of this story.")
            setattr(other, field, cleaned)
        self.__world_stories.change(world_id, number, make_change)

    def change_step(self, world_id: str, number: int, step_number: int, text: str) -> None:
        cleaned = self.__cleaned(text)
        self.__world_stories.change(world_id, number, lambda _, story: setattr(self.__step(story, step_number), "what_happens", cleaned))

    def change_memory(self, world_id: str, number: int, step_number: int, person: PersonRef, text: str) -> str:
        """Returns a remark for the player if the change doesn't reach this person any more, or only after the conversation"""
        cleaned = self.__cleaned(text)

        def make_change(_: Record, story: Story) -> None:
            entry = self.__entry(self.__step(story, step_number), person)
            entry.text, entry.is_changed = cleaned, entry.state == WRITTEN
        self.__world_stories.change(world_id, number, make_change)
        with self.__world_stories.store(world_id).reading() as record:
            story = record.story(number)
            entry = self.__entry(self.__step(story, step_number), person) if story else None
            if entry and entry.state == GONE:
                return f"The memories of {person.name} have been shortened since then, so this change does not reach them any more."
            if entry and entry.is_changed:
                return f"{person.name} remembers the new text as soon as the conversation is over."
        return ""

    def add_person(self, world_id: str, number: int, step_number: int, name: str, text: str) -> str:
        """Adds somebody to a step, with what they remember of it. They belong to the story from then on. Returns their full name"""
        cleaned = self.__cleaned(text)
        context = self.__world_stories.context
        store = self.__world_stories.store(world_id)
        people = context.people(store)
        found = people.find_by_name(name, [])
        if isinstance(found, Problem):
            raise ChangeRefused(found.for_player((name or "").strip() or "This name"))
        problem = people.problem_with(found, except_story=number)
        if problem:
            raise ChangeRefused(people.explain(found, problem, except_story=number))
        outcomes = context.outcomes_of(found, context.quest_outcomes(store))

        def make_change(_: Record, story: Story) -> None:
            step = self.__step(story, step_number)
            if step.entry_of(found.person):
                raise ChangeRefused(f"{found.name} is already part of this step. Change the text of what they remember instead.")
            step.memories.append(MemoryEntry(found.person, cleaned))
            step.quest_outcomes[found.key] = outcomes
        self.__world_stories.change(world_id, number, make_change)
        return found.name

    def remove_person(self, world_id: str, number: int, step_number: int, person: PersonRef) -> None:
        """This person remembers nothing of this step any more"""
        def make_change(record: Record, story: Story) -> None:
            step = self.__step(story, step_number)
            entry = self.__entry(step, person)
            record.forget_entry(story, step_number, entry)
            step.memories.remove(entry)
            step.quest_outcomes.pop(entry.person.key, None)
        self.__world_stories.change(world_id, number, make_change)
