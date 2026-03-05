from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pathlib import Path
from sqlalchemy import func, select

from src.db.database import async_session
from src.db.models import Learning, QueryLog

TEMPLATES_DIR = Path(__file__).parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def analytics_page(request: Request):
    stats = await _get_stats()
    recent_queries = await _get_recent_queries(limit=20)
    top_contributors = await _get_top_contributors(limit=10)

    return templates.TemplateResponse(
        "analytics.html",
        {
            "request": request,
            "stats": stats,
            "recent_queries": recent_queries,
            "top_contributors": top_contributors,
        },
    )


@router.get("/api/stats", response_class=JSONResponse)
async def api_stats():
    return await _get_stats()


async def _get_stats() -> dict:
    now = datetime.now(timezone.utc)
    one_week = now - timedelta(days=7)
    one_month = now - timedelta(days=30)

    async with async_session() as session:
        total_learnings = (
            await session.execute(
                select(func.count(Learning.id)).where(Learning.is_deleted == False)
            )
        ).scalar_one()

        week_learnings = (
            await session.execute(
                select(func.count(Learning.id)).where(
                    Learning.is_deleted == False,
                    Learning.created_at >= one_week,
                )
            )
        ).scalar_one()

        total_queries = (
            await session.execute(select(func.count(QueryLog.id)))
        ).scalar_one()

        avg_response = (
            await session.execute(
                select(func.avg(QueryLog.response_time_ms)).where(
                    QueryLog.created_at >= one_month
                )
            )
        ).scalar_one()

        positive_feedback = (
            await session.execute(
                select(func.count(QueryLog.id)).where(QueryLog.feedback == 1)
            )
        ).scalar_one()

        negative_feedback = (
            await session.execute(
                select(func.count(QueryLog.id)).where(QueryLog.feedback == -1)
            )
        ).scalar_one()

    return {
        "total_learnings": total_learnings,
        "week_learnings": week_learnings,
        "total_queries": total_queries,
        "avg_response_ms": round(avg_response) if avg_response else 0,
        "positive_feedback": positive_feedback,
        "negative_feedback": negative_feedback,
    }


async def _get_recent_queries(limit: int = 20) -> list[dict]:
    async with async_session() as session:
        result = await session.execute(
            select(QueryLog).order_by(QueryLog.created_at.desc()).limit(limit)
        )
        queries = result.scalars().all()

    return [
        {
            "question": q.question,
            "answer": (q.answer or "")[:200],
            "user_id": q.user_id,
            "response_time_ms": q.response_time_ms,
            "feedback": q.feedback,
            "created_at": q.created_at.isoformat(),
        }
        for q in queries
    ]


async def _get_top_contributors(limit: int = 10) -> list[dict]:
    async with async_session() as session:
        result = await session.execute(
            select(
                Learning.author_id,
                Learning.author_name,
                func.count(Learning.id).label("count"),
            )
            .where(Learning.is_deleted == False)
            .group_by(Learning.author_id, Learning.author_name)
            .order_by(func.count(Learning.id).desc())
            .limit(limit)
        )
        rows = result.all()

    return [
        {
            "author_id": row.author_id,
            "author_name": row.author_name or row.author_id,
            "count": row.count,
        }
        for row in rows
    ]
