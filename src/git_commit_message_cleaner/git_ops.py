from __future__ import annotations

import subprocess
from pathlib import Path


class GitError(RuntimeError):
    pass


def _run_git(
    repo: Path,
    args: list[str],
    *,
    check: bool = True,
    text: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=text,
        check=check,
    )


def ensure_git_repo(repo: Path) -> None:
    git_dir = repo / ".git"
    if not git_dir.exists():
        raise GitError(f"Not a git repository: {repo}")


def list_commits(repo: Path, ref: str = "HEAD", *, all_refs: bool = False) -> list[str]:
    """Oldest-first SHAs: ref ancestry, or every ref if all_refs."""
    args = ["rev-list", "--reverse"]
    if all_refs:
        args.append("--all")
    else:
        args.append(ref)
    p = _run_git(repo, args)
    lines = [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]
    return lines


def get_commit_subject_body(repo: Path, sha: str) -> tuple[str, str]:
    p = _run_git(repo, ["show", "-s", "--format=%s%n%b", sha])
    raw = p.stdout.rstrip("\n")
    if "\n" in raw:
        subject, body = raw.split("\n", 1)
        return subject.strip(), body.strip()
    return raw.strip(), ""


def get_commit_diff(repo: Path, sha: str, max_bytes: int) -> str:
    """Unified diff for this commit (first parent line for merges)."""
    parent_check = _run_git(
        repo,
        ["rev-parse", "--verify", f"{sha}^"],
        check=False,
    )
    if parent_check.returncode != 0:
        p = _run_git(repo, ["show", "--format=", "-p", "--no-textconv", sha])
    else:
        p = _run_git(
            repo,
            ["diff", "--no-textconv", f"{sha}^", sha],
        )
    out = p.stdout
    if len(out.encode("utf-8", errors="replace")) > max_bytes:
        out = out[:max_bytes] + "\n\n[diff truncated for API size limit]\n"
    return out


def is_merge_commit(repo: Path, sha: str) -> bool:
    p = _run_git(repo, ["rev-list", "--parents", "-n", "1", sha])
    parts = p.stdout.strip().split()
    return len(parts) > 2  # sha parent1 parent2 ...
