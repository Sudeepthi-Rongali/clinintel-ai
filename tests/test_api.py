import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from api import main  # noqa: E402


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    main.init_state(tmp_path_factory.mktemp("db") / "test.db")
    with TestClient(main.app) as c:
        yield c


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["notes_indexed"] > 0


def test_patients_and_detail(client):
    rows = client.get("/api/patients", params={"q": "PT-000"}).json()
    assert rows
    assert client.get(f"/api/patients/{rows[0]['patient_id']}").status_code == 200
    assert client.get("/api/patients/PT-9999").status_code == 404


def test_ask_refuses_and_answers(client):
    assert client.post("/api/ask", json={"question": "Should I stop her lisinopril?"}).json()["status"] == "refused"
    r = client.post("/api/ask", json={"question": "When did PT-0002 begin taking any medication?"})
    assert r.status_code == 200 and r.json()["status"] in {"answered", "not_found"}


def test_validation_error(client):
    assert client.post("/api/ask", json={"question": ""}).status_code == 422
