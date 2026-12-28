"""The answer formats of World Events. They are always added after the prompts, so a prompt the player has edited can't break them"""
from src.world_stories.story_texts import FORMAT_START

EVENT_FORMAT = FORMAT_START + """Leave the names of the fields, the people and the drives exactly as they are given. For story_status, write one of the two given answers in English.

{"events": [
 {"drive": "the drive of this event",
  "just_happened": "the one particular thing that has just happened, and with which the event begins",
  "goal": "something specific that the main person can clearly achieve or fail to achieve today",
  "reason": "why the main person wants it, from their own life or their own motivation",
  "loses_if_fails": "what is personally at stake for the main person",
  "obstacle": "the real obstacle or conflict that makes the goal hard to get",
  "why_no_easy_way_out": "the simplest solution that common sense suggests, and why it does not work here",
  "others": [
   {"name": "full name",
    "wants": "something this person wants for themselves, which would matter to them even without the main person",
    "part_in_story": "this person's real reason to be involved, how they come to deal with the main person, and what they already know about the matter"}],
  "what_happens": "the whole event, which happens today: where it happens, what happens, and how it ends, told in full",
  "story_status": "goal reached, or goal not reached",
  "title": "a few words"},
 the event for the second drive, with the same fields,
 the event for the third drive, with the same fields]}"""

EVENT_JUDGE_FORMAT = FORMAT_START + """Leave the names of the fields and the people exactly as they are given.
In fixed_version, write only the fields that you changed, with the same names as in the version you picked. The drive and the people stay the same. story_status says how the event ended. It is goal reached or goal not reached, and you only change it if the end of the fixed version is different. If nothing needs fixing, leave problems and fixed_version empty.

{"pros_and_cons": [
  {"version": "the number of the version",
   "pros": "what is good about this version",
   "cons": "what is weak about this version or does not make sense in it"}],
 "why_best": "what makes this version better than the others",
 "best": "the number of the version you picked",
 "problems": ["things in this version that do not make sense, are not explained, or do not fit what has already happened, and how you fix it"],
 "fixed_version": {"the name of a field that you changed": "the whole new text of this field"},
 "memories": [
  {"name": "full name of somebody who took part in this version or learned something from it",
   "text": "what this person experienced from their pov, in the third person and with names, as a whole paragraph"}]}"""


def event_task(main_person: str) -> str:
    """What the judge is told the versions are"""
    return f"an event about {main_person}, which begins and ends today"
