"""比赛演示：默认离线回放；--agent 使用本机已登录的 Codex。"""
import argparse
from datetime import date, datetime, time, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
DEMO_DATE = "2026-12-11"
TZ = timezone(timedelta(hours=8))
QUESTION = "帮我制定下周复习计划，结合课表、考试和未完成作业，合理安排每天的复习时间。"


def query(words, env):
    print("$ xjtu --mock " + " ".join(words) + " --json", flush=True)
    process = subprocess.run([sys.executable, "-m", "xjtu_agent", "--mock", *words, "--json"],
                             cwd=ROOT, env=env, capture_output=True, encoding="utf-8")
    reply = json.loads(process.stdout)
    print(json.dumps(reply, ensure_ascii=False), flush=True)
    if process.returncode or not reply["ok"] or reply["meta"]["source"] != "mock":
        raise SystemExit("校园数据查询未完成。")
    return reply


def instant(day, value):
    return datetime.combine(day, time.fromisoformat(value), TZ)


def build_plan(start, classes, exams, assignments):
    """离线回放采用简单规则，在固定的候选时段中安排尚有余量的任务。"""
    busy, goals = {}, []
    uncertain = []
    for event in classes + exams:
        if not all(event.get(k) for k in ("date", "start", "end")):
            uncertain.append(event["course"] + " 时间待核实")
            if event.get("date"):
                day = date.fromisoformat(event["date"])
                busy.setdefault(day, []).append((instant(day, "00:00"), instant(day, "23:59")))
            continue
        day = date.fromisoformat(event["date"])
        busy.setdefault(day, []).append((instant(day, event["start"]), instant(day, event["end"])))
    for row in assignments:
        if row["status"] == "unknown":
            uncertain.append(row["title"] + " 提交状态待核实")
        elif row["status"] == "pending":
            if not row.get("due_at"):
                uncertain.append(row["title"] + " 截止时间待核实")
                continue
            deadline = datetime.fromisoformat(row["due_at"])
            goals.append([deadline if deadline.tzinfo else deadline.replace(tzinfo=TZ), "完成「" + row["title"] + "」", 2])
    for exam in exams:
        if not exam.get("date") or not exam.get("start"):
            continue
        deadline = instant(date.fromisoformat(exam["date"]), exam["start"])
        goals.append([deadline, exam["course"] + "专项复习", 3])
    goals.sort(key=lambda g: g[0])
    output = []
    cushion = timedelta(minutes=15)
    for offset in range(7):
        day = start + timedelta(days=offset)
        blocks = []
        for slot in ("09:00", "10:30", "14:00", "16:30", "19:00"):
            begin = instant(day, slot)
            end = begin + timedelta(hours=1)
            if any(begin < b + cushion and end > a - cushion for a, b in busy.get(day, [])):
                continue
            goal = next((g for g in goals if g[2] and end + cushion <= g[0]), None)
            if goal:
                blocks.append((begin, end, goal[1]))
                goal[2] -= 1
            if len(blocks) >= 2:
                break
        output.append((day, blocks))
    return output, [(title, hours) for _, title, hours in goals if hours], uncertain


