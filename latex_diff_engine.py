"""LaTeX-aware comparison engine supporting Raw and Rendered diff modes.

Uses only the Python 3.9+ standard library so the tool runs locally on macOS
with zero external package installation.
"""

from __future__ import annotations

from dataclasses import dataclass
import difflib
import html
import re
from typing import Dict, List, Optional, Sequence, Tuple


@dataclass
class DiffOptions:
    """User-configurable comparison filters."""

    ignore_whitespace: bool = False
    ignore_comments: bool = False
    ignore_formatting: bool = False


@dataclass
class InlineToken:
    """Atomic unit inside rendered prose, headings, list items, or table cells."""

    kind: str  # "word", "space", "punct", "math", "cite", "ref", "label", "br"
    raw: str
    rendered: str
    norm_key: str
    styles: Tuple[str, ...] = ()


@dataclass
class Block:
    """Top-level structural unit extracted from a LaTeX body."""

    kind: str  # "heading", "paragraph", "display_math", "list", "table", "callout"
    raw: str
    content: str
    meta: Dict[str, str]


_FORMAT_CMDS = {
    "textbf": "bold",
    "bf": "bold",
    "textit": "italic",
    "emph": "italic",
    "it": "italic",
    "underline": "underline",
    "texttt": "code",
    "textsc": "smallcaps",
    "textsuperscript": "sup",
    "textsubscript": "sub",
    "textrm": "roman",
    "textsf": "sans",
    "text": "plain",
    "mbox": "plain",
}

_DISPLAY_MATH_ENVS = (
    "equation",
    "equation*",
    "align",
    "align*",
    "gather",
    "gather*",
    "multline",
    "multline*",
    "eqnarray",
    "eqnarray*",
    "flalign",
    "flalign*",
    "alignat",
    "alignat*",
)

_CALLOUT_ENVS = {
    "abstract": "Abstract",
    "quote": "Quote",
    "quotation": "Quote",
    "theorem": "Theorem",
    "lemma": "Lemma",
    "proposition": "Proposition",
    "corollary": "Corollary",
    "definition": "Definition",
    "remark": "Remark",
    "proof": "Proof",
}

_HEADING_LEVELS = {
    "chapter": 1,
    "section": 2,
    "subsection": 3,
    "subsubsection": 4,
    "paragraph": 5,
}

_RAW_TOKEN_RE = re.compile(
    r"(?P<comment>(?<!\\)%[^\n]*)"
    r"|(?P<cmd>\\[a-zA-Z@]+\*?)"
    r"|(?P<esc>\\.)"
    r"|(?P<nl>\r?\n)"
    r"|(?P<ws>[ \t]+)"
    r"|(?P<word>[A-Za-z0-9]+)"
    r"|(?P<punct>.)",
    re.DOTALL,
)

_MACRO_DECL_RE = re.compile(
    r"\\(?:re)?newcommand\*?|\\providecommand\*?|\\DeclareMathOperator\*?"
)


def strip_comments(text: str) -> str:
    """Remove unescaped LaTeX % comments while preserving line structure."""
    out_lines: List[str] = []
    for line in text.splitlines():
        i = 0
        cut = len(line)
        while i < len(line):
            ch = line[i]
            if ch == "\\":
                i += 2
                continue
            if ch == "%":
                cut = i
                break
            i += 1
        out_lines.append(line[:cut])
    return "\n".join(out_lines)


def _find_macro_spans(text: str) -> List[Tuple[int, int, str]]:
    """Return list of (start, end, macro_text) spans for LaTeX macro declarations."""
    spans: List[Tuple[int, int, str]] = []
    pos = 0
    while pos < len(text):
        m = _MACRO_DECL_RE.search(text, pos)
        if not m:
            break
        start = m.start()
        cmd = m.group(0)
        idx = m.end()
        if "DeclareMathOperator" in cmd:
            a1, idx = _read_braced_or_token(text, idx)
            a2, idx = _read_braced_or_token(text, idx)
            if a1 is not None and a2 is not None:
                spans.append((start, idx, text[start:idx].strip()))
                pos = idx
                continue
        else:
            name, idx = _read_braced_or_token(text, idx)
            if name is None:
                pos = m.end()
                continue
            for _ in range(2):
                idx = _skip_ws(text, idx)
                if idx < len(text) and text[idx] == "[":
                    _, idx = _read_bracketed(text, idx)
            body, idx = _read_braced_or_token(text, idx)
            if body is not None:
                spans.append((start, idx, text[start:idx].strip()))
                pos = idx
                continue
        pos = m.end()
    return spans


def strip_macro_declarations(text: str) -> str:
    """Remove macro declaration statements from visible rendered body text."""
    spans = _find_macro_spans(text)
    if not spans:
        return text
    out: List[str] = []
    last = 0
    for s, e, _ in spans:
        out.append(text[last:s])
        last = e
    out.append(text[last:])
    return "".join(out)


def extract_body_and_macros(latex: str) -> Tuple[str, str, str]:
    """Return (preamble, body, extracted_macros) from a LaTeX snippet or file."""
    text = latex.replace("\r\n", "\n").replace("\r", "\n")
    begin_m = re.search(r"\\begin\{document\}", text)
    end_m = re.search(r"\\end\{document\}", text)
    if begin_m:
        preamble = text[: begin_m.start()]
        body_end = end_m.start() if end_m and end_m.start() > begin_m.end() else len(text)
        body = text[begin_m.end() : body_end]
    else:
        preamble = ""
        body = text

    macros = extract_macros(preamble + "\n" + body)
    return preamble, body.strip(), macros


def extract_macros(text: str) -> str:
    """Extract common math macro declarations for MathJax preloading."""
    cleaned = strip_comments(text)
    seen = set()
    unique: List[str] = []
    for _, _, item in _find_macro_spans(cleaned):
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return "\n".join(unique)


def _skip_ws(text: str, idx: int) -> int:
    while idx < len(text) and text[idx] in " \t\n\r":
        idx += 1
    return idx


def _read_braced(text: str, idx: int) -> Tuple[Optional[str], int]:
    """Read a balanced {...} group starting at or after optional whitespace."""
    idx = _skip_ws(text, idx)
    if idx >= len(text) or text[idx] != "{":
        return None, idx
    depth = 0
    start = idx + 1
    i = idx
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i], i + 1
        i += 1
    return text[start:], len(text)


def _read_bracketed(text: str, idx: int) -> Tuple[Optional[str], int]:
    """Read a balanced [...] optional argument."""
    idx = _skip_ws(text, idx)
    if idx >= len(text) or text[idx] != "[":
        return None, idx
    depth = 0
    start = idx + 1
    i = idx
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            i += 2
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return text[start:i], i + 1
        i += 1
    return text[start:], len(text)


def _read_braced_or_token(text: str, idx: int) -> Tuple[Optional[str], int]:
    idx = _skip_ws(text, idx)
    if idx >= len(text):
        return None, idx
    if text[idx] == "{":
        return _read_braced(text, idx)
    m = re.match(r"\\[a-zA-Z@]+|\\.", text[idx:])
    if m:
        return m.group(0), idx + m.end()
    return text[idx], idx + 1


