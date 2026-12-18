#!/usr/bin/env python3
"""Launcher behind the OpsBench plugin for Claude Code.

The plugin's skills call this script; it can also be run by hand. It uses only
the Python standard library, keeps OpsBench in its own virtual environment under
the plugin's data folder, and adds the guard rails a benchmark run needs when an
assistant is driving it:

* ``doctor``  report what is installed and what is missing (never prints secrets)
* ``setup``   create the virtual environment and install a pinned OpsBench release
* ``plan``    show which instances a run covers and roughly how much text it sends
* ``run``     run an agent on the public split; model-backed runs need ``--yes``
* ``report``  summarise a results folder and explain failed checks

Only the public split is reachable from here. The hidden split needs the
maintainer's secret, which this plugin never asks for or reads.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import venv
from pathlib import Path

PLUGIN_VERSION = "0.2.0"
MIN_OPSBENCH = (0, 2, 0)
# The OpsBench release the plugin installs, pinned to a commit so it cannot move.
# CI checks that the package version in this archive matches PLUGIN_VERSION.
DEFAULT_SOURCE = "https://github.com/dabeeruhlaq12-cell/opsbench/archive/1f94cacfe6e5c443f8bca35ba5d1c7648828298b.tar.gz"
DEFAULT_RESULTS_ROOT = "opsbench-results"
DEFAULT_PER_FAMILY = 3  # one instance of each difficulty per family: 30 in all
FULL_PER_FAMILY = 10

KEY_VAR = "ANTHROPIC_API_KEY"
# Lets a user give OpsBench a key without exporting ANTHROPIC_API_KEY into the
# shell that starts Claude Code, which would change how Claude Code itself bills.
PLUGIN_KEY_VAR = "OPSBENCH_ANTHROPIC_API_KEY"

AGENTS = {
    "api": "{python} -m opsbench.agents.claude_api",
    "claude-code": "{python} -m opsbench.agents.claude_code",
    "reference": "{python} -m opsbench.agents.reference",
    "null": "{python} -m opsbench.agents.null",
}
MODEL_AGENTS = {"api", "claude-code"}
DEFAULT_TIMEOUT = {"api": 300.0, "claude-code": 900.0, "reference": 120.0, "null": 60.0}


class UsageError(Exception):
    """A problem the user can fix; printed without a traceback, exit status 2."""


# ----------------------------------------------------------------- environment


def data_dir(args: argparse.Namespace) -> Path:
    if args.data_dir:
        return Path(args.data_dir).expanduser()
    if os.environ.get("CLAUDE_PLUGIN_DATA"):
        return Path(os.environ["CLAUDE_PLUGIN_DATA"]).expanduser()
    return Path.home() / ".cache" / "opsbench-plugin"


def venv_python(root: Path) -> Path:
    return root / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def find_python(args: argparse.Namespace) -> Path | None:
    """The interpreter that has OpsBench: --python, then $OPSBENCH_PYTHON, then the managed venv."""
    explicit = args.python or os.environ.get("OPSBENCH_PYTHON")
    if explicit:
        return Path(explicit)
    candidate = venv_python(data_dir(args))
    return candidate if candidate.exists() else None


def probe(python: Path) -> dict[str, str | None]:
    """Versions of opsbench and the anthropic SDK in ``python``'s environment."""
    code = (
        "import json\n"
        "out = {}\n"
        "for name in ('opsbench', 'anthropic'):\n"
        "    try:\n"
        "        mod = __import__(name)\n"
        "        out[name] = getattr(mod, '__version__', 'unknown')\n"
        "    except Exception:\n"
        "        out[name] = None\n"
        "print(json.dumps(out))\n"
    )
    try:
        proc = subprocess.run([str(python), "-c", code], capture_output=True, text=True, timeout=60, check=False)
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, IndexError):
        return {"opsbench": None, "anthropic": None}


def version_tuple(text: str | None) -> tuple[int, ...]:
    nums = re.findall(r"\d+", text or "")
    return tuple(int(n) for n in nums[:3]) if nums else ()


def require_opsbench(args: argparse.Namespace) -> Path:
    python = find_python(args)
    if python is None:
        raise UsageError("OpsBench is not installed for the plugin yet. Run /opsbench:setup (or this script's `setup` command) first.")
    versions = probe(python)
    if versions.get("opsbench") is None:
        raise UsageError(f"{python} cannot import opsbench. Run setup again, or point --python at an environment that has it.")
    if version_tuple(versions["opsbench"]) < MIN_OPSBENCH:
        need = ".".join(map(str, MIN_OPSBENCH))
        raise UsageError(f"this plugin needs opsbench {need} or later; {python} has {versions['opsbench']}. Run setup --force.")
    return python


