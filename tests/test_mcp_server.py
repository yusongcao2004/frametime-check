import asyncio
import json
import os
import tempfile
import unittest

from frametime_check.store import connect, ingest
from tests.helpers import manifest_entry, write_capture

try:
    from mcp import Client
    from frametime_check.mcp_server import build_server
except ImportError:  # the mcp package is optional
    Client = None


@unittest.skipIf(Client is None, "the optional 'mcp' package is not installed")
class McpServerTest(unittest.TestCase):
    def test_an_mcp_client_gets_the_verdict_and_the_rows_behind_it(self):
        with tempfile.TemporaryDirectory() as folder:
            base = write_capture(os.path.join(folder, "base.csv"), [(3000, 10.0)] * 3, seed=1)
            cand = write_capture(os.path.join(folder, "cand.csv"), [(3000, 11.0)] * 3, seed=2)
            manifest = os.path.join(folder, "m.json")
            with open(manifest, "w", encoding="utf-8") as handle:
                json.dump([manifest_entry("base.csv", base, "base"),
                           manifest_entry("cand.csv", cand, "cand", settings={"mode": "b"})], handle)
            db = os.path.join(folder, "t.db")
            conn = connect(db)
            ingest(conn, manifest)
            conn.close()

            async def session():
                async with Client(build_server(db)) as client:
                    tools = await client.list_tools()
                    listed = await client.call_tool("list_runs", {})
                    compared = await client.call_tool(
                        "compare_runs", {"baseline": "base-*", "candidate": "cand-*", "vary": ["mode"]})
                    refused = await client.call_tool("compare_runs", {"baseline": "base-*", "candidate": "cand-*"})
                    return tools, listed, compared, refused

            async def without_database():
                async with Client(build_server(os.path.join(folder, "typo.db"))) as client:
                    return await client.call_tool("list_runs", {})

            missing = asyncio.run(without_database())
            self.assertTrue(missing.is_error)
            self.assertIn("no such database", missing.content[0].text)
            self.assertFalse(os.path.exists(os.path.join(folder, "typo.db")))
            tools, listed, compared, refused = asyncio.run(session())
            self.assertEqual(sorted(tool.name for tool in tools.tools), ["compare_runs", "list_runs"])
            self.assertTrue(all(tool.annotations.read_only_hint for tool in tools.tools))
            self.assertEqual(len(listed.structured_content["result"]), 6)
            result = compared.structured_content
            self.assertEqual(result["metrics"]["avg_fps"]["verdict"], "slower")
            self.assertEqual(result["baseline"][0]["capture"], "base.csv")
            self.assertEqual(refused.structured_content["status"], "not comparable")


if __name__ == "__main__":
    unittest.main()
