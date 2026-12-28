"""The lists the player can change: the drives, and how a step can turn out"""
import os
import random
import shutil
from collections import Counter

import pytest

from src.world_stories.editable_list import ChangeRefused
from src.world_stories.story_dice import StepResults, StoryDice
from src.world_stories.story_drives import StoryDrives
from src.world_stories.story_tables import DRIVES, RESULTS, StoryTables, TableFolders
from tests.world_stories.story_world import SHIPPED_LISTS, World


@pytest.fixture
def folders(tmp_path) -> TableFolders:
    """A copy of the lists that come with Mantella, so a test can play an update"""
    shipped = tmp_path / "shipped"
    shutil.copytree(SHIPPED_LISTS, shipped)
    return TableFolders((str(shipped),), str(tmp_path / "personal"))


@pytest.fixture
def drives(folders) -> StoryDrives:
    return StoryDrives(StoryTables(folders))


@pytest.fixture
def results(folders) -> StepResults:
    return StepResults(StoryTables(folders))


def write(folder: str, file: str, text: str) -> None:
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, file), "w", encoding="utf-8", newline="") as f:
        f.write(text)


def draw(drives: StoryDrives, used=(), times=200) -> set[str]:
    rng = random.Random(3)
    return {drive.id for _ in range(times) for drive in drives.draw(list(used), rng)}


# --- Drives ---

def test_the_drives_that_come_with_mantella(drives: StoryDrives):
    assert len(drives.items()) == 28
    assert len({drive.id for drive in drives.items()}) == len({drive.name for drive in drives.items()}) == 28
    assert draw(drives, times=600) == {drive.id for drive in drives.items()}


def test_a_drive_that_is_off_is_never_drawn_and_an_own_one_can_be(drives: StoryDrives):
    drives.set_used("money", False)
    own = drives.add("Cheese", " They love\n cheese. ")
    assert own.is_own and own.sentence == "They love cheese."
    drawn = draw(drives, times=600)
    assert "money" not in drawn and own.id in drawn
    drives.delete(own.id)
    assert own.id not in draw(drives, times=600)


def test_the_drives_of_the_last_three_stories_are_left_out(drives: StoryDrives):
    assert not {"money", "sex", "pride"} & draw(drives, used=["affection", "money", "sex", "pride"], times=600)
    assert "affection" in draw(drives, used=["affection", "money", "sex", "pride"], times=600)


def test_with_few_drives_the_oldest_come_back_first(drives: StoryDrives):
    for drive in drives.items():
        if drive.id not in ("money", "affection", "sex", "pride"):
            drives.set_used(drive.id, False)
    assert draw(drives, used=["money", "affection", "sex"]) == {"pride", "money", "affection"}
    for drawn in (StoryDrives.draw(drives, ["money", "affection", "sex"], random.Random(seed)) for seed in range(20)):
        assert len({drive.id for drive in drawn}) == 3


def test_three_drives_must_stay(drives: StoryDrives):
    for drive in drives.items()[3:]:
        drives.set_used(drive.id, False)
    with pytest.raises(ChangeRefused, match="At least 3 drives must stay ticked"):
        drives.set_used(drives.items()[0].id, False)
    own = drives.add("Cheese", "They love cheese.")
    drives.set_used(drives.items()[0].id, False)
    with pytest.raises(ChangeRefused, match="At least 3"):
        drives.delete(own.id)


def test_what_the_page_refuses(drives: StoryDrives):
    for name, sentence, reason in (("", "text", "needs a name"), ("Cheese", " ", "needs a name"), ("MONEY", "text", "already a drive called")):
        with pytest.raises(ChangeRefused, match=reason):
            drives.add(name, sentence)
    with pytest.raises(ChangeRefused, match="already a drive called Sex"):
        drives.change("money", name="Sex")
    with pytest.raises(ChangeRefused, match="comes with Mantella"):
        drives.delete("money")
    with pytest.raises(ChangeRefused, match="no longer exists"):
        drives.change("no_such_drive", name="A")


