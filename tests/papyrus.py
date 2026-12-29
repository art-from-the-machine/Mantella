"""Runs a script of the game (Papyrus) in a test: it is translated to Python, and whatever it asks the game for comes from objects the test
makes up. Knows only what the scripts tested this way use, and says so for everything else."""
import ast
import os
import re
from typing import Any

import pytest

SPELL_PATH = os.environ.get("MANTELLA_SPELL_PATH", os.path.join(os.path.dirname(__file__), "..", "..", "Mantella-Spell"))
DEFAULTS = {"int": 0, "float": 0.0, "bool": False, "string": ""}
DECLARATION = re.compile(r"^(\w+)(\[\])? +(\w+)(?: *= *(.+))?$")
FUNCTION = re.compile(r"^(?:[\w\[\]]+ +)?(?:function|event) +(\w+) *\((.*)\)(?: +global)?$", re.IGNORECASE)
PROPERTY = re.compile(r"^(\w+) +property +(\w+) +auto\b", re.IGNORECASE)
NOT_TYPES = {"return", "if", "elseif", "while"}


class Array(list):
    """An array of the game. It has a fixed length, and nothing is written behind its end"""
    @property
    def Length(self) -> int:
        return len(self)

    def Find(self, value: Any) -> int:
        return next((i for i, entry in enumerate(self) if entry == value), -1)

    def __getitem__(self, i):
        if i < 0:
            raise IndexError(i)
        return super().__getitem__(i)


def add(left: Any, right: Any) -> Any:
    if isinstance(left, str) or isinstance(right, str):
        return f"{left}{right}"
    return left + right


def divide(left: Any, right: Any) -> Any:
    return int(left / right) if isinstance(left, int) and isinstance(right, int) else left / right


class Rewriter(ast.NodeTransformer):
    """Names of the script itself, and the operators that work in another way than in Python"""
    def __init__(self, own_names: set[str]):
        self.own_names = own_names

    def visit_Name(self, node: ast.Name) -> ast.AST:
        return ast.Attribute(ast.Name("self", ast.Load()), node.id, node.ctx) if node.id in self.own_names else node

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        self.generic_visit(node)
        operator = {ast.Add: "add", ast.Div: "divide"}.get(type(node.op))
        return ast.Call(ast.Name(operator, ast.Load()), [node.left, node.right], []) if operator else node


def translate_expression(text: str) -> str:
    parts = re.split(r'("[^"]*")', text) # Texts stay as they are
    for i in range(0, len(parts), 2):
        part = re.sub(r"\bnew +(\w+)\[(\d+)\]", r"new('\1', \2)", parts[i])
        part = re.sub(r"\s+as +\w+", "", part)
        part = part.replace("&&", " and ").replace("||", " or ")
        part = re.sub(r"!(?!=)", " not ", part)
        parts[i] = re.sub(r"\b(true|false)\b", lambda found: found.group(1).capitalize(), part, flags=re.IGNORECASE)
    return "".join(parts).strip()


def default_of(kind: str, is_array: bool) -> str:
    return "Array()" if is_array else repr(DEFAULTS.get(kind.lower()))


def translate_function(lines: list[str]) -> list[str]:
    result: list[str] = []
    depth = 1
    for line in lines:
        word = re.split(r"\W", line, maxsplit=1)[0].lower()
        if word in ("endif", "endwhile"):
            depth -= 1
            continue
        if word in ("else", "elseif"):
            depth -= 1
        rest = translate_expression(line[len(word):])
        declared = DECLARATION.match(line) if word not in NOT_TYPES else None
        if word in ("if", "while", "elseif"):
            code = f"{'elif' if word == 'elseif' else word} {rest}:"
        elif word == "else":
            code = "else:"
        elif word == "return":
            code = f"return {rest}"
        elif declared:
            kind, is_array, name, value = declared.groups()
            code = f"{name} = {translate_expression(value) if value else default_of(kind, bool(is_array))}"
        else:
            code = translate_expression(line)
        result.append("    " * depth + code)
        if word in ("if", "while", "else", "elseif"):
            depth += 1
            result.append("    " * depth + "pass")
    return result


def load_script(name: str, game: dict[str, Any], mistakes: dict[str, str] | None = None) -> Any:
    """An object with the functions and variables of the script. Its properties have to be set.

    Args:
        game: what the script finds by name, such as "Utility" and "Debug"
        mistakes: to try whether a test notices them. Texts of the script, and what stands there instead
    """
    path = os.path.join(SPELL_PATH, "Scripts", "Source", f"{name}.psc")
    if not os.path.exists(path):
        pytest.skip(f"{path} not found")
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    for right, wrong in (mistakes or {}).items():
        assert right in text, f"{name} no longer contains {right}"
        text = text.replace(right, wrong)
    text = re.sub(r"\{[^}]*\}", "", text, count=1) # The description at the top
    lines = [re.sub(r';(?=(?:[^"]*"[^"]*")*[^"]*$).*', "", line).strip() for line in text.splitlines()]
    functions: dict[str, tuple[str, list[str]]] = {}
    variables: dict[str, str] = {}
    current: list[str] | None = None
    for line in filter(None, lines[1:]):
        function = FUNCTION.match(line)
        if line.lower() in ("endfunction", "endevent"):
            current = None
        elif current is not None:
            current.append(line)
        elif function:
            parameters = [DECLARATION.match(parameter.strip()).groups() for parameter in function.group(2).split(",") if parameter.strip()] # type: ignore[union-attr]
            signature = ", ".join(["self", *(f"{p[2]}={translate_expression(p[3])}" if p[3] else p[2] for p in parameters)])
            current = []
            functions[function.group(1)] = (signature, current)
        elif PROPERTY.match(line):
            variables[PROPERTY.match(line).group(2)] = "None" # type: ignore[union-attr]
        else:
            declared = DECLARATION.match(line)
            assert declared, f"The test can't read this line of {name}: {line}"
            kind, is_array, variable, value = declared.groups()
            variables[variable] = translate_expression(value) if value else default_of(kind, bool(is_array))
    code = "\n".join("\n".join([f"def {function}({signature}):", "    pass", *translate_function(body)]) for function, (signature, body) in functions.items())
    tree = ast.fix_missing_locations(Rewriter(set(functions) | set(variables) | {word for word in dir(game.get("Quest", object)) if not word.startswith("_")}).visit(ast.parse(code)))

    def new(kind: str, count: int) -> Array:
        return Array([DEFAULTS.get(kind.lower())] * count)
    scope: dict[str, Any] = {**game, "add": add, "divide": divide, "new": new, "Array": Array}
    exec(compile(tree, path, "exec"), scope)
    script_type = type(name, (game.get("Quest", object),), {function: scope[function] for function in functions})
    script = script_type()
    for variable, value in variables.items():
        setattr(script, variable, eval(value, scope))
    scope[name] = script
    return script
