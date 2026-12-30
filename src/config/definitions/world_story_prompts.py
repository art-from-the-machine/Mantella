"""The built-in prompts of World Stories and their answer formats, for the Prompts tab.

A language model copies every idea it is given, so the prompts say what a story needs in broad words, and never suggest a plot. Each prompt is
followed by its answer format, as a message of its own. The player can edit both, but an answer format has to keep the names of the fields that
Mantella reads (the tuples at the end of this file).
"""

CREATION_PROMPT = """## Core Task
- You are creating three different openings of stories that take place in Skyrim.
{if player_idea}
- The main person of each story is {main_person}. Write three stories that all start from the player's idea below.
{else}
- The main person of each story is {main_person}. Write one story for each of the three drives below. The drive is what makes the main person act. It is only a starting point: the rest of the story comes from who these people are.
{end if}
- The stories are alternatives to each other: only one of them will be used. Each story is completely independent and must not reference the other versions.

{if player_idea}
## The Player's Idea
{idea}

- This is the lead of the story, written by the player. It is only the very beginning, and not all of it. Every version follows it as the start of the story, in your own words, and goes on from there in a different way. Your job is to keep writing.
- The main person's goal must be about what happens in the lead, and not about something else.
- {player_name} is not present, and the first step is told to its end without {player_name}. Never make up anything else that {player_name} does or says.
{else}
## Possible Drives
{drives}
{end if}

## Who Takes Part
{if people_selected}
- All of these people take part in the first step{if only_selected_people}, and nobody else{end if}: {selected_people}.
{end if}
{if not only_selected_people}
- Take as many people as the story needs, but at least one besides the main person. Nobody is there only to be mentioned.
- Under "Other People" are up to {most_people} people who have something in common with the main person, such as where they live or a group they belong to. Use those who fit, and leave the others out.
- You may also use people who are not on that list, if they fit better. They must be people who really exist in Skyrim. Never invent a person. Write their names as they are displayed in the game.
- These people cannot take part: {unavailable_people}.
{end if}
{if not player_idea}
- {player_name} is the player's character. Only involve {player_name} if somebody in the story already has a clear reason in what they know or remember; otherwise, leave {player_name} out. {player_name} is never present during the first step. During this step, somebody may mention {player_name} or set up involving {player_name} after the first step, but the first step must still play out to its full end without {player_name}. Never invent or assume what {player_name} says or does.
{end if}
- {player_name} knows nothing about what happens in this step. If they need to know or someone wants them to know, someone has to go and tell {player_name} afterwards.

## What Makes a Good Story
- A good story has a person who wants something specific, for a reason that comes from their own life or their own motivation, and a real obstacle or conflict that makes it hard to get. You can be creative about the obstacle or conflict. Characters act from believable motives, not cartoonish villainy.
- Use common sense and do not force the plot. Events must happen naturally. Every character needs a real reason to be in a location and must act in a way that fits their personality, desires, and background as defined in their bio—never make someone show up somewhere or do something just because the story needs it.
- Make the story gripping and engaging. Create real tension, intrigue, or personal stakes from the start so the reader actually wants to see what happens next—avoid flat, mundane, or predictable setups
- Let characters be flawed, self-interested, stubborn, petty, or messy in ways that fit their bio and the drive of the story. Do not sanitize the story or force polite, wholesome conflicts. Match the tone to the situation

## Rules
- The story begins because something particular has just happened. It must be one event, and not a mood or a situation that has lasted for a while.
- The goal must be specific: something the main person can clearly achieve or fail to achieve, driven by their own desire and personality.
- Everybody else in the story wants something of their own, which would matter to them even without the main person. Wanting to stop or to help the main person is not enough.
- Do not claim that people know each other if nothing says so. If they are strangers, say how they come to deal with each other.
- Do not repeat what already happened in the past. Write something new and different.
- Do not set up a goal or premise that would permanently relocate a character.

## The First Step
- The first step happens today. It is the first attempt by the main person to try to reach the goal, and it involves other people too. Tell it in full, like a factual summary of what happened: a whole paragraph with the important details, the result, and more if it needs more. Be concrete about where it happens and what happens.
- The next step happens {shortest} to {longest} days later. Do not build the story around an urgent deadline.
- Do not write how the story ends, and do not plan any steps after the first one.

## The Main Person
{main_person_bio}

## Other People{if not only_selected_people} that might get involved{end if}
{people}"""

