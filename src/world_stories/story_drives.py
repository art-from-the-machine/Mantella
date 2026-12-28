"""What drives the main person of a story, and drawing three of them for a new one"""
import random
from src.world_stories.editable_list import ChangeRefused, EditableList, ListItem
from src.world_stories.story import DriveText
from src.world_stories.story_tables import DRIVES, Row
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

log = get_topic_logger(LogTopic.WORLD_STORIES)

DRIVES_PER_STORY = 3
NOT_REPEATED_FOR = 3 # The drives of this many last stories are left out


class StoryDrives(EditableList[ListItem]):
    KIND = "drive"
    FILE_NAME = DRIVES
    DRAWN_FOR = "story"
    LOG = log

    def _make(self, row: Row, is_own: bool) -> ListItem:
        return ListItem(row["id"], row["name"], row["sentence"], is_own=is_own)

    def _check_enough_left(self, items: list[ListItem]) -> None:
        if sum(1 for item in items if item.is_used) < DRIVES_PER_STORY:
            raise ChangeRefused(f"At least {DRIVES_PER_STORY} drives must stay ticked, because every new {self.DRAWN_FOR} needs {DRIVES_PER_STORY}.")

    def draw(self, used_before: list[str], rng: random.Random) -> list[DriveText]:
        """Three drives for a new story.

        Args:
            used_before: the identifiers of the drives of all stories so far, the newest last
        """
        available = self.used()
        if len(available) < DRIVES_PER_STORY: # Only possible if the file was changed by hand
            self.LOG.warning(f"Fewer than {DRIVES_PER_STORY} drives are ticked, so the drives that come with Mantella are used")
            available = self.shipped_items()
        recent = used_before[-NOT_REPEATED_FOR:]
        fresh = [drive for drive in available if drive.id not in recent]
        # Too few left: those used the longest time ago come back first
        last_use = {drive_id: position for position, drive_id in enumerate(recent)}
        for drive in sorted((drive for drive in available if drive.id in recent), key=lambda drive: last_use[drive.id]):
            if len(fresh) >= DRIVES_PER_STORY:
                break
            fresh.append(drive)
        return [DriveText(drive.id, drive.name, drive.sentence) for drive in rng.sample(fresh, DRIVES_PER_STORY)]
