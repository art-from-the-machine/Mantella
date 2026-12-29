"""Who waits for the player because of a story: the question to the judge's model before the next step and after the last one, and when they
stop waiting.

Mantella checks nothing beforehand. It only reads the answer, and does what it says.
"""
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_stories.game_news import BROUGHT, IS_AT, MISSING
from src.world_stories.places import Place, Places
from src.world_stories.player_talks import how_waiting_ends, is_still_there, is_with_player
from src.world_stories.story import MEETING_INSTEAD, NOT_COME, NOT_POSSIBLE, PERSON_GONE, Meeting, PersonRef, Story, Waiter, WaitingEnd, WaitsForPlayer
from src.world_stories.story_checker import NO_TEXT, as_text, name_reader, read_names_with_reasons
from src.world_stories.story_context import StoryBios, StoryContext
from src.world_stories.story_judge import JUDGE
from src.world_stories.story_people import Character, StoryPeople
from src.world_stories.story_requests import WAITING_PROMPT, RequestCancelled, RequestTooLong, StoryRequest
from src.world_stories.story_store import Record, StoryStore
from src.world_stories.story_teller import Ticket
from src.world_stories.story_texts import WAITING_FORMAT, form_text, names_text, places_text, steps_text

log = get_topic_logger(LogTopic.WORLD_STORIES)

WAITS = "waits_for_player"
WAITING_PLACE = "waiting_place"
IS_OVER = "story_is_over" # The condition of the prompt
SECONDS_FOR_PLACES = 10.0 # How long the question waits for a list of places that is on its way


@dataclass(frozen=True)
class WaitingAnswer:
    reasons: dict[str, str] # Who waits -> why, '' if no reason was given. Empty if nobody does
    place: str = "" # As the language model wrote it


def _is_text(text: str) -> bool:
    """Language models write nothing in many ways, such as "none" """
    return bool(text) and text.casefold().strip(". ") not in NO_TEXT


def read_waiting(data: Any, names: list[str], player_name: str) -> tuple[WaitingAnswer | None, list[str]]:
    """The answer to the question, or why it can't be used: only if it names somebody who is not in the story

    Args:
        names: who can wait
    """
    fields = data if isinstance(data, dict) else {}
    entries = fields.get(WAITS)
    entries = entries if isinstance(entries, list) else [entries]
    read_name = name_reader(names)
    written = [as_text(entry.get("name") if isinstance(entry, dict) else entry) for entry in entries]
    unknown = [name for name in written if _is_text(name) and not read_name(name)]
    if unknown:
        return None, [f"{name} is not one of the people in the story, so {name} cannot wait for {player_name}." for name in dict.fromkeys(unknown)]
    place = re.sub(r"\s+", " ", as_text(fields.get(WAITING_PLACE)))
    return WaitingAnswer(read_names_with_reasons(entries, names), place if _is_text(place) else ""), []


def _have_agreed_on_meeting(record: Record, waiting: WaitsForPlayer) -> bool:
    """With MeetAt. It takes the place of the waiting: they are at the place they agreed on, and at that time"""
    return record.meeting_with([waiter.person for waiter in waiting.people]) is not None


def why_nobody_waits_any_more(record: Record, story: Story, waiting: WaitsForPlayer, people: StoryPeople, day: int, days_waits: int, can_people_wait: bool) -> str:
    """Why the waiting is over now without the player. '' if it isn't

    Args:
        days_waits: 0 for no limit
    """
    if not can_people_wait:
        return NOT_POSSIBLE
    gone = [waiter for waiter in waiting.people if not is_still_there(waiter.person, people)]
    # Without somebody who was expected there, a step takes place differently. After the last step, the others can still wait
    if gone and (not story.is_over() or len(gone) == len(waiting.people)):
        return PERSON_GONE
    if _have_agreed_on_meeting(record, waiting):
        return MEETING_INSTEAD
    if days_waits and waiting.received_day is not None and day >= waiting.received_day + days_waits:
        return how_waiting_ends(waiting, people, NOT_COME)
    return ""


