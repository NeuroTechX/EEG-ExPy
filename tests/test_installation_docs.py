"""Checks that doc/getting_started/installation.rst stays usable as written.

These tests only parse files, so they run without PsychoPy or BrainFlow.
"""
import ast
import builtins
import re
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALL_DOC = ROOT / "doc" / "getting_started" / "installation.rst"


def _test_installation_snippet() -> str:
    text = INSTALL_DOC.read_text(encoding="utf-8")
    section = text.split("**Test installation**", 1)[1]
    block = section.split(".. code-block:: python", 1)[1]
    lines = []
    for line in block.splitlines()[1:]:
        if line and not line.startswith(" "):
            break
        lines.append(line)
    return textwrap.dedent("\n".join(lines))


def _module_tree(module: str) -> ast.Module:
    path = ROOT.joinpath(*module.split("."))
    path = path / "__init__.py" if path.is_dir() else path.with_suffix(".py")
    return ast.parse(path.read_text(encoding="utf-8"))


def _module_defines(module: str, name: str) -> bool:
    for node in ast.walk(_module_tree(module)):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == name:
            return True
        if isinstance(node, ast.ImportFrom) and any(
            (a.asname or a.name) == name for a in node.names
        ):
            return True
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            return True
    return False


def test_venv_install_includes_experiment_extras():
    # The test-installation cell needs streaming (EEG) and stimpres (PsychoPy)
    # extras; a bare `pip install -e .` only installs the analysis requirements.
    text = INSTALL_DOC.read_text(encoding="utf-8")
    installs = re.findall(r"^\s*pip install -e (\S+)\s*$", text, flags=re.M)
    assert installs, "no editable pip install found in installation.rst"
    for target in installs:
        assert re.fullmatch(r"""["']?\.\[(full|streamstim)\]["']?""", target), target


def test_installation_snippet_names_are_defined():
    tree = ast.parse(_test_installation_snippet())
    defined = set(dir(builtins))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            defined.update((a.asname or a.name).split(".")[0] for a in node.names)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            defined.add(node.id)
    used = {
        n.id for n in ast.walk(tree)
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
    }
    assert used <= defined, f"undefined names: {sorted(used - defined)}"


def test_installation_snippet_imports_exist():
    tree = ast.parse(_test_installation_snippet())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module.startswith("eegnb"):
            for alias in node.names:
                assert _module_defines(node.module, alias.name), (
                    f"{node.module} has no {alias.name}"
                )


def test_installation_snippet_calls_pass_required_args():
    tree = ast.parse(_test_installation_snippet())
    origin = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module.startswith("eegnb"):
            for alias in node.names:
                origin[alias.asname or alias.name] = node.module
    for call in ast.walk(tree):
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)):
            continue
        module = origin.get(call.func.id)
        if module is None:
            continue
        defs = [
            n for n in ast.walk(_module_tree(module))
            if isinstance(n, ast.FunctionDef) and n.name == call.func.id
        ]
        if not defs:
            continue
        args = defs[0].args
        required = [a.arg for a in args.args[: len(args.args) - len(args.defaults)]]
        given = required[: len(call.args)] + [k.arg for k in call.keywords]
        missing = [a for a in required if a not in given]
        assert not missing, f"{call.func.id}() call is missing {missing}"
