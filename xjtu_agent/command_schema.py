"""从同一棵 argparse 命令树生成静态说明，不加载账号或业务适配器。"""
import argparse

from . import __version__, action_cli, discovery
from .core import invalid
from .store import PREVIEW_TTL


# argparse 无法表示的跨参数条件。参数名与实际调用时一致。
RULES = {
    "assignments": [
        dict(kind="conflicts", option="--undated", with_any=["--due-from", "--due-to", "--overdue"]),
        dict(kind="conflicts", option="--unknown", with_any=["--pending", "--overdue"]),
        dict(kind="range", start="--due-from", end="--due-to", inclusive=True, timezone="Asia/Shanghai"),
        dict(kind="implies", option="--overdue", requires_status="pending"),
    ],
    "archive": [
        dict(kind="required_unless", option="--output", unless="--dry-run"),
        dict(kind="conflicts", option="--resume", with_any=["--dry-run"]),
    ],
    "auth_status": [dict(kind="conflicts", option="--all", with_any=["--check", "--service"])],
    "login": [
        dict(kind="conflicts", option="--gui", with_any=["--qr", "--env-file"]),
        dict(kind="requires", option="--fix-permissions", requires=["--env-file"]),
        dict(kind="forbidden_if", option="--qr", when={"--service": ["card", "venue", "fitness"]}),
        dict(kind="forbidden_if", option="--qr", when={"--service": ["library"], "--network": ["direct"]}),
    ],
    "forget": [dict(kind="forbidden", option="--network")],
    "recharge": [dict(kind="requires", option="--wait", requires=["--amount"])],
    "homework_submit": [
        dict(kind="requires_one", option="--file", options=["--confirm", "--preview"]),
        dict(kind="requires", option="--preview", requires=["--file"]),
        dict(kind="requires", option="--confirm", requires=["--file", "--preview-id"]),
    ],
    "evaluate": [dict(kind="prerequisite", command="evaluations preview", expires_in_seconds=PREVIEW_TTL)],
}
BOUNDS = {
    "read_timeout": (1, 600),
    "section": (1, 11), "end_section": (1, 11), "percent": (0, 100), "wait": (1, 900),
    "pages": (1, 30), "page_size": (1, 100), "interval": (30, None), "count": (1, None),
    "max_bytes": (1, None), "next": (1, 366),
}
LOCAL = {"schema", "status", "accounts", "use", "logout", "forget", "login", "clear_cache", "download_progress",
         "doctor", "floors", "auth_status", "subscriptions", "subscribe", "unsubscribe", "sources"}
LOCAL_WRITES = {"login", "use", "logout", "forget", "clear_cache", "subscribe", "unsubscribe",
                "refresh", "preview", "attachment", "recording", "archive", "poll", "watch"}


def policy(op):
    """Effects of the live command. Conditions refine the defaults for optional modes."""
    login = op not in LOCAL | action_cli.NEWS | discovery.PUBLIC | {"calendar", "recharge"}
    write = op in action_cli.DIRECT_WRITES
    result = dict(requires_login=login, writes_campus=write, requires_confirmation=write,
                  user_handoff=op in action_cli.HANDOFFS | {"homework_submit"},
                  writes_local=op in LOCAL_WRITES, external_delivery=op in {"poll", "watch"})
    conditions = {
        "classrooms": [{"when": {"--source": "public"}, "requires_login": False},
                       {"if_present": "--export-svg", "writes_local": True}],
        "agenda": [{"if_present": "--export-ics", "writes_local": True}],
        "archive": [{"if_present": "--dry-run", "writes_local": False}],
        "auth_status": [{"if_present": "--check", "requires_login": True}],
        "recharge": [{"if_present": "--wait", "requires_login": True}],
        "homework_submit": [{"if_present": "--file", "writes_campus": True,
                             "requires_confirmation": True, "user_handoff": False}],
    }
    if op in conditions:
        result["conditions"] = conditions[op]
    if op in action_cli.DIRECT_WRITES | {"homework_submit"}:
        result["preview"] = dict(command="evaluations preview" if op == "evaluate" else "--preview",
                                 confirm=["--confirm", "--preview-id"], expires_in_seconds=PREVIEW_TTL)
        if op != "evaluate":
            result.setdefault("conditions", []).append(
                dict(if_present="--preview", writes_campus=False, writes_local=True, requires_confirmation=False)
            )
    return result


