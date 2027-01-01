from src.config.types.config_value import ConfigValue
from src.config.types.config_value_bool import ConfigValueBool
from src.config.types.config_value_int import ConfigValueInt
from src.config.types.config_value_string import ConfigValueString
from src.config.types.model_job import ModelPart, SettingsLine

WORLD_PAGE = "World"
SETTINGS_PART = "Settings" # Folded, below the list of stories or events
NO_UPPER_LIMIT = 9999999
MODEL_RECOMMENDATION = "We recommend using **glm-5.3-flash** (fp8). During testing, it was consistently better than its peers." # For World Stories and World Events


class WorldDefinitions:
    """World Stories: the settings on the World tab. Its two models are on the LLM tab, its four prompts on the Prompts tab"""
    WRITER_KEY = "world_stories_writer"
    WRITER_LABEL = "World Stories Writer"
    JUDGE_KEY = "world_stories_judge"
    JUDGE_LABEL = "World Stories Judge"
    DEFAULT_PARAMS = {"max_tokens": 32000} # Three long versions, and the model's thinking
    PAGE_DESCRIPTION = f"""Give Skyrim's NPCs lives of their own. NPCs pursue their own goals and get tangled up in conflicts within their social circles. Instead of making small talk, you can step into ongoing drama tracked right in your journal—and steer it however you want to roleplay: help someone out, take a side, mislead them, or settle things altogether. When a story gives them a reason to involve you, they'll come find you in town or wait for you at an agreed place and time.

{MODEL_RECOMMENDATION}"""

    @staticmethod
    def model_note(key: str) -> str:
        """What the World Stories model of this kind does"""
        return ("Invents three versions of every new story and of every step." if key == WorldDefinitions.WRITER_KEY
                else "Picks the best of the three versions, fixes what doesn't make sense in it, and writes what everybody remembers. Also decides when the next step happens, who wants to talk to you and who waits for you.")

    @staticmethod
    def get_enabled_config_value() -> ConfigValue:
        return ConfigValueBool("world_stories_enabled", "Enable World Stories", """Stories begin and go on by themselves, once a day in the game.
                            Choose the models on the Large Language Model tab (World Stories Writer and World Stories Judge).
                            Off: nothing is written by itself, but the buttons for stories still work. People still remember what has already happened, and the stories go on when you turn it back on.""", False)

    @staticmethod
    def get_settings_part() -> ModelPart:
        """Everything besides the switch, in the order of the page"""
        at_once = ConfigValueInt("world_stories_at_once", "Stories at the Same Time", """How many stories run at once. When one ends, a new one begins in the hold where you are.
                           If you lower the number, the running ones still come to their end.""", 3, 0, NO_UPPER_LIMIT)
        additional = ConfigValueInt("world_stories_additional", "Additional Stories in a New Hold", """How many more stories can begin when you move to a hold where nothing is going on yet.
                           0: a new hold has to wait until a story somewhere else has ended.""", 2, 0, NO_UPPER_LIMIT)
        new_per_day = ConfigValueInt("world_stories_new_per_day", "Most New Stories per Day", """How many stories can begin by themselves on one day in the game. The rest follow on the next days, so the costs are spread out.
                           0: no limit.""", 0, 0, NO_UPPER_LIMIT)
        most_steps = ConfigValueInt("world_stories_most_steps", "Most Steps per Story", """The last possible step is always the ending. A story can end earlier. Fewer steps make shorter and cheaper stories.
                           Counts for new stories.""", 6, 2, NO_UPPER_LIMIT)
        people_new = ConfigValueInt("world_stories_people_new", "People Suggested for a New Story", """How many people the Writer can pick from, besides the main person. From 1 to 20.
                           More people give it more choice, but every one adds their whole bio and memories to the request.""", 7, 1, 20)
        people_step = ConfigValueInt("world_stories_people_step", "New People Suggested for Each Step", """How many people from the same hold could join in each later step. From 0 to 20.
                           0: only people the story already mentions, or somebody the Writer thinks of itself.""", 4, 0, 20)
        shortest = ConfigValueInt("world_stories_days_shortest", "Shortest Time Between Steps", """In days in the game. The World Stories Judge picks the day that fits the story, between the shortest and the longest time.
                           0: the next step can happen on the same day.""", 1, 0, NO_UPPER_LIMIT)
        longest = ConfigValueInt("world_stories_days_longest", "Longest Time Between Steps", """In days in the game. Longer times make the stories slower and cheaper, and leave you more time to change them.
                           If somebody has agreed to meet you, the story waits for that meeting, but no longer than this after the day its next step was due.
                           If it is below the shortest time, the shortest time counts.""", 5, 0, NO_UPPER_LIMIT)
        waits = ConfigValueInt("world_stories_days_waits", "Days a Story Waits for You", """If you have to be there for what comes next in a story, or agreed to be, people wait for you at a place. If you don't come within this many days in the game, the story goes on without you. Each day is 24 hours, from the moment you get the message.
                           If you agreed on a day, they wait that whole day. If you also agreed on an hour, they wait for 3 hours.
                           0: it waits until you come.""", 1, 0, NO_UPPER_LIMIT)
        pause = ConfigValueInt("world_stories_pause_minutes", "Pause Between Checks (Real Minutes)", """For players who often skip many days and don't want to pay for every one of them. With 15, at least 15 minutes on your own clock pass before new steps are written. The days you skip in the meantime are checked together afterwards.
                           0: no pause. The buttons for stories never wait.""", 0, 0, NO_UPPER_LIMIT)
        want = ConfigValueString("world_stories_want", "People I Want Stories About", """Names, separated by commas. The main person of a new story is drawn from this list, if somebody on it lives in the hold where you are.
                              Empty: anybody can be the main person.""", "")
        leave_out = ConfigValueString("world_stories_leave_out", "People to Leave Out", """Names, separated by commas. These people are never part of a story.""", "")
        return ModelPart(SETTINGS_PART, lines=(
            SettingsLine("Running Stories", (("At the same time", at_once), ("More in a new hold", additional), ("Most new per day", new_per_day))),
            SettingsLine("Steps", (("Most per story", most_steps),)),
            SettingsLine("Time Between Steps", (("Shortest, in days", shortest), ("Longest, in days", longest))),
            SettingsLine("Waiting for You", (("Days they wait", waits),)),
            SettingsLine("People Suggested", (("For a new story", people_new), ("New ones for each step", people_step))),
            SettingsLine("Whose Stories", ((want.name, want), (leave_out.name, leave_out))),
            SettingsLine("Pause Between Checks", (("Real minutes", pause),)),
        ), below_settings=True)


