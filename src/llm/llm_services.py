"""Your LLM services: online LLM services, or AI programs on the player's PC, saved once under a name of the player's own, with their
address, their own key and the model names the player added. Saved services show by name in every LLM Service list, next to
Mantella's own services (OpenRouter, OpenAI, NanoGPT, Player2, KoboldCpp, textgenwebui).

The services are kept in the hidden setting llm_services of config.ini, their keys in text files next to GPT_SECRET_KEY.txt (never in
config.ini). RememberedModels keeps, for each LLM Service list, the model last picked with each service"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any
from urllib.parse import urlparse

import requests

from src.llm.llm_model_list import LLMModelList
from src.stt_backends.keys import CHAT_KEY_FILE, find_key_file, read_key, save_key
from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger

log = get_topic_logger(LogTopic.MODELS_AND_PROFILES)

SERVICES_SETTING = "llm_services"
REMEMBERED_SETTING = "llm_remembered_models"
BUILT_IN_SERVICES = ("OpenRouter", "OpenAI", "NanoGPT", "Player2", "KoboldCpp", "textgenwebui")
# Names a saved service can't have: Mantella's own services, the other spellings Mantella takes for them, and their short names in the
# character files and model profiles ("or", "nano")
RESERVED_NAMES = {"openrouter", "openai", "nanogpt", "player2", "koboldcpp", "kobold", "textgenwebui", "textgen", "textgenerationwebui", "or", "nano"}
# Names a character file's llm_service column reads as empty (no override), in normalized form: such a service could never be picked there
EMPTY_NAMES = {"none", "nan", "null", "na", "n/a", "#n/a", "#na", "#n/an/a", "<na>", "1.#ind", "1.#qnan"}
# The LLM Service lists that offer saved services. Not game_master_decision_service: decision models are a different kind of model
SERVICE_SETTINGS = ("llm_api", "multi_npc_llm_api", "game_master_llm_api", "summary_llm_api", "thoughts_llm_api", "reflection_llm_api",
                    "npc_event_llm_api", "fallback_llm_api", "advanced_actions_llm_api", "proofread_llm_api", "world_stories_writer_llm_api", "world_stories_judge_llm_api",
                    "world_events_writer_llm_api", "world_events_judge_llm_api", "vision_llm_api", "bio_llm_api")
# What a model list says when it has no model yet: not a model name to send
PLACEHOLDER_MODELS = {"", "custommodel", "error"} # as normalized() writes them
LISTED_FOR_SECONDS = 300 # a service's model list is asked for again after this long, or when the service is picked in a list
ASK_TIMEOUT_SECONDS = 10


def normalized(name: Any) -> str:
    return str(name or "").strip().lower().replace(" ", "").replace("-", "")


def is_address(text: Any) -> bool:
    return str(text or "").strip().lower().startswith(("http://", "https://"))


def runs_on_pc(address: str) -> bool:
    host = (urlparse(address.strip()).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "0.0.0.0", "::1")


@dataclass(frozen=True)
class ListedModel:
    id: str
    context_length: int = 0


class Answer(Enum):
    LISTED = "listed"
    NO_LIST = "no_list"
    KEY_REFUSED = "key_refused"
    NO_ANSWER = "no_answer"


@dataclass(frozen=True)
class ModelListAnswer:
    """What a service said when Mantella asked for its model list"""
    answer: Answer
    models: tuple[ListedModel, ...] = ()
    detail: str = ""

    def message(self, service: "LLMService") -> str:
        """What the page says under the service"""
        if self.answer == Answer.LISTED:
            count = len(self.models)
            return f"{service.name} answered with {count} model{'' if count == 1 else 's'}. It's in every LLM Service list now."
        if self.answer == Answer.KEY_REFUSED:
            return f"{service.name} refused the key. Check the key on {service.name}'s site and save it again."
        if self.answer == Answer.NO_ANSWER:
            if service.runs_on_pc:
                return f"Nothing answered at {service.address}. Is the program running, with a model loaded?"
            return f"Nothing answered at {service.address}. Check the address in {service.name}'s guide."
        return f"{service.name} answered, but doesn't list its models. Add the ones you want under Your models."


@dataclass(frozen=True)
class LLMService:
    """One saved service. *key_file*: the text file its key is in, chosen once when it's added. *models*: the model names the player added"""
    name: str
    address: str
    key_file: str
    models: tuple[str, ...] = ()

    @property
    def runs_on_pc(self) -> bool:
        return runs_on_pc(self.address)

    @property
    def key(self) -> str:
        return read_key(self.key_file)

    @property
    def has_key(self) -> bool:
        return bool(self.key)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "address": self.address, "key_file": self.key_file, "models": list(self.models)}

    @staticmethod
    def from_dict(data: Any) -> "LLMService | None":
        if not isinstance(data, dict) or not str(data.get("name", "")).strip() or not is_address(data.get("address")):
            return None
        models = tuple(str(m).strip() for m in data.get("models", []) if str(m).strip())
        return LLMService(str(data["name"]).strip(), str(data["address"]).strip(), str(data.get("key_file", "")).strip(), models)

    def ask_for_models(self, timeout: float = ASK_TIMEOUT_SECONDS) -> ModelListAnswer:
        """Asks the service which models it has (GET <address>/models, as OpenAI-style services answer). Costs nothing, sends no chat request"""
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        url = self.address.rstrip("/") + "/models"
        try:
            response = requests.get(url, headers=headers, timeout=timeout)
        except requests.RequestException as e:
            return ModelListAnswer(Answer.NO_ANSWER, detail=str(e))
        if response.status_code in (401, 403):
            return ModelListAnswer(Answer.KEY_REFUSED, detail=f"{response.status_code}")
        if response.status_code != 200:
            return ModelListAnswer(Answer.NO_LIST, detail=f"{response.status_code}")
        try:
            data = response.json()
        except ValueError:
            return ModelListAnswer(Answer.NO_LIST, detail="not JSON")
        entries = data.get("data", data.get("models")) if isinstance(data, dict) else data # most send {"data": [...]}, some a bare list
        if not isinstance(entries, list):
            return ModelListAnswer(Answer.NO_LIST, detail="no list")
        models: list[ListedModel] = []
        for entry in entries:
            model_id = (entry.get("id") or entry.get("name")) if isinstance(entry, dict) else entry
            if not isinstance(model_id, str) or not model_id.strip():
                continue
            context = entry.get("context_length") if isinstance(entry, dict) else None
            models.append(ListedModel(model_id.strip(), context if isinstance(context, int) else 0))
        if not models:
            return ModelListAnswer(Answer.NO_LIST, detail="empty list")
        return ModelListAnswer(Answer.LISTED, tuple(models))


