import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional

Issue = Dict[str, object]

_NAMELIST_START_RE = re.compile(r"^\s*&([A-Za-z_][A-Za-z0-9_]*)\b")
_NAMELIST_END_RE = re.compile(r"(?:^|\s)/(?:\s*(?:!.*)?)$")
_ORCA_BLOCK_START_RE = re.compile(r"^\s*%([A-Za-z_][A-Za-z0-9_]*)\b(.*)$", re.IGNORECASE)
_ORCA_INLINE_SINGLE_KEYS = {"maxcore", "moinp", "base", "id"}


def _strip_comment(line: str, marker: str) -> str:
    idx = line.find(marker)
    return line[:idx] if idx >= 0 else line


def validate_qe(file_path: Path, env: Optional[Mapping[str, str]] = None) -> List[Issue]:
    """Validate Quantum ESPRESSO input structure."""
    _ = env
    lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
    issues: List[Issue] = []
    open_namelist: Optional[str] = None
    open_line = 1

    for idx, raw in enumerate(lines, start=1):
        code = _strip_comment(raw, "!").strip()
        if not code:
            continue
        start_match = _NAMELIST_START_RE.match(code)
        if start_match:
            if open_namelist is not None:
                issues.append(
                    {
                        "line": open_line,
                        "message": f"QE namelist '&{open_namelist}' is missing closing '/' before '&{start_match.group(1)}'.",
                    }
                )
            open_namelist = start_match.group(1)
            open_line = idx
            after = code[start_match.end() :]
            if _NAMELIST_END_RE.search(after):
                open_namelist = None
            continue

        if open_namelist is not None and _NAMELIST_END_RE.search(code):
            open_namelist = None

    if open_namelist is not None:
        issues.append(
            {
                "line": open_line,
                "message": f"QE namelist '&{open_namelist}' is not closed with '/'.",
            }
        )
    return issues


def _locate_lammps_error_line(lines: List[str], output: str) -> int:
    last_cmd_match = re.search(r"Last command:\s*(.+)", output)
    if last_cmd_match:
        snippet = last_cmd_match.group(1).strip()
        if snippet:
            for idx, raw in enumerate(lines, start=1):
                if snippet in raw.strip():
                    return idx
    return 1


def validate_lammps(file_path: Path, env: Optional[Mapping[str, str]] = None) -> List[Issue]:
    """Validate LAMMPS input syntax and run `lmp -sr` dry-run when lmp is available."""
    source_env = env if env is not None else os.environ
    text = file_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    issues: List[Issue] = []

    for idx, raw in enumerate(lines, start=1):
        code = _strip_comment(raw, "#")
        if code.count('"') % 2 != 0:
            issues.append({"line": idx, "message": "Unclosed double quote in LAMMPS command."})

    if issues or source_env.get("CHEESE_LMP_DRYRUN", "1").strip() == "0":
        return issues

    lmp_bin = source_env.get("CHEESE_LMP_BIN", "").strip() or shutil.which("lmp")
    if not lmp_bin:
        return issues

    try:
        completed = subprocess.run(
            [lmp_bin, "-sr", "-log", "none", "-in", str(file_path)],
            cwd=str(file_path.parent),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5.0,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [{"line": 1, "message": f"LAMMPS dry-run failed to execute: {exc}"}]

    combined = f"{completed.stdout}\n{completed.stderr}"
    err_match = re.search(r"ERROR(?:\s+on\s+proc\s+\d+)?:\s*(.+)", combined)
    if completed.returncode != 0 or err_match:
        msg = err_match.group(1).strip() if err_match else f"lmp exited with code {completed.returncode}"
        line_no = _locate_lammps_error_line(lines, combined)
        issues.append({"line": line_no, "message": f"LAMMPS: {msg}"})
    return issues


def validate_orca(file_path: Path, env: Optional[Mapping[str, str]] = None) -> List[Issue]:
    """Validate ORCA %block/end pairs and * coordinate blocks."""
    _ = env
    lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
    issues: List[Issue] = []
    open_block: Optional[str] = None
    open_block_line = 1
    in_coords = False
    coords_line = 1

    for idx, raw in enumerate(lines, start=1):
        code = _strip_comment(raw, "#").strip()
        if not code:
            continue

        if in_coords:
            if code == "*":
                in_coords = False
            continue

        if code.startswith("*"):
            tokens = code[1:].strip().split()
            if tokens and tokens[0].lower() in {"xyzfile", "gzmtfile", "qml"}:
                continue
            if len(code) > 1 and code.endswith("*"):
                continue
            in_coords = True
            coords_line = idx
            continue

        if open_block is not None:
            if re.search(r"\bend\b", code, re.IGNORECASE):
                open_block = None
            continue

        block_match = _ORCA_BLOCK_START_RE.match(code)
        if block_match:
            block_name = block_match.group(1).lower()
            rest = block_match.group(2).strip()
            if block_name in _ORCA_INLINE_SINGLE_KEYS:
                continue
            if not re.search(r"\bend\b", rest, re.IGNORECASE):
                open_block = block_name
                open_block_line = idx

    if open_block is not None:
        issues.append(
            {
                "line": open_block_line,
                "message": f"ORCA block '%{open_block}' is missing closing 'end'.",
            }
        )
    if in_coords:
        issues.append(
            {
                "line": coords_line,
                "message": "ORCA coordinate block '*' is missing closing '*'.",
            }
        )
    return issues


def validate_nn(file_path: Path, env: Optional[Mapping[str, str]] = None) -> List[Issue]:
    """Placeholder validator hook for neural-network potential (.nn) inputs."""
    _ = (file_path, env)
    return []


ValidatorFn = Callable[[Path, Optional[Mapping[str, str]]], List[Issue]]

VALIDATORS: Dict[str, ValidatorFn] = {
    ".in": validate_qe,
    ".lmp": validate_lammps,
    ".inp": validate_orca,
    ".nn": validate_nn,
}


def resolve_validator(file_path: Path) -> Optional[ValidatorFn]:
    suffix = file_path.suffix.lower()
    if suffix in VALIDATORS:
        return VALIDATORS[suffix]
    name = file_path.name.lower()
    if name.startswith("in.") or "lammps" in name:
        return validate_lammps
    return None


def validate_input_file(
    file_path: Path, env: Optional[Mapping[str, str]] = None
) -> List[Issue]:
    """Run dry-run / structural validation for a computational chemistry input file."""
    if not file_path.is_file():
        return [{"line": 1, "message": f"File not found: {file_path}"}]
    validator = resolve_validator(file_path)
    if validator is None:
        return []
    return validator(file_path, env)
