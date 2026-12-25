"""Fail-closed GitHub Actions main-branch baseline artifact discovery & verification.

Ensures PR regression gates never disguise GitHub API, permission, or download
failures as a missing baseline, never let an older baseline override a newer
successful main baseline, and strictly verify every downloaded manifest against
the exact main CI run head SHA, branch, benchmark level, and schema version.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scribeforge.benchmark.v2.compare import (
    is_ci_job_passing,
    verify_baseline_artifact_manifest,
)
from scribeforge.benchmark.v2.models import SCHEMA_VERSION, BenchmarkBaselineManifest

DEFAULT_BASELINE_ARTIFACT_NAME = "benchmark-v2-main-baseline"
DEFAULT_MANIFEST_FILENAME = "benchmark-v2-baseline-manifest.json"
DEFAULT_BOOTSTRAP_WORKFLOW_NAME = "Benchmark 2.0 Main Baseline Bootstrap"
DEFAULT_WORKFLOW_NAME = "CI"
DEFAULT_WORKFLOW_NAMES: tuple[str, ...] = (
    DEFAULT_BOOTSTRAP_WORKFLOW_NAME,
    DEFAULT_WORKFLOW_NAME,
)
DEFAULT_BRANCH = "main"
DEFAULT_SCAN_LIMIT = 20

EXIT_OK = 0
EXIT_VALIDATION_ERROR = 2
EXIT_BASELINE_NOT_ESTABLISHED = 5
EXIT_INFRA_ERROR = 6

GATE_STATE_PASSED = "passed"
GATE_STATE_BASELINE_NOT_ESTABLISHED = "baseline_not_established"
GATE_STATE_NOT_APPLICABLE = "not_applicable"
GATE_STATE_INFRASTRUCTURE_ERROR = "infrastructure_error"
GATE_STATE_ARTIFACT_VALIDATION_ERROR = "artifact_validation_error"
GATE_STATE_REGRESSION = "regression"

TRANSITION_INITIAL_BOOTSTRAP_PENDING = "initial_bootstrap_pending"

ALLOWED_BOOTSTRAP_REASONS: frozenset[str] = frozenset(
    {
        "push-to-main",
        "initial-bootstrap",
        "artifact-expired",
        "schema-upgrade",
        "dataset-update",
    }
)

_SHA40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SAFE_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
_SAFE_WORKFLOW_NAME_RE = re.compile(r"^[A-Za-z0-9 ._/-]{1,120}$")
_SAFE_ARTIFACT_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,120}$")


def validate_git_sha40(value: str, *, field_name: str = "sha") -> str:
    """Validate an exact 40-character hexadecimal Git SHA (rejecting shell metacharacters)."""

    if not isinstance(value, str) or not _SHA40_RE.fullmatch(value):
        raise ValueError(
            f"invalid {field_name}: must be an exact 40-character hexadecimal SHA-1 string"
        )
    return value.lower()


def validate_repo_slug(repo: str) -> str:
    if not isinstance(repo, str) or not _REPO_SLUG_RE.fullmatch(repo):
        raise ValueError(f"invalid GitHub repository slug: {repo!r}")
    return repo


def validate_branch_name(branch: str) -> str:
    if (
        not isinstance(branch, str)
        or not _SAFE_BRANCH_RE.fullmatch(branch)
        or ".." in branch
        or branch.startswith("/")
        or branch.endswith("/")
    ):
        raise ValueError(f"invalid branch name: {branch!r}")
    return branch


def validate_workflow_name(workflow: str) -> str:
    if not isinstance(workflow, str) or not _SAFE_WORKFLOW_NAME_RE.fullmatch(workflow.strip()):
        raise ValueError(f"invalid workflow name: {workflow!r}")
    return workflow.strip()


def validate_artifact_name(name: str) -> str:
    if not isinstance(name, str) or not _SAFE_ARTIFACT_NAME_RE.fullmatch(name) or ".." in name:
        raise ValueError(f"invalid artifact or filename: {name!r}")
    return name


def validate_bootstrap_guard(
    *,
    github_ref: str,
    github_sha: str,
    target_commit_sha: str = "",
    bootstrap_reason: str = "push-to-main",
) -> tuple[str, str]:
    """Validate main-only bootstrap guard inputs without any shell evaluation.

    Returns ``(normalized_github_sha, validated_reason)`` or raises ``ValueError``.
    """

    if github_ref != "refs/heads/main":
        raise ValueError(
            f"main baseline bootstrap is permitted ONLY on refs/heads/main (got {github_ref!r})"
        )
    norm_sha = validate_git_sha40(github_sha, field_name="GITHUB_SHA")
    if target_commit_sha:
        norm_target = validate_git_sha40(target_commit_sha, field_name="target_commit_sha")
        if norm_target != norm_sha:
            raise ValueError(
                f"target_commit_sha ({norm_target}) does not match GITHUB_SHA ({norm_sha})"
            )
    if bootstrap_reason not in ALLOWED_BOOTSTRAP_REASONS:
        raise ValueError(
            f"invalid bootstrap_reason {bootstrap_reason!r}; "
            f"allowed: {sorted(ALLOWED_BOOTSTRAP_REASONS)}"
        )
    return norm_sha, bootstrap_reason


class BaselineDiscoveryInfraError(RuntimeError):
    """Raised when GitHub API query, auth/permissions, or artifact download fails."""

    def __init__(self, message: str, *, reason: str = "api_error") -> None:
        super().__init__(message)
        self.reason = reason


class BaselineArtifactValidationError(ValueError):
    """Raised when a downloaded baseline artifact fails provenance/integrity checks."""

    def __init__(self, message: str, *, reason: str = "manifest_validation_error") -> None:
        super().__init__(message)
        self.reason = reason


class MainBaselineNotEstablishedError(FileNotFoundError):
    """Raised when zero non-expired main baseline artifacts exist across scanned runs."""

    def __init__(
        self,
        message: str,
        *,
        reason: str = "no_baseline_artifact",
        transition_state: str | None = None,
        active_workflows: tuple[str, ...] = (),
        unregistered_workflows: tuple[str, ...] = (),
        scanned_runs: int = 0,
        skipped_no_artifact: int = 0,
        skipped_expired: int = 0,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.transition_state = transition_state
        self.active_workflows = active_workflows
        self.unregistered_workflows = unregistered_workflows
        self.scanned_runs = scanned_runs
        self.skipped_no_artifact = skipped_no_artifact
        self.skipped_expired = skipped_expired


@dataclass(frozen=True)
class MainCIRunCandidate:
    run_id: int
    head_sha: str
    head_branch: str
    status: str
    conclusion: str
    created_at: str
    workflow_name: str
    url: str


@dataclass(frozen=True)
class DiscoveredMainBaseline:
    run: MainCIRunCandidate
    manifest_path: Path
    manifest: BenchmarkBaselineManifest
    scanned_runs: int
    skipped_no_artifact: int
    skipped_expired: int


CommandRunner = Callable[[list[str]], tuple[int, str, str]]


def _default_command_runner(cmd: list[str]) -> tuple[int, str, str]:
    completed = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    return completed.returncode, completed.stdout, completed.stderr


def filter_and_sort_main_runs(
    raw_runs: list[dict[str, Any]],
    *,
    expected_branch: str = DEFAULT_BRANCH,
    expected_workflow: str = DEFAULT_WORKFLOW_NAME,
) -> list[MainCIRunCandidate]:
    """Filter strictly to completed, successful runs on the target branch & workflow, newest first."""

    candidates: list[MainCIRunCandidate] = []
    for item in raw_runs:
        if not isinstance(item, dict):
            continue
        branch = str(item.get("headBranch") or "")
        status = str(item.get("status") or "").strip().lower()
        conclusion = str(item.get("conclusion") or "").strip().lower()
        wf_name = str(item.get("workflowName") or expected_workflow)
        run_id_raw = item.get("databaseId")
        head_sha = str(item.get("headSha") or "").strip()
        created_at = str(item.get("createdAt") or "").strip()
        url = str(item.get("url") or "").strip()

        if branch != expected_branch:
            continue
        if expected_workflow and wf_name != expected_workflow:
            continue
        if status != "completed" or not is_ci_job_passing(conclusion):
            continue
        if type(run_id_raw) is not int or not head_sha:
            continue

        candidates.append(
            MainCIRunCandidate(
                run_id=run_id_raw,
                head_sha=head_sha,
                head_branch=branch,
                status=status,
                conclusion=conclusion,
                created_at=created_at,
                workflow_name=wf_name,
                url=url,
            )
        )

    # Strictly newest first (createdAt ISO-8601 UTC desc, then run_id desc)
    candidates.sort(key=lambda r: (r.created_at, r.run_id), reverse=True)
    return candidates


def classify_run_baseline_artifact(
    artifacts_payload: dict[str, Any],
    *,
    artifact_name: str = DEFAULT_BASELINE_ARTIFACT_NAME,
) -> str:
    """Return ``available``, ``expired``, or ``missing`` for a run's artifacts API payload."""

    artifacts = artifacts_payload.get("artifacts")
    if not isinstance(artifacts, list):
        raise BaselineDiscoveryInfraError(
            "unexpected GitHub artifacts API response: missing 'artifacts' list"
        )
    saw_expired = False
    for art in artifacts:
        if not isinstance(art, dict):
            continue
        if art.get("name") != artifact_name:
            continue
        if art.get("expired") is True:
            saw_expired = True
            continue
        return "available"
    return "expired" if saw_expired else "missing"


