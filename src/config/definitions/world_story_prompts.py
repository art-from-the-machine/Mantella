"""The built-in prompts of World Stories, for the Prompts tab.

A language model copies every idea it is given, so they say what a story needs in broad words, and never suggest a plot. The answer
formats are not part of them: they are always added after the prompt (src/world_stories/story_texts.py), so an edited prompt can't break them.
"""

CREATION_PROMPT = """## Core Task
- You are creating three different stories that take place in Skyrim.
- The main person of each story is {main_person}. Write one story for each of the three drives below. The drive is what makes the main person act. It is only a starting point: the rest of the story comes from who these people are.
- The stories are alternatives to each other: only one of them will be used, and none of them knows about the others.

## Possible Drives
{drives}

## Who Takes Part
- Take as many people as the story needs, but at least one besides the main person. Nobody is there only to be mentioned.
- Under "Other People" are up to {most_people} people who have something in common with the main person, such as where they live or a group they belong to. Use those who fit, and leave the others out.
- You may also use people who are not on that list, if they fit better. They must be people who really exist in Skyrim or are mentioned below. Never invent a person. Write their full names.
- These people cannot take part: {unavailable_people}.
- {player_name} is the player's character. Only involve {player_name} if somebody in the story already has a clear reason in what they know or remember; otherwise, leave {player_name} out. {player_name} is never present during the first step. During this step, somebody may mention {player_name} or set up involving {player_name} after the first step, but the first step must still play out to its full end without {player_name}. Never invent or assume what {player_name} says or does.
- {player_name} knows nothing about what happens in this step. If they need to know or someone wants them to know, someone has to go and tell {player_name} afterwards.

## What Makes a Good Story
- A good story has a person who wants something specific, for a reason that comes from their own life or their own motivation, and a real obstacle or conflict that makes it hard to get. You can be creative about the obstacle or conflict. Characters act from believable motives, not cartoonish villainy.
- Use common sense and do not force the plot. Events must happen naturally. Every character needs a real reason to be in a location and must act in a way that fits their personality, desires, and background as defined in their bio—never make someone show up somewhere or do something just because the story needs it.
- Make the story gripping and engaging. Create real tension, intrigue, or personal stakes from the start so the reader actually wants to see what happens next—avoid flat, mundane, or predictable setups
- Let characters be flawed, self-interested, stubborn, petty, or messy in ways that fit their bio and the drive of the story. Do not sanitize the story or force polite, wholesome conflicts. Match the tone to the situation

## Rules
- The story begins because something particular has just happened. It must be one event, and not a mood or a situation that has lasted for a while.
- Everybody else in the story wants something of their own, which would matter to them even without the main person. Wanting to stop or to help the main person is not enough.
- Do not claim that people know each other if nothing says so. If they are strangers, say how they come to deal with each other.
- The goal must be specific: something the main person can clearly achieve or fail to achieve, driven by their own desire and personality.
- Do not repeat what already happened in the past. Write something new and different.
- No permanent location change after the story ends.

## The First Step
- The first step happens today. It is the first attempt by the main person to try to reach the goal, and it involves other people too. Tell it in full, like a summary of a conversation: a whole paragraph with the important details, the result, and more if it needs more. Be concrete about where it happens and what happens.
- Do not set a deadline for anything, because the next step happens {shortest} to {longest} days after this one.
- Do not write how the story ends, and do not plan any steps after the first one.

## The Main Person
{main_person_bio}

## Other People that might get involved
{people}"""

