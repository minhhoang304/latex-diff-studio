"""Unit and HTTP handler tests for latex_diff_engine and server."""

from __future__ import annotations

import io
import json
import unittest

from latex_diff_engine import (
    DiffOptions,
    compute_raw_diff,
    compute_rendered_diff,
    ensure_compilable_document,
    extract_body_and_macros,
    generate_fallback_diff_tex,
)
from server import CompareToolHandler, detect_tex_capabilities, load_examples


def _invoke_handler(
    method: str, path: str, body: bytes = b""
) -> tuple[int, dict[str, str], bytes]:
    """Invoke CompareToolHandler directly over in-memory streams (no TCP socket)."""
    handler = CompareToolHandler.__new__(CompareToolHandler)
    handler.path = path
    handler.command = method
    handler.request_version = "HTTP/1.1"
    handler.client_address = ("127.0.0.1", 0)
    handler.headers = {"Content-Length": str(len(body))}
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    status_holder = [200]
    headers_out: dict[str, str] = {}

    def _send_response(code: int, message: str | None = None) -> None:
        status_holder[0] = int(code)

    def _send_header(key: str, val: str) -> None:
        headers_out[key.lower()] = val

    def _end_headers() -> None:
        return None

    def _send_error(code: int, message: str | None = None, explain: str | None = None) -> None:
        status_holder[0] = int(code)

    handler.send_response = _send_response  # type: ignore[method-assign]
    handler.send_header = _send_header  # type: ignore[method-assign]
    handler.end_headers = _end_headers  # type: ignore[method-assign]
    handler.send_error = _send_error  # type: ignore[method-assign]

    if method == "GET":
        handler.do_GET()
    elif method == "POST":
        handler.do_POST()
    else:
        raise ValueError(f"Unsupported method: {method}")

    return status_holder[0], headers_out, handler.wfile.getvalue()


class TestLatexDiffEngine(unittest.TestCase):
    def test_raw_diff_detects_insert_delete_and_replace(self) -> None:
        left = "We study $x + y$ in Section 1.\nSecond line."
        right = "We analyze $x + z$ in Section 1.\nSecond line.\nThird line."
        res = compute_raw_diff(left, right, DiffOptions())
        self.assertGreater(res["stats"]["added_tokens"], 0)
        self.assertGreater(res["stats"]["deleted_tokens"], 0)
        self.assertIn("raw-del-tok", res["unified_html"])
        self.assertIn("raw-ins-tok", res["unified_html"])
        self.assertEqual(len(res["side_by_side"]), 3)

    def test_rendered_math_delimiters_stay_intact(self) -> None:
        left = r"Let $\frac{a+b}{c}$ be positive."
        right = r"Let $\frac{a+d}{c}$ be positive."
        res = compute_rendered_diff(left, right, DiffOptions())
        unified = res["unified_html"]
        self.assertIn(r"\(\frac{a+b}{c}\)", unified)
        self.assertIn(r"\(\frac{a+d}{c}\)", unified)
        self.assertNotIn(r"\frac{a+<del>", unified)
        self.assertEqual(res["stats"]["math_changes"], 2)

    def test_display_math_source_strip_and_safety(self) -> None:
        left = "\\begin{equation}\nE = mc^2\n\\end{equation}"
        right = "\\begin{equation}\nE = \\gamma mc^2\n\\end{equation}"
        res = compute_rendered_diff(left, right, DiffOptions())
        self.assertEqual(res["stats"]["math_changes"], 1)
        self.assertIn("math-source-strip", res["unified_html"])
        self.assertIn(r"\gamma", res["unified_html"])

    def test_filters_ignore_comments_whitespace_and_formatting(self) -> None:
        left = "Hello   \\textbf{world}! % old comment"
        right = "Hello world! % new comment"
        strict = compute_raw_diff(left, right, DiffOptions())
        self.assertGreater(strict["stats"]["hunk_count"], 0)

        relaxed = compute_raw_diff(
            left,
            right,
            DiffOptions(
                ignore_whitespace=True,
                ignore_comments=True,
                ignore_formatting=True,
            ),
        )
        self.assertEqual(relaxed["stats"]["hunk_count"], 0)

        rend_relaxed = compute_rendered_diff(
            left,
            right,
            DiffOptions(
                ignore_whitespace=True,
                ignore_comments=True,
                ignore_formatting=True,
            ),
        )
        self.assertEqual(rend_relaxed["stats"]["hunk_count"], 0)

    def test_extract_body_and_macros_strips_declarations_from_rendered(self) -> None:
        doc = (
            "\\documentclass{article}\n"
            "\\newcommand{\\R}{\\mathbb{R}}\n"
            "\\DeclareMathOperator*{\\argmin}{arg\\,min}\n"
            "\\begin{document}\n"
            "Value $x \\in \\R$.\n"
            "\\end{document}\n"
        )
        preamble, body, macros = extract_body_and_macros(doc)
        self.assertIn(r"\documentclass{article}", preamble)
        self.assertEqual(body, r"Value $x \in \R$.")
        self.assertIn(r"\newcommand{\R}{\mathbb{R}}", macros)
        self.assertIn(r"\DeclareMathOperator*{\argmin}{arg\,min}", macros)

        # Inline snippet with macro declaration must not leak into rendered HTML
        snippet_a = "\\newcommand{\\R}{\\mathbb{R}}\nConsider $x \\in \\R$."
        snippet_b = "\\newcommand{\\R}{\\mathbb{R}}\nConsider $y \\in \\R$."
        rend = compute_rendered_diff(snippet_a, snippet_b, DiffOptions())
        self.assertNotIn("newcommand", rend["unified_html"])
        self.assertIn(r"\newcommand{\R}{\mathbb{R}}", rend["extracted_macros"])

    def test_table_and_list_rendering(self) -> None:
        left = (
            "\\begin{itemize}\\item First item\\item Second item\\end{itemize}\n\n"
            "\\begin{tabular}{lc}A & 1 \\\\ B & 2\\end{tabular}"
        )
        right = (
            "\\begin{itemize}\\item First item\\item Updated item\\end{itemize}\n\n"
            "\\begin{tabular}{lc}A & 1 \\\\ B & 3\\end{tabular}"
        )
        res = compute_rendered_diff(left, right, DiffOptions())
        self.assertIn("latex-list", res["unified_html"])
        self.assertIn("latex-table", res["unified_html"])
        self.assertIn("cell-mod", res["unified_html"])

    def test_compilable_wrapper_and_fallback_diff_tex(self) -> None:
        wrapped = ensure_compilable_document(r"Hello $x^2$.")
        self.assertIn(r"\documentclass", wrapped)
        self.assertIn(r"\begin{document}", wrapped)

        diff_tex = generate_fallback_diff_tex(
            r"Old $a+b$ text.", r"New $a+c$ text."
        )
        self.assertIn(r"\DIFdel{Old}", diff_tex)
        self.assertIn(r"\DIFadd{New}", diff_tex)
        self.assertIn(r"$a+b$", diff_tex)
        self.assertIn(r"$a+c$", diff_tex)


