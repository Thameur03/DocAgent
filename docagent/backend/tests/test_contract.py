import re
from pathlib import Path


def test_all_shared_contract_routes_are_implemented(client):
    contract = (Path(__file__).resolve().parents[2] / "docs/API_CONTRACT.md").read_text()
    expected = re.findall(r"^(GET|POST|PATCH|DELETE)\s+(/\S+)", contract, re.MULTILINE)
    schema = client.get("/openapi.json").json()

    def normalized(path):
        return re.sub(r"\{[^}]+\}", "{id}", path.split("?")[0])

    actual = {
        (method.upper(), normalized(path))
        for path, methods in schema["paths"].items()
        for method in methods
    }
    assert {(method, normalized(path)) for method, path in expected} <= actual
    assert "HTTPBearer" in schema["components"]["securitySchemes"]
    assert (
        schema["components"]["schemas"]["SuggestionDecision"]["properties"]["expected_version"][
            "minimum"
        ]
        == 1
    )


def test_invalid_import_title_returns_422(client):
    result = client.post(
        "/api/v1/documents/import", files={"file": ("report.txt", b"Hello")}, data={"title": "   "}
    )
    assert result.status_code == 422