def _list_registered_workflows(
    repo: str,
    runner: CommandRunner,
) -> set[str]:
    """Return registered GitHub Actions workflow names for ``repo`` (fail-closed on API error)."""

    wf_cmd = ["gh", "api", f"repos/{repo}/actions/workflows"]
    rc, stdout, stderr = runner(wf_cmd)
    if rc != 0:
        raise BaselineDiscoveryInfraError(
            f"GitHub Actions workflows API query failed (exit={rc}) for {repo}: "
            f"{stderr.strip() or stdout.strip()}"
        )
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise BaselineDiscoveryInfraError(
            f"invalid JSON returned by workflows API for {repo}: {exc}"
        ) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("workflows"), list):
        raise BaselineDiscoveryInfraError(
            f"unexpected workflows API response for {repo}: missing 'workflows' list"
        )
    return {
        str(w.get("name") or "").strip()
        for w in payload["workflows"]
        if isinstance(w, dict) and str(w.get("name") or "").strip()
    }


def _query_workflow_runs(
    *,
    repo: str,
    branch: str,
    workflow: str,
    limit: int,
    runner: CommandRunner,
) -> list[MainCIRunCandidate]:
    list_cmd = [
        "gh",
        "run",
        "list",
        "--repo",
        repo,
        "--branch",
        branch,
        "--workflow",
        workflow,
        "--status",
        "success",
        "--limit",
        str(limit),
        "--json",
        "databaseId,headSha,headBranch,status,conclusion,createdAt,workflowName,url",
    ]
    rc, stdout, stderr = runner(list_cmd)
    if rc != 0:
        raise BaselineDiscoveryInfraError(
            f"GitHub Actions run list query failed (exit={rc}) for {repo}@{branch} "
            f"workflow={workflow!r}: {stderr.strip() or stdout.strip()}"
        )
    try:
        raw_runs = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise BaselineDiscoveryInfraError(
            f"invalid JSON returned by gh run list for {repo}@{branch}: {exc}"
        ) from exc
    if not isinstance(raw_runs, list):
        raise BaselineDiscoveryInfraError(
            f"expected JSON list from gh run list, got {type(raw_runs).__name__}"
        )

    return filter_and_sort_main_runs(
        raw_runs,
        expected_branch=branch,
        expected_workflow=workflow,
    )


