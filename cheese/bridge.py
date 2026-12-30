import html
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

try:
    import sublime
except ImportError:
    sublime = None  # type: ignore[assignment]

from .detect import detect_program
from .manuals import lookup_manual
from .templates import load_extra_context
from .validator import validate_input_file

SETTINGS_FILE = "Cheese.sublime-settings"
VALIDATION_REGION_KEY = "cheese_validation"
_VALIDATION_MESSAGES: Dict[int, Dict[int, str]] = {}


def load_settings_dict() -> Dict[str, Any]:
    if sublime is None:
        return {}
    s = sublime.load_settings(SETTINGS_FILE)
    return {
        "python_bin": s.get("python_bin", ""),
        "backend_dir": s.get("backend_dir", ""),
        "manual_extensions": s.get("manual_extensions", [".in", ".inp", ".lmp", ".nn"]),
        "env": s.get("env", {}) or {},
    }


def _merged_env(settings: Dict[str, Any]) -> Dict[str, str]:
    env = os.environ.copy()
    extra_env = settings.get("env")
    if isinstance(extra_env, dict):
        for k, v in extra_env.items():
            env[str(k)] = str(v)
    return env


def resolve_python_bin(configured: str) -> str:
    candidates = [configured, "python3", "python"] if configured else ["python3", "python"]
    for candidate in candidates:
        found = shutil.which(candidate)
        if found:
            return found
    return configured or "python3"


def detect_input_program(
    file_path: Optional[str],
    content: Optional[str] = None,
) -> Optional[str]:
    """Detect simulation program (qe, lammps, orca, nn) via content first, then path."""
    p = Path(file_path) if file_path else None
    return detect_program(p, content=content)


def infer_program_from_path(
    file_path: Optional[str],
    content: Optional[str] = None,
) -> Optional[str]:
    """Infer simulation package name (qe, lammps, orca) from content and file path."""
    detected = detect_input_program(file_path, content=content)
    if detected == "rapid":
        return "lammps"
    return detected if detected in {"qe", "lammps", "orca"} else None


PROGRAM_SYNTAX_MAP: Dict[str, str] = {
    "lammps": "Packages/Cheese/syntaxes/LAMMPS.sublime-syntax",
    "rapid": "Packages/Cheese/syntaxes/RAPID.sublime-syntax",
    "qe": "Packages/Cheese/syntaxes/QuantumESPRESSO.sublime-syntax",
    "orca": "Packages/Cheese/syntaxes/ORCA.sublime-syntax",
    "mercurius": "Packages/Cheese/syntaxes/Mercurius.sublime-syntax",
}


def resolve_syntax_path(
    file_path: Optional[str],
    content: Optional[str] = None,
) -> Optional[str]:
    """Return the Packages/Cheese/syntaxes/*.sublime-syntax path for detected input files."""
    program = detect_input_program(file_path, content=content)
    return PROGRAM_SYNTAX_MAP.get(program or "")


def sync_view_syntax(view: Any, content: Optional[str] = None) -> None:
    if sublime is None or view is None or not view.is_valid():
        return
    if view.settings().get("is_widget"):
        return
    head = content if content is not None else view.substr(sublime.Region(0, min(view.size(), 8192)))
    target = resolve_syntax_path(view.file_name(), content=head)
    if not target:
        return
    current = view.syntax()
    if current is not None:
        cur_path = getattr(current, "path", "") or ""
        cur_scope = getattr(current, "scope", "") or ""
        if cur_path == target:
            return
        if cur_scope != "text.plain" and not cur_path.startswith("Packages/Cheese/syntaxes/"):
            return
    sublime.set_timeout(lambda: view.assign_syntax(target) if view.is_valid() else None, 0)


def is_manual_input_file(
    file_path: Optional[str],
    manual_extensions: Sequence[str],
    content: Optional[str] = None,
) -> bool:
    if file_path:
        p = Path(file_path)
        normalized = {ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in manual_extensions}
        if p.suffix.lower() in normalized:
            return True
        if p.name.lower().startswith("in.") and ".lmp" in normalized:
            return True
    return detect_input_program(file_path, content=content) is not None


