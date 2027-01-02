"""Offline checks for scripts/bedrock_support.py: model picking, price lookup, estimate, manifest.

No AWS call is made. The price list here is a hand-built slice in the shape of AWS's public
AmazonBedrockFoundationModels offer file (products + terms.OnDemand).
"""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("bedrock_support", ROOT / "scripts" / "bedrock_support.py")
bs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bs)

HAIKU = "global.anthropic.claude-haiku-5-5-20261001-v1:0"
SONNET_US = "us.anthropic.claude-sonnet-5-5-20261001-v1:0"


def _row(sku, name, region, usage, usd):
    product = {"attributes": {"servicename": name, "regionCode": region, "usagetype": usage}}
    term = {"T": {"priceDimensions": {"D": {"unit": "1M tokens", "pricePerUnit": {"USD": usd}}}}}
    return sku, product, term


def price_list():
    rows = [
        _row("a", "Claude Haiku 5.5 (Amazon Bedrock Edition)", "us-east-1", "USE1-MP:USE1_input_tokens_global_standard-Units", "0.10"),
        _row("b", "Claude Haiku 5.5 (Amazon Bedrock Edition)", "us-east-1", "USE1-MP:USE1_output_tokens_global_standard-Units", "0.50"),
        _row("c", "Claude Sonnet 5.5 (Amazon Bedrock Edition)", "us-east-1", "USE1-MP:USE1_input_tokens_standard-Units", "2.20"),
        _row("d", "Claude Sonnet 5.5 (Amazon Bedrock Edition)", "us-east-1", "USE1-MP:USE1_output_tokens_standard-Units", "11.00"),
        # Decoys the lookup must skip: cache tokens, long context, another region.
        _row("e", "Claude Sonnet 5.5 (Amazon Bedrock Edition)", "us-east-1", "USE1-MP:USE1_cache_read_tokens_standard-Units", "0.22"),
        _row("f", "Claude Sonnet 5.5 (Amazon Bedrock Edition)", "us-east-1", "USE1-MP:USE1_input_tokens_long_ctx_standard-Units", "4.40"),
        _row("g", "Claude Sonnet 5.5 (Amazon Bedrock Edition)", "us-west-2", "USW2-MP:USW2_input_tokens_standard-Units", "9.99"),
    ]
    return {
        "publicationDate": "2026-12-18T21:30:14Z",
        "products": {sku: p for sku, p, _ in rows},
        "terms": {"OnDemand": {sku: t for sku, _, t in rows}},
    }


def test_family_of():
    assert bs.family_of(HAIKU) == ("haiku", "5.5")
    assert bs.family_of("anthropic.claude-sonnet-5-5-20261001-v1:0") == ("sonnet", "5.5")
    assert bs.family_of("amazon.nova-pro-v1:0") is None


def test_pick_model_prefers_global_then_geography_then_base():
    base = "anthropic.claude-haiku-5-5-20261001-v1:0"
    us = "us.anthropic.claude-haiku-5-5-20261001-v1:0"
    other = "global.anthropic.claude-sonnet-5-5-20261001-v1:0"
    assert bs.pick_model("haiku-5-5", [us, HAIKU, other], [base]) == HAIKU
    assert bs.pick_model("haiku-5-5", [us], [base]) == us
    assert bs.pick_model("haiku-5-5", [], [base]) == base
    assert bs.pick_model("haiku-5-5", [other], []) is None
    # A different minor version must not match.
    assert bs.pick_model("haiku-5-5", ["global.anthropic.claude-haiku-5-0-20260101-v1:0"], []) is None


def test_prices_for_reads_the_right_scope_and_skips_decoys():
    pl = price_list()
    assert bs.prices_for(pl, "us-east-1", HAIKU) == {"input": 0.10, "output": 0.50}
    assert bs.prices_for(pl, "us-east-1", SONNET_US) == {"input": 2.20, "output": 11.00}
    with pytest.raises(LookupError):
        bs.prices_for(pl, "eu-west-1", HAIKU)


def test_estimate_arithmetic():
    est = bs.estimate(price_list(), "us-east-1", [HAIKU, SONNET_US], epochs=5, chars=30_000, samples=10)
    in_tok = round(30_000 / bs.CHARS_PER_TOKEN) * 5
    assert est["input_tokens_per_model"] == in_tok
    sonnet = est["rows"][1]
    assert sonnet["calls"] == 50
    expect_high = in_tok / 1e6 * 2.20 + 50 * bs.OUTPUT_TOKENS_HIGH / 1e6 * 11.00
    assert sonnet["cost_usd"]["high"] == pytest.approx(expect_high, abs=1e-4)
    assert est["total_usd"]["high"] == pytest.approx(sum(r["cost_usd"]["high"] for r in est["rows"]), abs=1e-4)
    assert est["source"].startswith("https://pricing.us-east-1.amazonaws.com/")


def test_manifest_hashes_every_file_and_skips_itself(tmp_path):
    (tmp_path / "share").mkdir()
    (tmp_path / "share" / "a.eval").write_bytes(b"one")
    (tmp_path / "config.json").write_text("{}")
    (tmp_path / "manifest.json").write_text("old")
    m = bs.manifest(tmp_path, exclude={"manifest.json"})
    paths = [f["path"] for f in m["files"]]
    assert paths == ["config.json", "share/a.eval"]
    assert m["files"][1]["sha256"] == hashlib.sha256(b"one").hexdigest()
    json.dumps(m)  # serialisable


