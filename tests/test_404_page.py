"""A wrong address is a page, not a JSON body.

/pricing, /signin and every other address the app does not serve answered with
{"detail":"Not Found"} as the document, which reads as a broken service to
anyone who followed an old link. API paths keep their JSON.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def _client() -> TestClient:
    return TestClient(create_app(), base_url="https://testserver")


def test_an_unknown_page_serves_the_site_not_json() -> None:
    with _client() as http:
        response = http.get("/pricing")
        assert response.status_code == 404
        assert "text/html" in response.headers["content-type"]
        assert "That page does not exist" in response.text
        assert "detail" not in response.text[:80]


def test_an_unknown_api_path_still_answers_json() -> None:
    with _client() as http:
        response = http.get("/api/nope")
        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/json")
        assert response.json()["detail"] == "Not Found"


def test_the_pricing_page_does_not_print_free_twice() -> None:
    page = (__import__("pathlib").Path(__file__).resolve().parents[1] / "site" / "pricing.html").read_text()
    assert '<h2 class="tier-name">Free</h2>\n        <p class="tier-price">Free</p>' not in page
    assert "No card, no account" in page
