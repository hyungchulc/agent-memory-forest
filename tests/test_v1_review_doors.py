"""The command door and the MCP door after the 1.0.0b2 review.

A line or a body that JSON cannot load, a request id that cannot be written back, a Host or an Origin the
library cannot read, and a bind address that cannot be served are each answered by their code; a count of
pages is at least 1; the documented baseline command runs in a new forest; a setup record edited by hand
is not a fault of the package; and `forest setup` keeps the owner's comments in `agents.orchestrators`.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bounds  # noqa: E402,F401  every invocation has a deadline

from test_v1_find import FILES  # noqa: E402
from v1_support import ForestTestCase  # noqa: E402

from memory_forest import cli, mcp, search  # noqa: E402
from memory_forest.errors import MemoryForestError  # noqa: E402

RANGE = "2051-03-01..2051-03-03"


class DoorsCase(ForestTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = self.make_forest(FILES)
        self.assertEqual(search.build(self.root)["busy"], False)

    def stdio(self, lines: list[bytes], reader: str = "till-bot") -> list[dict]:
        out = io.BytesIO()
        with contextlib.redirect_stderr(io.StringIO()):
            mcp.serve_stdio(self.root, reader, stdin=io.BytesIO(b"".join(line + b"\n" for line in lines)), stdout=out)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def tool(self, name: str, arguments: dict, reader: str = "till-bot", version: str = "2025-06-18") -> dict:
        reply, _ = mcp.handle_message(
            self.root, reader,
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
            "stdio", version,
        )
        return reply

    def forest(self, *arguments: str, stdin: str | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        old = sys.stdin
        if stdin is not None:
            sys.stdin = io.TextIOWrapper(io.BytesIO(stdin.encode("utf-8")), encoding="utf-8")
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    code = cli.forest_main([*arguments, "--root", str(self.root)])
                except SystemExit as exc:
                    code = int(exc.code or 0)
        finally:
            sys.stdin = old
        return code, out.getvalue(), err.getvalue()


INIT = b'{"jsonrpc":"2.0","id":0,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}'
PING = b'{"jsonrpc":"2.0","id":99,"method":"ping"}'
# Valid JSON text that Python's json refuses with a ValueError that is not a JSONDecodeError.
LONG_NUMBER = (b'{"jsonrpc":"2.0","id":30,"method":"tools/call","params":{"name":"memory_search",'
               b'"arguments":{"words":"oven","limit":' + b"9" * 5000 + b"}}}")
# JSON nested deeper than the interpreter's recursion limit: RecursionError, not JSONDecodeError.
DEEP = b"[" * 100_000 + b"]" * 100_000


class UnreadableLineTests(DoorsCase):
    """mcp.py docstring: a line that is not a JSON value is answered with a parse error, never with silence."""

    def test_stdio_answers_a_line_json_cannot_load_because_of_a_long_number(self) -> None:
        replies = self.stdio([INIT, LONG_NUMBER, PING])
        self.assertEqual([reply.get("id") for reply in replies], [0, None, 99], replies[1:])
        self.assertEqual(replies[1]["error"]["code"], -32700)

    def test_stdio_answers_a_line_nested_too_deep(self) -> None:
        replies = self.stdio([INIT, DEEP, PING])
        self.assertEqual([reply.get("id") for reply in replies], [0, None, 99], replies[1:])
        self.assertIn(replies[1]["error"]["code"], (-32700, -32600))

    def test_http_answers_a_body_json_cannot_load_because_of_a_long_number(self) -> None:
        token = mcp.ensure_token(self.root).decode("ascii")
        server = mcp.serve_http(self.root, "till-bot", "127.0.0.1", 0, token=token.encode("ascii"))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        self.addCleanup(connection.close)
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + token,
                   "MCP-Protocol-Version": "2025-06-18"}
        with contextlib.redirect_stderr(io.StringIO()):
            connection.request("POST", "/mcp", body=LONG_NUMBER, headers=headers)
            try:
                response = connection.getresponse()
            except (http.client.HTTPException, OSError) as exc:
                self.fail(f"the server closed the connection without any HTTP response: {exc!r}")
        body = response.read()
        self.assertEqual(response.status, 400, body)
        self.assertEqual(json.loads(body)["error"]["code"], -32700)


class TimelineLimitTests(DoorsCase):
    """`--limit`: "how many pages to return". `forest search --limit 0` is `search_limit`; the timeline is silent."""

    def pages(self, *extra: str) -> tuple[int, dict]:
        code, out, _err = self.forest("timeline", "query", RANGE, "--as", "front-desk", "--json", *extra)
        return code, json.loads(out)

    def test_a_negative_limit_is_refused_and_does_not_drop_the_last_pages(self) -> None:
        code, whole = self.pages()
        self.assertEqual(code, 0)
        self.assertGreater(len(whole["results"]), 1)
        code, cut = self.pages("--limit", "-1")
        if code == 0:
            self.assertEqual(len(cut["results"]), len(whole["results"]),
                             "--limit -1 answered ok and silently left out the last page")
        self.assertEqual((code, cut.get("error", {}).get("code")), (2, "search_limit"))

    def test_a_limit_of_zero_is_refused_as_search_refuses_it(self) -> None:
        code, body = self.forest("search", "oven", "--as", "front-desk", "--json", "--limit", "0")[:2]
        self.assertEqual((code, json.loads(body)["error"]["code"]), (2, "search_limit"))
        code, cut = self.pages("--limit", "0")
        self.assertEqual(code, 2, f"--limit 0 answered ok with {len(cut.get('results', []))} pages")


SURROGATE_ID = b'{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}'


class SurrogateIdTests(DoorsCase):
    """mcp.py, serve_stdio: "One bad line does not end the server." A request id is echoed in the reply."""

    def test_stdio_still_answers_after_a_request_whose_id_holds_a_lone_surrogate(self) -> None:
        replies = self.stdio([INIT, SURROGATE_ID, PING])
        self.assertEqual(replies[-1].get("id"), 99, "the server stopped reading after the odd id; replies: "
                         + repr([reply.get("id") for reply in replies]))
        self.assertEqual(len(replies), 3, "the request with the odd id got no reply at all")

    def test_http_answers_a_request_whose_id_holds_a_lone_surrogate(self) -> None:
        token = mcp.ensure_token(self.root).decode("ascii")
        server = mcp.serve_http(self.root, "till-bot", "127.0.0.1", 0, token=token.encode("ascii"))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        self.addCleanup(connection.close)
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + token,
                   "MCP-Protocol-Version": "2025-06-18"}
        with contextlib.redirect_stderr(io.StringIO()):
            connection.request("POST", "/mcp", body=SURROGATE_ID, headers=headers)
            try:
                response = connection.getresponse()
            except (http.client.HTTPException, OSError) as exc:
                self.fail(f"the server closed the connection without any HTTP response: {exc!r}")
        self.assertIn(response.status, (200, 400), response.read())


class HostAndOriginTests(DoorsCase):
    """A request the HTTP door turns away for its Host or Origin gets the 403 it gives every other one."""

    def answer(self, extra: dict) -> int:
        token = mcp.ensure_token(self.root).decode("ascii")
        server = mcp.serve_http(self.root, "till-bot", "127.0.0.1", 0, token=token.encode("ascii"))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        self.addCleanup(connection.close)
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + token,
                   "MCP-Protocol-Version": "2025-06-18"}
        for key, value in extra.items():
            headers[key] = value.replace("PORT", str(port))
        body = b'{"jsonrpc":"2.0","id":1,"method":"ping"}'
        with contextlib.redirect_stderr(io.StringIO()):
            connection.putrequest("POST", "/mcp", skip_host="Host" in headers)
            for key, value in headers.items():
                connection.putheader(key, value.encode("latin-1"))
            connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body)
            try:
                response = connection.getresponse()
            except (http.client.HTTPException, OSError) as exc:
                self.fail(f"the server closed the connection without any HTTP response: {exc!r}")
        response.read()
        return response.status

    def test_a_plain_foreign_origin_is_answered_403(self) -> None:
        # The control: this one passes on the released tree.
        self.assertEqual(self.answer({"Origin": "http://example.com"}), 403)

    def test_an_origin_with_an_unclosed_bracket_is_answered_403(self) -> None:
        self.assertEqual(self.answer({"Origin": "http://[::1"}), 403)

    def test_a_host_with_a_superscript_digit_is_answered_403(self) -> None:
        self.assertEqual(self.answer({"Host": "12\u00b2.0.0.1:PORT"}), 403)


class HttpBindTests(DoorsCase):
    """`forest mcp --http`: an address that cannot be served is about --http, not about a folder."""

    def test_a_port_already_in_use_is_not_reported_as_a_folder_problem(self) -> None:
        taken = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(taken.close)
        taken.bind(("127.0.0.1", 0))
        taken.listen(1)
        code, out, err = self.forest("mcp", "--as", "till-bot", "--http", str(taken.getsockname()[1]), "--json")
        self.assertEqual(code, 2, out + err)
        error = json.loads(out)["error"]
        self.assertNotEqual(error["code"], "filesystem_error", error)
        self.assertNotIn("folder", error["message"], error)

    def test_a_host_that_is_no_address_is_not_reported_as_a_folder_problem(self) -> None:
        code, out, err = self.forest("mcp", "--as", "till-bot", "--http", "256.1.1.1:8123", "--json")
        self.assertEqual(code, 2, out + err)
        error = json.loads(out)["error"]
        self.assertNotEqual(error["code"], "filesystem_error", error)
        self.assertNotIn("folder", error["message"], error)

    def test_a_colon_and_a_port_with_no_host_does_not_bind_every_interface(self) -> None:
        # The help: "PORT, or HOST:PORT. PORT alone binds to loopback". `:8123` names no host.
        try:
            host, port = mcp.parse_bind(":8123")
        except MemoryForestError as exc:
            self.assertEqual(exc.code, "mcp_bind")
            return
        self.assertTrue(mcp.is_loopback(host), f"--http :8123 binds {host!r}, which is every interface")


class LintBaselineExampleTests(ForestTestCase):
    """docs/tools.md, `forest lint`: `forest lint --baseline .forest/baselines/before.json` is the example."""

    def test_the_documented_baseline_command_runs_in_a_new_forest(self) -> None:
        root = self.base / "fresh"
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(cli.forest_main(["init", str(root)]), 0)
        before = os.getcwd()
        os.chdir(root)
        try:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.forest_main(["lint", "--baseline", ".forest/baselines/before.json"])
        finally:
            os.chdir(before)
        self.assertEqual(code, 0, "the documented command was refused: " + err.getvalue())
        self.assertTrue((root / ".forest" / "baselines" / "before.json").is_file())


class SetupRecordTests(DoorsCase):
    """A hand-edited setup record is a state of the forest: a refusal by its code, not a fault of the package."""

    def test_a_setup_record_whose_answers_are_not_a_table_is_not_an_internal_error(self) -> None:
        folder = self.root / ".forest" / "setup"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "till-bot.json").write_text('{"answers": 5}\n', encoding="utf-8")
        code, out, err = self.forest("log", "--as", "till-bot", "--json", stdin="the till counted the trays\n")
        body = json.loads(out)
        self.assertNotEqual(body.get("error", {}).get("code"), "internal_error", body)
        reply = self.tool("memory_log", {"text": "the till counted the trays"})
        self.assertNotIn('"tool_failed"', json.dumps(reply))

    def test_doctor_is_not_an_internal_error_over_such_a_record(self) -> None:
        folder = self.root / ".forest" / "setup"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "till-bot.json").write_text('{"answers": 5}\n', encoding="utf-8")
        code, out, err = self.forest("doctor", "--as", "till-bot", "--json")
        self.assertNotIn("internal_error", out + err)

    def test_setup_of_another_agent_is_not_an_internal_error_over_such_a_record(self) -> None:
        folder = self.root / ".forest" / "setup"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "till-bot.json").write_text('{"answers": 5}\n', encoding="utf-8")
        code, out, err = self.forest("setup", "--as", "Night Bot", "--main", "no", "--conversations", "none",
                                     "--keeper", "this", "--when", "every night", "--daily-model", "small",
                                     "--filing-model", "large", "--dry-run", "--json")
        self.assertNotIn("internal_error", out + err)


class SetupKeepsBytesTests(ForestTestCase):
    """docs/tools.md, `forest setup`: the id is added to `agents.orchestrators`, "every other byte of the file kept"."""

    SETTINGS = (
        '[forest]\ntimezone = "UTC"\nlanguage = "en"\n\n[owner]\nid = "ilse"\nname = "Ilse"\n\n'
        '[agents]\norchestrators = [\n  "old-bot", # the main one, since March\n]\n'
    )

    def test_a_comment_inside_the_orchestrators_list_survives_setup(self) -> None:
        root = self.base / "fresh"
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(cli.forest_main(["init", str(root)]), 0)
            (root / "forest.toml").write_text(self.SETTINGS, encoding="utf-8")
            code = cli.forest_main(["setup", "--root", str(root), "--as", "New Bot", "--main", "yes",
                                    "--conversations", "none", "--keeper", "nobody"])
        self.assertEqual(code, 0, err.getvalue())
        after = (root / "forest.toml").read_text(encoding="utf-8")
        self.assertIn('"new-bot"', after)
        self.assertIn("# the main one, since March", after, "setup rewrote the list and dropped the owner's comment:\n" + after)

    def test_a_list_setup_does_not_change_is_left_byte_for_byte(self) -> None:
        # --main no for a new agent changes nothing in agents.orchestrators, so the list is not touched.
        root = self.base / "fresh"
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(cli.forest_main(["init", str(root)]), 0)
            (root / "forest.toml").write_text(self.SETTINGS, encoding="utf-8")
            code = cli.forest_main(["setup", "--root", str(root), "--as", "New Bot", "--main", "no",
                                    "--conversations", "none", "--keeper", "nobody"])
        self.assertEqual(code, 0, err.getvalue())
        after = (root / "forest.toml").read_text(encoding="utf-8")
        self.assertIn("[agents.known.new-bot]", after)
        self.assertTrue(after.startswith(self.SETTINGS), "setup rewrote a list it had no change for:\n" + after)


if __name__ == "__main__":
    import unittest

    unittest.main()
