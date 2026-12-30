"""The NPCs as the dropdowns show them: "Ysolda (01A69A) — Nord". Used by the Bio Editor and the World tab"""
from typing import Any, Iterator

import pandas as pd

from src.bio_template_manager import effective_tags, split_tags
from src.world_stories.story import PersonRef


def _rows(df: pd.DataFrame, *columns: str) -> Iterator[tuple[Any, ...]]:
    """These cells of every row. '' for a column that doesn't exist"""
    return zip(*(df[column] if column in df.columns else [""] * len(df) for column in columns))


def build_labels_and_map(df: pd.DataFrame | None) -> tuple[list[str], dict[str, str], dict[str, str]]:
    """Every label, the key of each label, and the label of each key"""
    labels: list[str] = []
    label_to_key: dict[str, str] = {}
    key_to_label: dict[str, str] = {}
    if df is None or df.empty:
        return labels, label_to_key, key_to_label
    for name, base_id, race in _rows(df, "name", "base_id", "race"):
        label = f"{name} ({base_id}) — {race}"
        key = f"{name}§{base_id}§{race}"
        labels.append(label)
        label_to_key[label] = key
        key_to_label[key] = label
    return labels, label_to_key, key_to_label


def people_by_label(df: pd.DataFrame | None) -> dict[str, PersonRef]:
    """Whom each label means. If two NPCs have the same one, the first"""
    people: dict[str, PersonRef] = {}
    if df is None or df.empty:
        return people
    for name, base_id, race, ref_id in _rows(df, "name", "base_id", "race", "ref_id"):
        people.setdefault(f"{name} ({base_id}) — {race}", PersonRef.of("" if pd.isna(name) else name, base_id, "" if pd.isna(ref_id) else ref_id))
    return people


def tags_in_use(df: pd.DataFrame | None) -> list[str]:
    """Every tag that somebody has, sorted. Uses each NPC's tags at runtime, as npcs_by_tag does"""
    if df is None or df.empty:
        return []
    return sorted({tag for tags, overwrite in _rows(df, "tags", "tags_overwrite") for tag in split_tags(effective_tags(tags, overwrite))}, key=str.casefold)
