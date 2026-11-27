"""Build an installable ZIP from owned files only; never include scans or settings."""
from pathlib import Path
import tempfile
import zipfile
from sync_installed import sync, ROOT, PLATFORM, runtime_files

with tempfile.TemporaryDirectory() as temp:
    staging = Path(temp)
    sync(staging)
    target = ROOT / ("ethnic-omr-musescore-plugin-Windows.zip" if PLATFORM == "Windows" else "ethnic-omr-musescore-plugin.qml.zip")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in sorted(staging.rglob("*")):
            if item.is_file():
                archive.write(item, item.relative_to(staging))
    with zipfile.ZipFile(target) as archive:
        assert archive.testzip() is None
        assert set(archive.namelist()) == {name for _, name in runtime_files(PLATFORM)}
    print("已构建并校验安装包：", target)
