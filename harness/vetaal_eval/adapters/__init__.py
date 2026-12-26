from __future__ import annotations

from pathlib import Path

from .base import Adapter, AdapterError, Context, SearchResponse


def make_adapter(config: dict, log_dir: Path) -> Adapter:
    kind = config.get("adapter")
    if kind == "ripgrep":
        from .ripgrep import RipgrepAdapter
        return RipgrepAdapter(config)
    if kind == "mcp_stdio":
        from .mcp_stdio import McpStdioAdapter
        return McpStdioAdapter(config, log_dir)
    if kind == "command":
        from .command import CommandAdapter
        return CommandAdapter(config)
    raise AdapterError(f"unknown adapter {kind!r} (use ripgrep, mcp_stdio or command)")


__all__ = ["Adapter", "AdapterError", "Context", "SearchResponse", "make_adapter"]
