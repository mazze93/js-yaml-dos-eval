"""Helpers for scripts/bedrock-run.zsh: model matching, quota and login checks, cost estimate,
run status, manifest.

Usage (from the repo root, inside the project's uv environment):

    uv run python scripts/bedrock_support.py pick-model <family> <profiles.json> <models.json>
    uv run python scripts/bedrock_support.py quota <service_quotas.json> <model_id>
    uv run python scripts/bedrock_support.py check-login <identity.json> <region>
    uv run python scripts/bedrock_support.py estimate <price_list.json> <region> <model_id>... [--epochs N]
                                                     [--aws-price-list <region_price_list.json>]
    uv run python scripts/bedrock_support.py statuses <raw_log_dir>
    uv run python scripts/bedrock_support.py manifest <dir> --out <manifest.json>

Each subcommand is a pure read of its inputs plus one printed or written result. Nothing here calls
a model, and only check-login calls AWS (one free STS request). The zsh script fetches the other AWS
JSON and passes it in, so this file can be tested offline (tests/test_bedrock_support.py).

Exit codes: 0 ok, 2 bad input, no match, a zero quota or an unusable login, 5 (statuses) a log did not finish with status success.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------------------------
# Model ids
# ---------------------------------------------------------------------------------------------

# Bedrock ids look like `anthropic.claude-haiku-5-5-20261001-v1:0` (on-demand base model) or
# `global.anthropic.claude-haiku-5-5-...` / `us.anthropic...` (system inference profiles).
_FAMILY_RE = re.compile(r"anthropic\.claude-(?P<family>[a-z]+)-(?P<major>\d+)-(?P<minor>\d+)")
# Global profiles route across regions and are listed at the lowest price; then the geography
# profile for the account's region; then the plain on-demand model id.
PROFILE_ORDER = ("global.", "us.", "eu.", "apac.", "jp.", "au.", "ca.")


def family_of(model_id: str) -> tuple[str, str] | None:
    """('haiku', '5.5') from any Bedrock Claude id, or None if it is not one."""
    m = _FAMILY_RE.search(model_id)
    if not m:
        return None
    return m["family"], f"{m['major']}.{m['minor']}"


def pick_model(wanted: str, profile_ids: list[str], model_ids: list[str]) -> str | None:
    """The best Bedrock id for e.g. 'haiku-5-5': a global profile, then a geography profile, then
    the on-demand base id. Newest dated id wins within a tier (ids sort by date)."""
    fam, ver = wanted.rsplit("-", 2)[0], ".".join(wanted.rsplit("-", 2)[1:])
    match = [i for i in profile_ids + model_ids if family_of(i) == (fam, ver)]
    for prefix in PROFILE_ORDER:
        tier = sorted(i for i in match if i.startswith(prefix))
        if tier:
            return tier[-1]
    base = sorted(i for i in match if i.startswith("anthropic."))
    return base[-1] if base else None


def base_model_id(model_id: str) -> str:
    """Strip an inference-profile prefix: `global.anthropic.x` -> `anthropic.x`."""
    for prefix in PROFILE_ORDER:
        if model_id.startswith(prefix):
            return model_id[len(prefix):]
    return model_id


_GPT_RE = re.compile(r"openai\.gpt-(?P<version>\d+(?:\.\d+)?)-(?P<tier>[a-z]+)$")
_NOVA_RE = re.compile(r"amazon\.nova-2-(?P<tier>[a-z]+)-v\d+:\d+$")


def labels_for(model_id: str) -> dict[str, str]:
    """AWS's names for a model: `quota` in Service Quotas, `price` in the price list, and `list`,
    which price list holds it. Claude and GPT are Marketplace products; Nova is AWS's own."""
    if fam := family_of(model_id):
        name = f"Claude {fam[0].capitalize()} {fam[1]}"
        return {"quota": f"Anthropic {name}", "price": f"{name} (Amazon Bedrock Edition)", "list": "marketplace"}
    base = base_model_id(model_id)
    if m := _GPT_RE.match(base):
        name = f"GPT-{m['version']} {m['tier'].capitalize()}"
        return {"quota": name, "price": f"OpenAI {name} (Amazon Bedrock Edition)", "list": "marketplace"}
    if m := _NOVA_RE.match(base):
        tier = m["tier"].capitalize()
        return {"quota": f"Amazon Nova 2 {tier}", "price": f"Nova2.0{tier}", "list": "aws"}
    raise ValueError(f"no price or quota mapping for {model_id} (Claude, OpenAI GPT and Nova 2 are supported)")


