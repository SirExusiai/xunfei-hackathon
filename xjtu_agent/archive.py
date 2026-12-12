"""用同一账号的课程目录与下载许可生成一个包含清单的 ZIP。"""

import hashlib
from datetime import datetime
import os
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZipFile, ZIP_STORED

from .core import CampusError, invalid
from .exports import publish_new


def filename(name):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name)).strip(" .")[:100]
    return value or "file"


def _resources(api, item, args, entry):
    kind, aid = item["type"], int(item["id"])
    if args.materials_only and kind != "material" or args.skip_video and kind == "lesson":
        entry["status"] = "skipped"
        return []
    if kind == "lesson":
        suffix = {"video/mp4": ".mp4", "video/x-yuv4mpeg": ".y4m"}
        return [
            dict(t, name=t["label"] + suffix.get(t["media_type"], ".video"))
            for t in api.tracks(SimpleNamespace(lesson_id=aid))
        ]
    if kind in {"material", "homework"}:
        return api.archive_uploads(aid)
    entry["status"] = "metadata_only"
    return []


def _plan(api, args):
    args.refresh = True  # Recheck course visibility before reusing files.
    progress = getattr(args, "transfer", None)
    if progress:
        progress.start_scan()
    courses = api.courses(args)
    if not args.all:
        courses = [c for c in courses if c["id"] == args.course_id]
        if not courses:
            raise invalid("该课程不在当前账号的课程目录中。")
    manifest, downloads = [], []
    known = unknown = skipped = checked = 0
    for course in courses:
        if progress:
            progress.update("scanning")
        activities = []
        manifest.append(dict(course, activities=activities))
        for item in api.archive_activities(course["id"]):
            aid = int(item["id"])
            entry = dict(id=aid, type=item["type"], title=item["title"], files=[])
            activities.append(entry)
            for resource in _resources(api, item, args, entry):
                rid = int(resource["id"])
                name = resource["name"]
                size = resource.get("size")
                size = int(size) if str(size).isdecimal() else None
                row = dict(id=rid, name=name, size=size)
                entry["files"].append(row)
                if not resource["allow_download"]:
                    row["status"] = "restricted"
                elif args.skip_video and Path(name).suffix.lower() in VIDEO_SUFFIXES:
                    row["status"] = "skipped_video"
                elif args.max_bytes is not None and size is None:
                    row["status"] = "unknown_size"
                elif args.max_bytes is not None and known + size > args.max_bytes:
                    row["status"] = "over_limit"
                else:
                    row["status"] = "planned"
                    known += size or 0
                    unknown += int(size is None)
                    member = f"courses/{int(course['id'])}/{aid}/{rid}-{filename(name)}"
                    downloads.append((row, resource, aid, item["type"], member, item.get("updated_at")))
                    continue
                skipped += 1
            checked += 1
            if progress:
                progress.update("scanning", activities_checked=checked)
    return dict(
        courses=len(courses),
        files=len(downloads),
        known_bytes=known,
        unknown_sizes=unknown,
        skipped=skipped,
        manifest=manifest,
    ), downloads


VIDEO_SUFFIXES = {".mp4", ".m4v", ".mov", ".webm", ".avi", ".wmv", ".mkv", ".flv", ".mpg", ".mpeg", ".y4m"}


def _parts(api, args, dest):
    # Partition by destination, profile, identity, role and network without persisting account IDs.
    session = getattr(api, "session", None)
    scope = ["mock", args.profile]
    if session is not None:
        if not getattr(session, "identity", None) or session.identity == args.profile:
            raise CampusError("IDENTITY_UNKNOWN", "当前会话缺少可核验身份，请重新登录后使用 --resume。", 3)
        scope = [args.profile, session.identity, session.role, session.network]
    key = hashlib.sha256(json.dumps([str(dest), scope]).encode()).hexdigest()
    path = dest.parent / (".xjtu-parts-" + key)
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or (
        os.name != "nt" and (path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077)
    ):
        raise CampusError("STATE_ERROR", "恢复目录不安全，请使用私人导出目录。", 6)
    return path


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _completed(parts, key, size):
    for path in parts.glob(key + ".*"):
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
            continue
        if (size is None or path.stat().st_size == size) and path.suffix == "." + _digest(path):
            return path


def _revision_key(kind, member, row, updated_at):
    # A local checksum cannot detect a same-size replacement on LMS.
    if not isinstance(updated_at, str) or len(updated_at) <= 10:
        return None
    try:
        datetime.fromisoformat(updated_at)
    except ValueError:
        return None
    return hashlib.sha256(json.dumps([kind, member, row, updated_at]).encode()).hexdigest()


def make_archive(api, args):
    dest = Path(args.output).absolute() if args.output else None
    if not args.dry_run and (dest.exists() or dest.is_symlink()):
        raise CampusError("FILE_EXISTS", "目标文件已存在。", 6)
    plan, downloads = _plan(api, args)
    if args.dry_run:
        return plan

    progress = getattr(args, "transfer", None)
    if progress:
        progress.update("checking", files_total=plan["files"],
                        bytes_total=None if plan["unknown_sizes"] else plan["known_bytes"])
    parts = _parts(api, args, dest) if args.resume else None
    completed = []
    reused = 0
    with TemporaryDirectory(dir=dest.parent, prefix=".xjtu-archive-") as directory:
        temp = Path(directory)
        with ZipFile(temp / "archive.zip", "w", ZIP_STORED, allowZip64=True) as archive:
            for row, resource, aid, kind, member, updated_at in downloads:
                if progress:
                    progress.update("checking")
                key = _revision_key(kind, member, row, updated_at) if parts else None
                part = _completed(parts, key, row["size"]) if key else None
                if part:
                    reused += 1
                else:
                    part = temp / "resource"
                    limit = row["size"] if args.max_bytes is not None else None
                    if kind == "lesson":
                        api.recording(
                            SimpleNamespace(lesson_id=aid, track_id=row["id"], output=part, max_bytes=limit)
                        )
                    else:
                        api.archive_download(dict(resource, max_bytes=limit), part)
                    if row["size"] is not None and part.stat().st_size != row["size"]:
                        raise CampusError("UPSTREAM_FORMAT", "资源大小已变化，请重新预检。", 4)
                    if key:
                        if progress:
                            progress.update("checking")
                        saved = parts / (key + "." + _digest(part))
                        os.replace(part, saved)
                        part = saved
                if progress:
                    progress.update("packing")
                archive.write(part, member)
                row.update(status="saved", path=member, bytes=part.stat().st_size)
                if progress:
                    progress.complete_file(row["bytes"])
                if key:
                    completed.append(part)
                else:
                    part.unlink()
            if progress:
                progress.update("finalizing")
            archive.writestr("manifest.json", json.dumps(plan.pop("manifest"), ensure_ascii=False, indent=2))
        size = (temp / "archive.zip").stat().st_size
        publish_new(temp / "archive.zip", dest)
    if parts:
        try:
            for path in completed:
                path.unlink(missing_ok=True)
            parts.rmdir()
        except OSError:
            plan["parts_retained"] = True  # Keep unrelated or previously invalidated parts.
    return dict(plan, path=str(dest), bytes=size, reused_files=reused)
