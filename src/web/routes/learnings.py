import logging
import uuid

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pathlib import Path
from pydantic import BaseModel

from src.knowledge.crud import (
    count_learnings,
    get_learning,
    list_learnings,
    soft_delete_learning,
    update_learning,
)
from src.knowledge.ingestion import ingest_learning

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter()


class LearningCreate(BaseModel):
    text: str
    author_id: str
    author_name: str | None = None
    channel_id: str | None = None
    scope: str = "global"


class LearningUpdate(BaseModel):
    text: str
    author_id: str
    author_name: str | None = None


@router.get("/", response_class=HTMLResponse)
async def learnings_page(
    request: Request,
    search: str = "",
    author: str = "",
    scope: str = "",
    source_type: str = "",
    page: int = 1,
):
    limit = 20
    offset = (page - 1) * limit

    kwargs = {"limit": limit, "offset": offset}
    if search:
        kwargs["search_text"] = search
    if author:
        kwargs["author_id"] = author
    if scope:
        kwargs["scope"] = scope
    if source_type:
        kwargs["source_type"] = source_type

    items = await list_learnings(**kwargs)
    total = await count_learnings(
        author_id=author if author else None,
        scope=scope if scope else None,
        source_type=source_type if source_type else None,
    )
    total_pages = max(1, (total + limit - 1) // limit)

    return templates.TemplateResponse(
        "learnings.html",
        {
            "request": request,
            "learnings": items,
            "search": search,
            "author": author,
            "scope": scope,
            "source_type": source_type,
            "page": page,
            "total_pages": total_pages,
            "total": total,
        },
    )


@router.get("/{learning_id}", response_class=HTMLResponse)
async def learning_detail(request: Request, learning_id: uuid.UUID):
    learning = await get_learning(learning_id)
    if not learning:
        raise HTTPException(status_code=404, detail="Learning not found")

    # Try to fetch related graph facts from Neo4j via episode IDs
    graph_facts = []
    if learning.graphiti_ep_id:
        try:
            from src.graph.queries import get_episode_facts
            ep_ids = [eid.strip() for eid in learning.graphiti_ep_id.split(",") if eid.strip()]
            for ep_id in ep_ids[:5]:  # Limit to avoid slow queries
                facts = await get_episode_facts(ep_id)
                graph_facts.extend(facts)
        except Exception:
            logger.debug("Could not fetch graph facts for learning %s", learning_id, exc_info=True)

    return templates.TemplateResponse(
        "learning_detail.html",
        {
            "request": request,
            "learning": learning,
            "graph_facts": graph_facts,
        },
    )


@router.get("/api", response_class=JSONResponse)
async def api_list_learnings(
    search: str = "",
    author: str = "",
    limit: int = Query(default=20, le=100),
    offset: int = 0,
):
    kwargs = {"limit": limit, "offset": offset}
    if search:
        kwargs["search_text"] = search
    if author:
        kwargs["author_id"] = author

    items = await list_learnings(**kwargs)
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
        for lr in items
    ]


@router.post("/api", response_class=JSONResponse, status_code=201)
async def api_create_learning(body: LearningCreate):
    learning = await ingest_learning(
        text=body.text,
        author_id=body.author_id,
        author_name=body.author_name,
        channel_id=body.channel_id,
        scope=body.scope,
    )
    return {"id": str(learning.id), "status": "created"}


@router.put("/api/{learning_id}", response_class=JSONResponse)
async def api_update_learning(learning_id: uuid.UUID, body: LearningUpdate):
    result = await update_learning(
        learning_id=learning_id,
        new_text=body.text,
        author_id=body.author_id,
        author_name=body.author_name,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Learning not found or unauthorized")
    return {"id": str(result.id), "status": "updated"}


@router.delete("/api/{learning_id}", response_class=JSONResponse)
async def api_delete_learning(learning_id: uuid.UUID, author_id: str = Query(...)):
    success = await soft_delete_learning(learning_id, author_id)
    if not success:
        raise HTTPException(status_code=404, detail="Learning not found or unauthorized")
    return {"status": "deleted"}