def _run_external_backend_cli(
    args: List[str], settings: Dict[str, Any], timeout_s: float = 5.0
) -> Optional[str]:
    configured_dir = str(settings.get("backend_dir", "")).strip()
    if not configured_dir:
        return None

    backend_dir = Path(configured_dir).expanduser().resolve()
    python_bin = resolve_python_bin(str(settings.get("python_bin", "")))
    env = _merged_env(settings)
    existing_py_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{backend_dir}{os.pathsep}{existing_py_path}" if existing_py_path else str(backend_dir)
    )

    try:
        completed = subprocess.run(
            [python_bin, "-m", "cheese", *args],
            cwd=str(backend_dir) if backend_dir.is_dir() else None,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None

    if completed.returncode != 0:
        return None
    return completed.stdout


def fetch_extra_context(file_path: Optional[str], settings: Dict[str, Any]) -> List[Dict[str, str]]:
    """Fetch verified input_extra templates from bundled assets or external CLI."""
    if not file_path:
        return []
    if str(settings.get("backend_dir", "")).strip():
        out = _run_external_backend_cli(["extra-context", "--file", file_path], settings, timeout_s=3.0)
        if out:
            try:
                parsed = json.loads(out)
                if isinstance(parsed, list):
                    return [
                        {"filename": str(item["filename"]), "text": str(item["text"])}
                        for item in parsed
                        if isinstance(item, dict) and "filename" in item and "text" in item
                    ]
            except json.JSONDecodeError:
                return []
    return load_extra_context(Path(file_path), env=_merged_env(settings))


def lookup_manual_text(program: str, keyword: str, settings: Dict[str, Any]) -> str:
    """Query local manuals via bundled ripgrep runner or external backend CLI."""
    if str(settings.get("backend_dir", "")).strip():
        out = _run_external_backend_cli(
            ["lookup", "--program", program, "--keyword", keyword],
            settings,
            timeout_s=5.0,
        )
        if out is not None:
            return out.strip() or f"No manual entries found for '{keyword}'."
    return lookup_manual(program, keyword, env=_merged_env(settings))


def validate_file(file_path: str, settings: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Run dry-run validation via bundled validators or external backend CLI."""
    if str(settings.get("backend_dir", "")).strip():
        out = _run_external_backend_cli(["validate", "--file", file_path], settings, timeout_s=6.0)
        if out:
            try:
                parsed = json.loads(out)
                if isinstance(parsed, list):
                    return [
                        {"line": int(item["line"]), "message": str(item["message"])}
                        for item in parsed
                        if isinstance(item, dict) and "line" in item and "message" in item
                    ]
            except json.JSONDecodeError:
                return []
    return [
        {"line": int(item["line"]), "message": str(item["message"])}
        for item in validate_input_file(Path(file_path), env=_merged_env(settings))
    ]


def render_popup_html(title: str, body: str) -> str:
    escaped_title = html.escape(title)
    escaped_body = html.escape(body).replace(" ", "&nbsp;").replace("\n", "<br>")
    return (
        "<body id='cheese-popup'>"
        "<style>"
        "body { font-family: monospace; font-size: 0.9rem; margin: 8px; }"
        ".hdr { font-weight: bold; margin-bottom: 6px; color: var(--accent); }"
        ".content { color: var(--foreground); }"
        "</style>"
        f"<div class='hdr'>{escaped_title}</div>"
        f"<div class='content'>{escaped_body}</div>"
        "</body>"
    )


def apply_validation_results(view: Any, issues: List[Dict[str, Any]]) -> None:
    if sublime is None or not view.is_valid():
        return
    view.erase_regions(VALIDATION_REGION_KEY)
    vid = view.id()
    if not issues:
        _VALIDATION_MESSAGES.pop(vid, None)
        view.erase_status(VALIDATION_REGION_KEY)
        return

    regions = []
    line_messages: Dict[int, str] = {}
    for issue in issues:
        line_no = max(1, int(issue["line"]))
        pt = view.text_point(line_no - 1, 0)
        regions.append(view.line(pt))
        line_messages[line_no] = str(issue["message"])

    _VALIDATION_MESSAGES[vid] = line_messages
    flags = sublime.DRAW_NO_FILL | sublime.DRAW_NO_OUTLINE | sublime.DRAW_SOLID_UNDERLINE
    view.add_regions(VALIDATION_REGION_KEY, regions, "region.redish", "dot", flags)
    first = issues[0]
    view.set_status(
        VALIDATION_REGION_KEY,
        f"Cheese: {len(issues)} issue(s) [L{first['line']}: {first['message']}]",
    )


def validate_view_async(view: Any) -> None:
    if sublime is None:
        return
    file_path = view.file_name()
    if not file_path:
        return
    settings = load_settings_dict()

    def worker() -> None:
        issues = validate_file(file_path, settings)
        sublime.set_timeout(lambda: apply_validation_results(view, issues), 0)

    threading.Thread(target=worker, daemon=True).start()


def lookup_for_view(view: Any) -> None:
    if sublime is None or len(view.sel()) == 0:
        return
    sel = view.sel()[0]
    region = sel if not sel.empty() else view.word(sel)
    keyword = view.substr(region).strip()
    location = region.begin()
    if not keyword:
        view.show_popup(
            render_popup_html("Cheese Manual", "Place the cursor on a keyword first."),
            max_width=600,
            location=location,
        )
        return

    head = view.substr(sublime.Region(0, min(view.size(), 8192)))
    program = infer_program_from_path(view.file_name(), content=head)
    if not program:
        view.show_popup(
            render_popup_html(
                "Cheese Manual",
                "Manual lookup supports Quantum ESPRESSO (.in), LAMMPS (.lmp / in.*), and ORCA (.inp) files.",
            ),
            max_width=640,
            location=location,
        )
        return

    settings = load_settings_dict()

    def worker() -> None:
        result = lookup_manual_text(program, keyword, settings)
        popup_html = render_popup_html(f"Cheese [{program.upper()}] {keyword}", result)
        sublime.set_timeout(
            lambda: view.is_valid()
            and view.show_popup(popup_html, max_width=760, max_height=420, location=location),
            0,
        )

    threading.Thread(target=worker, daemon=True).start()


def handle_hover(view: Any, point: int, hover_zone: int) -> None:
    if sublime is None or hover_zone != sublime.HOVER_TEXT:
        return
    line_map = _VALIDATION_MESSAGES.get(view.id())
    if not line_map:
        return
    row, _ = view.rowcol(point)
    msg = line_map.get(row + 1)
    if msg:
        view.show_popup(
            render_popup_html(f"Cheese Validation (Line {row + 1})", msg),
            flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
            location=point,
            max_width=680,
        )


def clear_view_validation(view: Any) -> None:
    _VALIDATION_MESSAGES.pop(view.id(), None)
