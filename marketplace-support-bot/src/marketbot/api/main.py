from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from marketbot.config import get_settings
from marketbot.connectors.factory import publication_gateway
from marketbot.db.repository import MessageRepository
from marketbot.db.session import session_dependency
from marketbot.services.approval import ApprovalError, ApprovalService, MessageNotFoundError


class MessageResponse(BaseModel):
    id: str
    marketplace: str
    external_id: str
    kind: str
    text: str
    rating: int | None
    product_category: str | None
    scenario_id: str | None
    route_action: str | None
    risk: str | None
    status: str
    decision_reason: str | None
    draft_text: str | None
    final_text: str | None
    publication_id: str | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ApprovalBody(BaseModel):
    edited_text: str | None = Field(default=None, min_length=1, max_length=5_000)


app = FastAPI(title="Marketplace Support Bot", version="0.1.0")
SessionDep = Annotated[AsyncSession, Depends(session_dependency)]


@app.get("/health/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready")
async def ready(session: SessionDep) -> dict[str, str]:
    await session.execute(text("SELECT 1"))
    return {"status": "ready"}


@app.get("/messages", response_model=list[MessageResponse])
async def list_messages(
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[MessageResponse]:
    records = await MessageRepository(session).list(limit=limit)
    return [MessageResponse.model_validate(record) for record in records]


@app.post("/messages/{message_id}/approve")
async def approve_message(
    message_id: str,
    session: SessionDep,
    body: ApprovalBody | None = None,
) -> dict[str, object]:
    settings = get_settings()
    gateway = publication_gateway(settings)
    try:
        result = await ApprovalService(
            session,
            gateway,
            publish_mode=settings.publish_mode,
        ).approve(message_id, edited_text=body.edited_text if body else None)
        return {"status": "published", **result.model_dump()}
    except MessageNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ApprovalError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    finally:
        await gateway.close()


@app.post("/messages/{message_id}/reject")
async def reject_message(
    message_id: str,
    session: SessionDep,
) -> dict[str, str]:
    settings = get_settings()
    gateway = publication_gateway(settings)
    try:
        await ApprovalService(
            session,
            gateway,
            publish_mode=settings.publish_mode,
        ).reject(message_id)
        return {"status": "rejected"}
    except MessageNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ApprovalError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    finally:
        await gateway.close()
