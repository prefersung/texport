"""LLM-based LaTeX format converter using Claude API with prompt caching.

Strategy: surgical conversion — only the preamble + header block is sent to the LLM.
The body (sections, figures, tables, appendix) is kept verbatim and only patched
for known template-incompatible commands. This avoids token-limit truncation on
long papers.
"""

import re
from typing import List, Tuple
import anthropic

_SYSTEM_PROMPT = """\
You are an expert LaTeX formatter. Convert ONLY the preamble and document header \
(from \\documentclass to \\maketitle inclusive) from one conference template to another.

Rules:
- Output ONLY the converted preamble+header block — nothing after \\maketitle.
- Preserve all user packages; add missing ones required by the target template.
- Keep anonymous submission metadata (title, author, institute) from the target template.
- NEVER output markdown fences, prose, or explanations — pure LaTeX only.
- End output exactly at \\maketitle (inclusive).
"""


def _client(api_key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key)


def _split_preamble_body(tex: str) -> Tuple[str, str]:
    """Split tex into (preamble+header, body).

    preamble+header = everything up to and including \\maketitle (or \\begin{document}).
    body = everything after \\maketitle up to (and including) \\end{document}.
    """
    # Find \maketitle
    m = re.search(r"\\maketitle\b", tex)
    if m:
        split = m.end()
        return tex[:split], tex[split:]

    # Fallback: split at \begin{document}
    m = re.search(r"\\begin\{document\}", tex)
    if m:
        split = m.end()
        return tex[:split], tex[split:]

    return tex, ""


def _patch_body(body: str, source_class: str, target_class: str) -> str:
    """Apply targeted fixes to the body for known cross-template incompatibilities."""
    patched = body

    # ACM-specific: remove \Description{} (image alt-text, not in LLNCS)
    patched = re.sub(r"\\Description\{[^}]*\}", "", patched)

    # ACM-specific: \acks{} → \section*{Acknowledgments}
    patched = re.sub(
        r"\\begin\{acks\}(.*?)\\end\{acks\}",
        r"\\section*{Acknowledgments}\1",
        patched, flags=re.DOTALL
    )

    # ACM: \received{} lines — remove
    patched = re.sub(r"\\received(\[.*?\])?\{[^}]*\}\s*\n?", "", patched)

    # ACM: \ccsdesc, \CCSXML block — remove
    patched = re.sub(r"\\begin\{CCSXML\}.*?\\end\{CCSXML\}", "", patched, flags=re.DOTALL)
    patched = re.sub(r"\\ccsdesc(\[.*?\])?\{[^}]*\}\s*\n?", "", patched)

    # Bibliography style: map known ACM/IEEE styles to LLNCS splncs04
    bib_style_map = {
        "ACM-Reference-Format": "splncs04",
        "acmnumeric": "splncs04",
        "acmauthoryear": "splncs04",
        "IEEEtran": "splncs04",
        "ieeetr": "splncs04",
        "plain": "splncs04",
        "abbrv": "splncs04",
    }
    if target_class == "llncs":
        for src_style, tgt_style in bib_style_map.items():
            patched = re.sub(
                rf"\\bibliographystyle\{{{re.escape(src_style)}\}}",
                f"\\\\bibliographystyle{{{tgt_style}}}",
                patched,
            )

    return patched


def convert_format(
    source_tex: str,
    target_template: str,
    api_key: str,
    model: str = "claude-sonnet-4-6",
) -> str:
    """Convert source_tex preamble to match target_template, keep body verbatim.

    Returns the full converted .tex string.
    """
    client = _client(api_key)

    # Detect source document class for patch hints
    m = re.search(r"\\documentclass.*?\{(\w+)\}", source_tex)
    source_class = m.group(1) if m else "unknown"
    m = re.search(r"\\documentclass.*?\{(\w+)\}", target_template)
    target_class = m.group(1) if m else "llncs"

    source_preamble, source_body = _split_preamble_body(source_tex)
    target_preamble, _ = _split_preamble_body(target_template)

    prompt = f"""\
## SOURCE PREAMBLE+HEADER (from {source_class} template)
```latex
{source_preamble}
```

## TARGET PREAMBLE+HEADER (from {target_class} template — adopt this structure)
```latex
{target_preamble}
```

Convert the SOURCE preamble+header to use the TARGET template's document class and \
formatting. Merge all packages from the source. Keep the anonymous submission block \
from the target. End at \\maketitle (inclusive). Output pure LaTeX only."""

    message = client.messages.create(
        model=model,
        max_tokens=4096,
        system=[{"type": "text", "text": _SYSTEM_PROMPT,
                 "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": prompt}],
    )

    converted_preamble = message.content[0].text.strip()

    # Patch body for cross-template incompatibilities
    patched_body = _patch_body(source_body, source_class, target_class)

    return converted_preamble + "\n" + patched_body


def fix_errors(
    tex_source: str,
    errors: List[dict],
    api_key: str,
    model: str = "claude-sonnet-4-6",
    attempt: int = 1,
) -> str:
    """Fix compile errors in tex_source using the LLM.

    Only sends the preamble + error context to stay within token limits.
    The body is preserved unchanged.
    """
    client = _client(api_key)

    preamble, body = _split_preamble_body(tex_source)

    error_block = "\n".join(
        f"[Error {i+1}] line {e.get('line', '?')}: {e['message']}\n"
        f"  Context: {e.get('context', '').splitlines()[0] if e.get('context') else ''}"
        for i, e in enumerate(errors)
    )

    # For body errors, include a window of lines around the error
    body_lines = body.splitlines()
    body_context = ""
    for e in errors:
        lineno = e.get("line")
        if lineno:
            # line numbers in the full file; preamble occupies first N lines
            preamble_lines = len(preamble.splitlines())
            body_lineno = lineno - preamble_lines - 1
            if 0 <= body_lineno < len(body_lines):
                start = max(0, body_lineno - 3)
                end = min(len(body_lines), body_lineno + 4)
                body_context += f"\n[body lines {start+1}–{end}]\n"
                body_context += "\n".join(body_lines[start:end])

    prompt = f"""\
LaTeX compilation failed (attempt {attempt}).

## COMPILE ERRORS
{error_block}
{("## BODY CONTEXT\n" + body_context) if body_context else ""}

## CURRENT PREAMBLE (fix this)
```latex
{preamble}
```

Fix the preamble to resolve the errors. Output ONLY the corrected preamble \
(up to and including \\maketitle). Pure LaTeX, no prose."""

    message = client.messages.create(
        model=model,
        max_tokens=4096,
        system=[{"type": "text", "text": _SYSTEM_PROMPT,
                 "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": prompt}],
    )

    fixed_preamble = message.content[0].text.strip()
    return fixed_preamble + "\n" + body
