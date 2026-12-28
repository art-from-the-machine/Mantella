"""How a step turns out, and how many days pass until the next one"""
import random
from dataclasses import dataclass
from typing import Any

from src.world_stories.editable_list import ChangeRefused, EditableList, ListItem
from src.world_stories.story_tables import RESULTS, Row
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

log = get_topic_logger(LogTopic.WORLD_STORIES)

HIGHEST_CHANCE = 100
MOST_IN_A_ROW = 2
NO_LIMIT = "none" # In the file of the player, where an empty field means that nothing was changed


@dataclass(frozen=True)
class StepResult(ListItem):
    chance: int = 0
    limit: int | None = None # Most per story. None for no limit


def _whole_number(text: str) -> int | None:
    try:
        return int(float(text))
    except (TypeError, ValueError, OverflowError):
        return None


class StepResults(EditableList[StepResult]):
    KIND = "result"
    FILE_NAME = RESULTS
    TEXT_FIELDS = ("name", "sentence", "chance", "limit")

    def _make(self, row: Row, is_own: bool) -> StepResult:
        chance = min(HIGHEST_CHANCE, max(0, _whole_number(row.get("chance", "")) or 0))
        limit = _whole_number(row.get("limit", ""))
        if limit is not None and limit <= 0:
            limit = None
        return StepResult(row["id"], row["name"], row["sentence"], is_own=is_own, chance=chance, limit=limit)

    def change(self, item_id: str, **values: Any) -> None:
        """An empty limit means no limit, also for one that comes with a limit"""
        if "limit" in values and not values["limit"]:
            has_limit = any(item.id == item_id and item.limit is not None for item in self.shipped_items())
            values["limit"] = NO_LIMIT if has_limit else ""
        super().change(item_id, **values)

    def _check_enough_left(self, items: list[StepResult]) -> None:
        if not StepResults.is_enough(items):
            raise ChangeRefused("At least one result without a limit must stay ticked, with a chance above 0. "
                                "Otherwise, there could be nothing left to draw in the middle of a story.")

    @staticmethod
    def is_enough(items: list[StepResult]) -> bool:
        return any(item.is_used and item.chance > 0 and item.limit is None for item in items)

    @staticmethod
    def read_chance(text: object) -> int:
        """A chance the player typed. Raises ChangeRefused if it is no number from 0 to 100"""
        number = _whole_number(str(text).strip())
        if number is None or not 0 <= number <= HIGHEST_CHANCE:
            raise ChangeRefused(f"The chance must be a number from 0 to {HIGHEST_CHANCE}.")
        return number

    @staticmethod
    def read_limit(text: object) -> int | None:
        """Most per story, as the player typed it. Empty or "No limit" for none"""
        cleaned = str(text if text is not None else "").strip().lower()
        if cleaned in ("", "none", "nan", "no limit"):
            return None
        number = _whole_number(cleaned)
        if number is None or number < 1:
            raise ChangeRefused("The most per story must be a number from 1 up, or empty for no limit.")
        return number

    def for_drawing(self) -> list[StepResult]:
        """The results the dice choose from"""
        items = self.items()
        if not self.is_enough(items): # Only possible if the file was changed by hand
            log.warning("No result without a limit is ticked with a chance above 0, so the results that come with Mantella are used")
            items = self.shipped_items()
        return [item for item in items if item.is_used and item.chance > 0]

    def shares(self) -> str:
        """What the chances mean, for the page: 'Of 100 steps: 50 Success, 30 Failure, 20 Plot Twist.'"""
        results = self.for_drawing()
        total = sum(result.chance for result in results)
        return "Of 100 steps: " + ", ".join(f"{round(100 * result.chance / total)} {result.name}" for result in results) + "."


class StoryDice:
    """Receives its source of random numbers from outside, so tests can repeat a result"""

    def __init__(self, results: StepResults, rng: random.Random):
        self.__results = results
        self.__rng = rng

    def roll(self, results_so_far: list[str]) -> StepResult:
        """How the next step turns out.

        Args:
            results_so_far: the identifiers of the results the story has had, in their order. '' for steps without dice
        """
        possible = [result for result in self.__results.for_drawing() if result.limit is None or results_so_far.count(result.id) < result.limit]
        last = results_so_far[-MOST_IN_A_ROW:]
        if len(last) == MOST_IN_A_ROW and len(set(last)) == 1:
            possible = [result for result in possible if result.id != last[0]] or possible
        return self.__rng.choices(possible, weights=[result.chance for result in possible])[0]

    def days_until_next(self, shortest: int, longest: int) -> int:
        shortest = max(0, shortest)
        return self.__rng.randint(shortest, max(shortest, longest))
