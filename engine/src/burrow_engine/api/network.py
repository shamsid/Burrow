"""What can leave this computer (M1-18, M1-19).

``GET /v1/network`` lists offline mode, each outgoing purpose with its notice
(where it goes and what it sends) and whether the person allowed it, and the
latest requests that would have left the computer, allowed or refused.
``POST /v1/network/consents/{purpose}`` records that the person read the notice
and allowed it; ``DELETE`` takes that back, so the notice shows again.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response

router = APIRouter()


@router.get("/v1/network")
def network(request: Request) -> dict:
    return request.app.state.gate.summary()


@router.post("/v1/network/consents/{purpose}", status_code=204)
def allow(purpose: str, request: Request) -> Response:
    try:
        request.app.state.gate.grant(purpose)
    except KeyError as exc:
        raise HTTPException(404, "No such purpose") from exc
    return Response(status_code=204)


@router.delete("/v1/network/consents/{purpose}", status_code=204)
def take_back(purpose: str, request: Request) -> Response:
    try:
        request.app.state.gate.revoke(purpose)
    except KeyError as exc:
        raise HTTPException(404, "No such purpose") from exc
    return Response(status_code=204)
