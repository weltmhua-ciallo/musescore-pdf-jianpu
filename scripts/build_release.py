"""Build the macOS install archive from the two source plugins."""
import argparse
import hashlib
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OMR = ROOT / "plugins" / "pdf-omr"
JIANPU = ROOT / "plugins" / "JianpuStudio"


def release_files():
    entries = {}

    def include(source, target):
        entries[target] = source.read_bytes()

    include(OMR / "musescore-legacy-plugin/EthnicOmrReview.qml", "EthnicOmrReview.qml")
    for name in ("README.md", "settings.example.json", "templates/chinese-orchestra.json"):
        include(OMR / name, "EthnicOmrSupport/" + name)
    for name in ("ScanPDF", "ReviewPDF", "CheckEnvironment"):
        include(OMR / "scripts" / (name + ".command"), "EthnicOmrSupport/" + name + ".command")
    for module in ("__init__", "barcounts", "cli", "musicxml", "preprocess", "reconcile", "roundtrip", "symbols"):
        name = "src/ethnic_omr/" + module + ".py"
        include(OMR / name, "EthnicOmrSupport/" + name)
    for name in ("JianpuStudio4.qml", "workbench.html", "使用说明.md", "example.musicxml", "chord-layout.musicxml",
                 "fonts/OFL.txt", "fonts/BodoniModa-OFL.txt", "fonts/BodoniModa.ttf", "fonts/manifest.json"):
        include(JIANPU / name, "JianpuStudio/" + name)
    for face in ("Regular", "Bold", "Italic", "BoldItalic"):
        for ext in ("ttf", "woff2"):
            name = f"fonts/GentiumBook-{face}.{ext}"
            include(JIANPU / name, "JianpuStudio/" + name)

    template = (JIANPU / "workbench.html").read_text(encoding="utf-8")
    placeholder = "__SCORE_PAYLOAD__"
    if template.count(placeholder) != 1:
        raise ValueError("找不到唯一的示例数据插入位置")
    for stem, output in (("example", "example-jianpu"), ("chord-layout", "chord-layout")):
        xml = (JIANPU / (stem + ".musicxml")).read_text(encoding="utf-8")
        payload = json.dumps(xml, ensure_ascii=False).replace("<", r"\u003c")
        entries["JianpuStudio/" + output + ".html"] = template.replace(placeholder, payload).encode("utf-8")
    return entries


def plugin_version(qml):
    return re.search(r'^\s*version:\s*"([\d.]+)"', qml.decode("utf-8"), re.MULTILINE).group(1)


def verify_installed(entries, plugins_dir):
    # The distribution has its own public installation guides.
    guides = {"EthnicOmrSupport/README.md", "JianpuStudio/使用说明.md"}
    differences = []
    for name, data in entries.items():
        if name in guides:
            continue
        installed = plugins_dir / name
        if not installed.is_file() or installed.read_bytes() != data:
            differences.append(name)
    if differences:
        raise ValueError("发布源码与已安装插件不一致：\n" + "\n".join(differences))
    print(f"已校验本机插件的 {len(entries) - len(guides)} 个运行与示例文件。")


def build(installed_dir=None):
    entries = release_files()
    if installed_dir is not None:
        verify_installed(entries, installed_dir)
    scan = plugin_version(entries["EthnicOmrReview.qml"])
    jianpu = plugin_version(entries["JianpuStudio/JianpuStudio4.qml"])
    output = ROOT / "dist" / f"MuseScore4-PDF-{scan}-Jianpu-{jianpu}-macOS.zip"
    output.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".tmp", delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        with zipfile.ZipFile(temp, "w") as archive:
            for name, data in sorted(entries.items()):
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (0o100755 if name.endswith(".command") else 0o100644) << 16
                archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
        with zipfile.ZipFile(temp) as archive:
            if set(archive.namelist()) != set(entries) or archive.testzip():
                raise RuntimeError("安装包未通过完整性检查")
            for name, data in entries.items():
                if archive.read(name) != data:
                    raise RuntimeError(f"安装包校验失败 {name}")
        os.replace(temp, output)
    finally:
        temp.unlink(missing_ok=True)
    print(output.name, f"({len(entries)} files)")
    print("SHA-256", hashlib.sha256(output.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-installed", type=Path, metavar="PLUGINS",
                        help="打包前校验 MuseScore 插件目录内的运行文件及独立示例")
    build(parser.parse_args().check_installed)