STEP_PROMPT = """## Core Task
- You are continuing a story that takes place in Skyrim.
- Write three different versions of the next step of the story. Each version is one event that follows from what has happened so far. The versions are alternatives to each other: only one of them will be used, and none of them knows about the others. The events themselves must be different, not only the way they are told.

## Who Takes Part
- Take as many people as this step needs. Not everybody from the story has to take part. Don't put a character in the scene unless they actively do something.
- Bring in new people only if this step needs them. Under "Other People that might get involved" are some who live in the same region. Use those who fit, and leave the others out.
- You may also use people who are not on that list, if they fit better. They must be people who really exist in Skyrim. Never invent a person. Write their names as they are displayed in the game.
- These people cannot take part: {unavailable_people}.
- {player_name} is the player's character. Only mention or reference {player_name} if somebody in the story already has a clear reason in what they know or remember; otherwise, leave {player_name} out. {player_name} is never present during this step. During this step, somebody may mention {player_name} or set up involving {player_name} after this step, but this step must still play out to its full end without {player_name}. Never invent or assume what {player_name} says or does.
- {player_name} knows nothing about what happens in this step. If they need to know or someone wants them to know, someone has to go and tell {player_name} afterwards.

## What Makes a Good Story
- Use common sense and don't make the plot feel forced. Events must happen naturally. Every character needs a real reason to be in a location and must act in a way that fits their personality, desires, and background as defined in their bio—never make someone show up somewhere or do something just because the story needs it.
- Make the story gripping and engaging. Create real tension, intrigue, or personal stakes so the reader actually wants to see what happens next—avoid flat, mundane, or predictable setups
- Let characters be flawed, self-interested, stubborn, petty, or messy in ways that fit their bio and the chosen drive. Do not sanitize the story or force polite, wholesome conflicts. Match the tone to the situation

## Rules
- The person who acts may be anybody in the story, not only the main person.
- People act only on what they know and remember. If somebody believes something false, they act on it as if it were true.
- Look at what people remember (their memories) since the last step. If somebody has learned something about this matter in a conversation, changed their mind, or made a promise, this step must take it into account. This counts more than how the step is supposed to turn out. Ignore conversations that have nothing to do with the story.
- Keep in mind what is new under "Since the Last Step", if any, and don't contradict it.
- Something must be different afterwards: what somebody knows, wants, feels or can do.
- Everybody new wants something of their own, which would matter to them even without the main person. Wanting to stop or to help the main person is not enough.
- Do not claim that people know each other if nothing says so. If they are strangers, say how they come to deal with each other.
- Do not repeat what already happened in the past. Write something new and different.

## This Step
- Tell this step in full, like a factual summary of what happened: a whole paragraph with the important details, the result, and more if it needs more. Be concrete about where it happens and what happens.
- Do not plan any steps after this one.
- The next step happens {shortest} to {longest} days later. Do not build the story around an urgent deadline.
- This is step {step_number}. The story can have {last_step} steps at most, so step {last_step} is always the ending.
- The last step happened on Day {last_day}. This step happens on Day {this_day}, {days_since} days later.
- What happens in this step: {result}

## When the Story Ends
The story has to wrap up and end with this step if one of these is true:
- This is step {last_step}, the last possible step.
- The descriptions or the memories show that the main person has already reached the goal, can never reach it any more, or no longer wants it.
- This is step 3 or a later one, and the matter is really settled, or another step would only repeat what has already happened.

Otherwise, the story goes on. Do not end it only because it could end here.

If it ends:
- Settle the main person's goal. After this step, it must be clear whether they got what they wanted.
- The ending must follow from what has happened. The main person may get what they wanted, fail, get it but pay a price, or see somebody else benefit instead. Do not choose the ending that is nicest for them.
- Do not let everybody make peace, unless the story has earned it.
- Something stays behind, good or bad, that somebody will still care about later.
- No permanent location change after the story ends.

## The Story
{story}

## What Has Happened So Far
{steps}

{changes}

## People in the Story
{people}

## Other People that might get involved
{possible_new_people}"""

