"""The messages of the game for World Stories and World Events, and the replies to them.

The daily message says which playthrough, day and hold it is. The reply can ask about people, and for the quest checks. The game answers
with the second message, and the reply to that can ask about more people. With the third one, the game asks for news of the people who want
to talk to the player, and waits for it. The reply to the daily message can also ask for the game's list of indoor places, which comes in a
message of its own. All of them can also arrive during a conversation.
"""
from typing import Any, Iterable

from src import utils
from src.http.communication_constants import communication_constants as comm_consts
from src.world_stories.daily_work import GameReply
from src.world_stories.game_news import GameNews
from src.world_stories.places import Place
from src.world_stories.story import PersonRef, clean_id, without_repeats
from src.world_stories.story_people import Answer

# What the add-on says about a person, as one number (MantellaQuestChecks.AskAboutPeople)
EXISTS = 1
DEAD = 2
CHILD = 4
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
        answers.append(Answer(PersonRef.of(name, base_id, ref_id), day, exists=bool(signs & EXISTS), is_dead=bool(signs & DEAD), is_child=bool(signs & CHILD),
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
    """Whether the add-on can let people come to the player. An older one doesn't say so"""
    return message.get(comm_consts.KEY_WORLDSTORIES_CANCOME) is True


def read_news_id(message: dict[str, Any]) -> str:
    """Which news the game has already. '' if none, such as after a save was loaded"""
    return str(message.get(comm_consts.KEY_WORLDSTORIES_NEWSID) or "")


def write_news(message: dict[str, Any], news: GameNews | None) -> dict[str, Any]:
    """The reply to the game's request for news.

    Args:
        message: the request
        news: None if there is none: a newer request has taken its place, which the game waits for instead
    """
    reply = {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_WORLDSTORIES, comm_consts.KEY_WORLDSTORIES_ASKQUESTS: False, comm_consts.KEY_WORLDSTORIES_ASKNEWS: False}
    if news is None:
        return reply
    reply |= {comm_consts.KEY_WORLDSTORIES_NEWSNUMBER: message.get(comm_consts.KEY_WORLDSTORIES_NEWSNUMBER, 0), comm_consts.KEY_WORLDSTORIES_NEWSID: news.id,
              comm_consts.KEY_WORLDSTORIES_ASKNEWS: not news.is_over, **_write_people(news.can_come)}
    if news.messages:
        reply[comm_consts.KEY_WORLDSTORIES_MESSAGES] = list(news.messages)
    return reply
