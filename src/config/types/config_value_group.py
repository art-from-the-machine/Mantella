from typing import Any, Callable
from src.config.config_value_constraint import ConfigValueConstraintResult
from src.config.types.config_value_visitor import ConfigValueVisitor
from src.config.types.config_value import ConfigValue, ConfigValueTag
from src.config.types.model_job import HeadedLines, ModelPart


class ConfigValueGroup(ConfigValue[list[ConfigValue]]):
    def __init__(self, identifier: str, name: str, description: str, on_value_change_callback: Callable[..., Any] | None = None, is_hidden: bool = False, tags: list[ConfigValueTag] = [], row_group: str | None = None,
                 page: str | None = None, foldable: bool = False):
        """
        Args:
            page (str | None): the UI page these settings are shown at the end of, instead of a tab of their own. None for a tab of their own
            foldable (bool): shows the settings in a section titled with the name that starts folded and opens on click
        """
        super().__init__(identifier, name, description, [],[], is_hidden, tags, row_group)
        self.set_on_value_change_callback(on_value_change_callback)
        self.page = page
        self.foldable = foldable
        self.folded_part_intros: dict[str, str] = {} # A folded part's name: the line shown at its top when opened
        self.model_parts: list[ModelPart] = [] # Foldable parts of the page drawn as lines, e.g. one for each job a model does
        self.headed_lines: dict[str, list[HeadedLines]] = {} # By the switch they show with ("": always): lines under headings, not folded

    def set_folded_part_intro(self, part: str, intro: str):
        """A line at the top of a folded part (see ConfigValue.in_folded_part), saying what it is for"""
        self.folded_part_intros[part] = intro

    def add_config_value(self, new_value: ConfigValue):
        self.value.append(new_value)
        new_value.set_on_value_change_callback(self._on_value_change_callback)

    def add_model_part(self, part: ModelPart):
        """Adds the part's settings to the group, and shows them in this part of the page"""
        self.model_parts.append(part)
        for setting in part.settings:
            self.add_config_value(setting)

    def add_headed_lines(self, *groups: HeadedLines, switch: ConfigValue | None = None):
        """Adds the settings of these lines to the group, and shows them under their headings: at the top of the section, or right under a
        switch the group already has, and then only while it is on"""
        self.headed_lines.setdefault(switch.identifier if switch is not None else "", []).extend(groups)
        for lines in groups:
            for setting in lines.settings:
                self.add_config_value(setting)

    def parse(self, config_value: str) -> ConfigValueConstraintResult:
        return ConfigValueConstraintResult()
    
    def accept_visitor(self, visitor: ConfigValueVisitor):
        visitor.visit_ConfigValueGroup(self)