"""用同一账号的课程目录与下载许可生成一个包含清单的 ZIP。"""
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


def make_archive(api, args):
    dest = Path(args.output).absolute()
    if dest.exists():
        raise CampusError("FILE_EXISTS", "目标文件已存在。", 6)
    courses = api.courses(args)
    if not args.all:
        courses = [c for c in courses if c["id"] == args.course_id]
        if not courses:
            raise invalid("该课程不在当前账号的课程目录中。")
    manifest = []
    files = 0
    with TemporaryDirectory(dir=dest.parent, prefix=".xjtu-archive-") as directory:
        temp = Path(directory)
        with ZipFile(temp / "archive.zip", "w", ZIP_STORED, allowZip64=True) as archive:
            for course in courses:
                activities = []
                manifest.append(dict(**course, activities=activities))
                for item in api.archive_activities(course["id"]):
                    aid = int(item["id"])
                    entry = dict(id=aid, type=item["type"], title=item["title"], files=[])
                    activities.append(entry)
                    if item["type"] == "lesson":
                        resources = [dict(**t, name=t["label"] + (".mp4" if t["media_type"] == "video/mp4" else ".y4m" if t["media_type"] == "video/x-yuv4mpeg" else ".video"))
                                     for t in api.tracks(SimpleNamespace(lesson_id=aid))]
                    elif item["type"] in {"material", "homework"}:
                        resources = api.archive_uploads(aid)
                    else:
                        entry["status"] = "metadata_only"
                        continue
                    for resource in resources:
                        rid = int(resource["id"])
                        if not resource["allow_download"]:
                            entry["files"].append(dict(id=rid, name=resource["name"], status="restricted"))
                            continue
                        part = temp / "resource"
                        if item["type"] == "lesson":
                            api.recording(SimpleNamespace(lesson_id=aid, track_id=rid, output=part))
                        else:
                            api.archive_download(resource, part)
                        member = f'courses/{int(course["id"])}/{aid}/{rid}-{filename(resource["name"])}'
                        archive.write(part, member)
                        entry["files"].append(dict(id=rid, path=member, bytes=part.stat().st_size, status="saved"))
                        files += 1
                        part.unlink()
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        size = (temp / "archive.zip").stat().st_size
        publish_new(temp / "archive.zip", dest)
    return dict(path=str(dest), bytes=size, courses=len(courses), files=files)

