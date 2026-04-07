from __future__ import annotations

import json
from dataclasses import dataclass

import httpx

_MAX_ERROR_BODY = 12_000


def _format_api_error_response(response: httpx.Response) -> str:
    """Human-readable detail from a failed HTTP response (OpenAI-compatible JSON or raw text)."""
    raw = response.text or ""
    if not raw.strip():
        return "(empty response body)"
    try:
        obj = response.json()
    except json.JSONDecodeError:
        return raw[:_MAX_ERROR_BODY] + ("…" if len(raw) > _MAX_ERROR_BODY else "")

    err = obj.get("error")
    if isinstance(err, dict):
        parts: list[str] = []
        for key in ("message", "msg", "type", "code"):
            if err.get(key) is not None:
                parts.append(f"{key}: {err[key]}")
        if parts:
            return "\n".join(parts)
        snippet = json.dumps(err, ensure_ascii=False)
        return snippet[:_MAX_ERROR_BODY] + ("…" if len(snippet) > _MAX_ERROR_BODY else "")
    if isinstance(err, str):
        return err[:_MAX_ERROR_BODY] + ("…" if len(err) > _MAX_ERROR_BODY else "")

    whole = json.dumps(obj, ensure_ascii=False)
    return whole[:_MAX_ERROR_BODY] + ("…" if len(whole) > _MAX_ERROR_BODY else "")


@dataclass
class LLMConfig:
    api_key: str
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    timeout_s: float = 120.0


def generate_commit_message(
    cfg: LLMConfig,
    *,
    old_subject: str,
    old_body: str,
    diff_text: str,
    is_merge: bool,
) -> str:
    system = (
        "You write git commit messages. Output ONLY the final message text, "
        "no markdown fences or commentary. Use imperative mood in the subject line. "
        "First line: subject, at most 72 characters, no period at end. "
        "Optionally one blank line then body explaining why and what, wrapped at ~72 chars."
    )
    user_parts = [
        "Improve this commit message from the actual code change.",
        f"Previous subject: {old_subject or '(empty)'}",
    ]
    if old_body:
        user_parts.append(f"Previous body:\n{old_body}")
    if is_merge:
        user_parts.append(
            "This is a merge commit; the diff may be large. Summarize the merge purpose briefly."
        )
    user_parts.append("Unified diff:\n```\n" + diff_text + "\n```")
    user = "\n\n".join(user_parts)

    url = cfg.base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": cfg.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.3,
    }
    headers = {
        "Authorization": f"Bearer {cfg.api_key}",
        "Content-Type": "application/json",
    }
    try:
        with httpx.Client(timeout=cfg.timeout_s) as client:
            r = client.post(url, headers=headers, json=payload)
    except httpx.TimeoutException as e:
        raise RuntimeError(f"API request timed out after {cfg.timeout_s}s: {e}") from e
    except httpx.RequestError as e:
        raise RuntimeError(f"API request failed (network): {e}") from e

    if not r.is_success:
        detail = _format_api_error_response(r)
        raise RuntimeError(
            f"HTTP {r.status_code} {r.reason_phrase}\n"
            f"URL: {url}\n"
            f"API detail:\n{detail}"
        )

    try:
        data = r.json()
    except json.JSONDecodeError as e:
        body_preview = (r.text or "")[:2000]
        raise RuntimeError(
            f"Response is not valid JSON (HTTP {r.status_code}). Body preview:\n{body_preview}"
        ) from e

    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        raise RuntimeError(f"Unexpected API response: {json.dumps(data)[:500]}") from e
    return content.strip()
