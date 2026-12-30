import pytest

from tests.only_this_pc import only_this_pc # noqa: F401 (no test here may reach a language model)
from tests.world_events.event_world import EventWorld, WorldWithBoth


@pytest.fixture
def world(tmp_path, default_config) -> EventWorld:
    return EventWorld(str(tmp_path), default_config)


@pytest.fixture
def both(tmp_path, default_config) -> WorldWithBoth:
    return WorldWithBoth(str(tmp_path), default_config)
