from fastapi.testclient import TestClient

from agent_redteam_lab import __version__
from agent_redteam_lab.api import create_app

client = TestClient(create_app())


def test_health_says_ok_and_the_version() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_the_public_endpoint_has_no_interactive_docs() -> None:
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404, path


def test_an_unknown_route_is_a_404() -> None:
    assert client.get("/nope").status_code == 404
