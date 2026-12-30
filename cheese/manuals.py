import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, Mapping, Optional, Tuple

PROGRAM_GLOBS: Dict[str, Tuple[str, ...]] = {
    "qe": ("*.def",),
    "lammps": ("*.rst",),
    "orca": ("*.md",),
}


def resolve_manual_dir(
    program: str,
    manual_dir: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[Path]:
    """Resolve the local manual directory for qe, lammps, or orca."""
    if manual_dir is not None:
        return manual_dir

    source_env = env if env is not None else os.environ
    specific_env = f"CHEESE_{program.upper()}_MANUAL_DIR"
    specific_val = source_env.get(specific_env, "").strip()
    if specific_val:
        return Path(specific_val)

    base_val = source_env.get("CHEESE_MANUAL_DIR", "").strip()
    if base_val:
        candidate = Path(base_val) / program.lower()
        return candidate if candidate.exists() else Path(base_val)

    return None


def lookup_manual(
    program: str,
    keyword: str,
    manual_dir: Optional[Path] = None,
    max_lines: int = 40,
    env: Optional[Mapping[str, str]] = None,
) -> str:
    """Search local program manuals with ripgrep and return up to max_lines lines."""
    prog = program.lower().strip()
    if prog not in PROGRAM_GLOBS:
        raise ValueError(f"Unsupported program: {program}")

    term = keyword.strip()
    if not term:
        return "No keyword specified."

    source_env = env if env is not None else os.environ
    target_dir = resolve_manual_dir(prog, manual_dir, env=source_env)
    env_hint = f"CHEESE_{prog.upper()}_MANUAL_DIR"
    if target_dir is None:
        return (
            f"Manual path for '{prog}' is not configured. "
            f"Set {env_hint} or CHEESE_MANUAL_DIR in Cheese.sublime-settings ('env')."
        )
    if not target_dir.exists():
        return f"Configured manual path for '{prog}' does not exist: {target_dir}"

    rg_bin = source_env.get("CHEESE_RG_BIN", "").strip() or shutil.which("rg")
    if not rg_bin:
        return "ripgrep ('rg') was not found on PATH. Install ripgrep to use manual lookup."

    cmd = [
        rg_bin,
        "--no-heading",
        "--line-number",
        "--color",
        "never",
        "--ignore-case",
        "--fixed-strings",
        "-C",
        "5",
    ]
    for pattern in PROGRAM_GLOBS[prog]:
        cmd.extend(["-g", pattern])
    cmd.extend(["--", term, str(target_dir)])

    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5.0,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"Manual lookup failed: {exc}"

    if completed.returncode not in (0, 1):
        err = completed.stderr.strip() or f"rg exited with code {completed.returncode}"
        return f"Manual lookup error: {err}"

    output = completed.stdout.strip()
    if not output:
        return f"No manual entries found for '{term}' in {prog} ({target_dir})."

    lines = output.splitlines()
    return "\n".join(lines[:max_lines])