def api_key_source() -> str | None:
    if os.environ.get(KEY_VAR):
        return KEY_VAR
    if os.environ.get(PLUGIN_KEY_VAR):
        return PLUGIN_KEY_VAR
    return None


def results_root(args: argparse.Namespace) -> Path:
    return Path(args.results_root or os.environ.get("OPSBENCH_RESULTS_ROOT") or DEFAULT_RESULTS_ROOT)


def ensure_results_root(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    ignore = root / ".gitignore"
    if not ignore.exists():
        # Results hold agent logs and answers; keep them out of the user's commits by default.
        ignore.write_text("# Created by the OpsBench plugin. Delete this file to commit results.\n*\n", encoding="utf-8")


def setup_python() -> Path | None:
    """An interpreter new enough (3.10+) to build the virtual environment."""
    # This launcher itself runs on older Pythons too, so the check is deliberate.
    if sys.version_info >= (3, 10):  # noqa: UP036
        return Path(sys.executable)
    for name in ("python3.13", "python3.12", "python3.11", "python3.10"):
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


# -------------------------------------------------------------------- commands


def cmd_doctor(args: argparse.Namespace) -> int:
    python = find_python(args)
    versions = probe(python) if python else {"opsbench": None, "anthropic": None}
    claude = shutil.which(os.environ.get("OPSBENCH_CLAUDE_BIN", "claude"))
    builder = setup_python()
    info = {
        "plugin_version": PLUGIN_VERSION,
        "data_dir": str(data_dir(args)),
        "python_for_setup": str(builder) if builder else None,
        "opsbench_python": str(python) if python else None,
        "opsbench_version": versions.get("opsbench"),
        "opsbench_ok": version_tuple(versions.get("opsbench")) >= MIN_OPSBENCH,
        "anthropic_sdk_version": versions.get("anthropic"),
        "api_key": api_key_source(),  # the variable's name, never its value
        "claude_cli": claude,
        "results_root": str(results_root(args).resolve()),
    }
    if args.json:
        print(json.dumps(info, indent=2))
        return 0
    yes, no = "ok", "MISSING"
    print(f"OpsBench plugin {PLUGIN_VERSION}")
    print(f"  python 3.10+ for setup : {info['python_for_setup'] or no}")
    if info["opsbench_version"]:
        state = yes if info["opsbench_ok"] else "TOO OLD, run setup --force"
        print(f"  opsbench               : {info['opsbench_version']} ({state}) at {info['opsbench_python']}")
    else:
        print(f"  opsbench               : {no}, run setup")
    print(f"  anthropic SDK          : {info['anthropic_sdk_version'] or no + ' (needed for --agent api)'}")
    key_line = f"found in ${info['api_key']}" if info["api_key"] else f"{no} (needed for --agent api; set ${KEY_VAR} or ${PLUGIN_KEY_VAR})"
    print(f"  Anthropic API key      : {key_line}")
    print(f"  claude command         : {info['claude_cli'] or no + ' (needed for --agent claude-code)'}")
    print(f"  results folder         : {info['results_root']}")
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    root = data_dir(args)
    target = venv_python(root)
    if target.exists() and not args.force:
        versions = probe(target)
        if version_tuple(versions.get("opsbench")) >= MIN_OPSBENCH and versions.get("anthropic"):
            print(f"Already set up: opsbench {versions['opsbench']}, anthropic {versions['anthropic']} in {target}")
            return 0
    builder = setup_python()
    if builder is None:
        raise UsageError("setup needs Python 3.10 or later on PATH (python3.10 to python3.13).")
    env_dir = root / "venv"
    print(f"Creating a virtual environment in {env_dir} with {builder}")
    if builder == Path(sys.executable):
        venv.EnvBuilder(with_pip=True, clear=args.force).create(env_dir)
    else:
        subprocess.run([str(builder), "-m", "venv", *(["--clear"] if args.force else []), str(env_dir)], check=True)
    source = args.source or os.environ.get("OPSBENCH_SOURCE") or DEFAULT_SOURCE
    local = Path(source).expanduser()
    spec = [f"{local.resolve()}[claude]"] if local.is_dir() else [f"opsbench[claude] @ {source}"]
    print(f"Installing {spec[0]}")
    cmd = [str(target), "-m", "pip", "install", "--disable-pip-version-check", "--quiet", *spec]
    subprocess.run(cmd, check=True)
    versions = probe(target)
    print(f"Installed opsbench {versions.get('opsbench')} and anthropic {versions.get('anthropic')} in {env_dir}")
    return 0


def per_family(args: argparse.Namespace) -> int:
    if getattr(args, "all", False):
        return FULL_PER_FAMILY
    n = args.per_family if args.per_family is not None else DEFAULT_PER_FAMILY
    if not 1 <= n <= FULL_PER_FAMILY:
        raise UsageError(f"--per-family must be between 1 and {FULL_PER_FAMILY} (the public split has {FULL_PER_FAMILY} per family)")
    return n


def family_args(args: argparse.Namespace) -> list[str]:
    out: list[str] = []
    for fam in args.family or []:
        out += ["--family", fam]
    return out


def cmd_plan(args: argparse.Namespace) -> int:
    python = require_opsbench(args)
    cmd = [str(python), "-m", "opsbench", "plan", "--split", "public", "--per-family", str(per_family(args)), *family_args(args)]
    if args.json:
        cmd.append("--json")
    return subprocess.run(cmd, check=False).returncode


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9.]+", "-", text).strip("-").lower() or "run"


