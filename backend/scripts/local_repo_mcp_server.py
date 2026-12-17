"""Read-only MCP server exposing local git repositories (Streamable HTTP).

Runs as its own process so ChangeRadar talks to it exactly as to any remote MCP server.

    python scripts/local_repo_mcp_server.py --roots C:\\src --port 8765
    # register in ChangeRadar: url http://127.0.0.1:8765/mcp (requires MCP_ALLOW_INSECURE_HTTP=true for http)

Tools (all read-only, confined to --roots, no fetch/push/write):
  list_pull_requests(repository)            PR refs available locally
  list_files(repository, ref, prefix="")    files at a ref
  read_file(repository, path, ref)          file content at a ref (bounded)
  git_log(repository, ref, limit=10)        recent commit subjects
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def build_server(roots: str, host: str, port: int):
    from mcp.server.fastmcp import FastMCP

    from app.integrations.adapters.local_git import LocalGitAdapter

    adapter = LocalGitAdapter(roots=roots)
    server = FastMCP("changeradar-local-repositories", host=host, port=port)

    @server.tool()
    def list_pull_requests(repository: str) -> list[dict]:
        """List pull requests available locally (refs/pull/*, refs/remotes/pr/*, pr/* branches)."""
        return [p.model_dump() for p in adapter.list_pull_requests(repository)]

    @server.tool()
    def list_files(repository: str, ref: str, prefix: str = "") -> list[str]:
        """List repository files at a ref, optionally under a path prefix (max 500)."""
        return [p for p in adapter.list_repository_files(repository, ref, limit=20000) if p.startswith(prefix)][:500]

    @server.tool()
    def read_file(repository: str, path: str, ref: str) -> str:
        """Return a file's content at a ref (first 20,000 bytes)."""
        return adapter.get_file_content(repository, path, ref, max_bytes=20000)

    @server.tool()
    def git_log(repository: str, ref: str, limit: int = 10) -> list[str]:
        """Return recent commit subjects reachable from a ref."""
        repo = adapter._repo_path(repository)
        return adapter._git(repo, "log", f"-{max(1, min(limit, 50))}", "--format=%h %s", ref).splitlines()

    return server


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--roots", required=True, help="comma-separated directories containing git repositories")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    build_server(args.roots, args.host, args.port).run(transport="streamable-http")


if __name__ == "__main__":
    main()
