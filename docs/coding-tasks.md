# Coding Tasks — Automated Work Item Implementation

Coding tasks let the bot pick up Azure DevOps work items, implement them using Claude Code CLI in an isolated git worktree, push a feature branch, and create a draft pull request — all linked back to the original work item.

## Prerequisites

### 1. Azure DevOps Authentication

Coding tasks use the **same Azure DevOps credentials** as the rest of the bot. Both auth methods work:

**Option A: PAT** (`AZURE_DEVOPS_PAT`) — PAT is embedded in the git clone URL. Must have these scopes:

| Scope | Required for |
|---|---|
| **Code (Read & Write)** | `git clone` and `git push` to feature branches |
| **Work Items (Read & Write)** | Updating work item state and adding comments |
| **Pull Request Threads (Read & Write)** | Creating draft pull requests via the API |

**Option B: Service principal** (`AZURE_DEVOPS_TENANT_ID` + `CLIENT_ID` + `CLIENT_SECRET`) — The bot acquires a bearer token via MSAL and passes it to git via `http.extraHeader`. This is the same service principal already used for reading repos, wikis, and work items. Ensure it has **Code (Read & Write)** permission in the Azure DevOps project settings.

> **No extra configuration needed** — if your bot already reads from Azure DevOps, the same credentials work for coding tasks. The only requirement is that the account has write access to code (push branches, create PRs).

### 2. Claude Code Authentication

Claude Code (the AI that writes the code) needs its own authentication. There are two options:

#### Option A: Claude Code Max subscription (default, recommended)

Uses your personal Max subscription — no per-token API costs for the coding work.

**First-time setup** (after deploying the bot):

```bash
# Find your bot container name
docker compose ps

# Log in to Claude Code inside the container
docker exec -it <bot-container> claude login
```

This prints a URL. Open it in your browser, log in with your Anthropic account, and authorize. The session is stored in the `claude_auth` Docker volume and persists across container restarts and rebuilds.

**Re-authentication**: If the session expires (usually after a few weeks), run `docker exec -it <bot-container> claude login` again.

**Verify it works**:

```bash
docker exec -it <bot-container> claude -p "Say hello" --output-format json
```

#### Option B: Anthropic API key

Uses the same `ANTHROPIC_API_KEY` that the bot already has. Simple, no login needed, but every Claude Code run costs API credits.

Set in `.env`:
```
CODING_CLAUDE_AUTH=api
```

### 3. Docker

The Docker image includes `git`, `Node.js 20`, and `@anthropic-ai/claude-code`. Three named volumes persist across restarts:

| Volume | Mount | Purpose |
|---|---|---|
| `git_repos` | `/app/repos` | Cloned repositories |
| `claude_auth` | `/root/.claude` | Claude Code login session |

### Environment Variables

| Variable | Default | Description |
|---|---|---|
| `CODING_CLAUDE_AUTH` | `max` | `max` = use Max subscription (login via docker exec), `api` = use `ANTHROPIC_API_KEY` |
| `CODING_REPOS_DIR` | `/app/repos` | Where cloned repos are stored |
| `CODING_DEFAULT_TIMEOUT_MINUTES` | `15` | Max time Claude Code can run per work item |
| `CODING_MAX_CONCURRENT` | `1` | Max parallel coding runs |
| `CODING_ALLOWED_TOOLS` | `Edit,Write,Bash(git diff:*,git log:*,git status:*)` | Claude Code tool restrictions |
| `CODING_INTERACTIVE_DEFAULT` | `false` | Scheduled runs always use fire-and-forget |
| `CODING_SESSION_TIMEOUT_HOURS` | `24` | Auto-cleanup idle interactive sessions |
| `CODING_KB_CONTEXT_ENABLED` | `true` | Pre-fetch KB context for coding prompts |

## Quick Start

### 1. Tag work items in Azure DevOps