# ---------------------------------------------------------------------------------------------
# Quota
# ---------------------------------------------------------------------------------------------

def tokens_per_minute(quotas: dict, model_id: str) -> float | None:
    """This account's applied tokens-per-minute quota for the model's route, or None if not listed.

    AWS can set this to 0 for an account while every access check still says AVAILABLE. Calls then
    fail with "is not available for this account"."""
    scope = "Global cross-region" if model_id.startswith("global.") else "Cross-region"
    wanted = f"{scope} model inference tokens per minute for {labels_for(model_id)['quota']}"
    for q in quotas["Quotas"]:
        if q["QuotaName"] == wanted:
            return q.get("Value")
    return None


# ---------------------------------------------------------------------------------------------
# Login check
# ---------------------------------------------------------------------------------------------

async def _sts_account(region: str) -> str:
    """The account id Python signs in as, through the same library Inspect's Bedrock provider uses."""
    from aiobotocore.session import get_session

    async with get_session().create_client("sts", region_name=region) as sts:
        return (await sts.get_caller_identity())["Account"]


def check_login(expected_account: str, region: str, account_of=_sts_account) -> str | None:
    """None if Python can use the AWS login and it is the CLI's account, else the reason it can't.

    The AWS CLI working proves nothing about Python: on 2027-01-01 the CLI passed every preflight
    step while botocore could not read the same `aws login` session, so the run failed on call one."""
    import asyncio

    try:
        account = asyncio.run(account_of(region))
    except Exception as e:  # any failure here would also stop the eval's first call
        return f"Python can't use this AWS login: {type(e).__name__}: {e}"
    if account != expected_account:
        return "Python and the AWS CLI are signed in to different AWS accounts"
    return None


# ---------------------------------------------------------------------------------------------
# Cost estimate
# ---------------------------------------------------------------------------------------------

PRICE_LIST_URL = (
    "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/"
    "AmazonBedrockFoundationModels/current/index.json"
)
# Characters per token for the estimate. English prose runs near 4; source code and YAML tokenize
# worse, so 3 keeps the input estimate on the high side.
CHARS_PER_TOKEN = 3.0
AWS_PRICE_LIST_URL = (
    "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/current/{region}/index.json"
)
# Output tokens per call. Typical and high are guesses. The cap is real: bedrock-run.zsh passes it as
# --max-tokens, so every model gets the same limit. 32,000 is what inspect-ai 0.3.297 already used
# for Claude Haiku 5.5 and Sonnet 5.5 by default.
OUTPUT_TOKENS_TYPICAL = 1_500
OUTPUT_TOKENS_HIGH = 8_000
MAX_OUTPUT_TOKENS = 32_000
OUTPUT_LEVELS = (("typical", OUTPUT_TOKENS_TYPICAL), ("high", OUTPUT_TOKENS_HIGH), ("ceiling", MAX_OUTPUT_TOKENS))


def prices_for(price_list: dict, region: str, model_id: str) -> dict[str, float]:
    """USD per 1M input and output tokens for one model in one region, read from AWS's public
    price list. Global profiles use the 'global_standard' rows, all others the regional ones."""
    labels = labels_for(model_id)
    if labels["list"] == "aws":
        return _aws_prices(price_list, region, model_id, labels["price"])
    name = labels["price"]
    scope = "global_standard" if model_id.startswith("global.") else "standard"
    out: dict[str, float] = {}
    terms = price_list["terms"]["OnDemand"]
    for sku, product in price_list["products"].items():
        a = product["attributes"]
        if a.get("servicename") != name or a.get("regionCode") != region:
            continue
        kind = next((k for k in ("input", "output") if a["usagetype"].endswith(f"_{k}_tokens_{scope}-Units")), None)
        if kind is None:
            continue
        for term in terms.get(sku, {}).values():
            for dim in term["priceDimensions"].values():
                if dim.get("unit") == "1M tokens":
                    out[kind] = float(dim["pricePerUnit"]["USD"])
    if set(out) != {"input", "output"}:
        raise LookupError(f"no {scope} input/output price for '{name}' in {region}")
    return out


