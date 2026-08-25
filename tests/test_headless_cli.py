from __future__ import annotations

import unittest

from comic_cli import _config_fingerprint, build_parser
from headless.settings import EngineConfig


class CliTests(unittest.TestCase):
    def test_secret_is_excluded_from_config_fingerprint(self) -> None:
        first = EngineConfig(api_key="first-secret")
        second = EngineConfig(api_key="second-secret")
        self.assertEqual(_config_fingerprint(first, ""), _config_fingerprint(second, ""))

    def test_expected_defaults(self) -> None:
        args = build_parser().parse_args(["book.cbz"])
        self.assertEqual(args.source, "Japanese")
        self.assertEqual(args.target, "Simplified Chinese")
        self.assertEqual(args.inpainter, "AOT")


if __name__ == "__main__":
    unittest.main()
