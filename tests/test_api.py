from fastapi.testclient import TestClient

from api import app


client = TestClient(app)


def test_health_and_latest_plan() -> None:
    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["status"] == "ok"

    plan_resp = client.get("/plan/latest")
    assert plan_resp.status_code == 200
    body = plan_resp.json()
    assert body["plan_version"] >= 1
    assert "metrics" in body


def test_telemetry_update_triggers_replan() -> None:
    before_ver = client.get("/plan/latest").json()["plan_version"]
    resp = client.post(
        "/telemetry/update",
        json={
            "edge_id": "E4",
            "speed_kmh": 14.0,
            "hazard_score": 0.7,
            "note": "Test live congestion",
        },
    )
    assert resp.status_code == 200
    after_body = resp.json()
    assert after_body["plan_version"] == before_ver + 1