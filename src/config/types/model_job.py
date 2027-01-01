"""What the Large Language Model page shows as one line: a job (Summary, Game Master...) with its LLM service, its model and what belongs to them.
The World page and the Conversation page's talk settings use the same lines, without a model"""
from dataclasses import dataclass
from src.config.types.config_value import ConfigValue


@dataclass(frozen=True)
class ModelJob:
    """One line of the page. Conditions are written as in ConfigValue.shown_when"""
    name: str
    service: ConfigValue
    model: ConfigValue
    details: tuple[ConfigValue, ...] = () # its parameters and token count, opened with the line's gear button
    switch: ConfigValue | None = None # drawn under the name, e.g. Use Summary Model for Private Thoughts
    shown_when: str | None = None # the service and the model only show while this holds. None: always
    note: str = "" # a small line under the name...
    note_when: str | None = None # ...while this holds. It can look at a setting on another line
    boxes: tuple[tuple[str, ConfigValue], ...] = () # (label, setting): small boxes under the service and the model. They always show

    @property
    def settings(self) -> list[ConfigValue]:
        switch = [self.switch] if self.switch is not None else []
        return [*switch, self.service, self.model, *self.details, *(setting for _, setting in self.boxes)]


@dataclass(frozen=True)
class SettingsLine:
    """One line of small boxes without a model: Max Sentences per Response, for Single NPC and Multi NPC"""
    name: str
    # (label, setting). With an empty label, a tick box shows its own name, and the first box of another kind is what the line's name and its ? are about
    boxes: tuple[tuple[str, ConfigValue], ...]
    switch: ConfigValue | None = None # drawn under the name. The boxes only show while it is on
    stacked: bool = False # one box below the other, instead of side by side

    @property
    def settings(self) -> list[ConfigValue]:
        switch = [self.switch] if self.switch is not None else []
        return [*switch, *(setting for _, setting in self.boxes)]


@dataclass(frozen=True)
class HeadedLines:
    """Lines under a small heading in a section, never folded: Who Answers First, on the Conversation page"""
    name: str
    lines: tuple[SettingsLine, ...]

    @property
    def settings(self) -> list[ConfigValue]:
        return [setting for line in self.lines for setting in line.settings]


@dataclass(frozen=True)
class ModelPart:
    """A part of the page that starts folded: a line for each job, then lines of other settings"""
    name: str
    jobs: tuple[ModelJob, ...] = ()
    lines: tuple[SettingsLine, ...] = ()
    below_settings: bool = False # under the page's settings that aren't in a part, before its other folds. False: at the top of the page

    @property
    def settings(self) -> list[ConfigValue]:
        return [setting for line in (*self.jobs, *self.lines) for setting in line.settings]
