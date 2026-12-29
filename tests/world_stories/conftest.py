import socket

import pytest

from tests.world_stories.story_world import World


@pytest.fixture(autouse=True)
def only_this_pc(monkeypatch):
    """No test may reach anything outside of this PC, above all no language model"""
    connect = socket.socket.connect

    def only_here(self, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"A test tried to reach {address}")
        return connect(self, address)
    monkeypatch.setattr(socket.socket, "connect", only_here)


@pytest.fixture
def world(tmp_path, default_config) -> World:
    return World(str(tmp_path), default_config)
