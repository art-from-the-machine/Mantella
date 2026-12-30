"""Keeps tests from reaching anything outside of this PC, above all a real language model, which would cost money. A conftest.py or a test file
that imports only_this_pc has it for all of its tests"""
import asyncio
import socket
from typing import Any

import pytest

THIS_PC = {"127.0.0.1", "localhost", "::1", "0.0.0.0", "::", ""}


def _refuse_others(host: Any) -> None:
    name = host.decode("ascii", "replace") if isinstance(host, bytes) else host
    if name is not None and name not in THIS_PC:
        raise AssertionError(f"A test tried to reach {name}")


@pytest.fixture(autouse=True)
def only_this_pc(monkeypatch):
    """Every way out is closed on its own: on Windows, asyncio connects without the socket's connect, and looks up no address that is a number"""
    look_up, connect, connect_ex, connect_async = socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex, asyncio.BaseEventLoop.create_connection

    def look_up_here(host, *args, **kwargs):
        _refuse_others(host)
        return look_up(host, *args, **kwargs)

    def connect_here(self, address):
        if isinstance(address, tuple):
            _refuse_others(address[0])
        return connect(self, address)

    def connect_ex_here(self, address):
        if isinstance(address, tuple):
            _refuse_others(address[0])
        return connect_ex(self, address)

    async def connect_async_here(self, protocol_factory, host=None, *args, **kwargs):
        _refuse_others(host)
        return await connect_async(self, protocol_factory, host, *args, **kwargs)
    monkeypatch.setenv("GRADIO_ANALYTICS_ENABLED", "False") # Otherwise, the pages report to their makers that they were built
    monkeypatch.setattr(socket, "getaddrinfo", look_up_here)
    monkeypatch.setattr(socket.socket, "connect", connect_here)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex_here)
    monkeypatch.setattr(asyncio.BaseEventLoop, "create_connection", connect_async_here)
