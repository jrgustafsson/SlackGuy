"""Fetch and ingest content from URLs (web pages, SharePoint, Azure DevOps)."""

import base64
import logging
import re
from urllib.parse import urlparse, unquote

import httpx

logger = logging.getLogger(__name__)

_MIN_TEXT_LENGTH = 50
_MAX_CONTENT_LENGTH = 100_000  # 100 KB of text max

# Patterns to identify Azure DevOps URLs
_DEVOPS_WIKI_RE = re.compile(
    r"dev\.azure\.com/(?P<org>[^/]+)/(?P<project>[^/]+)/_wiki/wikis/(?P<wiki>[^/]+)/\d+/(?P<page>.+)",
)
_DEVOPS_REPO_RE = re.compile(
    r"dev\.azure\.com/(?P<org>[^/]+)/(?P<project>[^/]+)/_git/(?P<repo>[^?/]+).*[?&]path=(?P<path>[^&]+)",
)
# SharePoint patterns
_SHAREPOINT_RE = re.compile(r"\.sharepoint\.com/")

# File extensions that the bot can meaningfully read
_TEXT_EXTENSIONS = {
    ".md", ".txt", ".rst", ".csv", ".log", ".json", ".xml", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".conf", ".env",
    # Code files
    ".c", ".h", ".cpp", ".hpp", ".cs", ".java", ".py", ".rb", ".go", ".rs",
    ".ts", ".js", ".tsx", ".jsx", ".vue", ".svelte",
    ".html", ".css", ".scss", ".less",
    ".sh", ".bash", ".ps1", ".bat", ".cmd",
    ".sql", ".graphql",
    ".proto", ".tf", ".hcl",
    ".dockerfile",
}
_BINARY_DOC_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".pptx"}


def _detect_url_type(url: str) -> str:
    """Classify a URL as 'devops_wiki', 'devops_repo', 'sharepoint', or 'web'."""
    if _DEVOPS_WIKI_RE.search(url):
        return "devops_wiki"
    if _DEVOPS_REPO_RE.search(url):
        return "devops_repo"
    if _SHAREPOINT_RE.search(url):
        return "sharepoint"
    return "web"


def _get_extension(path: str) -> str:
    """Extract the file extension from a path."""
    path = path.split("?")[0].split("#")[0]
    if "." in path.rsplit("/", 1)[-1]:
        return "." + path.rsplit(".", 1)[-1].lower()
    return ""


# Map common content-types to file extensions
_CONTENT_TYPE_MAP = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/msword": ".docx",
    "application/vnd.ms-excel": ".xlsx",
    "application/vnd.ms-powerpoint": ".pptx",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
    "application/json": ".json",
    "application/xml": ".xml",
    "text/xml": ".xml",
    "application/x-yaml": ".yaml",
    "text/yaml": ".yaml",
}


def _content_type_to_ext(content_type: str) -> str:
    """Map a Content-Type header to a file extension."""
    # Strip charset and parameters: "application/pdf; charset=utf-8" -> "application/pdf"
    mime = content_type.split(";")[0].strip().lower()
    return _CONTENT_TYPE_MAP.get(mime, "")


def _extract_html_title(html: str) -> str:
    """Extract the <title> tag content from HTML."""
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else ""


def _extract_meta_descriptions(html: str) -> str:
    """Extract meta description and og:description from HTML as fallback content."""
    descriptions = []
    for attr, val in [("name", "description"), ("property", "og:description")]:
        for pattern in [
            rf'<meta\s+{attr}=["\']{ val}["\']\s+content=["\'](.*?)["\']\s*/?>',
            rf'<meta\s+content=["\'](.*?)["\']\s+{attr}=["\']{ val}["\']\s*/?>',
        ]:
            m = re.search(pattern, html, re.IGNORECASE)
            if m and m.group(1).strip():
                desc = m.group(1).strip()
                if desc not in descriptions:
                    descriptions.append(desc)
    return "\n".join(descriptions)