class WorldEventsDefinitions:
    """World Events: its settings, on a tab of its own on the World tab. Its two models are on the LLM tab, its two prompts on the Prompts tab.
    None of them has anything to do with those of World Stories"""
    WRITER_KEY = "world_events_writer"
    WRITER_LABEL = "World Events Writer"
    JUDGE_KEY = "world_events_judge"
    JUDGE_LABEL = "World Events Judge"
    DEFAULT_PARAMS = {"max_tokens": 35000} # Three whole events, and the model's thinking
    GROUP = "World Events" # Shown on the World tab
    PAGE_DESCRIPTION = f"""Standalone moments play out within NPCs' social circles in a single day—shaped by their bios, personalities, and desires, and settled by evening. Everyone involved remembers their own side of what happened, so towns feel alive and NPCs always have something fresh from their day to talk about—no multi-day arcs or journal quests required.

{MODEL_RECOMMENDATION}"""

    @staticmethod
    def model_note(key: str) -> str:
        """What the World Events model of this kind does"""
        return ("Invents three versions of every event." if key == WorldEventsDefinitions.WRITER_KEY
                else "Picks the best of the three versions, fixes what doesn't make sense in it, and writes what everybody remembers.")

    @staticmethod
    def get_enabled_config_value() -> ConfigValue:
        return ConfigValueBool("world_events_enabled", "Enable World Events", """Events happen by themselves, once a day in the game.
                            Choose the models on the Large Language Model tab (World Events Writer and World Events Judge).
                            Off: nothing is written by itself, but the buttons for events still work. People still remember what has already happened.""", False)

    @staticmethod
    def get_settings_part() -> ModelPart:
        """Everything besides the switch, in the order of the page"""
        at_once = ConfigValueInt("world_events_at_once", "Events at the Same Time", """How many places there are for events. An event keeps its place until the time between two events has passed. Then a new one happens in the hold where you are.
                           With the numbers that come with Mantella, there are about two events for each day in the game.""", 3, 0, NO_UPPER_LIMIT)
        additional = ConfigValueInt("world_events_additional", "Additional Events in a New Hold", """How many more events can happen when you move to a hold where none has happened lately, although all places are taken.
                           0: a new hold has to wait until a place is free.""", 2, 0, NO_UPPER_LIMIT)
        new_per_day = ConfigValueInt("world_events_new_per_day", "Most New Events per Day", """How many events can happen by themselves on one day in the game. The rest follow on the next days, so the costs are spread out.
                           0: no limit.""", 0, 0, NO_UPPER_LIMIT)
        people = ConfigValueInt("world_events_people", "People Suggested for an Event", """How many people the Writer can pick from, besides the main person. From 1 to 20.
                           More people give it more choice, but every one adds their whole bio and memories to the request.""", 7, 1, 20)
        shortest = ConfigValueInt("world_events_days_shortest", "Shortest Time Between Events", """In days in the game. Each event keeps its place for a time that is drawn at random between the shortest and the longest.
                           0: its place can be free again on the next check.""", 1, 0, NO_UPPER_LIMIT)
        longest = ConfigValueInt("world_events_days_longest", "Longest Time Between Events", """In days in the game. Longer times make fewer events, which costs less.
                           If it is below the shortest time, the shortest time counts.""", 2, 0, NO_UPPER_LIMIT)
        pause = ConfigValueInt("world_events_pause_minutes", "Pause Between Event Checks (Real Minutes)", """For players who often skip many days and don't want to pay for every one of them. With 15, at least 15 minutes on your own clock pass before new events are written.
                           0: no pause. The buttons for events never wait.""", 0, 0, NO_UPPER_LIMIT)
        want = ConfigValueString("world_events_want", "People I Want Events About", """Names, separated by commas. The main person of an event is drawn from this list, if somebody on it lives in the hold where you are.
                              Empty: anybody can be the main person.""", "")
        leave_out = ConfigValueString("world_events_leave_out", "People to Leave Out of Events", """Names, separated by commas. These people are never part of an event.""", "")
        return ModelPart(SETTINGS_PART, lines=(
            SettingsLine("Number of Events", (("At the same time", at_once), ("More in a new hold", additional), ("Most new per day", new_per_day))),
            SettingsLine("Time Between Events", (("Shortest, in days", shortest), ("Longest, in days", longest))),
            SettingsLine("People Suggested", (("For an event", people),)),
            SettingsLine("Whose Events", ((want.name, want), (leave_out.name, leave_out))),
            SettingsLine("Pause Between Checks", (("Real minutes", pause),)),
        ), below_settings=True)