JUDGE_PROMPT = """## Core Task
You are the editor of a story that takes place in Skyrim. Below are different versions of {task}. Only one of them will be used.
First, list the pros and cons of each version. Then compare all of them and pick the best one. Then fix what does not make sense in it. Then write what each person in it experiences from their pov afterwards.

{if player_idea}
## The Player's Idea
{idea}

- This is the lead of the story, written by the player. Only pick a version that follows it as the start of the story. It does not have to use the same words. The main person's goal must be about what happens in the lead, and not about something else. Do not change the direction of the story when you fix something.

{end if}
## How to Pick the Best One
- Events happen naturally. Every character has a real reason to be in a location and acts in a way that fits their personality, desires, and background as defined in their bio. Nobody shows up somewhere or does something just because the story needs it. Use common sense. The actions need to make sense.
- It is gripping and engaging. There is real tension, intrigue, or personal stakes, so the reader actually wants to see what happens next. It is not flat, mundane, or predictable.
- Characters are flawed, self-interested, stubborn, petty, or messy in ways that fit their bio. The story is not sanitized, and no polite, wholesome conflict is forced on it.
- People act only on what they know and remember.
- It follows from what has already happened, and does not repeat it. Something is different afterwards.
- No permanent location change after the story ends.
- Judge what happens, not how long or how beautifully it is told. Prose doesn’t matter.

## Fix the Version You Picked
- After selecting the strongest candidate, perform a continuity and logic pass on the winning step before finalizing it using common sense. Even the best version can have loopholes that look obvious to humans. Check it against the character bios, earlier steps, and character memories for anything that contradicts established facts, goes unexplained, or feels contrived—specifically why and how characters got to that location, what they know and how they learned it, where any items or evidence they use came from (without inventing unestablished past events), and whether the timeline or their action makes sense. Patch the gaps with minimal, natural edits so the scene holds together without rewriting the core plot.
- Smart and minimal changes, if any. Change only what needs fixing.
- If the story continues after this step, decide when the next step happens: {shortest} to {longest} days after this one. If the version already says when, stick to it. If that is out of range, correct the version. If the story ends with this step, leave days_until_next_step empty.
- {player_name} is the player's character, and is not around during this step. If a version makes up or assumes what {player_name} does or says in this step, change that.
- {player_name} knows nothing about what happens in this step. If they need to know or someone wants them to know, someone has to go and tell {player_name} afterwards.
- Loose ends may stay open while the story goes on. If the story ends with this version, tie them up.
- If the story ends on this step, check the ending: make sure no one permanently changes their location.

## What People Remember
- For everybody who took part in the fixed version you picked or learned something from it, write what they experienced from their pov, in the third person and with names. This is a whole paragraph, like a factual summary of what happened. If they would keep it to themselves, say so.
{if new_story}
- Begin with everything just_happened says, as far as this person was there or knows about it.
{end if}
- Use plain language; you are documenting what happened; that’s all, no purple prose. Be concise.
- Write only what this person saw, did, heard, or felt. They do not know what happened where they were not.
- Do not add events that are not in the fixed version, and do not mention the other versions.
- Do not use day numbers. Say it the way people would.
- If the story ends with this version, something stays behind that this person will still care about later. Say what it is, and toward whom they feel it.

## The story so far
{story_so_far}

## The Versions
{versions}

## The People
{people}"""

WAITING_PROMPT = """## Core Task
You are tracking whether any character in a Skyrim story is waiting for or scheduled to meet {player_name} (the player's character).
- Today is Day {this_day}.
{if story_is_over}
- Story status: The story has already ended.
{else}
- Story status: The story is still ongoing.
{end if}
- Base your decision strictly on the story, what has happened so far, and what characters remember.
- Do not write what happens next.

## Who Should Be Included
Include a character only if any of these is true:
{if story_is_over}
1. {player_name} must be present for what comes right after the story.
{else}
1. {player_name} must be present for the next step of the story.
{end if}
2. {player_name} explicitly agreed to meet them or to be there for something. This can be today, on a future day, or even on a past day, as long as they have not met yet.

Merely wanting {player_name} to be there is not enough.

## Rules for Agreements
- **Must be explicit:** An agreement requires something {player_name} actually said or did. Never treat a hint as an agreement, and never assume one.
- **Ignore agreements that are over.** An agreement no longer counts if:
  - The meeting already happened.
  - It was called off.
  - The character already waited for {player_name}, and {player_name} did not show up.

## The Story
{story}

## What Has Happened So Far
{steps}

## People in the Story
{people}

## Places Where Somebody Can Wait for {player_name}
{places}"""

# --- The answer formats ---

FORMAT_START = ("## Answer Format\n"
                "Answer with one JSON object and nothing else. The text in each field below only explains what belongs there. Fill in every field with your own answer instead. "
                "Do not use double quotation marks inside the texts; use single quotation marks instead if needed. Write the texts in {language}. ")

