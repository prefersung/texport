"""Compile → detect errors → LLM fix → retry loop."""

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .compiler import CompileResult, compile_in_tempdir
from .converter import fix_errors


@dataclass
class LoopResult:
    success: bool
    tex_source: str
    pdf_path: Optional[Path]
    attempts: int
    last_compile: CompileResult


def _errors_as_dicts(result: CompileResult) -> list[dict]:
    return [
        {"line": e.line, "message": e.message, "context": e.context}
        for e in result.errors
    ]


def run_debug_loop(
    tex_source: str,
    support_files: dict,
    api_key: str,
    tex_filename: str = "paper.tex",
    max_attempts: int = 5,
    pdflatex: Optional[str] = None,
    bibtex: Optional[str] = None,
    on_attempt: Optional[Callable] = None,
) -> LoopResult:
    """
    Compile tex_source; if it fails, ask LLM to fix and retry.

    Args:
        tex_source:     LaTeX source string
        support_files:  {relative_path: bytes} — bib, cls, images, etc.
        api_key:        Anthropic API key
        tex_filename:   filename to use inside temp dir
        max_attempts:   max compile + fix cycles
        pdflatex:       override path to pdflatex
        bibtex:         override path to bibtex
        on_attempt:     optional callback(attempt, result, tex_source) for logging

    Returns LoopResult with final source and PDF path (if successful).
    """
    current_source = tex_source

    for attempt in range(1, max_attempts + 1):
        result = compile_in_tempdir(
            tex_source=current_source,
            support_files=support_files,
            tex_filename=tex_filename,
            pdflatex=pdflatex,
            bibtex=bibtex,
        )

        if on_attempt:
            on_attempt(attempt, result, current_source)

        if result.success:
            return LoopResult(
                success=True,
                tex_source=current_source,
                pdf_path=result.pdf_path,
                attempts=attempt,
                last_compile=result,
            )

        # No errors parsed but also no PDF — compiler not found or other issue
        if not result.errors:
            return LoopResult(
                success=False,
                tex_source=current_source,
                pdf_path=None,
                attempts=attempt,
                last_compile=result,
            )

        # Last attempt — don't bother calling LLM
        if attempt == max_attempts:
            break

        # Ask LLM to fix
        current_source = fix_errors(
            tex_source=current_source,
            errors=_errors_as_dicts(result),
            api_key=api_key,
            attempt=attempt,
        )

    return LoopResult(
        success=False,
        tex_source=current_source,
        pdf_path=None,
        attempts=max_attempts,
        last_compile=result,
    )