def codex_message(executable, prompt, output, env, schema=None):
    command = [executable, "exec", "--ephemeral", "--sandbox", "read-only", "--output-last-message", str(output)]
    if schema:
        command += ["--output-schema", str(schema)]
    result = subprocess.run([*command, "-"], input=prompt.encode("utf-8"), cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if result.returncode or not output.is_file():
        raise SystemExit("Codex 调用失败，请检查本机 Codex 登录和模型连接；离线回放可用。")
    return output.read_text(encoding="utf-8").strip()


def agent_demo(env):
    executable = shutil.which("codex")
    if not executable:
        raise SystemExit("请先安装并登录 Codex，或省略 --agent 运行离线回放。")
    folder = ROOT / "skills/xjtu-campus"
    skill = "\n".join((folder / name).read_text(encoding="utf-8") for name in
                     ["SKILL.md", "references/commands.md", "references/workflows.md"])
    # The model selects argv. Only read-only demo tools can be dispatched.
    allowed = ["schedule today", "schedule tomorrow", "schedule week --next", "exams list",
               "lms courses", "lms assignments list", "lms assignments list --pending"]
    schema = {"type": "object", "properties": {
        "purpose": {"type": "string"},
        "commands": {"type": "array", "items": {"type": "string", "enum": allowed}}},
        "required": ["purpose", "commands"], "additionalProperties": False}
    with TemporaryDirectory(prefix="xjtu-agent-demo-") as tmp:
        path = Path(tmp)
        schema_file = path / "commands.schema.json"
        schema_file.write_text(json.dumps(schema), encoding="utf-8")
        prompt = (f"你是校园 Agent，演示日为 {DEMO_DATE}。用户问：{QUESTION}\n"
                  "从提供的原子工具中选择本任务所需的所有命令。只返回调用请求，宿主会添加 --mock --json 并执行。"
                  "本步无需打开终端或读文件。purpose 用一句中文说明查询目标。\n" + skill)
        print("Codex 正在根据用户问题选择查询…", flush=True)
        selection = json.loads(codex_message(executable, prompt, path / "commands.json", env, schema_file))
        calls = list(dict.fromkeys(selection["commands"]))
        required = {"schedule week --next", "exams list"}
        if (not required.issubset(calls) or not any(c.startswith("lms assignments list") for c in calls)
                or any(c not in allowed for c in calls)):
            raise SystemExit("Agent 所选查询未覆盖下周课表、考试和作业，演示未生成计划。")
        print("Codex：" + selection["purpose"], flush=True)
        results = {call: query(call.split(), env) for call in calls}
        prompt = (f"请回答原用户：{QUESTION}\n演示日 {DEMO_DATE}，上海时间。下面是你选定的调用及宿主"
                  "刚取得的 Mock JSON。直接结合它们生成七天复习计划，给出课程、考试、未交作业条数，"
                  "用具体时间段避开上课和考试，在截止前完成作业。仅需最终回答，无需执行工具。\n"
                  + json.dumps(results, ensure_ascii=False))
        print("\nCodex 正在整合查询结果…", flush=True)
        plan = codex_message(executable, prompt, path / "plan.md", env)
        if not plan:
            raise SystemExit("Codex 未返回复习计划。")
        print(plan)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", action="store_true", help="由 Codex 选择查询并根据真实 CLI 输出生成计划")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    env = dict(os.environ, XJTU_MOCK="1", XJTU_MOCK_DATE=DEMO_DATE, PYTHONUTF8="1")
    with TemporaryDirectory(prefix="xjtu-demo-state-") as state_dir:
        env["XJTU_STATE_DIR"] = state_dir
        return run_demo(args, env)


def run_demo(args, env):
    print(f"比赛演示日 {DEMO_DATE}（上海）\n用户：{QUESTION}", flush=True)
    if args.agent:
        return agent_demo(env)

    print("离线回放使用固定规则整合数据；现场 Agent 演示使用 --agent。")
    schedule = query(["schedule", "week", "--next"], env)
    exams = query(["exams", "list"], env)["data"]
    assignments = query(["lms", "assignments", "list"], env)["data"]
    start = date.fromisoformat(schedule["meta"]["start_date"])
    plan, gaps, uncertain = build_plan(start, schedule["data"], exams, assignments)
    print("\n考试与交付节点")
    for item in exams:
        if not all(item.get(k) for k in ("date", "start", "end")):
            continue
        print(f'  {item["date"]} {item["start"]}–{item["end"]}  {item["course"]}考试  {item["location"]}')
    for item in assignments:
        if item["status"] == "pending" and item.get("due_at"):
            print(f'  {item["due_at"][:16].replace("T", " ")} 前  {item["title"]}')
    print("\n七天安排（每块 60 分钟，每天至多两块，课前课后预留 15 分钟）")
    for day, blocks in plan:
        desc = "；".join(f"{a:%H:%M}–{b:%H:%M} {title}" for a, b, title in blocks)
        print(f"{day} 周{'一二三四五六日'[day.weekday()]}  {desc or '机动休息，整理本周笔记'}")
    for title, hours in gaps:
        print(f"未排入计划  {title}  还需 {hours} 小时")
    for item in uncertain:
        print("待核实  " + item)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
