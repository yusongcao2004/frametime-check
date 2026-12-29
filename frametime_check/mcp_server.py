"""Optional MCP server: lets an MCP client (an LLM agent) read the stored runs and run the comparison.

Read-only. Needs the `mcp` package, version 2. The rest of the tool does not need it.
Run it with: python3 -m frametime_check.mcp_server --db frametime.db
"""
from __future__ import annotations

import argparse
import sqlite3
from contextlib import closing
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .compare import compare
from .store import CONFIG_FIELDS, connect_read_only, select_runs

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False)
INSTRUCTIONS = (
    "Frame-time measurements of repeated benchmark runs. Call list_runs first. compare_runs reports a difference "
    "only when it is larger than the spread between repeated runs. Quote its numbers and the CSV rows it returns; "
    "do not estimate. If it answers 'not comparable' or 'not enough runs', report that and stop."
)


def build_server(db_path: str) -> MCPServer:
    server = MCPServer("frametime-check", instructions=INSTRUCTIONS)

    @server.tool(annotations=READ_ONLY)
    def list_runs(source: str = "displayed") -> list[dict[str, Any]]:
        """All stored runs: label, game, scene, gpu, driver, resolution, settings, capture file, CSV rows and metrics.

        source is 'displayed' (time between two frames reaching the screen) or 'presented' (time between Present calls).
        FPS values are frames per second; p99_ms and max_ms are frame intervals in milliseconds.
        """
        try:
            with closing(connect_read_only(db_path)) as conn:
                runs = select_runs(conn, "*", source)
        except (ValueError, sqlite3.Error) as error:  # only a ToolError reaches the client with its text
            raise ToolError(str(error)) from error
        keep = ("label", *CONFIG_FIELDS, "settings", "capture", "first_row", "last_row", "frames", "duration_s",
                "avg_fps", "low_1pct_fps", "low_0_1pct_fps", "p99_ms", "max_ms", "other_frame_types",
                "other_swap_chain_frames")
        return [{key: run[key] for key in keep} for run in runs]

    @server.tool(annotations=READ_ONLY)
    def compare_runs(baseline: str, candidate: str, vary: list[str] | None = None,
                     source: str = "displayed", min_effect: float = 3.0) -> dict[str, Any]:
        """Compare two groups of runs: is the candidate slower, faster, or is the result inconclusive?

        baseline and candidate are run labels or patterns, comma-separated, for example 'fg-off-*'.
        vary lists the fields or settings that are allowed to differ between the groups (for example
        ['frame_generation'] or ['driver']). Any other difference makes the result 'not comparable'.
        Each group needs at least three runs. The result contains, for every run, the capture file and the
        CSV rows its numbers come from.
        """
        try:
            with closing(connect_read_only(db_path)) as conn:
                result = compare(select_runs(conn, baseline, source), select_runs(conn, candidate, source),
                                 vary or [], min_effect)
        except (ValueError, sqlite3.Error) as error:
            raise ToolError(str(error)) from error
        result["source"] = source
        return result

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="frametime.db", help="SQLite file written by 'ingest'")
    build_server(parser.parse_args().db).run(transport="stdio")


if __name__ == "__main__":
    main()
