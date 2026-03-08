from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from src.web.routes import admin, analytics, graph, learnings

TEMPLATES_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

app = FastAPI(title="KnowledgeBase Dashboard", version="0.1.0")

app.include_router(learnings.router, prefix="/learnings", tags=["learnings"])
app.include_router(graph.router, prefix="/graph", tags=["graph"])
app.include_router(analytics.router, prefix="/analytics", tags=["analytics"])
app.include_router(admin.router, prefix="/admin", tags=["admin"])


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    from datetime import datetime, timedelta, timezone

    from src.graph.queries import count_entities, count_relationships
    from src.knowledge.crud import count_learnings
    from src.monitors.config import load_all_monitors

    total_learnings = await count_learnings()
    week_learnings = await count_learnings(
        since=datetime.now(timezone.utc) - timedelta(days=7),
    )
    total_entities = await count_entities()
    total_relationships = await count_relationships()
    monitors = await load_all_monitors()
    total_monitors = len([m for m in monitors if not m.is_paused])

    return templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "total_learnings": total_learnings,
            "week_learnings": week_learnings,
            "total_entities": total_entities,
            "total_relationships": total_relationships,
            "total_monitors": total_monitors,
        },
    )
