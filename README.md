# Cheese — Local FIM Inline Completion & Computational Chemistry Assistant for Sublime Text 4

**Cheese** (**C**ode **H**arness for **E**asy **E**diting and **S**cripting **E**nforcement) brings strictly local `llama-server` (`/infill`) Fill-in-the-Middle (FIM) ghost-text completions and computational chemistry input helpers (Quantum ESPRESSO, LAMMPS, ORCA, RuNNer) to Sublime Text 4 with zero external Python dependencies.

## Features

- **Inline Ghost-Text FIM Completions**: Renders dim inline completions using `sublime.PhantomSet` against a local `llama.cpp` `llama-server` `/infill` endpoint (`127.0.0.1` loopback only, bypassing system HTTP proxies).
- **Extension-Aware Auto vs. Manual Policy**:
  - **Automatic FIM** (`.py`, `.rs`, `.sh`, `.pbs`, `.slurm`, `.toml`, `.md`): Debounced (250 ms default) inline suggestions while typing; race-free request cancellation when typing or moving the cursor.
  - **Manual-Only FIM for Simulation Inputs** (`.in`, `.inp`, `.lmp`, `in.*`, `.nn`): Disables automatic FIM to prevent accidental unit or parameter hallucinations, attaching verified syntax/unit reference templates via `input_extra` when triggered manually.
- **Local Manual Lookup**: Searches local Quantum ESPRESSO (`*.def`), LAMMPS (`*.rst`), and ORCA (`*.md`) documentation directories with `ripgrep` (`rg`) and displays results in an inline popup.
- **On-Save Input Validation**: Checks unclosed Quantum ESPRESSO namelists, ORCA `%block`/`*` coordinate blocks, and LAMMPS syntax (plus `lmp -sr` skip-run dry-run when `lmp` is on `PATH`), underlining offending lines with hover diagnostics.

## Requirements

1. **Sublime Text 4** (Build 4107+, Python 3.8 plugin host).
2. A local **`llama-server`** instance from [`llama.cpp`](https://github.com/ggml-org/llama.cpp) serving `/infill` on `127.0.0.1:8012` with any FIM-capable GGUF model (e.g., `Qwen2.5-Coder-7B`, `Granite-4.0-Micro`, `Granite-4.0-H-Tiny`):
   ```bash
   llama-server --host 127.0.0.1 --port 8012 \
     -m /path/to/fim-capable-model.gguf \
     -ngl 99 -fa on -ctk q8_0 -ctv q8_0 --ctx-size 8192 --parallel 2
   ```
3. *(Optional)* [`ripgrep` (`rg`)](https://github.com/BurntSushi/ripgrep) for local manual popups, and `lmp` (LAMMPS) for skip-run validation.

## Installation

### Via Package Control

1. Open the Command Palette (`Ctrl+Shift+P` / `Cmd+Shift+P`).
2. Run **Package Control: Install Package**.
3. Search for **Cheese** and press `Enter`.

*(To install directly from GitHub before channel indexing, run **Package Control: Add Repository**, enter `https://github.com/dhwan0112/sublime-cheese`, then run **Package Control: Install Package** → **Cheese**.)*

## Usage & Key Bindings

When an inline FIM suggestion is visible (`cheese_fim_active` context is `true`):

| Key | Command | Action |
|---|---|---|
| `Tab` | `cheese_accept_fim` | Accept active ghost-text completion |
| `Esc` | `cheese_cancel_fim` | Dismiss active ghost-text completion |

All commands are available from the Command Palette (`Ctrl+Shift+P`) and **Tools > Cheese**:

- **Cheese: Trigger FIM Completion** (`cheese_trigger_fim`)
- **Cheese: Lookup Manual at Cursor** (`cheese_lookup_manual`)
- **Cheese: Validate Input File** (`cheese_validate_input`)

To bind global shortcuts for manual FIM and manual lookup, open **Preferences > Package Settings > Cheese > Key Bindings** (or `Preferences: Cheese Key Bindings` in the Command Palette) and add to your User keymap:

```json
[
    { "keys": ["alt+space"], "command": "cheese_trigger_fim" },
    { "keys": ["alt+k"], "command": "cheese_lookup_manual" }
]
```

## Configuration

Open **Preferences > Package Settings > Cheese > Settings** (or `Preferences: Cheese Settings` in the Command Palette):

```json
{
    "endpoint": "http://127.0.0.1:8012/infill",
    "debounce_ms": 250,
    "n_predict": 128,
    "env": {
        "CHEESE_QE_MANUAL_DIR": "/path/to/qe/Doc",
        "CHEESE_LAMMPS_MANUAL_DIR": "/path/to/lammps/doc/src",
        "CHEESE_ORCA_MANUAL_DIR": "/path/to/orca-manual-md"
    }
}
```

> **Privacy & Security**: `endpoint` is strictly validated to allow `http://127.0.0.1` loopback addresses only. External hosts are rejected.

## License

MIT
