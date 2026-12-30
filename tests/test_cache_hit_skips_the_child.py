"""A cache hit answers from the request's own process.

The documented case took 15.4 seconds with cache_status "hit", because every
request was handed to a spawned analysis child - a fresh interpreter that imports
web3 and the app - and the child was the one that looked the row up. The child
exists so a running walk can be killed; a hit runs nothing, so it is answered
where the request already is.
"""

from __future__ import annotations

import asyncio
import json
import multiprocessing
from pathlib import Path

from app.core.config import Settings
from app.models.schemas import AnalyzeRequest, SankeyPayload
from app.services.persistence import AnalysisCache
from app.services.pipeline import FlowAnalyzer

ROOT = Path(__file__).resolve().parents[1]


def _analyzer(tmp_path: Path) -> FlowAnalyzer:
    settings = Settings()
    settings.cache_enabled = True
    analyzer = FlowAnalyzer(settings)
    analyzer.cache = AnalysisCache(tmp_path / "cache.sqlite3", ttl_seconds=3600)
    return analyzer


def _request() -> AnalyzeRequest:
    return AnalyzeRequest(
        target="0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea",
        chain="ethereum",
        from_block=16905890,
        to_block=16905894,
        max_depth=2,
        use_cache=True,
    )


def _stored(analyzer: FlowAnalyzer, request: AnalyzeRequest) -> None:
    payload = SankeyPayload.model_validate(json.loads((ROOT / "app" / "data" / "sample_case.json").read_text()))
    analyzer.cache.set(request, payload, provider_fingerprint=analyzer.provider_fingerprint_for("ethereum"))


def test_a_stored_answer_comes_back_without_a_walk(tmp_path) -> None:
    analyzer = _analyzer(tmp_path)
    request = _request()
    assert analyzer.cached(request) is None
    _stored(analyzer, request)
    hit = analyzer.cached(request)
    assert hit is not None
    assert hit.metadata.cache_status == "hit"


def test_the_route_answers_a_hit_without_starting_a_child(tmp_path, monkeypatch) -> None:
    from app.api import routes

    analyzer = _analyzer(tmp_path)
    request = _request()
    _stored(analyzer, request)

    def refuse(*args, **kwargs):
        raise AssertionError("a cache hit must not spawn the analysis child")

    monkeypatch.setattr(multiprocessing, "get_context", refuse)
    answer = asyncio.run(routes._analyze_with_deadline(analyzer, request, 90.0))
    assert answer.metadata.cache_status == "hit"
