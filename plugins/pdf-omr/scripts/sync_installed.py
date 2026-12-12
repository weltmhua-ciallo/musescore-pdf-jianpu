"""Copy only owned runtime files; preserve all settings, scores and other plugins."""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


PLATFORM = "Windows" if sys.platform == "win32" else "macOS"


def runtime_files(platform):
    support = "EthnicOmrSupport/"
    yield ROOT / "musescore-legacy-plugin/EthnicOmrReview.qml", "EthnicOmrReview.qml"
    for module in ("__init__", "barcounts", "cli", "courtesy_recovery", "ensemble", "instrument_labels", "musicxml",
                   "octave_recovery", "preprocess", "reconcile", "rhythm_recovery", "roundtrip", "symbols"):
        name = f"src/ethnic_omr/{module}.py"
        yield ROOT / name, support + name
    for name in ("README.md", "templates/chinese-orchestra.json"):
        yield ROOT / name, support + name
    windows = ROOT / "scripts/windows"
    settings = windows if platform == "Windows" else ROOT
    yield settings / "settings.example.json", support + "settings.example.json"
    for tool in ("ScanPDF", "ReviewPDF", "CheckEnvironment"):
        if platform == "Windows":
            yield windows / "Launch.cmd", support + tool + ".cmd"
        else:
            yield ROOT / "scripts" / (tool + ".command"), support + tool + ".command"
    if platform == "Windows":
        for name in ("windows_tool.py", "Windows安装说明.txt"):
            yield windows / name, support + name
    else:
        yield ROOT / "scripts" / "ReadPartLabels.swift", support + "ReadPartLabels.swift"


def runtime_bytes(source):
    data = source.read_bytes()
    if source.suffix == ".cmd":
        return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return data


def sync(destination, platform=PLATFORM):
    files = list(runtime_files(platform))
    for source, name in files:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        data = runtime_bytes(source)
        target.write_bytes(data)
        if target.suffix == ".command":
            target.chmod(0o755)
        if target.read_bytes() != data:
            raise RuntimeError("同步校验失败：" + str(target))
    print(f"已同步并校验 {len(files)} 个文件：{destination}。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--destination", type=Path, default=Path.home() / "Documents/MuseScore4/Plugins")
    parser.add_argument("--platform", choices=("macOS", "Windows"), default=PLATFORM)
    args = parser.parse_args()
    sync(args.destination, args.platform)
