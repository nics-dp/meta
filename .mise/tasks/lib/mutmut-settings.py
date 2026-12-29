#!/usr/bin/env python3
"""Write py:mutate's mutmut settings into its copy of a project's pyproject.toml.

    mutmut-settings.py <pyproject.toml> <tests> <file>...

Of the settings a project has for mutmut itself, only those in KEPT count here.
The others would change which mutants exist or how they are judged behind
mutmut-sites.py's back (do_not_mutate, type_check_command).
"""
import importlib.util
import json
import sys
import tomllib
from pathlib import Path

KEPT = ("disable_mutation_types", "pytest_add_cli_args")


def toml(value):
    if isinstance(value, dict):
        return "{" + ", ".join(f"{toml(key)} = {toml(item)}" for key, item in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(map(toml, value)) + "]"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
    if isinstance(value, bool):
        return str(value).lower()
    return value.isoformat() if hasattr(value, "isoformat") else repr(value)


path, tests, files = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
text = path.read_text(encoding="utf-8")
project = tomllib.loads(text)
tools = project.setdefault("tool", {})
own = tools.get("mutmut", {})
for key in sorted(own.keys() - set(KEPT)):
    print(f"py:mutate: does not use the project's own mutmut setting {key}", file=sys.stderr)
settings = {key: own[key] for key in KEPT if key in own} | {
    "source_paths": ["."],
    # A process a test starts in the mutants directory reads these settings again
    # from there, where this must still not name the directory it is in.
    "mutants_dir": "../mutants/tree",
    "process_isolation": "forkserver",
    "forkserver_warmup": "none",
    "timeout_constant": 4,
    "pytest_add_cli_args_test_selection": [tests],
    "only_mutate": files,
}
if importlib.util.find_spec("pytest_benchmark"):
    # A benchmark repeats itself for seconds, for every mutant of what it calls.
    # Run once it misses only the mutants a rare random draw would show.
    settings["pytest_add_cli_args"] = [*settings.get("pytest_add_cli_args", []), "--benchmark-disable"]

rows = "".join(f"{key} = {toml(value)}\n" for key, value in settings.items())
result = f"{text.rstrip()}\n\n[tool.mutmut]\n{rows}"
try:
    tomllib.loads(result)
except tomllib.TOMLDecodeError:
    # TOML takes a table once, however it is spelled, and the project has one.
    tools["mutmut"] = settings
    result = "".join(f"{toml(key)} = {toml(value)}\n" for key, value in project.items())
path.write_text(result, encoding="utf-8")
