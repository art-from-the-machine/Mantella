"""The checks of an event that need no request: whether an answer has the right form, whether the event has an end, and whether everybody in it can take part"""
from typing import Any

from src.world_stories.story import ENDINGS, GOAL_NOT_REACHED, GOAL_REACHED, DriveText
from src.world_stories.story_checker import Finder, Version, VersionChecker, read_status

STATUS = "story_status"
EVENT_FIELDS = ("just_happened", "goal", "reason", "loses_if_fails", "obstacle", "why_no_easy_way_out", "what_happens", STATUS, "title")


class EventChecker(VersionChecker):
    def check_event(self, data: Any, drives: list[DriveText], main_person: str, find: Finder) -> tuple[Version | None, list[str]]:
        """One of the three events. Returns it, or the reasons why it is left out"""
        fields, people, problems = self._check_form(data, "An event", EVENT_FIELDS, drives, main_person, find)
        if fields.get(STATUS):
            status = read_status(fields[STATUS])
            if status in ENDINGS:
                fields[STATUS] = status
            else:
                problems.append(f"{fields['title'] or 'An event'}: the event ends today, so {STATUS} must be {GOAL_REACHED} or {GOAL_NOT_REACHED}.")
        return (None, problems) if problems else (Version(fields, people), [])