def _strip_html(html: str) -> str:
    """Extract main text content from HTML.

    Uses trafilatura for high-quality extraction (handles modern websites,
    removes navigation/ads/sidebars). Falls back to regex-based stripping
    if trafilatura returns nothing (e.g. very short or non-article pages).
    """
    if not html or not html.strip():
        return ""

    # Try trafilatura first — purpose-built content extractor
    try:
        from trafilatura import extract
        text = extract(
            html,
            include_comments=False,
            include_tables=True,
            favor_precision=True,
        )
        if text and len(text.strip()) >= _MIN_TEXT_LENGTH:
            return text.strip()
    except Exception:
        logger.debug("trafilatura extraction failed, falling back to regex", exc_info=True)

    # Fallback: regex-based stripping for pages trafilatura can't handle
    return _strip_html_regex(html)


def _strip_html_regex(html: str) -> str:
    """Regex-based HTML to text fallback — used when trafilatura yields nothing."""
    # Remove <head> block first (meta tags, links, stylesheets)
    html = re.sub(r"<head\b[^>]*>.*?</head>", "", html, flags=re.DOTALL | re.IGNORECASE)
    # Remove HTML comments
    html = re.sub(r"<!--.*?-->", "", html, flags=re.DOTALL)
    # Remove non-content elements (these don't self-nest, safe to pair-match)
    for tag in ("script", "style", "nav", "footer", "header", "noscript", "svg",
                "iframe", "form"):
        html = re.sub(
            rf"<{tag}\b[^>]*>.*?</{tag}>", "", html, flags=re.DOTALL | re.IGNORECASE
        )
    # Remove self-closing non-content tags
    html = re.sub(
        r"<(meta|link|img|source|track|input|select|button)\b[^>]*/?>",
        "", html, flags=re.IGNORECASE,
    )

    # Try to narrow to main content area (avoids sidebars, ads, etc.)
    main_match = re.search(
        r"<main\b[^>]*>(.*)</main>", html, flags=re.DOTALL | re.IGNORECASE
    )
    if main_match:
        html = main_match.group(1)
    else:
        article_match = re.search(
            r"<article\b[^>]*>(.*)</article>", html, flags=re.DOTALL | re.IGNORECASE
        )
        if article_match:
            html = article_match.group(1)

    # Section/article boundaries → double newlines for structure
    html = re.sub(
        r"<(section|article|main|aside)\b[^>]*>", "\n\n", html, flags=re.IGNORECASE
    )
    html = re.sub(r"</(section|article|main|aside)>", "\n\n", html, flags=re.IGNORECASE)
    # Headings
    html = re.sub(
        r"<(h[1-6])\b[^>]*>(.*?)</\1>",
        lambda m: f"\n\n{m.group(2).strip()}\n", html, flags=re.DOTALL | re.IGNORECASE,
    )
    # Block elements → newlines
    html = re.sub(
        r"<(br|p|div|li|tr|blockquote|figcaption|dd|dt)\b[^>]*>",
        "\n", html, flags=re.IGNORECASE,
    )
    html = re.sub(r"<(ul|ol)\b[^>]*>", "\n", html, flags=re.IGNORECASE)
    # Table cells
    html = re.sub(r"<(td|th)\b[^>]*>", " | ", html, flags=re.IGNORECASE)
    # Strip all remaining tags
    html = re.sub(r"<[^>]+>", "", html)
    # Decode HTML entities
    html = html.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    html = html.replace("&quot;", '"').replace("&#39;", "'").replace("&nbsp;", " ")
    html = html.replace("&mdash;", "—").replace("&ndash;", "–").replace("&hellip;", "…")
    html = re.sub(r"&#(\d+);", lambda m: chr(int(m.group(1))), html)
    html = re.sub(r"&#x([0-9a-fA-F]+);", lambda m: chr(int(m.group(1), 16)), html)
    # Clean whitespace
    html = re.sub(r"[ \t]+", " ", html)
    html = re.sub(r" *\n *", "\n", html)
    html = re.sub(r"\n{3,}", "\n\n", html)
    return html.strip()


async def fetch_url_content(url: str) -> tuple[str, str, str]:
    """Fetch content from a URL.

    Returns (text_content, source_type, display_title).
    Raises on failure.
    """
    url_type = _detect_url_type(url)
    logger.info("URL learning: type=%s, url=%s", url_type, url[:120])

    if url_type == "devops_wiki":
        return await _fetch_devops_wiki(url)
    elif url_type == "devops_repo":
        return await _fetch_devops_repo(url)
    elif url_type == "sharepoint":
        return await _fetch_sharepoint(url)
    else:
        return await _fetch_web_page(url)


