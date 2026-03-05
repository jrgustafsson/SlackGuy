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
    page: int = 1,
):
    limit = 20
    offset = (page - 1) * limit

    kwargs = {"limit": limit, "offset": offset}
    if search:
        kwargs["search_text"] = search
    if author:
        kwargs["author_id"] = author

    items = await list_learnings(**kwargs)
    total = await count_learnings(author_id=author if author else None)
    total_pages = max(1, (total + limit - 1) // limit)

    return templates.TemplateResponse(
        "learnings.html",
        {
            "request": request,
            "learnings": items,
            "search": search,
            "author": author,
            "page": page,
            "total_pages": total_pages,
            "total": total,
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
