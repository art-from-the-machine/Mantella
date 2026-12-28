"""The built-in prompts of World Events, for the Prompts tab.

A language model copies every idea it is given, so they say what an event needs in broad words, and never suggest a plot. The answer
formats are not part of them: they are always added after the prompt (src/world_events/event_texts.py), so an edited prompt can't break them.
"""

EVENT_CREATION_PROMPT = """## Core Task
You are creating three different events that take place in Skyrim. {player_name} should not be involved.
The main person of each event is {main_person}. Write one event for each of the three drives below. The drive is what makes the main person act. It is only a starting point: the rest of the event comes from who these people are.
Each event is a complete, short story that begins and ends today.
The events are alternatives to each other: only one of them will be used, and none of them knows about the others.

## Possible Drives
{drives}

## Who Takes Part
- Take as many people as the event needs, but at least one besides the main person. Nobody is there only to be mentioned.
- Under "Other People" are up to {most_people} people who have something in common with the main person, such as where they live or a group they belong to. Use those who fit, and leave the others out.
- You may also use people who are not on that list, if they fit better. They must be people who really exist in Skyrim or are mentioned below. Never invent a person. Write their full names.
- These people cannot take part: {unavailable_people}.

## What Makes a Good Event
- A good event has a person who wants something specific, for a reason that comes from their own life or their own motivation, and a real obstacle or conflict that makes it hard to get. You can be creative about the obstacle or conflict. Characters act from believable motives, not cartoonish villainy.
- Use common sense and do not force the plot. Events must happen naturally. Every character needs a real reason to be in a location and must act in a way that fits their personality, desires, and background as defined in their bio—never make someone show up somewhere or do something just because the event needs it.
- Make the event gripping and engaging. Create real tension, intrigue, or personal stakes—avoid flat, mundane, or predictable setups
- Let characters be flawed, self-interested, stubborn, petty, or messy in ways that fit their bio and the drive of the event. Do not sanitize the event or force polite, wholesome conflicts. Match the tone to the situation

## Rules
- The event begins because something particular has just happened, and not because of a mood or a situation that has lasted for a while.
- Everybody else in the event wants something of their own, which would matter to them even without the main person. Wanting to stop or to help the main person is not enough.
- Everybody who is seriously affected by the event takes part in it. Nobody outside the event is left with a reason to react to it later.
- Do not claim that people know each other if nothing says so. If they are strangers, say how they come to deal with each other.
- The goal must be specific: something the main person can clearly achieve or fail to achieve within this one day, driven by their own desire and personality.
- Do not repeat what already happened in the past. Write something new and different.
- No permanent location change after the event ends.

## The Event
- Tell the whole event in full, like a summary of a conversation: a whole paragraph with the important details, the result, and more if it needs more. Be concrete about where it happens and what happens.
- Settle the main person's goal. At the end, it must be clear whether they got what they wanted.
- The ending must follow from what has happened. The main person may get what they wanted, fail, get it but pay a price, or see somebody else benefit instead. Do not choose the ending that is nicest for them.
- Do not let everybody make peace, unless the event has earned it.
- Something stays behind, good or bad, that somebody will still care about later.

## The Main Person
{main_person_bio}

## Other People that might get involved
{people}"""

EVENT_JUDGE_PROMPT = """## Core Task
You are the editor of an event that takes place in Skyrim. Below are different versions of {task}. Only one of them will be used.
First, list the pros and cons of each version. Then compare all of them and pick the best one. Then fix what does not make sense in it. Then write what each person in it experiences from their pov afterwards.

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
- The event is over at the end of the day, so tie up loose ends.
- Check the ending: make sure no one permanently changes their location.

## What People Remember
- For everybody who took part in the version you picked or learned something from it, write what they experienced from their pov, in the third person and with names. This is a whole paragraph, like a summary of a conversation. If they would keep it to themselves, say so.
- Use plain language; you are documenting what happened; that’s all, no purple prose. Be concise.
- Write only what this person saw, did, heard or felt. They do not know what happened where they were not.
- Do not add events that are not in the fixed version, and do not mention the other versions.
- Do not use day numbers. Say it the way people would.
- Something stays behind that this person will still care about later. Say what it is, and toward whom they feel it.

## The Versions
{versions}

## The People
{people}"""