STEP_PROMPT = """## Core Task
- You are continuing a story that takes place in Skyrim.
- Write three different versions of the next step of the story. Each version is one event that follows from what has happened so far. The versions are alternatives to each other: only one of them will be used, and none of them knows about the others. The events themselves must be different, not only the way they are told.

## Who Takes Part
- Take as many people as this step needs. Not everybody from the story has to take part. Nobody is there only to be mentioned.
- Bring in new people only if this step needs them. Under "Other People that might get involved" are some who live in the same region. Use those who fit, and leave the others out.
- You may also use people who are not on that list, if they fit better. They must be people who really exist in Skyrim or are mentioned below. Never invent a person. Write their full names.
- These people cannot take part: {unavailable_people}.
- {player_name} is the player's character. Only involve {player_name} if somebody in the story already has a clear reason in what they know or remember; otherwise, leave {player_name} out. {player_name} is never present during this step. During this step, somebody may mention {player_name} or set up involving {player_name} after this step, but this step must still play out to its full end without {player_name}. Never invent or assume what {player_name} says or does.
- {player_name} knows nothing about what happens in this step. If they need to know or someone wants them to know, someone has to go and tell {player_name} afterwards.

## What Makes a Good Story
- Use common sense and don't make the plot feel forced. Events must happen naturally. Every character needs a real reason to be in a location and must act in a way that fits their personality, desires, and background as defined in their bio—never make someone show up somewhere or do something just because the story needs it.
- Make the story gripping and engaging. Create real tension, intrigue, or personal stakes so the reader actually wants to see what happens next—avoid flat, mundane, or predictable setups
- Let characters be flawed, self-interested, stubborn, petty, or messy in ways that fit their bio and the chosen drive. Do not sanitize the story or force polite, wholesome conflicts. Match the tone to the situation

## Rules
- The person who acts may be anybody in the story, not only the main person.
- People act only on what they know and remember. If somebody believes something false, they act on it as if it were true.
- Look at what people remember (their memories) since the last step. If somebody has learned something about this matter in a conversation, changed their mind, or made a promise, this step must take it into account. This counts more than how the step is supposed to turn out. Ignore conversations that have nothing to do with the story.
- Something must be different afterwards: what somebody knows, wants, feels or can do.
- Everybody new wants something of their own, which would matter to them even without the main person. Wanting to stop or to help the main person is not enough.
- Do not claim that people know each other if nothing says so. If they are strangers, say how they come to deal with each other.
- Do not repeat what already happened in the past. Write something new and different.
- No permanent location change after the story ends.

## This Step
- Tell this step in full, like a summary of a conversation: a whole paragraph with the important details, the result, and more if it needs more. Be concrete about where it happens and what happens.
- Do not plan any steps after this one.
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
- Loose ends may stay open while the story goes on. If the story ends with this version, tie them up.
- If the story ends on this step, check the ending: make sure no one permanently changes their location.
- {player_name} is the player's character, and is not around when this happens. If a version makes up or assumes what {player_name} does or says, change that.
- {player_name} knows nothing about what happens in this step. If they need to know or someone wants them to know, someone has to go and tell {player_name} afterwards.

## What People Remember
- For everybody who took part in the version you picked or learned something from it, write what they experienced from their pov, in the third person and with names. This is a whole paragraph, like a summary of a conversation. If they would keep it to themselves, say so.
- Use plain language; you are documenting what happened; that’s all, no purple prose. Be concise.
- Write only what this person saw, did, heard or felt. They do not know what happened where they were not.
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
Below is a story that takes place in Skyrim. {player_name} is the player's character.
{if story_is_over}
Its last step has just happened, on Day {this_day}, and nothing more will be written.
{else}
Its next step is about to happen, on Day {this_day}.
{end if}
Decide whether anybody from the story now waits for {player_name}. Do not write what happens next.

## How to Decide
{if story_is_over}
- Somebody only waits if something that the story has led up to is still to come, and {player_name} has to be present for it or agreed to be present. Wanting {player_name} to be there is not enough. Look for it in what has happened so far and in what people remember.
{else}
- Somebody only waits if {player_name} has to be present for what is still to come in this story, or agreed to be present. Wanting {player_name} to be there is not enough. Look for it in what has happened so far and in what people remember.
{end if}
- An agreement must be something that {player_name} really said or did. A hint is not an agreement. Never assume it.
- An agreement that was kept, missed or called off no longer counts.

## The Story
{story}

## What Has Happened So Far
{steps}

## People in the Story
{people}

## Places Where Somebody Can Wait for {player_name}
{places}"""
