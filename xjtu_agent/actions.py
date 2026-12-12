"""Shared preview, confirmation and receipt protocol for campus operations."""
from pathlib import Path
import re

from . import action_cli, store
from .core import CampusError, invalid


# Review commands must be read-only. Only numeric activity IDs are interpolated.
CHECK = {
    "reserve": "library booking", "cancel_seat": "library booking", "library_manage": "library booking",
    "set_campus": "library campus", "evaluate": "evaluations list", "venue_cancel": "venues orders",
    "venue_book": "venues orders", "venue_pay": "venues orders", "recharge": "card transactions",
    "homework_submit": "lms assignments show",
}
IMPACT = {
    "reserve": "尝试预约目标座位。空位标记不保证当前开放预约。允许换座时将替换已有预约。",
    "cancel_seat": "释放当前座位，取消后可能暂时无法再次预约。",
    "set_campus": "修改本人图书馆校区，影响后续区域和座位查询。",
    "evaluate": "提交整份答卷，学校可能不允许再次修改。",
    "venue_cancel": "取消该场馆订单，退款情况须另行核对。",
    "homework_submit": "上传所列文件并提交作业，提交后可能无法撤回。",
}
EVIDENCE = {
    "reserve": "预约记录的区域及座位号匹配", "cancel_seat": "目标预约已无有效记录",
    "set_campus": "当前校区与目标一致", "evaluate": "目标问卷在已完成列表中",
    "venue_cancel": "指定订单状态为已取消", "homework_submit": "目标作业状态为已提交，未核对远端文件内容",
}
FOUND = {
    "order_found": "该场馆出现新订单，未核实付款或具体时段",
    "order_updated": "指定订单状态变化，未核实支付结果",
    "matching_transaction_found": "出现同额新充值流水，未核实付款来源",
}


def is_preview(args):
    return args.operation == "preview" or getattr(args, "preview", False)


def file_info(path):
    import hashlib

    path = Path(path)
    if not path.is_file():
        raise invalid("所选作业文件不存在或不是常规文件。")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return dict(name=path.name, bytes=path.stat().st_size, sha256=digest)


def review(args, target, private=None):
    """Called after read-only checks, at the last point before a write."""
    op = "evaluate" if args.operation == "preview" else args.operation
    preview = is_preview(args)
    bound = getattr(args, "preview_id", None)
    if op == "homework_submit" and (preview or bound):
        args.file_info = [file_info(p) for p in args.file]
        target = dict(target, files=args.file_info)
        private = [private, [str(Path(p).resolve()) for p in args.file]]
    nonce = store.preview_guard(
        args.profile or "demo", args.action_network, args.action_identity, private, target,
        not preview, operation=op, preview_id=bound, mock=args.action_mock,
        version=getattr(args, "action_version", None),
    )
    if preview:
        args.issued_preview = nonce
        if op == "evaluate":
            return target  # Keep the original per-question preview.
        return dict(status="preview", target=target, impact=IMPACT[op])
    args.write_started = True


def normalize_error(args, error):
    """A failed lookup after a write cannot prove that the write failed."""
    if error["code"] == "ACTION_UNVERIFIED":
        return
    known = {"ACCESS_DENIED", "INTERACTION_REQUIRED", "BROWSER_ERROR", "DEPENDENCY_MISSING",
             "INVALID_ARGUMENT", "PREVIEW_CHANGED"}
    if getattr(args, "waiting_for_record", False) or (
        getattr(args, "write_started", False) and error["code"] not in known
    ):
        error.update(code="ACTION_UNVERIFIED", message="办理后未能核对学校记录，请勿重复提交。")


def receipt(args, mock, data=None, error=None):
    if not args or args.operation not in action_cli.WRITES_AND_HANDOFFS | {"preview"}:
        return None
    op = "evaluate" if args.operation == "preview" else args.operation
    handoff = op in action_cli.HANDOFFS or (op == "homework_submit" and not args.file)
    check = CHECK[op]
    if op == "homework_submit":
        check += f" {args.assignment_id}"
    network = getattr(args, "action_network", args.network)
    options = " --mock" if mock else ""
    # Only use validated profile aliases, never account identifiers or session material.
    if args.profile and re.fullmatch(r"[\w-]{1,48}", args.profile):
        options += f" --profile={args.profile}"
    if network:
        options += f" --network {network}"
    result = dict(mode="handoff" if handoff else "direct", retryable=False, simulated=mock,
                  verify_command=f"xjtu{options} {check} --json")
    if error:
        if error == "ACTION_UNVERIFIED":
            result.update(status="unverified", next_step="先只读复查学校记录，结果不明时禁止重复提交。")
        elif error in {"CONFIRMATION_REQUIRED", "PREVIEW_CHANGED"}:
            result.update(status="requires_user_action", next_step="重新预览并请本人核对目标和内容。")
        elif error in {"AUTH_REQUIRED", "AUTH_EXPIRED", "WEBVPN_REQUIRED", "INTERACTION_REQUIRED"}:
            result.update(status="requires_user_action", next_step="请本人完成认证或校方验证，再核对记录。")
        else:
            result.update(status="failed", next_step="按错误提示核对，勿自动重试。")
        if op == "reserve" and error in {"ACTION_UNVERIFIED", "PREVIEW_CHANGED"}:
            result["next_step"] = "只可核对当前预约。即使复查为空，也不得自动重新预览、再次提交或换座。"
        elif op == "reserve" and error == "ACCESS_DENIED":
            result["next_step"] = "向用户说明提示和复查结果。不要自动再次预约或换座。"
    elif is_preview(args):
        result.update(status="preview", preview_id=args.issued_preview, expires_in_seconds=store.PREVIEW_TTL,
                      impact=IMPACT[op], profile=args.profile or "demo", network=network,
                      next_step="本人核对后使用相同参数及 --confirm --preview-id 预览编号，仅执行一次。")
    elif handoff:
        scope = FOUND.get(data.get("status"))
        if scope:
            result.update(status="record_found", evidence=scope, next_step="请本人核对具体订单、流水和支付凭证。")
        else:
            result.update(status="requires_user_action", next_step=data["instruction"])
    else:
        result.update(status="verified", evidence=EVIDENCE[op], next_step="无需重复提交。")
    return result
