"""Changing an open story or event where it is read. A click turns a text into a box, with Save and Cancel under it. The buttons for a step, a whole
story or event, or the people in it stand next to what they are about, and ask in place before they do anything.

EDIT_JS does this in the browser. It gives what the player did to a button that nobody sees, whose handler gets it as Edit. The page that comes
back says in the same place how it went (Changed).
"""
import json
from html import escape
from itertools import count
from typing import Any, Iterable, NamedTuple

from src.ui import world_reading as reading

# For the unseen buttons. Their first input is what the player did
TAKE_EDIT_JS = """(_sent, ...others) => {
  const sent = window.__mantellaTakeWorldEdit ? window.__mantellaTakeWorldEdit() : '';
  return others.length ? [sent, ...others] : sent;
}"""
EDITABLE = "world-editable" # The class of every gr.HTML with texts that can be changed
HINT = "Click any text to change it."
_answers = count(1)


def button_id(item: str, is_written: bool = False) -> str:
    """An unseen button, as in EDIT_JS

    Args:
        item: "story" or "event"
        is_written: the button for what a language model has to write, which takes a while
    """
    return f"world-{'write' if is_written else 'edit'}-{item}"


class Edit(NamedTuple):
    """What the player did"""
    number: int # Of the story or event
    what: tuple[Any, ...] # A text: ("step", 2), ("memory", 2, the key of a person), or ("text", field, the key of a person or ''). A button: what of its Action
    text: str
    is_removed: bool
    name: str # Of who is added

    @classmethod
    def read(cls, sent: str) -> "Edit":
        data = json.loads(sent)
        return cls(int(data["number"]), tuple(data["what"]), str(data["text"]), bool(data["is_removed"]), str(data["name"]))


class Changed(NamedTuple):
    """How it went, shown under the text or the button"""
    what: tuple[Any, ...]
    message: str
    has_failed: bool = False


class Action(NamedTuple):
    """A button next to what it is about. The question says everything the player has to know before it is done"""
    what: tuple[Any, ...]
    name: str
    question: str
    yes: str # The button that does it
    is_written: bool = False # By a language model, so it takes a while


class Editable:
    """Writes the texts and buttons of one story or event as HTML that EDIT_JS can work with"""

    def __init__(self, item: str, number: int, changed: Changed | None = None):
        self.__item = item
        self.__number = number
        self.__changed = changed
        self.__is_answered = False

    def message_above(self, message: str) -> str:
        """'' if the place it is about already says it. Ask only after everything is written: what is no longer part of the story can't say it"""
        return "" if self.__is_answered else message

    def text(self, what: tuple[Any, ...], text: str, remove: str = "") -> str:
        """
        Args:
            remove: what the button says that removes the text, and the person it is about. '' for no such button
        """
        return self.__draw("div", what, reading.paragraphs(text), text, remove) + self.__answer(what)

    def title(self, text: str, actions: Iterable[Action] = ()) -> str:
        what = ("text", "title", "")
        return self.top(self.__draw("h2", what, escape(text), text), actions) + self.__answer(what)

    def top(self, heading: str, actions: Iterable[Action]) -> str:
        """A heading with its buttons at the right

        Args:
            heading: as HTML
        """
        actions = list(actions)
        buttons = "".join(f'<button type="button" class="world-do" {self.__data(action.what, ask=action.question, yes=action.yes, by=button_id(self.__item, action.is_written))}>'
                          f'{escape(action.name)}</button>' for action in actions)
        return f'<div class="world-top">{heading}<div class="world-do-row">{buttons}</div></div>' + "".join(self.__answer(action.what) for action in actions)

    def new_person(self, number: int) -> str:
        """The button that adds somebody to a step. number: of the step. 1 for an event"""
        what = ("add", number)
        return f'<button type="button" class="world-do world-do-add" {self.__data(what, by=button_id(self.__item))}>+ Add somebody</button>{self.__answer(what)}'

    def fold_id(self, name: str) -> str:
        """For a <details>: it stays open when the page is drawn again after a change"""
        return escape(f"{self.__item} {self.__number} {name}")

    def __changed_here(self, what: tuple[Any, ...]) -> Changed | None:
        return self.__changed if self.__changed and self.__changed.what == what else None

    def __data(self, what: tuple[Any, ...], **more: str) -> str:
        """The attributes EDIT_JS reads. Those that are '' are left out, except for the text"""
        changed = self.__changed_here(what)
        failed = "1" if changed and changed.has_failed else ""
        attributes = {"item": self.__item, "number": str(self.__number), "what": json.dumps(what), **more, "failed": failed}
        return " ".join(f'data-{name}="{escape(value)}"' for name, value in attributes.items() if value or name == "text")

    def __draw(self, tag: str, what: tuple[Any, ...], shown: str, text: str, remove: str = "") -> str:
        return f'<{tag} class="world-edit" tabindex="0" title="Click to change it" {self.__data(what, text=text, remove=remove, by=button_id(self.__item))}>{shown}</{tag}>'

    def __answer(self, what: tuple[Any, ...]) -> str:
        changed = self.__changed_here(what)
        if changed is None:
            return ""
        self.__is_answered = True
        # The number makes every answer different: Gradio doesn't draw the same page again, and the box would stay as it is
        return f'<div class="world-edit-note{" world-edit-failed" if changed.has_failed else ""}" data-answer="{next(_answers)}">{escape(changed.message)}</div>'


