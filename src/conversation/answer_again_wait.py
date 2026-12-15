import asyncio
import threading
import time


class AnswerAgainWait:
    """The game's request that waits for Answer again in the conversation editor, while the player types or uses push to talk.
    Nothing else reaches the game then: it sends nothing until the player's line. So the game sends this at the start of the player's
    turn, and Answer again answers it. One at a time: a new one ends the one before"""

    # Answer again clicked just before the game's request arrived, as when the player's turn had only just begun: that request is
    # answered at once. Later than this, the click is forgotten
    ANSWER_KEPT_SECONDS = 3.0

    def __init__(self):
        self.__lock = threading.Lock()
        self.__waiting: tuple[asyncio.AbstractEventLoop, asyncio.Future] | None = None
        self.__answered_at: float | None = None
        self.__has_game_waited = False # An older add-on never sends the request: Answer again then waits for "."

    def wait(self) -> asyncio.Future:
        """The game's request arrived. Called in the server's event loop

        Returns:
            asyncio.Future: True once Answer again is clicked, False if the wait ends without it
        """
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        with self.__lock:
            self.__has_game_waited = True
            before = self.__take()
            if self.__answered_at is not None and time.monotonic() - self.__answered_at <= self.ANSWER_KEPT_SECONDS:
                future.set_result(True)
            else:
                self.__waiting = (loop, future)
            self.__answered_at = None
        self.__finish(before, False)
        return future

    def answer(self) -> bool:
        """Answer again was clicked during the player's turn

        Returns:
            bool: True if the game hears it: it is waiting, or the request is on its way. False with an add-on that never sends it
        """
        with self.__lock:
            waiting = self.__take()
            if not waiting:
                if not self.__has_game_waited:
                    return False
                self.__answered_at = time.monotonic()
                return True
        self.__finish(waiting, True)
        return True

    def end(self):
        """The game sent something else, or the conversation ended: a wait ends without Answer again, and a click just before is forgotten"""
        with self.__lock:
            waiting = self.__take()
            self.__answered_at = None
        self.__finish(waiting, False)

    def __take(self) -> tuple[asyncio.AbstractEventLoop, asyncio.Future] | None:
        waiting = self.__waiting
        self.__waiting = None
        return waiting

    @staticmethod
    def __finish(waiting: tuple[asyncio.AbstractEventLoop, asyncio.Future] | None, answered: bool):
        if not waiting:
            return
        loop, future = waiting
        def finish():
            if not future.done():
                future.set_result(answered)
        try:
            loop.call_soon_threadsafe(finish) # The future belongs to the server's event loop, and this can be called from any thread
        except RuntimeError:
            pass # The event loop has closed: nobody waits anymore
