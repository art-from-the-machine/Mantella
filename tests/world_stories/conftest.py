import pytest

from tests.world_stories.story_world import World


@pytest.fixture
def world(tmp_path, default_config) -> World:
    return World(str(tmp_path), default_config)
