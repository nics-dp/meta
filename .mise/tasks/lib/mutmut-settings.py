#!/usr/bin/env python3
"""Write py:mutate's mutmut settings into its copy of a project's pyproject.toml.

    mutmut-settings.py <pyproject.toml> <tests> <file>...

What the project sets in a [tool.mutmut] of its own stays, such as
disable_mutation_types, except for the settings below.
"""
import importlib.util
import json
import re
import sys
import tomllib
from pathlib import Path

path, tests, files = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
# TOML takes a table once, so the project's own is kept under another name.
HEADER = re.compile(r"""^[ \t]*\[[ \t]*(["']?)tool\1[ \t]*\.[ \t]*(["']?)mutmut\2[ \t]*\]""", re.M)
text = HEADER.sub("[tool.mutmut-project]", path.read_text(encoding="utf-8"))
settings = tomllib.loads(text).get("tool", {}).get("mutmut-project", {}) | {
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
# JSON writes strings, numbers, booleans and lists the way TOML does.
rows = "".join(f"{key} = {json.dumps(value)}\n" for key, value in settings.items())
path.write_text(f"{text.rstrip()}\n\n[tool.mutmut]\n{rows}", encoding="utf-8")
