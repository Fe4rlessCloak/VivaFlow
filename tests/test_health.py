from fastapi.testclient import TestClient

from app.main import app


def test_health_endpoint_available_under_api_v1() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_openapi_and_swagger_docs_are_exposed() -> None:
    with TestClient(app) as client:
        openapi = client.get("/openapi.json")
        docs = client.get("/docs")

    assert openapi.status_code == 200
    schema = openapi.json()
    paths = schema["paths"]
    assert "/api/v1/health" in paths
    assert "/api/v1/auth/register" in paths
    assert "/api/v1/auth/login" in paths
    assert "/api/v1/auth/me" in paths
    security_schemes = schema["components"]["securitySchemes"]
    assert any(
        scheme.get("type") == "http" and scheme.get("scheme") == "bearer"
        for scheme in security_schemes.values()
    )
    assert docs.status_code == 200
    assert "swagger-ui" in docs.text.lower()


def test_unknown_route_uses_error_envelope() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Not Found",
            "details": None,
        }
    }
