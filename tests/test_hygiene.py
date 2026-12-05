from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT_SUFFIXES = {".py", ".md", ".toml", ".html", ".yml", ".yaml", ".csv", ".qfx", ".ofx", ".txt", ".cfg", ".json"}
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache", "build", "dist"}
EM_DASH = chr(0x2014)


def text_files():
    for p in ROOT.rglob("*"):
        if p.is_file() and not (set(p.relative_to(ROOT).parts) & SKIP_DIRS) and \
                not any(part.endswith(".egg-info") for part in p.parts) and \
                (p.suffix.lower() in TEXT_SUFFIXES or p.name in {"LICENSE", ".gitignore"}):
            yield p


def test_no_em_dashes_anywhere():
    offenders = []
    for p in text_files():
        for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if EM_DASH in line:
                offenders.append(f"{p.relative_to(ROOT)}:{n}")
    assert not offenders, offenders


def test_scan_covers_the_repo():
    names = {p.name for p in text_files()}
    assert {"README.md", "pyproject.toml", "cli.py", "report.html", "ci.yml"} <= names
