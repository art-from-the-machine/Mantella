"""Runs a script of the game (Papyrus) in a test: it is translated to Python, and whatever it asks the game for comes from objects the test
makes up. Knows only what the scripts tested this way use, and says so for everything else."""
import ast
import keyword
import os
import re
from typing import Any

import pytest

SPELL_PATH = os.environ.get("MANTELLA_SPELL_PATH", os.path.join(os.path.dirname(__file__), "..", "..", "Mantella-Spell"))
DEFAULTS = {"int": 0, "float": 0.0, "bool": False, "string": ""}
DECLARATION = re.compile(r"^(\w+)(\[\])? +(\w+)(?: *= *(.+))?$")
FUNCTION = re.compile(r"^(?:[\w\[\]]+ +)?(?:function|event) +(\w+) *\((.*)\)(?: +global)?$", re.IGNORECASE)
PROPERTY = re.compile(r"^(\w+)(\[\])? +property +(\w+)(?: *= *(.+?))? +auto(?:readonly)?\b", re.IGNORECASE)
PYTHON_WORDS = re.compile(rf"(?<![\w.])({'|'.join(sorted(set(keyword.kwlist) - {'True', 'False', 'None', 'as'}))})\b", re.IGNORECASE) # A script can have variables with these names
MOST_IN_NEW_ARRAY = 128 # The game's compiler allows no longer one. SKSE's Utility.CreateStringArray and the like do
NOT_TYPES = {"return", "if", "elseif", "while"}


class Array(list):
    """An array of the game. It has a fixed length, and nothing is written behind its end"""
    @property
    def Length(self) -> int:
        return len(self)

    def Find(self, value: Any, start: int = 0) -> int:
        return next((i for i, entry in enumerate(self) if i >= start and entry == value), -1)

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


def as_int(value: Any) -> int:
    """A text without a number at its beginning is 0"""
    if isinstance(value, str):
        number = re.match(r"\s*[+-]?\d+", value)
        return int(number.group()) if number else 0
    return int(value)


CASTS = {"as_int": as_int, "as_float": lambda value: float(value or 0), "as_string": str, "as_bool": bool}


def look(thing: Any, name: str) -> Any:
    """What belongs to a thing of the game. For a script, capital and small letters are the same"""
    try:
        return getattr(thing, name)
    except AttributeError:
        return getattr(thing, next((other for other in dir(thing) if other.lower() == name.lower()), name))


def put(thing: Any, name: str, value: Any) -> None:
    setattr(thing, name if hasattr(thing, name) else next((other for other in dir(thing) if other.lower() == name.lower()), name), value)


class Rewriter(ast.NodeTransformer):
    """Names, for which capital and small letters are the same, and the operators that work in another way than in Python"""
    def __init__(self, own_functions: set[str], own_variables: set[str], game_names: set[str]):
        self.own_functions, self.own_variables, self.game_names = ({name.lower(): name for name in names} for names in (own_functions, own_variables, game_names))
        self.local_names: dict[str, str] = {}

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        self.local_names = {argument.arg.lower(): argument.arg for argument in node.args.args}
        for name in (part.id for part in ast.walk(node) if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store)):
            if name.lower() not in self.own_variables:
                self.local_names.setdefault(name.lower(), name)
        return self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> ast.AST:
        name = node.id.lower()
        if name in self.local_names:
            return ast.Name(self.local_names[name], node.ctx)
        if name in self.own_variables:
            return ast.Attribute(ast.Name("self", ast.Load()), self.own_variables[name], node.ctx)
        return ast.Name(self.game_names.get(name, node.id), node.ctx)

    def visit_Call(self, node: ast.Call) -> ast.AST:
        """A variable can have the name of a function"""
        function = self.own_functions.get(node.func.id.lower()) if isinstance(node.func, ast.Name) else None
        if not function:
            return self.generic_visit(node)
        return ast.Call(ast.Attribute(ast.Name("self", ast.Load()), function, ast.Load()), [self.visit(argument) for argument in node.args],
                        [ast.keyword(argument.arg, self.visit(argument.value)) for argument in node.keywords])

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        self.generic_visit(node)
        return ast.Call(ast.Name("look", ast.Load()), [node.value, ast.Constant(node.attr)], []) if isinstance(node.ctx, ast.Load) else node

    def visit_Assign(self, node: ast.Assign) -> ast.AST:
        target = node.targets[0]
        if not isinstance(target, ast.Attribute):
            return self.generic_visit(node)
        return ast.Expr(ast.Call(ast.Name("put", ast.Load()), [self.visit(target.value), ast.Constant(target.attr), self.visit(node.value)], []))

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        self.generic_visit(node)
        if isinstance(node.op, ast.Pow): # A cast. Papyrus has no such operator, and like a cast, it comes before all others
            return ast.Call(node.right, [node.left], [])
        operator = {ast.Add: "add", ast.Div: "divide"}.get(type(node.op))
        return ast.Call(ast.Name(operator, ast.Load()), [node.left, node.right], []) if operator else node


