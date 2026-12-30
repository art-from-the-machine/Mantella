import json
import os
import re
import sys
from pathlib import Path
from typing import Optional

from src.config.config_value_constraint import ConfigValueConstraintResult
from src.config.definitions.prompt_definitions import BuiltInSections, IBuiltInSections, ICustomConditions, ISharedSections, PromptDefinitions
from src.config.prompt_texts import IPromptTexts
from src.config.definitions.prompt_request_examples import get_request_examples_markdown
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

log = get_topic_logger(LogTopic.SETTINGS_PAGE)

_VARIABLE_RE = re.compile(r"\{(?P<variable>[^{}]+)\}")
_SECTION_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# The words a tag is made of: a custom condition with one of these names couldn't be read in {if ...}
_CONDITION_WORDS = {"not", "and", "or", "model", "note"}


from src.prompt_conditions import RESERVED_SECTION_NAMES, near_miss_problem, strip_condition_tags
from src.prompt_errors import AnswerFieldError, PromptConditionError, PromptSectionError # Re-exported: imported from here throughout


class PromptProfileManager(ISharedSections, ICustomConditions):
    """Named prompt overlays stored in JSON, the shared sections that both they and the Prompts tab can use, and the player's custom
    conditions ({if narration}), each ticked or not.
    Each prompt type's list starts with two entries of Mantella's: the deprecated Prompts tab's text (active when nothing else is)
    and Mantella's built-in text. Both need the prompt texts (use_prompt_texts); without them they have no text"""

    CLASSIC_LABEL = "Prompt from the deprecated Prompts tab"
    DEFAULT_LABEL = "Default"
    FIXED_NAMES = (CLASSIC_LABEL, DEFAULT_LABEL)
    RESERVED_NAMES = {CLASSIC_LABEL, DEFAULT_LABEL, "None"}
    CURRENT_SETTINGS_LABEL = "With your current settings" # The preview's first situation: what Director Mode and the TTS Service make true now

    def __init__(self, storage_path: Optional[str] = None, texts: IPromptTexts | None = None, built_in_sections: IBuiltInSections | None = None):
        self._texts = texts
        self._built_in_sections: IBuiltInSections = built_in_sections or BuiltInSections() # Mantella's own, such as reply_format
        if storage_path is None:
            if getattr(sys, 'frozen', False):
                exe_dir = os.path.dirname(sys.executable)
                data_dir = Path(exe_dir) / "data"
            else:
                data_dir = Path("data")
            data_dir.mkdir(parents=True, exist_ok=True)
            self.storage_path = data_dir / "prompt_profiles.json"
        else:
            self.storage_path = Path(storage_path)

        self._profiles: dict[str, dict[str, str]] = {}
        self._active: dict[str, Optional[str]] = {}
        self._sections: dict[str, str] = {} # The player's: their own sections, and Mantella's they edited
        self._conditions: dict[str, bool] = {} # The player's custom conditions, and whether each is ticked
        self._load()

    @staticmethod
    def prompt_types() -> list[tuple[str, str, list[str] | None]]:
        return PromptDefinitions.get_prompt_profile_types()

    @staticmethod
    def display_names() -> list[str]:
        return [display_name for _identifier, display_name, _allowed in PromptProfileManager.prompt_types()]

    @staticmethod
    def identifier_for_display(display_name: str) -> Optional[str]:
        for identifier, name, _allowed in PromptProfileManager.prompt_types():
            if name == display_name:
                return identifier
        return None

    @staticmethod
    def is_known_type(prompt_type: str) -> bool:
        return any(identifier == prompt_type for identifier, _name, _allowed in PromptProfileManager.prompt_types())

    @staticmethod
    def builtin_variables() -> set[str]:
        names: set[str] = set()
        for _identifier, _display_name, allowed in PromptProfileManager.prompt_types():
            if allowed:
                names.update(allowed)
        return names

    @staticmethod
    def supported_variables_markdown(prompt_type: str) -> str:
        allowed = PromptDefinitions.get_allowed_variables_for_prompt_type(prompt_type)
        if allowed is None:
            return "**Supported variables:** not validated for this type (any `{variable}` is accepted)."
        if not allowed:
            return "**Supported variables:** none. This type does not accept `{variables}`."
        names = ", ".join(f"`{{{name}}}`" for name in allowed)
        note = PromptDefinitions.get_variables_note(prompt_type)
        if note:
            return f"**Supported variables:** {names}\n\n{note}"
        return f"**Supported variables:** {names}"

    @staticmethod
    def about_markdown(prompt_type: str) -> str:
        """What the prompt does, when it is used and what it needs, then where it goes in a Game Master request, if it is part of one"""
        parts = [PromptDefinitions.get_usage_note(prompt_type),
                 get_request_examples_markdown(prompt_type, {identifier: name for identifier, name, _allowed in PromptProfileManager.prompt_types()})]
        return "\n\n".join(part for part in parts if part)

    def conditions_markdown(self, prompt_type: str) -> str:
        """The conditions this prompt type takes, by name, as the variables are listed: Mantella's that can be true in it, the model
        conditions and the player's custom ones. What each means is under About this prompt"""
        if prompt_type in PromptDefinitions.PROMPTS_WITHOUT_BLOCKS:
            return "**Supported conditions:** none. This text goes to speech-to-text, so `{if ...}` blocks don't work here."
        never_true = PromptDefinitions.NEVER_TRUE.get(prompt_type, frozenset())
        names = [f"`{name}`" for name in PromptDefinitions.get_conditions(prompt_type) or () if name not in never_true]
        names += ["`model has ...`", "`model is ...`"]
        text = f"**Supported conditions:** {', '.join(names)}"
        custom = sorted(set(self.custom_condition_names()) - PromptDefinitions.built_in_condition_names())
        if not custom:
            return text + "\n\n**Your conditions:** none yet. Add one under **Custom conditions**, below the shared sections."
        return text + f"\n\n**Your conditions:** {', '.join(f'`{name}`' for name in custom)}"

    def variables_markdown(self, prompt_type: str) -> str:
        base = PromptProfileManager.supported_variables_markdown(prompt_type)
        section_names = self.get_section_names()
        if not section_names:
            sections = "**Shared sections:** none yet. Add one below the prompt editor, then insert it as `{section_name}`."
        else:
            sections = "**Shared sections:** " + ", ".join(f"`{{{name}}}`" for name in section_names)
        return f"{base}\n\n{sections}\n\n{self.conditions_markdown(prompt_type)}"

    @staticmethod
    def preview_situation_labels(prompt_type: str) -> list[str]:
        """The situations a merged prompt can be previewed as, in plain words, first the current settings where they change it.
        Empty for a prompt type without situation conditions"""
        labels = [label for label, _conditions in PromptDefinitions.PREVIEW_SITUATIONS.get(prompt_type, [])]
        if PromptDefinitions.previews_current_settings(prompt_type):
            labels.insert(0, PromptProfileManager.CURRENT_SETTINGS_LABEL)
        return labels

    @staticmethod
    def has_preview(prompt_type: str) -> bool:
        """Every prompt sent to an AI model can be previewed: as a model, and for a merged prompt in a situation"""
        return PromptProfileManager.is_known_type(prompt_type) and prompt_type not in PromptDefinitions.PROMPTS_WITHOUT_BLOCKS

    def preview_text(self, prompt_type: str, text: str, situation: str | None, model: str = "",
                     current: frozenset[str] = frozenset()) -> str:
        """The prompt as it reads in one situation, for one AI model: shared sections expanded and only the branches for them kept.
        Variables stay as {name}, since there is no conversation to fill them from. Shared by the profile editor and the Prompts tab

        Args:
            situation (str | None): one of preview_situation_labels. Ignored for a prompt without situations
            model (str): the model's name, as written in the model setting. Empty to show the model blocks as they are written
            current (frozenset[str]): the conditions the settings make true now, for the situation CURRENT_SETTINGS_LABEL
        """
        if not PromptProfileManager.has_preview(prompt_type):
            return ""
        situations = PromptDefinitions.PREVIEW_SITUATIONS.get(prompt_type, [])
        conditions: frozenset[str] | None = frozenset()
        if situations and situation == PromptProfileManager.CURRENT_SETTINGS_LABEL and PromptDefinitions.previews_current_settings(prompt_type):
            conditions = PromptDefinitions.current_settings_conditions(prompt_type, current)
        elif situations:
            conditions = dict(situations).get(situation or "")
            if conditions is None:
                return ""
        expanded = self.expand_sections(text or "")
        try:
            return PromptDefinitions.preview_prompt_conditions(prompt_type, expanded, conditions, (model or "").strip())
        except PromptConditionError as e:
            return f"No preview: {e.problem}"

    def use_prompt_texts(self, texts: IPromptTexts) -> None:
        """The deprecated Prompts tab's texts and the built-in ones, for the two entries at the top of each list"""
        self._texts = texts

    def reload(self) -> None:
        self._load()

    def _rename_reserved_profiles(self) -> dict[str, dict[str, str]]:
        """A profile of the player's with the name of one of Mantella's entries (e.g. "Default", saved before that entry existed)
        gets " (yours)" added. Returns, by prompt type, the new name of each renamed profile"""
        renamed: dict[str, dict[str, str]] = {}
        for prompt_type, named_prompts in self._profiles.items():
            for name in [name for name in named_prompts if name in self.RESERVED_NAMES]:
                new_name = f"{name} (yours)"
                number = 2
                while new_name in named_prompts:
                    new_name = f"{name} (yours {number})"
                    number += 1
                named_prompts[new_name] = named_prompts.pop(name)
                renamed.setdefault(prompt_type, {})[name] = new_name
                log.info("Renamed prompt profile '%s' to '%s' for %s: '%s' is now Mantella's own entry", name, new_name, prompt_type, name)
        return renamed

    def _load(self) -> None:
        self._profiles = {identifier: {} for identifier, _name, _allowed in self.prompt_types()}
        self._active = {identifier: None for identifier, _name, _allowed in self.prompt_types()}
        self._sections = {}
        self._conditions = {}
        try:
            if not self.storage_path.exists():
                log.debug("No prompt profiles found at %s, starting empty", self.storage_path)
                return
            with open(self.storage_path, 'r', encoding='utf-8') as handle:
                data = json.load(handle)
            profiles_data = data.get("profiles", {})
            if isinstance(profiles_data, dict):
                for prompt_type, named_prompts in profiles_data.items():
                    if prompt_type not in self._profiles or not isinstance(named_prompts, dict):
                        continue
                    self._profiles[prompt_type] = {
                        str(name): str(text)
                        for name, text in named_prompts.items()
                        if str(name).strip()
                    }
            renamed = self._rename_reserved_profiles()
            active_data = data.get("active", {})
            if isinstance(active_data, dict):
                for prompt_type, name in active_data.items():
                    if prompt_type not in self._active:
                        continue
                    name = renamed.get(prompt_type, {}).get(str(name), str(name)) if name else None
                    if name and (name == self.DEFAULT_LABEL or name in self._profiles.get(prompt_type, {})):
                        self._active[prompt_type] = name
                    else:
                        self._active[prompt_type] = None
            sections_data = data.get("sections", {})
            if isinstance(sections_data, dict):
                self._sections = {
                    str(name): str(text)
                    for name, text in sections_data.items()
                    if str(name).strip()
                }
            conditions_data = data.get("conditions", {})
            if isinstance(conditions_data, dict):
                self._conditions = {str(name).strip().lower(): bool(on) for name, on in conditions_data.items() if str(name).strip()}
            if renamed:
                self._save()
            log.debug("Loaded prompt profiles from %s", self.storage_path)
        except Exception as e:
            log.error("Error loading prompt profiles from %s: %s", self.storage_path, e)
            self._profiles = {identifier: {} for identifier, _name, _allowed in self.prompt_types()}
            self._active = {identifier: None for identifier, _name, _allowed in self.prompt_types()}
            self._sections = {}
            self._conditions = {}

    def _save(self) -> bool:
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "metadata": {"version": "1.0"},
                "profiles": self._profiles,
                "active": self._active,
                "sections": self._sections,
                "conditions": self._conditions,
            }
            with open(self.storage_path, 'w', encoding='utf-8') as handle:
                json.dump(data, handle, indent=2, ensure_ascii=False)
            return True
        except Exception as e:
            log.error("Error saving prompt profiles: %s", e)
            return False

    def validate_text(self, prompt_type: str, text: str) -> ConfigValueConstraintResult:
        allowed = PromptDefinitions.get_allowed_variables_for_prompt_type(prompt_type)
        if allowed is None:
            return ConfigValueConstraintResult()
        expanded = self.expand_sections(text or "")
        return PromptDefinitions.PromptChecker(allowed, prompt_type).apply_constraint(expanded)

    def validate_name(self, name: str) -> ConfigValueConstraintResult:
        stripped = (name or "").strip()
        if not stripped:
            return ConfigValueConstraintResult("Enter a profile name.")
        if stripped in self.RESERVED_NAMES:
            return ConfigValueConstraintResult(f"'{stripped}' is reserved. Choose another name.")
        return ConfigValueConstraintResult()

    def get_profile_names(self, prompt_type: str) -> list[str]:
        """The player's own profiles"""
        return sorted(self._profiles.get(prompt_type, {}).keys(), key=str.lower)

    def get_entry_names(self, prompt_type: str) -> list[str]:
        """What the lists show: Mantella's two entries, then the player's own profiles"""
        return list(self.FIXED_NAMES) + self.get_profile_names(prompt_type)

    def get_profile_text(self, prompt_type: str, name: str) -> Optional[str]:
        if not name:
            return None
        if name in self.FIXED_NAMES:
            if self._texts is None or not self.is_known_type(prompt_type):
                return None
            return self._texts.saved_text(prompt_type) if name == self.CLASSIC_LABEL else self._texts.built_in_text(prompt_type)
        return self._profiles.get(prompt_type, {}).get(name)

    def get_active_name(self, prompt_type: str) -> Optional[str]:
        """The active profile, or Default. None when the deprecated Prompts tab's text is active"""
        name = self._active.get(prompt_type)
        if name and (name == self.DEFAULT_LABEL or name in self._profiles.get(prompt_type, {})):
            return name
        return None

    def get_default_edit_name(self, prompt_type: str) -> str:
        """The entry to show in the editor: the active one"""
        return self.get_active_name(prompt_type) or self.CLASSIC_LABEL

    def get_active_text(self, prompt_type: str) -> Optional[str]:
        name = self.get_active_name(prompt_type)
        if not name:
            return None
        return self.get_profile_text(prompt_type, name)

    def save_profile(self, prompt_type: str, name: str, text: str, overwrite: bool = True) -> tuple[bool, str]:
        if not self.is_known_type(prompt_type):
            return False, "Unknown prompt type."
        name_result = self.validate_name(name)
        if not name_result.is_success:
            return False, name_result.error_message
        text_result = self.validate_text(prompt_type, text)
        if not text_result.is_success:
            return False, text_result.error_message
        stripped_name = name.strip()
        existed = stripped_name in self._profiles[prompt_type]
        if existed and not overwrite:
            return False, f"A profile named '{stripped_name}' already exists for this prompt type."
        self._profiles[prompt_type][stripped_name] = text or ""
        if not self._save():
            return False, "Could not save prompt profiles. Check the log."
        action = "Updated" if existed else "Created"
        log.info("%s prompt profile '%s' for %s", action, stripped_name, prompt_type)
        return True, f"{action} '{stripped_name}'."

    def save_from_editor(self, prompt_type: str, selected: Optional[str], name: str, text: str) -> tuple[bool, str, bool]:
        """Save the editor: update the selected profile, or create one if the name is new.

        Does not activate the saved profile. If the name matches a different existing
        profile, the save is rejected.

        Returns (success, message, created_new).
        """
        if selected in self.FIXED_NAMES and (name or "").strip() == selected:
            ok, msg = self._save_fixed_entry(prompt_type, selected, text)
            return ok, msg, False
        name_result = self.validate_name(name)
        if not name_result.is_success:
            return False, name_result.error_message, False
        text_result = self.validate_text(prompt_type, text)
        if not text_result.is_success:
            return False, text_result.error_message, False

        stripped_name = name.strip()
        selected_name = (selected or "").strip() or None
        if selected_name and stripped_name == selected_name:
            ok, msg = self.save_profile(prompt_type, stripped_name, text, overwrite=True)
            return ok, msg, False
        if stripped_name in self._profiles.get(prompt_type, {}):
            return False, f"A profile named '{stripped_name}' already exists for this prompt type.", False
        ok, msg = self.save_profile(prompt_type, stripped_name, text, overwrite=False)
        return ok, msg, ok

    def _save_fixed_entry(self, prompt_type: str, name: str, text: str) -> tuple[bool, str]:
        """The deprecated Prompts tab's text is saved there. Default is Mantella's and stays as it is"""
        if name == self.DEFAULT_LABEL:
            return False, f"'{name}' is Mantella's own prompt and can't be changed. To make your own version, type a new name and click Save."
        if self._texts is None or not self.is_known_type(prompt_type):
            return False, "The deprecated Prompts tab is not available."
        text_result = self.validate_text(prompt_type, text)
        if not text_result.is_success:
            return False, text_result.error_message
        result = self._texts.save_text(prompt_type, text or "")
        if not result.is_success:
            return False, result.error_message
        log.info("Saved the deprecated Prompts tab's text for %s", prompt_type)
        return True, f"Updated '{name}'."

    def rename_profile(self, prompt_type: str, old_name: str, new_name: str) -> tuple[bool, str]:
        if not self.is_known_type(prompt_type):
            return False, "Unknown prompt type."
        if old_name in self.FIXED_NAMES:
            return False, f"'{old_name}' can't be renamed. To make your own version, type a new name and click Save."
        if not old_name or old_name not in self._profiles.get(prompt_type, {}):
            return False, "Select a profile to rename."
        name_result = self.validate_name(new_name)
        if not name_result.is_success:
            return False, name_result.error_message
        stripped_new = new_name.strip()
        if stripped_new == old_name:
            return True, f"Profile is already named '{old_name}'."
        if stripped_new in self._profiles[prompt_type]:
            return False, f"A profile named '{stripped_new}' already exists for this prompt type."
        self._profiles[prompt_type][stripped_new] = self._profiles[prompt_type].pop(old_name)
        if self._active.get(prompt_type) == old_name:
            self._active[prompt_type] = stripped_new
        if not self._save():
            return False, "Could not save prompt profiles. Check the log."
        log.info("Renamed prompt profile '%s' -> '%s' for %s", old_name, stripped_new, prompt_type)
        return True, f"Renamed '{old_name}' to '{stripped_new}'."

    def delete_profile(self, prompt_type: str, name: str) -> tuple[bool, str]:
        if not self.is_known_type(prompt_type):
            return False, "Unknown prompt type."
        if name in self.FIXED_NAMES:
            return False, f"'{name}' can't be deleted."
        if not name or name not in self._profiles.get(prompt_type, {}):
            return False, "Select a profile to delete."
        del self._profiles[prompt_type][name]
        was_active = self._active.get(prompt_type) == name
        if was_active:
            self._active[prompt_type] = None
        if not self._save():
            return False, "Could not save prompt profiles. Check the log."
        log.info("Deleted prompt profile '%s' for %s", name, prompt_type)
        if was_active:
            return True, f"Deleted '{name}'. '{self.CLASSIC_LABEL}' is active again."
        return True, f"Deleted '{name}'."

    def set_active(self, prompt_type: str, name: Optional[str]) -> tuple[bool, str, bool]:
        """Activate a profile, Default, or the deprecated Prompts tab's text (CLASSIC_LABEL or None).

        Returns (success, message, changed).
        """
        if not self.is_known_type(prompt_type):
            return False, "Unknown prompt type.", False
        if name == self.CLASSIC_LABEL:
            name = None
        if name and name != self.DEFAULT_LABEL:
            if name not in self._profiles.get(prompt_type, {}):
                return False, f"Profile '{name}' does not exist for this prompt type.", False
            text_result = self.validate_text(prompt_type, self._profiles[prompt_type][name])
            if not text_result.is_success:
                return False, text_result.error_message, False
        current = self.get_active_name(prompt_type)
        if current == name:
            return True, f"'{name or self.CLASSIC_LABEL}' is already active.", False
        self._active[prompt_type] = name
        if not self._save():
            return False, "Could not save prompt profiles. Check the log.", False
        if name:
            log.info("Activated prompt profile '%s' for %s", name, prompt_type)
            return True, f"Activated '{name}'.", True
        log.info("Activated the deprecated Prompts tab's text for %s", prompt_type)
        return True, f"Activated '{self.CLASSIC_LABEL}'.", True

    def get_section_names(self) -> list[str]:
        """The player's sections and Mantella's own"""
        return sorted(set(self._sections) | set(self._built_in_sections.names()), key=str.lower)

    def get_section_text(self, name: str) -> Optional[str]:
        """The player's text, or for one of Mantella's sections they never edited, Mantella's"""
        if not name:
            return None
        if name in self._sections:
            return self._sections[name]
        return self._built_in_sections.text(name)

    def prompts_without_voice_tags(self) -> list[str]:
        """The conversation prompts in use (the active profile, Default or the deprecated Prompts tab's text) that never tell the AI about
        voice tags, by name: with Audio tags or Directions on, NPCs using them get no tags. Empty without the prompt texts"""
        if self._texts is None:
            return []
        names: list[str] = []
        for prompt_type, name, _allowed in self.prompt_types():
            if prompt_type not in PromptDefinitions.REPLY_FORMAT_PROMPTS:
                continue
            text = self.get_active_text(prompt_type)
            if text is None:
                text = self._texts.saved_text(prompt_type)
            if not PromptDefinitions.has_voice_tag_part(self.expand_sections(text or "")):
                names.append(name)
        return names

    def is_built_in_section(self, name: Optional[str]) -> bool:
        """One of Mantella's own sections, such as reply_format: it can be edited and put back to Mantella's text, not renamed or deleted"""
        return bool(name) and self._built_in_sections.text(name or "") is not None

    def validate_section_name(self, name: str) -> ConfigValueConstraintResult:
        stripped = (name or "").strip()
        if not stripped:
            return ConfigValueConstraintResult("Enter a shared section name.")
        if not _SECTION_NAME_RE.fullmatch(stripped):
            return ConfigValueConstraintResult(
                "Use a name like roleplay_section: letters, digits, and underscores only."
            )
        if stripped in self.builtin_variables():
            return ConfigValueConstraintResult(f"'{stripped}' is a built-in prompt variable. Choose another name.")
        if stripped.lower() in RESERVED_SECTION_NAMES:
            return ConfigValueConstraintResult(f"'{stripped}' is used by conditional blocks ({{else}}, {{end if}}). Choose another name.")
        if stripped.lower() in self._conditions:
            return ConfigValueConstraintResult(f"'{stripped}' is one of your custom conditions. Choose another name.")
        return ConfigValueConstraintResult()

    def validate_section_text(self, text: str) -> ConfigValueConstraintResult:
        builtins = self.builtin_variables()
        typo = near_miss_problem(text or "") # A tag that is almost right is named as a tag, not as an unknown variable
        if typo:
            return ConfigValueConstraintResult(typo)
        # A section may hold conditional blocks: they are checked with the whole prompt, once the section is expanded into it
        for match in _VARIABLE_RE.finditer(strip_condition_tags(text or "")):
            variable = match.group("variable")
            if variable in builtins:
                continue
            return ConfigValueConstraintResult(
                f"Shared sections can only contain built-in prompt variables. Found '{{{variable}}}'."
            )
        return ConfigValueConstraintResult()

    def expand_sections(self, text: str) -> str:
        """Replace known shared-section tokens once. Section bodies are not expanded again."""

        def replace(match: re.Match[str]) -> str:
            text = self.get_section_text(match.group("variable"))
            return match.group(0) if text is None else text

        return _VARIABLE_RE.sub(replace, text or "")

    def first_broken_variable(self, prompt_type: str, text: str) -> Optional[str]:
        allowed = PromptDefinitions.get_allowed_variables_for_prompt_type(prompt_type)
        if allowed is None:
            return None
        expanded = strip_condition_tags(self.expand_sections(text or "")) # Every branch's variables are checked
        allowed_set = set(allowed)
        variable_re = PromptDefinitions.ANSWER_FORMAT_VARIABLE_RE if prompt_type in PromptDefinitions.ANSWER_FORMAT_FIELDS else _VARIABLE_RE
        for match in variable_re.finditer(expanded):
            variable = match.group("variable")
            if variable not in allowed_set:
                return variable
        return None

    def resolve_prompt(self, prompt_type: str, text: str) -> str:
        """Expand shared sections, in an active profile's text and in the Prompts tab's. Prompt types without profiles (Fallout 4)
        keep their text.

        Then, for a prompt without situation conditions, its model blocks ({if model has ...}) are kept for when the request is made.
        A merged prompt gets them from apply_prompt_conditions, once its situation is known

        Raises:
            PromptSectionError: the text has a shared section that no longer exists, or a variable this prompt type doesn't allow, or an
                answer format has lost a field
        """
        if self.is_known_type(prompt_type):
            expanded = self.expand_sections(text or "")
            problem = PromptDefinitions.find_condition_problem(prompt_type, expanded)
            if problem:
                raise PromptConditionError(problem)
            broken = self.first_broken_variable(prompt_type, text or "")
            if broken:
                raise PromptSectionError(broken)
            missing = PromptDefinitions.find_missing_field(prompt_type, expanded)
            if missing:
                raise AnswerFieldError(missing)
        else:
            expanded = text or ""
        if PromptDefinitions.get_conditions(prompt_type) is None:
            expanded = PromptDefinitions.apply_prompt_conditions(prompt_type, expanded, None)
        return expanded

    def save_section(self, name: str, text: str) -> tuple[bool, str, bool]:
        """Create or update a shared section. Does not rewrite prompts that reference it.

        Returns (success, message, created_new).
        """
        name_result = self.validate_section_name(name)
        if not name_result.is_success:
            return False, name_result.error_message, False
        text_result = self.validate_section_text(text or "")
        if not text_result.is_success:
            return False, text_result.error_message, False
        stripped_name = name.strip()
        if self.is_built_in_section(stripped_name):
            return self._save_built_in_section(stripped_name, text or "")
        existed = stripped_name in self._sections
        self._sections[stripped_name] = text or ""
        if not self._save():
            return False, "Could not save prompt profiles. Check the log.", False
        action = "Updated" if existed else "Created"
        log.info("%s shared prompt section '%s'", action, stripped_name)
        return True, f"{action} shared section '{stripped_name}'.", not existed

    def _save_built_in_section(self, name: str, text: str) -> tuple[bool, str, bool]:
        """One of Mantella's sections is only kept while its text is the player's own: Mantella's text isn't saved, so its updates arrive"""
        if text == self._built_in_sections.text(name):
            return self.reset_section(name) + (False,)
        self._sections[name] = text
        if not self._save():
            return False, "Could not save prompt profiles. Check the log.", False
        log.info("Saved the player's own text for Mantella's shared section '%s'", name)
        return True, f"Saved your own '{name}'. Mantella's updates to it no longer reach you until you click Default.", False

    def reset_section(self, name: str) -> tuple[bool, str]:
        """Puts one of Mantella's sections back to Mantella's text, which then follows every update"""
        if not self.is_built_in_section(name):
            return False, "Only Mantella's own shared sections, such as reply_format, have a default."
        if name in self._sections:
            del self._sections[name]
            if not self._save():
                return False, "Could not save prompt profiles. Check the log."
            log.info("Put Mantella's shared section '%s' back to Mantella's text", name)
        return True, f"'{name}' uses Mantella's text, and gets every update of it."

    def save_section_from_editor(self, selected: Optional[str], name: str, text: str) -> tuple[bool, str, bool]:
        """Update the selected section, or create one when the name is new.

        Returns (success, message, created_new).
        """
        name_result = self.validate_section_name(name)
        if not name_result.is_success:
            return False, name_result.error_message, False
        text_result = self.validate_section_text(text or "")
        if not text_result.is_success:
            return False, text_result.error_message, False
        stripped_name = name.strip()
        selected_name = (selected or "").strip() or None
        if selected_name and stripped_name == selected_name:
            ok, msg, _created = self.save_section(stripped_name, text)
            return ok, msg, False
        if stripped_name in self.get_section_names():
            return False, f"A shared section named '{stripped_name}' already exists.", False
        ok, msg, created = self.save_section(stripped_name, text)
        return ok, msg, created

    def rename_section(self, old_name: str, new_name: str) -> tuple[bool, str]:
        if self.is_built_in_section(old_name):
            return False, f"'{old_name}' comes with Mantella and can't be renamed. To make your own copy, type a new name and click Save."
        if not old_name or old_name not in self._sections:
            return False, "Select a shared section to rename."
        name_result = self.validate_section_name(new_name)
        if not name_result.is_success:
            return False, name_result.error_message
        stripped_new = new_name.strip()
        if stripped_new == old_name:
            return True, f"Shared section is already named '{old_name}'."
        if stripped_new in self.get_section_names():
            return False, f"A shared section named '{stripped_new}' already exists."
        self._sections[stripped_new] = self._sections.pop(old_name)
        if not self._save():
            return False, "Could not save prompt profiles. Check the log."
        log.info("Renamed shared prompt section '%s' -> '%s'", old_name, stripped_new)
        return True, f"Renamed '{old_name}' to '{stripped_new}'. Prompts that still use '{{{old_name}}}' are now invalid."

    def delete_section(self, name: str) -> tuple[bool, str]:
        if self.is_built_in_section(name):
            return False, f"'{name}' comes with Mantella and can't be deleted. Default puts back Mantella's text."
        if not name or name not in self._sections:
            return False, "Select a shared section to delete."
        del self._sections[name]
        if not self._save():
            return False, "Could not save prompt profiles. Check the log."
        log.info("Deleted shared prompt section '%s'", name)
        return True, f"Deleted '{name}'. Prompts that still use '{{{name}}}' are now invalid."


    def custom_condition_names(self) -> list[str]:
        return sorted(self._conditions)

    def custom_conditions_on(self) -> set[str]:
        return {name for name, on in self._conditions.items() if on}

    def validate_condition_name(self, name: str) -> ConfigValueConstraintResult:
        """A custom condition's name: one word that no variable, shared section, tag or condition of Mantella's uses. Upper and lower
        case don't matter (it is saved in lower case, as conditions are read)"""
        stripped = (name or "").strip()
        lowered = stripped.lower()
        if not stripped:
            return ConfigValueConstraintResult("Enter a condition name.")
        if not _SECTION_NAME_RE.fullmatch(stripped):
            return ConfigValueConstraintResult("Use a name like narration: letters, digits, and underscores only.")
        if lowered in PromptDefinitions.built_in_condition_names():
            return ConfigValueConstraintResult(f"'{lowered}' is one of Mantella's own conditions. Choose another name.")
        if lowered in RESERVED_SECTION_NAMES or lowered in _CONDITION_WORDS:
            return ConfigValueConstraintResult(f"'{lowered}' is a word conditional blocks use, like {{if not shout}}. Choose another name.")
        if lowered in {variable.lower() for variable in self.builtin_variables()}:
            return ConfigValueConstraintResult(f"'{lowered}' is a built-in prompt variable. Choose another name.")
        if lowered in {section.lower() for section in self.get_section_names()}:
            return ConfigValueConstraintResult(f"'{lowered}' is a shared section. Choose another name.")
        return ConfigValueConstraintResult()

    def add_condition(self, name: str) -> tuple[bool, str]:
        """A new custom condition, not ticked"""
        result = self.validate_condition_name(name)
        if not result.is_success:
            return False, result.error_message
        lowered = name.strip().lower()
        if lowered in self._conditions:
            return False, f"'{lowered}' already exists."
        self._conditions[lowered] = False
        if not self._save():
            del self._conditions[lowered]
            return False, "Could not save prompt profiles. Check the log."
        log.info("Created custom condition '%s'", lowered)
        return True, f"Added '{lowered}'. Tick it to send the text between {{if {lowered}}} and {{end if}}."

    def delete_condition(self, name: str) -> tuple[bool, str]:
        if not name or name not in self._conditions:
            return False, "Pick a condition to delete."
        previous = dict(self._conditions)
        del self._conditions[name]
        if not self._save():
            self._conditions = previous # Kept as the file still has it
            return False, "Could not save prompt profiles. Check the log."
        log.info("Deleted custom condition '%s'", name)
        return True, f"Deleted '{name}'. Prompts that still use {{if {name}}} can't be sent until you change them."

    def set_conditions_on(self, names: list[str]) -> tuple[bool, bool]:
        """Ticks these custom conditions and unticks the others. Returns (success, whether anything changed)"""
        ticked = {name for name in names or []}
        updated = {name: name in ticked for name in self._conditions}
        if updated == self._conditions:
            return True, False
        previous = self._conditions
        self._conditions = updated
        if not self._save():
            self._conditions = previous
            return False, False
        log.info("Custom conditions ticked: %s", ", ".join(sorted(self.custom_conditions_on())) or "none")
        return True, True
