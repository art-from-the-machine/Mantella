from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar
from src.config.config_loader import ConfigLoader
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.conversation.shout_timer import ShoutTimer

log = get_topic_logger(LogTopic.GAME_MASTER)

if TYPE_CHECKING:
    from src.character_manager import Character

NOBODY_NEARBY = "nobody"
BUSY_NEARBY = "{name} (busy right now and can't join in)" # In {nearby}: someone there who can hear, but can't talk now
CANT_JOIN_NEARBY = "{name} (nearby, but can't join in)" # In {nearby}: someone there who can hear, but whom the Shout Mode page's Who Can Join keeps out
SHOUT_NEARBY_CRITERIA = "skyrim_shout_decision_nearby_criteria"

# Newcomers Remember (Conversation page): what someone who joins by shouting heard before they joined
NEWCOMERS_REMEMBER_SINCE_SHOUT = 0 # Everything since the player started shouting
NEWCOMERS_REMEMBER_LAST_LINE = 1 # Only the player's last line and what was said after it
NEWCOMERS_REMEMBER_EVERYTHING = 2 # The whole conversation
NEWCOMERS_REMEMBER_CHOICES = (NEWCOMERS_REMEMBER_SINCE_SHOUT, NEWCOMERS_REMEMBER_LAST_LINE, NEWCOMERS_REMEMBER_EVERYTHING)


def _names_with_reasons(names: list[Any], reasons: list[Any]) -> list[tuple[str, str]]:
    """(name, why) for each name the game sent, without empty names. reasons is in the same order and may be shorter"""
    return [(str(name), str(reasons[index]) if index < len(reasons) else "") for index, name in enumerate(names) if str(name).strip()]


@dataclass
class EventPerson:
    """Someone near the conversation who is not part of it yet: a nearby NPC, or the bystander player of an NPC Event"""
    name: str # The label shown to the LLMs. People with the same name get 'Name (2)', 'Name (3)', ...
    refid: int # As sent by the game, so it can be sent back unchanged
    ref_id: str # Character.ref_id, to recognise them when they join the conversation


@dataclass
class AnswerDue:
    """Someone a line was spoken to, or who is part of an event, and who has not answered it yet"""
    name: str
    speaker: str # Who said the line. Empty for an event
    is_protected: bool # Spoken to by the player, or part of an event or direction, or in the conversation with "Everyone in the conversation": owed to
                       # the player. "Only people who haven't answered you yet" drops the others (owed to an NPC) at the reply limit
    others: list[str] = field(default_factory=list) # The others the same line was aimed at. Empty unless it was aimed at several people


@dataclass(kw_only=True)
class TurnAnswers:
    """Who still has to speak before the player's turn (or before a watched NPC Event ends), in any Game Master conversation.
    Shout keeps its own (ShoutState), as it also clears it when someone could not join"""
    still_to_answer: dict[str, AnswerDue] = field(default_factory=dict) # By ref id: who a line was aimed at and has not answered it yet
    analysed_line: tuple[int, str] | None = field(default=None, repr=False) # The last line the Game Master was asked about (who it was aimed at), so it is asked once

    def add_still_to_answer(self, people: list[tuple[str, str]], speaker: str, is_protected: bool):
        """A line was aimed at these people. Each of them answers before the player gets the turn

        Args:
            people (list[tuple[str, str]]): the (ref id, name) of each
            speaker (str): who said the line. Empty for an event
            is_protected (bool): the player said it, or it is an event or a direction (see AnswerDue)
        """
        names = [name for _ref_id, name in people]
        for ref_id, name in people:
            known = self.still_to_answer.get(ref_id)
            others = [n for n in names if n != name]
            self.still_to_answer[ref_id] = AnswerDue(name, speaker, is_protected or bool(known and known.is_protected), others)

    def take_still_to_answer(self, ref_id: str) -> AnswerDue | None:
        """They speak now, so they no longer have to answer. None if they did not have to"""
        return self.still_to_answer.pop(ref_id, None)

    def drop_unprotected_answers(self) -> list[str]:
        """The NPCs have reached their limit of replies in a row, or the Game Master gives the player the turn: only the people the player spoke to,
        or who are part of an event or a direction, still answer

        Returns:
            list[str]: the names of the people who no longer have to answer
        """
        dropped = [ref_id for ref_id, due in self.still_to_answer.items() if not due.is_protected]
        return [self.still_to_answer.pop(ref_id).name for ref_id in dropped]

    def drop_answers(self, ref_ids: set[str]) -> list[str]:
        """These people no longer have to answer, e.g. they have reached Most Replies per Person

        Returns:
            list[str]: the names of those of them who had to answer
        """
        return [self.still_to_answer.pop(ref_id).name for ref_id in list(self.still_to_answer) if ref_id in ref_ids]