EDIT_JS = r"""
(function () {
  if (window.__mantellaWorldEditInit) {
    return;
  }
  window.__mantellaWorldEditInit = true;
  // What is open now, one at a time: a text in its box, the question of a button, or the fields for somebody new.
  // {element, key, hint, isSent, focus(), isChanged(), typed(), close()}. typed() is null for a question
  let open = null;
  let waiting = ""; // What the unseen button takes to the server
  const openFolds = new Set(); // The folds the player has opened, as the page is drawn again after every change
  const watched = new WeakSet();

  window.__mantellaTakeWorldEdit = function () {
    const taken = waiting;
    waiting = "";
    return taken;
  };

  function keyOf(element) {
    return [element.dataset.item, element.dataset.number, element.dataset.what].join(" ");
  }

  function watch(element) {
    const root = element.closest(".world-editable");
    if (root && !watched.has(root)) {
      watched.add(root);
      new MutationObserver(function () { drawnAgain(root); }).observe(root, { childList: true });
    }
  }

  // The server has sent the page again. What the player has typed and not saved is still there afterwards
  function drawnAgain(root) {
    root.querySelectorAll("details[data-fold]").forEach(function (fold) {
      if (openFolds.has(fold.dataset.fold)) {
        fold.open = true;
      }
    });
    if (open && !open.element.isConnected) {
      const before = open;
      const typed = before.typed();
      open = null;
      const element = Array.from(root.querySelectorAll(".world-edit, .world-do")).find(function (each) { return keyOf(each) === before.key; });
      if (element && typed && (!before.isSent || element.dataset.failed)) {
        start(element, typed);
      }
    }
  }

  function fit(box) {
    if (!window.CSS || !CSS.supports("field-sizing", "content")) {
      const top = window.scrollY;
      box.style.height = "auto";
      box.style.height = box.scrollHeight + 2 + "px";
      window.scrollTo(window.scrollX, top);
    }
  }

  function make(tag, look, text) {
    const element = document.createElement(tag);
    element.className = look;
    element.textContent = text || "";
    return element;
  }

  function button(label, look, action) {
    const element = make("button", "world-edit-button " + look, label);
    element.type = "button";
    element.addEventListener("click", function (event) {
      event.stopPropagation(); // Otherwise the click would open the text again
      action();
    });
    return element;
  }

  // A box to type in. Escape closes it, and Ctrl+Enter saves
  function field(tag, text, placeholder, save) {
    const box = make(tag, "world-edit-box");
    box.value = text;
    box.placeholder = placeholder;
    if (tag === "textarea") {
      box.rows = 1;
    }
    box.addEventListener("input", function () {
      if (tag === "textarea") {
        fit(box);
      }
      if (open) {
        open.hint.textContent = "";
      }
    });
    box.addEventListener("keydown", function (event) {
      event.stopPropagation();
      if (event.key === "Escape") {
        stop();
      } else if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        save();
      }
    });
    return box;
  }

  function bar(buttons) {
    const element = make("div", "world-edit-bar");
    const hint = make("span", "world-edit-hint");
    element.append(...buttons, hint);
    return { element: element, hint: hint };
  }

  // typed: what the player had typed before the page was drawn again. Nothing for a click
  function start(element, typed) {
    if (open) {
      if (open.isSent || open.isChanged()) {
        open.hint.textContent = "Save or cancel this first.";
        open.focus();
        return;
      }
      stop();
    }
    watch(element);
    if (element.classList.contains("world-edit")) {
      startText(element, typed);
    } else if (element.dataset.ask) {
      startQuestion(element);
    } else {
      startPerson(element, typed || { name: "", text: "" });
    }
    open.element = element;
    open.key = keyOf(element);
    open.isSent = false;
    open.focus();
  }

  function startText(element, typed) {
    const shown = element.innerHTML;
    const box = field("textarea", typed ? typed.text : element.dataset.text, "", function () { save(false); });
    const buttons = [button("Save", "world-edit-save", function () { save(false); }), button("Cancel", "", stop)];
    if (element.dataset.remove) {
      buttons.push(button(element.dataset.remove, "world-edit-remove", function () { save(true); }));
    }
    const under = bar(buttons);

    function save(isRemoved) {
      if (!isRemoved && !box.value.trim()) {
        under.hint.textContent = "This text can't be empty.";
      } else if (!isRemoved && box.value === element.dataset.text) {
        stop();
      } else if (send("Saving...", { text: box.value, is_removed: isRemoved })) {
        box.readOnly = true;
      }
    }

    element.classList.add("world-editing");
    element.replaceChildren(box, under.element);
    fit(box);
    open = {
      hint: under.hint,
      focus: function () { box.focus({ preventScroll: true }); },
      isChanged: function () { return box.value !== element.dataset.text; },
      typed: function () { return { text: box.value }; },
      close: function () {
        element.classList.remove("world-editing");
        element.innerHTML = shown;
      }
    };
  }

  function startQuestion(element) {
    const panel = make("div", "world-ask");
    const yes = button(element.dataset.yes, "world-edit-yes", function () { send("One moment...", {}); });
    const under = bar([yes, button("Cancel", "", stop)]);
    panel.append(make("div", "", element.dataset.ask), under.element);
    panel.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        stop();
      }
    });
    element.closest(".world-top").after(panel);
    element.classList.add("world-do-open");
    open = {
      hint: under.hint,
      focus: function () { yes.focus({ preventScroll: true }); },
      isChanged: function () { return false; },
      typed: function () { return null; },
      close: function () {
        element.classList.remove("world-do-open");
        panel.remove();
      }
    };
  }

  function startPerson(element, typed) {
    const panel = make("div", "world-new-person");
    const name = field("input", typed.name, "Their full name", save);
    const text = field("textarea", typed.text, "What they remember", save);
    const under = bar([button("Add", "world-edit-save", save), button("Cancel", "", stop)]);

    function save() {
      if (!name.value.trim() || !text.value.trim()) {
        under.hint.textContent = "Write a name, and what they remember.";
      } else if (send("Saving...", { name: name.value, text: text.value })) {
        name.readOnly = text.readOnly = true;
      }
    }

    panel.append(name, text, under.element);
    element.after(panel);
    element.style.display = "none";
    fit(text);
    open = {
      hint: under.hint,
      focus: function () { (name.value && !text.value ? text : name).focus({ preventScroll: true }); },
      isChanged: function () { return !!(name.value.trim() || text.value.trim()); },
      typed: function () { return { name: name.value, text: text.value }; },
      close: function () {
        element.style.display = "";
        panel.remove();
      }
    };
  }

  function stop() {
    const closed = open;
    open = null;
    if (closed) {
      closed.close();
    }
  }

  // Returns whether it is on its way
  function send(hint, what) {
    const data = open && open.element.dataset;
    const unseen = data && document.getElementById(data.by);
    if (!unseen || open.isSent) {
      return false;
    }
    open.isSent = true;
    open.hint.textContent = hint;
    waiting = JSON.stringify(Object.assign({ number: Number(data.number), what: JSON.parse(data.what), text: "", name: "", is_removed: false }, what));
    unseen.click();
    return true;
  }

  document.addEventListener("click", function (event) {
    const element = event.target.closest && event.target.closest(".world-edit, .world-do");
    if (!element || element.classList.contains("world-editing")) {
      return;
    }
    if (element.classList.contains("world-do-open")) {
      stop(); // A second click on the button takes its question away again
    } else if (element.classList.contains("world-do") || !String(window.getSelection())) { // A text isn't opened while it is selected to copy it
      start(element);
    }
  });
  document.addEventListener("keydown", function (event) {
    const element = event.target;
    if (event.key === "Enter" && element.classList && element.classList.contains("world-edit") && !element.classList.contains("world-editing")) {
      event.preventDefault();
      start(element);
    }
  });
  document.addEventListener("toggle", function (event) {
    const fold = event.target;
    if (fold.matches && fold.matches("details[data-fold]")) {
      watch(fold);
      if (fold.open) {
        openFolds.add(fold.dataset.fold);
      } else {
        openFolds.delete(fold.dataset.fold);
      }
    }
  }, true);
})();
"""
