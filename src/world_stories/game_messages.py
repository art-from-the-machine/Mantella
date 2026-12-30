"""The messages of the game for World Stories and World Events, and the replies to them.

The daily message says which playthrough, day and hold it is. The reply can ask about people, and for the quest checks. The game answers
with the second message, and the reply to that can ask about more people. With the third one, the game asks for news of the people who want
to talk to the player or wait for them, and waits for it. The reply to the daily message can also ask for the game's list of indoor places, which comes in a
message of its own. All of them can also arrive during a conversation.
"""
from typing import Any, Iterable

from src import utils
from src.http.communication_constants import communication_constants as comm_consts
from src.world_stories.daily_work import GameReply
from src.world_stories.game_news import GameNews, NewsRequest
from src.world_stories.places import Place
from src.world_stories.story import Meeting, PersonRef, clean_id, without_repeats
from src.world_stories.story_journal import JournalStory
from src.world_stories.story_people import HOLD_NAMES, HOLDS_BY_ID, Answer

# What the add-on says about a person, as one number (MantellaQuestChecks.AskAboutPeople)
EXISTS = 1
DEAD = 2
FOLLOWER = 8
NEARBY = 16 # In memory, so the next one could be read
HIDDEN = 32


def read_day(message: dict[str, Any]) -> int | None:
    day = message.get(comm_consts.KEY_WORLDSTORIES_DAY)
    return int(day) if isinstance(day, (int, float)) and not isinstance(day, bool) and day >= 0 else None


def read_hold_id(message: dict[str, Any]) -> str:
    """The last six digits of the game's identifier of the hold. '' if the add-on doesn't know the hold yet"""
    hold = message.get(comm_consts.KEY_WORLDSTORIES_HOLD)
    if not isinstance(hold, (int, float)) or isinstance(hold, bool) or not int(hold):
        return ""
    return f"{int(hold) & 0xFFFFFF:06X}"


def is_without_conversation(message: dict[str, Any]) -> bool:
    """A save was loaded in which no conversation is running"""
    return message.get(comm_consts.KEY_WORLDSTORIES_NOCONVERSATION) is True


def read_people(message: dict[str, Any]) -> list[PersonRef]:
    """Everybody in a conversation besides the player, from the message that starts it or adds somebody"""
    people: list[PersonRef] = []
    for actor in message.get(comm_consts.KEY_ACTORS) or []:
        if actor.get(comm_consts.KEY_ACTOR_ISPLAYER) or not actor.get(comm_consts.KEY_ACTOR_NAME):
            continue
        base_id, ref_id = (utils.convert_to_skyrim_hex_format(str(actor.get(key) or 0)) for key in (comm_consts.KEY_ACTOR_BASEID, comm_consts.KEY_ACTOR_REFID))
        people.append(PersonRef.of(actor[comm_consts.KEY_ACTOR_NAME], *("" if not int(form_id, 16) else form_id for form_id in (base_id, ref_id))))
    return people


def read_answers(message: dict[str, Any], day: int) -> list[Answer]:
    """One text per person: "17|0001A2B3|Hulda". Texts that can't be read are left out"""
    names, base_ids, texts = (message.get(key) or [] for key in (comm_consts.KEY_WORLDSTORIES_NAMES, comm_consts.KEY_WORLDSTORIES_BASEIDS, comm_consts.KEY_WORLDSTORIES_ANSWERS))
    ref_ids = message.get(comm_consts.KEY_WORLDSTORIES_REFIDS) or []
    if not (len(names) == len(base_ids) == len(texts) == len(ref_ids)):
        return []
    answers: list[Answer] = []
    for name, base_id, ref_id, text in zip(names, base_ids, ref_ids, texts):
        parts = str(text).split("|", 2)
        if len(parts) != 3 or not parts[0].isdigit() or not name:
            continue
        signs = int(parts[0])
        found_id = clean_id(parts[1])
        answers.append(Answer(PersonRef.of(name, base_id, ref_id), day, exists=bool(signs & EXISTS), is_dead=bool(signs & DEAD),
                              is_follower=bool(signs & FOLLOWER), is_hidden=bool(signs & HIDDEN) if signs & NEARBY else None,
                              game_name=parts[2].strip(), game_ref_id="" if found_id == "000000" else found_id))
    return answers


def merge_replies(replies: list[GameReply]) -> GameReply:
    """The questions of World Stories and World Events in one reply. Nobody is asked about twice, as both get every answer"""
    return GameReply(without_repeats(person for reply in replies for person in reply.people), any(reply.wants_quest_checks for reply in replies),
                     any(reply.asks_for_news for reply in replies), any(reply.wants_places for reply in replies))


def write_reply(reply: GameReply) -> dict[str, Any]:
    return {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_WORLDSTORIES, comm_consts.KEY_WORLDSTORIES_ASKQUESTS: reply.wants_quest_checks,
            comm_consts.KEY_WORLDSTORIES_ASKNEWS: reply.asks_for_news, comm_consts.KEY_WORLDSTORIES_ASKPLACES: reply.wants_places, **_write_people(reply.people)}


