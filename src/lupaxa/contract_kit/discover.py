"""Static and runtime contract discovery.

Static discovery parses source and does not import the module. A decorator whose
target cannot be resolved is reported as unresolved rather than dropped.
Runtime discovery imports the module. Importing can execute that module.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

DECORATORS = frozenset(
    {
        "requires",
        "ensures",
        "invariant",
        "capture",
        "raises",
        "ensures_on_error",
        "yields",
        "receives",
        "modifies",
        "unchanged",
    }
)


def scan_source(text: str, filename: str = "<string>") -> list[dict[str, object]]:
    """Return declarations found in ``text`` without executing it."""
    tree = ast.parse(text, filename=filename)
    classes = [node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)]
    found: list[dict[str, object]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        owner = _enclosing_class(node, classes)
        bases = _base_names(owner) if owner is not None else _base_names(node if isinstance(node, ast.ClassDef) else None)
        parameters = _parameters(node)
        signature = f"({', '.join(parameters)})" if not isinstance(node, ast.ClassDef) else ""
        docstring = ast.get_docstring(node) or ""
        recorded = False
        for decorator in node.decorator_list:
            name, unresolved = _decorator_name(decorator)
            if name is None and not unresolved:
                continue
            if name not in DECORATORS and not unresolved:
                continue
            recorded = True
            found.append(_declaration(node, text, filename, name or "<unresolved>", unresolved or name not in DECORATORS, parameters, signature, docstring, owner, bases, decorator))
        if not recorded and owner is not None and not isinstance(node, ast.ClassDef):
            found.append(_declaration(node, text, filename, "", False, parameters, signature, docstring, owner, bases, node))
    return found


def scan_path(path: Path) -> list[dict[str, object]]:
    """Scan Python files under ``path``. Directories are walked. Files are parsed."""
    target = Path(path)
    files = [target] if target.is_file() else sorted(target.rglob("*.py"))
    found: list[dict[str, object]] = []
    for file in files:
        if any(part in {".venv", "site", ".makefiles"} for part in file.parts):
            continue
        try:
            text = file.read_text(encoding="utf-8")
        except OSError as exc:
            found.append({"file": str(file), "unresolved": True, "decorator": "<unresolved>", "error": str(exc)})
            continue
        found.extend(scan_source(text, str(file)))
    return found


def runtime_discover(module_name: str) -> list[dict[str, object]]:
    """Import ``module_name`` and list wrappers. Importing may run module code."""
    module = importlib.import_module(module_name)
    found: list[dict[str, object]] = []
    for name, value in vars(module).items():
        contracts = getattr(value, "__contractkit_contracts__", None)
        invariants = getattr(value, "__contractkit_invariants__", None)
        class_invariants = getattr(value, "__contractkit_class_invariants__", None)
        if contracts:
            found.append({"callable": name, "declared": len(tuple(contracts)), "runtime": True})
        if invariants or class_invariants:
            found.append({"callable": name, "invariants": len(tuple(invariants or ())) + len(tuple(class_invariants or ())), "runtime": True})
    return found


def _declaration(
    node: ast.AST,
    text: str,
    filename: str,
    name: str,
    unresolved: bool,
    parameters: list[str],
    signature: str,
    docstring: str,
    owner: ast.ClassDef | None,
    bases: list[str],
    decorator: ast.AST,
) -> dict[str, object]:
    source = "" if decorator is node else ast.get_source_segment(text, decorator) or ""
    return {
        "callable": getattr(node, "name", ""),
        "kind": type(node).__name__,
        "decorator": name,
        "unresolved": unresolved,
        "line": getattr(decorator, "lineno", getattr(node, "lineno", 0)),
        "file": filename,
        "source": source,
        "predicate": "" if decorator is node else _predicate_text(text, decorator),
        "identifier": "" if decorator is node else _keyword_text(decorator),
        "description": "" if decorator is node else _keyword_text(decorator, "description"),
        "when": "" if decorator is node else _keyword_expression(text, decorator, "when"),
        "capture_name": _capture_name(decorator) if name == "capture" else "",
        "signature": signature,
        "docstring": docstring,
        "parameters": parameters,
        "strengthen": False if decorator is node else _keyword_bool(decorator, "strengthen"),
        "owner": "" if owner is None else owner.name,
        "bases": bases,
    }


def _enclosing_class(node: ast.AST, classes: list[ast.ClassDef]) -> ast.ClassDef | None:
    if isinstance(node, ast.ClassDef):
        return None
    match: ast.ClassDef | None = None
    lineno = getattr(node, "lineno", 0)
    for cls in classes:
        end = getattr(cls, "end_lineno", None) or cls.lineno
        if cls.lineno <= lineno <= end and (match is None or cls.lineno >= match.lineno):
            match = cls
    return match


def _base_names(node: ast.ClassDef | None) -> list[str]:
    if node is None:
        return []
    names: list[str] = []
    for base in node.bases:
        if isinstance(base, ast.Name):
            names.append(base.id)
        else:
            names.append(ast.unparse(base))
    return names


def _decorator_name(decorator: ast.AST) -> tuple[str | None, bool]:
    node = decorator.func if isinstance(decorator, ast.Call) else decorator
    if isinstance(node, ast.Name):
        return node.id, False
    if isinstance(node, ast.Attribute):
        return node.attr, False
    return None, True


def _parameters(node: ast.AST) -> list[str]:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return []
    args = node.args
    names = [item.arg for item in (*args.posonlyargs, *args.args, *args.kwonlyargs)]
    if args.vararg is not None:
        names.append(args.vararg.arg)
    if args.kwarg is not None:
        names.append(args.kwarg.arg)
    return names


def _predicate_text(text: str, decorator: ast.AST) -> str:
    if isinstance(decorator, ast.Call) and decorator.args:
        return ast.get_source_segment(text, decorator.args[0]) or ""
    return ""


def _keyword_text(decorator: ast.AST, name: str = "identifier") -> str:
    if not isinstance(decorator, ast.Call):
        return ""
    for keyword in decorator.keywords:
        if keyword.arg == name and isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
            return keyword.value.value
    return ""


def _keyword_expression(text: str, decorator: ast.AST, name: str) -> str:
    if not isinstance(decorator, ast.Call):
        return ""
    for keyword in decorator.keywords:
        if keyword.arg == name:
            return ast.get_source_segment(text, keyword.value) or ""
    return ""


def _keyword_bool(decorator: ast.AST, name: str) -> bool:
    if not isinstance(decorator, ast.Call):
        return False
    for keyword in decorator.keywords:
        if keyword.arg == name and isinstance(keyword.value, ast.Constant):
            return bool(keyword.value.value)
    return False


def _capture_name(decorator: ast.AST) -> str:
    if isinstance(decorator, ast.Call) and decorator.args and isinstance(decorator.args[0], ast.Constant) and isinstance(decorator.args[0].value, str):
        return decorator.args[0].value
    return ""
