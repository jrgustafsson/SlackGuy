# Document Publishing

Publish knowledge base learnings as structured markdown documents to a dedicated SharePoint document library. The bot and humans collaborate on the same documents — the bot generates content, humans review and edit, and edits flow back into the knowledge base.

## How It Works

```
Bot generates .md files ──→ Dedicated SharePoint library
                                 ↕ humans read, edit, add new .md files
Dedicated sync job (30m) ←── monitors the library
         ↓
Ingests changes into knowledge base
         ↓
Next auto-refresh incorporates corrections
```

## Setup

### 1. Find Your SharePoint Site ID

You need your site ID to look up drive IDs and grant permissions. Open [Microsoft Graph Explorer](https://developer.microsoft.com/en-us/graph/graph-explorer) and sign in with your admin account.

**Important: Enable permissions first.** In Graph Explorer, click the **Modify permissions** tab and consent to `Sites.Read.All`. Without this, site queries return empty results even for admins.

**Option A — Search for your site by name:**

```
GET https://graph.microsoft.com/v1.0/sites?search=Internal
```

Replace `Internal` with part of your site name. The response lists matching sites with their `id` fields.

**Option B — Look up by URL (most reliable):**

If your SharePoint URL is `https://contoso.sharepoint.com/sites/Internal`:

```
GET https://graph.microsoft.com/v1.0/sites/contoso.sharepoint.com:/sites/Internal
```

**Option C — List all sites:**

```
GET https://graph.microsoft.com/v1.0/sites?search=*
```

The site `id` looks like: `contoso.sharepoint.com,0eb92b56-3f1d-4514-8808-8c55e7afae2f,97d94652-e44e-464c-aa37-8302bc79851a`

This compound format (`hostname,siteGuid,webGuid`) is what Graph API uses everywhere. Save it — you'll need it in the next steps.

**Verify it works:**

```
GET https://graph.microsoft.com/v1.0/sites/{site-id}?$select=displayName,webUrl
```

Should return your site name and URL.

### 2. Create a Dedicated Document Library

In SharePoint, create a new document library for the bot:

1. Go to your SharePoint site in the browser
2. Click **New** → **Document library**
3. Name it (e.g. "KnowledgeBot") and create it

### 3. Find the Drive ID

List all document libraries (drives) on your site:

```
GET https://graph.microsoft.com/v1.0/sites/{site-id}/drives?$select=id,name,driveType,webUrl
```

You can also use the URL-based format:

```
GET https://graph.microsoft.com/v1.0/sites/contoso.sharepoint.com:/sites/Internal:/drives
```

**Example response:**

```json
{
  "value": [
    {
      "id": "b!VivpDh0_FEWICIXF56-uH1JG2Zd...",
      "name": "Documents",
      "driveType": "documentLibrary",
      "webUrl": "https://contoso.sharepoint.com/sites/Internal/Shared%20Documents"
    },
    {
      "id": "b!VivpDh0_FEWICIXF56-uH2abc3d...",
      "name": "KnowledgeBot",
      "driveType": "documentLibrary",
      "webUrl": "https://contoso.sharepoint.com/sites/Internal/KnowledgeBot"
    }
  ]
}
```

Copy the `id` of the library you created (e.g. "KnowledgeBot"). This is your `PUBLISH_DRIVE_ID`.

**Troubleshooting empty results:** If `drives` returns `"value": []`, make sure you've consented to `Sites.Read.All` in Graph Explorer's **Modify permissions** tab. Without this permission, you can see site metadata but not its drives.

### 4. Configure App Permissions

The bot's Azure AD app registration needs write access. Use `Sites.Selected` for security — this restricts the app to only the sites you explicitly grant access to.

1. Go to **Azure Portal** → **App registrations** → select your app
2. Go to **API permissions** → **Add a permission**
3. Select **Microsoft Graph** → **Application permissions**
4. Add `Sites.Selected`
5. If you previously had `Sites.Read.All`, you can keep it alongside `Sites.Selected`, or remove it if the bot only needs access to selected sites
6. Click **Grant admin consent**

### 5. Grant Site-Level Write Access

With `Sites.Selected`, you must explicitly grant the app access to each site. Use Graph Explorer or PowerShell:

**Option A: Graph Explorer** (recommended)

In Graph Explorer, run this as a POST request:

```
POST https://graph.microsoft.com/v1.0/sites/{site-id}/permissions
Content-Type: application/json

{
  "roles": ["write"],
  "grantedToIdentities": [{
    "application": {
      "id": "<your-app-client-id>",
      "displayName": "KnowledgeBot"
    }
  }]
}
```

Replace `{site-id}` with your full site ID and `<your-app-client-id>` with the client ID from your app registration.

**Note:** You need `Sites.FullControl.All` delegated permission in Graph Explorer to run this. Consent to it in the **Modify permissions** tab.

**Verify the permission was granted:**

```
GET https://graph.microsoft.com/v1.0/sites/{site-id}/permissions
```

**Option B: PowerShell**

```powershell
Install-Module PnP.PowerShell
Connect-PnPOnline -Url "https://contoso.sharepoint.com/sites/Internal" -Interactive
Grant-PnPAzureADAppSitePermission -AppId "<your-app-client-id>" -DisplayName "KnowledgeBot" -Permissions Write
```

### 6. Configure Environment Variables

Add these to your `.env` file:

```env
# ── Document Publishing ──────────────────────────────────────────────

# Required: Drive ID of the dedicated library (from step 3)
PUBLISH_DRIVE_ID=b!VivpDh0_FEWICIXF56-uH2abc3d...

# Optional: Default subfolder within the drive (empty = drive root)
# The bot can also create subfolders via "doc publish <topic> to <folder>"
PUBLISH_FOLDER=

# Optional: How often to sync human edits back (default: 30 minutes)
PUBLISH_SYNC_INTERVAL_MINUTES=30
```

The bot reuses credentials from your existing SharePoint connector (`CONNECTOR_<NAME>_*` env vars). No additional credentials needed.

**Full .env example with connector + publishing:**

```env
# SharePoint connector (already configured for reading)
CONNECTOR_TEAMSP_TYPE=sharepoint
CONNECTOR_TEAMSP_TENANT_ID=your-tenant-id
CONNECTOR_TEAMSP_CLIENT_ID=your-client-id
CONNECTOR_TEAMSP_CLIENT_SECRET=your-client-secret
CONNECTOR_TEAMSP_SITE_IDS=contoso.sharepoint.com,guid1,guid2

# Document publishing (uses TEAMSP credentials, writes to dedicated library)
PUBLISH_DRIVE_ID=b!VivpDh0_FEWICIXF56-uH2abc3d...
```

### 7. Restart the Bot

```bash
docker compose up -d --build
```

Check logs for confirmation:

```
Document publishing enabled (drive=b!VivpDh0_..., sync every 30m)
```

## Usage

### Publish a Document

```
@bot doc publish Acme Corp
@bot doc publish OTA updates to IoT/Hardware
@bot doc publish CRM setup to Sales/Onboarding
```

The bot:
1. Searches the knowledge base for the topic
2. Generates a structured markdown document via LLM
3. Uploads it to the configured SharePoint library
4. Creates folders automatically if specified

### List Published Documents

```
@bot doc list
```

### Force Re-generate

```
@bot doc refresh Acme Corp
```

### Enable Auto-refresh

```
@bot doc auto Acme Corp every 24h
```

The bot re-generates the document periodically, incorporating new learnings.

### Stop Tracking

```
@bot doc remove Acme Corp
```

Removes tracking only — the file on SharePoint is not deleted.

## Two-Way Collaboration

### Human Edits

When a human edits a published document on SharePoint:
1. The dedicated sync job detects the change (content hash differs)
2. The edited content is ingested into the knowledge base
3. On the next auto-refresh, the bot incorporates the corrections

### Human-Created Documents

Any `.md` file placed in the library by a human is also ingested into the knowledge base. The library acts as a shared knowledge workspace.

### Loop Prevention

The bot tracks the content hash of each document it publishes. During sync:
- If the hash matches → skip (bot's own unchanged output)
- If the hash differs → ingest (human edited the document)

This prevents the bot from re-ingesting its own output as new knowledge.

## Document Structure

Published documents follow this structure:

```markdown
# Topic Name

> Last updated: 2026-03-24 14:30 CET | Generated by KnowledgeBot

## Overview
Brief summary of the topic...

## Section 1
Detailed content organized by subtopic...

## Section 2
More content...

---

## Sources

| # | Date | Author | Summary |
|---|------|--------|---------|
| 1 | 2026-03-20 | Johan | Acme switched to quarterly billing |
| 2 | 2026-03-18 | SharePoint | Contract terms document |

---
*Auto-generated by KnowledgeBot. Human edits are welcome and will be preserved.*
```

## Troubleshooting

| Issue | Solution |
|-------|----------|
| "PUBLISH_DRIVE_ID not configured" | Set the `PUBLISH_DRIVE_ID` env var and restart |
| "No SharePoint connector configured" | Set up a SharePoint connector (`CONNECTOR_<NAME>_*` env vars) |
| 403 on upload | App needs `Sites.Selected` permission + site-level write grant (step 5) |
| Empty drives list in Graph Explorer | Consent to `Sites.Read.All` in Graph Explorer's **Modify permissions** tab |
| Documents not syncing back | Check `PUBLISH_SYNC_INTERVAL_MINUTES` and logs for "Publish drive sync" |
| Bot re-ingesting its own output | Verify `published_documents` table has correct content hash |
| Permission grant fails (403) | You need `Sites.FullControl.All` delegated permission in Graph Explorer to grant site permissions |

## Quick Reference: Graph Explorer Queries

| What | Query |
|------|-------|
| Search for sites | `GET /v1.0/sites?search=Internal` |
| Lookup site by URL | `GET /v1.0/sites/contoso.sharepoint.com:/sites/Internal` |
| Verify site ID | `GET /v1.0/sites/{site-id}?$select=displayName,webUrl` |
| List drives (libraries) | `GET /v1.0/sites/{site-id}/drives?$select=id,name,webUrl` |
| List files in a drive | `GET /v1.0/drives/{drive-id}/root/children` |
| Check site permissions | `GET /v1.0/sites/{site-id}/permissions` |