@dataclass
class _Listed:
    answer: ModelListAnswer
    at: float = field(default_factory=time.monotonic)


class LLMServices:
    """The player's saved services, read from the hidden setting each time (so the settings page and the running game always agree).
    One instance, llm_services, used by every part that turns a service name into an address and a key"""

    def __init__(self) -> None:
        self.__config: Any = None
        self.__listed: dict[str, _Listed] = {} # by normalized name: the last answer to "which models do you have?"

    def use(self, config: Any) -> None:
        """The ConfigLoader whose config.ini keeps the services"""
        self.__config = config
        self.__listed.clear()

    # ---- reading ----

    def all(self) -> list[LLMService]:
        text = self.__setting_value(SERVICES_SETTING)
        try:
            data = json.loads(text) if text else []
        except ValueError:
            log.warning(f"Your LLM services in config.ini ({SERVICES_SETTING}) can't be read, so none are listed.")
            return []
        services = [LLMService.from_dict(entry) for entry in data] if isinstance(data, list) else []
        return [service for service in services if service is not None]

    def names(self) -> list[str]:
        return [service.name for service in self.all()]

    def find(self, name: Any) -> LLMService | None:
        wanted = normalized(name)
        if not wanted:
            return None
        return next((service for service in self.all() if normalized(service.name) == wanted), None)

    def find_by_address(self, address: str) -> LLMService | None:
        wanted = address.strip().rstrip("/").lower()
        return next((service for service in self.all() if service.address.rstrip("/").lower() == wanted), None)

    def options(self) -> list[str]:
        """What an LLM Service list offers: Mantella's own services, then the saved ones"""
        return [*BUILT_IN_SERVICES, *self.names()]

    def is_built_in(self, name: Any) -> bool:
        return normalized(name) in RESERVED_NAMES

    # ---- what a request uses ----

    def address_of(self, name: Any) -> str | None:
        service = self.find(name)
        return service.address if service else None

    def key_files_of(self, name: Any) -> list[str] | None:
        """A saved service's own key file only: its key never goes to another service, and another service's key never to it"""
        service = self.find(name)
        return [service.key_file] if service else None

    # ---- the model list ----

    def listed(self, name: Any) -> ModelListAnswer | None:
        found = self.__listed.get(normalized(name))
        return found.answer if found else None

    def ask(self, service: LLMService) -> ModelListAnswer:
        """Asks the service for its models now, and keeps the answer for its Model lists"""
        answer = service.ask_for_models()
        self.__listed[normalized(service.name)] = _Listed(answer)
        if answer.answer != Answer.LISTED:
            log.info(f"Asked {service.name} ({service.address}) for its models: {answer.answer.value} {answer.detail}".strip())
        return answer

    def model_list(self, name: Any, ask_again: bool = False) -> LLMModelList | None:
        """The Model list of a box set to a saved service: the models the service listed, then the ones the player added. None when the
        name isn't a saved service. The service is asked again when *ask_again*, or when it was last asked a while ago"""
        service = self.find(name)
        if service is None:
            return None
        found = self.__listed.get(normalized(service.name))
        if ask_again or found is None or time.monotonic() - found.at > LISTED_FOR_SECONDS:
            answer = self.ask(service)
        else:
            answer = found.answer
        from src.llm.client_base import ClientBase
        from src import utils
        options: list[tuple[str, str]] = []
        for model in answer.models:
            if model.context_length:
                ClientBase.api_token_limits[model.id.split('/')[-1]] = model.context_length
                options.append((f"{model.id} | Context: {utils.format_context_size(model.context_length)}", model.id))
            else:
                options.append((model.id, model.id))
        listed_ids = {model.id for model in answer.models}
        options += [(model, model) for model in service.models if model not in listed_ids]
        if not options:
            return ClientBase.custom_model_list()
        default = service.models[0] if service.models else options[0][1]
        return LLMModelList(options, default, allows_manual_model_input=True)

    def is_known_model(self, name: Any, model: str) -> bool:
        """The model is on the service's list, or one the player added"""
        service = self.find(name)
        if service is None:
            return False
        answer = self.listed(service.name)
        return model in service.models or bool(answer and any(m.id == model for m in answer.models))

    def can_pick(self, name: Any, model: str, model_list: Any) -> bool:
        """A model remembered for a service can be picked again. A saved service: it still lists the model, or the player added it. One
        that gave no list keeps whatever was used with it. Mantella's own services: their Model list (*model_list*) has it"""
        service = self.find(name)
        if service is None:
            return model_list.is_model_in_list(model)
        answer = self.listed(service.name)
        if answer is None or not answer.models:
            return True
        return self.is_known_model(service.name, model)

    # ---- changing them ----

    def name_problem(self, name: str) -> str | None:
        name = (name or "").strip()
        if not name:
            return "Give the service a name, for example DeepSeek."
        if is_address(name):
            return "A name can't be an address. Put the address in the Address box."
        if self.is_built_in(name):
            return f"{name} is one of Mantella's own services. Pick another name."
        if normalized(name) in EMPTY_NAMES:
            return f"Characters can't use a service called {name}: their files read it as no service. Pick another name."
        found = self.find(name)
        if found is not None:
            return f"You already have a service called {found.name}."
        return None

    @staticmethod
    def address_problem(address: str) -> str | None:
        if not is_address(address):
            return "The address starts with https:// (an online service) or http:// (a program on your PC)."
        if not urlparse(address.strip()).hostname:
            return "That address is missing the site, for example https://api.deepseek.com/v1."
        return None

    def add(self, name: str, address: str, key: str = "") -> tuple[LLMService | None, str]:
        """Saves a new service, and its key when one is given. Returns it, or None and what's wrong"""
        problem = self.name_problem(name) or self.address_problem(address)
        if problem:
            return None, problem
        service = LLMService(name.strip(), address.strip(), self.__new_key_file(name.strip()))
        self.__save([*self.all(), service])
        if (key or "").strip() and save_key(service.key_file, key) is None:
            return service, f"Saved {service.name}, but its key couldn't be saved in {service.key_file}. See the Mantella window."
        log.info(f"Saved the LLM service {service.name} ({service.address})")
        return service, f"Saved {service.name}."

    def change(self, name: str, address: str | None = None, key: str = "") -> tuple[LLMService | None, str]:
        """A new address, and a new key when one is given. An empty key box keeps the saved key"""
        service = self.find(name)
        if service is None:
            return None, f"There's no service called {name}."
        if address is not None and address.strip() != service.address:
            problem = self.address_problem(address)
            if problem:
                return None, problem
            service = replace(service, address=address.strip())
            self.__replace(service)
        if (key or "").strip() and save_key(service.key_file, key) is None:
            return service, f"The key couldn't be saved in {service.key_file}. See the Mantella window."
        return service, f"Saved {service.name}."

    def remove(self, name: str, in_use: list[str]) -> tuple[bool, str]:
        """Takes a service off every list and deletes its key file. Refused while anything uses it (*in_use*: where, as the page names it)"""
        service = self.find(name)
        if service is None:
            return False, f"There's no service called {name}."
        if in_use:
            boxes = in_use[0] if len(in_use) == 1 else ", ".join(in_use[:-1]) + " and " + in_use[-1]
            return False, f"{service.name} is still used in {boxes}. Pick another service there first."
        self.__save([s for s in self.all() if normalized(s.name) != normalized(service.name)])
        self.__listed.pop(normalized(service.name), None)
        if find_key_file(service.key_file) is not None:
            save_key(service.key_file, "") # an empty key deletes the file
            return True, f"Removed {service.name} and its key."
        return True, f"Removed {service.name}."

    def add_model(self, name: str, model: str) -> tuple[bool, str]:
        service = self.find(name)
        model = (model or "").strip()
        if service is None:
            return False, f"There's no service called {name}."
        if normalized(model) in PLACEHOLDER_MODELS:
            return False, "Type a model name first, as the service's guide writes it."
        if model in service.models:
            return False, f"{model} is already in {service.name}'s models."
        self.__replace(replace(service, models=(*service.models, model)))
        return True, f"Added {model} to {service.name}'s models."

    def remove_model(self, name: str, model: str) -> tuple[bool, str]:
        service = self.find(name)
        if service is None:
            return False, f"There's no service called {name}."
        if model not in service.models:
            return False, "Pick one of your models to remove."
        self.__replace(replace(service, models=tuple(m for m in service.models if m != model)))
        return True, f"Removed {model} from {service.name}'s models."

    def keep_typed_model(self, name: Any, model: str) -> bool:
        """A model name typed into a Model box goes into the service's models, so it's listed next time. True when it was added"""
        service = self.find(name)
        model = (model or "").strip()
        if service is None or normalized(model) in PLACEHOLDER_MODELS or self.is_known_model(service.name, model):
            return False
        return self.add_model(service.name, model)[0]

    def save_typed_address(self, address: str, key: str = "") -> LLMService | None:
        """An address typed into an LLM Service list: the saved service with that address, else a new one named after its site, with
        *key* as its key (when moving an old setup over). None when it isn't a whole address (https:// alone)"""
        found = self.find_by_address(address)
        if found is not None:
            return found
        if self.address_problem(address) is not None:
            return None
        parsed = urlparse(address.strip())
        base = (parsed.netloc if runs_on_pc(address) else parsed.hostname) or "Service"
        name, number = base, 2
        while self.name_problem(name) is not None:
            name, number = f"{base} {number}", number + 1
        return self.add(name, address, key)[0]

    def name_for(self, value: Any) -> str:
        """What an LLM Service list keeps: a typed address becomes the saved service's name. An address that can't be saved stays as typed"""
        text = str(value or "").strip()
        if is_address(text):
            saved = self.save_typed_address(text)
            return saved.name if saved is not None else text
        found = self.find(text)
        return found.name if found else text

    # ---- inside ----

    def __new_key_file(self, name: str) -> str:
        """LLM_DEEPSEEK_SECRET_KEY.txt: chosen once, so it doesn't change with anything later"""
        taken = {service.key_file.lower() for service in self.all()} | {CHAT_KEY_FILE.lower()}
        slug = re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")
        candidate = f"LLM_{slug}_SECRET_KEY.txt" if slug else "LLM_SERVICE_SECRET_KEY.txt"
        number = 2
        while candidate.lower() in taken:
            candidate = f"LLM_{slug or 'SERVICE'}_{number}_SECRET_KEY.txt"
            number += 1
        return candidate

    def __replace(self, changed: LLMService) -> None:
        self.__save([changed if normalized(s.name) == normalized(changed.name) else s for s in self.all()])

    def __save(self, services: list[LLMService]) -> None:
        if self.__config is None:
            raise RuntimeError("Your LLM services can't be saved before the settings are loaded")
        text = json.dumps([service.to_dict() for service in services], ensure_ascii=False)
        self.__config.definitions.get_config_value_definition(SERVICES_SETTING).value = text
        if hasattr(self.__config, "notify_keys_changed"):
            self.__config.notify_keys_changed() # the next request uses the services as they are now

    def __setting_value(self, identifier: str) -> str:
        if self.__config is None:
            return ""
        try:
            return str(self.__config.definitions.get_config_value_definition(identifier).value or "")
        except Exception:
            return ""


