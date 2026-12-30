from src.config.types.config_value import ConfigValue, ConfigValueTag
from src.config.types.config_value_bool import ConfigValueBool
from src.config.types.config_value_int import ConfigValueInt
from src.config.types.config_value_string import ConfigValueString

WORLD_PAGE = "World"
NO_UPPER_LIMIT = 9999999


class WorldDefinitions:
    """World Stories: the settings on the World tab. Its two models are on the LLM tab, its four prompts on the Prompts tab"""
    WRITER_KEY = "world_stories_writer"
    WRITER_LABEL = "World Stories Writer"
    JUDGE_KEY = "world_stories_judge"
    JUDGE_LABEL = "World Stories Judge"
    DEFAULT_PARAMS = {"max_tokens": 32000} # Three long versions, and the model's thinking
    PAGE_DESCRIPTION = """# World Stories
People in Skyrim live through their own stories, without you. Somebody wants something, somebody else is in the way, and every few days something happens. Everybody in a story remembers their part of it, so you can hear about it when you talk to them, and what you tell them can change how it goes on."""

    @staticmethod
    def model_note(key: str) -> str:
        """What the World Stories model of this kind does"""
        return ("Invents three versions of every new story and of every step." if key == WorldDefinitions.WRITER_KEY
                else "Picks the best of the three versions, fixes what doesn't make sense in it, and writes what everybody remembers. Also decides when the next step happens, who wants to talk to you and who waits for you.")

    @staticmethod
    def get_config_values() -> list[ConfigValue]:
        """In the order of the page"""
        side_by_side = [ConfigValueTag.share_row]
        return [
            ConfigValueBool("world_stories_enabled", "Enable World Stories", """Stories begin and go on by themselves, once a day in the game.
                            Choose the models on the Large Language Model tab (World Stories Writer and World Stories Judge).
                            Off: nothing is written by itself, but the buttons for stories still work. People still remember what has already happened, and the stories go on when you turn it back on.""", False),
            ConfigValueInt("world_stories_at_once", "Stories at the Same Time", """How many stories run at once. When one ends, a new one begins in the hold where you are.
                           If you lower the number, the running ones still come to their end.""", 3, 0, NO_UPPER_LIMIT, tags=side_by_side),
            ConfigValueInt("world_stories_additional", "Additional Stories in a New Hold", """How many more stories can begin when you move to a hold where nothing is going on yet.
                           0: a new hold has to wait until a story somewhere else has ended.""", 2, 0, NO_UPPER_LIMIT, tags=side_by_side),
            ConfigValueInt("world_stories_new_per_day", "Most New Stories per Day", """How many stories can begin by themselves on one day in the game. The rest follow on the next days, so the costs are spread out.
                           0: no limit.""", 0, 0, NO_UPPER_LIMIT, tags=side_by_side),
            ConfigValueInt("world_stories_most_steps", "Most Steps per Story", """The last possible step is always the ending. A story can end earlier. Fewer steps make shorter and cheaper stories.
                           Counts for new stories.""", 6, 2, NO_UPPER_LIMIT, tags=side_by_side),
            ConfigValueInt("world_stories_people_new", "People Suggested for a New Story", """How many people the Writer can pick from, besides the main person. From 1 to 20.
                           More people give it more choice, but every one adds their whole bio and memories to the request.""", 7, 1, 20, tags=side_by_side),
            ConfigValueInt("world_stories_people_step", "New People Suggested for Each Step", """How many people from the same hold could join in each later step. From 0 to 20.
                           0: only people the story already mentions, or somebody the Writer thinks of itself.""", 4, 0, 20, tags=side_by_side),
            ConfigValueInt("world_stories_days_shortest", "Shortest Time Between Steps", """In days in the game. The World Stories Judge picks the day that fits the story, between the shortest and the longest time.
                           0: the next step can happen on the same day.""", 1, 0, NO_UPPER_LIMIT, tags=side_by_side),
            ConfigValueInt("world_stories_days_longest", "Longest Time Between Steps", """In days in the game. Longer times make the stories slower and cheaper, and leave you more time to change them.
                           If somebody has agreed to meet you, the story waits for that meeting, but no longer than this after the day its next step was due.
                           If it is below the shortest time, the shortest time counts.""", 5, 0, NO_UPPER_LIMIT, tags=side_by_side),
            ConfigValueInt("world_stories_days_waits", "Days a Story Waits for You", """If you have to be there for what comes next in a story, or agreed to be, people wait for you at a place. If you don't come within this many days in the game, the story goes on without you. Each day is 24 hours, from the moment you get the message.
                           If you agreed on a day, they wait that whole day. If you also agreed on an hour, they wait for 3 hours.
                           0: it waits until you come.""", 1, 0, NO_UPPER_LIMIT),
            ConfigValueInt("world_stories_pause_minutes", "Pause Between Checks (Real Minutes)", """For players who often skip many days and don't want to pay for every one of them. With 15, at least 15 minutes on your own clock pass before new steps are written. The days you skip in the meantime are checked together afterwards.
                           0: no pause. The buttons below never wait.""", 0, 0, NO_UPPER_LIMIT),
            ConfigValueString("world_stories_want", "People I Want Stories About", """Names, separated by commas. The main person of a new story is drawn from this list, if somebody on it lives in the hold where you are.
                              Empty: anybody can be the main person.""", "", tags=side_by_side),
            ConfigValueString("world_stories_leave_out", "People to Leave Out", """Names, separated by commas. These people are never part of a story.""", "", tags=side_by_side),
        ]