Add the tag `autocode` (or any tag you choose) to work items you want the bot to pick up. Only work items in `New`, `To Do`, or `Approved` state will be processed.

### 2. Set up the coding task via Slack

**Option A: Explicit repo** — use when you know which repo the work goes to:

```
@bot code add Oxiom/myRepo tag:autocode every 6h: -> #dev-channel
```

**Option B: Auto-detect repo** — use when a project has multiple repos:

```
@bot code add Oxiom tag:autocode every 6h: -> #dev-channel
```

When no repo is specified, the bot determines the repo per work item (see [Repo resolution](#repo-resolution) below).

### 3. Or trigger manually

```
@bot code run code-oxiom-myrepo
@bot code run code-oxiom-myrepo #12345
```

The first form polls for all eligible work items. The second targets a specific work item ID, bypassing the tag filter.

## Repo Resolution

When a coding task doesn't specify a repo (or you want per-work-item routing), the bot determines the correct repo using this priority order:

| Priority | Method | Example |
|---|---|---|
| 1 | **Explicit repo in config** | `code add Oxiom/myRepo ...` → always uses `myRepo` |
| 2 | **`repo:<name>` tag** | Work item tagged `autocode; repo:frontend` → uses `frontend` |
| 3 | **Tag matches repo name** | Work item tagged `autocode; iot-gateway` and repo named `iot-gateway` exists → uses it |
| 4 | **Area Path match** | Work item Area Path `Oxiom\Backend` → matches repo named `Backend` |
| 5 | **Single-repo project** | If the project has exactly one repo, uses it automatically |

If none of these match, the work item is skipped with an error message explaining what was tried.

### Tips for multi-repo projects

- **Simplest**: If your project has one repo, just use `code add Oxiom tag:autocode ...` — it auto-detects.
- **Tag with repo name**: Tag the work item with both `autocode` and the repo name (e.g. `autocode; iot-gateway`). The bot checks all tags against available repo names.
- **`repo:` prefix**: If a tag might be ambiguous, use the explicit `repo:frontend` format.
- **Area paths**: Set your work item Area Paths to match repo names (e.g. `MyProject\frontend`, `MyProject\backend`).
- **Separate configs**: Create one coding task per repo with different tags: `code add Oxiom/frontend tag:autocode-fe ...` and `code add Oxiom/backend tag:autocode-be ...`.

## End-to-End Example

Here's a complete example showing how to go from a work item to a merged PR.

### Step 1: Create a well-written work item in Azure DevOps

```
Project:     globalConnectivity (alias: Oxiom)
Type:        Task
Title:       Add retry logic to sensor data upload
Tags:        autocode; iot-gateway
State:       New

Description:
The upload_sensor_data() function in src/sensors/upload.py currently fails
silently when the API returns a 5xx error.

Requirements:
- Add exponential backoff retry with max 3 attempts, starting at 1 second delay
- Log a warning on each retry with the attempt number and error status code
- After all retries exhausted, raise a SensorUploadError with the last status code
- Add unit tests in tests/test_upload.py covering retry and final failure scenarios
```

The description tells Claude Code **exactly what to do** — which file, which function, what behavior to add, and what tests to write. The `iot-gateway` tag matches the repo name in the project, so the bot knows which repo to check out. (You could also use `repo:iot-gateway` for the explicit prefix form.)

### Step 2: Set up the coding task (one-time)

```
@bot code add Oxiom tag:autocode every 6h: -> #dev-oxiom
```

This creates a task named `code-globalconnectivity` that polls every 6 hours.

### Step 3: What happens automatically

The bot picks up the work item and posts to `#dev-oxiom`:

```
🤖 Starting work on #12345: Add retry logic to sensor data upload
   Repo: globalConnectivity/iot-gateway
```

Behind the scenes:
1. Work item #12345 state → `Active`, comment added
2. `git clone`/`fetch` the `iot-gateway` repo
3. Detect default branch (e.g. `main`)
4. `git worktree add -b autocode/12345-add-retry-logic ... origin/main`
5. Claude Code runs in the worktree:
   - Reads `src/sensors/upload.py` to understand current code
   - Adds retry logic with exponential backoff
   - Creates `tests/test_upload.py` with test cases
   - Runs `pytest tests/test_upload.py` to verify
   - Fixes any test failures
6. `git add -A && git commit -m "autocode: Add retry logic to sensor data upload (#12345)"`
7. `git push` to branch `autocode/12345-add-retry-logic`
8. Creates **draft PR** targeting `main`, linked to work item #12345
9. Comments on work item with PR URL
10. Cleans up worktree

Result posted to Slack:

```
✅ Coding complete: #12345 Add retry logic to sensor data upload
   Branch: autocode/12345-add-retry-logic | Files: 2 | Duration: 47s
   Draft PR: https://dev.azure.com/org/globalConnectivity/_git/iot-gateway/pullrequest/789
```

### Step 4: Human review

The PR is a **draft** — it won't merge automatically. A developer:
1. Reviews the code changes in the PR
2. Checks that tests pass in CI
3. Marks the PR as ready and approves
4. Merges

### Or trigger it manually

Skip the polling schedule and run for a specific work item:

```
@bot code run code-globalconnectivity #12345
```

## Interactive Mode

For complex tasks that need iteration, use `--interactive` (or `-i`) to start a conversational coding session in a Slack thread:

```
@bot code run code-oxiom #12345 --interactive
```

### How it works

1. The bot pre-fetches relevant context from the knowledge base (e.g. "sensor protocol" learnings).
2. Claude Code runs with the work item description + KB context.
3. Claude Code's output is classified as **complete** or **has questions**.
4. If Claude Code has questions, they are posted to the Slack thread.
5. You reply in the thread — the bot resumes Claude Code with your answer (using `--resume <session_id>`).
6. Repeat until the task is done.
7. Say **"create PR"** in the thread to commit, push, and create a draft PR.
8. Or say **"cancel"** to discard the work and reset the work item.

### Thread commands

| Reply | Action |
|---|---|
| *(any text)* | Resume Claude Code with your reply as input |
| `create PR` / `looks good` / `ship it` | Finalize: commit, push, create draft PR |
| `cancel` / `abort` | Cancel: cleanup worktree, reset work item state |

### Session lifecycle

- **Worktree persists** between iterations (not cleaned up while waiting).
- **Semaphore released** while waiting for replies (doesn't block other coding work).
- **Stale sessions** are auto-cleaned after 24 hours of inactivity (configurable via `CODING_SESSION_TIMEOUT_HOURS`).
- Sessions survive bot restarts — thread replies still work.
- Use `code sessions` to list active sessions and `code cancel <name>` to force-cancel.

### KB context

In interactive mode, the bot searches the knowledge base for relevant context before each Claude Code invocation. This helps Claude Code understand team-specific conventions, patterns, and domain knowledge. Disable with `CODING_KB_CONTEXT_ENABLED=false`.

## Slack Commands

| Command | Description |
|---|---|
| `code add <project>/<repo> [tag:<tag>] <schedule>: [-> #channel]` | Set up a coding task |
| `code add "My Project/My Repo" tag:autocode every 6h:` | Use quotes for names with spaces |
| `code list` | Show all coding task configs |
| `code run <name>` | Trigger immediate poll for eligible work items |
| `code run <name> #12345` | Run for a specific work item (skips tag filter) |
| `code run <name> #12345 --interactive` | Run in interactive mode (Slack thread conversation) |
| `code sessions` | List active interactive sessions |
| `code cancel <name>` | Cancel an active interactive session |
| `code pause <name>` | Pause scheduled polling |
| `code resume <name>` | Resume polling |
| `code remove <name>` | Delete coding task config |
| `code history <name>` | Show last 10 runs with status, files, PR links |
| `code repos` | List all repos across all projects |
| `code repos Oxiom` | List repos in a specific project |

### Schedule formats

Same as scheduled tasks:
- `every 5m`, `every 6h`, `every 2d`
- `daily 09:00`, `weekdays 14:00`
- `cron 0 */6 * * *`

### Repos with spaces in the name

Wrap the entire `project/repo` in quotes:

```
@bot code add "globalConnectivity/My Cool Repo" tag:autocode every 6h: -> #dev
```

Project aliases work as expected — if you have `AZURE_DEVOPS_PROJECT_ALIASES=Oxiom:globalConnectivity`, then:

```
@bot code add Oxiom/myRepo tag:autocode every 6h:
```

resolves `Oxiom` to `globalConnectivity` before querying Azure DevOps.

## How It Works

### Pipeline flow (per work item)

```
1. Query DevOps for work items with tag, state = New/To Do/Approved
2. Set work item state → Active, add comment "Bot is working on this"
3. Notify Slack: "Starting work on #12345: Title"
4. git clone / git fetch the repo (shallow clone on first run)
5. Detect the remote's default branch (main, master, develop, etc.)
6. git worktree add -b autocode/12345-slugified-title ... origin/<default>
7. Run Claude Code CLI inside the worktree with the work item as prompt
8. If changes: git add + commit + push to feature branch
9. Create draft PR targeting the default branch, linked to work item #12345
10. Add comment on work item with PR link
11. Clean up worktree
12. Notify Slack with result (PR link, files changed, duration)
13. Record run in coding_runs table
```

### Git branching strategy

- The bot **always detects the remote's default branch** (`origin/HEAD`) — it never assumes `main` or `master`.
- Each work item gets its own feature branch: `autocode/<work-item-id>-<slugified-title>`.
- The worktree branches from `origin/<default>` so it always starts from the latest code.
- The PR targets the default branch.
- Feature branches are pushed with `git push <url> HEAD:refs/heads/autocode/...` — the bot never pushes to the default branch.

Default branch detection uses three strategies in order:
1. `git symbolic-ref refs/remotes/origin/HEAD` (set by `git clone`)
2. `git remote set-head origin --auto` (queries the remote)
3. Fallback: checks if `origin/main`, `origin/master`, or `origin/develop` exists

### Work item linking

PRs are linked to work items in three ways:

1. **API-level link**: The `workItemRefs` parameter in the create PR API call creates a bidirectional link visible in both the PR sidebar and the work item's "Development" section.
2. **PR description**: Contains `## Work Item #12345: Title` at the top.
3. **Work item comment**: A comment is added to the work item with the draft PR URL.

### Claude Code sandboxing

Claude Code runs with restricted tools:

```
--allowedTools Edit,Write,Bash(git diff:*,git log:*,git status:*)
```

This means Claude Code can:
- Read and edit files in the worktree
- Create new files
- Run `git diff`, `git log`, `git status` (read-only git)

It **cannot**:
- Run arbitrary shell commands
- Make network requests
- Access files outside the worktree
- Modify git state (no `git commit`, `git push`, `git checkout`)

## Safety

### Secrets isolation

Claude Code runs as a subprocess. The bot's own environment contains secrets (Slack tokens, API keys, database passwords, DevOps PAT). To prevent leakage:

**Environment allowlisting** (`_build_env()` in `runner.py`): Instead of copying all env vars and trying to remove secrets, the runner starts from an **empty environment** and only adds variables matching a safe prefix allowlist (`PATH`, `HOME`, `NODE_*`, etc.). Any variable containing `KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `PAT`, `CREDENTIAL`, `AUTH`, or matching service-specific patterns (`SLACK_*`, `ANTHROPIC_*`, `CONNECTOR_*`, `EXT_DB_*`, etc.) is blocked — even from the allowlist. This means new secrets added to `.env` in the future are blocked by default.

**In `max` auth mode** (default), even `ANTHROPIC_API_KEY` is stripped. Claude Code uses its stored OAuth session from `/root/.claude` instead.

### Tool restrictions

Claude Code runs with `--allowedTools` that control which tools it can use. The default profile includes test runners so Claude Code can verify its changes:

**Default (with testing):**
```
Edit, Write, Bash(
  git diff:*, git log:*, git status:*, git show:*,
  npm test:*, npm run:*, npx:*,
  python:*, python3:*, pytest:*, pip install:*,
  node:*,
  ls:*, cat:*, find:*, grep:*, head:*, tail:*, wc:*
)
```

This lets Claude Code:
- Edit and create files
- Run git read commands
- Run tests (`npm test`, `pytest`, `python -m unittest`, etc.)
- Install test dependencies (`pip install`, `npm install` via npx)
- Read files and navigate the repo (`ls`, `cat`, `grep`, etc.)

**What it still cannot do:**
- Run `curl`, `wget`, or any network tool — no data exfiltration
- Run `env`, `printenv`, `set` — but this doesn't matter because secrets are already stripped from the environment (see above)
- Use `WebFetch` or `Read` (Claude Code's built-in tools) — not in the allowlist
- Run arbitrary binaries not in the allowlist

**Restricted profile** (no test runners): If you don't want Claude Code running any commands beyond read-only git, set in `.env`:

```
CODING_ALLOWED_TOOLS=Edit,Write,Bash(git diff:*,git log:*,git status:*)
```

**Why test runners are safe with env stripping**: Even though `python` and `node` can do anything a shell can, the subprocess environment has been scrubbed of all secrets. Running `python -c "import os; print(os.environ)"` only shows `PATH`, `HOME`, `NODE_*` etc. — no tokens, no passwords, no API keys. The primary risk of test runners is network access (e.g. `python -c "import urllib..."`), but there are no secrets to exfiltrate.

**Remaining risk**: `Edit` and `Write` can technically target files outside the worktree using absolute paths (e.g. `/app/src/main.py`). Mitigations:
- The prompt explicitly instructs Claude Code to only modify files within the working directory.
- All changes go through a draft PR that requires human review.
- The bot restarts from the Docker image on redeploy, so container filesystem changes are not persistent (only mounted volumes: logs, repos, claude auth).

### Git safety

| Concern | How it's handled |
|---|---|
| Default branch protection | Worktree always branches from `origin/<default>`; push only to `autocode/*` branches |
| Git credential exposure | PAT is stripped from all log output by `_sanitize_output()` |
| Human review required | PRs are always created as **draft** — merge requires human approval |

### Operational safety

| Concern | How it's handled |
|---|---|
| Parallel safety | `asyncio.Semaphore` (default 1) prevents parallel runs |
| Timeout | Claude Code killed after N minutes (default 15), worktree cleaned up |
| Orphan cleanup | Stale worktrees can be cleaned up on restart |
| Double-processing | Skips work items already `Active`/`In Progress`/`Closed`/`Done` |
| Docker isolation | The bot container has no host volume mounts, no Docker socket access |

### What is NOT protected

Be aware of these limitations:

1. **File writes within the container**: Claude Code runs as root inside the container. `Edit`/`Write` could target `/app/src/` (the bot's code) or `/root/.claude/` (auth session). Since the bot restarts from the image on redeploy, persistent damage requires modifying a mounted volume.
2. **Prompt injection from work items**: A malicious work item description could instruct Claude Code to do something unintended. The `--allowedTools` restriction limits the blast radius, but a human should review all draft PRs before merging.
3. **Claude Code session**: In `max` mode, the stored OAuth session in `claude_auth` volume could theoretically be used outside the bot. Protect access to the Docker host.

## Work Item Preparation Tips

Write clear, specific work item descriptions for best results:

**Good:**
```
Title: Add retry logic to sensor data upload

Description:
The upload_sensor_data() function in src/sensors/upload.py currently fails
silently when the API returns a 5xx error. Add exponential backoff retry
(max 3 attempts, starting at 1s delay) and log warnings on retry.
```

**Bad:**
```
Title: Fix the upload thing
Description: It doesn't work sometimes
```

The bot passes the work item title and description (HTML stripped) directly to Claude Code as a prompt. More detail = better implementation.

## Monitoring

### Slack notifications

The bot posts to the configured channel at each stage:
- **Start**: `:robot_face: Starting work on #12345: Title`
- **Success**: `:white_check_mark: Coding complete: #12345 Title` with branch, file count, duration, PR link
- **No changes**: `:grey_question: No changes made: #12345 Title`
- **Error**: `:x: Coding failed: #12345 Title` with error message

### Run history

```
@bot code history code-oxiom-myrepo
```

Shows last 10 runs with status, work item ID, files changed, PR links, duration, and errors.

### Database

Execution history is stored in the `coding_runs` table (auto-cleaned after 30 days):
- `task_name`, `work_item_id`, `work_item_title`
- `status` (success / no_changes / error / skipped / waiting_for_reply / cancelled / timed_out)
- `branch_name`, `pr_url`, `files_changed`, `duration_seconds`
- `claude_output` (first 5000 chars), `error_message`
- Interactive session columns: `session_id`, `conversation_state`, `slack_channel_id`, `slack_thread_ts`, `worktree_path`, `iteration_count`, `last_activity_at`, `project`, `repo`

### Logs

All git operations and pipeline steps are logged with the `src.coding.*` logger namespace. PAT tokens are sanitized from all log output.

## Troubleshooting

### Claude Code fails with auth error

**Using Max subscription** (`CODING_CLAUDE_AUTH=max`, the default):

1. Check if logged in: `docker exec -it <bot-container> claude -p "hello" --output-format json`
2. If it fails, log in again: `docker exec -it <bot-container> claude login`
3. Open the URL in your browser and complete the login.
4. Verify the `claude_auth` volume exists: `docker volume ls | grep claude_auth`

Sessions expire after a few weeks. If coding tasks start failing after working previously, re-run `claude login`.

**Using API key** (`CODING_CLAUDE_AUTH=api`):

Check that `ANTHROPIC_API_KEY` is set in `.env` and the container has it: `docker exec <bot-container> env | grep ANTHROPIC`

### "Git auth: no credentials available"

Neither PAT nor service principal is configured. Set `AZURE_DEVOPS_PAT` or the service principal env vars (`AZURE_DEVOPS_TENANT_ID` + `CLIENT_ID` + `CLIENT_SECRET`).

### "Git auth: service principal token acquisition failed"

The service principal credentials are invalid or the app doesn't have the right permissions. Check the Azure AD app registration and ensure it has API permission for Azure DevOps (`499b84ac-...`).

### git push rejected / permission denied

The account (PAT or service principal) doesn't have **Code (Write)** permission. In Azure DevOps: Project Settings > Repositories > Security — grant the account "Contribute" and "Create branch" on the repo.

### "git clone failed" / "git push failed"

- Check that the PAT has `Code (Read & Write)` scope.
- Check that the repo name is spelled correctly: `@bot code repos Oxiom` to list available repos.
- If the repo has spaces in the name, use quotes: `"Project/My Repo"`.

### "No eligible work items found"

- Work items must have the configured tag (default `autocode`).
- Work items must be in `New`, `To Do`, or `Approved` state.
- Items already in `Active`, `In Progress`, `Closed`, etc. are skipped.

### Claude Code times out

Increase the timeout: set `CODING_DEFAULT_TIMEOUT_MINUTES=30` in `.env`. The default is 15 minutes.

### Work item state gets stuck on Active

If the bot crashes mid-run, the work item may stay in `Active` state. Manually set it back to `New`/`To Do` in Azure DevOps to make it eligible again, or target it directly with `code run <name> #12345`.
