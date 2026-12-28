import pytest

from tests.world_events.event_world import EventWorld, WorldWithBoth


@pytest.fixture
def world(tmp_path, default_config) -> EventWorld:
    return EventWorld(str(tmp_path), default_config)


@pytest.fixture
def both(tmp_path, default_config) -> WorldWithBoth:
    return WorldWithBoth(str(tmp_path), default_config)
