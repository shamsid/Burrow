"""Update checks go through the network gate (M1-23)."""

from __future__ import annotations

import pytest

from burrow_engine.network import UPDATE_HOSTS_ENV, purposes, update_hosts

FEED = "https://updates.example.com/stable/latest.json"
DOWNLOAD = "https://updates.example.com/stable/0.2.0/Burrow_0.2.0_x64-setup.exe"


@pytest.fixture
def feed(monkeypatch):
    monkeypatch.setenv(UPDATE_HOSTS_ENV, "updates.example.com")


def ask(client, url=FEED):
    return client.post("/v1/updates/permission", json={"url": url}).json()


def test_builds_without_a_feed_have_no_update_purpose(client, monkeypatch):
    monkeypatch.delenv(UPDATE_HOSTS_ENV, raising=False)
    assert "update_check" not in purposes()
    assert ask(client) == {"allowed": False, "reason": "not_set_up"}
    ids = [p["id"] for p in client.get("/v1/network").json()["purposes"]]
    assert ids == ["model_download"]
    assert client.post("/v1/network/consents/update_check").status_code == 404


def test_update_hosts_are_plain_host_names(monkeypatch):
    monkeypatch.setenv(
        UPDATE_HOSTS_ENV, " Updates.Example.com,,bad host,*.evil.com,updates.example.com"
    )
    assert update_hosts() == ("updates.example.com",)


def test_skipped_while_offline(client, feed):
    assert ask(client) == {"allowed": False, "reason": "offline_mode"}
    [entry] = client.get("/v1/network").json()["recent"]
    assert entry == {
        **entry,
        "purpose": "update_check",
        "host": "updates.example.com",
        "allowed": False,
    }


def test_notice_first_then_allowed_and_logged(client, feed):
    client.put("/v1/settings/offline_mode", json={"value": False})
    answer = ask(client)
    assert answer["allowed"] is False
    assert answer["reason"] == "notice_needed"
    notice = answer["notice"]
    assert notice["purpose"] == "update_check"
    assert notice["hosts"] == ["updates.example.com"]
    assert "Never your files" in notice["sends"]

    info = client.get("/v1/network").json()
    listed = {p["id"]: p for p in info["purposes"]}
    assert listed["update_check"]["allowed_since"] is None

    assert client.post("/v1/network/consents/update_check").status_code == 204
    assert ask(client) == {"allowed": True}
    assert ask(client, DOWNLOAD) == {"allowed": True}
    # A download from anywhere but the feed's own host is refused.
    assert ask(client, "https://cdn.example.net/Burrow.exe") == {
        "allowed": False,
        "reason": "host_not_allowed",
    }
    assert (
        ask(client, "http://updates.example.com/stable/latest.json")["reason"] == "host_not_allowed"
    )

    hosts = [(r["host"], r["allowed"]) for r in client.get("/v1/network").json()["recent"]]
    assert hosts[:3] == [
        ("updates.example.com", False),
        ("cdn.example.net", False),
        ("updates.example.com", True),
    ]

    # Stop allowing in Settings shows the notice again.
    assert client.delete("/v1/network/consents/update_check").status_code == 204
    assert ask(client)["reason"] == "notice_needed"
