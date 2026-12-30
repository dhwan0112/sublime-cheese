"""Content-first computational chemistry input format detection."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

PROGRAM_TO_SUFFIX = {
    "qe": ".in",
    "lammps": ".lmp",
    "rapid": ".lmp",
    "orca": ".inp",
    "nn": ".nn",
}

_CODE_EXTENSIONS = {
    ".py", ".rs", ".js", ".ts", ".c", ".cpp", ".h", ".hpp",
    ".go", ".java", ".json", ".toml", ".yaml", ".yml", ".md",
    ".sh", ".ps1", ".pbs", ".slurm",
}

_OUTPUT_LOG_RE = re.compile(
    r"^\s*(?:LAMMPS\s*\(|Program\s+PWSCF\b|\*\s*O\s+R\s+C\s+A\s*\*|JOB\s+DONE\.)",
    re.IGNORECASE,
)
_QE_NAMELIST_RE = re.compile(
    r"^\s*&\s*(?:control|system|electrons|ions|cell|dos|projwfc|bands|pp|ph|inputph)\b",
    re.IGNORECASE,
)
_QE_CARD_RE = re.compile(
    r"^\s*(?:ATOMIC_SPECIES|ATOMIC_POSITIONS|CELL_PARAMETERS|K_POINTS)\b"
)
_ORCA_BLOCK_RE = re.compile(
    r"^\s*%\s*(?:maxcore|pal|scf|geom|basis|method|cpcm|tddft|plots|output|mdci|mp2|casscf)\b",
    re.IGNORECASE,
)
_ORCA_COORD_RE = re.compile(r"^\s*\*\s*(?:xyz|xyzfile|int|gzmt)\b", re.IGNORECASE)
_MERCURIUS_STRONG_RE = re.compile(
    r"(?:^\s*(?:cas_solver|cas_twos|cas_nroots|cas_nelec|cas_norb|restart_write|restart_read|memory_mb)\b"
    r"|^\s*jk\s+(?:incore|direct|df|ri)\b|\.qrst\b)",
    re.IGNORECASE,
)
_MERCURIUS_GEOM_RE = re.compile(r"^\s*geometry\b", re.IGNORECASE)
_MERCURIUS_WEAK_RE = re.compile(
    r"^\s*(basis|charge|multiplicity|symmetry|threads|casci|casscf)\b",
    re.IGNORECASE,
)
_NN_STRONG_RE = re.compile(
    r"^\s*(?:nn_type_short|symfunction_short|global_hidden_layers_short|use_short_forces)\b",
    re.IGNORECASE,
)
_NN_WEAK_RE = re.compile(
    r"^\s*(?:atom_energy|cutoff_type|number_of_elements|elements|mean_energy|scale_symmetry_functions)\b",
    re.IGNORECASE,
)
_RAPID_STRONG_RE = re.compile(
    r"(?:^\s*pair_style\s+(?:runner|hdnnp)\b|\b(?:showew|showewsum|cflength|cfenergy)\b)",
    re.IGNORECASE,
)
_LAMMPS_UNITS_RE = re.compile(
    r"^\s*units\s+(?:lj|real|metal|si|cgs|electron|micro|nano)\b"
)
_LAMMPS_STRONG_CMDS = {
    "atom_style", "pair_style", "pair_coeff", "kspace_style",
    "neigh_modify", "thermo_style", "read_data", "read_restart",
    "write_data", "create_box", "create_atoms", "min_style",
}
_LAMMPS_CORE_CMDS = _LAMMPS_STRONG_CMDS | {
    "units", "boundary", "dimension", "newton", "processors",
    "lattice", "region", "mass", "bond_style", "angle_style",
    "neighbor", "timestep", "fix", "unfix", "compute", "uncompute",
    "thermo", "dump", "undump", "velocity", "minimize", "run",
    "write_restart", "group", "variable", "displace_atoms",
    "replicate", "change_box",
}


def sniff_program_from_content(content: str) -> Optional[str]:
    """Identify qe, orca, mercurius, nn, rapid, or lammps from text; None for output logs."""
    if not content or not content.strip():
        return None

    lines = content.splitlines()[:120]
    for line in lines[:40]:
        if _OUTPUT_LOG_RE.search(line):
            return None

    qe_cards = 0
    nn_weak = 0
    mercurius_has_geom = False
    mercurius_weak = set()
    rapid_strong = False
    lammps_hits = set()
    lammps_strong = False

    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue

        if _QE_NAMELIST_RE.match(stripped):
            return "qe"
        if _QE_CARD_RE.match(stripped):
            qe_cards += 1
            if qe_cards >= 2:
                return "qe"

        if _ORCA_BLOCK_RE.match(stripped) or _ORCA_COORD_RE.match(stripped):
            return "orca"

        code = stripped.split("#", 1)[0].strip()
        if not code:
            continue

        if _MERCURIUS_STRONG_RE.search(code):
            return "mercurius"
        if _MERCURIUS_GEOM_RE.match(code):
            mercurius_has_geom = True
        m_weak = _MERCURIUS_WEAK_RE.match(code)
        if m_weak:
            mercurius_weak.add(m_weak.group(1).lower())

        if _NN_STRONG_RE.match(code):
            return "nn"
        if _NN_WEAK_RE.match(code):
            nn_weak += 1
            if nn_weak >= 2:
                return "nn"

        if _RAPID_STRONG_RE.search(code):
            rapid_strong = True
        if _LAMMPS_UNITS_RE.match(code):
            lammps_strong = True
        first = code.split(None, 1)[0]
        if first in _LAMMPS_CORE_CMDS:
            lammps_hits.add(first)
            if first in _LAMMPS_STRONG_CMDS:
                lammps_strong = True

    if (mercurius_has_geom and len(mercurius_weak) >= 1) or len(mercurius_weak) >= 3:
        return "mercurius"
    if rapid_strong:
        return "rapid"
    if lammps_strong or len(lammps_hits) >= 2:
        return "lammps"
    return None


def _read_head(file_path: Path, max_bytes: int = 8192) -> Optional[str]:
    try:
        if not file_path.is_file():
            return None
        with file_path.open("rb") as fh:
            return fh.read(max_bytes).decode("utf-8", errors="replace")
    except OSError:
        return None


def detect_program(
    file_path: Optional[Path] = None,
    content: Optional[str] = None,
) -> Optional[str]:
    """Detect simulation program via content sniffing first, then filename/extension fallback."""
    suffix = file_path.suffix.lower() if file_path else ""
    name = file_path.name.lower() if file_path else ""

    if suffix in _CODE_EXTENSIONS:
        return None

    text = content if content is not None else (_read_head(file_path) if file_path else None)
    if text is not None:
        for line in text.splitlines()[:40]:
            if _OUTPUT_LOG_RE.search(line):
                return None
        detected = sniff_program_from_content(text)
        if detected:
            if detected == "lammps" and (suffix == ".rapid" or "rapid" in name):
                return "rapid"
            return detected

    if not file_path:
        return None

    if suffix == ".rapid" or "rapid" in name:
        return "rapid"
    if suffix in {".mercurius", ".merc"} or "mercurius" in name:
        return "mercurius"
    if suffix in {".lmp", ".lammps"} or name.startswith("in.") or "lammps" in name:
        return "lammps"
    if suffix in {".in", ".qe", ".pw"}:
        return "qe"
    if suffix == ".inp":
        return "orca"
    if suffix == ".nn":
        return "nn"
    return None
