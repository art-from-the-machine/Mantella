"""The built-in prompts of World Events and their answer formats, for the Prompts tab.

A language model copies every idea it is given, so the prompts say what an event needs in broad words, and never suggest a plot. Each prompt is
followed by its answer format, as a message of its own. The player can edit both, but an answer format has to keep the names of the fields that
Mantella reads (the tuples at the end of this file).
"""
from src.config.definitions.world_story_prompts import FORMAT_START

EVENT_CREATION_PROMPT = """## Core Task
- You are creating three different events that take place in Skyrim.{if not player_idea} {player_name} should not be involved.{end if}
{if player_idea}
- The main person of each event is {main_person}. Write three events that all start from the player's idea below.
{else}
- The main person of each event is {main_person}. Write one event for each of the three drives below. The drive is what makes the main person act. It is only a starting point: the rest of the event comes from who these people are.
{end if}
- Each event is a complete, short story that begins and ends today.
- The events are alternatives to each other: only one of them will be used. Each event is completely independent and must not reference the other versions.

{if player_idea}
## The Player's Idea
{idea}

- This is the lead of the event, written by the player. It is only the very beginning, and not all of it. Every version follows it as the start of the event, in your own words, and goes on from there in a different way. Your job is to keep writing.
- The main person's goal must be about what happens in the lead, and not about something else.
- {player_name} is not present, and the event is told to its end without {player_name}. Never make up anything else that {player_name} does or says.
{else}
## Possible Drives
{drives}
{end if}

## Who Takes Part
{if people_selected}
- All of these people take part in the event{if only_selected_people}, and nobody else{end if}: {selected_people}.
{end if}
{if not only_selected_people}
- Take as many people as the event needs, but at least one besides the main person. Nobody is there only to be mentioned.
- Under "Other People" are up to {most_people} people who have something in common with the main person, such as where they live or a group they belong to. Use those who fit, and leave the others out.
- You may also use people who are not on that list, if they fit better. They must be people who really exist in Skyrim. Never invent a person. Write their names as they are displayed in the game.
- These people cannot take part: {unavailable_people}.
{end if}

## What Makes a Good Event
- A good event has a person who wants something specific, for a reason that comes from their own life or their own motivation, and a real obstacle or conflict that makes it hard to get. You can be creative about the obstacle or conflict. Characters act from believable motives, not cartoonish villainy.
- Use common sense and do not force the plot. Events must happen naturally. Every character needs a real reason to be in a location and must act in a way that fits their personality, desires, and background as defined in their bio—never make someone show up somewhere or do something just because the event needs it.
- Make the event gripping and engaging. Create real tension, intrigue, or personal stakes—avoid flat, mundane, or predictable setups
- Let characters be flawed, self-interested, stubborn, petty, or messy in ways that fit their bio and the drive of the event. Do not sanitize the event or force polite, wholesome conflicts. Match the tone to the situation

## Rules
- The event begins because something particular has just happened. It must be one thing, and not a mood or a situation that has lasted for a while.
- The goal must be specific: something the main person can clearly achieve or fail to achieve within this one day, driven by their own desire and personality.
- Everybody else in the event wants something of their own, which would matter to them even without the main person. Wanting to stop or to help the main person is not enough.
- Everybody who is seriously affected by the event takes part in it. Nobody outside the event is left with a reason to react to it later.
- Do not claim that people know each other if nothing says so. If they are strangers, say how they come to deal with each other.
- Do not repeat what already happened in the past. Write something new and different.
- Do not set up a goal or premise that would permanently relocate a character.

## The Event
- Tell the whole event in full, like a factual summary of what happened: a whole paragraph with the important details, the result, and more if it needs more. Be concrete about where it happens and what happens.
- Settle the main person's goal. At the end, it must be clear whether they got what they wanted.
- The ending must follow from what has happened. The main person may get what they wanted, fail, get it but pay a price, or see somebody else benefit instead. Do not choose the ending that is nicest for them.
- Do not let everybody make peace, unless the event has earned it.
- Something stays behind, good or bad, that somebody will still care about later.
- No permanent location change after the event ends.

## The Main Person
{main_person_bio}

## Other People{if not only_selected_people} that might get involved{end if}
{people}"""

