#!/usr/bin/env python3
"""Zero-dependency local web server for LaTeX CompaReTool.

Serves the browser UI and exposes local endpoints for Raw/Rendered diffing
and optional local latexdiff + pdflatex/xelatex PDF compilation.
"""

from __future__ import annotations

import argparse
import base64
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
from typing import Dict, List, Optional, Tuple
import webbrowser

from latex_diff_engine import (
    DiffOptions,
    compute_raw_diff,
    compute_rendered_diff,
    ensure_compilable_document,
    generate_fallback_diff_tex,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
EXAMPLES_DIR = BASE_DIR / "examples"

EXTRA_TEX_SEARCH_DIRS = [
    "/Library/TeX/texbin",
    "/opt/homebrew/bin",
    "/usr/local/bin",
    str(Path.home() / "Library" / "TinyTeX" / "bin" / "universal-darwin"),
    str(Path.home() / ".TinyTeX" / "bin" / "universal-darwin"),
    "/usr/local/texlive/2026/bin/universal-darwin",
    "/usr/local/texlive/2025/bin/universal-darwin",
    "/usr/local/texlive/2024/bin/universal-darwin",
]


def _extended_env() -> Dict[str, str]:
    env = dict(os.environ)
    existing = env.get("PATH", "").split(":") if env.get("PATH") else []
    merged: List[str] = []
    for p in existing + EXTRA_TEX_SEARCH_DIRS:
        if p and p not in merged and os.path.isdir(p):
            merged.append(p)
    env["PATH"] = ":".join(merged)
    return env


def detect_tex_capabilities() -> Dict[str, object]:
    """Locate local latexdiff and TeX compilers across PATH and macOS TeX dirs."""
    env = _extended_env()
    search_path = env["PATH"]
    tools: Dict[str, Optional[str]] = {}
    for cmd in ("latexdiff", "pdflatex", "xelatex", "latexmk"):
        tools[cmd] = shutil.which(cmd, path=search_path)

    compiler = tools["pdflatex"] or tools["xelatex"]
    return {
        "tools": tools,
        "has_latexdiff": bool(tools["latexdiff"]),
        "has_compiler": bool(compiler),
        "preferred_compiler": "pdflatex" if tools["pdflatex"] else ("xelatex" if tools["xelatex"] else None),
        "pdf_compile_ready": bool(compiler),
    }


def compile_diff_pdf(
    left: str,
    right: str,
    extra_macros: str = "",
    preferred_engine: str = "pdflatex",
    options: Optional[DiffOptions] = None,
) -> Dict[str, object]:
    """Run latexdiff (if available) + pdflatex/xelatex to produce a tracked PDF."""
    caps = detect_tex_capabilities()
    tools: Dict[str, Optional[str]] = caps["tools"]  # type: ignore[assignment]
    compiler_name = (
        preferred_engine
        if preferred_engine in ("pdflatex", "xelatex") and tools.get(preferred_engine)
        else caps["preferred_compiler"]
    )
    compiler_path = tools.get(str(compiler_name)) if compiler_name else None
    latexdiff_path = tools.get("latexdiff")

    if not compiler_path:
        fallback_tex = generate_fallback_diff_tex(left, right, extra_macros, options)
        return {
            "success": False,
            "error": (
                "No local TeX compiler (pdflatex or xelatex) was found in PATH or "
                "/Library/TeX/texbin. You can download diff.tex or use Browser Print-to-PDF, "
                "or install BasicTeX/MacTeX to enable local PDF compilation."
            ),
            "diff_tex": fallback_tex,
            "log": "",
            "engine_used": None,
        }

    env = _extended_env()
    logs: List[str] = []

    with tempfile.TemporaryDirectory(prefix="comparetool_") as tmp:
        tmp_path = Path(tmp)
        env["TEXMFVAR"] = str(tmp_path / "texmf-var")
        old_tex = tmp_path / "old.tex"
        new_tex = tmp_path / "new.tex"
        diff_tex_path = tmp_path / "diff.tex"

        old_doc = ensure_compilable_document(left, extra_macros)
        new_doc = ensure_compilable_document(right, extra_macros)
        old_tex.write_text(old_doc, encoding="utf-8")
        new_tex.write_text(new_doc, encoding="utf-8")

        used_latexdiff = False
        if latexdiff_path:
            try:
                proc = subprocess.run(
                    [latexdiff_path, "--encoding=utf8", str(old_tex), str(new_tex)],
                    cwd=tmp,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    diff_tex_content = proc.stdout
                    used_latexdiff = True
                    if proc.stderr:
                        logs.append(f"[latexdiff stderr]\n{proc.stderr.strip()}")
                else:
                    logs.append(
                        f"[latexdiff exited {proc.returncode}; falling back to built-in diff.tex]\n"
                        f"{proc.stderr.strip()}"
                    )
                    diff_tex_content = generate_fallback_diff_tex(
                        left, right, extra_macros, options
                    )
            except Exception as exc:
                logs.append(f"[latexdiff error: {exc}; using built-in diff.tex]")
                diff_tex_content = generate_fallback_diff_tex(
                    left, right, extra_macros, options
                )
        else:
            logs.append("[latexdiff not found; compiling built-in diff.tex]")
            diff_tex_content = generate_fallback_diff_tex(
                left, right, extra_macros, options
            )

        diff_tex_path.write_text(diff_tex_content, encoding="utf-8")

        # Run compiler twice for cross-references if first pass succeeds
        pdf_path = tmp_path / "diff.pdf"
        compile_ok = False
        for run_idx in range(2):
            try:
                cproc = subprocess.run(
                    [
                        compiler_path,
                        "-interaction=nonstopmode",
                        "-halt-on-error",
                        "diff.tex",
                    ],
                    cwd=tmp,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=45,
                )
                logs.append(f"[{compiler_name} pass {run_idx + 1} exit={cproc.returncode}]")
                if cproc.stdout:
                    logs.append(cproc.stdout[-3000:])
                if cproc.stderr:
                    logs.append(cproc.stderr[-1000:])
                if cproc.returncode == 0 and pdf_path.exists():
                    compile_ok = True
                else:
                    compile_ok = False
                    break
            except subprocess.TimeoutExpired:
                logs.append(f"[{compiler_name} timed out after 45s]")
                compile_ok = False
                break

        if not compile_ok or not pdf_path.exists():
            return {
                "success": False,
                "error": f"{compiler_name} failed to compile diff.tex. Inspect the compiler log below.",
                "diff_tex": diff_tex_content,
                "log": "\n\n".join(logs),
                "engine_used": f"{'latexdiff + ' if used_latexdiff else ''}{compiler_name}",
            }

        pdf_b64 = base64.b64encode(pdf_path.read_bytes()).decode("ascii")
        return {
            "success": True,
            "pdf_base64": pdf_b64,
            "diff_tex": diff_tex_content,
            "log": "\n\n".join(logs),
            "engine_used": f"{'latexdiff + ' if used_latexdiff else 'built-in diff + '}{compiler_name}",
        }


def load_examples() -> List[Dict[str, str]]:
    """Load example comparison pairs from examples/ directory."""
    examples: List[Dict[str, str]] = []
    manifest = EXAMPLES_DIR / "examples.json"
    if manifest.exists():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            for item in data:
                left_p = EXAMPLES_DIR / item["left_file"]
                right_p = EXAMPLES_DIR / item["right_file"]
                if left_p.exists() and right_p.exists():
                    examples.append(
                        {
                            "id": item["id"],
                            "title": item["title"],
                            "description": item.get("description", ""),
                            "left": left_p.read_text(encoding="utf-8"),
                            "right": right_p.read_text(encoding="utf-8"),
                        }
                    )
        except Exception:
            pass
    return examples




class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that reuses TIME_WAIT sockets immediately and exits cleanly."""

    allow_reuse_address = True
    daemon_threads = True


class _ServerLifecycle:
    """Tracks open browser tabs for refresh-safe auto-shutdown and manual quit."""

    def __init__(self, auto_shutdown: bool = False, grace_seconds: float = 4.0) -> None:
        self._lock = threading.Lock()
        self.active_tabs: set[str] = set()
        self.auto_shutdown = auto_shutdown
        self.grace_seconds = grace_seconds
        self._timer: Optional[threading.Timer] = None
        self.httpd: Optional[ThreadingHTTPServer] = None
        self.shutdown_requested = False

    def attach(self, httpd: ThreadingHTTPServer, auto_shutdown: bool = True) -> None:
        with self._lock:
            self.httpd = httpd
            self.auto_shutdown = auto_shutdown
            self.shutdown_requested = False

    def cancel_pending_shutdown(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

    def register_tab(self, tab_id: str) -> int:
        with self._lock:
            if tab_id:
                self.active_tabs.add(tab_id)
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            return len(self.active_tabs)

    def unregister_tab(self, tab_id: str) -> int:
        with self._lock:
            self.active_tabs.discard(tab_id)
            remaining = len(self.active_tabs)
            if remaining == 0 and self.auto_shutdown and not self.shutdown_requested:
                if self._timer is not None:
                    self._timer.cancel()
                self._timer = threading.Timer(self.grace_seconds, self._grace_expired)
                self._timer.daemon = True
                self._timer.start()
            return remaining

    def _grace_expired(self) -> None:
        with self._lock:
            if len(self.active_tabs) > 0:
                return
            self.shutdown_requested = True
            httpd = self.httpd
        if httpd is not None:
            print("All browser tabs closed. Shutting down LaTeX CompaReTool...", flush=True)
            httpd.shutdown()

    def trigger_shutdown(self, delay: float = 0.15) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self.shutdown_requested = True
            httpd = self.httpd
        if httpd is not None:
            def _stop() -> None:
                print("Shutdown requested from UI. Stopping LaTeX CompaReTool...", flush=True)
                httpd.shutdown()
            t = threading.Timer(delay, _stop)
            t.daemon = True
            t.start()


LIFECYCLE = _ServerLifecycle(auto_shutdown=False, grace_seconds=4.0)


class CompareToolHandler(BaseHTTPRequestHandler):
    """HTTP handler serving static frontend assets and local JSON APIs."""

    server_version = "LaTeXCompaReTool/1.0"

    def log_message(self, fmt: str, *args: object) -> None:
        # Compact console logging
        print(f"[server] {self.address_string()} - {fmt % args}", flush=True)

    def _send_json(self, payload: object, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> Tuple[Optional[Dict[str, object]], Optional[str]]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None, "Invalid Content-Length header"
        if length > 10 * 1024 * 1024:
            return None, "Payload exceeds 10 MB limit"
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            return json.loads(raw.decode("utf-8")), None
        except Exception as exc:
            return None, f"Invalid JSON body: {exc}"

    def _serve_static(self, rel_path: str) -> None:
        clean = rel_path.lstrip("/") or "index.html"
        target = (STATIC_DIR / clean).resolve()
        try:
            target.relative_to(STATIC_DIR.resolve())
        except ValueError:
            self.send_error(HTTPStatus.FORBIDDEN, "Forbidden")
            return
        if not target.exists() or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            return
        mime, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/" or path == "/index.html":
            LIFECYCLE.cancel_pending_shutdown()
            self._serve_static("index.html")
        elif path.startswith("/static/"):
            self._serve_static(path[len("/static/") :])
        elif path == "/api/capabilities":
            self._send_json(detect_tex_capabilities())
        elif path == "/api/examples":
            self._send_json({"examples": load_examples()})
        elif path == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        payload, err = self._read_json_body()
        if err or payload is None:
            self._send_json({"error": err or "Bad request"}, HTTPStatus.BAD_REQUEST)
            return

        left = str(payload.get("left", ""))
        right = str(payload.get("right", ""))
        raw_opts = payload.get("options") or {}
        if not isinstance(raw_opts, dict):
            raw_opts = {}
        options = DiffOptions(
            ignore_whitespace=bool(raw_opts.get("ignore_whitespace", False)),
            ignore_comments=bool(raw_opts.get("ignore_comments", False)),
            ignore_formatting=bool(raw_opts.get("ignore_formatting", False)),
        )
        extra_macros = str(payload.get("extra_macros", ""))

        if path == "/api/diff":
            raw_res = compute_raw_diff(left, right, options)
            rendered_res = compute_rendered_diff(left, right, options)
            diff_tex = generate_fallback_diff_tex(left, right, extra_macros, options)
            self._send_json(
                {
                    "raw": raw_res,
                    "rendered": rendered_res,
                    "fallback_diff_tex": diff_tex,
                }
            )
        elif path == "/api/compile-pdf":
            engine = str(payload.get("engine", "pdflatex"))
            result = compile_diff_pdf(left, right, extra_macros, engine, options)
            self._send_json(result)
        elif path == "/api/tab-open":
            tab_id = str(payload.get("tab_id", "")).strip()
            count = LIFECYCLE.register_tab(tab_id)
            self._send_json({"status": "ok", "active_tabs": count})
        elif path == "/api/tab-close":
            tab_id = str(payload.get("tab_id", "")).strip()
            count = LIFECYCLE.unregister_tab(tab_id)
            self._send_json({"status": "ok", "active_tabs": count})
        elif path == "/api/shutdown":
            body = json.dumps({"status": "shutting_down"}).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True
            LIFECYCLE.trigger_shutdown(delay=0.05)
        else:
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")


def _pick_port(host: str, preferred: int) -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Run local LaTeX CompaReTool server.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Preferred port (default: 8765)")
    parser.add_argument("--no-open", action="store_true", help="Do not auto-open browser")
    parser.add_argument(
        "--no-auto-shutdown",
        action="store_true",
        help="Keep server running after all browser tabs are closed",
    )
    parser.add_argument(
        "--port-file",
        default="",
        help="Optional file path to write the bound port number once listening",
    )
    args = parser.parse_args()

    port = _pick_port(args.host, args.port)
    httpd = ReusableThreadingHTTPServer((args.host, port), CompareToolHandler)
    LIFECYCLE.attach(httpd, auto_shutdown=not args.no_auto_shutdown)
    actual_port = httpd.server_address[1]
    url = f"http://{args.host}:{actual_port}"

    port_file_path = Path(args.port_file) if args.port_file else None
    if port_file_path is not None:
        try:
            port_file_path.write_text(str(actual_port), encoding="utf-8")
        except Exception:
            pass

    caps = detect_tex_capabilities()
    tex_status = (
        f"Local TeX ready ({caps['preferred_compiler']}"
        f"{' + latexdiff' if caps['has_latexdiff'] else ''})"
        if caps["pdf_compile_ready"]
        else "Browser MathJax preview ready (no local pdflatex/xelatex detected)"
    )
    print(f"LaTeX CompaReTool running at {url}", flush=True)
    print(f"Status: {tex_status}", flush=True)
    print("Press Ctrl+C to stop.", flush=True)

    if not args.no_open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down LaTeX CompaReTool...", flush=True)
    finally:
        httpd.server_close()
        if port_file_path is not None:
            try:
                if port_file_path.exists() and port_file_path.read_text(encoding="utf-8").strip() == str(actual_port):
                    port_file_path.unlink()
            except Exception:
                pass


if __name__ == "__main__":
    main()
