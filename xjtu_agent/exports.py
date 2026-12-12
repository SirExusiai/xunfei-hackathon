"""写入用户明确指定的新文件。"""
import os
from pathlib import Path

from .core import CampusError


def publish_new(temp, path):
    try:
        if os.name == "nt":
            temp.rename(path)
        else:
            os.link(temp, path)
    except FileExistsError:
        raise CampusError("FILE_EXISTS", "目标文件已存在，请选择新的文件名。", 6) from None


def save_file(destination, chunks, *, expected_size=None, max_bytes=None):
    from tempfile import NamedTemporaryFile

    path = Path(destination)
    temp = None
    try:
        if path.exists():
            raise FileExistsError
        with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temp = Path(handle.name)
            for chunk in chunks:
                if max_bytes is not None and handle.tell() + len(chunk) > max_bytes:
                    raise CampusError("UPSTREAM_FORMAT", "下载超过预检字节上限，已停止归档。", 4)
                handle.write(chunk)
            size = handle.tell()
        if expected_size is not None and int(expected_size) >= 0 and size != int(expected_size):
            raise CampusError("UPSTREAM_FORMAT", "下载字节数与站点文件信息不符，请重新查询。", 4)
        publish_new(temp, path)
        return dict(path=str(path.absolute()), bytes=size)
    except FileExistsError:
        raise CampusError("FILE_EXISTS", "目标文件已存在，请选择新的文件名。", 6) from None
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def export_rooms(rows, args):
    from xml.etree import ElementTree as ET

    root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", width="820", height=str(84 + len(rows) * 28))
    ET.SubElement(root, "rect", width="100%", height="100%", fill="white")
    lines = [f"{args.date}　{args.campus}　第 {args.section}–{args.end_section} 节",
             f"排课空闲教室（{len(rows)} 间）"]
    lines.extend(f"{r['building']}　{r['room']}　座位 {r['capacity'] if r['capacity'] is not None else '未知'}" for r in rows)
    for idx, line in enumerate(lines):
        ET.SubElement(root, "text", x="18", y=str(28 + idx * 28), fill="#182b45").text = line
    return save_file(args.export_svg, [ET.tostring(root, encoding="utf-8", xml_declaration=True)])
