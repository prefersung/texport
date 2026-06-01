# texport ✈️

**Reformat LaTeX papers between conference templates — automatically.**

Got accepted somewhere new and need to reformat from ACM → Springer LNCS in an afternoon?
`texport` does the conversion with Claude AI, then compiles and auto-fixes errors until it works.

```bash
pip install texport
texport -i ./my_paper/ -t ./llncs_template.tex --api-key sk-ant-...
```

---

## Why texport?

Reformatting a LaTeX paper between conference templates is tedious but mechanical:
- Swap `\documentclass`
- Reorganize author/institute blocks
- Remove template-specific junk (`\CCSXML`, `\Description{}`, `\acmConference`…)
- Change bibliography style
- Fix the 5 compilation errors you missed

`texport` does all of that in seconds, not hours.

## How it works

```
your paper (.tex + bib + imgs)
        │
        ▼
  ┌─────────────────────────────────────────┐
  │  LLM converts preamble + header only    │  ← only ~50 lines sent to API
  │  Body kept 100% verbatim                │  ← zero risk of content changes
  │  Known incompatible commands patched    │
  └─────────────────────────────────────────┘
        │
        ▼
  ┌─────────────────────────────────────────┐
  │  Compile (Docker / Tectonic / pdflatex) │
  │  If errors → LLM fixes preamble → retry │  ← up to N times
  └─────────────────────────────────────────┘
        │
        ▼
  converted.tex  +  output.pdf
```

**Only the preamble is touched by the LLM.**
Your abstract, sections, figures, equations, and appendix are never sent to the API
and never modified. This also means texport works on papers of any length.

---

## Installation

```bash
pip install texport
```

### LaTeX compiler

texport needs a LaTeX compiler to verify output. Three options (auto-detected in order):

**Option 1 — Docker (recommended: pull once, offline forever)**
```bash
docker pull texlive/texlive   # ~4 GB, one time only
```
After this, every compilation runs fully offline in an isolated container.
No TeX Live installation needed on the host machine.

**Option 2 — Tectonic (easiest setup: single binary)**
```bash
conda install -c conda-forge tectonic   # or: brew install tectonic
```
Downloads missing packages on first use, then caches them in `~/.cache/Tectonic`.
Subsequent compilations are fully offline.

**Option 3 — TeX Live**
```bash
sudo apt install texlive-full   # Ubuntu/Debian
brew install --cask mactex      # macOS
```

Use `--no-compile` to skip compilation entirely and just get the converted `.tex`.

---

## Usage

### Quick start

```bash
# Set API key once
export ANTHROPIC_API_KEY=sk-ant-...

# Convert (auto-detects compiler, up to 5 fix attempts)
texport -i ./my_paper/ -t ./target_template.tex
```

### Examples

```bash
# ACM sigconf → CICAI/ECAI (Springer LNCS)
texport -i paper.tex -t cicai2026.tex

# Only do LLM conversion, skip compilation check
texport -i paper.tex -t template.tex --no-compile

# Force Docker backend
texport -i paper.tex -t template.tex --compiler docker

# More fix attempts for complex papers
texport -i paper.tex -t template.tex --max-attempts 8
```

### All options

| Option | Default | Description |
|--------|---------|-------------|
| `-i / --input` | — | Source `.tex` file or project directory |
| `-t / --template` | — | Target template `.tex` file |
| `-o / --output` | `<input>_converted/` | Output directory |
| `-k / --api-key` | `$ANTHROPIC_API_KEY` | Anthropic API key |
| `--model` | `claude-sonnet-4-6` | Claude model to use |
| `--max-attempts` | `5` | Max compile+fix iterations |
| `--compiler` | auto | `docker` / `tectonic` / path to pdflatex |
| `--no-compile` | off | Skip compilation, output `.tex` only |

---

## Supported conversions

| From | To | Tested |
|------|----|--------|
| ACM sigconf | Springer LNCS (CICAI, ECAI, LNAI…) | ✅ |
| ACM sigconf | Springer LNCS (CVPR workshop…) | ✅ |
| IEEE conference | Springer LNCS | ✅ |
| Any template | Any template | ✅ (generic) |

Patches applied automatically:
- `\CCSXML` / `\ccsdesc` blocks removed
- `\Description{}` removed
- `\begin{acks}` → `\section*{Acknowledgments}`
- `\bibliographystyle{ACM-Reference-Format}` → `splncs04`
- Anonymous submission metadata from target template preserved

---

## Output

```
my_paper_converted/
├── paper.tex       ← converted source (ready to compile)
├── paper.pdf       ← compiled PDF (if compilation succeeded)
├── refs.bib        ← copied from source
└── imgs/           ← copied from source
```

If all fix attempts fail, the best-effort `.tex` is saved with error annotations.

---

## Cost

Typical API cost per conversion: **< $0.05** (only the preamble ~50 lines is sent).

Get an API key at [console.anthropic.com](https://console.anthropic.com).

---

## Contributing

PRs welcome:
- New template patch rules → `texport/converter.py:_patch_body()`
- Bundled templates → `templates/`
- More compiler backends

## License

MIT
