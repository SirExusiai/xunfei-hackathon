"""Test the unpacked program from an unrelated directory, without a campus account."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def check(executable):
    from xjtu_agent import __version__, store

    executable = Path(executable).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="xjtu-release-") as temp:
        state = Path(temp) / "state"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("XJTU_", "PYTHON"))}
        env.update(XJTU_STATE_DIR=str(state), XJTU_MOCK_DATE="2026-12-11")
        # Do not depend on any Python installation or working checkout at runtime.
        env["PATH"] = os.defpath if sys.platform != "win32" else str(Path(env["SYSTEMROOT"]) / "System32")

        def invoke(*args, code=0):
            proc = subprocess.run([str(executable), *args], cwd=temp, env=env,
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=45,
                                  encoding="utf-8", errors="replace")
            if proc.returncode != code:
                raise RuntimeError(f"{args}: exit {proc.returncode}\n{proc.stdout}\n{proc.stderr}")
            return proc.stdout

        def query(command, code=0):
            answer = json.loads(invoke(*command.split(), "--json", code=code))
            assert answer["ok"] == (code == 0), answer
            return answer

        assert __version__ in invoke("--version")
        assert query("schema lms assignments list")["data"]["path"] == ["lms", "assignments", "list"]
        assert query("auth status")["data"]["session"] == "absent"
        assert query("exams list", 3)["error"]["code"] == "AUTH_REQUIRED"
        deps = query("--mock doctor")["data"]["dependencies"]
        assert all(deps.values()), deps
        assert query("--mock notices sources")["data"]
        assert len(query("--mock schedule week --next")["data"]) == 5
        assert query("--mock lms assignments list --pending --course-id 102")["data"][0]["id"] == 201
        assert query("--mock classrooms search --campus 兴庆校区 --section 3")["data"]
        assert query("--mock lms archive --all --dry-run")["data"]["courses"] == 3
        assert query("--mock library cancel --seat A02 --preview")["meta"]["action"]["status"] == "preview"
        # A blocked service forces the live imports and state decryption, then
        # fails before the first network request. No tokens or accounts involved.
        os.environ["XJTU_STATE_DIR"] = str(state)
        store.save("undergrad", dict(network="direct", blocked=["lms"], sites=[], cookies=[]))
        failure = query("lms courses", 3)["error"]
        assert failure["code"] == "AUTH_REQUIRED" and "--service lms" in failure["message"], failure
        print("Offline bundle checks passed:", executable.name, __version__, deps)


if __name__ == "__main__":
    check(sys.argv[1])