def _write_people(people: Iterable[PersonRef]) -> dict[str, list[str]]:
    """Missing for nobody, as the add-on can't read an empty list"""
    people = list(people)
    if not people:
        return {}
    return {comm_consts.KEY_WORLDSTORIES_NAMES: [person.name for person in people], comm_consts.KEY_WORLDSTORIES_BASEIDS: [person.base_id for person in people],
            comm_consts.KEY_WORLDSTORIES_REFIDS: [person.ref_id for person in people]}


# --- The places where somebody can wait for the player ---

def can_meet(message: dict[str, Any]) -> bool:
    """Whether the add-on can let people wait for the player in a building. An older one doesn't say so"""
    return message.get(comm_consts.KEY_WORLDSTORIES_CANMEET) is True


def read_places(message: dict[str, Any]) -> list[str]:
    places = message.get(comm_consts.KEY_WORLDSTORIES_PLACES)
    return places if isinstance(places, list) else []


def read_hold_names(message: dict[str, Any]) -> dict[str, str]:
    """The tag of each hold -> what the game calls it, from the message with the list of places. The English names for those it doesn't name"""
    names = dict(HOLD_NAMES)
    for line in message.get(comm_consts.KEY_WORLDSTORIES_HOLDNAMES) or []:
        form_id, _, name = str(line).partition("|")
        if form_id.isdigit() and name.strip() and (hold := HOLDS_BY_ID.get(f"{int(form_id) & 0xFFFFFF:06X}")):
            names[hold] = name.strip()
    return names


def read_place_here(message: dict[str, Any]) -> str:
    """The ID of the building the player is in, if somebody from a story waits for them there. In the messages of a conversation"""
    return str((message.get(comm_consts.KEY_CONTEXT) or {}).get(comm_consts.KEY_CONTEXT_STORYPLACE) or "")


def read_place_question(message: dict[str, Any]) -> str | None:
    """The place of a meeting that could not be looked up before the list was there. None if the list comes without a question"""
    return str(message.get(comm_consts.KEY_WORLDSTORIES_PLACENAME) or "") if comm_consts.KEY_WORLDSTORIES_PLACENUMBER in message else None


def write_place(message: dict[str, Any], place: Place | None) -> dict[str, Any]:
    """The reply to that question"""
    return write_reply(GameReply()) | {comm_consts.KEY_WORLDSTORIES_PLACENUMBER: message[comm_consts.KEY_WORLDSTORIES_PLACENUMBER],
                                       comm_consts.KEY_WORLDSTORIES_PLACEID: place.id if place else "",
                                       comm_consts.KEY_WORLDSTORIES_PLACENAME: place.name if place else message.get(comm_consts.KEY_WORLDSTORIES_PLACENAME) or ""}


# --- The request for news, which stays open until there is some ---

def can_people_come(message: dict[str, Any]) -> bool:
    """Whether the add-on can let people from stories come to the player and wait for them. An older one doesn't say so"""
    return message.get(comm_consts.KEY_WORLDSTORIES_CANCOMEANDWAIT) is True


def has_waiting(message: dict[str, Any]) -> bool:
    """Whether people from stories wait for the player in this save, or stories are in the journal. Then the game has to hear about it if they no longer
    do, or no longer are"""
    return message.get(comm_consts.KEY_WORLDSTORIES_HASWAITING) is True


def read_news_id(message: dict[str, Any]) -> str:
    """Which news the game has already. '' if none, such as after a save was loaded"""
    return str(message.get(comm_consts.KEY_WORLDSTORIES_NEWSID) or "")


def read_news_request(message: dict[str, Any]) -> NewsRequest:
    """What the game says with its request: also what it could do about each person who waits, and everything agreed on with MeetAt, each as
    "1|base ID|reference ID|name|place|reason", with 2 instead of 1 if the player has missed it. The IDs are plain numbers. The days of the meetings
    are in a list of their own with the same order, which an older add-on doesn't send"""
    names, base_ids, ref_ids, texts = (message.get(key) or [] for key in (comm_consts.KEY_WORLDSTORIES_NAMES, comm_consts.KEY_WORLDSTORIES_BASEIDS,
                                                                          comm_consts.KEY_WORLDSTORIES_REFIDS, comm_consts.KEY_WORLDSTORIES_ANSWERS))
    is_complete = len(names) == len(base_ids) == len(ref_ids) == len(texts)
    answers = tuple((PersonRef.of(name, base_id, ref_id), str(text)) for name, base_id, ref_id, text in zip(names, base_ids, ref_ids, texts)) if is_complete else ()
    meetings: list[Meeting] = []
    lines, days = (message.get(key) or [] for key in (comm_consts.KEY_WORLDSTORIES_MEETINGS, comm_consts.KEY_WORLDSTORIES_MEETINGDAYS))
    for line, day in zip(lines, days if len(days) == len(lines) else [""] * len(lines)):
        parts = str(line).split("|", 5)
        if len(parts) == 6 and parts[0] in ("1", "2") and parts[3]:
            base_id, ref_id = (utils.convert_to_skyrim_hex_format(number) if number.lstrip("-").isdigit() and int(number) else "" for number in parts[1:3])
            meetings.append(Meeting(PersonRef.of(parts[3], base_id, ref_id), parts[4], parts[5].strip(), was_missed=parts[0] == "2", day=int(day) if str(day).isdigit() else None))
    return NewsRequest(read_news_id(message), answers, tuple(meetings))


