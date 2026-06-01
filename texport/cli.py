"""CLI entry point: texport"""

import os
import shutil
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.syntax import Syntax

from .compiler import CompileResult, find_compiler, find_docker, find_tectonic
from .converter import convert_format
from .debug_loop import LoopResult, run_debug_loop

console = Console()


def _load_support_files(project_dir: Path, tex_file: Path) -> dict[str, bytes]:
    """Collect bib files, cls/sty files, and imgs/ directory."""
    support: dict[str, bytes] = {}
    skip_exts = {".tex", ".pdf", ".log", ".aux", ".out", ".toc", ".bbl", ".blg", ".fls", ".fdb_latexmk"}
    for f in project_dir.rglob("*"):
        if f.is_file() and f != tex_file and f.suffix.lower() not in skip_exts:
            rel = f.relative_to(project_dir)
            support[str(rel)] = f.read_bytes()
    return support


def _print_attempt(attempt: int, result: CompileResult, _source: str) -> None:
    if result.success:
        console.print(f"  [green]✓ Attempt {attempt}: compiled successfully[/green]")
    else:
        console.print(f"  [yellow]✗ Attempt {attempt}: {len(result.errors)} error(s)[/yellow]")
        for e in result.errors[:3]:
            loc = f"line {e.line}" if e.line else "?"
            console.print(f"    [dim]{loc}: {e.message[:80]}[/dim]")
        if len(result.errors) > 3:
            console.print(f"    [dim]... and {len(result.errors) - 3} more[/dim]")


@click.command()
@click.option("--input",  "-i", "input_path",  required=True,
              type=click.Path(exists=True),
              help="Source .tex file or project directory.")
@click.option("--template", "-t", required=True,
              type=click.Path(exists=True),
              help="Target template .tex file.")
@click.option("--output", "-o", default=None,
              type=click.Path(),
              help="Output directory (default: <input>_converted/).")
@click.option("--api-key", "-k", default=None, envvar="ANTHROPIC_API_KEY",
              help="Anthropic API key (or set ANTHROPIC_API_KEY).")
@click.option("--model", default="claude-sonnet-4-6", show_default=True,
              help="Claude model ID.")
@click.option("--max-attempts", default=5, show_default=True,
              help="Max compile+fix iterations.")
@click.option("--compiler", default=None,
              help="Path to pdflatex binary (auto-detected if omitted).")
@click.option("--no-compile", is_flag=True,
              help="Skip compilation, just do LLM conversion.")
def main(input_path, template, output, api_key, model, max_attempts, compiler, no_compile):
    """Convert a LaTeX paper to a new conference template using Claude + auto-debug."""

    # ── resolve paths ──────────────────────────────────────────────────────────
    input_path = Path(input_path)
    if input_path.is_dir():
        tex_files = list(input_path.glob("*.tex"))
        if not tex_files:
            console.print("[red]No .tex files found in input directory.[/red]")
            sys.exit(1)
        if len(tex_files) > 1:
            # Prefer a file that isn't samplepaper/template-like
            tex_files = [f for f in tex_files if "sample" not in f.stem.lower()] or tex_files
        tex_file = tex_files[0]
        project_dir = input_path
    else:
        tex_file = input_path
        project_dir = input_path.parent

    template_path = Path(template)
    output_dir = Path(output) if output else project_dir.parent / f"{project_dir.name}_converted"
    output_dir.mkdir(parents=True, exist_ok=True)

    # ── check API key ──────────────────────────────────────────────────────────
    if not api_key:
        console.print("[red]No API key. Set ANTHROPIC_API_KEY or use --api-key.[/red]")
        sys.exit(1)

    # ── check compiler ─────────────────────────────────────────────────────────
    if compiler == "docker":
        d = find_docker()
        if not d:
            console.print("[red]Docker not found or daemon not running.[/red]")
            sys.exit(1)
        pdflatex_bin = f"docker:{d}"
    elif compiler == "tectonic":
        t = find_tectonic()
        if not t:
            console.print("[red]tectonic not found. Install: conda install -c conda-forge tectonic[/red]")
            sys.exit(1)
        pdflatex_bin = f"tectonic:{t}"
    else:
        pdflatex_bin = compiler or find_compiler()

    if not no_compile and pdflatex_bin is None:
        console.print(
            "[yellow]Warning: no LaTeX compiler found. Skipping compilation.[/yellow]\n"
            "  Install Tectonic (recommended):  conda install -c conda-forge tectonic\n"
            "  Or TeX Live:                     https://tug.org/texlive/\n"
            "  Then re-run without --no-compile."
        )
        no_compile = True

    console.print(Panel.fit(
        f"[bold]Source:[/bold]   {tex_file}\n"
        f"[bold]Template:[/bold] {template_path}\n"
        f"[bold]Output:[/bold]   {output_dir}\n"
        f"[bold]Compiler:[/bold] {pdflatex_bin or 'none (--no-compile)'}",
        title="[bold cyan]texport[/bold cyan]",
    ))

    # ── step 1: LLM conversion ─────────────────────────────────────────────────
    source_tex = tex_file.read_text(encoding="utf-8")
    target_tex = template_path.read_text(encoding="utf-8")

    with Progress(SpinnerColumn(), TextColumn("{task.description}"), console=console) as progress:
        task = progress.add_task("Converting format with Claude...", total=None)
        converted = convert_format(
            source_tex=source_tex,
            target_template=target_tex,
            api_key=api_key,
            model=model,
        )
        progress.remove_task(task)

    console.print("[green]✓ LLM conversion done[/green]")

    # Save converted source immediately
    out_tex = output_dir / tex_file.name
    out_tex.write_text(converted, encoding="utf-8")

    # Copy support files
    support_files = _load_support_files(project_dir, tex_file)
    for rel, data in support_files.items():
        dest = output_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    console.print(f"  Copied {len(support_files)} support file(s) to {output_dir}")

    if no_compile:
        console.print(f"\n[bold green]Done.[/bold green] Converted file: {out_tex}")
        return

    # ── step 2: compile + debug loop ──────────────────────────────────────────
    console.print(f"\n[bold]Running compile + debug loop[/bold] (max {max_attempts} attempts)...")
    support_bytes = _load_support_files(output_dir, out_tex)

    loop_result: LoopResult = run_debug_loop(
        tex_source=converted,
        support_files=support_bytes,
        api_key=api_key,
        tex_filename=tex_file.name,
        max_attempts=max_attempts,
        pdflatex=pdflatex_bin,
        on_attempt=_print_attempt,
    )

    # Write final (possibly auto-fixed) source back
    out_tex.write_text(loop_result.tex_source, encoding="utf-8")

    if loop_result.success:
        out_pdf = output_dir / (tex_file.stem + ".pdf")
        if loop_result.pdf_path:
            shutil.copy2(loop_result.pdf_path, out_pdf)
        console.print(f"\n[bold green]✓ Success[/bold green] after {loop_result.attempts} attempt(s).")
        console.print(f"  PDF:  {out_pdf}")
        console.print(f"  TeX:  {out_tex}")
    else:
        console.print(f"\n[bold yellow]⚠ Could not fully compile after {loop_result.attempts} attempt(s).[/bold yellow]")
        console.print(f"  Best effort TeX saved to: {out_tex}")
        console.print("  Remaining errors:")
        for e in loop_result.last_compile.errors[:5]:
            console.print(f"    line {e.line or '?'}: {e.message}")
        sys.exit(2)
