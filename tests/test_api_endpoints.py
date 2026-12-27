"""Integration tests for FastAPI authentication and API endpoints."""


def test_health_endpoint(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_auth_required_for_protected_endpoints(client):
    res = client.get("/api/tasks")
    assert res.status_code == 401


def test_token_exchange_and_jwt_task_creation(client):
    bad = client.post("/api/auth/token", json={"api_token": "wrong-token"})
    assert bad.status_code == 401

    good = client.post("/api/auth/token", json={"api_token": "test-secret-token"})
    assert good.status_code == 200
    jwt_token = good.json()["access_token"]
    jwt_headers = {"Authorization": f"Bearer {jwt_token}"}

    verify = client.get("/api/auth/verify", headers=jwt_headers)
    assert verify.status_code == 200
    assert verify.json()["authenticated"] is True

    created = client.post(
        "/api/tasks/nl",
        json={"text": "Tomorrow 11 AM team sync"},
        headers=jwt_headers,
    )
    assert created.status_code == 201
    assert "team sync" in created.json()["task"]["title"].lower()


def test_task_lifecycle_and_nl_creation(client, auth_headers):
    # Create NL task in Tanglish
    res = client.post(
        "/api/tasks/nl",
        json={"text": "Naalaiku morning 9 AM ku water can order pannu"},
        headers=auth_headers,
    )
    assert res.status_code == 201
    data = res.json()
    task_id = data["task"]["id"]
    assert data["extracted_language"] == "tanglish"
    assert data["requires_confirmation"] is True
    conf_id = data["confirmation_id"]

    # Approve confirmation
    app_res = client.post(f"/api/confirmations/{conf_id}/approve", headers=auth_headers)
    assert app_res.status_code == 200
    assert app_res.json()["confirmation"]["status"] == "executed"

    # Postpone task
    post_res = client.post(
        f"/api/tasks/{task_id}/postpone",
        json={"minutes": 45},
        headers=auth_headers,
    )
    assert post_res.status_code == 200
    assert post_res.json()["status"] == "postponed"

    # Complete task
    comp_res = client.post(f"/api/tasks/{task_id}/complete", headers=auth_headers)
    assert comp_res.status_code == 200
    assert comp_res.json()["status"] == "completed"

    # Delete task
    del_res = client.delete(f"/api/tasks/{task_id}", headers=auth_headers)
    assert del_res.status_code == 204


def test_settings_and_mock_call_trigger(client, auth_headers):
    # Enable consent and disable quiet hours for deterministic test
    put_res = client.put(
        "/api/settings",
        json={"call_consent_enabled": True, "quiet_hours_enabled": False},
        headers=auth_headers,
    )
    assert put_res.status_code == 200
    assert put_res.json()["call_consent_enabled"] is True

    # Create task with reminder
    task_res = client.post(
        "/api/tasks/nl",
        json={"text": "Tomorrow 10 AM call client"},
        headers=auth_headers,
    )
    assert task_res.status_code == 201
    rem_id = task_res.json()["task"]["reminders"][0]["id"]

    # Trigger mock call
    trig_res = client.post(f"/api/calls/trigger/{rem_id}", headers=auth_headers)
    assert trig_res.status_code == 200
    assert trig_res.json()["status"] == "completed"

    # Verify call history
    calls_res = client.get("/api/calls", headers=auth_headers)
    assert calls_res.status_code == 200
    assert len(calls_res.json()) >= 1


def test_exotel_exoml_and_status_webhook(client):
    exoml = client.get("/api/webhooks/exotel/exoml")
    assert exoml.status_code == 200
    assert "<Response>" in exoml.text

    status_cb = client.post(
        "/api/webhooks/exotel/status",
        data={"CallSid": "NON_EXISTENT_SID", "Status": "completed", "ConversationDuration": "12"},
    )
    assert status_cb.status_code == 200
    assert status_cb.json()["received"] is True


def test_agentring_test_call_consent_and_readiness(client, auth_headers):
    # Without consent, test call must be blocked
    client.put("/api/settings", json={"call_consent_enabled": False}, headers=auth_headers)
    blocked = client.post("/api/calls/test", headers=auth_headers)
    assert blocked.status_code == 200
    assert blocked.json()["success"] is False
    assert blocked.json()["status"] == "blocked_no_consent"

    # With consent enabled, readiness check runs and returns real missing-setup details (never fakes success)
    client.put("/api/settings", json={"call_consent_enabled": True}, headers=auth_headers)
    res = client.post("/api/calls/test", headers=auth_headers)
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is False
    assert data["status"] == "failed"
    assert "readiness" in data

    status_res = client.get("/api/calls/agentring-status", headers=auth_headers)
    assert status_res.status_code == 200
    assert "ready" in status_res.json()