def test_default_brings_the_original_text_back(drives: StoryDrives):
    before = next(drive for drive in drives.items() if drive.id == "money")
    drives.change("money", name="Gold", sentence="They want gold.")
    drives.set_used("money", False)
    assert drives.has_own_text("money")
    drives.restore_default("money")
    after = next(drive for drive in drives.items() if drive.id == "money")
    assert (after.name, after.sentence) == (before.name, before.sentence) and not after.is_used # Still off
    own = drives.add("Cheese", "They love cheese.")
    with pytest.raises(ChangeRefused, match="is your own"):
        drives.restore_default(own.id)


def test_an_update_keeps_what_the_player_changed(folders, drives: StoryDrives):
    drives.set_used("sex", False)
    drives.change("money", sentence="My own text.")
    own = drives.add("Cheese", "They love cheese.")
    path = os.path.join(folders.shipped[0], DRIVES)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    text = text.replace("money,Money,", "money,Wealth,").replace('"There is somebody they care about', '"New text: there is somebody they care about')
    write(folders.shipped[0], DRIVES, text.rstrip("\n") + "\nweather,Weather,They want rain.\n")
    items = {drive.id: drive for drive in StoryDrives(StoryTables(folders)).items()}
    assert not items["sex"].is_used
    assert items["money"].name == "Wealth" and items["money"].sentence == "My own text."
    assert items["affection"].sentence.startswith("New text") and items["weather"].is_used and items[own.id].is_own


def test_a_list_that_was_broken_by_hand(folders, drives: StoryDrives):
    write(folders.personal, DRIVES, "id,use\n" + "\n".join(f"{drive.id},no" for drive in drives.items()))
    assert len(draw(drives)) > 3 # Those that come with Mantella
    write(folders.personal, DRIVES, "\x00\x01 no table ,,,\n;;;")
    assert len(drives.items()) == 28


def test_a_list_of_a_mod_and_a_table_from_a_spreadsheet_program(tmp_path, folders):
    write(str(tmp_path / "mod"), DRIVES, "id,name,sentence\nmoney,Coins,They want coins.\nmod_drive,Mod,They want a mod.\n")
    os.makedirs(folders.personal, exist_ok=True)
    with open(os.path.join(folders.personal, DRIVES), "wb") as f:
        f.write("id,name,sentence,use\nown_cafe,Café,Sie möchten Kaffee.,yes\n".encode("cp1252"))
    items = {drive.id: drive for drive in StoryDrives(StoryTables(TableFolders((*folders.shipped, str(tmp_path / "mod")), folders.personal))).items()}
    assert items["money"].name == "Coins" and "mod_drive" in items and items["own_cafe"].is_own


def test_a_running_story_keeps_its_drive(world: World):
    story = world.with_story(steps=1)
    world.drives().change(story.drive.id, name="Changed", sentence="Changed.")
    world.day(11)
    assert f"Drive: {story.drive.name} ({story.drive.sentence})" in world.writer.prompts[-1]


def test_the_drives_of_a_story_with_an_own_one(world: World):
    drives = world.drives()
    for drive in drives.items()[2:]:
        if len([item for item in drives.items() if item.is_used]) > 3:
            drives.set_used(drive.id, False)
    own = drives.add("Cheese (old)", "They love cheese.")
    for drive in drives.items():
        if drive.is_used and drive.id != own.id and len(drives.used()) > 3:
            drives.set_used(drive.id, False)
    world.with_story(steps=1)
    assert "- Cheese (old): They love cheese." in world.writer.prompts[0]


# --- Results ---

def roll(results: StepResults, so_far=(), times=1000) -> Counter:
    dice = StoryDice(results, random.Random(4))
    return Counter(dice.roll(list(so_far)).id for _ in range(times))


def test_the_chances_that_come_with_mantella(results: StepResults):
    counts = roll(results, times=10000)
    assert abs(counts["success"] / 100 - 50) < 3 and abs(counts["failure"] / 100 - 30) < 3 and abs(counts["plot_twist"] / 100 - 20) < 3
    assert results.shares() == "Of 100 steps: 50 Success, 30 Failure, 20 Plot Twist."


def limit_of(results: StepResults, result: str) -> int | None:
    return next(item.limit for item in results.items() if item.id == result)


