"""Verify both archive layouts without invoking PyInstaller or reading an installed Skill."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from release_tools import build_release as release


class NativePackages(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.object(release, "OUT", self.root))
        self.enterContext(patch.object(release, "notices"))
        self.runtime = self.root / "runtime"
        tools = self.runtime / "_internal/playwright/driver/package/lib/tools"
        (tools / "skills/other").mkdir(parents=True)
        (tools / "skills/other/SKILL.md").write_bytes(b"other")
        (tools / "keep.js").write_bytes(b"driver")

    def test_standalone_and_complete_windows_skill(self):
        (self.runtime / "xjtu.exe").write_bytes(b"binary")
        for skill, name in ((True, "xjtu-campus"), (False, "xjtu")):
            bundle = self.root / "stage" / name
            release.stage(self.runtime, bundle, skill=skill)
            unpack = self.root / "中文 目录"
            asset = release.pack(bundle, "windows-x64", unpack)
            self.assertEqual(asset.name, name + "-windows-x64.zip")
            installed = unpack / name
            self.assertEqual(list(installed.rglob("SKILL.md")), [installed / "SKILL.md"] if skill else [])
            for file in ("LICENSE", "THIRD_PARTY.md", "START.md"):
                self.assertTrue((installed / file).is_file())
            binary = installed / "scripts/xjtu" if skill else installed
            self.assertEqual((binary / "xjtu.exe").read_bytes(), b"binary")
            self.assertEqual((binary / "_internal/playwright/driver/package/lib/tools/keep.js").read_bytes(), b"driver")
            if skill:
                entry = (installed / "SKILL.md").read_text(encoding="utf-8")
                self.assertIn("`scripts/xjtu/xjtu.exe`", entry)
                self.assertNotIn("<!-- xjtu-entry -->", entry)
                self.assertNotIn("python -m xjtu_agent", entry)
                self.assertTrue(all((installed / f).is_file() for f in release.SKILL))

    def test_tar_uses_native_executable(self):
        runtime = self.runtime / "xjtu"
        runtime.write_bytes(b"binary")
        runtime.chmod(0o755)
        if os.name == "posix":
            (self.runtime / "alias").symlink_to("xjtu")
        bundle = self.root / "stage/xjtu-campus"
        release.stage(self.runtime, bundle, skill=True)
        asset = release.pack(bundle, "linux-x64", self.root / "install")
        self.assertEqual(asset.name, "xjtu-campus-linux-x64.tar.gz")
        installed = self.root / "install/xjtu-campus"
        self.assertIn("`scripts/xjtu/xjtu`", (installed / "SKILL.md").read_text(encoding="utf-8"))
        binary = installed / "scripts/xjtu/xjtu"
        self.assertEqual(binary.read_bytes(), b"binary")
        if os.name == "posix":
            self.assertTrue(os.access(binary, os.X_OK))
            self.assertTrue(binary.with_name("alias").is_symlink())

    def test_nested_skill_or_private_state_rejected(self):
        for i, filename in enumerate(("SKILL.md", ".skill-lock.json", "session.sqlite3", ".env", "xjtu-qr-1.png")):
            file = self.runtime / filename
            file.write_bytes(b"fixture")
            with self.subTest(filename=filename), self.assertRaises(RuntimeError):
                release.stage(self.runtime, self.root / str(i), skill=True)
            file.unlink()