def use_answers(waiting: WaitsForPlayer, answers: Iterable[tuple[PersonRef, str]], places: Places, hold: str, home_tags: Iterable[str]) -> None:
    """What the game could do about the people who wait. If it can bring nobody to the place, they wait where the first of them is. This is only
    looked at once, so the message doesn't change whenever they walk somewhere else

    Args:
        answers: see NewsRequest
        home_tags: the tags of the first person, for the town they live in
    """
    answers = list(answers)
    told: list[str] = []
    for waiter in waiting.people:
        text = next((text for person, text in answers if person.is_same(waiter.person)), None)
        if text is not None:
            waiter.is_missing = text == MISSING
            told.append(text)
    if not told or BROUGHT in told or (waiting.place and not waiting.place_id):
        return
    is_at = next((text[len(IS_AT):].strip() for text in told if text.startswith(IS_AT)), None)
    if is_at is None: # The game finds nobody
        waiting.place, waiting.place_id, waiting.is_area = places.town_among(home_tags), "", True
        return
    building = places.find(is_at, hold, home_tags) if is_at else None
    has_other_place = building is not None and building.id != waiting.place_id # Otherwise, there is no way into the building
    waiting.place, waiting.place_id, waiting.is_area = is_at, building.id if building and has_other_place else "", building is None


def use_meetings(record: Record, meetings: list[Meeting], days_until_next: Callable[[], int]) -> None:
    """What was agreed on with MeetAt. For somebody in a running story, this is like waiting for the player because of the story: it doesn't go
    on before the meeting. If the player has missed it, everybody in the story hears about it in the next step. Whoever waits for the player
    already no longer does, as the meeting takes the place of it

    Args:
        days_until_next: draws after how many days a story goes on after they have met
    """
    before, record.meetings = record.meetings, meetings
    today = record.current_day or 0
    for story in record.stories:
        if (waiting := story.open_waiting()) and _have_agreed_on_meeting(record, waiting):
            record.end_waiting(story, MEETING_INSTEAD)
    for story in record.running():
        newest = story.step_about_player()
        if newest is None or story.open_waiting():
            continue
        members, step = story.people(), newest[1]
        for place in dict.fromkeys(meeting.place for meeting in meetings if meeting.was_missed):
            missed = [Waiter(person, meeting.reason) for meeting in meetings if meeting.was_missed and meeting.place == place
                      for person in members if record.is_meeting_of(person, meeting) and _is_missed_now(record, before, meeting, story)]
            if missed:
                step.waitings.append(WaitsForPlayer(missed, today, place, end=WaitingEnd(today, NOT_COME), is_meeting=True))
                story.version += 1
                log.info(f"{names_text([waiter.person.name for waiter in missed])} waited for {record.player_name} at {place}, as agreed. This counts for {story.title}")
        had_meeting = any(record.is_meeting_of(person, meeting) for meeting in before if not meeting.was_missed for person in members)
        if had_meeting and not step.missed_waiting and record.meeting_with(members) is None and story.next_step_day <= today:
            story.next_step_day = today + days_until_next() # They have met, or it was called off


def _is_missed_now(record: Record, before: list[Meeting], meeting: Meeting, story: Story) -> bool:
    """Whether the story doesn't know yet that this meeting was missed. The game says so until the two have talked"""
    earlier = next((other for other in before if other.person.is_same(meeting.person)), None)
    if earlier is not None:
        return not earlier.was_missed
    # After an older save was loaded, or if Mantella was closed at that time
    return not any(waiting.is_meeting and waiting.place == meeting.place and any(record.is_meeting_of(waiter.person, meeting) for waiter in waiting.people)
                   for step in story.steps for waiting in step.waitings)