@dataclass(kw_only=True)
class Bystanders:
    """The people near a conversation who are not part of it, any of whom the Game Master may draw in.
    The Game Master picks who a line is aimed at, the game adds them in one step, and the first of them speaks next"""
    LOG_PREFIX: ClassVar[str] = "Nearby"
    nearby: list[EventPerson] = field(default_factory=list)
    pending_add: EventPerson | None = None # Picked by the Game Master. Can only speak once the game has added them. None: nobody waits to be added
    pending_others: list[EventPerson] = field(default_factory=list) # The others the same line was aimed at, added in the same step as pending_add
    join_order: list[str] = field(default_factory=list) # The ref ids of the last people asked for, the first speaker first
    forced_speaker_ref_id: str = "" # Has just joined, so speaks next without asking the Game Master
    logged_nearby: list[str] | None = None # None until first logged, so "nobody" is logged too
    busy: list[tuple[str, str]] = field(default_factory=list) # (name, why) of the people nearby who are busy: in a scene or in game dialogue with the player
    logged_busy: list[str] = field(default_factory=list, repr=False)
    cant_join: list[tuple[str, str]] = field(default_factory=list) # (name, why) of the people nearby who can hear but can't join: too far for Joining Distance, out of sight, a follower
    logged_cant_join: list[str] = field(default_factory=list, repr=False)
    is_nearby_known: bool = True # False right after Shout was switched on, until the game sends who is nearby: it is still looking
    logged_looking: bool = field(default=False, repr=False) # "still looking" was logged

    def pending_adds(self) -> list[EventPerson]:
        """Everyone who waits to be added by the game, the one who speaks first at the front"""
        return ([self.pending_add] if self.pending_add else []) + self.pending_others

    def request_adds(self, people: list[EventPerson]):
        """The game is asked to add these people in one step. The first of them who joins speaks next"""
        self.pending_add = people[0] if people else None
        self.pending_others = list(people[1:])
        self.join_order = [p.ref_id for p in people]

    def _drop_pending(self, person: EventPerson):
        """They no longer wait to be added. The next one waiting moves up, so pending_add is only None when nobody waits"""
        if self.pending_add is person:
            self.pending_add = self.pending_others.pop(0) if self.pending_others else None
        else:
            self.pending_others = [p for p in self.pending_others if p is not person]

    def _join_rank(self, ref_id: str) -> int:
        return self.join_order.index(ref_id) if ref_id in self.join_order else len(self.join_order)

    def update_busy(self, names: list[Any], reasons: list[Any]):
        """The people nearby the game found busy now: in a scene or in game dialogue with the player. They can hear the conversation,
        but can't join it, so the Game Master never picks them. The NPCs' prompts name them as busy ({nearby}), so nobody takes a line said to
        them for one said to someone else. Replaces the list from the last request

        Args:
            reasons (list[Any]): in the same order, why each is busy, as the game words it. Only logged
        """
        self.busy = _names_with_reasons(names, reasons)

    def update_cant_join(self, names: list[Any], reasons: list[Any]):
        """The people nearby the game found who can hear the conversation but can't join it: the Shout Mode page's Who Is Nearby reaches them,
        Who Can Join doesn't (too far for Joining Distance, out of sight, or a follower with Include Followers off). The Game Master never picks
        them. The NPCs' prompts name them as unable to join ({nearby}), so nobody waits for them to answer. Replaces the list from the last request

        Args:
            reasons (list[Any]): in the same order, why each can't join, as the game words it. Only logged
        """
        self.cant_join = _names_with_reasons(names, reasons)

    def present_nearby(self) -> list[EventPerson]:
        """The nearby people who are still near the conversation"""
        return list(self.nearby)

    def nearby_people(self, config: ConfigLoader, participant_names: list[str]) -> list[EventPerson]:
        """The nearby people, without anyone named like someone in the conversation, as the LLMs could not tell the two apart
        (e.g. the scene's 'Whiterun Guard' was labelled 'Whiterun Guard (2)' in the check, so the other guard nearby is 'Whiterun Guard' too)

        Args:
            participant_names (list[str]): the names of everyone in the conversation, as in game
        """
        taken_names = {name.lower() for name in participant_names}
        return [p for p in self.present_nearby() if p.name.lower() not in taken_names]

    def nearby_choices(self, config: ConfigLoader, participant_names: list[str], npc_count: int, has_player: bool = True) -> list[EventPerson]:
        """The nearby people the Game Master may draw in right now

        Args:
            has_player (bool): the player is in the conversation (not while they watch an NPC Event)
        """
        return self.nearby_people(config, participant_names)

    def nearby_text(self, config: ConfigLoader, participant_names: list[str], extra: list[EventPerson] | None = None) -> str:
        """The {nearby} prompt variable

        Args:
            extra (list[EventPerson] | None): named after the people nearby, e.g. the player watching an NPC Event once the scene's people can notice them
        """
        names = [p.name for p in self.nearby_people(config, participant_names) + (extra or [])]
        taken_names = {name.lower() for name in participant_names + names}
        busy = [(name, why) for name, why in self.busy if name.lower() not in taken_names]
        logged_busy = sorted(f"{name} ({why})" if why else name for name, why in busy)
        if logged_busy != self.logged_busy:
            self.logged_busy = logged_busy
            log.info(f"{self.LOG_PREFIX}: busy nearby now, they can hear but can't join: {', '.join(logged_busy) or NOBODY_NEARBY}")
        taken_names |= {name.lower() for name, _why in busy}
        cant_join = [(name, why) for name, why in self.cant_join if name.lower() not in taken_names]
        logged_cant_join = sorted(f"{name} ({why})" if why else name for name, why in cant_join)
        if logged_cant_join != self.logged_cant_join:
            self.logged_cant_join = logged_cant_join
            log.info(f"{self.LOG_PREFIX}: nearby now but can't join, they can hear: {', '.join(logged_cant_join) or NOBODY_NEARBY}")
        if not self.is_nearby_known:
            # Nobody can be picked yet, but that doesn't mean nobody is there
            if not self.logged_looking:
                self.logged_looking = True
                log.info(f"{self.LOG_PREFIX}: the game is still looking for who is nearby")
        elif sorted(names) != self.logged_nearby: # Logged when someone comes or goes, not each time people move and the order changes
            self.logged_nearby = sorted(names)
            log.info(f"{self.LOG_PREFIX}: nearby now: {', '.join(names) or NOBODY_NEARBY}")
        return ", ".join(names + [BUSY_NEARBY.format(name=name) for name, _why in busy]
                         + [CANT_JOIN_NEARBY.format(name=name) for name, _why in cant_join]) or NOBODY_NEARBY

    def nearby_criteria(self, config: ConfigLoader, is_said_to_room: bool = False) -> tuple[str, str, set[str]]:
        """The decision model's criteria for choosing someone nearby: (prompt type, text, the conditions of its conditional blocks that are true)

        Args:
            is_said_to_room (bool): the player said something out loud with nobody in the conversation yet
        """
        raise NotImplementedError

    def apply_add_failed(self, refid: int, reason: str = "") -> bool:
        """The game could not add the person picked

        Args:
            reason (str): why, as the game sent it (e.g. "in a scene"). Only logged

        Returns:
            bool: True if they were waiting to be added
        """
        person = next((p for p in self.pending_adds() if p.refid == refid), None) if refid else None
        if not person:
            return False
        because = f": {reason}" if reason else ""
        log.info(f"{self.LOG_PREFIX}: {person.name} could not be added to the conversation{because}")
        self.nearby = [p for p in self.nearby if p.refid != refid]
        self._drop_pending(person)
        return True

    def on_npc_joined(self, ref_id: str) -> bool:
        """An NPC joined the conversation: the person the Game Master picked, or anyone the player added

        Returns:
            bool: True if they were waiting to be added. The first of the people asked for who joins speaks next
        """
        self.nearby = [p for p in self.nearby if p.ref_id != ref_id]
        person = next((p for p in self.pending_adds() if p.ref_id == ref_id), None)
        if not person:
            return False
        self._drop_pending(person)
        if not self.forced_speaker_ref_id or self._join_rank(ref_id) < self._join_rank(self.forced_speaker_ref_id):
            self.forced_speaker_ref_id = ref_id
        return True


