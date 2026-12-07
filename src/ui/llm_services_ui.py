"""Your LLM services, on the Game page right under Your keys: the player saves an online LLM service, or an AI program on their PC, once,
with its name, address, its own key and their own model names. Saved services show by name in every LLM Service list (LLMServiceLists)"""
from __future__ import annotations

from typing import Any, Callable

import gradio as gr

from src.config.types.config_value_selection import ConfigValueSelection
from src.llm.llm_services import BUILT_IN_SERVICES, SERVICE_SETTINGS, LLMService, llm_services, normalized
from src.llm import service_users
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

log = get_topic_logger(LogTopic.SETTINGS_PAGE)

NEW_SERVICE = "New service"
SAVED_PLACEHOLDER = "A key is saved. Paste a new one to replace it."
EMPTY_PLACEHOLDER = "Paste your key here"
NO_KEY_PLACEHOLDER = "Paste your key here. Empty for a program on your PC"
INTRO = ("Use any online LLM service, such as DeepSeek or Groq, or an AI program on your PC, such as LM Studio or Ollama. "
         "Save it here once and it shows by name in every **LLM Service** list, next to OpenRouter.")
HOW_IT_WORKS = "\n".join([
    "- **Name:** what the service is called in every **LLM Service** list. It can't be changed later: to rename one, add it again and remove the old one.",
    "- **Address:** from the service's guide, where it says \"OpenAI-compatible\". It starts with `https://`, for example "
    "`https://api.deepseek.com/v1`. A program on your PC shows its own, for example `http://localhost:1234/v1` (LM Studio) or "
    "`http://localhost:11434/v1` (Ollama).",
    "- **Key:** made on the service's own site. Each service keeps its own, so you can use several at once. A program on your PC needs none.",
    "- **Add service** and **Save** ask the service which models it has. That costs nothing. The answer shows below.",
    "- **Your models:** model names the service doesn't list, or that you want at the top. A model name you type into a **Model** box is added here too.",
    "- **Each LLM Service list remembers your model for every service.** Switch away and back, and the model you had is picked again.",
    "- A service still used can't be removed: in an **LLM Service** list, an **LLM Pool** or a character's file (its `llm_service` column). "
    "**Remove service** says where. Pick another service there first.",
])


class LLMServiceLists:
    """Every LLM Service list on the page: the settings' (LLM page), the Bio Editor's and the model profiles'. They all offer Your LLM
    services after Mantella's own, and change together when one is added or removed"""

    def __init__(self) -> None:
        self.__lists: list[tuple[Any, tuple[str, ...], ConfigValueSelection | None]] = []
        self.__built_with = llm_services.names() # what the lists offered when the page was built

    def add(self, dropdown: Any, built_ins: tuple[str, ...] = BUILT_IN_SERVICES, selection: ConfigValueSelection | None = None) -> None:
        if dropdown is not None and all(dropdown is not d for d, _, _ in self.__lists):
            self.__lists.append((dropdown, built_ins, selection))

    @property
    def dropdowns(self) -> list[Any]:
        return [dropdown for dropdown, _, _ in self.__lists]

    @staticmethod
    def choices(built_ins: tuple[str, ...] = BUILT_IN_SERVICES) -> list[str]:
        return [*built_ins, *llm_services.names()]

    def updates(self, values: dict[int, str] | None = None) -> list[Any]:
        """The lists offer the services as they are now. *values*: a new value for some lists, by id(dropdown)"""
        values = values or {}
        result = []
        for dropdown, built_ins, selection in self.__lists:
            choices = self.choices(built_ins)
            if selection is not None:
                selection.set_options(choices)
            new_value = values.get(id(dropdown))
            result.append(gr.update(choices=choices, **({"value": new_value} if new_value is not None else {})))
        return result

    def no_updates(self) -> list[Any]:
        return [gr.update() for _ in self.__lists]

    def updates_if_changed_since_built(self) -> list[Any]:
        """When the page opens: each list shows what it was built with, so it only needs the services if they changed since"""
        return self.updates() if llm_services.names() != self.__built_with else self.no_updates()


