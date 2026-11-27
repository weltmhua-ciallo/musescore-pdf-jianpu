"""Copy only owned runtime files; preserve all settings, scores and other plugins."""
import argparse
import hashlib
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sync(destination):
    support = destination / "EthnicOmrSupport"
    files = [(ROOT / "musescore-legacy-plugin/EthnicOmrReview.qml", destination / "EthnicOmrReview.qml")]
    for folder in ("src", "templates"):
        files.extend((p, support / p.relative_to(ROOT)) for p in (ROOT / folder).rglob("*")
                     if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc")
    files.extend((ROOT / "scripts" / name, support / name)
                 for name in ("ScanPDF.command", "CheckEnvironment.command", "ReviewPDF.command"))
    files.append((ROOT / "README.md", support / "README.md"))
    files.append((ROOT / "settings.example.json", support / "settings.example.json"))
    for source, target in files:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        if target.suffix == ".command":
            target.chmod(0o755)
        if hashlib.sha256(source.read_bytes()).digest() != hashlib.sha256(target.read_bytes()).digest():
            raise RuntimeError("同步校验失败：" + str(target))
    print(f"已同步并校验 {len(files)} 个文件：{destination}；用户设置和结果保持不变。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--destination", type=Path, default=Path.home() / "Documents/MuseScore4/Plugins")
    sync(parser.parse_args().destination)