def _strip_formatting_commands_raw(text: str) -> str:
    """Unwrap common inline formatting macros like \\textbf{foo} -> foo."""
    out: List[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "\\":
            m = re.match(r"\\([a-zA-Z]+)", text[i:])
            if m and m.group(1) in _FORMAT_CMDS:
                arg, next_i = _read_braced(text, i + m.end())
                if arg is not None:
                    out.append(_strip_formatting_commands_raw(arg))
                    i = next_i
                    continue
        out.append(text[i])
        i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# Mode 1: Raw LaTeX Diff
# ---------------------------------------------------------------------------

def tokenize_raw(text: str) -> List[str]:
    """Tokenize raw LaTeX into commands, words, comments, punctuation, spaces."""
    return [m.group(0) for m in _RAW_TOKEN_RE.finditer(text)]


def _norm_raw_token(tok: str, options: DiffOptions) -> str:
    if options.ignore_whitespace and tok.strip() == "":
        return " "
    return tok


def _preprocess_raw(text: str, options: DiffOptions) -> str:
    s = text.replace("\r\n", "\n").replace("\r", "\n")
    if options.ignore_comments:
        s = strip_comments(s)
    if options.ignore_formatting:
        s = _strip_formatting_commands_raw(s)
    return s


def _norm_line_for_match(line: str, options: DiffOptions) -> str:
    s = line
    if options.ignore_comments:
        s = strip_comments(s)
    if options.ignore_formatting:
        s = _strip_formatting_commands_raw(s)
    if options.ignore_whitespace:
        s = re.sub(r"\s+", " ", s.strip())
    return s


def _intraline_diff_html(
    left_line: str, right_line: str, options: DiffOptions
) -> Tuple[str, str]:
    """Highlight token-level differences between two paired raw LaTeX lines."""
    l_toks = tokenize_raw(left_line)
    r_toks = tokenize_raw(right_line)
    l_keys = [_norm_raw_token(t, options) for t in l_toks]
    r_keys = [_norm_raw_token(t, options) for t in r_toks]
    sm = difflib.SequenceMatcher(None, l_keys, r_keys, autojunk=False)
    l_parts: List[str] = []
    r_parts: List[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        l_chunk = html.escape("".join(l_toks[i1:i2]))
        r_chunk = html.escape("".join(r_toks[j1:j2]))
        if tag == "equal":
            l_parts.append(l_chunk)
            r_parts.append(r_chunk)
        elif tag == "delete":
            l_parts.append(f'<del class="raw-del-tok">{l_chunk}</del>')
        elif tag == "insert":
            r_parts.append(f'<ins class="raw-ins-tok">{r_chunk}</ins>')
        elif tag == "replace":
            if l_chunk:
                l_parts.append(f'<del class="raw-del-tok">{l_chunk}</del>')
            if r_chunk:
                r_parts.append(f'<ins class="raw-ins-tok">{r_chunk}</ins>')
    return "".join(l_parts), "".join(r_parts)


def compute_raw_diff(left: str, right: str, options: DiffOptions) -> Dict[str, object]:
    """Compute both Side-by-Side and Unified Inline diffs for Raw LaTeX mode."""
    left_norm_src = _preprocess_raw(left, options)
    right_norm_src = _preprocess_raw(right, options)

    left_lines = left.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    right_lines = right.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    if left == "" and right == "":
        return {
            "side_by_side": [],
            "unified_html": "",
            "stats": {
                "added_tokens": 0,
                "deleted_tokens": 0,
                "changed_lines": 0,
                "hunk_count": 0,
            },
        }

    l_keys = [_norm_line_for_match(ln, options) for ln in left_lines]
    r_keys = [_norm_line_for_match(ln, options) for ln in right_lines]

    sm = difflib.SequenceMatcher(None, l_keys, r_keys, autojunk=False)
    sbs_rows: List[Dict[str, object]] = []
    hunk_id = 0
    changed_lines = 0

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                l_idx = i1 + k
                r_idx = j1 + k
                sbs_rows.append(
                    {
                        "type": "equal",
                        "left_num": l_idx + 1,
                        "right_num": r_idx + 1,
                        "left_html": html.escape(left_lines[l_idx]),
                        "right_html": html.escape(right_lines[r_idx]),
                        "hunk_id": None,
                    }
                )
        elif tag == "delete":
            hunk_id += 1
            for l_idx in range(i1, i2):
                changed_lines += 1
                sbs_rows.append(
                    {
                        "type": "delete",
                        "left_num": l_idx + 1,
                        "right_num": None,
                        "left_html": f'<del class="raw-del-tok">{html.escape(left_lines[l_idx])}</del>',
                        "right_html": "",
                        "hunk_id": hunk_id,
                    }
                )
        elif tag == "insert":
            hunk_id += 1
            for r_idx in range(j1, j2):
                changed_lines += 1
                sbs_rows.append(
                    {
                        "type": "insert",
                        "left_num": None,
                        "right_num": r_idx + 1,
                        "left_html": "",
                        "right_html": f'<ins class="raw-ins-tok">{html.escape(right_lines[r_idx])}</ins>',
                        "hunk_id": hunk_id,
                    }
                )
        elif tag == "replace":
            hunk_id += 1
            l_span = i2 - i1
            r_span = j2 - j1
            paired = min(l_span, r_span)
            for k in range(paired):
                l_idx = i1 + k
                r_idx = j1 + k
                changed_lines += 1
                lh, rh = _intraline_diff_html(
                    left_lines[l_idx], right_lines[r_idx], options
                )
                sbs_rows.append(
                    {
                        "type": "replace",
                        "left_num": l_idx + 1,
                        "right_num": r_idx + 1,
                        "left_html": lh,
                        "right_html": rh,
                        "hunk_id": hunk_id,
                    }
                )
            for k in range(paired, l_span):
                l_idx = i1 + k
                changed_lines += 1
                sbs_rows.append(
                    {
                        "type": "delete",
                        "left_num": l_idx + 1,
                        "right_num": None,
                        "left_html": f'<del class="raw-del-tok">{html.escape(left_lines[l_idx])}</del>',
                        "right_html": "",
                        "hunk_id": hunk_id,
                    }
                )
            for k in range(paired, r_span):
                r_idx = j1 + k
                changed_lines += 1
                sbs_rows.append(
                    {
                        "type": "insert",
                        "left_num": None,
                        "right_num": r_idx + 1,
                        "left_html": "",
                        "right_html": f'<ins class="raw-ins-tok">{html.escape(right_lines[r_idx])}</ins>',
                        "hunk_id": hunk_id,
                    }
                )

    # Unified token-level raw diff
    l_toks = tokenize_raw(left_norm_src)
    r_toks = tokenize_raw(right_norm_src)
    l_tkeys = [_norm_raw_token(t, options) for t in l_toks]
    r_tkeys = [_norm_raw_token(t, options) for t in r_toks]
    tsm = difflib.SequenceMatcher(None, l_tkeys, r_tkeys, autojunk=False)

    unified_parts: List[str] = []
    added_tokens = 0
    deleted_tokens = 0
    uni_hunk = 0

    for tag, i1, i2, j1, j2 in tsm.get_opcodes():
        l_text = "".join(l_toks[i1:i2])
        r_text = "".join(r_toks[j1:j2])
        if tag == "equal":
            unified_parts.append(html.escape(r_text))
        elif tag == "delete":
            uni_hunk += 1
            deleted_tokens += sum(1 for t in l_toks[i1:i2] if t.strip())
            unified_parts.append(
                f'<del class="raw-del-tok diff-hunk" data-hunk="{uni_hunk}">'
                f"{html.escape(l_text)}</del>"
            )
        elif tag == "insert":
            uni_hunk += 1
            added_tokens += sum(1 for t in r_toks[j1:j2] if t.strip())
            unified_parts.append(
                f'<ins class="raw-ins-tok diff-hunk" data-hunk="{uni_hunk}">'
                f"{html.escape(r_text)}</ins>"
            )
        elif tag == "replace":
            uni_hunk += 1
            deleted_tokens += sum(1 for t in l_toks[i1:i2] if t.strip())
            added_tokens += sum(1 for t in r_toks[j1:j2] if t.strip())
            unified_parts.append(
                f'<span class="diff-hunk" data-hunk="{uni_hunk}">'
                f'<del class="raw-del-tok">{html.escape(l_text)}</del>'
                f'<ins class="raw-ins-tok">{html.escape(r_text)}</ins>'
                f"</span>"
            )

    return {
        "side_by_side": sbs_rows,
        "unified_html": "".join(unified_parts),
        "stats": {
            "added_tokens": added_tokens,
            "deleted_tokens": deleted_tokens,
            "changed_lines": changed_lines,
            "hunk_count": max(hunk_id, uni_hunk),
        },
    }


# ---------------------------------------------------------------------------
# Mode 2: Rendered LaTeX Parser & Structure-Preserving Diff
# ---------------------------------------------------------------------------

def _normalize_math(expr: str) -> str:
    """Normalize whitespace inside a LaTeX math expression for comparison."""
    return re.sub(r"\s+", " ", expr.strip())


def _find_matching_env(text: str, env_name: str, start_after_begin: int) -> int:
    """Return index of \\end{env_name} handling nested environments of same name."""
    begin_pat = f"\\begin{{{env_name}}}"
    end_pat = f"\\end{{{env_name}}}"
    depth = 1
    i = start_after_begin
    while i < len(text):
        next_b = text.find(begin_pat, i)
        next_e = text.find(end_pat, i)
        if next_e == -1:
            return len(text)
        if next_b != -1 and next_b < next_e:
            depth += 1
            i = next_b + len(begin_pat)
        else:
            depth -= 1
            if depth == 0:
                return next_e
            i = next_e + len(end_pat)
    return len(text)


def parse_blocks(body: str) -> List[Block]:
    """Parse LaTeX body text into typed blocks for safe rendered comparison."""
    cleaned = strip_macro_declarations(strip_comments(body))
    blocks: List[Block] = []
    para_buf: List[str] = []

    def flush_para() -> None:
        raw_p = "".join(para_buf).strip()
        para_buf.clear()
        if not raw_p:
            return
        for chunk in re.split(r"\n\s*\n+", raw_p):
            chunk = chunk.strip()
            if chunk:
                blocks.append(Block(kind="paragraph", raw=chunk, content=chunk, meta={}))

    i = 0
    n = len(cleaned)
    while i < n:
        # 1. Display math $$ ... $$
        if cleaned.startswith("$$", i) and (i == 0 or cleaned[i - 1] != "\\"):
            end = cleaned.find("$$", i + 2)
            if end != -1:
                flush_para()
                expr = cleaned[i + 2 : end].strip()
                blocks.append(
                    Block(
                        kind="display_math",
                        raw=cleaned[i : end + 2],
                        content=expr,
                        meta={"env": "$$"},
                    )
                )
                i = end + 2
                continue

        # 2. Display math \[ ... \]
        if cleaned.startswith("\\[", i):
            end = cleaned.find("\\]", i + 2)
            if end != -1:
                flush_para()
                expr = cleaned[i + 2 : end].strip()
                blocks.append(
                    Block(
                        kind="display_math",
                        raw=cleaned[i : end + 2],
                        content=expr,
                        meta={"env": "\\["},
                    )
                )
                i = end + 2
                continue

        # 3. Headings (\section, \subsection, etc.)
        hm = re.match(
            r"\\(chapter|section|subsection|subsubsection|paragraph)(\*?)\s*",
            cleaned[i:],
        )
        if hm:
            cmd = hm.group(1)
            idx = i + hm.end()
            if idx < n and cleaned[idx] == "[":
                _, idx = _read_bracketed(cleaned, idx)
            title, next_i = _read_braced(cleaned, idx)
            if title is not None:
                flush_para()
                blocks.append(
                    Block(
                        kind="heading",
                        raw=cleaned[i:next_i],
                        content=title.strip(),
                        meta={"level": str(_HEADING_LEVELS[cmd]), "cmd": cmd},
                    )
                )
                i = next_i
                continue

        # 4. Environments \begin{...}
        em = re.match(r"\\begin\{([A-Za-z0-9*]+)\}", cleaned[i:])
        if em:
            env = em.group(1)
            body_start = i + em.end()
            end_pos = _find_matching_env(cleaned, env, body_start)
            end_tag = f"\\end{{{env}}}"
            after_end = end_pos + len(end_tag) if cleaned.startswith(end_tag, end_pos) else end_pos
            inner = cleaned[body_start:end_pos].strip()
            raw_env = cleaned[i:after_end]

            if env in _DISPLAY_MATH_ENVS:
                flush_para()
                blocks.append(
                    Block(
                        kind="display_math",
                        raw=raw_env,
                        content=raw_env,
                        meta={"env": env},
                    )
                )
                i = after_end
                continue

            if env in ("itemize", "enumerate"):
                flush_para()
                blocks.append(
                    Block(
                        kind="list",
                        raw=raw_env,
                        content=inner,
                        meta={"list_type": "ul" if env == "itemize" else "ol"},
                    )
                )
                i = after_end
                continue

            if env == "tabular":
                flush_para()
                colspec, body_off = _read_braced(inner, 0)
                t_body = inner[body_off:].strip() if colspec is not None else inner
                blocks.append(
                    Block(
                        kind="table",
                        raw=raw_env,
                        content=t_body,
                        meta={"colspec": colspec or "", "caption": ""},
                    )
                )
                i = after_end
                continue

            if env in ("table", "table*"):
                flush_para()
                caption = _extract_command_arg(inner, "caption") or ""
                tab_m = re.search(r"\\begin\{tabular\}", inner)
                if tab_m:
                    tb_start = tab_m.end()
                    tb_end = _find_matching_env(inner, "tabular", tb_start)
                    tab_inner = inner[tb_start:tb_end].strip()
                    colspec, body_off = _read_braced(tab_inner, 0)
                    t_body = (
                        tab_inner[body_off:].strip()
                        if colspec is not None
                        else tab_inner
                    )
                    blocks.append(
                        Block(
                            kind="table",
                            raw=raw_env,
                            content=t_body,
                            meta={"colspec": colspec or "", "caption": caption},
                        )
                    )
                else:
                    blocks.append(
                        Block(
                            kind="callout",
                            raw=raw_env,
                            content=inner,
                            meta={"label": f"Table ({caption})" if caption else "Table"},
                        )
                    )
                i = after_end
                continue

            if env in _CALLOUT_ENVS:
                flush_para()
                blocks.append(
                    Block(
                        kind="callout",
                        raw=raw_env,
                        content=inner,
                        meta={"label": _CALLOUT_ENVS[env], "env": env},
                    )
                )
                i = after_end
                continue

        # 5. Ignore stray layout-only commands on their own lines
        lm = re.match(
            r"\\(?:maketitle|noindent|clearpage|newpage|centering|medskip|bigskip|smallskip|vspace\*?\{[^}]*\}|hspace\*?\{[^}]*\})\s*",
            cleaned[i:],
        )
        if lm:
            i += lm.end()
            continue

        para_buf.append(cleaned[i])
        i += 1

    flush_para()
    return blocks


def _extract_command_arg(text: str, cmd: str) -> Optional[str]:
    m = re.search(rf"\\{re.escape(cmd)}\*?", text)
    if not m:
        return None
    idx = m.end()
    if idx < len(text) and text[idx] == "[":
        _, idx = _read_bracketed(text, idx)
    arg, _ = _read_braced(text, idx)
    return arg.strip() if arg is not None else None


def _apply_styles(rendered_html: str, styles: Tuple[str, ...]) -> str:
    out = rendered_html
    for st in styles:
        if st == "bold":
            out = f"<strong>{out}</strong>"
        elif st == "italic":
            out = f"<em>{out}</em>"
        elif st == "underline":
            out = f"<u>{out}</u>"
        elif st == "code":
            out = f"<code>{out}</code>"
        elif st == "smallcaps":
            out = f'<span class="latex-sc">{out}</span>'
        elif st == "sup":
            out = f"<sup>{out}</sup>"
        elif st == "sub":
            out = f"<sub>{out}</sub>"
    return out


def tokenize_inline(
    text: str,
    options: DiffOptions,
    styles: Tuple[str, ...] = (),
) -> List[InlineToken]:
    """Tokenize inline LaTeX into math-safe, style-aware units."""
    tokens: List[InlineToken] = []
    i = 0
    n = len(text)

    def push_word_or_punct(chunk: str) -> None:
        for m in re.finditer(r"[A-Za-z0-9'-]+|\s+|[^\sA-Za-z0-9'-]+", chunk):
            s = m.group(0)
            if s.isspace():
                key = " " if options.ignore_whitespace else s
                tokens.append(
                    InlineToken(kind="space", raw=s, rendered=" ", norm_key=key, styles=())
                )
            elif re.match(r"^[A-Za-z0-9'-]+$", s):
                st = () if options.ignore_formatting else styles
                tokens.append(
                    InlineToken(
                        kind="word",
                        raw=s,
                        rendered=_apply_styles(html.escape(s), styles),
                        norm_key=f"W:{s}:{st}",
                        styles=styles,
                    )
                )
            else:
                st = () if options.ignore_formatting else styles
                tokens.append(
                    InlineToken(
                        kind="punct",
                        raw=s,
                        rendered=_apply_styles(html.escape(s), styles),
                        norm_key=f"P:{s}:{st}",
                        styles=styles,
                    )
                )

    while i < n:
        ch = text[i]

        # Inline math $...$
        if ch == "$" and (i == 0 or text[i - 1] != "\\") and not text.startswith("$$", i):
            j = i + 1
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if text[j] == "$":
                    break
                j += 1
            if j < n and text[j] == "$":
                math_body = text[i + 1 : j]
                norm = _normalize_math(math_body)
                tokens.append(
                    InlineToken(
                        kind="math",
                        raw=text[i : j + 1],
                        rendered=f"\\({html.escape(math_body)}\\)",
                        norm_key=f"M:{norm}",
                        styles=(),
                    )
                )
                i = j + 1
                continue

        # Inline math \(...\)
        if text.startswith("\\(", i):
            end = text.find("\\)", i + 2)
            if end != -1:
                math_body = text[i + 2 : end]
                norm = _normalize_math(math_body)
                tokens.append(
                    InlineToken(
                        kind="math",
                        raw=text[i : end + 2],
                        rendered=f"\\({html.escape(math_body)}\\)",
                        norm_key=f"M:{norm}",
                        styles=(),
                    )
                )
                i = end + 2
                continue

        # Line break \\
        if text.startswith("\\\\", i):
            tokens.append(
                InlineToken(kind="br", raw="\\\\", rendered="<br>", norm_key="BR")
            )
            i += 2
            continue

        # Escaped special characters
        if ch == "\\" and i + 1 < n and text[i + 1] in "%&$#_{}":
            sym = text[i + 1]
            push_word_or_punct(sym)
            i += 2
            continue

        # Non-breaking space ~
        if ch == "~":
            key = " " if options.ignore_whitespace else "~"
            tokens.append(
                InlineToken(kind="space", raw="~", rendered="&nbsp;", norm_key=key)
            )
            i += 1
            continue

        # Typographic quotes & dashes
        if text.startswith("``", i):
            push_word_or_punct("“")
            i += 2
            continue
        if text.startswith("''", i):
            push_word_or_punct("”")
            i += 2
            continue
        if text.startswith("---", i):
            push_word_or_punct("—")
            i += 3
            continue
        if text.startswith("--", i):
            push_word_or_punct("–")
            i += 2
            continue

        # LaTeX commands
        if ch == "\\":
            cm = re.match(r"\\([a-zA-Z]+)\*?", text[i:])
            if cm:
                cmd = cm.group(1)
                after = i + cm.end()

                # Formatting commands
                if cmd in _FORMAT_CMDS:
                    arg, next_i = _read_braced(text, after)
                    if arg is not None:
                        st_name = _FORMAT_CMDS[cmd]
                        new_styles = (
                            styles
                            if st_name in ("plain", "roman", "sans")
                            else styles + (st_name,)
                        )
                        tokens.extend(tokenize_inline(arg, options, new_styles))
                        i = next_i
                        continue

                # \textcolor{color}{text}
                if cmd == "textcolor":
                    color, idx1 = _read_braced(text, after)
                    arg, idx2 = _read_braced(text, idx1)
                    if color is not None and arg is not None:
                        tokens.extend(tokenize_inline(arg, options, styles))
                        i = idx2
                        continue

                # Citations
                if cmd in ("cite", "citep", "citet", "autocite", "parencite", "textcite"):
                    idx = after
                    while idx < n and text[idx] == "[":
                        _, idx = _read_bracketed(text, idx)
                    arg, next_i = _read_braced(text, idx)
                    if arg is not None:
                        cite_label = f"[{arg.strip()}]"
                        tokens.append(
                            InlineToken(
                                kind="cite",
                                raw=text[i:next_i],
                                rendered=f'<span class="latex-cite">{html.escape(cite_label)}</span>',
                                norm_key=f"CITE:{arg.strip()}",
                            )
                        )
                        i = next_i
                        continue

                # References
                if cmd in ("ref", "eqref", "autoref", "cref", "Cref", "pageref"):
                    arg, next_i = _read_braced(text, after)
                    if arg is not None:
                        prefix = "Eq. " if cmd == "eqref" else "Ref. "
                        ref_label = f"({prefix}{arg.strip()})"
                        tokens.append(
                            InlineToken(
                                kind="ref",
                                raw=text[i:next_i],
                                rendered=f'<span class="latex-ref">{html.escape(ref_label)}</span>',
                                norm_key=f"REF:{cmd}:{arg.strip()}",
                            )
                        )
                        i = next_i
                        continue

                # Labels (hidden in rendered view)
                if cmd == "label":
                    arg, next_i = _read_braced(text, after)
                    if arg is not None:
                        i = next_i
                        continue

                # Footnotes
                if cmd == "footnote":
                    arg, next_i = _read_braced(text, after)
                    if arg is not None:
                        fn_toks = tokenize_inline(arg, options, styles)
                        fn_html = "".join(t.rendered for t in fn_toks)
                        tokens.append(
                            InlineToken(
                                kind="word",
                                raw=text[i:next_i],
                                rendered=f'<span class="latex-footnote" title="Footnote">({fn_html})</span>',
                                norm_key=f"FN:{arg.strip()}",
                            )
                        )
                        i = next_i
                        continue

                # URL / href
                if cmd == "url":
                    arg, next_i = _read_braced(text, after)
                    if arg is not None:
                        esc = html.escape(arg.strip())
                        tokens.append(
                            InlineToken(
                                kind="word",
                                raw=text[i:next_i],
                                rendered=f'<code class="latex-url">{esc}</code>',
                                norm_key=f"URL:{arg.strip()}",
                            )
                        )
                        i = next_i
                        continue
                if cmd == "href":
                    url_arg, idx1 = _read_braced(text, after)
                    lbl_arg, idx2 = _read_braced(text, idx1)
                    if url_arg is not None and lbl_arg is not None:
                        tokens.extend(tokenize_inline(lbl_arg, options, styles))
                        i = idx2
                        continue

                # Common text symbols
                sym_map = {
                    "LaTeX": "LaTeX",
                    "TeX": "TeX",
                    "ldots": "…",
                    "dots": "…",
                    "textemdash": "—",
                    "textendash": "–",
                    "copyright": "©",
                    "S": "§",
                    "P": "¶",
                }
                if cmd in sym_map:
                    push_word_or_punct(sym_map[cmd])
                    i = after
                    continue

                # Unknown command with single braced arg -> render inner text
                arg, next_i = _read_braced(text, after)
                if arg is not None:
                    tokens.extend(tokenize_inline(arg, options, styles))
                    i = next_i
                    continue

                # Unknown bare command
                tokens.append(
                    InlineToken(
                        kind="word",
                        raw=cm.group(0),
                        rendered=f'<code class="latex-cmd">{html.escape(cm.group(0))}</code>',
                        norm_key=f"CMD:{cm.group(0)}",
                    )
                )
                i = after
                continue

        # Bare braces used for grouping
        if ch in "{}":
            i += 1
            continue

        # Accumulate plain text until next special char
        j = i + 1
        while j < n and text[j] not in "$\\~{}`'-":
            j += 1
        push_word_or_punct(text[i:j])
        i = j

    return tokens


def _render_token_list_plain(tokens: Sequence[InlineToken]) -> str:
    return "".join(t.rendered for t in tokens)


def _render_inline_diff_pair(
    left_text: str,
    right_text: str,
    options: DiffOptions,
    hunk_counter: List[int],
    stats: Dict[str, int],
) -> Tuple[str, str, str]:
    """Diff inline LaTeX safely.

    Returns (left_sbs_html, right_sbs_html, unified_html).
    Math tokens are NEVER split internally so MathJax rendering never breaks.
    """
    l_toks = tokenize_inline(left_text, options)
    r_toks = tokenize_inline(right_text, options)
    l_keys = [t.norm_key for t in l_toks]
    r_keys = [t.norm_key for t in r_toks]

    sm = difflib.SequenceMatcher(None, l_keys, r_keys, autojunk=False)
    l_out: List[str] = []
    r_out: List[str] = []
    u_out: List[str] = []

    def wrap_tokens(toks: Sequence[InlineToken], kind: str, hunk_id: int) -> str:
        parts: List[str] = []
        for t in toks:
            if t.kind == "math":
                cls = "math-del" if kind == "del" else "math-ins"
                parts.append(
                    f'<span class="math-inline-change {cls} diff-hunk" '
                    f'data-hunk="{hunk_id}" title="LaTeX: {html.escape(t.raw)}">'
                    f"{t.rendered}</span>"
                )
            elif t.kind == "space":
                cls = "rend-del" if kind == "del" else "rend-ins"
                parts.append(f'<span class="{cls}">{t.rendered}</span>')
            else:
                tag = "del" if kind == "del" else "ins"
                cls = "rend-del" if kind == "del" else "rend-ins"
                parts.append(f'<{tag} class="{cls}">{t.rendered}</{tag}>')
        return "".join(parts)

    def count_tokens(toks: Sequence[InlineToken], bucket: str) -> None:
        for t in toks:
            if t.kind == "math":
                stats["math_changes"] += 1
            elif t.kind in ("word", "cite", "ref"):
                stats[bucket] += 1

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        l_seg = l_toks[i1:i2]
        r_seg = r_toks[j1:j2]

        if tag == "equal":
            rendered = _render_token_list_plain(r_seg)
            l_out.append(rendered)
            r_out.append(rendered)
            u_out.append(rendered)
        elif tag == "delete":
            hunk_counter[0] += 1
            hid = hunk_counter[0]
            count_tokens(l_seg, "deleted_words")
            l_html = wrap_tokens(l_seg, "del", hid)
            l_out.append(f'<span class="diff-hunk" data-hunk="{hid}">{l_html}</span>')
            u_out.append(f'<span class="diff-hunk" data-hunk="{hid}">{l_html}</span>')
        elif tag == "insert":
            hunk_counter[0] += 1
            hid = hunk_counter[0]
            count_tokens(r_seg, "added_words")
            r_html = wrap_tokens(r_seg, "ins", hid)
            r_out.append(f'<span class="diff-hunk" data-hunk="{hid}">{r_html}</span>')
            u_out.append(f'<span class="diff-hunk" data-hunk="{hid}">{r_html}</span>')
        elif tag == "replace":
            hunk_counter[0] += 1
            hid = hunk_counter[0]
            count_tokens(l_seg, "deleted_words")
            count_tokens(r_seg, "added_words")
            l_html = wrap_tokens(l_seg, "del", hid)
            r_html = wrap_tokens(r_seg, "ins", hid)
            l_out.append(f'<span class="diff-hunk" data-hunk="{hid}">{l_html}</span>')
            r_out.append(f'<span class="diff-hunk" data-hunk="{hid}">{r_html}</span>')
            u_out.append(
                f'<span class="diff-hunk" data-hunk="{hid}">{l_html} {r_html}</span>'
            )

    return "".join(l_out), "".join(r_out), "".join(u_out)


def _format_display_math_for_mathjax(block: Block) -> str:
    env = block.meta.get("env", "$$")
    if env in ("$$", "\\["):
        return f"\\[{html.escape(block.content)}\\]"
    return html.escape(block.content)


def _math_source_diff_strip(left_raw: str, right_raw: str, options: DiffOptions) -> str:
    lh, rh = _intraline_diff_html(
        re.sub(r"\s+", " ", left_raw.strip()),
        re.sub(r"\s+", " ", right_raw.strip()),
        options,
    )
    return (
        '<div class="math-source-strip">'
        '<div class="math-source-row"><span class="math-source-tag del">A</span>'
        f"<code>{lh}</code></div>"
        '<div class="math-source-row"><span class="math-source-tag ins">B</span>'
        f"<code>{rh}</code></div>"
        "</div>"
    )


def _parse_list_items(content: str) -> List[str]:
    parts = re.split(r"\\item(?:\[[^\]]*\])?\s*", content)
    return [p.strip() for p in parts if p.strip()]


def _parse_table_rows(content: str) -> List[List[str]]:
    cleaned = re.sub(
        r"\\(?:hline|toprule|midrule|bottomrule|cline\{[^}]*\}|cmidrule(?:\([^)]*\))?\{[^}]*\})",
        "",
        content,
    )
    raw_rows = [r.strip() for r in re.split(r"\\\\(?:\[[^\]]*\])?", cleaned) if r.strip()]
    rows: List[List[str]] = []
    for rr in raw_rows:
        cells = [c.strip() for c in re.split(r"(?<!\\)&", rr)]
        rows.append(cells)
    return rows


def _render_table_diff(
    left_block: Optional[Block],
    right_block: Optional[Block],
    options: DiffOptions,
    hunk_counter: List[int],
    stats: Dict[str, int],
) -> Tuple[str, str, str]:
    l_rows = _parse_table_rows(left_block.content) if left_block else []
    r_rows = _parse_table_rows(right_block.content) if right_block else []
    max_r = max(len(l_rows), len(r_rows))
    max_c = max([len(r) for r in l_rows] + [len(r) for r in r_rows] + [0])

    l_cap = left_block.meta.get("caption", "") if left_block else ""
    r_cap = right_block.meta.get("caption", "") if right_block else ""
    cap_l = f"<caption>{html.escape(l_cap)}</caption>" if l_cap else ""
    cap_r = f"<caption>{html.escape(r_cap)}</caption>" if r_cap else ""
    cap_u = ""
    if l_cap or r_cap:
        if l_cap == r_cap:
            cap_u = f"<caption>{html.escape(r_cap)}</caption>"
        else:
            cl, cr, cu = _render_inline_diff_pair(l_cap, r_cap, options, hunk_counter, stats)
            cap_l = f"<caption>{cl}</caption>" if l_cap else ""
            cap_r = f"<caption>{cr}</caption>" if r_cap else ""
            cap_u = f"<caption>{cu}</caption>"

    l_trs: List[str] = []
    r_trs: List[str] = []
    u_trs: List[str] = []

    for r_idx in range(max_r):
        lr = l_rows[r_idx] if r_idx < len(l_rows) else None
        rr = r_rows[r_idx] if r_idx < len(r_rows) else None
        cell_tag = "th" if r_idx == 0 else "td"
        l_tds: List[str] = []
        r_tds: List[str] = []
        u_tds: List[str] = []

        for c_idx in range(max_c):
            lc = lr[c_idx] if lr and c_idx < len(lr) else ""
            rc = rr[c_idx] if rr and c_idx < len(rr) else ""
            if lr is None:
                _, cr_h, cu_h = _render_inline_diff_pair("", rc, options, hunk_counter, stats)
                l_tds.append(f'<{cell_tag} class="cell-empty"></{cell_tag}>')
                r_tds.append(f'<{cell_tag} class="cell-ins">{cr_h}</{cell_tag}>')
                u_tds.append(f'<{cell_tag} class="cell-ins">{cu_h}</{cell_tag}>')
            elif rr is None:
                cl_h, _, cu_h = _render_inline_diff_pair(lc, "", options, hunk_counter, stats)
                l_tds.append(f'<{cell_tag} class="cell-del">{cl_h}</{cell_tag}>')
                r_tds.append(f'<{cell_tag} class="cell-empty"></{cell_tag}>')
                u_tds.append(f'<{cell_tag} class="cell-del">{cu_h}</{cell_tag}>')
            else:
                cl_h, cr_h, cu_h = _render_inline_diff_pair(lc, rc, options, hunk_counter, stats)
                changed = lc.strip() != rc.strip()
                cls = ' class="cell-mod"' if changed else ""
                l_tds.append(f"<{cell_tag}{cls}>{cl_h}</{cell_tag}>")
                r_tds.append(f"<{cell_tag}{cls}>{cr_h}</{cell_tag}>")
                u_tds.append(f"<{cell_tag}{cls}>{cu_h}</{cell_tag}>")

        l_trs.append("<tr>" + "".join(l_tds) + "</tr>")
        r_trs.append("<tr>" + "".join(r_tds) + "</tr>")
        u_trs.append("<tr>" + "".join(u_tds) + "</tr>")

    l_tbl = f'<table class="latex-table">{cap_l}<tbody>{"".join(l_trs)}</tbody></table>' if left_block else ""
    r_tbl = f'<table class="latex-table">{cap_r}<tbody>{"".join(r_trs)}</tbody></table>' if right_block else ""
    u_tbl = f'<table class="latex-table">{cap_u}<tbody>{"".join(u_trs)}</tbody></table>'
    return l_tbl, r_tbl, u_tbl


def _render_single_block_plain(block: Block, options: DiffOptions) -> str:
    if block.kind == "heading":
        lvl = block.meta.get("level", "2")
        inner = _render_token_list_plain(tokenize_inline(block.content, options))
        return f'<h{lvl} class="latex-heading">{inner}</h{lvl}>'
    if block.kind == "display_math":
        return f'<div class="latex-display-math">{_format_display_math_for_mathjax(block)}</div>'
    if block.kind == "list":
        tag = block.meta.get("list_type", "ul")
        items = _parse_list_items(block.content)
        lis = "".join(
            f"<li>{_render_token_list_plain(tokenize_inline(it, options))}</li>"
            for it in items
        )
        return f'<{tag} class="latex-list">{lis}</{tag}>'
    if block.kind == "table":
        rows = _parse_table_rows(block.content)
        cap = block.meta.get("caption", "")
        cap_h = f"<caption>{html.escape(cap)}</caption>" if cap else ""
        trs = []
        for idx, row in enumerate(rows):
            ct = "th" if idx == 0 else "td"
            tds = "".join(
                f"<{ct}>{_render_token_list_plain(tokenize_inline(c, options))}</{ct}>"
                for c in row
            )
            trs.append(f"<tr>{tds}</tr>")
        return f'<table class="latex-table">{cap_h}<tbody>{"".join(trs)}</tbody></table>'
    if block.kind == "callout":
        lbl = html.escape(block.meta.get("label", "Note"))
        inner = _render_token_list_plain(tokenize_inline(block.content, options))
        return f'<div class="latex-callout"><div class="latex-callout-title">{lbl}</div><div>{inner}</div></div>'
    inner = _render_token_list_plain(tokenize_inline(block.content, options))
    return f'<p class="latex-para">{inner}</p>'


def _block_signature(block: Block, options: DiffOptions) -> str:
    if block.kind == "display_math":
        return f"DM:{_normalize_math(block.content)}"
    norm = re.sub(r"\s+", " ", block.content.strip())
    if options.ignore_formatting:
        norm = _strip_formatting_commands_raw(norm)
    return f"{block.kind}:{norm}"


def _pair_replaced_blocks(
    left_blocks: Sequence[Block], right_blocks: Sequence[Block]
) -> List[Tuple[Optional[Block], Optional[Block]]]:
    """Greedily pair compatible blocks within a replace hunk in order."""
    pairs: List[Tuple[Optional[Block], Optional[Block]]] = []
    i = 0
    j = 0
    while i < len(left_blocks) and j < len(right_blocks):
        if left_blocks[i].kind == right_blocks[j].kind:
            pairs.append((left_blocks[i], right_blocks[j]))
            i += 1
            j += 1
        else:
            if i + 1 < len(left_blocks) and left_blocks[i + 1].kind == right_blocks[j].kind:
                pairs.append((left_blocks[i], None))
                i += 1
            elif j + 1 < len(right_blocks) and left_blocks[i].kind == right_blocks[j + 1].kind:
                pairs.append((None, right_blocks[j]))
                j += 1
            else:
                pairs.append((left_blocks[i], None))
                pairs.append((None, right_blocks[j]))
                i += 1
                j += 1
    while i < len(left_blocks):
        pairs.append((left_blocks[i], None))
        i += 1
    while j < len(right_blocks):
        pairs.append((None, right_blocks[j]))
        j += 1
    return pairs


def compute_rendered_diff(
    left: str, right: str, options: DiffOptions
) -> Dict[str, object]:
    """Compute structure-preserving Side-by-Side and Unified Rendered diffs."""
    _, left_body, left_macros = extract_body_and_macros(left)
    _, right_body, right_macros = extract_body_and_macros(right)

    combined_macros = "\n".join(
        m
        for m in dict.fromkeys(left_macros.splitlines() + right_macros.splitlines())
        if m.strip()
    )

    l_blocks = parse_blocks(left_body)
    r_blocks = parse_blocks(right_body)

    l_sigs = [_block_signature(b, options) for b in l_blocks]
    r_sigs = [_block_signature(b, options) for b in r_blocks]

    sm = difflib.SequenceMatcher(None, l_sigs, r_sigs, autojunk=False)
    sbs_blocks: List[Dict[str, object]] = []
    unified_blocks: List[str] = []
    hunk_counter = [0]
    stats = {"added_words": 0, "deleted_words": 0, "math_changes": 0, "hunk_count": 0}

    def emit_deleted_block(blk: Block) -> None:
        hunk_counter[0] += 1
        hid = hunk_counter[0]
        if blk.kind == "display_math":
            stats["math_changes"] += 1
            m_html = (
                f'<div class="latex-display-math math-block-del diff-hunk" data-hunk="{hid}">'
                f"{_format_display_math_for_mathjax(blk)}</div>"
            )
            sbs_blocks.append(
                {"type": "delete", "kind": blk.kind, "left_html": m_html, "right_html": "", "hunk_id": hid}
            )
            unified_blocks.append(m_html)
        elif blk.kind == "table":
            lt, _, ut = _render_table_diff(blk, None, options, hunk_counter, stats)
            sbs_blocks.append(
                {"type": "delete", "kind": blk.kind, "left_html": lt, "right_html": "", "hunk_id": hid}
            )
            unified_blocks.append(ut)
        else:
            plain = _render_single_block_plain(blk, options)
            stats["deleted_words"] += len(re.findall(r"[A-Za-z0-9]+", blk.content))
            wrapped = f'<div class="block-del diff-hunk" data-hunk="{hid}">{plain}</div>'
            sbs_blocks.append(
                {"type": "delete", "kind": blk.kind, "left_html": wrapped, "right_html": "", "hunk_id": hid}
            )
            unified_blocks.append(wrapped)

    def emit_inserted_block(blk: Block) -> None:
        hunk_counter[0] += 1
        hid = hunk_counter[0]
        if blk.kind == "display_math":
            stats["math_changes"] += 1
            m_html = (
                f'<div class="latex-display-math math-block-ins diff-hunk" data-hunk="{hid}">'
                f"{_format_display_math_for_mathjax(blk)}</div>"
            )
            sbs_blocks.append(
                {"type": "insert", "kind": blk.kind, "left_html": "", "right_html": m_html, "hunk_id": hid}
            )
            unified_blocks.append(m_html)
        elif blk.kind == "table":
            _, rt, ut = _render_table_diff(None, blk, options, hunk_counter, stats)
            sbs_blocks.append(
                {"type": "insert", "kind": blk.kind, "left_html": "", "right_html": rt, "hunk_id": hid}
            )
            unified_blocks.append(ut)
        else:
            plain = _render_single_block_plain(blk, options)
            stats["added_words"] += len(re.findall(r"[A-Za-z0-9]+", blk.content))
            wrapped = f'<div class="block-ins diff-hunk" data-hunk="{hid}">{plain}</div>'
            sbs_blocks.append(
                {"type": "insert", "kind": blk.kind, "left_html": "", "right_html": wrapped, "hunk_id": hid}
            )
            unified_blocks.append(wrapped)

    def emit_modified_pair(lb: Block, rb: Block) -> None:
        if lb.kind == "display_math":
            hunk_counter[0] += 1
            hid = hunk_counter[0]
            stats["math_changes"] += 1
            strip = _math_source_diff_strip(lb.raw, rb.raw, options)
            lh = (
                f'<div class="latex-display-math math-block-del diff-hunk" data-hunk="{hid}">'
                f"{_format_display_math_for_mathjax(lb)}</div>{strip}"
            )
            rh = (
                f'<div class="latex-display-math math-block-ins diff-hunk" data-hunk="{hid}">'
                f"{_format_display_math_for_mathjax(rb)}</div>{strip}"
            )
            uh = (
                f'<div class="math-unified-pair diff-hunk" data-hunk="{hid}">'
                f'<div class="latex-display-math math-block-del">{_format_display_math_for_mathjax(lb)}</div>'
                f'<div class="latex-display-math math-block-ins">{_format_display_math_for_mathjax(rb)}</div>'
                f"{strip}</div>"
            )
            sbs_blocks.append(
                {"type": "replace", "kind": "display_math", "left_html": lh, "right_html": rh, "hunk_id": hid}
            )
            unified_blocks.append(uh)
            return

        if lb.kind == "table":
            lt, rt, ut = _render_table_diff(lb, rb, options, hunk_counter, stats)
            sbs_blocks.append(
                {"type": "replace", "kind": "table", "left_html": lt, "right_html": rt, "hunk_id": hunk_counter[0] or None}
            )
            unified_blocks.append(ut)
            return

        if lb.kind == "list":
            tag = rb.meta.get("list_type", "ul")
            l_items = _parse_list_items(lb.content)
            r_items = _parse_list_items(rb.content)
            l_lis: List[str] = []
            r_lis: List[str] = []
            u_lis: List[str] = []
            ism = difflib.SequenceMatcher(None, l_items, r_items, autojunk=False)
            for itag, a1, a2, b1, b2 in ism.get_opcodes():
                if itag == "equal":
                    for k in range(a2 - a1):
                        p = _render_token_list_plain(tokenize_inline(r_items[b1 + k], options))
                        l_lis.append(f"<li>{p}</li>")
                        r_lis.append(f"<li>{p}</li>")
                        u_lis.append(f"<li>{p}</li>")
                elif itag == "delete":
                    for k in range(a1, a2):
                        lh_i, _, uh_i = _render_inline_diff_pair(l_items[k], "", options, hunk_counter, stats)
                        l_lis.append(f'<li class="li-del">{lh_i}</li>')
                        u_lis.append(f'<li class="li-del">{uh_i}</li>')
                elif itag == "insert":
                    for k in range(b1, b2):
                        _, rh_i, uh_i = _render_inline_diff_pair("", r_items[k], options, hunk_counter, stats)
                        r_lis.append(f'<li class="li-ins">{rh_i}</li>')
                        u_lis.append(f'<li class="li-ins">{uh_i}</li>')
                elif itag == "replace":
                    paired = min(a2 - a1, b2 - b1)
                    for k in range(paired):
                        lh_i, rh_i, uh_i = _render_inline_diff_pair(
                            l_items[a1 + k], r_items[b1 + k], options, hunk_counter, stats
                        )
                        l_lis.append(f"<li>{lh_i}</li>")
                        r_lis.append(f"<li>{rh_i}</li>")
                        u_lis.append(f"<li>{uh_i}</li>")
                    for k in range(a1 + paired, a2):
                        lh_i, _, uh_i = _render_inline_diff_pair(l_items[k], "", options, hunk_counter, stats)
                        l_lis.append(f'<li class="li-del">{lh_i}</li>')
                        u_lis.append(f'<li class="li-del">{uh_i}</li>')
                    for k in range(b1 + paired, b2):
                        _, rh_i, uh_i = _render_inline_diff_pair("", r_items[k], options, hunk_counter, stats)
                        r_lis.append(f'<li class="li-ins">{rh_i}</li>')
                        u_lis.append(f'<li class="li-ins">{uh_i}</li>')
            lh = f'<{tag} class="latex-list">{"".join(l_lis)}</{tag}>'
            rh = f'<{tag} class="latex-list">{"".join(r_lis)}</{tag}>'
            uh = f'<{tag} class="latex-list">{"".join(u_lis)}</{tag}>'
            sbs_blocks.append(
                {"type": "replace", "kind": "list", "left_html": lh, "right_html": rh, "hunk_id": hunk_counter[0] or None}
            )
            unified_blocks.append(uh)
            return

        lh_i, rh_i, uh_i = _render_inline_diff_pair(
            lb.content, rb.content, options, hunk_counter, stats
        )
        if lb.kind == "heading":
            lvl = rb.meta.get("level", "2")
            lh = f'<h{lvl} class="latex-heading">{lh_i}</h{lvl}>'
            rh = f'<h{lvl} class="latex-heading">{rh_i}</h{lvl}>'
            uh = f'<h{lvl} class="latex-heading">{uh_i}</h{lvl}>'
        elif lb.kind == "callout":
            lbl = html.escape(rb.meta.get("label", "Note"))
            lh = f'<div class="latex-callout"><div class="latex-callout-title">{lbl}</div><div>{lh_i}</div></div>'
            rh = f'<div class="latex-callout"><div class="latex-callout-title">{lbl}</div><div>{rh_i}</div></div>'
            uh = f'<div class="latex-callout"><div class="latex-callout-title">{lbl}</div><div>{uh_i}</div></div>'
        else:
            lh = f'<p class="latex-para">{lh_i}</p>'
            rh = f'<p class="latex-para">{rh_i}</p>'
            uh = f'<p class="latex-para">{uh_i}</p>'

        sbs_blocks.append(
            {
                "type": "replace",
                "kind": lb.kind,
                "left_html": lh,
                "right_html": rh,
                "hunk_id": hunk_counter[0] or None,
            }
        )
        unified_blocks.append(uh)

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                blk = r_blocks[j1 + k]
                plain = _render_single_block_plain(blk, options)
                sbs_blocks.append(
                    {
                        "type": "equal",
                        "kind": blk.kind,
                        "left_html": plain,
                        "right_html": plain,
                        "hunk_id": None,
                    }
                )
                unified_blocks.append(plain)
        elif tag == "delete":
            for k in range(i1, i2):
                emit_deleted_block(l_blocks[k])
        elif tag == "insert":
            for k in range(j1, j2):
                emit_inserted_block(r_blocks[k])
        elif tag == "replace":
            for lb, rb in _pair_replaced_blocks(l_blocks[i1:i2], r_blocks[j1:j2]):
                if lb is not None and rb is not None:
                    emit_modified_pair(lb, rb)
                elif lb is not None:
                    emit_deleted_block(lb)
                elif rb is not None:
                    emit_inserted_block(rb)

    stats["hunk_count"] = hunk_counter[0]
    return {
        "side_by_side": sbs_blocks,
        "unified_html": "\n".join(unified_blocks),
        "stats": stats,
        "extracted_macros": combined_macros,
    }


# ---------------------------------------------------------------------------
# TeX Wrapper & Fallback diff.tex Generation
# ---------------------------------------------------------------------------

_DEFAULT_PREAMBLE = r"""\documentclass[11pt]{article}
\usepackage[utf8]{inputenc}
\usepackage{lmodern}
\usepackage{amsmath,amssymb,amsthm}
\usepackage[margin=1in]{geometry}
\usepackage{booktabs}
\usepackage{xcolor}
\usepackage[normalem]{ulem}
"""

_DIF_PREAMBLE_MACROS = r"""
% CompaReTool diff markup definitions
\providecommand{\DIFadd}[1]{{\protect\color{blue!75!black}\uwave{#1}}}
\providecommand{\DIFdel}[1]{{\protect\color{red!75!black}\sout{#1}}}
\providecommand{\DIFaddbegin}{}
\providecommand{\DIFaddend}{}
\providecommand{\DIFdelbegin}{}
\providecommand{\DIFdelend}{}
"""


def ensure_compilable_document(latex: str, extra_macros: str = "") -> str:
    """Wrap a bare LaTeX snippet in a minimal article preamble if needed."""
    if re.search(r"\\documentclass", latex):
        return latex
    macro_block = (extra_macros.strip() + "\n") if extra_macros.strip() else ""
    return (
        _DEFAULT_PREAMBLE
        + macro_block
        + "\\begin{document}\n"
        + latex.strip()
        + "\n\\end{document}\n"
    )


def generate_fallback_diff_tex(
    left: str, right: str, extra_macros: str = "", options: Optional[DiffOptions] = None
) -> str:
    """Generate a clean compilable diff.tex using \DIFdel / \DIFadd macros.

    Protects math, citations, references, headings, and environments so the
    resulting .tex compiles cleanly with pdflatex/xelatex even without latexdiff.
    """
    opts = options or DiffOptions()
    preamble, left_body, l_macros = extract_body_and_macros(left)
    r_preamble, right_body, r_macros = extract_body_and_macros(right)
    use_preamble = r_preamble or preamble
    if not use_preamble.strip():
        use_preamble = _DEFAULT_PREAMBLE
        all_macros = "\n".join(
            m
            for m in dict.fromkeys(
                l_macros.splitlines() + r_macros.splitlines() + extra_macros.splitlines()
            )
            if m.strip()
        )
        if all_macros:
            use_preamble += all_macros + "\n"
    else:
        if "xcolor" not in use_preamble:
            use_preamble += "\n\\usepackage{xcolor}\n"
        if "ulem" not in use_preamble:
            use_preamble += "\\usepackage[normalem]{ulem}\n"

    l_blocks = parse_blocks(left_body)
    r_blocks = parse_blocks(right_body)
    l_sigs = [_block_signature(b, opts) for b in l_blocks]
    r_sigs = [_block_signature(b, opts) for b in r_blocks]
    sm = difflib.SequenceMatcher(None, l_sigs, r_sigs, autojunk=False)

    out_chunks: List[str] = []

    def _wrap_tex_tok(t: InlineToken, kind: str, in_heading: bool = False) -> str:
        color = "red!75!black" if kind == "del" else "blue!75!black"
        if t.kind == "space":
            return t.raw
        if t.kind in ("math", "cite", "ref", "br") or "\\" in t.raw or in_heading:
            return f"{{\\color{{{color}}}{t.raw}}}"
        macro = "\\DIFdel" if kind == "del" else "\\DIFadd"
        return f"{macro}{{{t.raw}}}"

    def diff_inline_tex(a_text: str, b_text: str, in_heading: bool = False) -> str:
        lt = tokenize_inline(a_text, opts)
        rt = tokenize_inline(b_text, opts)
        ism = difflib.SequenceMatcher(
            None, [t.norm_key for t in lt], [t.norm_key for t in rt], autojunk=False
        )
        parts: List[str] = []
        for tag, i1, i2, j1, j2 in ism.get_opcodes():
            if tag == "equal":
                parts.append("".join(t.raw for t in rt[j1:j2]))
            elif tag == "delete":
                for t in lt[i1:i2]:
                    parts.append(_wrap_tex_tok(t, "del", in_heading))
            elif tag == "insert":
                for t in rt[j1:j2]:
                    parts.append(_wrap_tex_tok(t, "ins", in_heading))
            elif tag == "replace":
                for t in lt[i1:i2]:
                    parts.append(_wrap_tex_tok(t, "del", in_heading))
                parts.append(" ")
                for t in rt[j1:j2]:
                    parts.append(_wrap_tex_tok(t, "ins", in_heading))
        return "".join(parts)

    def _wrap_block_color(raw: str, color: str) -> str:
        return f"\\begingroup\\color{{{color}}}\n{raw}\n\\endgroup"

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(j1, j2):
                out_chunks.append(r_blocks[k].raw)
        elif tag == "delete":
            for k in range(i1, i2):
                out_chunks.append(_wrap_block_color(l_blocks[k].raw, "red!75!black"))
        elif tag == "insert":
            for k in range(j1, j2):
                out_chunks.append(_wrap_block_color(r_blocks[k].raw, "blue!75!black"))
        elif tag == "replace":
            for lb, rb in _pair_replaced_blocks(l_blocks[i1:i2], r_blocks[j1:j2]):
                if lb is not None and rb is not None:
                    if lb.kind == "paragraph":
                        out_chunks.append(diff_inline_tex(lb.content, rb.content))
                    elif lb.kind == "heading":
                        cmd = rb.meta.get("cmd", "section")
                        out_chunks.append(
                            f"\\{cmd}{{{diff_inline_tex(lb.content, rb.content, in_heading=True)}}}"
                        )
                    else:
                        out_chunks.append(_wrap_block_color(lb.raw, "red!75!black"))
                        out_chunks.append(_wrap_block_color(rb.raw, "blue!75!black"))
                elif lb is not None:
                    out_chunks.append(_wrap_block_color(lb.raw, "red!75!black"))
                elif rb is not None:
                    out_chunks.append(_wrap_block_color(rb.raw, "blue!75!black"))

    return (
        use_preamble.rstrip()
        + "\n"
        + _DIF_PREAMBLE_MACROS
        + "\n\\begin{document}\n\n"
        + "\n\n".join(out_chunks)
        + "\n\n\\end{document}\n"
    )
