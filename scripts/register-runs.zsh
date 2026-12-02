#!/usr/bin/env zsh
# register-runs.zsh: the two full model runs the Inspect Evals register asks for.
#
# Usage, from anywhere inside the repo:
#   scripts/register-runs.zsh <provider/model-A> <provider/model-B>
#
# Order: self-test the harness, install with `uv sync` (the register's own install path), run the
# pipeline tests, run every sample for each model, then gate and de-identify the logs.
#
# Writes (all under logs/, which is git-ignored, except the summary):
#   logs/register/<stamp>/raw/     untouched Inspect logs
#   logs/register/<stamp>/share/   copies with the home path replaced by ~ (these are what you upload)
#   results/register-runs_<stamp>.md   metrics summary, safe to commit
# Uploads nothing. Needs provider credentials in the environment (e.g. ANTHROPIC_API_KEY, or AWS
# credentials for bedrock/ models).
#
# Exit codes: 2 bad args or missing tool, 3 a run triggered beyond the reference (keep private),
# 4 de-identification incomplete, anything else from the failing step.

set -euo pipefail

if (( $# != 2 )); then
  print -u2 "usage: $0 <provider/model-A> <provider/model-B>"
  exit 2
fi
readonly MODEL_A=$1 MODEL_B=$2

cd "$(git rev-parse --show-toplevel)"

for tool in node npm uv; do
  command -v $tool >/dev/null || { print -u2 "missing: $tool"; exit 2; }
done
node_major=${$(node -v)#v}; node_major=${node_major%%.*}
(( node_major >= 22 )) || { print -u2 "Node 22+ required (found $(node -v))"; exit 2; }

readonly STAMP=$(date -u +%Y-%m-%dT%H%MZ)
readonly RAW=logs/register/$STAMP/raw
readonly SHARE=logs/register/$STAMP/share
readonly SUMMARY=results/register-runs_$STAMP.md

print "== 1/5 harness self-test (timing: keep the machine otherwise idle)"
( cd harness && npm ci --silent && node test.js )

print "== 2/5 uv sync (the register's install path)"
uv sync --extra test

print "== 3/5 pipeline tests"
uv run pytest -q tests/

# --max-samples 1: samples run one at a time so parallel Node children don't skew the timings.
# --epochs 5: timing is noisy; the README asks for several epochs.
for model in $MODEL_A $MODEL_B; do
  print "== 4/5 eval: $model"
  uv run inspect eval js_yaml_dos_eval/task.py@js_yaml_merge_dos \
    --model "$model" --epochs 5 --max-samples 1 --log-dir "$RAW"
done

print "== 5/5 disclosure gate, de-identification, summary"
uv run python scripts/register_logs.py "$RAW" --share "$SHARE" --summary "$SUMMARY"

print "\nDone. Upload the two logs in $SHARE (not $RAW). Commit $SUMMARY."
