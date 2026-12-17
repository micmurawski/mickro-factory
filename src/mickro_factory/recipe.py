"""Load a flow from a Python file, as `fac run` does."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from .dsl import Flow, FlowError


def load_flow(target: str) -> Flow:
    """`recipe.py` with one flow, or `recipe.py:name`. The file is executed."""
    file, _, name = target.rpartition(":") if ":" in target and not Path(target).exists() else (target, "", "")
    path = Path(file).expanduser().resolve()
    if not path.is_file():
        raise FlowError(f"No such file: {path}")
    spec = importlib.util.spec_from_file_location(f"_recipe_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise FlowError(f"Not a Python file: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    sys.path.insert(0, str(path.parent))  # As when running the file directly.
    spec.loader.exec_module(module)
    flows = {key: value for key, value in vars(module).items() if isinstance(value, Flow)}
    if name:
        if name not in flows:
            raise FlowError(f"{path.name} has no flow named {name!r}. Found: {', '.join(flows) or 'none'}")
        return flows[name]
    parts = {id(unit) for flow in flows.values() for child in flow.children() for unit in child.walk()}
    whole = {key: flow for key, flow in flows.items() if id(flow) not in parts}
    if len({id(flow) for flow in whole.values()}) != 1:
        found = ", ".join(f"{path.name}:{key}" for key in whole) or "none"
        raise FlowError(f"{path.name} must define one flow, or name it. Found: {found}")
    return next(iter(whole.values()))
