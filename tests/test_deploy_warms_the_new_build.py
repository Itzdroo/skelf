"""A deploy is the one moment the documented case is cold for everyone.

The build id is part of the cache key, so a new build starts with an empty cache
for the documented case. The app warms at boot, but a boot warm can fail silently:
on 1 Jan an old build served the documented case as a 24-second miss because the
warm had not filled it. So the health endpoint now says which build it is, and the
keep-warm job runs on a push and waits for that build before it warms.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_health_says_which_build_is_serving():
    source = (ROOT / "app" / "api" / "routes.py").read_text()
    assert "from app.services.persistence import BUILD_ID" in source
    body = source.split("def health(", 1)[1].split("\n@router.", 1)[0]
    assert 'state["build"] = BUILD_ID or None' in body


def test_the_warm_runs_on_a_push_and_waits_for_that_build():
    workflow = (ROOT / ".github" / "workflows" / "keep-warm.yml").read_text()
    assert "push:" in workflow
    assert "branches: [main]" in workflow
    assert "EXPECTED_BUILD" in workflow
    assert "is not ${EXPECTED_BUILD} yet" in workflow


def test_a_scheduled_run_still_warms_whatever_is_up():
    workflow = (ROOT / ".github" / "workflows" / "keep-warm.yml").read_text()
    # The build check is behind a non-empty EXPECTED_BUILD, so a cron run is unchanged.
    assert 'if [ -n "${EXPECTED_BUILD}" ]; then' in workflow
