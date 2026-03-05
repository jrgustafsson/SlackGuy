from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from src.web.routes import admin, analytics, learnings

TEMPLATES_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

app = FastAPI(title="KnowledgeBase Dashboard", version="0.1.0")

app.include_router(learnings.router, prefix="/learnings", tags=["learnings"])
app.include_router(analytics.router, prefix="/analytics", tags=["analytics"])
app.include_router(admin.router, prefix="/admin", tags=["admin"])


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    from src.graph.queries import count_entities
    from src.knowledge.crud import count_learnings

    total_learnings = await count_learnings()
    total_entities = await count_entities()

    return templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "total_learnings": total_learnings,
            "total_entities": total_entities,
        },
    )
