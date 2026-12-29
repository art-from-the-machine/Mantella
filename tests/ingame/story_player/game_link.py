"""Sits between the game and MantellaSoftware during the in-game test of the player in World Stories. The game sends everything here while the
test runs. It is passed on unchanged and recorded, except for the notes of the test itself, which MantellaSoftware never sees.

As only the test in the game sends its messages to this port, the player's own playthrough never reaches MantellaSoftware during the test."""
import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from src.http.communication_constants import communication_constants as comm_consts
from tests.ingame.story_player.story_stand_in import GAME, MANTELLA, NOTE, Recording

NOTE_TYPE = "mantella_story_test_note" # As MantellaStoryTest.Note sends it, with the keys "at" and "note"
# A reply the game does nothing with
NOTHING = {comm_consts.KEY_REPLYTYPE: comm_consts.KEY_REPLYTYPE_WORLDSTORIES, comm_consts.KEY_WORLDSTORIES_ASKQUESTS: False, comm_consts.KEY_WORLDSTORIES_ASKNEWS: False}


class GameLink(BaseHTTPRequestHandler):
    recording: Recording
    mantella_port: int
    before_first_day: Callable[[dict[str, Any]], None] # Called with the first daily message, before MantellaSoftware gets it
    first_day_lock: threading.Lock
    first_days: list[bool] # Not empty once that has happened

    def log_message(self, format: str, *args: Any):
        pass

    def __send(self, status: int, content_type: str, body: bytes) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass # The game was closed

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        message = json.loads(body.decode("utf-8", errors="replace") or "{}")
        kind = str(message.get(comm_consts.KEY_REQUESTTYPE, ""))
        if kind.lower() == NOTE_TYPE: # The game can change the case of a text
            note = str(message.get("note", ""))
            self.recording.add(NOTE, note, {"at": message.get("at", 0)})
            print(f"  {note}")
            self.__send(200, "application/json", json.dumps(NOTHING).encode("utf-8"))
            return
        if kind == comm_consts.KEY_REQUESTTYPE_WORLDSTORIES_DAY:
            with self.first_day_lock:
                if not self.first_days:
                    self.first_days.append(True)
                    self.before_first_day(message)
        self.recording.add(GAME, kind, message)
        try:
            status, content_type, reply = self.__pass_on(body)
        except (OSError, http.client.HTTPException) as e:
            print(f"  MantellaSoftware can't be reached on port {self.mantella_port}. Is it running? ({e})")
            self.__send(502, "text/plain", b"MantellaSoftware can't be reached")
            return
        try:
            self.recording.add(MANTELLA, kind, json.loads(reply))
        except ValueError:
            self.recording.add(MANTELLA, kind, {"unreadable": reply.decode("utf-8", errors="replace"), "status": status})
        self.__send(status, content_type, reply)

    def __pass_on(self, body: bytes) -> tuple[int, str, bytes]:
        """Without a time limit, as the request for news stays open until there is some"""
        connection = http.client.HTTPConnection("127.0.0.1", self.mantella_port)
        try:
            connection.request("POST", self.path, body, {"Content-Type": self.headers.get("Content-Type") or "application/json"})
            reply = connection.getresponse()
            return reply.status, reply.getheader("Content-Type") or "application/json", reply.read()
        finally:
            connection.close()


def start_game_link(port: int, mantella_port: int, recording: Recording, before_first_day: Callable[[dict[str, Any]], None]) -> ThreadingHTTPServer:
    """Raises OSError when the port is taken"""
    handler = type("GameLinkOfThisTest", (GameLink,), {"recording": recording, "mantella_port": mantella_port, "before_first_day": staticmethod(before_first_day),
                                                       "first_day_lock": threading.Lock(), "first_days": []})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