def translate_expression(text: str) -> str:
    parts = re.split(r'("[^"]*")', text) # Texts stay as they are
    for i in range(0, len(parts), 2):
        part = PYTHON_WORDS.sub(r"\1_", parts[i])
        part = re.sub(r"\bnew +(\w+)\[(\d+)\]", r"new('\1', \2)", part)
        part = re.sub(r"\s+as +(int|float|string|bool)\b", lambda found: f" ** as_{found.group(1).lower()}", part, flags=re.IGNORECASE)
        part = re.sub(r"\s+as +\w+", "", part, flags=re.IGNORECASE)
        part = part.replace("&&", " and ").replace("||", " or ")
        part = re.sub(r"!(?!=)", " not ", part)
        parts[i] = re.sub(r"\b(true|false|none)\b", lambda found: found.group(1).capitalize(), part, flags=re.IGNORECASE)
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
            code = f"{translate_expression(name)} = {translate_expression(value) if value else default_of(kind, bool(is_array))}"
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
            signature = ", ".join(["self", *(translate_expression(f"{p[2]}={p[3]}" if p[3] else p[2]) for p in parameters)])
            current = []
            functions[function.group(1)] = (signature, current)
        elif PROPERTY.match(line):
            kind, is_array, variable, value = PROPERTY.match(line).groups() # type: ignore[union-attr]
            variables[variable] = translate_expression(value) if value else default_of(kind, bool(is_array))
        else:
            declared = DECLARATION.match(line)
            assert declared, f"The test can't read this line of {name}: {line}"
            kind, is_array, variable, value = declared.groups()
            variables[variable] = translate_expression(value) if value else default_of(kind, bool(is_array))
    code = "\n".join("\n".join([f"def {function}({signature}):", "    pass", *translate_function(body)]) for function, (signature, body) in functions.items())
    own_functions = set(functions) | {word for word in dir(game.get("Quest", object)) if not word.startswith("_")}
    tools = {"add": add, "divide": divide, "look": look, "put": put, "Array": Array, **CASTS}
    tree = ast.fix_missing_locations(Rewriter(own_functions, set(variables), set(game) | set(tools) | {"new", "self", name}).visit(ast.parse(code)))

    def new(kind: str, count: int) -> Array:
        assert 1 <= count <= MOST_IN_NEW_ARRAY, f"{name} makes an array for {count} with new, but the game allows {MOST_IN_NEW_ARRAY} at most"
        return Array([DEFAULTS.get(kind.lower())] * count)
    scope: dict[str, Any] = {**game, **tools, "new": new}
    exec(compile(tree, path, "exec"), scope)
    script_type = type(name, (game.get("Quest", object),), {function: scope[function] for function in functions})
    script = script_type()
    for variable, value in variables.items():
        setattr(script, variable, eval(value, scope))
    scope[name] = script
    return script