async def _fetch_devops_wiki(url: str) -> tuple[str, str, str]:
    """Fetch a DevOps wiki page via the API."""
    from src.devops import get_config
    from src.devops.client import DevOpsClient

    m = _DEVOPS_WIKI_RE.search(url)
    if not m:
        raise ValueError("Could not parse DevOps wiki URL")

    config = get_config()
    if not config:
        raise ValueError("Azure DevOps is not configured")

    project = m.group("project")
    wiki_id = m.group("wiki")
    page_path = "/" + unquote(m.group("page")).replace("-", " ")

    client = DevOpsClient(config)
    try:
        await client.authenticate()
        content = await client.get_wiki_page_content(project, wiki_id, page_path)
    finally:
        await client.close()

    if len(content.strip()) < _MIN_TEXT_LENGTH:
        raise ValueError(f"Wiki page has too little content ({len(content.strip())} chars)")

    title = page_path.rsplit("/", 1)[-1].strip()
    return content[:_MAX_CONTENT_LENGTH], "azure_devops", f"Wiki: {title}"


async def _fetch_devops_repo(url: str) -> tuple[str, str, str]:
    """Fetch a file from a DevOps Git repo via the API."""
    from src.devops import get_config
    from src.devops.client import DevOpsClient

    m = _DEVOPS_REPO_RE.search(url)
    if not m:
        raise ValueError("Could not parse DevOps repo URL")

    config = get_config()
    if not config:
        raise ValueError("Azure DevOps is not configured")

    project = m.group("project")
    repo = m.group("repo")
    path = unquote(m.group("path"))

    ext = _get_extension(path)
    if ext in _BINARY_DOC_EXTENSIONS:
        # Binary docs need raw bytes + parser
        content = await _fetch_devops_repo_binary(config, project, repo, path, ext)
    else:
        client = DevOpsClient(config)
        try:
            await client.authenticate()
            content = await client.get_repo_file_content(project, repo, path)
        finally:
            await client.close()

    if len(content.strip()) < _MIN_TEXT_LENGTH:
        raise ValueError(f"File has too little content ({len(content.strip())} chars)")

    return content[:_MAX_CONTENT_LENGTH], "azure_devops", f"{repo}/{path.lstrip('/')}"


async def _fetch_devops_repo_binary(config, project, repo, path, ext) -> str:
    """Fetch a binary file from DevOps repo and parse it."""
    from src.devops.client import DevOpsClient, DEVOPS_BASE, API_VERSION
    from src.connectors.parser import parse_document

    client = DevOpsClient(config)
    try:
        await client.authenticate()
        http = client._get_client()
        url = (
            f"{DEVOPS_BASE}/{config.organization}/{project}"
            f"/_apis/git/repositories/{repo}/items"
        )
        resp = await http.get(
            url,
            params={"path": path, "api-version": API_VERSION},
            headers={"Accept": "application/octet-stream"},
        )
        resp.raise_for_status()
        return parse_document(resp.content, ext)
    finally:
        await client.close()


