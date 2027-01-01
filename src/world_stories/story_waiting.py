"""Who waits for the player because of a story: the question to the judge's model before the next step and after the last one, and when they
stop waiting.

Mantella checks nothing beforehand. It only reads the answer, and does what it says.
"""
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.world_stories.game_news import BROUGHT, IS_AT, MISSING, OVER
from src.world_stories.places import Place, Places
from src.world_stories.player_talks import how_waiting_ends, is_still_there, is_with_player
from src.world_stories.story import MEETING_INSTEAD, NOT_COME, NOT_POSSIBLE, PERSON_GONE, AgreedDay, Meeting, PersonRef, Story, Waiter, WaitsForPlayer
from src.world_stories.story_checker import NO_TEXT, as_text, name_reader
from src.world_stories.story_context import StoryBios, StoryContext
from src.world_stories.story_judge import JUDGE
from src.world_stories.story_people import Character, StoryPeople
from src.world_stories.story_requests import WHO_WAITS, RequestCancelled, RequestTooLong, StoryRequest
from src.world_stories.story_store import Record, StoryStore
from src.world_stories.story_teller import Ticket
from src.world_stories.story_texts import form_text, hour_text, names_text, places_text, steps_text

log = get_topic_logger(LogTopic.WORLD_STORIES)

WAITS = "waits_for_player"
WAITING_PLACE = "waiting_place"
MEETING_DAY = "meeting_day"
MEETING_HOUR = "meeting_hour"
HOW_COUNTED = "how_the_day_was_counted" # Only makes the language model count before it writes the day
IS_OVER = "story_is_over" # The condition of the prompt and of its answer format
SECONDS_FOR_PLACES = 10.0 # How long the question waits for a list of places that is on its way
DAYS_ON_AGREED_DAY = 1 # How long Mantella waits for the game to say that an agreed day is over


@dataclass(frozen=True)
class WaitingAnswer:
    """What the answer says about one person"""
    reason: str = "" # '' if none was given
    place: str = "" # As the language model wrote it
    day: int | None = None # On which they have agreed to meet the player. None if they have not agreed on a day
    hour: int | None = None # From 0 to 24. Never without a day


@dataclass(frozen=True)
class WhoWaits:
    """What came of the answer. Both are empty if nobody waits, so the next step can be written"""
    now: list[WaitsForPlayer] # One for each place and time
    later: list[AgreedDay]


def _is_text(text: str) -> bool:
    """Language models write nothing in many ways, such as "none" """
    return bool(text) and text.casefold().strip(". ") not in NO_TEXT


def _text_or_nothing(value: Any) -> str:
    text = re.sub(r"\s+", " ", as_text(value))
    return text if _is_text(text) else ""


def read_meeting_day(value: Any) -> int | None:
    """54, "54" or "Day 54". None for anything without a number"""
    number = re.search(r"\d+", as_text(value))
    return int(number.group()) if number else None


def read_meeting_hour(value: Any) -> int | None:
    """20, "20", "20:00" or "8 PM". None for anything that is no hour of a day"""
    found = re.search(r"(\d+)(?::\d+)?\s*([ap])?", as_text(value).casefold())
    if not found:
        return None
    hour, half = int(found.group(1)), found.group(2)
    if half and hour <= 12:
        hour = hour % 12 + (12 if half == "p" else 0)
    return hour if hour <= 24 else None


def read_waiting(data: Any, names: list[str], player_name: str) -> tuple[dict[str, WaitingAnswer] | None, list[str]]:
    """The answer to the question for everybody who waits, or why it can't be used: only if it names somebody who is not in the story

    Args:
        names: who can wait
    """
    entries = data.get(WAITS) if isinstance(data, dict) else None
    entries = [entry if isinstance(entry, dict) else {"name": entry} for entry in (entries if isinstance(entries, list) else [entries])]
    read_name = name_reader(names)
    unknown = [name for name in (as_text(entry.get("name")) for entry in entries) if _is_text(name) and not read_name(name)]
    if unknown:
        return None, [f"{name} is not one of the people in the story, so {name} cannot wait for {player_name}." for name in dict.fromkeys(unknown)]
    found: dict[str, WaitingAnswer] = {}
    for entry in entries:
        name = read_name(entry.get("name"))
        if not name or name in found:
            continue
        day = read_meeting_day(entry.get(MEETING_DAY))
        found[name] = WaitingAnswer(_text_or_nothing(entry.get("reason")), _text_or_nothing(entry.get(WAITING_PLACE)), day,
                                    None if day is None else read_meeting_hour(entry.get(MEETING_HOUR)))
        if counted := _text_or_nothing(entry.get(HOW_COUNTED)):
            log.debug(f"How the day of {name} was counted: {counted}")
    return found, []


