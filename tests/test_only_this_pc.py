"""The guard itself: no way out of this PC, and nothing in the way of a server on it"""
import asyncio
import http.server
import re
import socket
import threading
import traceback
from pathlib import Path

import httpx
import pytest
import requests

from tests.only_this_pc import only_this_pc # noqa: F401 (for every test here)

TESTS = Path(__file__).parent
OUTSIDE = ["https://openrouter.ai/api/v1", "http://93.184.215.14/"] # The second one needs no lookup of a name
REFUSED = "A test tried to reach"


@pytest.mark.parametrize("url", OUTSIDE)
def test_requests_and_httpx_get_nowhere(url: str):
    for send in (lambda: requests.get(url, timeout=5), lambda: httpx.get(url, timeout=5)):
        with pytest.raises(AssertionError, match=REFUSED):
            send()


@pytest.mark.parametrize("url", OUTSIDE)
def test_asyncio_gets_nowhere(url: str):
    """The way of the conversations' language models"""
    async def ask() -> None:
        async with httpx.AsyncClient(timeout=5) as client:
            await client.get(url)
    with pytest.raises((AssertionError, ExceptionGroup)) as error: # asyncio puts it into a group
        asyncio.run(ask())
    assert REFUSED in "".join(traceback.format_exception(error.value))


def test_a_socket_gets_nowhere():
    with socket.socket() as s:
        for connect in (s.connect, s.connect_ex):
            with pytest.raises(AssertionError, match=REFUSED):
                connect(("93.184.215.14", 443))


def test_a_server_on_this_pc_can_be_reached():
    class Hello(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(204)
            self.end_headers()

        def log_message(self, format, *args):
            pass
    server = http.server.HTTPServer(("127.0.0.1", 0), Hello)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for host in ("127.0.0.1", "localhost"):
            assert httpx.get(f"http://{host}:{server.server_port}/").status_code == 204
    finally:
        server.shutdown()
        server.server_close()


def test_everything_about_the_world_has_the_guard():
    """Also test files that come later"""
    guarded = re.compile(r"^from tests\.only_this_pc import only_this_pc\b", re.MULTILINE)
    for folder in ("world_stories", "world_events"):
        assert guarded.search((TESTS / folder / "conftest.py").read_text(encoding="utf-8")), folder
    others = [path for path in TESTS.rglob("test_*.py") if path.parent.name not in ("world_stories", "world_events")
              and re.search(r"tests\.world_(stories|events)|src\.world_(stories|events)", path.read_text(encoding="utf-8"))]
    assert len(others) >= 3
    assert [path.name for path in others if not guarded.search(path.read_text(encoding="utf-8"))] == []
