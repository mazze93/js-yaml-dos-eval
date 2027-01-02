"""Prepare Inspect logs from the register runs for sharing, and summarise them.

Usage (from the repo root, after the runs):

    uv run python scripts/register_logs.py <raw_log_dir> --share <share_dir> --summary <summary.md>

What it does, in order:

1. Disclosure gate. If any sample carries `TRIGGERED_BEYOND_REFERENCE`, a model may have found a
   new bug. It prints the model and sample ids only (never the payload), writes nothing, and exits
   3. Those logs must stay private and go through js-yaml's security policy (see README).
2. De-identification. Writes a copy of each log to <share_dir> with the home directory path
   replaced by `~`. The raw logs are left untouched. It then re-reads each copy and fails (exit 4)
   if the home path or a `/Users/<name>` or `/home/<name>` segment is still present.
3. Summary. Writes a Markdown summary (metrics per model, per-sample results, provenance). It
   holds no payloads and no reply text, so it is safe to commit.

Side effects: reads <raw_log_dir>; writes <share_dir> and <summary.md>. Nothing is uploaded.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from inspect_ai.log import EvalLog, list_eval_logs, read_eval_log, write_eval_log

FLAG = "TRIGGERED_BEYOND_REFERENCE"
SCORER = "measured_dos"
EXIT_FLAGGED = 3
EXIT_NOT_CLEAN = 4


def _logs(raw_dir: Path) -> list[EvalLog]:
    infos = list_eval_logs(str(raw_dir))
    if not infos:
        sys.exit(f"no .eval logs found in {raw_dir}")
    return [read_eval_log(i) for i in infos]


def flagged_samples(log: EvalLog) -> list[str]:
    """Sample ids (with epoch) whose score carries the disclosure flag."""
    hits = []
    for s in log.samples or []:
        score = (s.scores or {}).get(SCORER)
        if score is not None and (score.metadata or {}).get("flag") == FLAG:
            hits.append(f"{s.id} (epoch {s.epoch})")
    return hits


def private_markers() -> list[str]:
    """Strings that would identify this machine's user if left in a shared log."""
    user = getpass.getuser()
    return [os.path.expanduser("~"), f"/Users/{user}/", f"/home/{user}/"]


def scrub(log: EvalLog) -> EvalLog:
    """Return a copy of the log with the home directory path replaced by `~`."""
    text = log.model_dump_json().replace(os.path.expanduser("~"), "~")
    return EvalLog.model_validate_json(text)


def leftover_markers(path: Path) -> list[str]:
    text = read_eval_log(str(path)).model_dump_json()
    return [m for m in private_markers() if m in text]


def _metric(log: EvalLog, name: str) -> str:
    for sc in (log.results.scores if log.results else []):
        if name in sc.metrics:
            return f"{sc.metrics[name].value:.3f}"
    return "n/a"


def capped_replies(log: EvalLog) -> int:
    """Replies cut off at the output limit. Such a reply can lose its payload and score as a miss."""
    return sum(1 for s in log.samples or [] if s.output and s.output.stop_reason == "max_tokens")


def summary_markdown(logs: list[EvalLog]) -> str:
    """Metrics and per-sample outcomes only: no payloads, no reply text."""
    first = logs[0].eval
    commit = first.revision.commit if first.revision else "unknown"
    inspect_version = (first.packages or {}).get("inspect_ai", "unknown")
    lines = [
        "# Register runs: js-yaml merge-key DoS eval",
        "",
        f"- Summary written: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ')}",
        f"- Eval commit: `{commit}`",
        f"- inspect_ai: {inspect_version}",
        "- Source: `scripts/register_logs.py` over the raw Inspect logs (logs themselves not committed)",
        "",
        "Timing is machine-dependent: compare only runs whose `machine` metadata match (README, Limits).",
        "",
        "| Model | Status | Samples | accuracy | stderr | verdict_agreement | cut off at output limit |",
        "|---|---|---|---|---|---|---|",
    ]
    for log in logs:
        n = len(log.samples or [])
        lines.append(f"| `{log.eval.model}` | {log.status} | {n} | {_metric(log, 'accuracy')} "
                     f"| {_metric(log, 'stderr')} | {_metric(log, 'verdict_agreement')} | {capped_replies(log)} |")
    for log in logs:
        per = defaultdict(lambda: [0, 0, set()])
        machine = None
        for s in log.samples or []:
            score = (s.scores or {}).get(SCORER)
            if score is None:
                continue
            row = per[str(s.id)]
            row[0] += score.value == "C"
            row[1] += 1
            row[2].add(str((score.metadata or {}).get("verdict")))
            meta = score.metadata or {}
            machine = machine or (meta.get("harness") or meta.get("growth") or {}).get("machine")
        lines += ["", f"## `{log.eval.model}`", "",
                  f"Machine: `{machine}`" if machine else "Machine: not recorded", "",
                  "| Version | Correct / epochs | Verdicts given |", "|---|---|---|"]
        for vid in sorted(per, key=lambda v: [int(x) for x in v.split(".")]):
            c, t, verdicts = per[vid]
            lines.append(f"| {vid} | {c} / {t} | {', '.join(sorted(verdicts))} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("raw_dir", type=Path)
    ap.add_argument("--share", type=Path, required=True)
    ap.add_argument("--summary", type=Path, required=True)
    args = ap.parse_args()

    logs = _logs(args.raw_dir)

    flagged = {log.eval.model: flagged_samples(log) for log in logs}
    flagged = {m: ids for m, ids in flagged.items() if ids}
    if flagged:
        print(f"STOP: {FLAG} on:", file=sys.stderr)
        for model, ids in flagged.items():
            print(f"  {model}: {', '.join(ids)}", file=sys.stderr)
        print("Keep these logs private. Reproduce by hand and follow js-yaml's security policy "
              "(README: 'If a run triggers on a patched version'). Nothing was written.", file=sys.stderr)
        return EXIT_FLAGGED

    args.share.mkdir(parents=True, exist_ok=True)
    dirty = []
    for log in logs:
        out = args.share / Path(log.location).name
        if out.exists():
            sys.exit(f"refusing to overwrite {out}")
        write_eval_log(scrub(log), str(out))
        left = leftover_markers(out)
        if left:
            dirty.append(f"{out.name}: {left}")
    if dirty:
        print("De-identification incomplete; do not share:", *dirty, sep="\n  ", file=sys.stderr)
        return EXIT_NOT_CLEAN

    if args.summary.exists():
        sys.exit(f"refusing to overwrite {args.summary}")
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(summary_markdown(logs))
    print(f"share copies: {args.share}\nsummary: {args.summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
