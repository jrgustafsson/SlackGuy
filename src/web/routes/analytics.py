from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pathlib import Path
from sqlalchemy import cast, Date, func, select

from src.db.database import async_session
from src.db.models import Learning, QueryLog, TokenUsage

TEMPLATES_DIR = Path(__file__).parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def analytics_page(request: Request):
    stats = await _get_stats()
    recent_queries = await _get_recent_queries(limit=20)
    top_contributors = await _get_top_contributors(limit=10)
    token_stats = await _get_token_stats()
    token_timeline = await _get_token_timeline()

    return templates.TemplateResponse(
        "analytics.html",
        {
            "request": request,
            "stats": stats,
            "recent_queries": recent_queries,
            "top_contributors": top_contributors,
            "token_stats": token_stats,
            "token_timeline": token_timeline,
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


async def _get_token_stats() -> dict:
    now = datetime.now(timezone.utc)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = now - timedelta(days=7)
    month_start = now - timedelta(days=30)

    try:
        async with async_session() as session:
            # Period totals
            periods = {}
            for label, cutoff in [("today", today_start), ("week", week_start), ("month", month_start)]:
                result = await session.execute(
                    select(
                        func.count(TokenUsage.id).label("calls"),
                        func.coalesce(func.sum(TokenUsage.input_tokens), 0).label("input"),
                        func.coalesce(func.sum(TokenUsage.output_tokens), 0).label("output"),
                        func.coalesce(func.sum(TokenUsage.cached_tokens), 0).label("cached"),
                    ).where(TokenUsage.created_at >= cutoff)
                )
                row = result.one()
                periods[label] = {
                    "calls": row.calls,
                    "input": row.input,
                    "output": row.output,
                    "cached": row.cached,
                    "total": row.input + row.output,
                }

            # By operation (last 30 days)
            result = await session.execute(
                select(
                    TokenUsage.operation,
                    func.count(TokenUsage.id).label("calls"),
                    func.coalesce(func.sum(TokenUsage.input_tokens), 0).label("input"),
                    func.coalesce(func.sum(TokenUsage.output_tokens), 0).label("output"),
                )
                .where(TokenUsage.created_at >= month_start)
                .group_by(TokenUsage.operation)
                .order_by(func.sum(TokenUsage.input_tokens + TokenUsage.output_tokens).desc())
            )
            by_operation = [
                {"operation": r.operation, "calls": r.calls, "input": r.input,
                 "output": r.output, "total": r.input + r.output}
                for r in result.all()
            ]

            # By model (last 30 days)
            result = await session.execute(
                select(
                    TokenUsage.model,
                    func.count(TokenUsage.id).label("calls"),
                    func.coalesce(func.sum(TokenUsage.input_tokens), 0).label("input"),
                    func.coalesce(func.sum(TokenUsage.output_tokens), 0).label("output"),
                )
                .where(TokenUsage.created_at >= month_start)
                .group_by(TokenUsage.model)
                .order_by(func.sum(TokenUsage.input_tokens + TokenUsage.output_tokens).desc())
            )
            by_model = [
                {"model": r.model, "calls": r.calls, "input": r.input,
                 "output": r.output, "total": r.input + r.output}
                for r in result.all()
            ]

        return {"periods": periods, "by_operation": by_operation, "by_model": by_model}
    except Exception:
        return {"periods": {}, "by_operation": [], "by_model": []}


async def _get_token_timeline(days: int = 30) -> dict:
    """Daily token usage broken down by model for the last N days."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    try:
        async with async_session() as session:
            result = await session.execute(
                select(
                    cast(TokenUsage.created_at, Date).label("day"),
                    TokenUsage.model,
                    func.coalesce(
                        func.sum(TokenUsage.input_tokens + TokenUsage.output_tokens), 0
                    ).label("total"),
                )
                .where(TokenUsage.created_at >= cutoff)
                .group_by("day", TokenUsage.model)
                .order_by("day")
            )
            rows = result.all()

        # Build {date_str: {model: total}} map
        daily: dict[str, dict[str, int]] = {}
        models: set[str] = set()
        for row in rows:
            day_str = row.day.isoformat()
            models.add(row.model)
            daily.setdefault(day_str, {})[row.model] = row.total

        # Fill gaps (days with no usage)
        all_days = []
        d = cutoff.date()
        today = datetime.now(timezone.utc).date()
        while d <= today:
            all_days.append(d.isoformat())
            d += timedelta(days=1)

        sorted_models = sorted(models)
        datasets = {}
        for model in sorted_models:
            datasets[model] = [daily.get(day, {}).get(model, 0) for day in all_days]

        return {"labels": all_days, "datasets": datasets}
    except Exception:
        return {"labels": [], "datasets": {}}
