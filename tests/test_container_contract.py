"""Static checks on the container and the workflows: the rules that keep runs safe in a public repo.

These read files only; CI's `container` job proves the image itself by running it.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# The image leaves .github out (.dockerignore), so inside the container these checks have nothing
# to read. They run in CI's `test` job, on the checkout.
if not (ROOT / ".github" / "workflows").is_dir():
    pytest.skip("no .github/ here (inside the image); checked on the checkout", allow_module_level=True)

DOCKERFILE = (ROOT / "container" / "Dockerfile").read_text()
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
EVAL_RUN = (ROOT / ".github" / "workflows" / "eval-run.yml").read_text()


def test_dockerfile_ends_on_a_non_root_user():
    users = re.findall(r"^\s*USER\s+(\S+)", DOCKERFILE, re.M)
    assert users, "Dockerfile needs a USER instruction"
    assert users[-1] not in {"root", "0", "0:0"}


def test_external_actions_are_pinned_to_a_full_sha():
    for wf in WORKFLOWS:
        for ref in re.findall(r"^\s*(?:-\s*)?uses:\s*(\S+)", wf.read_text(), re.M):
            if ref.startswith("./"):
                continue  # this repo's own reusable workflow
            assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref), f"{wf.name}: {ref} is not SHA-pinned"


def test_workflows_default_to_read_only_token():
    for wf in WORKFLOWS:
        assert re.search(r"^permissions:\n\s+contents: read\s*$", wf.read_text(), re.M), wf.name


def test_raw_logs_leave_the_runner_only_encrypted():
    # The only clear-text upload is share-upload, gated on a clean exit.
    uploads = re.findall(r"uses: actions/upload-artifact@\S+.*?\n(?:.*\n)*?\s+path: (.+)", EVAL_RUN)
    assert sorted(uploads) == sorted(["${{ runner.temp }}/eval-logs.tar.gz.age",
                                      "${{ runner.temp }}/share-upload"])
    share_step = EVAL_RUN.split("- name: Upload shareable outputs", 1)[1].split("- name:", 1)[0]
    assert "if: steps.run.outputs.code == '0'" in share_step
    assert "/raw" not in EVAL_RUN.split("- name: Collect shareable outputs", 1)[1].split("- name: Upload shareable", 1)[0]


def test_dependabot_does_not_touch_the_pinned_js_yaml_versions():
    import yaml

    updates = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text())["updates"]
    for npm in (u for u in updates if u["package-ecosystem"] == "npm"):
        assert npm.get("open-pull-requests-limit") == 0
        assert {"dependency-name": "js-yaml"} in npm.get("ignore", [])


def test_eval_user_home_is_writable_in_the_run():
    # A bare `--tmpfs /home/evaluser` is owned by root, so Inspect can't create
    # ~/.local/share/inspect_ai and every scripted test fails (CI, 2026-12-04).
    assert "--tmpfs /home/evaluser:rw,size=256m,uid=10001,gid=10001" in EVAL_RUN
