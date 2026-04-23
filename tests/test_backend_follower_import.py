"""Compatibility tests for the legacy follower module path."""

import importlib
import importlib.util
import unittest


class BackendFollowerImportTest(unittest.TestCase):
    def test_backend_follower_main_spec_exists(self) -> None:
        spec = importlib.util.find_spec("backend.follower.main")
        self.assertIsNotNone(spec)

    def test_backend_follower_main_imports(self) -> None:
        module = importlib.import_module("backend.follower.main")
        self.assertTrue(hasattr(module, "FollowerService"))


if __name__ == "__main__":
    unittest.main()
