import pytest

from tests.only_this_pc import only_this_pc # noqa: F401 (no test here may reach a language model)
from tests.world_stories.story_world import World


@pytest.fixture
def world(tmp_path, default_config) -> World:
    return World(str(tmp_path), default_config)
