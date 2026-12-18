"""Command-line interface: ``opsbench <command>``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from opsbench import __version__
from opsbench.core import META_FILE, TASK_FILE
from opsbench.harness import format_summary, run_instance, summarise, write_workspace
from opsbench.registry import FAMILIES, get_family
from opsbench.report import build_report, format_instance_detail, format_plan, format_report, instance_detail, plan
from opsbench.splits import SPLITS, iter_instances, make_instance, manifest, secret_commitment


def _read_secret(path: str | None) -> bytes | None:
    if path is None:
        return None
    secret = Path(path).read_bytes().strip()
    if len(secret) < 32:
        raise SystemExit("the secret file must hold at least 32 bytes")
    return secret


def _parse_instance_id(instance_id: str) -> tuple[str, str, int]:
    try:
        family, split, index = instance_id.rsplit("-", 2)
        return family, split, int(index)
    except ValueError:
        raise SystemExit(f"bad instance id {instance_id!r}; expected <family>-<split>-<NNN>") from None


def cmd_list(_: argparse.Namespace) -> int:
    print(f"{'family':<22} {'category':<22} summary")
    for f in FAMILIES:
        print(f"{f.id:<22} {f.category:<22} {f.summary}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    family, split, index = _parse_instance_id(args.instance_id)
    instance = make_instance(family, split, index, _read_secret(args.secret_file))
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        write_workspace(instance, out)
        print(f"wrote workspace for {instance.instance_id} to {out}")
    else:
        print(instance.prompt)
        print("files:", ", ".join(sorted(instance.files)))
    if args.truth:
        print(json.dumps(instance.truth, indent=2, sort_keys=True, ensure_ascii=False))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    command = args.agent.replace("{python}", sys.executable)
    instances = list(iter_instances(args.split, args.family or None, args.per_family, _read_secret(args.secret_file)))
    out = Path(args.out) if args.out else None
    sink = None
    if out:
        out.mkdir(parents=True, exist_ok=True)
        # Written as each instance finishes, so an interrupted run keeps what it graded.
        sink = (out / "results.jsonl").open("w", encoding="utf-8")
    results = []
    try:
        for k, inst in enumerate(instances, 1):
            result = run_instance(
                inst,
                command,
                args.timeout,
                args.pass_env,
                log_dir=out / "logs" if out else None,
                answer_dir=out / "answers" if out else None,
            )
            results.append(result)
            if sink is not None:
                sink.write(json.dumps(result.to_dict(), sort_keys=True, ensure_ascii=False) + "\n")
                sink.flush()
            flag = "PASS" if result.passed else ("ERR " if result.error else "    ")
            print(f"[{k:>3}/{len(instances)}] {flag} {result.score:6.3f}  {inst.instance_id}", flush=True)
    finally:
        if sink is not None:
            sink.close()
    summary = summarise(results)
    print()
    print(format_summary(summary))
    if out:
        (out / "summary.json").write_text(json.dumps({"agent": args.agent, "split": args.split, **summary}, indent=2) + "\n")
        print(f"\nresults written to {out}")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    instances = iter_instances(args.split, args.family or None, args.per_family, _read_secret(args.secret_file))
    p = plan(instances)
    print(json.dumps(p, indent=2) if args.json else format_plan(p))
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    results_dir = Path(args.results_dir)
    try:
        if args.instance:
            detail = instance_detail(results_dir, args.instance)
            workspace = None
            if args.workspace:
                family, split, index = _parse_instance_id(args.instance)
                if split != "public":
                    raise SystemExit("--workspace only works for public-split instances")
                out = Path(args.workspace)
                out.mkdir(parents=True, exist_ok=True)
                write_workspace(make_instance(family, split, index), out)
                workspace = str(out)
            if args.json:
                print(json.dumps({**detail, "workspace": workspace}, indent=2, ensure_ascii=False))
            else:
                print(format_instance_detail(detail, workspace))
        else:
            rep = build_report(results_dir)
            print(json.dumps(rep, indent=2, ensure_ascii=False) if args.json else format_report(rep, args.max_failures))
    except (FileNotFoundError, KeyError) as exc:
        print(f"error: {exc.args[0]}", file=sys.stderr)
        return 2
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    """Reference solver scores 1.0 everywhere, generation is deterministic, and the manifest matches."""
    secret = _read_secret(args.secret_file)
    failures = 0
    instances = []
    for inst in iter_instances(args.split, args.family or None, args.per_family, secret):
        again = make_instance(inst.family, inst.split, inst.index, secret)
        if again != inst:
            print(f"NON-DETERMINISTIC  {inst.instance_id}")
            failures += 1
        files = {k: v for k, v in inst.workspace().items() if k not in (TASK_FILE, META_FILE)}
        grade = get_family(inst.family).grade(get_family(inst.family).solve(files), inst.truth)
        if not grade.passed:
            print(f"REFERENCE FAILED   {inst.instance_id}: {grade.error or [c.name for c in grade.checks if not c.ok]}")
            failures += 1
        empty = get_family(inst.family).grade({}, inst.truth)
        if empty.score > 0.3:
            print(f"EMPTY ANSWER SCORES {empty.score:.2f} on {inst.instance_id}")
            failures += 1
        instances.append(inst)
    rows, total = manifest(instances)
    print(f"checked {len(instances)} instances; manifest digest {total}")
    if args.manifest:
        expected = Path(args.manifest).read_text().split()[0]
        if expected != total:
            print(f"MANIFEST MISMATCH: expected {expected}")
            failures += 1
        else:
            print(f"manifest matches {args.manifest}")
    print("OK" if failures == 0 else f"{failures} FAILURE(S)")
    return 1 if failures else 0


def cmd_manifest(args: argparse.Namespace) -> int:
    rows, total = manifest(iter_instances(args.split, None, args.per_family, _read_secret(args.secret_file)))
    text = f"{total}  opsbench-{args.split}\n" + "".join(f"{digest}  {iid}\n" for iid, digest in rows)
    if args.write:
        Path(args.write).write_text(text)
        print(f"wrote {args.write}")
    else:
        sys.stdout.write(text)
    return 0


def cmd_commit_secret(args: argparse.Namespace) -> int:
    secret = _read_secret(args.secret_file)
    assert secret is not None
    print(secret_commitment(secret))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="opsbench", description=__doc__)
    p.add_argument("--version", action="version", version=f"opsbench {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def split_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--split", choices=SPLITS, default="public")
        sp.add_argument("--secret-file", help="maintainer secret, required for --split hidden")
        sp.add_argument("--per-family", type=int, default=None, help="instances per family (default: whole split)")

    sp = sub.add_parser("list", help="list task families")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("show", help="print an instance or write its workspace to a folder")
    sp.add_argument("instance_id", help="e.g. three_way_match-public-004")
    sp.add_argument("--out", help="write the workspace here")
    sp.add_argument("--truth", action="store_true", help="also print the ground truth (public split only, for debugging)")
    sp.add_argument("--secret-file")
    sp.set_defaults(func=cmd_show)

    sp = sub.add_parser("run", help="run an agent command on every instance and grade it")
    sp.add_argument("--agent", required=True, help='command run inside each workspace, e.g. "{python} -m opsbench.agents.reference"')
    sp.add_argument("--family", action="append", help="limit to a family (repeatable)")
    sp.add_argument("--timeout", type=float, default=300.0, help="seconds per instance")
    sp.add_argument("--pass-env", action="append", default=[], help="environment variable to pass to the agent (repeatable)")
    sp.add_argument("--out", help="folder for results.jsonl, summary.json and agent logs")
    split_args(sp)
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("plan", help="show what a run would cover and roughly how much text the agent reads")
    sp.add_argument("--family", action="append", help="limit to a family (repeatable)")
    sp.add_argument("--json", action="store_true")
    split_args(sp)
    sp.set_defaults(func=cmd_plan)

    sp = sub.add_parser("report", help="summarise a results folder and list every failed check")
    sp.add_argument("results_dir", help="folder written by `opsbench run --out`")
    sp.add_argument("--instance", help="show one instance in detail, e.g. gst_audit-public-002")
    sp.add_argument("--workspace", help="with --instance: also write that instance's documents here (public split only)")
    sp.add_argument("--max-failures", type=int, default=30, help="failures listed in the text report (default 30)")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_report)

    sp = sub.add_parser("verify", help="check the reference solver, determinism and the manifest")
    sp.add_argument("--family", action="append")
    sp.add_argument("--manifest", help="manifest file to compare against, e.g. MANIFEST.public.sha256")
    split_args(sp)
    sp.set_defaults(func=cmd_verify)

    sp = sub.add_parser("manifest", help="print or write the per-instance SHA-256 manifest")
    sp.add_argument("--write")
    split_args(sp)
    sp.set_defaults(func=cmd_manifest)

    sp = sub.add_parser("commit-secret", help="print the public commitment for a hidden-split secret")
    sp.add_argument("--secret-file", required=True)
    sp.set_defaults(func=cmd_commit_secret)
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    raise SystemExit(args.func(args))