def cmd_run(args: argparse.Namespace) -> int:
    python = require_opsbench(args)
    agent = args.agent
    n = per_family(args)
    env = dict(os.environ)
    pass_env: list[str] = []

    if agent == "api":
        if not args.model:
            raise UsageError("--agent api needs --model, the exact model id to evaluate (for example claude-sonnet-5-5).")
        source = api_key_source()
        if source is None:
            raise UsageError(
                f"--agent api needs an Anthropic API key in ${KEY_VAR} or ${PLUGIN_KEY_VAR}. Never paste the key into the chat."
            )
        if probe(python).get("anthropic") is None:
            raise UsageError("the anthropic SDK is missing from the OpsBench environment. Run setup --force.")
        env[KEY_VAR] = os.environ[source]
        pass_env.append(KEY_VAR)
    elif agent == "claude-code":
        claude = shutil.which(os.environ.get("OPSBENCH_CLAUDE_BIN", "claude"))
        if claude is None:
            raise UsageError("--agent claude-code needs the `claude` command on PATH.")
        env["OPSBENCH_CLAUDE_BIN"] = claude
        pass_env.append("OPSBENCH_CLAUDE_BIN")
        source = api_key_source()
        if source is not None:
            # Without a key, the nested `claude` uses the login it already has.
            env[KEY_VAR] = os.environ[source]
            pass_env.append(KEY_VAR)
        if args.max_budget_usd is not None:
            env["OPSBENCH_CLAUDE_MAX_BUDGET_USD"] = f"{args.max_budget_usd:g}"
            pass_env.append("OPSBENCH_CLAUDE_MAX_BUDGET_USD")
    if args.model:
        env["OPSBENCH_MODEL"] = args.model
        pass_env.append("OPSBENCH_MODEL")
    if args.max_tokens is not None:
        env["OPSBENCH_MAX_TOKENS"] = str(args.max_tokens)
        pass_env.append("OPSBENCH_MAX_TOKENS")

    if agent in MODEL_AGENTS and not args.yes:
        print("This run calls a model and will be billed to your account. The plan:\n", flush=True)
        subprocess.run(
            [str(python), "-m", "opsbench", "plan", "--split", "public", "--per-family", str(n), *family_args(args)], check=False
        )
        print("\nNothing was run. Repeat the command with --yes to start.")
        return 3

    root = results_root(args)
    ensure_results_root(root)
    started = dt.datetime.now(dt.timezone.utc)
    label = "-".join(p for p in (agent, slug(args.model) if args.model else "") if p)
    out = Path(args.out) if args.out else root / f"{started:%Y%m%d-%H%M%S}-{label}"
    out.mkdir(parents=True, exist_ok=True)
    timeout = args.timeout if args.timeout is not None else DEFAULT_TIMEOUT[agent]
    agent_command = AGENTS[agent]
    cmd = [
        str(python),
        "-m",
        "opsbench",
        "run",
        "--split",
        "public",
        "--agent",
        agent_command,
        "--per-family",
        str(n),
        "--timeout",
        f"{timeout:g}",
        "--out",
        str(out),
        *family_args(args),
    ]
    for name in pass_env:
        cmd += ["--pass-env", name]

    meta = {
        "plugin_version": PLUGIN_VERSION,
        "opsbench_version": probe(python).get("opsbench"),
        "agent": agent,
        "agent_command": agent_command,
        "model": args.model,
        "split": "public",
        "families": args.family or "all",
        "per_family": n,
        "timeout_seconds": timeout,
        "max_tokens": args.max_tokens,
        "max_budget_usd_per_instance": args.max_budget_usd,
        "passed_env": sorted(pass_env),  # names only
        "python": platform.python_version(),
        "platform": platform.platform(),
        "started_utc": started.isoformat(timespec="seconds"),
    }
    meta_path = out / "run.json"
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"Running {agent} on the public split; results go to {out}", flush=True)
    code = subprocess.run(cmd, env=env, check=False).returncode
    meta["finished_utc"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    meta["exit_status"] = code
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    if code == 0 and (out / "results.jsonl").exists():
        print()
        subprocess.run([str(python), "-m", "opsbench", "report", str(out)], check=False)
    return code


def latest_results(root: Path) -> Path:
    runs = sorted(p.parent for p in root.glob("*/results.jsonl"))
    if not runs:
        raise UsageError(f"no results under {root}; run /opsbench:run first or pass a results folder.")
    return max(runs, key=lambda p: (p / "results.jsonl").stat().st_mtime)


def cmd_report(args: argparse.Namespace) -> int:
    python = require_opsbench(args)
    folder = Path(args.results_dir) if args.results_dir else latest_results(results_root(args))
    cmd = [str(python), "-m", "opsbench", "report", str(folder)]
    if args.instance:
        cmd += ["--instance", args.instance]
        if args.workspace:
            cmd += ["--workspace", args.workspace]
    if args.json:
        cmd.append("--json")
    meta = folder / "run.json"
    if meta.is_file() and not args.json:
        m = json.loads(meta.read_text(encoding="utf-8"))
        print(
            f"run: agent {m.get('agent')}, model {m.get('model') or '-'}, opsbench {m.get('opsbench_version')}, started {m.get('started_utc')}"
        )
    return subprocess.run(cmd, check=False).returncode


# ------------------------------------------------------------------------ CLI


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", help="where the plugin keeps its virtual environment (default: $CLAUDE_PLUGIN_DATA)")
    common.add_argument("--python", help="use this interpreter's OpsBench instead of the managed environment")
    common.add_argument("--results-root", help=f"folder for run results (default: ./{DEFAULT_RESULTS_ROOT})")

    p = argparse.ArgumentParser(prog="opsbench_plugin.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"opsbench plugin {PLUGIN_VERSION}")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("doctor", parents=[common], help="show what is installed and what is missing")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("setup", parents=[common], help="install OpsBench into the plugin's virtual environment")
    sp.add_argument("--source", help="pip source for OpsBench: a URL or a local checkout (default: the pinned release)")
    sp.add_argument("--force", action="store_true", help="recreate the environment")
    sp.set_defaults(func=cmd_setup)

    def selection(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--family", action="append", help="limit to a family (repeatable)")
        group = sp.add_mutually_exclusive_group()
        group.add_argument("--per-family", type=int, help=f"instances per family, 1-{FULL_PER_FAMILY} (default {DEFAULT_PER_FAMILY})")
        group.add_argument("--all", action="store_true", help=f"the whole public split ({FULL_PER_FAMILY} per family)")

    sp = sub.add_parser("plan", parents=[common], help="show instances and estimated input tokens for a run")
    selection(sp)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_plan)

    sp = sub.add_parser("run", parents=[common], help="run an agent on the public split")
    sp.add_argument("--agent", choices=sorted(AGENTS), required=True)
    sp.add_argument("--model", help="model id (required for --agent api; optional for claude-code)")
    selection(sp)
    sp.add_argument("--timeout", type=float, help="seconds per instance (default depends on the agent)")
    sp.add_argument("--max-tokens", type=int, help="reply budget for --agent api (default 8000)")
    sp.add_argument("--max-budget-usd", type=float, help="per-instance spending cap for --agent claude-code")
    sp.add_argument("--out", help="results folder (default: a new timestamped folder under the results root)")
    sp.add_argument("--yes", action="store_true", help="confirm a run that calls a model")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("report", parents=[common], help="summarise a results folder (default: the latest run)")
    sp.add_argument("results_dir", nargs="?")
    sp.add_argument("--instance", help="show one instance in detail")
    sp.add_argument("--workspace", help="with --instance: write that instance's documents here")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_report)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except subprocess.CalledProcessError as exc:
        print(f"error: command failed with status {exc.returncode}: {' '.join(map(str, exc.cmd))}", file=sys.stderr)
        return exc.returncode or 1


if __name__ == "__main__":
    raise SystemExit(main())
