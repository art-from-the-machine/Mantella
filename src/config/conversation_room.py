"""How much of the AI model's room (its token count) each part of a conversation may take.

Players set four whole percentages on the Large Language Model tab. Values that don't work together are corrected here, with a
message for the log, so a conversation can never end up summarizing itself after every reply.
"""
from dataclasses import dataclass

BIOS_AND_MEMORIES_DEFAULT = 45
SUMMARIZE_AT_DEFAULT = 90
LINES_KEPT_DEFAULT = 10
SHORTEN_MEMORIES_DEFAULT = 30

BIOS_AND_MEMORIES_LOW, BIOS_AND_MEMORIES_HIGH = 20, 70
SUMMARIZE_AT_LOW, SUMMARIZE_AT_HIGH = 40, 95 # 40: the lowest Bios and memories (20) and Lines kept (2) still fit, with ROOM_TO_TALK
LINES_KEPT_LOW, LINES_KEPT_HIGH = 2, 30
SHORTEN_MEMORIES_LOW, SHORTEN_MEMORIES_HIGH = 10, 70

# After a long conversation is summarized, the new start (bios and memories) plus the lines kept must leave this much room below
# "Summarize the conversation at", or the very next reply would summarize it again
ROOM_TO_TALK = 15


@dataclass(frozen=True)
class ConversationRoom:
    """The four settings as shares of the model's token count (0.45 for 45%)"""
    bios_and_memories: float
    summarize_at: float
    lines_kept: float
    shorten_memories: float


def fit_conversation_room(bios_and_memories: int, summarize_at: int, lines_kept: int, shorten_memories: int) -> tuple[ConversationRoom, list[str]]:
    """Corrects values that don't work together. Returns the shares to use and a message for each correction"""
    corrections: list[str] = []
    summarize_at = min(max(summarize_at, SUMMARIZE_AT_LOW), SUMMARIZE_AT_HIGH)
    bios_and_memories = min(max(bios_and_memories, BIOS_AND_MEMORIES_LOW), BIOS_AND_MEMORIES_HIGH)
    lines_kept = min(max(lines_kept, LINES_KEPT_LOW), LINES_KEPT_HIGH)
    shorten_memories = min(max(shorten_memories, SHORTEN_MEMORIES_LOW), SHORTEN_MEMORIES_HIGH)

    most_after_summarizing = summarize_at - ROOM_TO_TALK
    if bios_and_memories + lines_kept > most_after_summarizing:
        # Bios and memories give way first: it's the most they may take, and with a large model they seldom need all of it.
        # The lines kept fill their share in every long conversation
        wanted_lines, wanted_bios = lines_kept, bios_and_memories
        bios_and_memories = max(most_after_summarizing - lines_kept, BIOS_AND_MEMORIES_LOW)
        lines_kept = min(lines_kept, most_after_summarizing - bios_and_memories)
        corrections.append(f"'Bios and memories: up to' ({wanted_bios}%) plus 'Lines kept after summarizing' ({wanted_lines}%) must stay at least "
                           f"{ROOM_TO_TALK} below 'Summarize the conversation at' ({summarize_at}%), or long conversations would summarize after every reply. "
                           f"Using {bios_and_memories}% and {lines_kept}% instead.")
    if shorten_memories > bios_and_memories:
        corrections.append(f"'Shorten memories at' ({shorten_memories}%) can't be higher than 'Bios and memories: up to' ({bios_and_memories}%), "
                           f"or NPCs' memories would grow too long to fit and be left out. Using {bios_and_memories}% instead.")
        shorten_memories = bios_and_memories
    return ConversationRoom(bios_and_memories / 100, summarize_at / 100, lines_kept / 100, shorten_memories / 100), corrections