class WaitingQuestion:
    def __init__(self, get_context: Callable[[], StoryContext]):
        self.__get_context = get_context

    def ask(self, store: StoryStore, number: int) -> WaitsForPlayer | None:
        """Asks who waits for the player now, and saves it. Raises StoryRequestFailed if there was no usable answer

        Returns:
            None if nobody does, so the next step can be written
        """
        context = self.__get_context()
        with store.reading() as record:
            original = record.story(number)
            if original is None:
                raise RequestCancelled("The story no longer exists.")
            story = Story.from_dict(original.to_dict())
            ticket = Ticket.of(record, story)
            player_name, today = record.player_name, record.current_day or 0
        people = context.people(store, is_by_itself=True)
        # The question after the last step can come days late, such as after a failed request. Somebody may be part of another story by then
        free = [person for person in story.people() if is_still_there(person, people) and people.story_of(person, except_story=number) is None]
        can_wait = [character for character in map(people.find, free) if character]
        answer = self.__request(store, story, people, can_wait, player_name, today, ticket.cancel_check(store)) if can_wait else WaitingAnswer({})
        by_name = {character.name: character for character in reversed(can_wait)}
        with store.changing() as record:
            saved = record.story(number)
            if saved is None or not ticket.is_valid(record):
                raise RequestCancelled("The story has changed in the meantime.")
            step = saved.steps[-1]
            step.asks_who_waits = False
            if not answer.reasons:
                log.info(f"Nobody waits for {player_name} because of {saved.title}")
                return None
            waiters = [by_name[name] for name in answer.reasons]
            place = self.__find_place(answer.place, story.hold, waiters[0])
            waiting = WaitsForPlayer([Waiter(character.person, answer.reasons[character.name], was_with_player=is_with_player(character.person, people))
                                      for character in waiters], record.current_day or 0,
                                     place.name if place else "", place.id if place else "")
            step.waitings.append(waiting)
            saved.version += 1
            log.info(f"{names_text(waiting.names)} wait{'s' if len(waiters) == 1 else ''} for {player_name}{f' {waiting.where}' if waiting.where else ''} because of {saved.title}. "
                     + " ".join(f"{waiter.person.name}: {waiter.reason or 'no reason given'}" for waiter in waiting.people))
            return waiting

    def __request(self, store: StoryStore, story: Story, people: StoryPeople, can_wait: list[Character], player_name: str, today: int, is_cancelled: Callable[[], bool]) -> WaitingAnswer:
        context = self.__get_context()
        places: Places = context.game.places
        places.wait_until_known(SECONDS_FOR_PLACES)
        bios = StoryBios(context, store, people, story, len(story.steps))
        request = StoryRequest(context.config, context.judge_client(), JUDGE, WAITING_PROMPT, context.config.world_stories_waiting_prompt, WAITING_FORMAT, context.language,
                               player_name=player_name)
        prompt = request.build({"player_name": player_name, "this_day": str(story.steps[-1].day if story.is_over() else today), "language": context.language},
                               {"story": form_text(story), "steps": steps_text(story.steps, player_name), "people": "\n\n".join(bios.describe(character) for character in can_wait),
                                "places": places_text(places.names_in(story.hold))}, {IS_OVER} if story.is_over() else set())
        if not request.fits(prompt):
            raise RequestTooLong(f"The bios and memories of the people in this story are too long for the {JUDGE}. Choose a model that can read more, or give it a higher token limit.")
        names = [character.name for character in can_wait]
        return request.ask(prompt, lambda data: read_waiting(data, names, player_name), is_cancelled)

    def __find_place(self, name: str, hold: str, waiter: Character) -> Place | None:
        """None if the model named no place or an unknown one. They then wait where the first of them is, which the game says"""
        place = self.__get_context().game.places.find(name, hold, waiter.tags) if name else None
        if name and not place:
            log.info(f"The game has no building called {name}, so {waiter.name} waits for the player wherever they are")
        return place
