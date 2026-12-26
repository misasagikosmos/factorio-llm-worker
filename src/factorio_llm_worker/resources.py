"""Expose knowledge/*.md as MCP Resources, driven by knowledge/manifest.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

KNOWLEDGE_DIR = Path(__file__).resolve().parents[2] / "knowledge"
MANIFEST_PATH = KNOWLEDGE_DIR / "manifest.json"
RESOURCE_URI_PREFIX = "factorio-llm-worker://knowledge"


def load_manifest(path: Path = MANIFEST_PATH) -> list[dict[str, Any]]:
    """Load and validate the manifest; every file must exist on disk."""
    data = json.loads(Path(path).read_text())
    entries = data.get("topics") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"invalid knowledge manifest: {path}")
    seen: set[str] = set()
    for entry in entries:
        topic = entry.get("topic")
        filename = entry.get("file")
        if not topic or topic in seen or not filename:
            raise ValueError(f"invalid or duplicate manifest entry: {entry!r}")
        seen.add(topic)
        if not (Path(path).parent / filename).is_file():
            raise ValueError(f"manifest topic {topic!r} points to missing file {filename!r}")
        if not entry.get("version") or not entry.get("description") or not entry.get("sources"):
            raise ValueError(f"manifest entry {topic!r} missing version/description/sources")
    return entries


def register_resources(app: MCPServer, knowledge_dir: Path = KNOWLEDGE_DIR) -> None:
    """Register one static resource per manifest topic."""
    for entry in load_manifest(knowledge_dir / "manifest.json"):
        path = knowledge_dir / entry["file"]
        uri = f"{RESOURCE_URI_PREFIX}/{entry['topic']}"
        description = entry["description"]
        def _make_reader(_path: Path) -> object:
            def _read() -> str:
                return _path.read_text()
            return _read
        app.resource(
            uri,
            name=entry["topic"],
            title=entry.get("title", entry["topic"]),
            description=description,
            mime_type="text/markdown",
        )(_make_reader(path))

