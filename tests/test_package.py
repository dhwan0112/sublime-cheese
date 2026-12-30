import http.server
import json
import tempfile
import threading
import unittest
from pathlib import Path

from cheese import bridge, fim, manuals, templates, validator

AUTO_EXTS = [".py", ".rs", ".sh", ".pbs", ".slurm", ".toml", ".md"]
MANUAL_EXTS = [".in", ".inp", ".lmp", ".nn"]


class SublimeCheesePackageTests(unittest.TestCase):
    def test_bundled_templates_load_via_pkgutil(self):
        for name, ext in [
            ("scf.in", ".in"),
            ("in.equil", ".lmp"),
            ("mol.inp", ".inp"),
            ("pot.nn", ".nn"),
        ]:
            items = templates.load_extra_context(Path(name))
            self.assertEqual(len(items), 1)
            self.assertTrue(items[0]["filename"].endswith(ext))
            self.assertTrue(len(items[0]["text"]) > 10)

    def test_fim_mode_and_payload(self):
        self.assertEqual(fim.resolve_fim_mode("main.py", AUTO_EXTS, MANUAL_EXTS), "auto")
        self.assertEqual(fim.resolve_fim_mode("pw.in", AUTO_EXTS, MANUAL_EXTS), "manual")
        self.assertEqual(fim.resolve_fim_mode("in.relax", AUTO_EXTS, MANUAL_EXTS), "manual")
        self.assertEqual(fim.resolve_fim_mode("notes.txt", AUTO_EXTS, MANUAL_EXTS), "disabled")

        extra = bridge.fetch_extra_context("pw.in", {})
        payload = fim.build_infill_payload(
            "ecutwfc = ",
            "\n/",
            input_extra=extra,
            stop=["\n"],
        )
        self.assertEqual(payload["input_extra"][0]["filename"], "qe_pw_ref.in")
        self.assertEqual(payload["temperature"], 0.0)
        self.assertEqual(payload["samplers"], ["top_p", "temperature", "infill"])
        self.assertEqual(payload["stop"], ["\n"])

    def test_dynamic_stop_sequences_and_postprocess(self):
        self.assertEqual(
            fim.build_stop_sequences("inline", "\nreturn x", line_after="])"),
            ["\n", "])"],
        )
        self.assertEqual(
            fim.build_stop_sequences("block", "\n\n    return total\n", line_after=""),
            ["\n    return total", "\n\n"],
        )
        self.assertEqual(
            fim.postprocess_infill_content(
                "60.0,\n  ecutrho = 480.0,\n  mixing_beta = 0.",
                stop_type="limit",
                suffix="\n/",
            ),
            "60.0,\n  ecutrho = 480.0,",
        )
        self.assertEqual(
            fim.postprocess_infill_content(
                "3])",
                stop_type="word",
                suffix="])\n",
                line_after="])",
            ),
            "3",
        )
        self.assertEqual(
            fim.postprocess_infill_content(
                "float(line.split()[3])\n",
                stop_type="eos",
                suffix="\n    return val",
            ),
            "float(line.split()[3])",
        )

    def test_loopback_guard_and_roundtrip(self):
        with self.assertRaises(ValueError):
            fim.validate_loopback_endpoint("https://example.com/infill")

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                body = json.dumps({"content": "return n", "stop_type": "word"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, fmt, *args):
                return

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        threading.Thread(target=server.handle_request, daemon=True).start()
        try:
            res, stop_type = fim.request_infill_detailed(
                f"http://127.0.0.1:{port}/infill",
                fim.build_infill_payload("if n <= 1:\n    ", "\n"),
            )
        finally:
            server.server_close()
        self.assertEqual(res, "return n")
        self.assertEqual(stop_type, "word")

    def test_validators_and_manual_guidance(self):
        msg = manuals.lookup_manual("qe", "ecutwfc", env={})
        self.assertIn("CHEESE_QE_MANUAL_DIR", msg)

        with tempfile.TemporaryDirectory() as tmp:
            bad_qe = Path(tmp) / "bad.in"
            bad_qe.write_text("&CONTROL\n  calculation = 'scf'\n", encoding="utf-8")
            issues = validator.validate_input_file(bad_qe, env={})
            self.assertEqual(len(issues), 1)
            self.assertEqual(issues[0]["line"], 1)

    def test_content_first_program_detection(self):
        lammps_text = "units metal\natom_style atomic\nfix 1 all nvt temp 300.0 300.0 0.1\n"
        lammps_log = "LAMMPS (29 Aug 2024)\nReading data file ...\n"
        for fname in ("md.in", "run.inp", "equil.out", None):
            self.assertEqual(
                bridge.infer_program_from_path(fname, content=lammps_text),
                "lammps",
            )
            self.assertEqual(
                fim.resolve_fim_mode(fname, AUTO_EXTS, MANUAL_EXTS, content=lammps_text),
                "manual",
            )
        self.assertIsNone(bridge.infer_program_from_path("sim.out", content=lammps_log))
        self.assertEqual(
            fim.resolve_fim_mode("sim.out", AUTO_EXTS, MANUAL_EXTS, content=lammps_log),
            "disabled",
        )

    def test_rapid_mercurius_and_syntax_routing(self):
        syn_dir = Path(__file__).resolve().parents[1] / "syntaxes"
        for fname in (
            "LAMMPS.sublime-syntax",
            "RAPID.sublime-syntax",
            "QuantumESPRESSO.sublime-syntax",
            "ORCA.sublime-syntax",
            "Mercurius.sublime-syntax",
        ):
            p = syn_dir / fname
            self.assertTrue(p.is_file(), fname)
            self.assertTrue(p.read_text(encoding="utf-8").startswith("%YAML 1.2"), fname)

        rapid = "units metal\npair_style runner dir ./weights showew yes\nread_data FeO.data\nrun 100\n"
        mercurius = (
            "basis def2-svp\ncharge 0\nmultiplicity 1\njk incore\n"
            "restart_write h2o.qrst\ncasci\ngeometry\nO 0 0 0\nend\n"
        )
        self.assertEqual(
            bridge.resolve_syntax_path("in.feo", content=rapid),
            "Packages/Cheese/syntaxes/RAPID.sublime-syntax",
        )
        self.assertEqual(bridge.infer_program_from_path("in.feo", content=rapid), "lammps")
        self.assertEqual(
            bridge.resolve_syntax_path("h2o.inp", content=mercurius),
            "Packages/Cheese/syntaxes/Mercurius.sublime-syntax",
        )




if __name__ == "__main__":
    unittest.main()
