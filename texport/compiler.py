"""LaTeX compiler: find pdflatex/docker, run compilation, parse errors."""

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional


@dataclass
class CompileError:
    line: Optional[int]
    message: str
    context: str = ""


@dataclass
class CompileResult:
    success: bool
    errors: List[CompileError] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    log: str = ""
    pdf_path: Optional[Path] = None


def _probe(cmd: str, version_flag: str = "--version", marker: str = "") -> Optional[str]:
    """Return cmd path if it exists and runs successfully."""
    path = shutil.which(cmd)
    if not path:
        path = cmd if Path(cmd).is_file() else None
    if not path:
        return None
    try:
        r = subprocess.run([path, version_flag], capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and (not marker or marker in r.stdout + r.stderr):
            return path
    except Exception:
        pass
    return None


def find_tectonic() -> Optional[str]:
    """Return path to tectonic if available."""
    return _probe("tectonic", "--version", "Tectonic")


def find_docker() -> Optional[str]:
    """Return path to docker if available and daemon is running."""
    docker = shutil.which("docker")
    if not docker:
        return None
    try:
        r = subprocess.run([docker, "info"], capture_output=True, timeout=5)
        return docker if r.returncode == 0 else None
    except Exception:
        return None


_DOCKER_IMAGE = "texlive/texlive:latest"


def _compile_docker(docker_bin: str, project_dir: Path, tex_file: str) -> CompileResult:
    """Compile using the official texlive Docker image.

    Pulls the image automatically on first use (~4 GB, cached forever after).
    Fully offline on subsequent runs.
    """
    stem = Path(tex_file).stem
    # Mount project_dir as /data inside the container
    cmd = [
        docker_bin, "run", "--rm",
        "-v", f"{project_dir.resolve()}:/data",
        "-w", "/data",
        _DOCKER_IMAGE,
        "sh", "-c",
        (
            f"pdflatex -interaction=nonstopmode -halt-on-error {tex_file} && "
            f"(bibtex {stem} || true) && "
            f"pdflatex -interaction=nonstopmode {tex_file} && "
            f"pdflatex -interaction=nonstopmode {tex_file}"
        ),
    ]
    rc, out = _run_cmd(cmd, project_dir, timeout=300)

    log_path = project_dir / f"{stem}.log"
    log = log_path.read_text(errors="replace") if log_path.exists() else out
    errors, warnings = _parse_log(log, tex_file)
    pdf = project_dir / f"{stem}.pdf"

    return CompileResult(
        success=pdf.exists() and not errors,
        errors=errors,
        warnings=warnings,
        log=log,
        pdf_path=pdf if pdf.exists() else None,
    )


def find_compiler() -> Optional[str]:
    """Return a compiler spec string, or None.

    Priority:
      1. docker   — fully isolated, reproducible, pulls image once (~4 GB)
      2. tectonic — single binary, downloads missing packages on first use
      3. system pdflatex (NOT conda — conda's is usually broken)

    Returns a prefixed string so compile_project knows which backend to use:
      "docker:/usr/bin/docker"
      "tectonic:/usr/local/bin/tectonic"
      "/usr/bin/pdflatex"   (bare path = pdflatex)
    """
    d = find_docker()
    if d:
        return f"docker:{d}"

    t = find_tectonic()
    if t:
        return f"tectonic:{t}"

    for c in [
        "/usr/local/texlive/2025/bin/x86_64-linux/pdflatex",
        "/usr/local/texlive/2024/bin/x86_64-linux/pdflatex",
        "/usr/local/texlive/2023/bin/x86_64-linux/pdflatex",
        "/usr/bin/pdflatex",
    ]:
        p = _probe(c, "--version", "pdfTeX")
        if p:
            return p

    p = _probe("pdflatex", "--version", "pdfTeX")
    if p and "miniconda" not in p and "anaconda" not in p:
        return p

    return None


def find_bibtex() -> Optional[str]:
    for c in [
        "/usr/local/texlive/2025/bin/x86_64-linux/bibtex",
        "/usr/local/texlive/2024/bin/x86_64-linux/bibtex",
        "/usr/bin/bibtex",
        "bibtex",
    ]:
        p = shutil.which(c) or (c if Path(c).is_file() else None)
        if p:
            return p
    return None


def _parse_log(log: str, tex_file: str) -> tuple:
    """Parse LaTeX log into structured errors and warnings."""
    errors: list[CompileError] = []
    warnings: list[str] = []
    lines = log.splitlines()

    i = 0
    while i < len(lines):
        line = lines[i]

        # Fatal errors: lines starting with !
        if line.startswith("!"):
            msg = line[1:].strip()
            # Grab context (up to 5 surrounding lines)
            ctx_start = max(0, i - 1)
            ctx_end = min(len(lines), i + 5)
            context = "\n".join(lines[ctx_start:ctx_end])

            # Try to extract line number from nearby "l.<n>" marker
            lineno = None
            for j in range(i, min(i + 8, len(lines))):
                m = re.match(r"^l\.(\d+)", lines[j])
                if m:
                    lineno = int(m.group(1))
                    break

            errors.append(CompileError(line=lineno, message=msg, context=context))

        # Undefined control sequence (also shows as !)
        elif "Undefined control sequence" in line:
            m = re.search(r"l\.(\d+)", line)
            lineno = int(m.group(1)) if m else None
            errors.append(CompileError(line=lineno, message=line.strip(), context=line))

        # LaTeX warnings worth surfacing
        elif line.startswith("LaTeX Warning:") or line.startswith("Package") and "Warning" in line:
            warnings.append(line.strip())

        i += 1

    return errors, warnings


def _run_cmd(cmd: List[str], cwd: Path, timeout: int = 120) -> tuple:
    try:
        result = subprocess.run(
            cmd, cwd=str(cwd),
            capture_output=True, text=True, timeout=timeout
        )
        return result.returncode, result.stdout + result.stderr
    except subprocess.TimeoutExpired:
        return 1, "Compilation timed out."
    except FileNotFoundError as e:
        return 1, str(e)


def _compile_tectonic(tectonic_bin: str, project_dir: Path, tex_file: str) -> CompileResult:
    """Compile with tectonic (handles bibtex + multi-pass automatically)."""
    cmd = [tectonic_bin, "--keep-logs", "--keep-intermediates", tex_file]
    rc, out = _run_cmd(cmd, project_dir, timeout=300)

    stem = Path(tex_file).stem
    log_path = project_dir / f"{stem}.log"
    log = log_path.read_text(errors="replace") if log_path.exists() else out

    errors, warnings = _parse_log(log, tex_file)
    pdf = project_dir / f"{stem}.pdf"

    return CompileResult(
        success=pdf.exists() and not errors,
        errors=errors,
        warnings=warnings,
        log=log,
        pdf_path=pdf if pdf.exists() else None,
    )


def compile_project(
    project_dir: Path,
    tex_file: str,
    pdflatex: Optional[str] = None,
    bibtex: Optional[str] = None,
    runs: int = 2,
) -> CompileResult:
    """Run LaTeX compiler in project_dir. Supports tectonic or pdflatex."""
    compiler = pdflatex or find_compiler()
    if compiler is None:
        return CompileResult(
            success=False,
            errors=[CompileError(line=None, message=(
                "No LaTeX compiler found.\n"
                "  Recommended: install Tectonic (https://tectonic-typesetting.github.io)\n"
                "    conda install -c conda-forge tectonic\n"
                "  Or install TeX Live: https://tug.org/texlive/"
            ))],
        )

    if compiler.startswith("docker:"):
        return _compile_docker(compiler[len("docker:"):], project_dir, tex_file)

    if compiler.startswith("tectonic:"):
        return _compile_tectonic(compiler[len("tectonic:"):], project_dir, tex_file)

    # pdflatex path
    stem = Path(tex_file).stem
    base_cmd = [compiler, "-interaction=nonstopmode", "-halt-on-error", tex_file]

    rc, out = _run_cmd(base_cmd, project_dir)
    log_path = project_dir / f"{stem}.log"
    log = log_path.read_text(errors="replace") if log_path.exists() else out
    errors, warnings = _parse_log(log, tex_file)

    if errors:
        return CompileResult(success=False, errors=errors, warnings=warnings, log=log)

    # BibTeX pass
    bib_tool = bibtex or find_bibtex()
    aux_path = project_dir / f"{stem}.aux"
    if bib_tool and aux_path.exists():
        if "\\bibdata" in aux_path.read_text(errors="replace"):
            _run_cmd([bib_tool, stem], project_dir, timeout=60)

    for _ in range(runs - 1):
        _run_cmd(base_cmd, project_dir)

    log = log_path.read_text(errors="replace") if log_path.exists() else out
    errors, warnings = _parse_log(log, tex_file)
    pdf = project_dir / f"{stem}.pdf"

    return CompileResult(
        success=pdf.exists() and not errors,
        errors=errors,
        warnings=warnings,
        log=log,
        pdf_path=pdf if pdf.exists() else None,
    )


def compile_in_tempdir(
    tex_source: str,
    support_files: dict,
    tex_filename: str = "paper.tex",
    pdflatex: Optional[str] = None,
    bibtex: Optional[str] = None,
) -> CompileResult:
    """
    Compile tex_source in an isolated temp directory.
    support_files: {relative_path: bytes} — bib files, images, cls files, etc.
    Returns CompileResult; temp directory is cleaned up automatically.
    """
    with tempfile.TemporaryDirectory(prefix="latexconv_") as tmpdir:
        tmp = Path(tmpdir)
        (tmp / tex_filename).write_text(tex_source, encoding="utf-8")
        for rel_path, data in support_files.items():
            dest = tmp / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        result = compile_project(tmp, tex_filename, pdflatex=pdflatex, bibtex=bibtex)
        # Copy PDF out of temp dir before cleanup
        if result.pdf_path and result.pdf_path.exists():
            import shutil as _sh
            out_pdf = Path(tempfile.mktemp(suffix=".pdf", prefix="latexconv_"))
            _sh.copy2(result.pdf_path, out_pdf)
            result.pdf_path = out_pdf
        return result
