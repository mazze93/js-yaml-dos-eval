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
