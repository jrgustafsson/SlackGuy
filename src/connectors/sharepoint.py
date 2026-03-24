"""SharePoint connector using Microsoft Graph API."""

import logging

import httpx
import msal

from src.connectors.base import BaseConnector, DocumentInfo
from src.connectors.config import ConnectorConfig

logger = logging.getLogger(__name__)

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = ["https://graph.microsoft.com/.default"]


class SharePointConnector(BaseConnector):
    def __init__(self, config: ConnectorConfig):
        super().__init__(config)
        self._token: str | None = None
        self._client: httpx.AsyncClient | None = None
        self._msal_app = msal.ConfidentialClientApplication(
            client_id=config.client_id,
            client_credential=config.client_secret,
            authority=f"https://login.microsoftonline.com/{config.tenant_id}",
        )

    async def authenticate(self) -> None:
        result = self._msal_app.acquire_token_for_client(scopes=GRAPH_SCOPE)
        if "access_token" not in result:
            error = result.get("error_description", result.get("error", "Unknown error"))
            raise RuntimeError(f"SharePoint auth failed: {error}")
        self._token = result["access_token"]
        self._client = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {self._token}"},
            timeout=60.0,
        )
        logger.info("SharePoint connector '%s' authenticated", self.config.name)

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("Not authenticated. Call authenticate() first.")
        return self._client

    async def _get_json(self, url: str) -> dict:
        client = self._get_client()
        resp = await client.get(url)
        resp.raise_for_status()
        return resp.json()

    async def _list_drive_items(self, drive_id: str, folder_path: str = "") -> list[dict]:
        """Recursively list files in a drive, optionally under a folder path."""
        if folder_path:
            url = f"{GRAPH_BASE}/drives/{drive_id}/root:/{folder_path}:/children"
        else:
            url = f"{GRAPH_BASE}/drives/{drive_id}/root/children"

        items: list[dict] = []
        while url:
            data = await self._get_json(url)
            for item in data.get("value", []):
                if "folder" in item:
                    # Recurse into subfolders
                    child_items = await self._list_drive_items(
                        drive_id, item.get("parentReference", {}).get("path", "").split("root:")[-1].lstrip("/") + "/" + item["name"]
                        if folder_path else item["name"]
                    )
                    items.extend(child_items)
                elif "file" in item:
                    items.append(item)
            url = data.get("@odata.nextLink")

        return items

    async def list_documents(self) -> list[DocumentInfo]:
        docs: list[DocumentInfo] = []
        max_size = self.config.max_file_size_mb * 1024 * 1024
        allowed_ext = set(self.config.file_extensions)

        drive_ids = list(self.config.drive_ids)

        # If site_ids given but no drive_ids, discover ALL document libraries per site
        if self.config.site_ids and not drive_ids:
            for site_id in self.config.site_ids:
                data = await self._get_json(f"{GRAPH_BASE}/sites/{site_id}/drives")
                for drive in data.get("value", []):
                    drive_ids.append(drive["id"])
                    logger.info(
                        "Discovered document library: '%s' (id=%s) in site %s",
                        drive.get("name", "?"), drive["id"], site_id,
                    )

        for drive_id in drive_ids:
            folder_paths = self.config.folder_paths or [""]
            for folder_path in folder_paths:
                try:
                    items = await self._list_drive_items(drive_id, folder_path)
                except httpx.HTTPStatusError as e:
                    if e.response.status_code == 404:
                        logger.debug(
                            "Folder '%s' not found in drive %s (expected — not all libraries have all folders)",
                            folder_path, drive_id,
                        )
                    else:
                        logger.error(
                            "Failed to list drive %s path '%s': %s", drive_id, folder_path, e
                        )
                    continue

                for item in items:
                    name = item.get("name", "")
                    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
                    size = item.get("size", 0)

                    if ext not in allowed_ext:
                        continue
                    if size > max_size:
                        logger.debug("Skipping %s — too large (%d bytes)", name, size)
                        continue

                    modified_by = ""
                    if item.get("lastModifiedBy", {}).get("user"):
                        modified_by = item["lastModifiedBy"]["user"].get("displayName", "")

                    docs.append(
                        DocumentInfo(
                            external_id=item["id"],
                            title=name,
                            web_url=item.get("webUrl", ""),
                            modified_at=item.get("lastModifiedDateTime", ""),
                            modified_by=modified_by,
                            size_bytes=size,
                            file_extension=ext,
                        )
                    )

        logger.info(
            "SharePoint '%s': found %d documents across %d drive(s)",
            self.config.name, len(docs), len(drive_ids),
        )
        return docs

    async def download_document(self, doc: DocumentInfo) -> bytes:
        client = self._get_client()
        # Find the drive ID for this item — search across configured drives
        for drive_id in await self._resolve_drive_ids():
            url = f"{GRAPH_BASE}/drives/{drive_id}/items/{doc.external_id}/content"
            resp = await client.get(url, follow_redirects=True)
            if resp.status_code == 200:
                logger.info(
                    "Downloaded '%s' (%d bytes, url=%s)",
                    doc.title, len(resp.content), doc.web_url,
                )
                return resp.content
        raise RuntimeError(f"Could not download document: {doc.title} ({doc.external_id})")

    async def _resolve_drive_ids(self) -> list[str]:
        if self.config.drive_ids:
            return self.config.drive_ids
        drive_ids = []
        for site_id in self.config.site_ids:
            data = await self._get_json(f"{GRAPH_BASE}/sites/{site_id}/drives")
            for drive in data.get("value", []):
                drive_ids.append(drive["id"])
        return drive_ids

    async def upload_file(
        self,
        drive_id: str,
        folder_path: str,
        filename: str,
        content: bytes,
        content_type: str = "text/markdown",
    ) -> dict:
        """Upload or overwrite a file in a SharePoint drive.

        Uses the simple upload endpoint (files < 4 MB).
        Creates the file if it doesn't exist, overwrites if it does.
        Returns the Graph API response with 'id', 'webUrl', 'eTag'.
        """
        client = self._get_client()
        if folder_path:
            path = f"{folder_path}/{filename}"
        else:
            path = filename
        url = f"{GRAPH_BASE}/drives/{drive_id}/items/root:/{path}:/content"
        resp = await client.put(
            url,
            content=content,
            headers={"Content-Type": content_type},
        )
        resp.raise_for_status()
        result = resp.json()
        logger.info(
            "Uploaded '%s' to drive %s (%d bytes, url=%s)",
            path, drive_id, len(content), result.get("webUrl", ""),
        )
        return result

    async def list_drive_items_flat(self, drive_id: str) -> list[dict]:
        """List all files in a drive recursively. Public wrapper for sync_publish_drive."""
        return await self._list_drive_items(drive_id)

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None