def most_drawn(results: StepResults, result: str) -> int:
    """How often it comes up at most in one of 50 very long stories"""
    dice = StoryDice(results, random.Random(1))
    most = 0
    for _ in range(50):
        so_far: list[str] = []
        for _ in range(30):
            so_far.append(dice.roll(so_far).id)
        most = max(most, so_far.count(result))
    return most


def test_two_plot_twists_at_most_unless_the_player_changes_it(results: StepResults):
    """With any chances and any name"""
    results.change("plot_twist", name="Surprise", chance=100)
    results.change("success", chance=1)
    assert limit_of(results, "plot_twist") == 2 == most_drawn(results, "plot_twist")
    assert "plot_twist" not in roll(results, ["plot_twist", "success", "plot_twist"])
    assert "plot_twist" in roll(results, ["plot_twist", "success"])


@pytest.mark.parametrize("limit", [1, 4])
def test_another_limit_for_plot_twists(results: StepResults, limit):
    results.change("plot_twist", chance=100, limit=limit)
    assert limit_of(results, "plot_twist") == limit == most_drawn(results, "plot_twist")
    results.restore_default("plot_twist")
    assert limit_of(results, "plot_twist") == 2


@pytest.mark.parametrize("empty", ["", None])
def test_no_limit_for_plot_twists(folders, results: StepResults, empty):
    results.change("plot_twist", chance=100, limit=empty)
    assert limit_of(results, "plot_twist") is None and most_drawn(results, "plot_twist") > 5
    assert limit_of(StepResults(StoryTables(folders)), "plot_twist") is None # Also after a restart
    results.change("plot_twist", name="Surprise")
    assert limit_of(results, "plot_twist") is None
    results.change("plot_twist", limit=2, name="Plot Twist", chance=20)
    assert limit_of(results, "plot_twist") == 2 and not results.has_own_text("plot_twist")


def test_an_empty_limit_is_no_change_for_a_result_without_one(results: StepResults):
    results.change("success", limit="")
    assert limit_of(results, "success") is None and not results.has_own_text("success")
    own = results.add("Rain", "It rains.", chance=10, limit=1)
    results.change(own.id, limit="")
    assert limit_of(results, own.id) is None


def test_the_same_result_three_times_in_a_row(results: StepResults):
    assert "success" not in roll(results, ["success", "success"])
    assert "success" in roll(results, ["success", "failure", "success"])
    results.set_used("failure", False)
    results.set_used("plot_twist", False)
    assert set(roll(results, ["success", "success"])) == {"success"} # Nothing else is possible


def test_results_that_are_off_or_have_no_chance(results: StepResults):
    results.set_used("failure", False)
    results.change("plot_twist", chance=0)
    assert set(roll(results)) == {"success"}


def test_an_own_result_with_a_limit(results: StepResults):
    own = results.add("Rain", "It rains.", chance=100, limit=1)
    assert own.limit == 1 and own.id in roll(results)
    assert own.id not in roll(results, [own.id])
    results.delete(own.id)
    assert own.id not in roll(results)


def test_a_result_without_a_limit_must_stay(results: StepResults):
    results.set_used("failure", False)
    for change in (lambda: results.set_used("success", False), lambda: results.change("success", chance=0), lambda: results.change("success", limit=2)):
        with pytest.raises(ChangeRefused, match="At least one result without a limit"):
            change()
    assert roll(results)["success"]


def test_a_file_that_leaves_nothing_uses_the_original_results(folders, results: StepResults):
    write(folders.personal, RESULTS, "id,use\nsuccess,no\nfailure,no\n")
    assert set(roll(results)) == {"success", "failure", "plot_twist"}


@pytest.mark.parametrize("text,expected", [("50", 50), (" 0 ", 0), ("100", 100), ("12.0", 12)])
def test_reading_a_chance(text, expected):
    assert StepResults.read_chance(text) == expected


@pytest.mark.parametrize("text", ["", "a lot", "-1", "101", None])
def test_a_chance_that_is_none(text):
    with pytest.raises(ChangeRefused):
        StepResults.read_chance(text)


def test_reading_a_limit():
    assert StepResults.read_limit("3") == 3 and StepResults.read_limit("") is None and StepResults.read_limit("No limit") is None and StepResults.read_limit(None) is None
    for text in ("0", "-2", "many"):
        with pytest.raises(ChangeRefused):
            StepResults.read_limit(text)
