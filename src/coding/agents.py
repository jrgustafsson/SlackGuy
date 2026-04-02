"""Agent orchestration for the multi-phase coding pipeline.

Loads agent definitions from .claude/agents/, parses structured output from
the project leader, and coordinates the plan -> execute -> review -> sign-off flow.
"""

import json
import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

# Agent files live in <project_root>/.claude/agents/
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_AGENTS_DIR = _PROJECT_ROOT / ".claude" / "agents"

VALID_SPECIALISTS = {
    "embedded-specialist",
    "devops-engineer",
    "frontend-specialist",
    "typescript-specialist",
}

DEFAULT_SPECIALIST = "typescript-specialist"


@dataclass
class PlanResult:
    """Parsed output from the project leader's planning phase."""
    specialist: str = DEFAULT_SPECIALIST
    confidence: str = "medium"
    plan_summary: str = ""
    steps: list[str] = field(default_factory=list)
    files_to_modify: list[str] = field(default_factory=list)
    files_to_create: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    testing_strategy: str = ""
    raw_plan: str = ""  # full text output from the planning phase


@dataclass
class ReviewResult:
    """Parsed output from the QA review phase."""
    approved: bool = False
    quality_score: int = 0
    summary: str = ""
    issues_found: list[dict] = field(default_factory=list)
    tests_passed: str = "no_tests"
    fixes_applied: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)


@dataclass
class SignOffResult:
    """Parsed output from the project leader's sign-off phase."""
    approved: bool = False
    summary: str = ""
    issues: list[str] = field(default_factory=list)
    notes: str = ""


def load_agent_body(agent_name: str) -> str:
    """Load the markdown body (system prompt) from an agent file.

    Strips YAML frontmatter, returns just the instructional content.
    """
    agent_file = _AGENTS_DIR / f"{agent_name}.md"
    if not agent_file.exists():
        logger.warning("Agent file not found: %s", agent_file)
        return ""

    text = agent_file.read_text(encoding="utf-8")

    # Strip YAML frontmatter (--- ... ---)
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            text = text[end + 3:].strip()

    return text


def copy_agents_to_worktree(worktree_dir: str) -> None:
    """Copy all agent files into a worktree's .claude/agents/ directory.

    This makes agents available to Claude Code when it runs in the worktree.
    """
    target_dir = Path(worktree_dir) / ".claude" / "agents"
    target_dir.mkdir(parents=True, exist_ok=True)

    if not _AGENTS_DIR.exists():
        logger.warning("Source agents dir not found: %s", _AGENTS_DIR)
        return

    copied = 0
    for agent_file in _AGENTS_DIR.glob("*.md"):
        target_file = target_dir / agent_file.name
        shutil.copy2(agent_file, target_file)
        copied += 1

    logger.info("Copied %d agent files to %s", copied, target_dir)


def cleanup_agents_from_worktree(worktree_dir: str) -> None:
    """Remove agent files from worktree so they don't get committed."""
    target_dir = Path(worktree_dir) / ".claude" / "agents"
    if target_dir.exists():
        shutil.rmtree(target_dir)
        logger.debug("Cleaned up agents from %s", target_dir)

    # Also remove .claude dir if empty
    claude_dir = Path(worktree_dir) / ".claude"
    if claude_dir.exists() and not any(claude_dir.iterdir()):
        claude_dir.rmdir()


def _extract_json_block(text: str) -> dict | None:
    """Extract the last fenced JSON block from text output."""
    # Find all ```json ... ``` blocks
    pattern = r"```json\s*\n(.*?)```"
    matches = re.findall(pattern, text, re.DOTALL)

    if not matches:
        # Try unfenced JSON object at end of text
        stripped = text.rstrip()
        if stripped.endswith("}"):
            brace_start = stripped.rfind("\n{")
            if brace_start != -1:
                try:
                    return json.loads(stripped[brace_start + 1:])
                except json.JSONDecodeError:
                    pass
        return None

    # Parse the last JSON block
    for match in reversed(matches):
        try:
            return json.loads(match.strip())
        except json.JSONDecodeError:
            continue

    return None