class TestServerHandlers(unittest.TestCase):
    def test_get_index_capabilities_and_examples(self) -> None:
        status, headers, raw = _invoke_handler("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        self.assertIn(b"LaTeX CompaReTool", raw)

        status, _, raw = _invoke_handler("GET", "/api/capabilities")
        self.assertEqual(status, 200)
        caps = json.loads(raw.decode("utf-8"))
        self.assertIn("pdf_compile_ready", caps)
        self.assertIn("tools", caps)

        status, _, raw = _invoke_handler("GET", "/api/examples")
        self.assertEqual(status, 200)
        exs = json.loads(raw.decode("utf-8"))["examples"]
        self.assertGreaterEqual(len(exs), 2)

    def test_post_diff(self) -> None:
        payload = json.dumps(
            {
                "left": r"The energy is $E = mc^2$.",
                "right": r"The relativistic energy is $E = \gamma mc^2$.",
                "options": {},
            }
        ).encode("utf-8")
        status, _, raw = _invoke_handler("POST", "/api/diff", payload)
        self.assertEqual(status, 200)
        data = json.loads(raw.decode("utf-8"))
        self.assertIn("raw", data)
        self.assertIn("rendered", data)
        self.assertIn("fallback_diff_tex", data)
        self.assertGreater(data["rendered"]["stats"]["math_changes"], 0)

    def test_bundled_examples_diff_cleanly(self) -> None:
        exs = load_examples()
        self.assertGreaterEqual(len(exs), 2)
        for ex in exs:
            raw_res = compute_raw_diff(ex["left"], ex["right"], DiffOptions())
            rend_res = compute_rendered_diff(ex["left"], ex["right"], DiffOptions())
            self.assertGreater(raw_res["stats"]["hunk_count"], 0)
            self.assertGreater(rend_res["stats"]["hunk_count"], 0)


    def test_tab_lifecycle_and_shutdown(self) -> None:
        from server import LIFECYCLE
        LIFECYCLE.active_tabs.clear()
        LIFECYCLE.auto_shutdown = False
        LIFECYCLE.shutdown_requested = False

        p1 = json.dumps({"tab_id": "t1"}).encode("utf-8")
        st, _, raw = _invoke_handler("POST", "/api/tab-open", p1)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw.decode("utf-8"))["active_tabs"], 1)

        st, _, raw = _invoke_handler("POST", "/api/tab-close", p1)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw.decode("utf-8"))["active_tabs"], 0)

        st, _, raw = _invoke_handler("POST", "/api/shutdown", b"{}")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw.decode("utf-8"))["status"], "shutting_down")
        self.assertTrue(LIFECYCLE.shutdown_requested)
        LIFECYCLE.shutdown_requested = False

    def test_reusable_server_and_favicon(self) -> None:
        from server import ReusableThreadingHTTPServer
        self.assertTrue(ReusableThreadingHTTPServer.allow_reuse_address)
        self.assertTrue(ReusableThreadingHTTPServer.daemon_threads)
        st, _, _ = _invoke_handler("GET", "/favicon.ico")
        self.assertEqual(st, 204)

if __name__ == "__main__":
    unittest.main()