def _name(action):
    return action.option_strings[-1] if action.option_strings else action.dest


def _parameter(action, op=None):
    kind = {int: "integer", float: "number"}.get(action.type, "string")
    if action.nargs == 0:
        kind = "boolean"
    item = dict(name=_name(action), positional=not action.option_strings,
                type=kind, required=action.required and action.nargs != "*",
                default=None if action.default == argparse.SUPPRESS else action.default,
                choices=list(action.choices) if action.choices is not None else None,
                repeatable=isinstance(action, argparse._AppendAction) or action.nargs in ("*", "+"),
                description=action.help or action.metavar or action.dest)
    dest = action.dest
    if dest in ("date", "due_from", "due_to", "since", "until"):
        item["format"] = "YYYY-MM-DD"
    elif dest == "month":
        item["format"] = "YYYY-MM"
    elif dest == "term":
        item["pattern"] = r"^[0-9]{4}-[0-9]{4}-[1-3]$"
        if op in {"courses", "assignments", "agenda", "today", "todo", "attendance_summary"}:
            item["special_values"] = ["current"]
    if kind in {"integer", "number"}:
        low, high = BOUNDS.get(dest, (1, None))
        if dest == "page" and op in discovery.PUBLIC:
            high = 500
        item["minimum"] = low
        if high is not None:
            item["maximum"] = high
    return item


def _children(parser):
    return next((a.choices for a in parser._actions if isinstance(a, argparse._SubParsersAction)), {})


def _tree(parser, path):
    entry = dict(path=path, description=parser.description)
    children = _children(parser)
    if children:
        entry["commands"] = [_tree(child, [*path, name]) for name, child in children.items()]
    else:
        entry["policy"] = policy(parser.get_default("operation"))
    return entry


def describe(root, tokens):
    path = " ".join(tokens).split()
    node = root
    for name in path:
        node = _children(node).get(name)
        if node is None:
            raise invalid("未识别的命令路径，请用 xjtu schema 查看命令树。")
    globals_ = [_parameter(a) for a in root._actions if a.dest in {"json", "mock", "profile", "network", "auto_login"}]
    data = dict(schema_version=1, cli_version=__version__, global_options=globals_,
                global_position="any_level", **_tree(node, path))
    if not _children(node):
        op = node.get_default("operation")
        data["parameters"] = [_parameter(a, op) for a in node._actions
                              if a.dest not in {"help", "profile", "network"}]
        rules = [dict(kind="exactly_one" if group.required else "at_most_one",
                      options=[_name(a) for a in group._group_actions])
                 for group in node._mutually_exclusive_groups]
        if op in {"records", "transactions"}:
            rules.append(dict(kind="range", start="--from", end="--to", inclusive=True))
        if op in {"classrooms", "study_space"}:
            rules.append(dict(kind="range", start="--section", end="--end-section", inclusive=True))
        if op == "evaluate":
            rules.append(dict(kind="required", option="--confirm"))
        elif op in action_cli.DIRECT_WRITES:
            rules.append(dict(kind="required_unless", option="--confirm", unless="--preview"))
        if op in action_cli.DIRECT_WRITES | {"homework_submit"}:
            rules.append(dict(kind="requires", option="--preview-id", requires=["--confirm"]))
        data["constraints"] = rules + RULES.get(op, [])
    return data


def format_description(data):
    def lines(node):
        if "commands" in node:
            for child in node["commands"]:
                yield from lines(child)
        else:
            yield f"xjtu {' '.join(node['path'])}  {node['description']}"
    result = list(lines(data))
    for param in data.get("parameters", []):
        result.append(f"  {param['name']}  {param['description']}")
    result.append("全局选项可放在任一级命令前后。加 --json 查看完整参数约束与办理要求。")
    return "\n".join(result)
