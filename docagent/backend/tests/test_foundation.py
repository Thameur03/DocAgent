import io

from docx import Document as WordDocument
from fastapi.testclient import TestClient

from app.main import create_app


def test_lifecycle_preserves_exact_original(client, settings):
    text = "  Header  \r\n\r\nWe has 10 visitors.\n\nEnd.\n"
    created = client.post("/api/v1/documents", json={"title": "Report", "text": text})
    assert created.status_code == 201
    doc = created.json()
    assert doc["paragraphs"] == [
        {"id": "p1", "text": "  Header  "},
        {"id": "p2", "text": "We has 10 visitors."},
        {"id": "p3", "text": "End."},
    ]
    base = f"/api/v1/documents/{doc['id']}"
    assert client.get(base + "/export?format=txt").content.decode() == text
    assert client.get(base + "/versions").json()[0]["text"] == text
    with TestClient(create_app(settings)) as restarted:
        assert restarted.get(base).json() == doc
    word = WordDocument(io.BytesIO(client.get(base + "/export?format=docx").content))
    assert word.paragraphs[0].text == "  Header  "
    assert client.get("/health").json()["status"] == "ok"
    assert client.delete(base).status_code == 204
    assert client.get(base).status_code == 404
    assert client.get("/api/v1/documents").json() == []


def test_upload_validation_and_cors(client):
    assert client.post("/api/v1/documents", json={"title": "x", "text": " "}).status_code == 422
    assert (
        client.post(
            "/api/v1/documents/import", files={"file": ("report.txt", b"Hello\nworld")}
        ).status_code
        == 201
    )
    assert (
        client.post("/api/v1/documents/import", files={"file": ("bad.pdf", b"not pdf")}).status_code
        == 422
    )
    assert (
        client.post("/api/v1/documents/import", files={"file": ("bad.exe", b"123")}).status_code
        == 415
    )
    result = client.options(
        "/api/v1/documents",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"},
    )
    assert result.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_ownership(settings):
    settings.api_keys = {"a" * 24: "alice", "b" * 24: "bob"}
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/documents").status_code == 401
        alice, bob = (
            {"Authorization": "Bearer " + "a" * 24},
            {"Authorization": "Bearer " + "b" * 24},
        )
        doc = client.post(
            "/api/v1/documents", headers=alice, json={"title": "Private", "text": "Secret"}
        ).json()
        assert client.get(f"/api/v1/documents/{doc['id']}", headers=bob).status_code == 404
        assert client.delete(f"/api/v1/documents/{doc['id']}", headers=bob).status_code == 404
        assert client.get("/api/v1/documents", headers=bob).json() == []
