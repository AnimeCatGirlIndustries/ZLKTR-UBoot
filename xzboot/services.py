"""The services project's own tools: its packager, and its writers against the running machine."""
import json
import os
import subprocess
from pathlib import Path

from .contract import require
from .emulator import guarded, runner

# The services checkout the run file names; set from it before any tool is run (Run.select).
PROJECT = None
# A tool's guard, in seconds of the machine's clock: a whole slot or loader copy written and
# read back is far inside it; the system volume is not, and names its own.
TOOL_SECONDS = 600
VOLUME_SECONDS = 3000


def xs(*args):
    """An `xs` command's JSON answer."""
    done = subprocess.run([str(PROJECT / ".venv/bin/xs"), *map(str, args)], capture_output=True, text=True)
    require(done.returncode == 0, done.stderr.strip() or done.stdout.strip())
    return json.loads(done.stdout)


def sources():
    """The services project's Python sources by path: what a suite's result also depends on."""
    return sorted((PROJECT / "src/zlktr_services").rglob("*.py")) + sorted((PROJECT / "tests/emulator").glob("*.py"))


def argv(port, tool, operation, path, out, *options):
    """A services runner (tests/emulator/TOOL.py) as a command."""
    return [str(PROJECT / ".venv/bin/python"), "-u", str(PROJECT / f"tests/emulator/{tool}.py"), "--port", str(port), "--out", str(out),
            *options, operation, str(path)]


def started(command, out):
    """A services runner for a with block. What it says goes to the log beside `out`; its records go to a store of
    the case's own, `xs-store` beside `out`, never to the machine's store, which holds the unit's."""
    store = Path(out).parent / "xs-store"
    store.mkdir(parents=True, exist_ok=True)               # made here: xs refuses a store that does not exist
    return runner(command, Path(out).with_suffix(".log"), cwd=PROJECT, env=dict(os.environ, XS_STORE=str(store)))


def run(port, tool, operation, path, out, *options, timeout=TOOL_SECONDS, cut=None):
    """A services runner run to its end: what it wrote to `out`. With `cut`, a write that is not
    to end well: it is ended with its connection once `cut()` is true, and its status is returned."""
    what = f"{tool} {operation}"
    with started(argv(port, tool, operation, path, out, *options), out) as tool_run:
        guarded(tool_run.process, timeout, what, stop=cut)
    if cut:
        return tool_run.process.returncode
    require(tool_run.process.returncode == 0, f"{what} failed: see {Path(out).with_suffix('.log')}")
    return json.loads(Path(out).read_text())