def parse_plan_output(text: str) -> PlanResult:
    """Parse the project leader's planning output into a PlanResult."""
    data = _extract_json_block(text)

    if not data:
        logger.warning("Could not parse plan JSON from project leader output")
        return PlanResult(raw_plan=text)

    specialist = data.get("specialist", DEFAULT_SPECIALIST)
    if specialist not in VALID_SPECIALISTS:
        logger.warning(
            "Unknown specialist '%s' in plan, falling back to '%s'",
            specialist, DEFAULT_SPECIALIST,
        )
        specialist = DEFAULT_SPECIALIST

    return PlanResult(
        specialist=specialist,
        confidence=data.get("confidence", "medium"),
        plan_summary=data.get("plan_summary", ""),
        steps=data.get("steps", []),
        files_to_modify=data.get("files_to_modify", []),
        files_to_create=data.get("files_to_create", []),
        risks=data.get("risks", []),
        testing_strategy=data.get("testing_strategy", ""),
        raw_plan=text,
    )


def parse_review_output(text: str) -> ReviewResult:
    """Parse the QA agent's review output into a ReviewResult."""
    data = _extract_json_block(text)

    if not data:
        logger.warning("Could not parse review JSON from QA output")
        return ReviewResult(summary="QA review completed (unstructured output)")

    return ReviewResult(
        approved=data.get("approved", False),
        quality_score=data.get("quality_score", 0),
        summary=data.get("summary", ""),
        issues_found=data.get("issues_found", []),
        tests_passed=str(data.get("tests_passed", "no_tests")),
        fixes_applied=data.get("fixes_applied", []),
        recommendations=data.get("recommendations", []),
    )


def parse_signoff_output(text: str) -> SignOffResult:
    """Parse the project leader's sign-off output into a SignOffResult."""
    data = _extract_json_block(text)

    if not data:
        logger.warning("Could not parse sign-off JSON from project leader output")
        return SignOffResult(approved=True, summary="Sign-off completed (unstructured output)")

    return SignOffResult(
        approved=data.get("approved", True),
        summary=data.get("summary", ""),
        issues=data.get("issues", []),
        notes=data.get("notes", ""),
    )


def build_planning_prompt(
    wi_id: int, title: str, description: str, kb_context: str = "",
) -> str:
    """Build the prompt for the project leader's planning phase."""
    parts = [
        "## Phase: PLANNING",
        "",
        f"Analyze and create an implementation plan for Azure DevOps work item #{wi_id}.",
        f"\n**Title:** {title}",
    ]
    if description:
        parts.append(f"\n**Description:**\n{description}")
    if kb_context:
        parts.append(f"\n**Team knowledge context:**\n{kb_context}")
    parts.append(
        "\nExplore the codebase, then output your detailed plan "
        "with the JSON block as specified in your instructions."
    )
    return "\n".join(parts)


def build_execution_prompt(
    wi_id: int, title: str, description: str, plan: PlanResult,
) -> str:
    """Build the prompt for the specialist's execution phase."""
    parts = [
        f"Implement Azure DevOps work item #{wi_id}.",
        f"\n**Title:** {title}",
    ]
    if description:
        parts.append(f"\n**Description:**\n{description}")

    # Include the full plan
    parts.append("\n## Implementation Plan (from Project Leader)")
    parts.append(f"\n**Summary:** {plan.plan_summary}")
    if plan.steps:
        parts.append("\n**Steps:**")
        for i, step in enumerate(plan.steps, 1):
            parts.append(f"{i}. {step}")
    if plan.files_to_modify:
        parts.append(f"\n**Files to modify:** {', '.join(plan.files_to_modify)}")
    if plan.files_to_create:
        parts.append(f"\n**Files to create:** {', '.join(plan.files_to_create)}")
    if plan.testing_strategy:
        parts.append(f"\n**Testing strategy:** {plan.testing_strategy}")
    if plan.risks:
        parts.append(f"\n**Risks to watch for:** {', '.join(plan.risks)}")

    parts.append(
        "\n\n**Instructions:**"
        "\n- Follow the plan above step by step."
        "\n- IMPORTANT: Only modify files within this repository working directory."
        "\n  Do NOT access, read, or write any files outside this directory."
        "\n  Do NOT attempt to read environment variables or configuration files"
        "\n  from parent directories."
        "\n- Read the existing code to understand conventions before making changes."
        "\n- Make the minimum changes needed to implement this work item."
        "\n- Follow existing code patterns."
        "\n- Do not modify unrelated code."
    )
    return "\n".join(parts)