CREATION_FORMAT = FORMAT_START + """Leave the names of the {if player_idea}fields and the people{else}fields, the people and the drives{end if} exactly as they are given.

{"stories": [
{if player_idea}
 {"just_happened": "the one particular event that has just happened, and with which the story begins",
{else}
 {"drive": "the drive of this story",
  "just_happened": "the one particular event that has just happened, and with which the story begins",
{end if}
  "goal": "something specific that the main person can clearly achieve or fail to achieve",
  "reason": "why the main person wants it, from their own life or their own motivation",
  "loses_if_fails": "what is personally at stake for the main person",
  "obstacle": "the real obstacle or conflict that makes the goal hard to get",
  "why_no_easy_way_out": "the simplest solution that common sense suggests, and why it does not work here",
  "others": [
   {"name": "the name as given",
    "wants": "something this person wants for themselves, which would matter to them even without the main person",
    "part_in_story": "this person's real reason to be involved, how they come to deal with the main person, and what they already know about the matter"}],
  "first_step": "the main person's first attempt to reach the goal, which happens today: where it happens, what happens, and the result, told in full",
  "title": "a few words"},
 {if player_idea}the second story{else}the story for the second drive{end if}, with the same fields,
 {if player_idea}the third story{else}the story for the third drive{end if}, with the same fields]}"""

STEP_FORMAT = FORMAT_START + """Leave the names of the fields and the people exactly as they are given. For story_status, write one of the two given answers in English.

{"versions": [
 {"why_now": "what happened earlier that causes this step, who acts because of it, and what they hope to gain",
  "what_happens": "this step: where it happens, what happens, and the result, told in full",
  "story_status": "goes on, or ends",
  "people": ["the name, as given, of everybody who takes part in this step or learns something from it"]},
 the second version, with the same fields,
 the third version, with the same fields]}"""

JUDGE_FORMAT = FORMAT_START + """Leave the names of the fields and the people exactly as they are given.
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
   "text": "what this person experienced from their pov, in the third person and with names, as a whole paragraph{if new_story}. Begin with everything just_happened says, as far as this person was there or knows about it{end if}"}],
 "days_until_next_step": "a whole number from {shortest} to {longest}: how many days after this step the next one happens. Leave it empty if the story ends with this step",
 "wants_to_talk_to_player": [
   {"name": "empty by default. Only the name, as given, of somebody who has a real reason of their own to talk to {player_name} in private after this step and before the next step, whatever it is",
    "reason": "what this person wants to tell or ask {player_name}, and why. Leave it empty if the name above is empty"}]}"""

WAITING_FORMAT = FORMAT_START + """Leave the names of the fields, the people and the places exactly as they are given.

{"waits_for_player": [
  {"name": "empty by default. Only the name, as given, of a character who is waiting for or scheduled to meet {player_name}. Each of these characters gets an entry of their own",
   "reason": "why this character is waiting for or meeting {player_name}. Leave it empty if the name above is empty",
   "how_the_day_was_counted": "Set to null if this character did not agree with {player_name} on a meeting day. Otherwise, show step by step how you calculated the meeting day: the day they talked, the timing they agreed on, any later changes, and the resulting final day.",
   "meeting_day": "null by default. If this character agreed with {player_name} on a day to meet, write that day. Today is Day {this_day}",
   "meeting_hour": "null by default. If they also agreed on an hour, write it, from 0 to 23",
   "waiting_place": "null, or the place where this character will wait, exactly as it is written in the list of places"}]}"""

# The names of the fields that Mantella reads in an answer, so each answer format has to have them. pros_and_cons and how_the_day_was_counted
# are not among them: they only make the language model think before it picks a version or writes a day. drive is only needed without an idea
# of the player (FIELDS_NOT_NEEDED in prompt_definitions.py)
CREATION_FIELDS = ("stories", "drive", "just_happened", "goal", "reason", "loses_if_fails", "obstacle", "why_no_easy_way_out", "others", "name", "wants", "part_in_story",
                   "first_step", "title")
STEP_FIELDS = ("versions", "why_now", "what_happens", "story_status", "people")
JUDGE_FIELDS = ("why_best", "best", "problems", "fixed_version", "memories", "name", "text", "days_until_next_step", "wants_to_talk_to_player", "reason")
WAITING_FIELDS = ("waits_for_player", "name", "reason", "meeting_day", "meeting_hour", "waiting_place")
