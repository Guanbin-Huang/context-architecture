"""Explicit input files only. No home-directory crawl, credentials or remote calls."""

import datetime as dt
import hashlib
import json
from pathlib import Path


def codex(path, thread):
    """Consume user/assistant text messages from one explicitly selected JSONL session."""
    if not thread.strip():
        raise ValueError("Choose a stable, nonempty conversation label")
    with Path(path).open(encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("type") != "response_item":
                continue
            item = event["payload"]
            role = item.get("role")
            if item.get("type") != "message" or role not in ("user", "assistant"):
                continue
            if role == "assistant" and item.get("phase") == "commentary":
                continue
            blocks = item.get("content", [])
            text = "\n".join(
                part["text"] for part in blocks if part.get("type") in ("input_text", "output_text")
            ).strip()
            if not text or text.startswith(
                ("<environment_context>", "# AGENTS.md", "<permissions instructions>")
            ):
                continue
            yield dict(
                source="session",
                conversation=thread,
                title=thread,
                id=str(item.get("id") or i),
                author=role,
                mine=role == "user",
                at=event["timestamp"],
                text=text,
            )


def mapped(path, description):
    """Normalize an authorized local JSON array using an explicit mapping of field names."""
    cfg = json.loads(Path(description).read_text())
    source = cfg["source"]
    if source not in ("meeting", "recording", "post", "comment", "calendar", "wechat", "request"):
        raise ValueError("unsupported mapping source")
    fields = cfg["fields"]
    items = json.loads(Path(path).read_text())
    for part in cfg.get("array_path", []):
        items = items[part]
    if not isinstance(items, list):
        raise ValueError("expected JSON array")
    for item in items:
        row = {k: item[v] for k, v in fields.items()}
        if "mine" not in row:
            row["mine"] = False
        if "conversation" not in row:
            row["conversation"] = cfg["conversation"]
        if "title" not in row:
            row["title"] = cfg.get("title", row["conversation"])
        if type(row["at"]) is int:
            unit = cfg.get("timestamp_unit")
            if unit not in ("s", "ms"):
                raise ValueError("declare timestamp_unit for numeric timestamps")
            row["at"] = dt.datetime.fromtimestamp(
                row["at"] / (1000 if unit == "ms" else 1), dt.timezone.utc
            ).isoformat()
        row["id"] = str(row["id"])
        row["source"] = source
        yield row
