"""Build on the target OS. Only copy files from explicit distribution paths."""
from importlib import metadata
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

if __package__:
    from .smoke import check
else:
    from smoke import check

ROOT = Path(__file__).resolve().parents[1]
SKILL = ("SKILL.md", "references/index.md", "references/commands.md", "references/workflows.md")
OUT = ROOT / "dist" / "assets"
TARGETS = {
    ("win32", "amd64"): "windows-x64",
    ("linux", "x86_64"): "linux-x64",
    ("darwin", "arm64"): "macos-arm64",
}


def notices(dest):
    """Include license texts from the build environment, excluding local project metadata."""
    for dist in metadata.distributions():
        name = dist.metadata["Name"]
        if name.lower() in {"pip", "setuptools", "wheel", "xjtu-agent-cli"}:
            continue
        for item in dist.files or []:
            if ".." in item.parts or not item.name.lower().startswith(
                ("license", "copying", "copyright", "notice", "licence")
            ):
                continue
            src = Path(dist.locate_file(item))
            if src.is_file() and src.suffix not in {".py", ".pyc"}:
                file = dest / "licenses" / name / Path(item)
                file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, file)
    for src in (Path(sys.base_prefix) / "LICENSE.txt", Path(os.__file__).parent / "LICENSE.txt"):
        if src.exists():
            shutil.copyfile(src, dest / "licenses" / "Python-LICENSE.txt")
            break


def stage(runtime, bundle, *, skill):
    """Use the same frozen runtime, never copy a user's installed skills or state."""
    destination = bundle / "scripts/xjtu" if skill else bundle
    # The Playwright driver ships unrelated agent instructions and templates.
    tools = runtime / "_internal/playwright/driver/package/lib/tools"
    shutil.copytree(runtime, destination, symlinks=True,
                    ignore=lambda parent, names: {"skills"} if Path(parent) == tools else set())
    if skill:
        for item in SKILL:
            src = ROOT / "skills/xjtu-campus" / item
            dst = bundle / item
            dst.parent.mkdir(parents=True, exist_ok=True)
            if item == "SKILL.md":
                text = src.read_text(encoding="utf-8")
                marker = "<!-- xjtu-entry -->"
                if text.count(marker) != 2:
                    raise RuntimeError("Missing Skill launch instructions")
                before, _, after = text.split(marker)
                binary = "scripts/xjtu/xjtu.exe" if (runtime / "xjtu.exe").is_file() else "scripts/xjtu/xjtu"
                entry = (f"**调用入口** 本技能自带 `{binary}`。以当前 SKILL.md 所在目录为基准，"
                         "把下文每条命令开头的 `xjtu` 替换为该程序的绝对路径。"
                         "按参数逐个传入，路径含空格时加引号，PowerShell 用 & 调用。"
                         "保留用户的工作目录。不要查 PATH、搜索磁盘或调用另一份安装。"
                         "若程序或同级 _internal 缺失，请提示重新完整解压对应平台的技能包。")
                dst.write_text(before + entry + after, encoding="utf-8", newline="\n")
            else:
                shutil.copyfile(src, dst)
    for item in ("LICENSE", "THIRD_PARTY.md", "release_tools/START.md"):
        shutil.copyfile(ROOT / item, bundle / Path(item).name)
    notices(bundle)
    for path in bundle.rglob("*"):
        if path.is_symlink() and not path.resolve(strict=True).is_relative_to(bundle.resolve()):
            raise RuntimeError("External symlink in distribution")
        if path.name in {".env", ".git", "login.png", "cookies.json", "session.json",
                         ".xjtu-version-check", ".local-browsers", ".skill-lock.json", "skills-lock.json"} or (
            path.name.startswith((".env.", "xjtu-qr-", "xjtu-captcha-")) or
            path.suffix in {".sqlite", ".sqlite3", ".db"} or
            "xjtu_agent" in path.parts and path.suffix in {".py", ".pyc"}
        ):
            raise RuntimeError(f"Unexpected file in distribution: {path.name}")
    if list(bundle.rglob("SKILL.md")) != ([bundle / "SKILL.md"] if skill else []):
        raise RuntimeError("Unexpected nested Skill")


def pack(bundle, target, unpack):
    stem = OUT / f"{bundle.name}-{target}"
    if target.startswith("windows-"):
        output = stem.with_suffix(".zip")
        with ZipFile(output, "w", ZIP_DEFLATED) as archive:
            for item in sorted(bundle.rglob("*")):
                if item.is_file():
                    archive.write(item, item.relative_to(bundle.parent))
        with ZipFile(output) as archive:
            archive.extractall(unpack)
    else:
        output = stem.with_suffix(".tar.gz")
        with tarfile.open(output, "w:gz") as archive:
            archive.add(bundle, arcname=bundle.name)
        with tarfile.open(output) as archive:
            archive.extractall(unpack, filter="data")
    return output


def main():
    target = TARGETS[sys.platform, platform.machine().lower()]
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="xjtu-build-") as tmp:
        work = Path(tmp)
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--onedir", "--console", "--noupx",
            "--log-level", "WARN", "--name", "xjtu", "--distpath", str(work / "bin"),
            "--specpath", str(work), "--workpath", str(work / "work"),
            "--collect-data", "xjtu_agent.upstream", "--collect-data", "fake_useragent",
            "--collect-data", "playwright", "--hidden-import", "playwright.sync_api",
            "--copy-metadata", "keyring", "--collect-submodules", "keyring.backends",
            str(ROOT / "release_tools" / "xjtu.py"),
        ], cwd=ROOT, check=True)
        bundle = work / "bin" / "xjtu"
        driver = bundle / "_internal" / "playwright" / "driver"
        node = driver / ("node.exe" if sys.platform == "win32" else "node")
        if not node.is_file() or not (driver / "package" / "cli.js").is_file():
            raise RuntimeError("Missing browser driver")
        if sys.platform != "win32":
            node.chmod(node.stat().st_mode | 0o111)
        unpack = work / "安装 测试"
        for skill in (True, False):
            name = "xjtu-campus" if skill else "xjtu"
            staged = work / "stage" / name
            stage(bundle, staged, skill=skill)
            output = pack(staged, target, unpack)
            package = unpack / name
            command = package / "scripts/xjtu" if skill else package
            check(command / ("xjtu.exe" if sys.platform == "win32" else "xjtu"),
                  skill_root=package if skill else None)
            print("Packaged:", output.name, output.stat().st_size)
        for asset in sorted(OUT.iterdir()):
            if asset.is_file():
                with asset.open("rb") as stream:
                    print("SHA256", asset.name, hashlib.file_digest(stream, "sha256").hexdigest())


if __name__ == "__main__":
    main()
