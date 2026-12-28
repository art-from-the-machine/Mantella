"""The two messages of the game for World Stories and World Events, and the reply to them.

The daily message says which playthrough, day and hold it is. The reply can ask about people, and for the quest checks. The game answers
with the second message, and the reply to that can ask about more people. Both can also arrive during a conversation.
"""
from typing import Any

from src import utils
from src.http.communication_constants import communication_constants as comm_consts
from src.world_stories.daily_work import GameReply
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
    return GameReply(without_repeats(person for reply in replies for person in reply.people), any(reply.wants_quest_checks for reply in replies))


def write_reply(reply: GameReply) -> dict[str, Any]:
    message: dict[str, Any] = {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_WORLDSTORIES, comm_consts.KEY_WORLDSTORIES_ASKQUESTS: reply.wants_quest_checks}
    if reply.people:
        message[comm_consts.KEY_WORLDSTORIES_NAMES] = [person.name for person in reply.people]
        message[comm_consts.KEY_WORLDSTORIES_BASEIDS] = [person.base_id for person in reply.people]
        message[comm_consts.KEY_WORLDSTORIES_REFIDS] = [person.ref_id for person in reply.people]
    return message