def _have_agreed_on_meeting(record: Record, waiting: WaitsForPlayer) -> bool:
    """With MeetAt. It takes the place of the waiting: they are at the place they agreed on, and at that time"""
    return record.meeting_with([waiter.person for waiter in waiting.people]) is not None


def why_nobody_waits_any_more(record: Record, story: Story, waiting: WaitsForPlayer, people: StoryPeople, day: int, days_waits: int, can_people_wait: bool) -> str:
    """Why the waiting is over now without the player. '' if it isn't. The game counts the hours and says when their time is over. If it doesn't,
    such as for somebody it can't find or with an older add-on, it is over by the day, once that time must have passed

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
    days = DAYS_ON_AGREED_DAY if waiting.is_agreed_day else days_waits
    if waiting.over_day is not None or (days and waiting.received_day is not None and day > waiting.received_day + days):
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
    if not told or BROUGHT in told or OVER in told or (waiting.place and not waiting.place_id):
        return
    is_at = next((text[len(IS_AT):].strip() for text in told if text.startswith(IS_AT)), None)
    if is_at is None: # The game finds nobody
        waiting.place, waiting.place_id, waiting.is_area = places.town_among(home_tags), "", True
        return
    building = places.find(is_at, hold, home_tags) if is_at else None
    has_other_place = building is not None and building.id != waiting.place_id # Otherwise, there is no way into the building
    waiting.place, waiting.place_id, waiting.is_area = is_at, building.id if building and has_other_place else "", building is None


def use_meetings(record: Record, meetings: list[Meeting], days_until_next: Callable[[], int], most_days: int) -> bool:
    """What was agreed on with MeetAt, or because of a story whose agreed day has come. For somebody in a running story, this is like waiting for
    the player because of the story: it doesn't go on before the meeting, unless that is too far away. If the player has missed it, they
    remember it, and everybody in the story hears about it in the next step. Whoever waits for the player already no longer does, as the
    meeting takes the place of it

    Args:
        days_until_next: draws after how many days a story goes on after they have met
        most_days: Longest Time Between Steps

    Returns:
        whether the player has just missed a meeting that counts for a story. Not after a save was loaded, when the game names all of them anew
    """
    before, record.meetings = record.meetings, meetings
    today = record.current_day or 0
    was_just_missed = False
    for story in record.stories:
        for waiting in story.open_waitings():
            if _have_agreed_on_meeting(record, waiting):
                record.end_waiting(story, waiting, MEETING_INSTEAD)
        agreed_days = story.agreed_days()
        for agreed in [agreed for agreed in agreed_days if record.meeting_with([agreed.person])]: # The game takes care of it now, so Mantella doesn't ask again
            agreed_days.remove(agreed)
            story.version += 1
            log.info(f"{agreed.person.name} has agreed on a meeting with {record.player_name} in the game, which takes the place of Day {agreed.day} for {story.title}")
    for story in record.stories:
        newest = story.step_about_player()
        if newest is None or story.cut_short_day is not None:
            continue
        step, members = newest[1], story.people()
        if story.is_over(): # Only the meetings that came of it. What else they agree on has nothing to do with it any more
            members = [waiter.person for waiting in step.waitings if waiting.how_it_ended == MEETING_INSTEAD for waiter in waiting.people]
        has_missed = False
        for place in dict.fromkeys(meeting.place for meeting in meetings if meeting.was_missed):
            missed = [Waiter(person, meeting.reason) for meeting in meetings if meeting.was_missed and meeting.place == place
                      for person in members if record.is_meeting_of(person, meeting) and _is_missed_now(record, before, meeting, story)]
            if missed:
                has_missed = True
                was_just_missed |= any(record.is_meeting_of(waiter.person, meeting) for waiter in missed for meeting in before)
                record.note_meeting(story, missed, place, NOT_COME)
                log.info(f"{names_text([waiter.person.name for waiter in missed])} waited for {record.player_name} at {place}, as agreed. This counts for {story.title}")
        had_meeting = any(record.is_meeting_of(person, meeting) for meeting in before if not meeting.was_missed for person in members)
        if (had_meeting and not has_missed and not story.is_over() and story.next_step_day <= today
                and record.meeting_before_next_step(story, most_days) is None): # They have met, or it was called off
            next_day, agreed_day = today + days_until_next(), step.next_agreed_day(today)
            story.move_next_step(step, next_day if agreed_day is None else min(next_day, agreed_day), today)
    return was_just_missed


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

    def ask(self, store: StoryStore, number: int) -> WhoWaits:
        """Asks who waits for the player now or meets them later, and saves it. Raises StoryRequestFailed if there was no usable answer"""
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
        answers = self.__request(store, story, people, can_wait, player_name, today, ticket.cancel_check(store)) if can_wait else {}
        by_name = {character.name: character for character in reversed(can_wait)}
        with store.changing() as record:
            saved = record.story(number)
            if saved is None or not ticket.is_valid(record):
                raise RequestCancelled("The story has changed in the meantime.")
            return self.__use(record, saved, [(by_name[name], answer) for name, answer in answers.items()], people, context.settings.longest)

    def __use(self, record: Record, story: Story, answers: list[tuple[Character, WaitingAnswer]], people: StoryPeople, most_days: int) -> WhoWaits:
        """Lets those wait whose time has come, or who have no agreed day. If the others are to meet the player soon enough, the story waits for that
        day, on which Mantella asks again. After the last step, no day is too far away, as there is no story to hold up"""
        step, today = story.steps[-1], record.current_day or 0
        last_day = None if story.is_over() else story.first_due_day() + most_days
        later: list[AgreedDay] = []
        groups: dict[tuple[str, bool, int | None], WaitsForPlayer] = {}
        for character, answer in answers:
            person = character.person
            if any(waiting.has(person) for waiting in step.open_waitings) or record.meeting_with([person]):
                log.info(f"{person.name} already waits for {record.player_name}, or meets them as agreed on in the game")
                continue
            if answer.day is not None and answer.day > today:
                if last_day is None or answer.day <= last_day:
                    later.append(AgreedDay(person, answer.day))
                else:
                    log.info(f"{person.name} has agreed to meet {record.player_name} on Day {answer.day}. {story.title} goes on before that, as it waits until Day {last_day} at the latest")
                continue
            is_agreed_day = answer.day == today # A day that is over without a meeting counts like none: nobody was sent to the place
            hour = answer.hour if is_agreed_day else None
            place = self.__find_place(answer.place, story.hold, character)
            waiting = groups.setdefault((place.id if place else "", is_agreed_day, hour), WaitsForPlayer(
                [], today, place.name if place else "", place.id if place else "", round=step.last_round + 1, is_agreed_day=is_agreed_day, hour=hour))
            waiting.people.append(Waiter(person, answer.reason, was_with_player=is_with_player(person, people)))
        now = list(groups.values())
        if now or later or step.agreed or step.asks_who_waits: # Otherwise, nothing changes
            story.version += 1
        step.waitings += now
        step.agreed = later
        step.asks_who_waits = step.is_ending and bool(later)
        if later and not story.is_over():
            story.move_next_step(step, min(agreed.day for agreed in later), today)
        for waiting in now:
            log.info(f"{names_text(waiting.names)} wait{'s' if len(waiting.people) == 1 else ''} for {record.player_name}{f' {waiting.where}' if waiting.where else ''}"
                     f"{'' if waiting.hour is None else f' at {hour_text(waiting.hour)}'} because of {story.title}. "
                     + " ".join(f"{waiter.person.name}: {waiter.reason or 'no reason given'}" for waiter in waiting.people))
        for agreed in later:
            log.info(f"{agreed.person.name} has agreed to meet {record.player_name} on Day {agreed.day} because of {story.title}")
        if not now and not later:
            log.info(f"Nobody waits for {record.player_name} because of {story.title}")
        return WhoWaits(now, later)

    def __request(self, store: StoryStore, story: Story, people: StoryPeople, can_wait: list[Character], player_name: str, today: int,
                  is_cancelled: Callable[[], bool]) -> dict[str, WaitingAnswer]:
        context = self.__get_context()
        places: Places = context.game.places
        places.wait_until_known(SECONDS_FOR_PLACES)
        steps_kept = len(story.steps) + (1 if story.is_over() else 0) # They also remember having waited in vain after the last step
        bios = StoryBios(context, store, people, story, steps_kept)
        values = {"player_name": player_name, "this_day": str(today), "language": context.language}
        request = StoryRequest(context.config, context.judge_client(), JUDGE, WHO_WAITS, values, {IS_OVER} if story.is_over() else ())
        prompt = request.build({"story": form_text(story), "steps": steps_text(story.steps, player_name), "people": "\n\n".join(bios.describe(character) for character in can_wait),
                                "places": places_text(places.names_in(story.hold))})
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