@dataclass(kw_only=True)
class ShoutState(Bystanders, TurnAnswers):
    """Shout: anyone near the player can answer them or join in. The game sends who is nearby with each request,
    and the limits below decide when the Game Master may draw one of them in.
    NPC Events run in Shout from the start, so it is also who can join a scene the player watches (the game finds them with the NPC Event's rules)"""
    LOG_PREFIX: ClassVar[str] = "Shout"
    max_people: int = 6 # Nobody new joins once the conversation has this many people, the player included
    start_marker: int | None = None # The token marking the last message before Shout was turned on. Newcomers hear everything after it. None if nothing was said
    answering_pick: bool = False # The pending pick answers the player's line
    answer_again: bool = False # The person picked to answer the player could not be added: the turn starts again without anyone nearby
    failed_refids: set[int] = field(default_factory=set) # Could not be added. Left out until they drop off the game's nearby list
    game_master_offer: list[EventPerson] | None = field(default=None, repr=False) # While the Game Master's prompt is built: who it may pick this time
    characters: dict[int, "Character"] = field(default_factory=dict, repr=False) # The nearby people the game sent in full, by refid. Kept while Shout is on
    max_described: int = 6 # Most People Described: how many of the nearest people the Game Master gets the bios and memories of
    max_answering: int = 5 # People Who Must Answer a Group Line: how many answer a line aimed at a group. People the line names always answer
    answer_first_ref_id: str = "" # Someone in the conversation who speaks first once the others the line was aimed at have been added
    newcomers_remember: int = NEWCOMERS_REMEMBER_SINCE_SHOUT # What someone who joins by shouting heard before they joined
    logged_described: list[str] | None = field(default=None, repr=False) # Whose bios the Game Master used, as last logged
    event_ignores_max_people: bool = False # The latest event was a Nearby or Random Event: the people nearby who react to it first join even past Most People in Conversation. Set by each event
    timer: ShoutTimer = field(default_factory=ShoutTimer, repr=False, compare=False) # Timings log at Full: from the player's line to the first answer

    def apply_settings(self, settings: dict[str, Any] | None):
        """The Shout settings, applied with each request (Conversation page, Most People Described from the game). Keys: max_people, max_described, newcomers_remember, max_answering"""
        if not settings:
            return
        if settings.get("max_answering") is not None:
            self.max_answering = max(1, int(settings["max_answering"]))
        if settings.get("max_people") is not None:
            self.max_people = int(settings["max_people"])
        if settings.get("max_described") is not None:
            self.max_described = max(0, int(settings["max_described"]))
        if settings.get("newcomers_remember") is not None:
            choice = int(settings["newcomers_remember"])
            self.newcomers_remember = choice if choice in NEWCOMERS_REMEMBER_CHOICES else NEWCOMERS_REMEMBER_SINCE_SHOUT

    def update_nearby(self, people: list[EventPerson]):
        """The people the game sees near the player now, nearest first. Replaces the list from the last request"""
        self.is_nearby_known = True
        present = {p.refid for p in people}
        self.failed_refids &= present
        self.nearby = [p for p in people if p.refid not in self.failed_refids]

    def apply_add_failed(self, refid: int, reason: str = "") -> bool:
        was_answering = self.answering_pick
        person = next((p for p in self.pending_adds() if p.refid == refid), None) if refid else None
        if not super().apply_add_failed(refid, reason):
            return False
        self.failed_refids.add(refid)
        if person:
            self.still_to_answer.pop(person.ref_id, None) # They can no longer answer
        if not self.pending_add: # Nobody else waits to be added
            self.answering_pick = False
            # Unless someone else the line was aimed at has joined, or someone in the conversation answers first
            self.answer_again = was_answering and not self.forced_speaker_ref_id and not self.answer_first_ref_id
        return True

    def on_npc_joined(self, ref_id: str) -> bool:
        if not super().on_npc_joined(ref_id):
            return False
        if not self.pending_add:
            self.answering_pick = False
        self.answer_again = False # Someone the line was aimed at has joined, so they answer
        return True

    def clear_pick(self, keep_still_to_answer: bool = False):
        """Forgets the pending picks, a pending retry and who still has to answer, e.g. when the player speaks again and the turn is thrown away

        Args:
            keep_still_to_answer (bool): Answer again in the conversation editor: who still has to answer the player's line still does
        """
        self.pending_add = None
        self.pending_others = []
        self.answering_pick = False
        self.answer_again = False
        self.answer_first_ref_id = ""
        if not keep_still_to_answer:
            self.still_to_answer.clear()

    def is_past_limit_allowed(self, after_event: bool, is_direction: bool = False) -> bool:
        """The reaction to a Nearby or Random Event, or to a direction (Director Mode): the people it is about join even past Most People in Conversation"""
        return (after_event and self.event_ignores_max_people) or is_direction

    def free_places(self, npc_count: int, has_player: bool = True, after_event: bool = False, is_direction: bool = False) -> int:
        """How many more people Most People in Conversation lets in. The player counts while in the conversation (not while directing it).
        Everyone nearby while reacting to a Nearby or Random Event, or to a direction"""
        if self.is_past_limit_allowed(after_event, is_direction):
            return len(self.nearby)
        return max(0, self.max_people - npc_count - (1 if has_player else 0))

    def nearby_choices(self, config: ConfigLoader, participant_names: list[str], npc_count: int, has_player: bool = True,
                       after_event: bool = False, is_direction: bool = False) -> list[EventPerson]:
        """The nearby people the Game Master may draw in right now. Nobody unless every limit allows it.
        Reacting to a Nearby or Random Event, or to a direction, Most People in Conversation does not apply: it is about them"""
        people = self.nearby_people(config, participant_names)
        if not people or self.pending_add:
            return []
        if self.free_places(npc_count, has_player, after_event, is_direction) == 0:
            return []
        return people

    def nearby_text(self, config: ConfigLoader, participant_names: list[str], extra: list[EventPerson] | None = None) -> str:
        """The {nearby} prompt variable. In the Game Master's prompt, only the people it may pick this time,
        so it is not told about someone the limits keep out"""
        offer = self.game_master_offer
        if offer is not None:
            return ", ".join(p.name for p in offer) or NOBODY_NEARBY
        return super().nearby_text(config, participant_names, extra)

    def nearby_criteria(self, config: ConfigLoader, is_said_to_room: bool = False) -> tuple[str, str, set[str]]:
        return SHOUT_NEARBY_CRITERIA, config.shout_decision_nearby_criteria, {"say_to_room"} if is_said_to_room else {"shout"}

    def characters_for_game_master(self, config: ConfigLoader, participant_names: list[str]) -> list["Character"]:
        """The characters whose bios and memories go into the Game Master's prompt ({nearby_bios}): of the people it may pick this time
        (everyone nearby when no decision is being made, e.g. the prompt kept in the conversation to measure its size), the nearest
        Most People Described. It knows the others by name only"""
        people = self.game_master_offer if self.game_master_offer is not None else self.nearby_people(config, participant_names)
        described = {p.refid for p in self.nearby[:self.max_described]} # The game lists the nearest first
        characters = [self.characters[p.refid] for p in people if p.refid in described and p.refid in self.characters]
        if self.game_master_offer and characters:
            self.__log_described(characters, len(people))
        return characters

    def __log_described(self, characters: list["Character"], offered: int):
        """Logs whose bios and memories the Game Master uses to decide, when that changes. Most of them may have been sent earlier"""
        names = [c.name for c in characters]
        if sorted(names) == self.logged_described:
            return
        self.logged_described = sorted(names)
        others = offered - len(names)
        nearest = "the nearest person" if len(names) == 1 else f"the {len(names)} nearest people"
        by_name = ""
        if others == 1:
            by_name = " The 1 other person nearby is known by name only."
        elif others > 1:
            by_name = f" The {others} other people nearby are known by name only."
        log.info(f"{self.LOG_PREFIX}: the Game Master is using the bios and memories of {nearest}: {', '.join(names)}.{by_name}")