def _aws_prices(price_list: dict, region: str, model_id: str, prefix: str) -> dict[str, float]:
    """Nova prices, which AWS lists per 1K tokens in its own Bedrock price list."""
    suffix = "-cross-region-global" if model_id.startswith("global.") else ""
    out: dict[str, float] = {}
    for sku, product in price_list["products"].items():
        a = product["attributes"]
        for kind in ("input", "output"):
            if a.get("regionCode") == region and a["usagetype"].endswith(f"-{prefix}-{kind}-tokens{suffix}"):
                for term in price_list["terms"]["OnDemand"].get(sku, {}).values():
                    for dim in term["priceDimensions"].values():
                        if dim.get("unit") == "1K tokens":
                            out[kind] = round(float(dim["pricePerUnit"]["USD"]) * 1000, 6)
    if set(out) != {"input", "output"}:
        raise LookupError(f"no input/output price for {prefix} in {region}")
    return out


def prompt_chars() -> int:
    """Characters sent per epoch across all samples: system message plus each sample's input."""
    from js_yaml_dos_eval import task as t

    total = 0
    for s in t.js_yaml_merge_dos().dataset:
        text = s.input if isinstance(s.input, str) else "".join(m.text for m in s.input)
        total += len(t.SYSTEM) + len(text)
    return total


def estimate(price_list: dict, region: str, model_ids: list[str], epochs: int,
                        chars: int, samples: int, aws_price_list: dict | None = None) -> dict:
    """Per-model and total cost at typical, high and capped output, with every assumption used.

    One generate() call per sample per epoch, so calls = samples * epochs."""
    calls = samples * epochs
    in_tok = round(chars / CHARS_PER_TOKEN) * epochs
    rows = []
    for mid in model_ids:
        source = aws_price_list if labels_for(mid)["list"] == "aws" else price_list
        if source is None:
            raise ValueError(f"{mid} needs --aws-price-list")
        p = prices_for(source, region, mid)
        cost = {}
        for label, per_call in OUTPUT_LEVELS:
            cost[label] = round(in_tok / 1e6 * p["input"] + calls * per_call / 1e6 * p["output"], 4)
        rows.append({"model": mid, "usd_per_1m": p, "calls": calls, "cost_usd": cost})
    return {
        "source": PRICE_LIST_URL,
        "price_list_published": price_list.get("publicationDate"),
        "region": region,
        "epochs": epochs,
        "input_tokens_per_model": in_tok,
        "assumptions": {
            "chars_per_token": CHARS_PER_TOKEN,
            "output_tokens_per_call_typical": OUTPUT_TOKENS_TYPICAL,
            "output_tokens_per_call_high": OUTPUT_TOKENS_HIGH,
            "output_tokens_per_call_cap": MAX_OUTPUT_TOKENS,
            "calls_per_model": calls,
        },
        "rows": rows,
        "total_usd": {k: round(sum(r["cost_usd"][k] for r in rows), 4) for k, _ in OUTPUT_LEVELS},
    }


# ---------------------------------------------------------------------------------------------
# Run status and manifest
# ---------------------------------------------------------------------------------------------

def statuses(raw_dir: Path) -> list[dict]:
    """Status, sample count and errored-sample count for every Inspect log in raw_dir."""
    from inspect_ai.log import list_eval_logs, read_eval_log

    out = []
    for info in list_eval_logs(str(raw_dir)):
        log = read_eval_log(info)
        samples = log.samples or []
        out.append({
            "model": log.eval.model,
            "status": log.status,
            "samples": len(samples),
            "errored_samples": sum(1 for s in samples if s.error is not None),
            "error": (log.error.message[:300] if log.error else None),
        })
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest(root: Path, exclude: set[str]) -> dict:
    """SHA-256 and size of every file under root, by path relative to root, sorted."""
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.name not in exclude)
    return {
        "written": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "files": [
            {"path": str(p.relative_to(root)), "bytes": p.stat().st_size, "sha256": sha256_file(p)}
            for p in files
        ],
    }


# ---------------------------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------------------------

