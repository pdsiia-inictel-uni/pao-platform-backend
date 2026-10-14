"""Chat about the PDF of a flight, over Server-Sent Events.

Events: `session` · `sources` · `token` · `result` · `done` · `error`.
The text that arrives through `token` is provisional; the authoritative one is in
`result`, which also says whether it passed the figure verification.
"""

from __future__ import annotations

import json
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Path
from fastapi.responses import StreamingResponse

from geoportal.container import Services, services
from geoportal.knowledge.interfaces.rest.resources import QuestionResource
from geoportal.shared.domain.exceptions import InvalidRequest
from geoportal.shared.infrastructure.i18n import current_language, translate

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/projects/{project_id}/flights/{flight_id}",
                   tags=["Chat about the PDF"])


def _event(name: str, data: dict) -> bytes:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n".encode()


@router.post("/chat", summary="Asks about the PDF report of the flight (SSE)",
             description="Only available when the PDF is confirmed, extracted and indexed; "
                         "otherwise it answers 409 with the reason. The answer is written in "
                         "the language of `Accept-Language`.")
def chat(project_id: Annotated[int, Path(ge=1)], flight_id: Annotated[int, Path(ge=1)],
         resource: QuestionResource, s: Services = Depends(services)):
    if not resource.question.strip():
        raise InvalidRequest("chat.empty-question")
    session, code = s.chat.prepare(project_id, flight_id, resource.sessionId)
    # Resolved here, in the request: the stream runs in another thread.
    language = current_language()

    def stream():
        try:
            for name, data in s.chat.converse(flight_id, code, resource.question, session,
                                              language):
                yield _event(name, data)
        except Exception:  # noqa: BLE001 — once the stream started, a failure can only be an event
            log.exception("The conversation of flight %s was interrupted", flight_id)
            yield _event("error", {"message": translate("chat.error.interrupted", language)})

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        # Without this, an intermediate proxy buffers the response and the
        # token by token effect disappears.
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