def discover_and_verify_main_baseline(
    *,
    repo: str,
    out_dir: Path,
    branch: str = DEFAULT_BRANCH,
    workflow: str = DEFAULT_WORKFLOW_NAME,
    workflows: tuple[str, ...] | None = None,
    artifact_name: str = DEFAULT_BASELINE_ARTIFACT_NAME,
    manifest_filename: str = DEFAULT_MANIFEST_FILENAME,
    expected_level: str = "level1_ci",
    expected_schema_version: int = SCHEMA_VERSION,
    limit: int = DEFAULT_SCAN_LIMIT,
    runner: CommandRunner = _default_command_runner,
) -> DiscoveredMainBaseline:
    """Locate, download, and verify the newest valid main-branch Benchmark 2.0 baseline.

    When ``workflows`` is supplied, discovers runs across all registered workflows in that
    tuple (e.g., dedicated ``Benchmark 2.0 Main Baseline Bootstrap`` plus legacy ``CI``),
    deduplicating by ``run_id`` and sorting strictly newest-first. Unregistered workflows
    (such as a bootstrap workflow not yet merged to ``main``) are skipped cleanly without
    masking GitHub API/auth errors.

    Raises:
        BaselineDiscoveryInfraError: on any ``gh`` API query, auth/permission, or download failure.
        BaselineArtifactValidationError: when the newest available artifact is corrupted or fails
            branch/commit/level/schema provenance checks (never falls back to an older run).
        MainBaselineNotEstablishedError: when zero non-expired baseline artifacts exist across
            the scanned successful main runs.
    """

    repo = validate_repo_slug(repo)
    branch = validate_branch_name(branch)
    artifact_name = validate_artifact_name(artifact_name)
    manifest_filename = validate_artifact_name(manifest_filename)
    if type(limit) is not int or limit < 1:
        raise ValueError(f"limit must be a positive integer (got {limit!r})")

    unregistered_workflows: list[str] = []
    if workflows is not None:
        target_workflows = tuple(
            dict.fromkeys(validate_workflow_name(w) for w in workflows if w.strip())
        )
        if not target_workflows:
            raise ValueError("workflows must contain at least one non-empty workflow name")
        registered = _list_registered_workflows(repo, runner)
        active_workflows = [w for w in target_workflows if w in registered]
        unregistered_workflows = [w for w in target_workflows if w not in registered]
        if not active_workflows:
            bootstrap_unreg = DEFAULT_BOOTSTRAP_WORKFLOW_NAME in unregistered_workflows
            raise MainBaselineNotEstablishedError(
                f"none of the target baseline workflows {list(target_workflows)} are registered "
                f"on '{repo}' yet (branch='{branch}', unregistered_workflows={unregistered_workflows})",
                reason=(
                    "unregistered_bootstrap_workflow"
                    if bootstrap_unreg
                    else "no_registered_workflows"
                ),
                transition_state=(
                    TRANSITION_INITIAL_BOOTSTRAP_PENDING if bootstrap_unreg else None
                ),
                active_workflows=(),
                unregistered_workflows=tuple(unregistered_workflows),
                scanned_runs=0,
                skipped_no_artifact=0,
                skipped_expired=0,
            )
    else:
        active_workflows = [validate_workflow_name(workflow)]

    deduped: dict[int, MainCIRunCandidate] = {}
    for wf in active_workflows:
        for cand in _query_workflow_runs(
            repo=repo,
            branch=branch,
            workflow=wf,
            limit=limit,
            runner=runner,
        ):
            deduped.setdefault(cand.run_id, cand)

    candidates = sorted(
        deduped.values(),
        key=lambda r: (r.created_at, r.run_id),
        reverse=True,
    )

    skipped_no_artifact = 0
    skipped_expired = 0
    selected_run: MainCIRunCandidate | None = None

    for run in candidates:
        art_cmd = ["gh", "api", f"repos/{repo}/actions/runs/{run.run_id}/artifacts"]
        a_rc, a_out, a_err = runner(art_cmd)
        if a_rc != 0:
            raise BaselineDiscoveryInfraError(
                f"GitHub artifacts API query failed (exit={a_rc}) for run {run.run_id}: "
                f"{a_err.strip() or a_out.strip()}",
                reason="api_error",
            )
        try:
            art_payload = json.loads(a_out)
        except json.JSONDecodeError as exc:
            raise BaselineDiscoveryInfraError(
                f"invalid JSON from artifacts API for run {run.run_id}: {exc}",
                reason="api_error",
            ) from exc
        if not isinstance(art_payload, dict):
            raise BaselineDiscoveryInfraError(
                f"expected JSON object from artifacts API for run {run.run_id}",
                reason="api_error",
            )

        art_state = classify_run_baseline_artifact(art_payload, artifact_name=artifact_name)
        if art_state == "missing":
            skipped_no_artifact += 1
            continue
        if art_state == "expired":
            skipped_expired += 1
            continue
        selected_run = run
        break

    if selected_run is None:
        wf_label = ", ".join(active_workflows)
        unreg_note = (
            f", unregistered_workflows={unregistered_workflows}" if unregistered_workflows else ""
        )
        bootstrap_unreg = DEFAULT_BOOTSTRAP_WORKFLOW_NAME in unregistered_workflows
        if skipped_expired > 0:
            missing_reason = "baseline_artifacts_expired"
            transition: str | None = None
        elif bootstrap_unreg:
            missing_reason = "unregistered_bootstrap_workflow"
            transition = TRANSITION_INITIAL_BOOTSTRAP_PENDING
        elif len(candidates) == 0:
            missing_reason = "bootstrap_workflow_no_successful_runs"
            transition = None
        else:
            missing_reason = "no_baseline_artifact"
            transition = None
        raise MainBaselineNotEstablishedError(
            f"no non-expired '{artifact_name}' artifact found across {len(candidates)} "
            f"successful runs in [{wf_label}] on '{branch}' "
            f"(reason={missing_reason}, no_artifact={skipped_no_artifact}, "
            f"expired={skipped_expired}, limit={limit}{unreg_note})",
            reason=missing_reason,
            transition_state=transition,
            active_workflows=tuple(active_workflows),
            unregistered_workflows=tuple(unregistered_workflows),
            scanned_runs=len(candidates),
            skipped_no_artifact=skipped_no_artifact,
            skipped_expired=skipped_expired,
        )

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    dl_cmd = [
        "gh",
        "run",
        "download",
        str(selected_run.run_id),
        "--repo",
        repo,
        "--name",
        artifact_name,
        "--dir",
        str(out_dir),
    ]
    d_rc, d_out, d_err = runner(dl_cmd)
    if d_rc != 0:
        raise BaselineDiscoveryInfraError(
            f"failed to download '{artifact_name}' from run {selected_run.run_id} "
            f"(exit={d_rc}): {d_err.strip() or d_out.strip()}",
            reason="download_error",
        )

    manifest_path = out_dir / manifest_filename
    if not manifest_path.is_file():
        raise BaselineArtifactValidationError(
            f"downloaded '{artifact_name}' from run {selected_run.run_id} is missing "
            f"required manifest file '{manifest_filename}'"
        )

    try:
        manifest = verify_baseline_artifact_manifest(
            manifest_path,
            expected_branch=branch,
            expected_commit_sha=selected_run.head_sha,
            expected_level=expected_level,
            expected_schema_version=expected_schema_version,
        )
    except (OSError, ValueError, TypeError) as exc:
        raise BaselineArtifactValidationError(
            f"baseline manifest from {branch} run {selected_run.run_id} "
            f"(head={selected_run.head_sha}) failed verification: {exc}"
        ) from exc

    return DiscoveredMainBaseline(
        run=selected_run,
        manifest_path=manifest_path,
        manifest=manifest,
        scanned_runs=len(candidates),
        skipped_no_artifact=skipped_no_artifact,
        skipped_expired=skipped_expired,
    )


