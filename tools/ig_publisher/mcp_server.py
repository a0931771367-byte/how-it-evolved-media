#!/usr/bin/env python3
"""MCP server exposing the Instagram publisher as tools (stdio transport).

Requires `pip install "mcp>=2"`. Credentials are read from the same environment
variables as igpub.py.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from mcp.server.mcpserver import MCPServer  # noqa: E402

import igpub  # noqa: E402

mcp = MCPServer("ig-publisher")


@mcp.tool()
def check_account() -> dict:
    """Verify the Instagram token and show the publishing quota used in the last 24 hours."""
    return {"account": igpub.account(), "publishing_limit": igpub.publishing_limit()}


@mcp.tool()
def list_queue() -> list[dict]:
    """List queued Reels with their publish time, whether they were published, and any problems."""
    return [{"id": e["id"], "publish_at": e.get("publish_at"), "video": e.get("video"),
             "published": igpub.record_path(e["id"]).exists(),
             "problems": igpub.validate_entry(e)} for e in igpub.load_queue()]


@mcp.tool()
def publish_reel(video: str, caption: str, cover: str | None = None,
                 first_comment: str | None = None, dry_run: bool = True) -> dict:
    """Publish a Reel now. `video` and `cover` are repo paths or public https URLs; the
    cover must be a JPEG. Runs as a dry run unless dry_run is false."""
    return igpub.publish_reel(video, caption, cover, first_comment, dry_run=dry_run)


@mcp.tool()
def recent_posts(limit: int = 5) -> list[dict]:
    """The account's most recent posts with permalinks."""
    return igpub.recent_media(limit)


if __name__ == "__main__":
    mcp.run()
