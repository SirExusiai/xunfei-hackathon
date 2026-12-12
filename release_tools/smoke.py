"""Test the unpacked program from an unrelated directory, without a campus account."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def check(executable, *, skill_root=None):
    from xjtu_agent import __version__, store

    executable = Path(executable).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="xjtu-release-") as temp:
        state = Path(temp) / "state"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("XJTU_", "PYTHON", "PLAYWRIGHT_"))}
        env.update(XJTU_STATE_DIR=str(state), XJTU_MOCK_DATE="2026-12-11")
        # Do not depend on any Python installation or working checkout at runtime.
        env["PATH"] = os.defpath if sys.platform != "win32" else str(Path(env["SYSTEMROOT"]) / "System32")

        def invoke(*args, code=0):
            proc = subprocess.run([str(executable), *args], cwd=temp, env=env,
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=90,
                                  encoding="utf-8", errors="replace")
            if proc.returncode != code:
                raise RuntimeError(f"{args}: exit {proc.returncode}\n{proc.stdout}\n{proc.stderr}")
            return proc.stdout

        def query(command, code=0):
            answer = json.loads(invoke(*command.split(), "--json", code=code))
            assert answer["ok"] == (code == 0), answer
            return answer

        assert __version__ in invoke("--version")
        if skill_root:
            skill_root = Path(skill_root).resolve(strict=True)
            instructions = (skill_root / "SKILL.md").read_text(encoding="utf-8")
            assert f"`scripts/xjtu/{executable.name}`" in instructions
            assert f"对应 CLI `{__version__}`" in instructions
            assert "<!-- xjtu-entry -->" not in instructions
            assert executable == skill_root / "scripts/xjtu" / executable.name
            assert (skill_root / "references/index.md").is_file()
        assert not (executable.parent / "skills").exists()
        browser = query("doctor --browser")["data"]
        assert browser["offline"] and browser["file_upload"] and not state.exists()
        print("Offline browser file test passed:", browser["browser"])
        assert query("schema lms assignments list")["data"]["path"] == ["lms", "assignments", "list"]
        assert query("lms progress --output course.zip")["data"]["state"] == "unknown"
        assert not state.exists()
        assert query("auth status")["data"]["session"] == "absent"
        assert query("exams list", 3)["error"]["code"] == "AUTH_REQUIRED"
        deps = query("--mock doctor")["data"]["dependencies"]
        assert all(deps.values()), deps
        assert query("--mock notices sources")["data"]
        assert len(query("--mock schedule week --next")["data"]) == 5
        agenda = query("--mock agenda --next-week --auto-login")["data"]
        assert (agenda["start_date"], agenda["end_date"]) == ("2026-12-14", "2026-12-20")
        assert agenda["coverage"]["schedule"]["in_range"] == 5
        assert query("evaluations list", 3)["error"]["auth_service"] == "qms"
        assert query("--mock lms assignments list --pending --course-id 102")["data"][0]["id"] == 201
        assert query("schedule week", 3)["error"]["auth_service"] == "attendance"
        (Path(temp) / "fixture.txt").write_bytes(b"offline only")
        upload = "--mock lms assignments submit 201 --file fixture.txt"
        assert query(upload + " --confirm", 2)["error"]["code"] == "CONFIRMATION_REQUIRED"
        preview = query(upload + " --preview")["meta"]["action"]["preview_id"]
        submitted = query(upload + " --confirm --preview-id " + preview)
        assert submitted["meta"]["action"]["status"] == "verified"
        assert query("--mock lms assignments show 201")["data"]["status"] == "submitted"
        assert query("--mock classrooms search --campus 兴庆校区 --section 3")["data"]
        assert query("--mock lms archive --all --dry-run --read-timeout 45")["data"]["courses"] == 3
        assert query("--mock library cancel --seat A02 --preview")["meta"]["action"]["status"] == "preview"
        # A blocked service forces the live imports and state decryption, then
        # fails before the first network request. No tokens or accounts involved.
        os.environ["XJTU_STATE_DIR"] = str(state)
        store.save("undergrad", dict(network="direct", blocked=["lms"], sites=[], cookies=[]))
        failure = query("lms courses --auto-login", 3)["error"]
        assert failure.get("login_blocked") is True
        assert failure["code"] == "AUTH_REQUIRED" and "--service lms" in failure["message"], failure
        print("Offline bundle checks passed:", executable.name, __version__, deps)


if __name__ == "__main__":
    check(sys.argv[1])
