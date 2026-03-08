import logging

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pathlib import Path

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def graph_page(
    request: Request,
    tab: str = "entities",
    search: str = "",
    page: int = 1,
):
    from src.graph.queries import (
        count_entities,
        count_relationships,
        list_entities,
        list_relationships,
    )

    limit = 50
    offset = (page - 1) * limit

    total_entities = await count_entities()
    total_relationships = await count_relationships()

    if tab == "relationships":
        items = await list_relationships(
            entity_name=search, limit=limit, offset=offset,
        )
        total_items = total_relationships
    else:
        tab = "entities"
        items = await list_entities(
            search=search, limit=limit, offset=offset,
        )
        total_items = total_entities

    total_pages = max(1, (total_items + limit - 1) // limit)

    return templates.TemplateResponse(
        "graph.html",
        {
            "request": request,
            "tab": tab,
            "search": search,
            "items": items,
            "total_entities": total_entities,
            "total_relationships": total_relationships,
            "page": page,
            "total_pages": total_pages,
        },
    )