EVENT_JUDGE_PROMPT = """## Core Task
You are the editor of an event that takes place in Skyrim. Below are different versions of {task}. Only one of them will be used.
First, list the pros and cons of each version. Then compare all of them and pick the best one. Then fix what does not make sense in it. Then write what each person in it experiences from their pov afterwards.

{if player_idea}
## The Player's Idea
{idea}

- This is the lead of the event, written by the player. Only pick a version that follows it as the start of the event. It does not have to use the same words. The main person's goal must be about what happens in the lead, and not about something else. Do not change the direction of the event when you fix something.

{end if}
## How to Pick the Best One
- Events happen naturally. Every character has a real reason to be in a location and acts in a way that fits their personality, desires, and background as defined in their bio. Nobody shows up somewhere or does something just because the event needs it. Use common sense. The actions need to make sense.
- It is gripping and engaging. There is real tension, intrigue, or personal stakes. It is not flat, mundane, or predictable.
- Characters are flawed, self-interested, stubborn, petty, or messy in ways that fit their bio. The event is not sanitized, and no polite, wholesome conflict is forced on it.
- People act only on what they know and remember.
- It does not repeat what has already happened. Something is different afterwards.
- Everybody who is seriously affected by the event takes part in it. Nobody outside the event is left with a reason to react to it later.
- No permanent location change after the event ends.
- Judge what happens, not how long or how beautifully it is told. Prose doesn’t matter.

## Fix the Version You Picked
- After selecting the strongest candidate, perform a continuity and logic pass on it before finalizing it using common sense. Even the best version can have loopholes that look obvious to humans. Check it against the character bios and character memories for anything that contradicts established facts, goes unexplained, or feels contrived—specifically why and how characters got to that location, what they know and how they learned it, where any items or evidence they use came from (without inventing unestablished past events), and whether the timeline or their action makes sense. Patch the gaps with minimal, natural edits so the scene holds together without rewriting the core plot.
- Smart and minimal changes, if any. Change only what needs fixing.
- {player_name} is the player's character, and is not around during this event. If a version makes up or assumes what {player_name} does or says in this event, change that.
- The event is over at the end of the day, so tie up loose ends.
- Check the ending: make sure no one permanently changes their location.

## What People Remember
- For everybody who took part in the fixed version you picked or learned something from it, write what they experienced from their pov, in the third person and with names. This is a whole paragraph, like a factual summary of what happened. If they would keep it to themselves, say so.
- Begin with everything just_happened says, as far as this person was there or knows about it.
- Use plain language; you are documenting what happened; that’s all, no purple prose. Be concise.
- Write only what this person saw, did, heard, or felt. They do not know what happened where they were not.
- Do not add events that are not in the fixed version, and do not mention the other versions.
- Do not use day numbers. Say it the way people would.
- Something stays behind that this person will still care about later. Say what it is, and toward whom they feel it.

## The Versions
{versions}

## The People
{people}"""

# --- The answer formats ---

EVENT_FORMAT = FORMAT_START + """Leave the names of the {if player_idea}fields and the people{else}fields, the people and the drives{end if} exactly as they are given.

{"events": [
{if player_idea}
 {"just_happened": "the one particular thing that has just happened, and with which the event begins",
{else}
 {"drive": "the drive of this event",
  "just_happened": "the one particular thing that has just happened, and with which the event begins",
{end if}
  "goal": "something specific that the main person can clearly achieve or fail to achieve today",
  "reason": "why the main person wants it, from their own life or their own motivation",
  "loses_if_fails": "what is personally at stake for the main person",
  "obstacle": "the real obstacle or conflict that makes the goal hard to get",
  "why_no_easy_way_out": "the simplest solution that common sense suggests, and why it does not work here",
  "others": [
   {"name": "the name as given",
    "wants": "something this person wants for themselves, which would matter to them even without the main person",
    "part_in_story": "this person's real reason to be involved, how they come to deal with the main person, and what they already know about the matter"}],
  "what_happens": "the whole event, which happens today: where it happens, what happens, and how it ends, told in full",
  "title": "a few words"},
 {if player_idea}the second event{else}the event for the second drive{end if}, with the same fields,
 {if player_idea}the third event{else}the event for the third drive{end if}, with the same fields]}"""

EVENT_JUDGE_FORMAT = FORMAT_START + """Leave the names of the fields and the people exactly as they are given.
In fixed_version, write only the fields that you changed, with the same names as in the version you picked. The {if not player_idea}drive and the {end if}people stay the same. If nothing needs fixing, leave problems and fixed_version empty.

{"pros_and_cons": [
  {"version": "the number of the version",
   "pros": "what is good about this version",
   "cons": "what is weak about this version or does not make sense in it"}],
 "why_best": "what makes this version better than the others",
 "best": "the number of the version you picked",
 "problems": ["things in this version that do not make sense, are not explained, or do not fit what has already happened, and how you fix it"],
 "fixed_version": {"the name of a field that you changed": "the whole new text of this field"},
 "memories": [
  {"name": "the name, as given, of somebody who took part in this version or learned something from it",
   "text": "what this person experienced from their pov, in the third person and with names, as a whole paragraph. Begin with everything just_happened says, as far as this person was there or knows about it"}]}"""

# The names of the fields that Mantella reads in an answer, so each answer format has to have them (see world_story_prompts.py)
EVENT_FIELDS = ("events", "drive", "just_happened", "goal", "reason", "loses_if_fails", "obstacle", "why_no_easy_way_out", "others", "name", "wants", "part_in_story",
                "what_happens", "title")
EVENT_JUDGE_FIELDS = ("why_best", "best", "problems", "fixed_version", "memories", "name", "text")
