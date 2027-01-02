#!/usr/bin/env zsh
# bedrock-run.zsh: the two register model runs on Claude through Amazon Bedrock, with every log,
# trace and hash kept in your own S3 bucket so the run can be checked later.
#
# Usage, from anywhere inside the repo, in an interactive terminal:
#   scripts/bedrock-run.zsh
#
# What it does, in order. Steps 1-7 are read-only and free; nothing costs money until you press
# Enter at step 8.
#   1. Tools and git: needs aws (v2, with S3 conditional writes), node 22+, npm, uv, age, git, curl.
#      Refuses uncommitted changes to tracked files, so the results map to one commit.
#   2. AWS identity and region (your normal AWS login: AWS_PROFILE / AWS_REGION are respected).
#   3. Bedrock model ids for Claude Haiku 5.5 and Sonnet 5.5, found by listing what your account
#      can see (global inference profile first), or the two ids you set. Then their access status
#      and this account's tokens-per-minute quota: a quota of 0 stops here.
#   4. S3: lists your buckets and lets you pick one (or set BEDROCK_BUCKET). Picks a new prefix
#      js-yaml-dos-eval/bedrock-runs/<UTC stamp>_<commit>/ and refuses if anything is already there.
#      Never creates, deletes or overwrites a bucket or object: every upload is a conditional write
#      (If-None-Match: *) that S3 rejects if the key exists.
#   5. age recipients for the raw logs, with a round trip when your private key is on this Mac.
#   6. Setup and tests: uv sync --locked (with the bedrock extra), a free check that Python can use
#      the AWS login, npm ci, harness self-test, pytest.
#   7. Cost estimate from AWS's public price list (URL and publication date printed and saved).
#   8. Stops for your Enter. Ctrl-C stops with nothing spent.
#   9. Runs the eval for both models (10 samples x 5 epochs each, one call per sample-epoch).
#  10. Gate: register_logs.py checks for TRIGGERED_BEYOND_REFERENCE and de-identifies the logs.
#  11. Packs and uploads: raw logs + console log age-encrypted; de-identified logs, summary,
#      config, cost estimate and a SHA-256 manifest in the clear. If the gate flags a sample or
#      de-identification fails, only the encrypted bundle, config and manifest are uploaded.
#  12. Commits the summary and manifest to a new local branch results/bedrock-run-<stamp>, pushes
#      it and opens a draft PR (only when the gate passed and every
#      log finished).
#
# Environment (all optional):
#   BEDROCK_BUCKET=<name>         skip the bucket menu
#   BEDROCK_MODEL_A / _B=<id>     use these ids instead: Claude, OpenAI GPT or Nova 2, for example
#                                 global.openai.gpt-6-luna or global.amazon.nova-2-lite-v1:0
#   BEDROCK_AGE_RECIPIENTS=<file> age recipients file (default: your local age key, then the
#                                 LOG_AGE_RECIPIENTS repo variable, then github.com/mazze93.keys)
#   BEDROCK_PREFLIGHT_ONLY=1      stop after step 7 (no paid call); safe for a non-interactive run
#   REGISTER_EPOCHS=<n>           epochs per model (default 5, the register's number)
#
# Exit codes: 2 bad setup or refused precondition, 3 a run triggered beyond the reference (logs
# kept private, encrypted only), 4 de-identification incomplete, 5 a log did not finish cleanly
# (logs still uploaded as a record), anything else from the failing step.

set -euo pipefail
export AWS_PAGER="" PAGER=cat

# ---------------------------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------------------------

say()  { print -r -- "$*"; }
step() { print -r -- ""; print -r -- "== $*"; }
die()  { print -ru2 -- "STOP: $1"; exit ${2:-2}; }
# Run python with this repo's environment (needs step 6). -I is not used: the task module must import.
uvr()   { uv run --locked --extra test --extra bedrock "$@"; }
pyenv() { uvr python "$@"; }

cd "${0:A:h:h}"
readonly ROOT=$PWD
readonly EPOCHS=${REGISTER_EPOCHS:-5}
readonly PREFLIGHT_ONLY=${BEDROCK_PREFLIGHT_ONLY:-0}
[[ $EPOCHS == <1-> ]] || die "REGISTER_EPOCHS must be a positive integer (got '$EPOCHS')"