def _cli() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    pm = sub.add_parser("pick-model")
    pm.add_argument("family", help="e.g. haiku-5-5")
    pm.add_argument("profiles", type=Path, help="aws bedrock list-inference-profiles JSON")
    pm.add_argument("models", type=Path, help="aws bedrock list-foundation-models JSON")

    qu = sub.add_parser("quota")
    qu.add_argument("quotas", type=Path, help="aws service-quotas list-service-quotas JSON")
    qu.add_argument("model_id")

    cl = sub.add_parser("check-login")
    cl.add_argument("identity", type=Path, help="aws sts get-caller-identity JSON")
    cl.add_argument("region")

    es = sub.add_parser("estimate")
    es.add_argument("price_list", type=Path)
    es.add_argument("region")
    es.add_argument("model_ids", nargs="+")
    es.add_argument("--epochs", type=int, default=5)
    es.add_argument("--json-out", type=Path)
    es.add_argument("--aws-price-list", type=Path, help="AWS's own Bedrock price list, for Nova")
    sub.add_parser("max-tokens", help="print the output cap per call")

    st = sub.add_parser("statuses")
    st.add_argument("raw_dir", type=Path)

    mf = sub.add_parser("manifest")
    mf.add_argument("root", type=Path)
    mf.add_argument("--out", type=Path, required=True)
    mf.add_argument("--meta", type=Path, help="JSON file merged in under 'run'")

    a = ap.parse_args()

    if a.cmd == "pick-model":
        profiles = [p["inferenceProfileId"] for p in json.loads(a.profiles.read_text()).get("inferenceProfileSummaries", [])]
        models = [m["modelId"] for m in json.loads(a.models.read_text()).get("modelSummaries", [])]
        hit = pick_model(a.family, profiles, models)
        if hit is None:
            print(f"no Bedrock id found for claude-{a.family}", file=sys.stderr)
            return 2
        print(hit)
        return 0

    if a.cmd == "max-tokens":
        print(MAX_OUTPUT_TOKENS)
        return 0

    if a.cmd == "quota":
        tpm = tokens_per_minute(json.loads(a.quotas.read_text()), a.model_id)
        if tpm is None:
            print(f"{a.model_id}: quota not listed; the first call will show whether it works")
            return 0
        print(f"{a.model_id}: {tpm:,.0f} tokens per minute allowed")
        return 0 if tpm > 0 else 2

    if a.cmd == "check-login":
        problem = check_login(json.loads(a.identity.read_text())["Account"], a.region)
        if problem:
            print(problem, file=sys.stderr)
            return 2
        print("Python login OK: same AWS account as the CLI.")
        return 0

    if a.cmd == "estimate":
        from js_yaml_dos_eval import task as t

        samples = len(t.js_yaml_merge_dos().dataset)
        est = estimate(json.loads(a.price_list.read_text()), a.region, a.model_ids,
                                  a.epochs, prompt_chars(), samples,
                                  json.loads(a.aws_price_list.read_text()) if a.aws_price_list else None)
        if a.json_out:
            a.json_out.write_text(json.dumps(est, indent=2) + "\n")
        print(f"Prices: AWS public price list, published {est['price_list_published']}")
        print(f"        {est['source']}")
        print(f"Region {est['region']}, {est['epochs']} epochs, "
              f"~{est['input_tokens_per_model']:,} input tokens per model (estimate)")
        for r in est["rows"]:
            p = r["usd_per_1m"]
            print(f"  {r['model']}: {r['calls']} calls, ${p['input']}/M in, ${p['output']}/M out "
                  f"-> ${r['cost_usd']['typical']:.2f} typical, ${r['cost_usd']['high']:.2f} high, "
                  f"${r['cost_usd']['ceiling']:.2f} ceiling")
        print(f"  Total: ${est['total_usd']['typical']:.2f} typical, ${est['total_usd']['high']:.2f} high, "
              f"${est['total_usd']['ceiling']:.2f} ceiling (output {OUTPUT_TOKENS_TYPICAL:,} / "
              f"{OUTPUT_TOKENS_HIGH:,} / {MAX_OUTPUT_TOKENS:,} tokens per call; retries would add to it)")
        return 0

    if a.cmd == "statuses":
        rows = statuses(a.raw_dir)
        bad = False
        for r in rows:
            ok = r["status"] == "success" and r["errored_samples"] == 0
            bad |= not ok
            print(f"  {r['model']}: status {r['status']}, {r['samples']} samples, "
                  f"{r['errored_samples']} errored" + (f" ({r['error']})" if r["error"] else ""))
        return 5 if bad or not rows else 0

    if a.cmd == "manifest":
        if a.out.exists():
            print(f"refusing to overwrite {a.out}", file=sys.stderr)
            return 2
        m = manifest(a.root, exclude={a.out.name})
        if a.meta:
            m["run"] = json.loads(a.meta.read_text())
        a.out.write_text(json.dumps(m, indent=2) + "\n")
        print(f"manifest: {len(m['files'])} files -> {a.out}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(_cli())
