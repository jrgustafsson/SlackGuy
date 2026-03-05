import json
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pathlib import Path
from pydantic import BaseModel
from sqlalchemy import select

from src.db.database import async_session
from src.db.models import BotConfig, Learning
from src.knowledge.crud import list_learnings, soft_delete_learning

TEMPLATES_DIR = Path(__file__).parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter()


class ConfigUpdate(BaseModel):
    key: str
    value: str


@router.get("/", response_class=HTMLResponse)
async def admin_page(request: Request):
    config = await _get_all_config()
    return templates.TemplateResponse(
        "admin.html",
        {"request": request, "config": config},
    )


@router.get("/api/config", response_class=JSONResponse)
async def api_get_config():
    return await _get_all_config()


@router.post("/api/config", response_class=JSONResponse)
async def api_set_config(body: ConfigUpdate):
    async with async_session() as session:
        result = await session.execute(
            select(BotConfig).where(BotConfig.key == body.key)
        )
        existing = result.scalar_one_or_none()
        if existing:
            existing.value = body.value
        else:
            session.add(BotConfig(key=body.key, value=body.value))
        await session.commit()
    return {"status": "ok"}


@router.delete("/api/learnings/{learning_id}", response_class=JSONResponse)
async def admin_delete_learning(learning_id: uuid.UUID):
    async with async_session() as session:
        result = await session.execute(
            select(Learning).where(Learning.id == learning_id, Learning.is_deleted == False)
        )
        learning = result.scalar_one_or_none()
        if not learning:
            raise HTTPException(status_code=404, detail="Learning not found")
        learning.is_deleted = True
        await session.commit()
    return {"status": "deleted"}


@router.get("/api/export", response_class=JSONResponse)
async def admin_export():
    learnings = await list_learnings(limit=10000)
    return [
        {
            "id": str(lr.id),
            "text": lr.original_text,
            "author_id": lr.author_id,
            "author_name": lr.author_name,
            "scope": lr.scope,
            "channel_id": lr.channel_id,
            "created_at": lr.created_at.isoformat(),
        }
        for lr in learnings
    ]


async def _get_all_config() -> dict:
    async with async_session() as session:
        result = await session.execute(select(BotConfig))
        rows = result.scalars().all()
    return {row.key: row.value for row in rows}
