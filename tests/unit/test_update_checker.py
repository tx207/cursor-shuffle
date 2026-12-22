"""Tests for GitHub release-based Windows update checks."""
from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from cursor_shuffle.services.update_checker import (
    RELEASES_URL,
    _version_parts,
    check_latest_release,
    download_release_installer,
    launch_windows_installer,
)


class ReleaseVersionTests(unittest.TestCase):
    def test_version_comparison_accepts_release_tags(self):
        self.assertEqual(_version_parts("v1.2.3"), (1, 2, 3, 0))
        self.assertEqual(_version_parts("1.2.3"), (1, 2, 3, 0))
        self.assertEqual(_version_parts("v1.1.0.1"), (1, 1, 0, 1))
        self.assertIsNone(_version_parts("latest"))
        self.assertIsNone(_version_parts("1.2"))

    def _response(self, payload):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps(payload).encode("utf-8")
        return response

    def test_returns_windows_installer_when_release_is_newer(self):
        payload = {
            "tag_name": "v1.2.0",
            "draft": False,
            "prerelease": False,
            "html_url": "https://github.com/tx207/cursor-shuffle/releases/tag/v1.2.0",
            "assets": [
                {
                    "name": "Cursor_Shuffle_Portable_1.2.0_x64.zip",
                    "browser_download_url": "https://github.com/tx207/cursor-shuffle/releases/download/v1.2.0/portable.zip",
                },
                {
                    "name": "Cursor_Shuffle_Setup_1.2.0_x64.exe",
                    "browser_download_url": "https://github.com/tx207/cursor-shuffle/releases/download/v1.2.0/Cursor_Shuffle_Setup_1.2.0_x64.exe",
                    "size": 5,
                    "digest": "sha256:2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824",
                },
            ],
        }
        with patch("cursor_shuffle.services.update_checker.urlopen", return_value=self._response(payload)) as open_url:
            result = check_latest_release("1.1.1")

        self.assertEqual(result, {
            "version": "1.2.0",
            "release_url": payload["html_url"],
            "download_url": payload["assets"][1]["browser_download_url"],
            "installer_asset": {
                "name": "Cursor_Shuffle_Setup_1.2.0_x64.exe",
                "url": payload["assets"][1]["browser_download_url"],
                "size": 5,
                "digest": "sha256:2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824",
            },
            "current_version": "1.1.1",
        })
        self.assertEqual(open_url.call_args.kwargs["timeout"], 8.0)
        self.assertEqual(open_url.call_args.args[0].full_url,
                         "https://api.github.com/repos/tx207/cursor-shuffle/releases/latest")

    def test_no_update_for_same_or_older_release(self):
        for tag in ("v1.1.1", "v1.0.9"):
            with self.subTest(tag=tag), patch(
                "cursor_shuffle.services.update_checker.urlopen",
                return_value=self._response({"tag_name": tag}),
            ):
                self.assertIsNone(check_latest_release("1.1.1"))

    def test_ignores_draft_prerelease_and_malformed_tags(self):
        for payload in (
            {"tag_name": "v2.0.0", "draft": True},
            {"tag_name": "v2.0.0", "prerelease": True},
            {"tag_name": "next"},
        ):
            with self.subTest(payload=payload), patch(
                "cursor_shuffle.services.update_checker.urlopen", return_value=self._response(payload)
            ):
                self.assertIsNone(check_latest_release("1.1.1"))

    def test_downloads_installer_and_checks_sha256(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.side_effect = [b"he", b"llo", b""]
        asset = {
            "name": "Cursor_Shuffle_Setup_1.2.0_x64.exe",
            "url": "https://github.com/tx207/cursor-shuffle/releases/download/v1.2.0/Cursor_Shuffle_Setup_1.2.0_x64.exe",
            "size": 5,
            "digest": "sha256:2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824",
        }
        with patch("cursor_shuffle.services.update_checker.urlopen", return_value=response):
            path = download_release_installer(asset)
        try:
            self.assertEqual(path.read_bytes(), b"hello")
        finally:
            path.unlink(missing_ok=True)

    def test_download_rejects_bad_checksum_and_untrusted_url(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.side_effect = [b"hello", b""]
        asset = {
            "name": "Cursor_Shuffle_Setup_1.2.0_x64.exe",
            "url": "https://github.com/tx207/cursor-shuffle/releases/download/v1.2.0/Cursor_Shuffle_Setup_1.2.0_x64.exe",
            "size": 5,
            "digest": "sha256:" + "0" * 64,
        }
        with patch("cursor_shuffle.services.update_checker.urlopen", return_value=response):
            with self.assertRaisesRegex(ValueError, "checksum"):
                download_release_installer(asset)
        asset["url"] = "https://attacker.invalid/setup.exe"
        with self.assertRaisesRegex(ValueError, "Untrusted"):
            download_release_installer(asset)

    def test_windows_installer_helper_waits_for_app_then_runs_setup(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            installer = Path(tmp) / "Cursor_Shuffle_Setup_1.2.0_x64.exe"
            app = Path(tmp) / "cursor-shuffle.exe"
            installer.write_bytes(b"verified installer")
            with (
                patch("cursor_shuffle.services.update_checker.sys.platform", "win32"),
                patch("cursor_shuffle.services.update_checker.subprocess.Popen") as popen,
            ):
                helper = launch_windows_installer(installer, 456, app)
            try:
                command = popen.call_args.args[0]
                env = popen.call_args.kwargs["env"]
                script = helper.read_text(encoding="utf-8")
                self.assertIn("powershell.exe", command[0])
                self.assertEqual(env["CS_UPDATE_PARENT_PID"], "456")
                self.assertEqual(
                    Path(env["CS_UPDATE_INSTALL_DIR"]).resolve(), Path(tmp).resolve()
                )
                self.assertIn("Get-Process -Id $parent", script)
                self.assertIn("/S /NOSTARTMENU /NODESKTOP /NOAUTOSTART /D=", script)
                self.assertIn("Start-Process -FilePath $application", script)
            finally:
                helper.unlink(missing_ok=True)

    def test_untrusted_download_url_falls_back_to_release_page(self):
        payload = {
            "tag_name": "v1.2.0",
            "html_url": "https://attacker.invalid/release",
            "assets": [{
                "name": "Cursor_Shuffle_Setup_1.2.0_x64.exe",
                "browser_download_url": "https://attacker.invalid/setup.exe",
            }],
        }
        with patch(
            "cursor_shuffle.services.update_checker.urlopen", return_value=self._response(payload)
        ):
            result = check_latest_release("1.1.1")
        self.assertEqual(result["release_url"], RELEASES_URL)
        self.assertEqual(result["download_url"], RELEASES_URL)

    def test_page_and_download_urls_must_match_the_release_exactly(self):
        base = "https://github.com/tx207/cursor-shuffle/releases"
        name = "Cursor_Shuffle_Setup_2.0.0_x64.exe"
        for page, download in (
            (f"{base}/tag/v2.0.0@evil.com/../../other/repo", f"{base}/download/v2.0.0/../../../../../o/r/{name}"),
            (f"{base}/tag/v2.0.0?x=1", f"{base}/download/v2.0.0/{name}?x=1"),
            (f"{base}/tag/v1.0.0", f"{base}/download/v1.0.0/{name}"),
        ):
            payload = {
                "tag_name": "v2.0.0",
                "html_url": page,
                "assets": [{
                    "name": name, "browser_download_url": download,
                    "size": 5, "digest": "sha256:" + "0" * 64,
                }],
            }
            with self.subTest(page=page), patch(
                "cursor_shuffle.services.update_checker.urlopen", return_value=self._response(payload)
            ):
                result = check_latest_release("1.1.1")
                self.assertEqual(result["release_url"], RELEASES_URL)
                self.assertEqual(result["download_url"], RELEASES_URL)
                self.assertIsNone(result["installer_asset"])
        self.assertIsNone(_version_parts("v2.0.0-x/../../other"))
        self.assertEqual(_version_parts("v2.0.0-rc.1+build5"), (2, 0, 0, 0))

    def test_unverifiable_installer_is_neither_offered_nor_downloaded(self):
        name = "Cursor_Shuffle_Setup_2.0.0_x64.exe"
        url = f"https://github.com/tx207/cursor-shuffle/releases/download/v2.0.0/{name}"
        good = {"size": 5, "digest": "sha256:" + "0" * 64}
        for bad in (
            {"digest": None}, {"digest": ""}, {"digest": "sha1:" + "0" * 40}, {"digest": "sha256:xyz"},
            {"size": None}, {"size": "not-an-int"}, {"size": 0}, {"size": -1}, {"size": True},
            {"size": 300 * 1024 * 1024 + 1},
        ):
            meta = {**good, **bad}
            payload = {"tag_name": "v2.0.0", "assets": [{"name": name, "browser_download_url": url, **meta}]}
            with self.subTest(bad=bad), patch(
                "cursor_shuffle.services.update_checker.urlopen", return_value=self._response(payload)
            ) as open_url:
                result = check_latest_release("1.1.1")
                self.assertIsNone(result["installer_asset"])
                self.assertEqual(result["download_url"], url)
                open_url.reset_mock()
                with self.assertRaises(ValueError):
                    download_release_installer({"name": name, "url": url, **meta})
                open_url.assert_not_called()

    def test_download_rejects_url_traversal_and_wrong_length(self):
        name = "Cursor_Shuffle_Setup_2.0.0_x64.exe"
        base = "https://github.com/tx207/cursor-shuffle/releases/download"
        asset = {"name": name, "size": 5, "digest": "sha256:" + "0" * 64}
        for url in (f"{base}/../../../../o/r/{name}", f"{base}/v1.0.0/{name}", f"{base}/v2.0.0/{name}#x"):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "Untrusted"):
                download_release_installer({**asset, "url": url})
        for body in (b"", b"hell", b"hello!"):
            response = MagicMock()
            response.__enter__.return_value = response
            response.read.side_effect = [body, b""]
            with (
                self.subTest(body=body),
                patch("cursor_shuffle.services.update_checker.urlopen", return_value=response),
                self.assertRaisesRegex(ValueError, "size|larger"),
            ):
                download_release_installer({**asset, "url": f"{base}/v2.0.0/{name}"})


if __name__ == "__main__":
    unittest.main()
