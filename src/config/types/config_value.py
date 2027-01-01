from abc import ABC, abstractmethod
from enum import StrEnum
from typing import Any, Callable, Generic, TypeVar
from src.config.types.config_value_visitor import ConfigValueVisitor
from src.config.config_value_constraint import ConfigValueConstraint, ConfigValueConstraintResult

class ConfigValueTag(StrEnum):
    advanced = "advanced"
    share_row = "share_row"
    tick_boxes = "tick_boxes" # A multi-selection shown as tick boxes instead of a dropdown
    radio_buttons = "radio_buttons" # A selection shown as radio buttons instead of a dropdown, so every choice shows at once
    slider = "slider" # A number shown as a slider from its lowest to its highest value, instead of a number box

T = TypeVar('T')
class ConfigValue(ABC, Generic[T]):
    def __init__(self, identifier: str, name: str, description: str, default_value: T, constraints: list[ConfigValueConstraint[T]], is_hidden: bool, tags: list[ConfigValueTag] = [], row_group: str | None = None) -> None:
        super().__init__()
        self.__identifier = identifier
        self.__name = name
        self.__description = description
        self.__value: T = default_value
        self.__default_value:T = default_value
        self.__constraints: list[ConfigValueConstraint[T]] = constraints
        self.__is_hidden: bool = is_hidden
        self.__tags: list[ConfigValueTag] = tags
        self.__row_group: str | None = row_group
        self._on_value_change_callback: Callable[..., Any] | None = None
        # When this setting shows (same section): "identifier" while that switch is on, "identifier=Value" while that selection is Value,
        # or a tuple of these, which must all hold
        self.shown_when: str | tuple[str, ...] | None = None
        self.shown_in: str | None = None # The name of a folded part of its page this setting shows in (before the advanced tag). Only the page changes: config.ini keeps it in its section
        # Saved in config.ini only once the player changes it: until then it follows the built-in value, so a newer one reaches them
        self.follows_built_in: bool = False
        # The player's own text from config.ini that this setting refused (e.g. a variable the prompt doesn't take any more). The built-in
        # value is used meanwhile, and config.ini keeps this text until the player changes the setting, so their work is never lost
        self.refused_text: str | None = None

    def follow_built_in(self) -> "ConfigValue[T]":
        """Saves this setting in config.ini only once the player changes it, so every newer built-in value reaches whoever never did"""
        self.follows_built_in = True
        return self

    def in_folded_part(self, name: str) -> "ConfigValue[T]":
        """Shows this setting in a folded part of its page with this name, e.g. XTTS"""
        self.shown_in = name
        return self

    def in_row(self, name: str) -> "ConfigValue[T]":
        """Draws this setting side by side with the others given the same row name, e.g. three switches in one row"""
        self.__row_group = name
        return self

    @property
    def identifier(self) -> str:
        return self.__identifier
    
    @property
    def name(self) -> str:
        return self.__name
    
    @property
    def description(self) -> str:
        return self.__description
    
    @property
    def value(self) -> T:
        return self.__value
    
    @value.setter
    def value(self, value:T):
        self.__value = value
        self.refused_text = None # The player changed it: their new value replaces the text that was refused
        if self._on_value_change_callback:
            self._on_value_change_callback()
    
    @property
    def default_value(self) -> T:
        return self.__default_value
    
    @property
    def constraints(self) -> list[ConfigValueConstraint[T]]:
        return self.__constraints
    
    @property
    def is_hidden(self) -> bool:
        return self.__is_hidden
    
    @property
    def tags(self) -> list[ConfigValueTag]:
        return self.__tags
    
    @property
    def row_group(self) -> str | None:
        return self.__row_group
    
    def set_on_value_change_callback(self, on_value_change_callback: Callable[..., Any] | None):
        self._on_value_change_callback = on_value_change_callback
    
    def does_value_cause_error(self, value_to_check: T) -> ConfigValueConstraintResult:
        for constraint in self.__constraints:
            result = constraint.apply_constraint(value_to_check)
            if not result.is_success:
                return result
        return ConfigValueConstraintResult()

    @abstractmethod
    def parse(self, config_value: str) -> ConfigValueConstraintResult:
        pass

    @abstractmethod
    def accept_visitor(self, visitor: ConfigValueVisitor):
        pass


def shown_when_conditions(shown_when: str | tuple[str, ...] | None) -> tuple[str, ...]:
    """A setting's shown_when as a tuple of conditions: () when it always shows"""
    if not shown_when:
        return ()
    return (shown_when,) if isinstance(shown_when, str) else tuple(shown_when)


def condition_holds(condition: str, value: Any) -> bool:
    """ "identifier" holds while that switch is on, "identifier=Value" while that list has Value picked"""
    _, has_value, wanted = condition.partition("=")
    if has_value:
        return str(value) == wanted
    return bool(value)
