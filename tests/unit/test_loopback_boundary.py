from fastapi.testclient import TestClient

from backend.main import app


def test_http_api_rejects_non_loopback_clients_even_if_server_is_misbound() -> None:
    client = TestClient(app, client=("192.168.1.44", 51_234))

    response = client.get("/api/health")

    assert response.status_code == 403
    assert "127.0.0.1" in response.json()["detail"]


def test_cors_allows_tauri_windows_production_origin() -> None:
    client = TestClient(app, client=("127.0.0.1", 51_234))

    response = client.options(
        "/api/health",
        headers={
            "Origin": "http://tauri.localhost",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://tauri.localhost"