def _account(value):
    async def account_of(region):
        if isinstance(value, Exception):
            raise value
        return value
    return account_of


def test_check_login_accepts_only_the_same_account():
    assert bs.check_login("111122223333", "us-east-2", _account("111122223333")) is None
    assert "different AWS accounts" in bs.check_login("111122223333", "us-east-2", _account("444455556666"))


def test_check_login_reports_why_python_cannot_sign_in():
    problem = bs.check_login("111122223333", "us-east-2", _account(RuntimeError("Missing Dependency: x")))
    assert "RuntimeError" in problem and "Missing Dependency" in problem


def test_bedrock_extra_installs_botocore_crt():
    """botocore reads an `aws login` session only with its crt extra (awscrt)."""
    import tomllib

    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert "botocore[crt]" in project["optional-dependencies"]["bedrock"]
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    assert "awscrt" in {p["name"] for p in lock["package"]}


# --- GPT, Nova and quotas -----------------------------------------------------------------------

LUNA = "global.openai.gpt-6-luna"
SOL_US = "us.openai.gpt-6.1-sol"
NOVA = "global.amazon.nova-2-lite-v1:0"


def test_labels_match_the_names_aws_uses():
    assert bs.labels_for(HAIKU)["quota"] == "Anthropic Claude Haiku 5.5"
    assert bs.labels_for(LUNA)["price"] == "OpenAI GPT-6 Luna (Amazon Bedrock Edition)"
    assert bs.labels_for(SOL_US)["quota"] == "GPT-6.1 Sol"
    assert bs.labels_for(NOVA) == {"quota": "Amazon Nova 2 Lite", "price": "Nova2.0Lite", "list": "aws"}
    with pytest.raises(ValueError):
        bs.labels_for("us.meta.llama4-scout-17b-instruct-v1:0")


def test_zero_quota_is_refused_on_the_route_in_use(tmp_path, monkeypatch):
    stem = "ross-region model inference tokens per minute for "
    path = tmp_path / "q.json"
    path.write_text(json.dumps({"Quotas": [{"QuotaName": n, "Value": v} for n, v in (
        ("Global c" + stem + "Anthropic Claude Haiku 5.5", 0.0),
        ("Global c" + stem + "GPT-6 Luna", 4e6),
        ("C" + stem + "GPT-6.1 Sol", 0.0),
        ("Global c" + stem + "GPT-6.1 Sol", 2e6),
    )]}))

    def run(model):
        monkeypatch.setattr("sys.argv", ["bedrock_support.py", "quota", str(path), model])
        return bs._cli()

    assert run(HAIKU) == 2
    assert run(LUNA) == 0
    assert run(SOL_US) == 2  # the us. route is closed although the global one is open
    assert run("global.openai.gpt-6.1-sol") == 0
    assert run(NOVA) == 0  # not listed: say so, don't block


def _list(rows):
    return {"products": {s: p for s, p, _ in rows}, "terms": {"OnDemand": {s: t for s, _, t in rows}}}


def test_gpt_and_nova_prices():
    usage = "USE2-MP:USE2_{}_tokens_global_standard-Units"
    gpt = _list([
        _row("g", "OpenAI GPT-6 Luna (Amazon Bedrock Edition)", "us-east-2", usage.format("input"), "0.10"),
        _row("h", "OpenAI GPT-6 Luna (Amazon Bedrock Edition)", "us-east-2", usage.format("output"), "0.50"),
        # Decoy: a different product whose name contains the model's.
        _row("i", "OpenAI Daybreak Blue: GPT-6 Luna (Amazon Bedrock Edition)", "us-east-2", usage.format("output"), "9.99"),
    ])
    assert bs.prices_for(gpt, "us-east-2", LUNA) == {"input": 0.10, "output": 0.50}

    def nova(sku, usage, usd):
        product = {"attributes": {"regionCode": "us-east-2", "usagetype": usage}}
        return sku, product, {"T": {"priceDimensions": {"D": {"unit": "1K tokens", "pricePerUnit": {"USD": usd}}}}}

    aws = _list([
        nova("a", "USE2-Nova2.0Lite-input-tokens-cross-region-global", "0.0003"),
        nova("b", "USE2-Nova2.0Lite-output-tokens-cross-region-global", "0.0025"),
        nova("c", "USE2-Nova2.0Lite-output-tokens-cross-region-global-batch", "0.00125"),
        nova("d", "USE2-Nova2.0Lite-output-tokens", "0.00275"),
    ])
    assert bs.prices_for(aws, "us-east-2", NOVA) == {"input": 0.3, "output": 2.5}
    est = bs.estimate(gpt, "us-east-2", [LUNA, NOVA], epochs=1, chars=30_000, samples=10, aws_price_list=aws)
    assert est["rows"][1]["cost_usd"]["ceiling"] == pytest.approx(0.003 + 10 * 32_000 / 1e6 * 2.5, abs=1e-4)
    with pytest.raises(ValueError):
        bs.estimate(gpt, "us-east-2", [NOVA], epochs=1, chars=1, samples=1)


def test_the_run_passes_the_cap_the_estimate_uses():
    script = (ROOT / "scripts" / "bedrock-run.zsh").read_text()
    assert "bedrock_support.py max-tokens" in script and '--max-tokens "$MAX_TOKENS"' in script
