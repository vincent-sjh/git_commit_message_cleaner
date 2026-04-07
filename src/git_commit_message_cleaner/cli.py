from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

from git_commit_message_cleaner.git_ops import (
    GitError,
    ensure_git_repo,
    get_commit_diff,
    get_commit_subject_body,
    is_merge_commit,
    list_commits,
)
from git_commit_message_cleaner.llm import LLMConfig, generate_commit_message


def run_internal_msg_filter() -> None:
    path = os.environ.get("CLEANER_MAP_PATH")
    commit = os.environ.get("GIT_COMMIT", "")
    old = sys.stdin.read()
    if not path or not commit or not Path(path).is_file():
        sys.stdout.write(old)
        return
    with open(path, encoding="utf-8") as f:
        mapping: dict[str, str] = json.load(f)
    new = mapping.get(commit)
    if new is None:
        new = mapping.get(commit[:7])
    if new is None:
        sys.stdout.write(old)
        return
    if not new.endswith("\n"):
        new += "\n"
    sys.stdout.write(new)


def _python_for_msg_filter() -> list[str]:
    return [sys.executable, "-m", "git_commit_message_cleaner", "internal-msg-filter"]


def cmd_rewrite(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    try:
        ensure_git_repo(repo)
    except GitError as e:
        print(e, file=sys.stderr)
        return 1

    api_key = args.api_key or os.environ.get("OPENAI_API_KEY")
    if not api_key:
        print(
            "Missing API key: pass --api-key or set OPENAI_API_KEY.",
            file=sys.stderr,
        )
        return 1

    cfg = LLMConfig(
        api_key=api_key,
        base_url=args.base_url,
        model=args.model,
        timeout_s=args.timeout,
    )

    commits = list_commits(repo, args.ref, all_refs=args.refs == "all")
    if not commits:
        print("No commits to process.", file=sys.stderr)
        return 0

    print(
        f"{len(commits)} commit(s) will each trigger one LLM API call.",
        file=sys.stderr,
    )

    mapping: dict[str, str] = {}
    for i, sha in enumerate(commits, start=1):
        subj, body = get_commit_subject_body(repo, sha)
        merge = is_merge_commit(repo, sha)
        diff_text = get_commit_diff(repo, sha, args.max_diff_bytes)
        print(f"[{i}/{len(commits)}] {sha[:7]} {subj!r}", file=sys.stderr)
        try:
            new_msg = generate_commit_message(
                cfg,
                old_subject=subj,
                old_body=body,
                diff_text=diff_text,
                is_merge=merge,
            )
        except Exception as e:
            print(f"LLM error for {sha}:", file=sys.stderr)
            print(e, file=sys.stderr)
            return 1
        mapping[sha] = new_msg
        if args.dry_run:
            print(f"--- proposed for {sha[:7]} ---")
            print(new_msg)
            print("---")

    if args.dry_run:
        print("Dry run: history not rewritten.", file=sys.stderr)
        return 0

    map_path = repo / ".git" / "git-commit-message-cleaner-map.json"
    map_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")

    env = os.environ.copy()
    env["CLEANER_MAP_PATH"] = str(map_path)

    msg_filter_cmd = " ".join(shlex.quote(x) for x in _python_for_msg_filter())
    fb_args = [
        "git",
        "-C",
        str(repo),
        "filter-branch",
        "-f",
        "--msg-filter",
        msg_filter_cmd,
    ]
    if args.refs == "all":
        fb_args.extend(["--", "--all"])
    else:
        fb_args.append(args.ref)

    print("Running git filter-branch (this may take a while)...", file=sys.stderr)
    p = subprocess.run(fb_args, env=env)
    if p.returncode != 0:
        print("git filter-branch failed.", file=sys.stderr)
        return p.returncode

    try:
        map_path.unlink(missing_ok=True)
    except OSError:
        pass

    print(
        "Done. If you had already pushed, you need force-push after coordinating with collaborators.",
        file=sys.stderr,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Rewrite git commit messages using an LLM (OpenAI-compatible API).",
    )
    sub = p.add_subparsers(dest="command", required=True)

    rw = sub.add_parser("rewrite", help="Analyze commits and rewrite messages")
    rw.add_argument(
        "--repo",
        default=".",
        help="Path to git repository (default: current directory)",
    )
    rw.add_argument(
        "--api-key",
        default=None,
        help="API key (default: env OPENAI_API_KEY)",
    )
    rw.add_argument(
        "--base-url",
        default="https://api.openai.com/v1",
        help="OpenAI-compatible API base URL",
    )
    rw.add_argument(
        "--model",
        default="gpt-4o-mini",
        help="Chat model name",
    )
    rw.add_argument(
        "--timeout",
        type=float,
        default=120.0,
        help="HTTP timeout seconds per LLM call",
    )
    rw.add_argument(
        "--ref",
        default="HEAD",
        help="Rewrite ancestry of this ref (default: HEAD)",
    )
    rw.add_argument(
        "--refs",
        choices=("head", "all"),
        default="head",
        help="head: only ref from --ref; all: --all (every ref)",
    )
    rw.add_argument(
        "--max-diff-bytes",
        type=int,
        default=120_000,
        help="Truncate unified diff if larger than this (UTF-8 bytes)",
    )
    rw.add_argument(
        "--dry-run",
        action="store_true",
        help="Only print proposed messages; do not rewrite git history",
    )
    rw.set_defaults(func=cmd_rewrite)

    return p


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "internal-msg-filter":
        run_internal_msg_filter()
        return

    parser = build_parser()
    args = parser.parse_args()
    raise SystemExit(args.func(args))


if __name__ == "__main__":
    main()