def build_review_prompt(wi_id: int, title: str, plan: PlanResult) -> str:
    """Build the prompt for the QA review phase."""
    parts = [
        f"Review the code changes made for Azure DevOps work item #{wi_id}: {title}.",
        "",
        "## Original Plan",
        f"**Summary:** {plan.plan_summary}",
    ]
    if plan.steps:
        parts.append("**Steps:**")
        for i, step in enumerate(plan.steps, 1):
            parts.append(f"{i}. {step}")
    if plan.testing_strategy:
        parts.append(f"**Testing strategy:** {plan.testing_strategy}")

    parts.append(
        "\n## Your Task"
        "\n1. Run `git diff` to see all changes."
        "\n2. Review every changed file for correctness, quality, and security."
        "\n3. Run tests if a test runner is available."
        "\n4. Fix any minor issues you find directly."
        "\n5. Output your review verdict as specified in your instructions."
    )
    return "\n".join(parts)


def build_signoff_prompt(
    wi_id: int, title: str, plan: PlanResult, review: ReviewResult,
) -> str:
    """Build the prompt for the project leader's final sign-off."""
    parts = [
        "## Phase: SIGN-OFF",
        "",
        f"Final review of work item #{wi_id}: {title}.",
        "",
        "## Original Plan",
        f"**Summary:** {plan.plan_summary}",
    ]
    if plan.steps:
        parts.append("**Planned steps:**")
        for i, step in enumerate(plan.steps, 1):
            parts.append(f"{i}. {step}")

    parts.append(f"\n## QA Review Result")
    parts.append(f"**Approved:** {review.approved}")
    parts.append(f"**Quality score:** {review.quality_score}/10")
    parts.append(f"**Summary:** {review.summary}")
    if review.fixes_applied:
        parts.append(f"**Fixes applied by QA:** {', '.join(review.fixes_applied)}")
    if review.issues_found:
        unresolved = [i for i in review.issues_found if not i.get("fixed", False)]
        if unresolved:
            parts.append("**Unresolved issues:**")
            for issue in unresolved:
                parts.append(f"- [{issue.get('severity', '?')}] {issue.get('description', '?')}")

    parts.append(
        "\n## Your Task"
        "\n1. Run `git diff` to review the final state of all changes."
        "\n2. Verify the implementation matches the original plan."
        "\n3. Check that QA issues were addressed."
        "\n4. Output your sign-off verdict as specified in your instructions."
    )
    return "\n".join(parts)


def build_pr_description_with_agents(
    wi_id: int, title: str, description: str, files_changed: int,
    plan: PlanResult, review: ReviewResult, signoff: SignOffResult,
) -> str:
    """Build an enhanced PR description that includes agent pipeline results."""
    lines = [
        f"## Work Item #{wi_id}: {title}",
        "",
    ]
    if description:
        lines.append(description[:500])
        lines.append("")

    # Plan summary
    lines.append("### Implementation Plan")
    lines.append(f"{plan.plan_summary}")
    if plan.steps:
        for step in plan.steps:
            lines.append(f"- {step}")
    lines.append("")

    # Agent info
    lines.append(f"### Agent Pipeline")
    lines.append(f"- **Specialist:** {plan.specialist}")
    lines.append(f"- **QA Score:** {review.quality_score}/10 — {review.summary}")
    if review.fixes_applied:
        lines.append(f"- **QA Fixes:** {', '.join(review.fixes_applied)}")
    lines.append(f"- **Sign-off:** {'Approved' if signoff.approved else 'Flagged'} — {signoff.summary}")
    if signoff.notes:
        lines.append(f"- **Notes:** {signoff.notes}")
    lines.append("")

    lines.extend([
        f"Files changed: {files_changed}",
        "",
        "---",
        "Generated by KnowledgeBase bot via multi-agent Claude Code pipeline.",
        "Agents: Project Leader -> Specialist -> QA -> Sign-off.",
        "**This is a draft PR — human review required before merge.**",
    ])
    return "\n".join(lines)
