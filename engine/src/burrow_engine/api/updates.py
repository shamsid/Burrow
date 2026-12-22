"""Whether the desktop shell may check for updates now (M1-23).

The shell owns the updater (Tauri's updater plugin) and the engine owns the
network gate, so before it fetches the update feed, and again before it
downloads an update, the shell asks ``POST /v1/updates/permission`` with the
address. The answer goes through the same gate as every other request: it is
refused while offline mode is on, refused for any host outside the feed this
build was made with, needs the person's consent after the notice, and is
written to the network log either way.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from burrow_engine.network import HostNotAllowed, NoticeNeeded, OfflineModeOn, purposes

router = APIRouter()

PURPOSE = "update_check"


class PermissionBody(BaseModel):
    url: str


@router.post("/v1/updates/permission")
def permission(body: PermissionBody, request: Request) -> dict:
    gate = request.app.state.gate
    if PURPOSE not in purposes():
        return {"allowed": False, "reason": "not_set_up"}
    try:
        gate.check(PURPOSE, body.url)
    except OfflineModeOn:
        return {"allowed": False, "reason": "offline_mode"}
    except NoticeNeeded:
        p = purposes()[PURPOSE]
        return {
            "allowed": False,
            "reason": "notice_needed",
            "notice": {
                "purpose": p.id,
                "destination": p.destination,
                "hosts": list(p.hosts),
                "sends": p.sends,
            },
        }
    except HostNotAllowed:
        return {"allowed": False, "reason": "host_not_allowed"}
    return {"allowed": True}