class RememberedModels:
    """For each LLM Service list, the model last picked with each service, so switching back brings it back.
    Kept in the hidden setting llm_remembered_models: {model setting: {service: model}}"""

    def __init__(self, config: Any) -> None:
        self.__config = config

    def get(self, box: str, service: Any) -> str | None:
        model = self.__all().get(box, {}).get(normalized(service))
        return model if model else None

    def keep(self, box: str, service: Any, model: Any) -> None:
        model = str(model or "").strip()
        if not normalized(service) or normalized(model) in PLACEHOLDER_MODELS:
            return
        stored = self.__all()
        if stored.get(box, {}).get(normalized(service)) == model:
            return
        stored.setdefault(box, {})[normalized(service)] = model
        try:
            self.__config.definitions.get_config_value_definition(REMEMBERED_SETTING).value = json.dumps(stored, ensure_ascii=False)
        except Exception as e:
            log.debug(f"Could not remember the model {model} for {box}: {e}")

    def __all(self) -> dict[str, dict[str, str]]:
        try:
            text = self.__config.definitions.get_config_value_definition(REMEMBERED_SETTING).value
            data = json.loads(text) if text else {}
        except Exception:
            return {}
        if not isinstance(data, dict):
            return {}
        return {str(box): {str(s): str(m) for s, m in models.items()} for box, models in data.items() if isinstance(models, dict)}


def carry_over_typed_addresses(config: Any, services: LLMServices, old_key_files: list[str]) -> list[str]:
    """Someone updating: every address typed in an LLM Service list becomes a saved service, named after its site, and the list shows
    that name. An online one gets the key it was using until now (the first of *old_key_files* holding one). Returns what changed, for
    the log"""
    moved: list[str] = []
    for identifier in SERVICE_SETTINGS:
        try:
            setting = config.definitions.get_config_value_definition(identifier)
        except Exception:
            continue
        address = str(setting.value or "").strip()
        if not is_address(address):
            continue
        found = services.find_by_address(address)
        if found is None:
            key = "" if runs_on_pc(address) else next((k for k in (read_key(f) for f in old_key_files) if k), "")
            found = services.save_typed_address(address, key)
        if found is None: # not a whole address: left as it is
            continue
        setting.value = found.name
        moved.append(f"{setting.name}: {address} is now {found.name}")
    return moved


llm_services = LLMServices()
