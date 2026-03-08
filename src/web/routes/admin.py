import json
import uuid

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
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

# Settings keys that are safe to expose and edit via the web UI.
# API keys, tokens, and database URLs are excluded.
_EDITABLE_SETTINGS = {
    # Monitor
    "monitor_context", "monitor_news_channel", "monitor_post_threshold",
    # Digest
    "digest_channel_id", "digest_project_channels",
    # Models
    "intent_model", "extraction_model", "synthesis_model", "sql_model",
}

# BotConfig keys to display in the settings forms
_SETTINGS_FROM_BOTCONFIG = {
    "monitor_context", "monitor_news_channel", "monitor_post_threshold",
}

# Settings read from the app Settings object (env vars / defaults)
_SETTINGS_FROM_ENV = {
    "digest_channel_id", "digest_project_channels",
    "intent_model", "extraction_model", "synthesis_model", "sql_model",
}


async def _load_settings_for_form() -> dict:
    """Build a combined settings dict from BotConfig DB + app Settings."""
    from src.config import settings as app_settings

    values = {}
    # Load env-based settings
    for key in _SETTINGS_FROM_ENV:
        values[key] = getattr(app_settings, key, "") or ""

    # Load BotConfig overrides (DB values take precedence)
    async with async_session() as session:
        result = await session.execute(
            select(BotConfig).where(BotConfig.key.in_(_SETTINGS_FROM_BOTCONFIG))
        )
        for row in result.scalars():
            values[row.key] = row.value or ""

    # Env-based monitor settings as fallback
    if not values.get("monitor_context"):
        values["monitor_context"] = getattr(app_settings, "monitor_context", "") or ""
    if not values.get("monitor_news_channel"):
        values["monitor_news_channel"] = getattr(app_settings, "monitor_news_channel", "") or ""

    return values


class ConfigUpdate(BaseModel):
    key: str
    value: str


@router.get("/", response_class=HTMLResponse)
async def admin_page(request: Request, message: str = ""):
    config = await _get_all_config()
    settings = await _load_settings_for_form()
    return templates.TemplateResponse(
        "admin.html",
        {"request": request, "config": config, "settings": settings, "message": message},
    )


@router.post("/settings", response_class=HTMLResponse)
async def save_settings(request: Request):
    """Save settings from the grouped forms."""
    form = await request.form()
    section = form.get("section", "")
    saved_keys = []

    for key in _EDITABLE_SETTINGS:
        if key in form:
            value = form[key].strip()
            if key in _SETTINGS_FROM_BOTCONFIG:
                # Save to BotConfig table
                async with async_session() as session:
                    result = await session.execute(
                        select(BotConfig).where(BotConfig.key == key)
                    )
                    existing = result.scalar_one_or_none()
                    if existing:
                        existing.value = value
                    else:
                        session.add(BotConfig(key=key, value=value))
                    await session.commit()
                saved_keys.append(key)
            elif key in _SETTINGS_FROM_ENV:
                # Update the in-memory settings object
                from src.config import settings as app_settings
                if hasattr(app_settings, key):
                    setattr(app_settings, key, value)
                    saved_keys.append(key)

    message = f"Saved: {', '.join(saved_keys)}" if saved_keys else ""
    return RedirectResponse(url=f"/admin?message={message}", status_code=303)


@router.get("/api/config", response_class=JSONResponse)
async def api_get_config():
    return await _get_all_config()


@router.post("/api/config", response_class=JSONResponse)
async def api_set_config(body: ConfigUpdate):
    if body.key not in _EDITABLE_SETTINGS and not body.key.startswith("monitor_") and not body.key.startswith("listen_"):
        raise HTTPException(status_code=400, detail=f"Key '{body.key}' is not editable")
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
            "source_type": lr.source_type,
            "source_url": lr.source_url,
            "created_at": lr.created_at.isoformat(),
        }
        for lr in learnings
    ]


async def _get_all_config() -> dict:
    async with async_session() as session:
        result = await session.execute(select(BotConfig))
        rows = result.scalars().all()
    return {row.key: row.value for row in rows}