async def _fetch_sharepoint(url: str) -> tuple[str, str, str]:
    """Fetch a SharePoint document using the Graph API shares endpoint."""
    from src.connectors.config import load_configs
    from src.connectors.parser import parse_document

    # Find a SharePoint connector config to authenticate with
    configs = load_configs()
    sp_config = next((c for c in configs if c.type == "sharepoint"), None)
    if not sp_config:
        logger.info("No SharePoint connector configured, falling back to plain HTTP fetch")
        return await _fetch_web_page(url, source_type="sharepoint")

    # Authenticate via MSAL (same as SharePointConnector)
    import msal
    app = msal.ConfidentialClientApplication(
        client_id=sp_config.client_id,
        client_credential=sp_config.client_secret,
        authority=f"https://login.microsoftonline.com/{sp_config.tenant_id}",
    )
    result = app.acquire_token_for_client(scopes=["https://graph.microsoft.com/.default"])
    if "access_token" not in result:
        raise ValueError(f"SharePoint auth failed: {result.get('error_description', 'unknown')}")

    token = result["access_token"]

    # Use the shares API: encode URL as sharing token
    # https://learn.microsoft.com/en-us/graph/api/shares-get
    encoded = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
    share_token = f"u!{encoded}"

    async with httpx.AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        timeout=60.0,
        follow_redirects=True,
    ) as client:
        # Get the drive item metadata
        meta_url = f"https://graph.microsoft.com/v1.0/shares/{share_token}/driveItem"
        meta_resp = await client.get(meta_url)
        meta_resp.raise_for_status()
        metadata = meta_resp.json()

        file_name = metadata.get("name", "document")
        ext = _get_extension(file_name)

        # Download the content
        content_url = f"https://graph.microsoft.com/v1.0/shares/{share_token}/driveItem/content"
        resp = await client.get(content_url)
        resp.raise_for_status()

    # Parse based on file type
    if ext in _BINARY_DOC_EXTENSIONS:
        text = parse_document(resp.content, ext)
    elif ext in _TEXT_EXTENSIONS:
        text = resp.content.decode("utf-8", errors="replace")
    else:
        content_type = resp.headers.get("content-type", "")
        if "html" in content_type.lower():
            text = _strip_html(resp.text)
        else:
            text = resp.content.decode("utf-8", errors="replace")

    if len(text.strip()) < _MIN_TEXT_LENGTH:
        raise ValueError(f"Document has too little content ({len(text.strip())} chars)")

    return text[:_MAX_CONTENT_LENGTH], "sharepoint", file_name


async def _fetch_web_page(url: str, source_type: str = "web") -> tuple[str, str, str]:
    """Fetch a web page and extract text content."""
    from src.monitors.sources.base import HTTP_HEADERS

    async with httpx.AsyncClient(
        follow_redirects=True, timeout=30.0, headers=HTTP_HEADERS,
    ) as client:
        resp = await client.get(url)
        logger.info(
            "URL fetch response: status=%d, content_type=%s, size=%d, url=%s",
            resp.status_code,
            resp.headers.get("content-type", "unknown")[:60],
            len(resp.content),
            url[:120],
        )
        resp.raise_for_status()

    content_type = resp.headers.get("content-type", "")
    ext = _get_extension(url)

    # Map content-type to file extension for proper parsing
    ext_from_ct = _content_type_to_ext(content_type)

    # Determine the best extension: URL extension > content-type inference
    parse_ext = ext if ext in (_BINARY_DOC_EXTENSIONS | _TEXT_EXTENSIONS) else ext_from_ct

    from src.connectors.parser import parse_document

    if parse_ext in _BINARY_DOC_EXTENSIONS:
        text = parse_document(resp.content, parse_ext)
    elif parse_ext in _TEXT_EXTENSIONS:
        text = resp.content.decode("utf-8", errors="replace")
    elif "text/html" in content_type or "html" in content_type.lower():
        raw_html = resp.text
        text = _strip_html(raw_html)
        # Fallback: if HTML stripping yielded too little (SPA/JS page), use meta descriptions
        if len(text.strip()) < _MIN_TEXT_LENGTH:
            meta = _extract_meta_descriptions(raw_html)
            page_title = _extract_html_title(raw_html)
            fallback_parts = [p for p in [page_title, meta, text.strip()] if p]
            text = "\n\n".join(fallback_parts)
            logger.info("HTML stripping yielded %d chars, using meta fallback", len(text.strip()))
    elif "text/plain" in content_type or "text/markdown" in content_type:
        text = resp.text
    else:
        # Last resort: try plain text
        text = resp.text

    logger.info("URL text extracted: %d chars (content_type=%s, ext=%s)", len(text.strip()), content_type[:40], ext)

    if len(text.strip()) < _MIN_TEXT_LENGTH:
        raise ValueError(f"Page has too little content ({len(text.strip())} chars)")

    # Try to get a meaningful title: <title> tag > URL path > hostname
    title = _extract_html_title(resp.text) if "html" in content_type.lower() else ""
    if not title:
        parsed = urlparse(url)
        path = unquote(parsed.path).rstrip("/")
        title = path.rsplit("/", 1)[-1] if path else parsed.netloc

    return text[:_MAX_CONTENT_LENGTH], source_type, title
