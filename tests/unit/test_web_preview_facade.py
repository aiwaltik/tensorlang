import os
import unittest
from flask import Flask
import tensorlang.web_preview as wp
import web_ide.server as ws


class TestWebPreviewFacade(unittest.TestCase):
    def test_web_preview_facade_line_count(self):
        facade_path = os.path.join(wp.ROOT_DIR, "tensorlang", "web_preview.py")
        with open(facade_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        self.assertLess(len(lines), 50, f"Expected web_preview.py to be < 50 lines, got {len(lines)}")

    def test_facade_reexports_and_paths(self):
        self.assertIsInstance(wp.app, Flask)
        self.assertIs(wp.app, ws.app)
        self.assertEqual(
            os.path.normcase(wp.ROOT_DIR),
            os.path.normcase(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))),
        )
        self.assertEqual(
            os.path.normcase(wp.STATIC_V86_DIR),
            os.path.normcase(os.path.join(wp.ROOT_DIR, "tensorlang", "static", "v86")),
        )
        self.assertEqual(
            os.path.normcase(wp.STATIC_MONACO_DIR),
            os.path.normcase(os.path.join(wp.ROOT_DIR, "tensorlang", "static", "monaco")),
        )
        self.assertTrue(callable(wp.ensure_build_tools))
        self.assertTrue(callable(wp.is_visible_project_file))
        self.assertTrue(callable(wp.run_preview_server))

    def test_flask_routes_and_template_loading(self):
        template_path = os.path.join(wp.ROOT_DIR, "web_ide", "templates", "index.html")
        self.assertTrue(os.path.isfile(template_path))

        client = wp.app.test_client()
        resp = client.get("/")
        self.assertEqual(resp.status_code, 200)
        html_text = resp.get_data(as_text=True)
        self.assertIn("<!DOCTYPE html>", html_text)
        self.assertIn("TensorLang", html_text)

        files_resp = client.get("/api/files")
        self.assertEqual(files_resp.status_code, 200)
        files_json = files_resp.get_json()
        self.assertTrue(files_json.get("ok"))


if __name__ == "__main__":
    unittest.main()