def _write_json_file(path: Path | None, payload: dict[str, Any]) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Discover, download, and verify the latest main-branch Benchmark 2.0 baseline "
            "artifact from GitHub Actions (fail-closed)."
        )
    )
    parser.add_argument("--repo", required=True, help="GitHub repository (owner/name).")
    parser.add_argument("--out-dir", type=Path, required=True, help="Download directory.")
    parser.add_argument("--branch", default=DEFAULT_BRANCH)
    parser.add_argument(
        "--workflow",
        action="append",
        dest="workflows",
        default=None,
        help=(
            "GitHub Actions workflow name(s) allowed to publish main baseline artifacts "
            "(repeatable; defaults to 'Benchmark 2.0 Main Baseline Bootstrap' and 'CI')."
        ),
    )
    parser.add_argument("--artifact-name", default=DEFAULT_BASELINE_ARTIFACT_NAME)
    parser.add_argument("--expected-level", default="level1_ci")
    parser.add_argument("--limit", type=int, default=DEFAULT_SCAN_LIMIT)
    parser.add_argument("--pr-base-ref", default="", help="Optional PR base branch for audit logs.")
    parser.add_argument("--pr-head-ref", default="", help="Optional PR head branch for audit logs.")
    parser.add_argument(
        "--out-meta-json",
        type=Path,
        default=None,
        help="Optional path to write discovered baseline metadata JSON.",
    )
    parser.add_argument(
        "--out-gate-status-json",
        type=Path,
        default=None,
        help="Optional path to write auditable CI gate status JSON for all outcomes.",
    )
    args = parser.parse_args(argv)
    target_workflows = tuple(args.workflows) if args.workflows else DEFAULT_WORKFLOW_NAMES

    try:
        found = discover_and_verify_main_baseline(
            repo=args.repo,
            out_dir=args.out_dir,
            branch=args.branch,
            workflows=target_workflows,
            artifact_name=args.artifact_name,
            expected_level=args.expected_level,
            limit=args.limit,
        )
    except MainBaselineNotEstablishedError as exc:
        gate_status: dict[str, Any] = {
            "gate_state": GATE_STATE_BASELINE_NOT_ESTABLISHED,
            "baseline_reason": exc.reason,
            "transition_state": exc.transition_state,
            "exit_code": EXIT_BASELINE_NOT_ESTABLISHED,
            "can_pass_pr_gate": False,
            "pr_base_ref": args.pr_base_ref,
            "pr_head_ref": args.pr_head_ref,
            "bootstrap_workflow_registered": (
                DEFAULT_BOOTSTRAP_WORKFLOW_NAME not in exc.unregistered_workflows
            ),
            "active_workflows": list(exc.active_workflows),
            "unregistered_workflows": list(exc.unregistered_workflows),
            "scanned_runs": exc.scanned_runs,
            "skipped_no_artifact": exc.skipped_no_artifact,
            "skipped_expired": exc.skipped_expired,
            "message": str(exc),
            "next_required_action": (
                "Merge Benchmark 2.0 into refs/heads/main so 'Benchmark 2.0 Main Baseline "
                "Bootstrap' (.github/workflows/benchmark-v2-bootstrap.yml) registers and publishes "
                "the first verified 'benchmark-v2-main-baseline' artifact."
                if exc.transition_state == TRANSITION_INITIAL_BOOTSTRAP_PENDING
                else (
                    "Trigger 'Benchmark 2.0 Main Baseline Bootstrap' on refs/heads/main to "
                    "establish or refresh 'benchmark-v2-main-baseline'."
                )
            ),
        }
        _write_json_file(args.out_gate_status_json, gate_status)
        print(f"::error::{exc}", file=sys.stderr)
        return EXIT_BASELINE_NOT_ESTABLISHED
    except BaselineDiscoveryInfraError as exc:
        _write_json_file(
            args.out_gate_status_json,
            {
                "gate_state": GATE_STATE_INFRASTRUCTURE_ERROR,
                "baseline_reason": exc.reason,
                "transition_state": None,
                "exit_code": EXIT_INFRA_ERROR,
                "can_pass_pr_gate": False,
                "pr_base_ref": args.pr_base_ref,
                "pr_head_ref": args.pr_head_ref,
                "message": str(exc),
            },
        )
        print(f"::error::CI baseline discovery infrastructure error: {exc}", file=sys.stderr)
        return EXIT_INFRA_ERROR
    except (BaselineArtifactValidationError, ValueError) as exc:
        _write_json_file(
            args.out_gate_status_json,
            {
                "gate_state": GATE_STATE_ARTIFACT_VALIDATION_ERROR,
                "baseline_reason": getattr(exc, "reason", "invalid_parameters"),
                "transition_state": None,
                "exit_code": EXIT_VALIDATION_ERROR,
                "can_pass_pr_gate": False,
                "pr_base_ref": args.pr_base_ref,
                "pr_head_ref": args.pr_head_ref,
                "message": str(exc),
            },
        )
        print(f"::error::CI baseline artifact validation error: {exc}", file=sys.stderr)
        return EXIT_VALIDATION_ERROR

    meta = {
        "run_id": found.run.run_id,
        "head_sha": found.run.head_sha,
        "branch": found.run.head_branch,
        "workflow_name": found.run.workflow_name,
        "created_at": found.run.created_at,
        "url": found.run.url,
        "manifest_path": str(found.manifest_path),
        "dataset_id": found.manifest.dataset_id,
        "dataset_fingerprint": found.manifest.dataset_fingerprint,
        "benchmark_schema_version": found.manifest.benchmark_schema_version,
        "evaluator_version": found.manifest.evaluator_version,
        "scanned_runs": found.scanned_runs,
        "skipped_no_artifact": found.skipped_no_artifact,
        "skipped_expired": found.skipped_expired,
    }
    _write_json_file(args.out_meta_json, meta)
    _write_json_file(
        args.out_gate_status_json,
        {
            "gate_state": GATE_STATE_PASSED,
            "baseline_reason": "verified_main_baseline",
            "transition_state": None,
            "exit_code": EXIT_OK,
            "can_pass_pr_gate": True,
            "pr_base_ref": args.pr_base_ref,
            "pr_head_ref": args.pr_head_ref,
            "bootstrap_workflow_registered": True,
            "baseline_run_id": found.run.run_id,
            "baseline_head_sha": found.run.head_sha,
            "baseline_workflow_name": found.run.workflow_name,
        },
    )
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