class LLMServicesUI:
    """The Your LLM services part of the Game page. render() draws it; wire() connects it to every LLM Service list, once they all exist"""

    def __init__(self, config: Any, character_files: Callable[[], list[str]] | None = None) -> None:
        self.config = config
        # The files that can give a character an llm_service, read when Remove service is pressed
        self.__character_files: Callable[[], list[str]] = character_files or (lambda: service_users.character_files(config))

    # ---- what the boxes show ----

    @staticmethod
    def edit_choices() -> list[str]:
        return [NEW_SERVICE, *llm_services.names()]

    @staticmethod
    def key_placeholder(service: LLMService | None) -> str:
        if service is None:
            return NO_KEY_PLACEHOLDER
        return SAVED_PLACEHOLDER if service.has_key else EMPTY_PLACEHOLDER

    @staticmethod
    def model_choices(service: LLMService | None) -> list[str]:
        return list(service.models) if service else []

    def in_use(self, service: LLMService) -> list[str]:
        """Where the service is used: the LLM Service lists that have it picked, the LLM pools with an entry for it, and the characters
        whose llm_service it is"""
        found = []
        for identifier in SERVICE_SETTINGS:
            try:
                setting = self.config.definitions.get_config_value_definition(identifier)
            except Exception:
                continue
            if normalized(setting.value) == normalized(service.name):
                found.append("the Bio Editor" if identifier == "bio_llm_api" else setting.name)
        return found + service_users.where_used(self.config.definitions, service.name, self.__character_files)

    def shown(self, selected: str, status: str = "") -> list[Any]:
        """Every box of the form for *selected* (a saved service, or NEW_SERVICE), in the order of outputs()"""
        service = llm_services.find(selected) if selected != NEW_SERVICE else None
        is_new = service is None
        return [
            gr.update(choices=self.edit_choices(), value=service.name if service else NEW_SERVICE),
            gr.update(value="" if is_new else service.name, interactive=is_new),
            gr.update(value="" if is_new else service.address),
            gr.update(value="", placeholder=self.key_placeholder(service)),
            gr.update(value="Add service" if is_new else "Save"),
            gr.update(visible=not is_new),
            gr.update(visible=not is_new),
            gr.update(choices=self.model_choices(service), value=None),
            status,
        ]

    def outputs(self) -> list[Any]:
        return [self.edit_ui, self.name_ui, self.address_ui, self.key_ui, self.save_btn, self.remove_btn, self.models_column, self.models_ui,
                self.status_ui]

    # ---- drawing ----

    def render(self) -> None:
        names = llm_services.names()
        first = llm_services.find(names[0]) if names else None
        with gr.Accordion("Your LLM services", open=False, elem_classes="voice-clips-subsection"):
            gr.Markdown(INTRO)
            with gr.Accordion("How it works", open=False, elem_classes="help-fold"):
                gr.Markdown(HOW_IT_WORKS)
            self.edit_ui = gr.Dropdown(choices=self.edit_choices(), value=first.name if first else NEW_SERVICE, label="Service to edit",
                                       allow_custom_value=False)
            with gr.Row():
                self.name_ui = gr.Text(value=first.name if first else "", label="Name", placeholder="DeepSeek", max_lines=1,
                                       interactive=first is None)
                self.address_ui = gr.Text(value=first.address if first else "", label="Address", placeholder="https://api.deepseek.com/v1",
                                          max_lines=1)
            self.key_ui = gr.Text(value="", type="password", label="Key", max_lines=1, placeholder=self.key_placeholder(first))
            with gr.Row():
                self.save_btn = gr.Button("Save" if first else "Add service", variant="primary", size="sm")
                self.remove_btn = gr.Button("Remove service", size="sm", visible=first is not None)
            self.status_ui = gr.Markdown("")
            with gr.Column(visible=first is not None) as self.models_column:
                with gr.Row(equal_height=True):
                    self.models_ui = gr.Dropdown(choices=self.model_choices(first), value=None, label="Your models", allow_custom_value=True,
                                                 scale=999, info="Type a model name as the service's guide writes it, then press Add model.")
                    self.add_model_btn = gr.Button("Add model", size="sm", scale=0, min_width=110)
                    self.remove_model_btn = gr.Button("Remove model", size="sm", scale=0, min_width=110)
                self.models_status_ui = gr.Markdown("")

    # ---- what the buttons do ----

    def on_save(self, selected: str, name: str, address: str, key: str) -> tuple[LLMService | None, str]:
        """Add service (a new one) or Save (a saved one), then ask the service for its models. Returns the service and what to say"""
        if selected == NEW_SERVICE:
            service, message = llm_services.add(name, address, key)
        else:
            service, message = llm_services.change(selected, address, key)
        if service is None:
            return None, message
        answer = llm_services.ask(service)
        return service, f"{message} {answer.message(service)}"

    def on_remove(self, selected: str) -> tuple[bool, str]:
        service = llm_services.find(selected)
        if service is None:
            return False, "Pick a saved service to remove."
        return llm_services.remove(service.name, self.in_use(service))

    # ---- wiring ----

    def wire(self, lists: LLMServiceLists) -> None:
        """Connects the buttons, once every LLM Service list exists (the LLM page may come after the Game page)"""
        list_outputs = lists.dropdowns

        def on_edit(selected: str):
            return self.shown(selected)

        def on_save(selected: str, name: str, address: str, key: str):
            service, message = self.on_save(selected, name, address, key)
            if service is None:
                return [*[gr.update() for _ in self.outputs()[:-1]], message, *lists.no_updates()]
            return [*self.shown(service.name, message), *lists.updates()]

        def on_remove(selected: str):
            removed, message = self.on_remove(selected)
            if not removed:
                return [*[gr.update() for _ in self.outputs()[:-1]], message, *lists.no_updates()]
            return [*self.shown(NEW_SERVICE, message), *lists.updates()]

        def on_add_model(selected: str, model: str):
            added, message = llm_services.add_model(selected, model)
            service = llm_services.find(selected)
            return gr.update(choices=self.model_choices(service), value=None if added else model), message

        def on_remove_model(selected: str, model: str):
            removed, message = llm_services.remove_model(selected, model or "")
            service = llm_services.find(selected)
            return gr.update(choices=self.model_choices(service), value=None if removed else model), message

        def on_open(selected: str):
            """The page is built once when Mantella starts: what the form and the lists offer is looked up again each time it opens"""
            still_there = selected if selected == NEW_SERVICE or llm_services.find(selected) else NEW_SERVICE
            return [*self.shown(still_there), *lists.updates_if_changed_since_built()]

        form = [self.edit_ui, self.name_ui, self.address_ui, self.key_ui]
        self.edit_ui.input(on_edit, inputs=[self.edit_ui], outputs=self.outputs(), show_progress="hidden", show_api=False)
        self.save_btn.click(on_save, inputs=form, outputs=[*self.outputs(), *list_outputs], show_api=False)
        self.key_ui.submit(on_save, inputs=form, outputs=[*self.outputs(), *list_outputs], show_api=False)
        self.remove_btn.click(on_remove, inputs=[self.edit_ui], outputs=[*self.outputs(), *list_outputs], show_api=False)
        self.add_model_btn.click(on_add_model, inputs=[self.edit_ui, self.models_ui], outputs=[self.models_ui, self.models_status_ui],
                                 show_progress="hidden", show_api=False)
        self.remove_model_btn.click(on_remove_model, inputs=[self.edit_ui, self.models_ui], outputs=[self.models_ui, self.models_status_ui],
                                    show_progress="hidden", show_api=False)
        root = gr.context.Context.root_block
        if root is not None:
            root.load(on_open, inputs=[self.edit_ui], outputs=[*self.outputs(), *list_outputs], show_progress="hidden", show_api=False)
