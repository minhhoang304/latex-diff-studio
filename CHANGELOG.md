# Changelog

All notable changes to **LaTeX CompaReTool** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-12-18

Initial stable release of LaTeX CompaReTool (`v1.0.0`).

### Added
- **Zero-dependency local web app** (`server.py`, `latex_diff_engine.py`, `static/`) for comparing two LaTeX passages or uploaded `.tex` files.
- **Raw LaTeX Diff mode**: LaTeX-token-aware diff with synchronized Side-by-Side and Unified Inline views.
- **Rendered LaTeX Diff mode**: Instant MathJax v3 browser preview protecting math delimiters, optional token-level math source diff strips, and automatic preamble macro extraction (`\newcommand`, `\DeclareMathOperator`).
- **Filtering & navigation**: Toggle ignoring whitespace, `%` comments, or formatting-only commands, and step across changes via buttons or keyboard shortcuts (`Left`/`Right` arrows outside editable fields, `Esc`, `Alt+Up`/`Alt+Down`).
- **Exports**: Download `diff.tex`, export standalone HTML reports, print/save PDF, and optionally compile native `latexdiff` PDFs when a local TeX distribution is installed.
- **macOS app packaging & server lifecycle**: Self-contained `LaTeXCompare.app` builder (`build_mac_app.sh`), `start.command` / `stop_server.command` scripts, in-app **Quit Server** button, and tab-close auto-shutdown.
- **Examples & tests**: Bundled LaTeX comparison examples (`examples/`) and unit test suite (`tests/test_diff_engine.py`, 12 tests).

### Fixed
- Port reuse and dynamic port handoff on immediate app restart (`c531ba4`).
