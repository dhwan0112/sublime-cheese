import os
import pkgutil
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Tuple

from .detect import PROGRAM_TO_SUFFIX, detect_program

BUNDLED_TEMPLATES: Dict[str, Tuple[str, ...]] = {
    ".in": ("qe_pw_ref.in",),
    ".lmp": ("lammps_ref.lmp",),
    ".inp": ("orca_ref.inp",),
    ".nn": ("runner_ref.nn",),
}


def resolve_template_suffix(
    file_path: Path, content: Optional[str] = None
) -> str:
    """Map an input file path to its canonical template extension via content first."""
    program = detect_program(file_path, content=content)
    return PROGRAM_TO_SUFFIX.get(program or "", "")


def load_extra_context(
    file_path: Path,
    templates_dir: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    content: Optional[str] = None,
) -> List[Dict[str, str]]:
    """Return llama-server /infill compatible input_extra payloads for file_path."""
    target_suffix = resolve_template_suffix(file_path, content=content)
    if not target_suffix:
        return []

    source_env = env if env is not None else os.environ
    custom_dir = templates_dir
    if custom_dir is None:
        env_dir = source_env.get("CHEESE_TEMPLATES_DIR", "").strip()
        if env_dir:
            custom_dir = Path(env_dir)

    if custom_dir is not None:
        if not custom_dir.is_dir():
            return []
        return [
            {
                "filename": candidate.name,
                "text": candidate.read_text(encoding="utf-8"),
            }
            for candidate in sorted(custom_dir.iterdir())
            if candidate.is_file() and candidate.suffix.lower() == target_suffix
        ]

    results: List[Dict[str, str]] = []
    pkg_name = __package__ or "cheese"
    for name in BUNDLED_TEMPLATES.get(target_suffix, ()):
        raw = pkgutil.get_data(pkg_name, f"templates/{name}")
        if raw is not None:
            results.append({"filename": name, "text": raw.decode("utf-8")})
    return results
