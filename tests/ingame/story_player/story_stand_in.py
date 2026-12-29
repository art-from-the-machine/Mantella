"""The stand-in AI service of the in-game test of the player in World Stories. It speaks enough of the OpenAI chat API for MantellaSoftware,
and answers at once. The story it writes always goes the same way: who wants to talk to the player after which step, and who waits for them, is
in the StoryPlan of the test.

Each kind of request has a model of its own name, so the service knows what it is asked for without reading the prompt."""
import json
import re
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from tests.world_stories.story_world import FakeJudge, FakeWriter

NPC, SUMMARY, GAME_MASTER, WRITER, JUDGE, OTHER = ("test-npc", "test-summary", "test-game-master", "test-story-writer", "test-story-judge", "test-other")
MODELS = (NPC, SUMMARY, GAME_MASTER, WRITER, JUDGE, OTHER)
WAITING = "the question who waits for the player" # Goes to the judge's model too, and is recorded under this name


@dataclass(frozen=True)
class StoryPlan:
    """What the judge's model answers in a test"""
    wishes: dict[int, dict[str, str]] # After which step who wants to talk to the player, and why. In this order, which is also the order they come in
    waits: tuple[dict[str, str], ...] = () # Who waits for the player the first time Mantella asks, the second time and so on, and why. Then nobody
    waiting_place: str = ""


WISHES: dict[int, dict[str, str]] = {
    2: {"Hulda": "She wants to ask about the empty barrels"},
    3: {"Hulda": "She has found out who took the barrels", "Mikael": "He was seen next to the barrels", "Farengar Secret-Fire": "He needs one of the barrels"},
}
SOMEBODY_COMES = StoryPlan(WISHES) # Played by MantellaStoryTest
STORY_WAITS = StoryPlan({}, waits=( # Played by MantellaStoryWaitTest
    {"Farengar Secret-Fire": "He wants to show the player a barrel", "Mikael": "He has promised to be there"},
    {"Farengar Secret-Fire": "He has found another barrel"},
    {"Farengar Secret-Fire": "He wants to open the last barrel with the player", "Mikael": "He wants to see what is in it"},
), waiting_place="The Bannered Mare")
NPC_ANSWER = "Alright."
SUMMARY_ANSWER = "They talked about the barrels."


@dataclass
class Entry:
    """Something that happened during the test"""
    kind: str # GAME, MANTELLA, NOTE or MODEL
    what: str # The type of the message, the note itself, or the model
    data: dict[str, Any]


GAME = "game" # A message of the game
MANTELLA = "mantella" # The reply to one
NOTE = "note" # What the test in the game says about itself
MODEL = "model" # A request to the stand-in, with its answer


class Recording:
    """Everything that happened, in order, also in a file for looking at it afterwards"""

    def __init__(self, path: str):
        self.__path = path
        self.__lock = threading.Lock()
        self.__entries: list[Entry] = []

    def add(self, kind: str, what: str, data: dict[str, Any]) -> None:
        with self.__lock:
            self.__entries.append(Entry(kind, what, data))
            with open(self.__path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"time": round(time.time(), 2), "kind": kind, "what": what, "data": data}, ensure_ascii=False) + "\n")

    @property
    def entries(self) -> list[Entry]:
        with self.__lock:
            return list(self.__entries)


class StoryAuthor:
    """Answers the requests of World Stories, like the made-up models of its tests"""

    def __init__(self, plan: StoryPlan) -> None:
        self.__lock = threading.Lock()
        self.__plan = plan
        self.__writer, self.__judge = FakeWriter(), FakeJudge()

    def answer(self, kind: str, prompt: str) -> str:
        """
        Args:
            kind: WRITER, JUDGE or WAITING
            prompt: the first message of the request
        """
        with self.__lock:
            fake = {WRITER: self.__writer, JUDGE: self.__judge, WAITING: self.__judge.waiting}[kind]
            fake.prompts.append(prompt)
            if kind == JUDGE:
                self.__judge.wants = self.__plan.wishes.get(judged_step(prompt), {})
            elif kind == WAITING:
                number = len(fake.prompts)
                self.__judge.waiting.waits = self.__plan.waits[number - 1] if number <= len(self.__plan.waits) else {}
                self.__judge.waiting.place = self.__plan.waiting_place or None
            return json.dumps(fake.good_answer(prompt))


def kind_of_request(model: str, texts: list[str]) -> str:
    """The model, but the judge's model is also asked who waits for the player (WAITING)"""
    return WAITING if model == JUDGE and any('"waits_for_player"' in text for text in texts[1:]) else model


def judged_step(prompt: str) -> int:
    """Which step the judge is asked about. 0 for a new story, which this test has none of"""
    found = re.search(r"step (\d+) of the story below", prompt)
    return int(found.group(1)) if found else 0


def written_step(prompt: str) -> int:
    """Which step the writer is asked for"""
    found = re.search(r"This is step (\d+)\. The story can have", prompt)
    return int(found.group(1)) if found else 0


def message_texts(request: dict[str, Any]) -> list[str]:
    contents = [message.get("content") for message in request.get("messages", [])]
    return [content if isinstance(content, str) else json.dumps(content) for content in contents]


class StoryStandIn(BaseHTTPRequestHandler):
    recording: Recording
    author: StoryAuthor

    def log_message(self, format: str, *args: Any):
        pass

    def __send_json(self, value: dict[str, Any]):
        body = json.dumps(value).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.__send_json({"object": "list", "data": [{"id": model, "object": "model", "owned_by": "test"} for model in MODELS]})

    def __answer(self, model: str, texts: list[str]) -> str:
        if model in (WRITER, JUDGE, WAITING):
            return self.author.answer(model, texts[0] if texts else "")
        if model == GAME_MASTER: # NPC Initiative: nobody comes because of it
            return json.dumps({"next": "Nobody", "reason": "the test"})
        return SUMMARY_ANSWER if model == SUMMARY else NPC_ANSWER

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        model, texts = str(request.get("model", "")), message_texts(request)
        kind = kind_of_request(model, texts)
        try:
            answer = self.__answer(kind, texts)
        except Exception as e: # A prompt it doesn't understand. The checks show it
            self.recording.add(MODEL, kind, {"text": "\n\n".join(texts), "answer": "", "error": repr(e)})
            self.send_error(400, "The stand-in AI service does not understand this request")
            return
        self.recording.add(MODEL, kind, {"text": "\n\n".join(texts), "answer": answer})
        made = int(time.time())
        if not request.get("stream"):
            self.__send_json({"id": "stand-in", "object": "chat.completion", "created": made, "model": model,
                              "choices": [{"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
                              "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        for delta, finish in [({"role": "assistant", "content": answer}, None), ({}, "stop")]:
            chunk = {"id": "stand-in", "object": "chat.completion.chunk", "created": made, "model": model,
                     "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode("utf-8"))
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def start_story_stand_in(port: int, recording: Recording, plan: StoryPlan = SOMEBODY_COMES) -> ThreadingHTTPServer:
    """Raises OSError when the port is taken"""
    handler = type("StandInOfThisTest", (StoryStandIn,), {"recording": recording, "author": StoryAuthor(plan)})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
