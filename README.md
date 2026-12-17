# LaTeX CompaReTool

A zero-dependency local web application for comparing two LaTeX passages or `.tex` files in both **Raw LaTeX** and **Rendered LaTeX** modes.

## Quick Start (macOS)

Option 1 — Double-click `start.command` in Finder (starts the local server and opens your browser automatically).

Option 2 — Run from Terminal:
```bash
cd /Users/minhhoang/Downloads/03_UNISI_PhD/07_ComparationTool
python3 server.py
```

By default the app opens at `http://127.0.0.1:8765` (automatically selecting a free nearby port if 8765 is busy).

## Features

- **Dual Inputs:** Paste LaTeX paragraphs/equations directly or drag-and-drop / upload `.tex` files into **Version A (Original)** and **Version B (Revised)**.
- **Mode 1 — Raw LaTeX Diff:**
  - LaTeX-token-aware diff (preserving commands, braces, words, and comments).
  - Switch between **Side-by-Side** (synchronized scrolling) and **Unified Inline** views.
- **Mode 2 — Rendered LaTeX Diff (Hybrid):**
  - **Instant Browser Preview (MathJax v3):** Renders headings, prose formatting (`\textbf`, `\emph`, `\underline`), citations/references (`\cite`, `\ref`, `\eqref`), lists, basic `tabular` tables, and inline/display equations while protecting math delimiters so modified equations never break rendering.
  - Shows an optional token-level **Math source diff** strip under modified display equations.
  - Auto-extracts `\newcommand` and `\DeclareMathOperator` definitions from your preamble (plus an optional custom macros drawer).
- **Filters & Navigation:** Ignore whitespace, ignore `%` comments, ignore formatting-only commands, and jump across changes (`← Prev` / `Next →`, Left/Right arrow keys when focus is outside editable text boxes, `Esc` to exit an editor, or `Alt+Up` / `Alt+Down` anywhere).
- **Exports:**
  - **Compile PDF (`latexdiff` + `pdflatex`/`xelatex`)** when a local TeX distribution is installed.
  - **Download `diff.tex`** (always available, even without local TeX).
  - **Export HTML** (self-contained shareable report) and **Print / Save as PDF** via clean print styling.

## Optional: Enable Local `latexdiff` PDF Compilation

`server.py` automatically checks `PATH` as well as `/Library/TeX/texbin` and TinyTeX directories. If you want native `latexdiff` PDF compilation on macOS, install BasicTeX:

```bash
brew install --cask basictex
eval "$(/usr/libexec/path_helper)"
sudo tlmgr update --self
sudo tlmgr install latexdiff ulem xcolor booktabs amsmath
```

Then restart `python3 server.py`.

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```