# ---------------------------------------------------------------------------------------------
# 1. Tools and git
# ---------------------------------------------------------------------------------------------

step "1/12 tools and git"
for tool in aws node npm uv age git curl python3; do
  command -v $tool >/dev/null || die "missing tool: $tool (brew install $tool)"
done
node_major=${$(node -v)#v}; node_major=${node_major%%.*}
(( node_major >= 22 )) || die "Node 22+ required (found $(node -v))"
aws --version 2>&1 | grep -q '^aws-cli/2\.' || die "AWS CLI v2 required (found: $(aws --version 2>&1))"
# Conditional writes are what make every upload refuse to overwrite. Older CLIs lack the flag.
aws s3api put-object help 2>/dev/null | grep -q -- '--if-none-match' \
  || die "this AWS CLI has no --if-none-match on put-object; update it: brew upgrade awscli"

git diff --quiet HEAD -- || die "tracked files have uncommitted changes; commit or stash them first"
readonly COMMIT=$(git rev-parse HEAD)
readonly SHORT=${COMMIT[1,7]}
readonly BRANCH=$(git rev-parse --abbrev-ref HEAD)
git fetch -q origin main 2>/dev/null || true
if [[ $COMMIT != $(git rev-parse origin/main 2>/dev/null || print none) ]]; then
  say "Note: HEAD ($SHORT on $BRANCH) is not origin/main; the results will name this commit."
fi
say "Commit $COMMIT ($BRANCH)"

readonly STAMP=$(date -u +%Y-%m-%dT%H%MZ)
readonly WORK=$ROOT/logs/bedrock/$STAMP
[[ -e $WORK ]] && die "$WORK already exists"
mkdir -p "$WORK"/{aws,raw,share,upload}
readonly CONSOLE=$WORK/console.log
# Everything from here on is also written to the console log, which goes into the encrypted bundle.
exec > >(tee -a "$CONSOLE") 2>&1

# ---------------------------------------------------------------------------------------------
# 2. AWS identity and region
# ---------------------------------------------------------------------------------------------

step "2/12 AWS identity and region"
aws sts get-caller-identity --output json > "$WORK/aws/identity.json" \
  || die "no working AWS login. Run 'aws login' (signs in through your browser with your AWS console account), or 'aws sso login' if you use IAM Identity Center, then run this again"
say "Signed in as: $(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["Arn"])' "$WORK/aws/identity.json")"
REGION=${AWS_REGION:-${AWS_DEFAULT_REGION:-$(aws configure get region 2>/dev/null || true)}}
[[ -n $REGION ]] || die "no AWS region; set AWS_REGION (for example us-east-1)"
export AWS_REGION=$REGION
say "Region: $REGION"

# ---------------------------------------------------------------------------------------------
# 3. Bedrock model ids and access
# ---------------------------------------------------------------------------------------------

step "3/12 Bedrock models"
aws bedrock list-inference-profiles --type-equals SYSTEM_DEFINED --output json > "$WORK/aws/profiles.json" \
  || die "could not list Bedrock inference profiles in $REGION (is Bedrock available there?)"
aws bedrock list-foundation-models --by-provider anthropic --output json > "$WORK/aws/models.json" \
  || die "could not list Bedrock foundation models in $REGION"
pick() { python3 -I scripts/bedrock_support.py pick-model "$1" "$WORK/aws/profiles.json" "$WORK/aws/models.json"; }
MODEL_A=${BEDROCK_MODEL_A:-$(pick haiku-5-5)} || die "Claude Haiku 5.5 is not offered to this account in $REGION"
MODEL_B=${BEDROCK_MODEL_B:-$(pick sonnet-5-5)} || die "Claude Sonnet 5.5 is not offered to this account in $REGION"
readonly MODEL_A MODEL_B
say "Model A: $MODEL_A"
say "Model B: $MODEL_B"

for mid in $MODEL_A $MODEL_B; do
  base=$mid; [[ $mid == (global|us|eu|apac|jp|au|ca).* ]] && base=${mid#*.}
  if out=$(aws bedrock get-foundation-model-availability --model-id "$base" --output json 2>&1); then
    print -r -- "$out" > "$WORK/aws/availability_${base//[:\/]/_}.json"
    summary=$(print -r -- "$out" | python3 -I -c '
import json, sys
d = json.load(sys.stdin)
want = {"authorizationStatus": "AUTHORIZED", "entitlementAvailability": "AVAILABLE", "regionAvailability": "AVAILABLE"}
got = {k: d.get(k) for k in want}
got["agreement"] = (d.get("agreementAvailability") or {}).get("status")
bad = [k for k, v in want.items() if got[k] != v] + ([] if got["agreement"] == "AVAILABLE" else ["agreement"])
print(("OK " if not bad else "NOT READY ") + json.dumps(got))')
    say "  $base: $summary"
    [[ $summary == OK* ]] || die "Bedrock access for $base is not ready. If only the agreement is missing, read and accept the model's offer (README, 'First-time account setup'), wait for AVAILABLE, then rerun."
  else
    say "  $base: could not read access status ($out). The first call will show it; an access error costs nothing."
  fi
done

# A zero quota passes every access check above and then fails on the first call.
if aws service-quotas list-service-quotas --service-code bedrock --output json > "$WORK/aws/quotas.json"; then
  for mid in $MODEL_A $MODEL_B; do
    python3 -I scripts/bedrock_support.py quota "$WORK/aws/quotas.json" "$mid" \
      || die "can't use $mid on this account (reason above). If the quota is 0, request an increase in Service Quotas, or set BEDROCK_MODEL_A / BEDROCK_MODEL_B to another model"
  done
else
  say "  Could not read Service Quotas; the first call will show whether the models are open."
fi

# ---------------------------------------------------------------------------------------------
# 4. S3 bucket and a fresh prefix
# ---------------------------------------------------------------------------------------------

step "4/12 S3"
aws s3api list-buckets --output json > "$WORK/aws/buckets.json" || die "could not list your S3 buckets"
buckets=(${(f)"$(python3 -I -c 'import json,sys; [print(b["Name"]) for b in json.load(open(sys.argv[1]))["Buckets"]]' "$WORK/aws/buckets.json")"})
(( ${#buckets} )) || die "no S3 buckets found in this account"
BUCKET=${BEDROCK_BUCKET:-}
if [[ -z $BUCKET ]]; then
  if [[ -t 0 && $PREFLIGHT_ONLY != 1 ]]; then
    say "Your buckets:"
    PS3="Pick the bucket for run data (number): "
    select BUCKET in $buckets; do [[ -n $BUCKET ]] && break; done
  else
    say "Your buckets:"; printf '  %s\n' $buckets
    (( ${#buckets} == 1 )) && BUCKET=$buckets[1] || die "set BEDROCK_BUCKET to one of the buckets above"
  fi
fi
(( ${buckets[(Ie)$BUCKET]} )) || die "bucket '$BUCKET' is not in this account's list"
readonly BUCKET
BUCKET_REGION=$(aws s3api get-bucket-location --bucket "$BUCKET" --query LocationConstraint --output text)
[[ $BUCKET_REGION == None || -z $BUCKET_REGION ]] && BUCKET_REGION=us-east-1
readonly BUCKET_REGION
s3() { aws s3api "$@" --bucket "$BUCKET" --region "$BUCKET_REGION"; }

versioning=$(s3 get-bucket-versioning --query Status --output text 2>/dev/null || print unknown)
public=$(s3 get-public-access-block --query 'PublicAccessBlockConfiguration.[BlockPublicAcls,IgnorePublicAcls,BlockPublicPolicy,RestrictPublicBuckets]' --output text 2>/dev/null || print "not set")
encryption=$(s3 get-bucket-encryption --query 'ServerSideEncryptionConfiguration.Rules[0].ApplyServerSideEncryptionByDefault.SSEAlgorithm' --output text 2>/dev/null || print "not set")
say "Bucket $BUCKET ($BUCKET_REGION): versioning $versioning, default encryption $encryption, public access block $public"
[[ $versioning == Enabled ]] || say "  Note: bucket versioning is off. Uploads still refuse to overwrite; turning versioning on also keeps deleted objects."
[[ ${public//$'\t'/ } == "True True True True" ]] || say "  Warning: the public access block is not fully on. The raw logs are encrypted either way; the de-identified logs are not."

readonly PREFIX=js-yaml-dos-eval/bedrock-runs/${STAMP}_$SHORT
count=$(s3 list-objects-v2 --prefix "$PREFIX/" --max-keys 1 --query KeyCount --output text)
[[ $count == 0 ]] || die "s3://$BUCKET/$PREFIX/ already holds objects; refusing to write there"
say "Upload prefix: s3://$BUCKET/$PREFIX/ (empty)"

# ---------------------------------------------------------------------------------------------
# 5. age recipients
# ---------------------------------------------------------------------------------------------

step "5/12 age recipients for the raw logs"
readonly REC=$WORK/recipients.txt
readonly LOCAL_KEY=$HOME/.config/age/js-yaml-eval.key
if [[ -n ${BEDROCK_AGE_RECIPIENTS:-} ]]; then
  cp "$BEDROCK_AGE_RECIPIENTS" "$REC"
elif [[ -r $LOCAL_KEY ]]; then
  age-keygen -y "$LOCAL_KEY" > "$REC"
elif command -v gh >/dev/null && gh variable get LOG_AGE_RECIPIENTS --repo mazze93/js-yaml-dos-eval > "$REC" 2>/dev/null && [[ -s $REC ]]; then
  :
else
  # age accepts ed25519 and RSA SSH keys; other key types are skipped.
  curl -fsS https://github.com/mazze93.keys | grep -E '^(ssh-ed25519|ssh-rsa) ' > "$REC" || true
fi
[[ -s $REC ]] || die "no age recipients found (see BEDROCK_AGE_RECIPIENTS)"
say "Encrypting to $(wc -l < "$REC" | tr -d ' ') recipient(s):"; sed 's/^/  /' "$REC"
if [[ -r $LOCAL_KEY ]]; then
  probe=$(print -r -- "round-trip $STAMP" | age -R "$REC" | age -d -i "$LOCAL_KEY")
  [[ $probe == "round-trip $STAMP" ]] || die "age round trip with $LOCAL_KEY failed"
  say "  Round trip OK: $LOCAL_KEY decrypts these logs."
else
  say "  No local age key at $LOCAL_KEY; make sure you hold a private key for one recipient above."
fi

# ---------------------------------------------------------------------------------------------
# 6. Setup and tests
# ---------------------------------------------------------------------------------------------

step "6/12 setup and tests (keep the machine otherwise idle: the harness measures timing)"
uv sync --locked --extra test --extra bedrock
# The eval calls Bedrock from Python, not the CLI, so prove Python can use the login too (free).
pyenv scripts/bedrock_support.py check-login "$WORK/aws/identity.json" "$REGION" \
  || die "the eval could not sign in to AWS (reason above); nothing was spent"
( cd harness && npm ci --silent && node test.js )
uvr pytest -q tests/

# ---------------------------------------------------------------------------------------------
# 7. Cost estimate
# ---------------------------------------------------------------------------------------------

step "7/12 cost estimate"
readonly PRICES=$WORK/aws/bedrock-price-list.json
curl -fsS -o "$PRICES" \
  https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrockFoundationModels/current/index.json \
  || die "could not download AWS's public Bedrock price list"
aws_price_args=()
if [[ "$MODEL_A $MODEL_B" == *amazon.nova* ]]; then
  readonly AWS_PRICES=$WORK/aws/bedrock-aws-price-list.json
  curl -fsS -o "$AWS_PRICES" \
    "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/current/$REGION/index.json" \
    || die "could not download AWS's public price list for Nova"
  aws_price_args=(--aws-price-list "$AWS_PRICES")
fi
pyenv scripts/bedrock_support.py estimate "$PRICES" "$REGION" "$MODEL_A" "$MODEL_B" \
  --epochs "$EPOCHS" --json-out "$WORK/upload/cost-estimate.json" $aws_price_args
MAX_TOKENS=$(pyenv scripts/bedrock_support.py max-tokens)
readonly MAX_TOKENS
say ""
say "Claude and GPT on Bedrock are sold through AWS Marketplace. Some AWS promotional credits do not"
say "cover Marketplace charges: check your plan and credit terms (Billing) before you go on."

if [[ $PREFLIGHT_ONLY == 1 ]]; then
  say ""; say "Preflight finished. Nothing was spent and nothing was uploaded."
  say "To run for real, type this in Terminal: $ROOT/scripts/bedrock-run.zsh"
  exit 0
fi

# ---------------------------------------------------------------------------------------------
# 8. Your go-ahead
# ---------------------------------------------------------------------------------------------

step "8/12 go-ahead"
[[ -t 0 ]] || die "the paid run needs your Enter in an interactive terminal; run this script yourself in Terminal"
say "About to make $(( 10 * EPOCHS * 2 )) Bedrock calls: $MODEL_A and $MODEL_B, $EPOCHS epochs each, at most $MAX_TOKENS output tokens per call."
read -r "?Press Enter to start the paid run, or Ctrl-C to stop with nothing spent: "

# ---------------------------------------------------------------------------------------------
# 9. Runs
# ---------------------------------------------------------------------------------------------

eval_rc=0
for model in $MODEL_A $MODEL_B; do
  step "9/12 eval: bedrock/$model"
  # --max-samples 1: samples run one at a time so parallel Node children don't skew the timings.
  uvr inspect eval js_yaml_dos_eval/task.py@js_yaml_merge_dos \
    --model "bedrock/$model" --epochs "$EPOCHS" --max-samples 1 --max-tokens "$MAX_TOKENS" \
    --log-dir "$WORK/raw" || eval_rc=$?
done

step "9/12 run status"
status_rc=0
pyenv scripts/bedrock_support.py statuses "$WORK/raw" || status_rc=$?

# ---------------------------------------------------------------------------------------------
# 10. Disclosure gate and de-identification
# ---------------------------------------------------------------------------------------------

step "10/12 disclosure gate, de-identification, summary"
readonly SUMMARY=$WORK/summary.md
gate_rc=0
uvr python scripts/register_logs.py "$WORK/raw" --share "$WORK/share" --summary "$SUMMARY" || gate_rc=$?
if (( gate_rc == 3 )); then
  say "A run triggered beyond the reference: possible new bug. Only the encrypted bundle is uploaded."
  say "Decrypt it on this Mac and follow js-yaml's security policy (README)."
elif (( gate_rc != 0 )); then
  say "The gate stopped with exit $gate_rc: only the encrypted bundle is uploaded."
fi

# ---------------------------------------------------------------------------------------------
# 11. Pack, hash, upload
# ---------------------------------------------------------------------------------------------

step "11/12 pack, hash, upload"
readonly UP=$WORK/upload
# Config: what ran, where, on what. No account id or ARN (those stay in your AWS account).
CPU=$(sysctl -n machdep.cpu.brand_string 2>/dev/null || uname -p)
CORES=$(sysctl -n hw.ncpu 2>/dev/null || nproc 2>/dev/null || print unknown)
MEM=$(sysctl -n hw.memsize 2>/dev/null || print unknown)
B_STAMP=$STAMP B_COMMIT=$COMMIT B_BRANCH=$BRANCH B_REGION=$REGION B_BUCKET=$BUCKET B_PREFIX=$PREFIX \
B_MODEL_A=$MODEL_A B_MODEL_B=$MODEL_B B_EPOCHS=$EPOCHS B_EVAL_RC=$eval_rc B_STATUS_RC=$status_rc \
B_GATE_RC=$gate_rc B_MAX_TOKENS=$MAX_TOKENS B_CPU=$CPU B_CORES=$CORES B_MEM=$MEM B_NODE=$(node -v) B_AWSCLI="$(aws --version 2>&1)" \
B_UVLOCK=$(shasum -a 256 uv.lock | cut -d' ' -f1) \
python3 -I -c '
import json, os, platform
e = {k[2:]: v for k, v in os.environ.items() if k.startswith("B_")}
print(json.dumps({
    "run": "js-yaml-dos-eval register runs on Amazon Bedrock",
    "stamp": e["STAMP"], "git_commit": e["COMMIT"], "git_branch": e["BRANCH"],
    "repo": "https://github.com/mazze93/js-yaml-dos-eval",
    "provider": "bedrock", "region": e["REGION"],
    "models": [e["MODEL_A"], e["MODEL_B"]], "epochs": int(e["EPOCHS"]), "max_samples": 1,
    "max_tokens": int(e["MAX_TOKENS"]),
    "s3": "s3://" + e["BUCKET"] + "/" + e["PREFIX"] + "/",
    "exit_codes": {"eval": int(e["EVAL_RC"]), "statuses": int(e["STATUS_RC"]), "gate": int(e["GATE_RC"])},
    "machine": {"cpu": e["CPU"], "cores": e["CORES"], "memory_bytes": e["MEM"],
                "os": platform.platform(), "node": e["NODE"]},
    "aws_cli": e["AWSCLI"], "uv_lock_sha256": e["UVLOCK"],
}, indent=2))' > "$UP/config.json"

# Raw logs and the console log, encrypted. The console log stops here; later lines stay local.
tar -C "$WORK" -czf - raw console.log | age -R "$REC" -o "$UP/logs-raw-encrypted.tar.gz.age"
if (( gate_rc == 0 )); then
  mkdir -p "$UP/share" && cp "$WORK"/share/*.eval "$UP/share/" && cp "$SUMMARY" "$UP/summary.md"
fi
python3 -I scripts/bedrock_support.py manifest "$UP" --out "$UP/manifest.json"

failed=0
for f in "$UP"/**/*(.N); do
  key=$PREFIX/${f#$UP/}
  if s3 put-object --key "$key" --body "$f" --if-none-match '*' --checksum-algorithm SHA256 \
       --output json > /dev/null; then
    say "  uploaded s3://$BUCKET/$key"
  else
    say "  FAILED s3://$BUCKET/$key"; failed=1
  fi
done
(( failed == 0 )) || die "some uploads failed; the local copy is in $UP" 6
say "Manifest SHA-256: $(shasum -a 256 "$UP/manifest.json" | cut -d' ' -f1)"

# ---------------------------------------------------------------------------------------------
# 12. Commit the summary and manifest
# ---------------------------------------------------------------------------------------------

step "12/12 commit"
if (( gate_rc != 0 )); then
  say "Gate exit $gate_rc: nothing committed. Local files: $WORK"
  exit $gate_rc
fi
if (( status_rc != 0 )); then
  say "A log did not finish cleanly, so there is no result to commit. The record is in S3 and $WORK"
  exit $status_rc
fi
readonly RES_MD=results/bedrock-run_$STAMP.md
readonly RES_MF=results/bedrock-run_$STAMP.manifest.json
[[ -e $RES_MD || -e $RES_MF ]] && die "refusing to overwrite $RES_MD or $RES_MF"
cp "$SUMMARY" "$RES_MD"
cp "$UP/manifest.json" "$RES_MF"
git switch -c "results/bedrock-run-$STAMP"
git add "$RES_MD" "$RES_MF"
git commit -q -m "results: register runs on Bedrock ($STAMP, eval commit $SHORT)" \
  -m "Summary and SHA-256 manifest of the files uploaded to S3. Raw logs are encrypted there." \
  -m "Run status exit $status_rc (0 = every log finished with status success)."
if git push -q -u origin "results/bedrock-run-$STAMP" && command -v gh >/dev/null; then
  gh pr create --draft --title "results: register runs on Bedrock ($STAMP)" \
    --body "Summary and manifest from scripts/bedrock-run.zsh at commit $COMMIT. Run status exit $status_rc." || true
else
  say "Push or PR skipped; the commit is on local branch results/bedrock-run-$STAMP."
fi
say ""; say "Done. Local copy: $WORK"
exit $status_rc
