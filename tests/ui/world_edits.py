"""What the browser does with the texts of an open story or event (EDIT_JS in src/ui/world_editing.py), for the tests of the World tab"""
import json
import re
from html import unescape
from typing import Any

_TEXT_RE = re.compile(r'<(?:div|h2) class="world-edit"[^>]* data-what="([^"]*)" data-text="([^"]*)"')
_BUTTON_RE = re.compile(r'<button type="button" class="world-do"[^>]* data-what="([^"]*)" data-ask="([^"]*)"')
_FIELD_RE = re.compile(r'<div class="world-status-name">([^<]*)</div><div class="world-status-value">(.*?)</div>')


def texts_in(html: str) -> dict[tuple[Any, ...], str]:
    """Every text that can be changed: which one it is -> the text in its box"""
    return {tuple(json.loads(unescape(what))): unescape(text) for what, text in _TEXT_RE.findall(html)}


def fields_in(html: str) -> dict[str, str]:
    """The fields of the panel at the top: their names -> what they say. Several people are separated by commas"""
    return {name: unescape(re.sub(r"<[^>]+>", "", value.replace("</span><span", "</span>, <span"))) for name, value in _FIELD_RE.findall(html)}


def questions_in(html: str) -> dict[tuple[Any, ...], str]:
    """The buttons for a step, or for the whole story or event: what each does -> what it asks before"""
    return {tuple(json.loads(unescape(what))): unescape(question) for what, question in _BUTTON_RE.findall(html)}


def sent(number: int, what: tuple[Any, ...], text: str = "", is_removed: bool = False, name: str = "") -> str:
    """What the browser sends when the player saves a text, removes or adds somebody, or says yes to the question of a button"""
    return json.dumps({"number": number, "what": what, "text": text, "is_removed": is_removed, "name": name})