def write_news(message: dict[str, Any], news: GameNews | None) -> dict[str, Any]:
    """The reply to the game's request for news.

    Args:
        message: the request
        news: None if there is none: a newer request has taken its place, which the game waits for instead, or there was a problem. The game then
            keeps the news it has
    """
    reply = {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_WORLDSTORIES, comm_consts.KEY_WORLDSTORIES_ASKQUESTS: False, comm_consts.KEY_WORLDSTORIES_ASKNEWS: False}
    if news is None:
        return reply
    reply |= {comm_consts.KEY_WORLDSTORIES_NEWSNUMBER: message.get(comm_consts.KEY_WORLDSTORIES_NEWSNUMBER, 0), comm_consts.KEY_WORLDSTORIES_NEWSID: news.id,
              comm_consts.KEY_WORLDSTORIES_ASKNEWS: not news.is_over, **_write_people(news.can_come)}
    if news.messages:
        reply[comm_consts.KEY_WORLDSTORIES_MESSAGES] = list(news.messages)
    if news.waiting:
        reply |= {comm_consts.KEY_WORLDSTORIES_WAITNAMES: [waits.person.name for waits in news.waiting],
                  comm_consts.KEY_WORLDSTORIES_WAITBASEIDS: [waits.person.base_id for waits in news.waiting],
                  comm_consts.KEY_WORLDSTORIES_WAITREFIDS: [waits.person.ref_id for waits in news.waiting],
                  comm_consts.KEY_WORLDSTORIES_WAITPLACES: [waits.place_id for waits in news.waiting],
                  comm_consts.KEY_WORLDSTORIES_WAITLINES: [waits.line for waits in news.waiting],
                  comm_consts.KEY_WORLDSTORIES_WAITIDS: [waits.waiting_id for waits in news.waiting],
                  comm_consts.KEY_WORLDSTORIES_WAITPLACENAMES: [waits.place_name for waits in news.waiting],
                  comm_consts.KEY_WORLDSTORIES_WAITREASONS: [waits.reason for waits in news.waiting],
                  comm_consts.KEY_WORLDSTORIES_WAITDAYS: [_number_text(waits.day) for waits in news.waiting],
                  comm_consts.KEY_WORLDSTORIES_WAITHOURS: [_number_text(waits.hour) for waits in news.waiting],
                  comm_consts.KEY_WORLDSTORIES_DAYSWAITS: news.days_waits}
    if news.story_meetings:
        reply[comm_consts.KEY_WORLDSTORIES_STORYMEETINGS] = list(news.story_meetings)
    return reply | _write_journal(news.journal)


def _write_journal(stories: Iterable[JournalStory]) -> dict[str, list[str]]:
    """Missing without a story. The people of all stories are in one list, one story after the other, and each story says how many are its own"""
    stories = list(stories)
    if not stories:
        return {}
    reply = {comm_consts.KEY_WORLDSTORIES_JOURNALNUMBERS: [str(story.number) for story in stories],
             comm_consts.KEY_WORLDSTORIES_JOURNALSTEPS: [story.step_id for story in stories],
             comm_consts.KEY_WORLDSTORIES_JOURNALTITLES: [story.title for story in stories],
             comm_consts.KEY_WORLDSTORIES_JOURNALTEXTS: [story.text for story in stories],
             comm_consts.KEY_WORLDSTORIES_JOURNALENDED: ["1" if story.has_ended else "0" for story in stories],
             comm_consts.KEY_WORLDSTORIES_JOURNALCOUNTS: [str(len(story.people)) for story in stories]}
    people = [person for story in stories for person in story.people]
    if people:
        reply |= {comm_consts.KEY_WORLDSTORIES_JOURNALNAMES: [person.name for person in people],
                  comm_consts.KEY_WORLDSTORIES_JOURNALBASEIDS: [person.base_id for person in people],
                  comm_consts.KEY_WORLDSTORIES_JOURNALREFIDS: [person.ref_id for person in people]}
    return reply


def _number_text(number: int | None) -> str:
    """The lists of the game's scripts are all lists of texts. "-1" for no number"""
    return str(-1 if number is None else number)