class WorldEventsDefinitions:
    """World Events: its settings, below those of World Stories on the World tab. Its two models are on the LLM tab, its two prompts on the Prompts tab.
    None of them has anything to do with those of World Stories"""
    WRITER_KEY = "world_events_writer"
    WRITER_LABEL = "World Events Writer"
    JUDGE_KEY = "world_events_judge"
    JUDGE_LABEL = "World Events Judge"
    DEFAULT_PARAMS = {"max_tokens": 35000} # Three whole events, and the model's thinking
    GROUP = "World Events" # Shown at the end of the World tab
    PAGE_DESCRIPTION = """# World Events
Things happen to people in Skyrim in a single day, without you. Somebody wants something, somebody else is in the way, and by the evening it is settled. Everybody who was there remembers it, so you can hear about it when you talk to them. World Events and World Stories have nothing to do with each other: use one, both or neither."""

    @staticmethod
    def model_note(key: str) -> str:
        """What the World Events model of this kind does"""
        return ("Invents three versions of every event." if key == WorldEventsDefinitions.WRITER_KEY
                else "Picks the best of the three versions, fixes what doesn't make sense in it, and writes what everybody remembers.")

    @staticmethod
    def get_config_values() -> list[ConfigValue]:
        """In the order of the page"""
        side_by_side = [ConfigValueTag.share_row]
        return [
            ConfigValueBool("world_events_enabled", "Enable World Events", """Events happen by themselves, once a day in the game.
                            Choose the models on the Large Language Model tab (World Events Writer and World Events Judge).
                            Off: nothing is written by itself, but the buttons for events still work. People still remember what has already happened.""", False),
            ConfigValueInt("world_events_at_once", "Events at the Same Time", """How many places there are for events. An event keeps its place until the time between two events has passed. Then a new one happens in the hold where you are.
                           With the numbers that come with Mantella, there are about two events for each day in the game.""", 3, 0, NO_UPPER_LIMIT, tags=side_by_side),
            ConfigValueInt("world_events_additional", "Additional Events in a New Hold", """How many more events can happen when you move to a hold where none has happened lately, although all places are taken.
                           0: a new hold has to wait until a place is free.""", 2, 0, NO_UPPER_LIMIT, tags=side_by_side),
            ConfigValueInt("world_events_new_per_day", "Most New Events per Day", """How many events can happen by themselves on one day in the game. The rest follow on the next days, so the costs are spread out.
                           0: no limit.""", 0, 0, NO_UPPER_LIMIT, tags=side_by_side),
            ConfigValueInt("world_events_people", "People Suggested for an Event", """How many people the Writer can pick from, besides the main person. From 1 to 20.
                           More people give it more choice, but every one adds their whole bio and memories to the request.""", 7, 1, 20, tags=side_by_side),
            ConfigValueInt("world_events_days_shortest", "Shortest Time Between Events", """In days in the game. Each event keeps its place for a time that is drawn at random between the shortest and the longest.
                           0: its place can be free again on the next check.""", 1, 0, NO_UPPER_LIMIT, tags=side_by_side),
            ConfigValueInt("world_events_days_longest", "Longest Time Between Events", """In days in the game. Longer times make fewer events, which costs less.
                           If it is below the shortest time, the shortest time counts.""", 2, 0, NO_UPPER_LIMIT, tags=side_by_side),
            ConfigValueInt("world_events_pause_minutes", "Pause Between Event Checks (Real Minutes)", """For players who often skip many days and don't want to pay for every one of them. With 15, at least 15 minutes on your own clock pass before new events are written.
                           0: no pause. The buttons below never wait.""", 0, 0, NO_UPPER_LIMIT),
            ConfigValueString("world_events_want", "People I Want Events About", """Names, separated by commas. The main person of an event is drawn from this list, if somebody on it lives in the hold where you are.
                              Empty: anybody can be the main person.""", "", tags=side_by_side),
            ConfigValueString("world_events_leave_out", "People to Leave Out of Events", """Names, separated by commas. These people are never part of an event.""", "", tags=side_by_side),
        ]
