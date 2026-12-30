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
        payload = fim.build_infill_payload("ecutwfc = ", "\n/", input_extra=extra)
        self.assertEqual(payload["input_extra"][0]["filename"], "qe_pw_ref.in")

    def test_loopback_guard_and_roundtrip(self):
        with self.assertRaises(ValueError):
            fim.validate_loopback_endpoint("https://example.com/infill")

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                body = json.dumps({"content": "return n"}).encode("utf-8")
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
            res = fim.request_infill(
                f"http://127.0.0.1:{port}/infill",
                fim.build_infill_payload("if n <= 1:\n    ", "\n"),
            )
        finally:
            server.server_close()
        self.assertEqual(res, "return n")

    def test_validators_and_manual_guidance(self):
        msg = manuals.lookup_manual("qe", "ecutwfc", env={})
        self.assertIn("CHEESE_QE_MANUAL_DIR", msg)

        with tempfile.TemporaryDirectory() as tmp:
            bad_qe = Path(tmp) / "bad.in"
            bad_qe.write_text("&CONTROL\n  calculation = 'scf'\n", encoding="utf-8")
            issues = validator.validate_input_file(bad_qe, env={})
            self.assertEqual(len(issues), 1)
            self.assertEqual(issues[0]["line"], 1)


if __name__ == "__main__":
    unittest.main()
