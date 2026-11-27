"""Build an installable ZIP from owned files only; never include scans or settings."""
from pathlib import Path
import tempfile
import zipfile
from sync_installed import sync, ROOT

with tempfile.TemporaryDirectory() as temp:
    staging = Path(temp)
    sync(staging)
    target = ROOT / "ethnic-omr-musescore-plugin.qml.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in sorted(staging.rglob("*")):
            if item.is_file():
                archive.write(item, item.relative_to(staging))
    with zipfile.ZipFile(target) as archive:
        assert archive.testzip() is None
        assert len(archive.namelist()) == 15
        assert "EthnicOmrSupport/src/ethnic_omr/barcounts.py" in archive.namelist()
        assert "EthnicOmrSupport/src/ethnic_omr/symbols.py" in archive.namelist()
        assert "EthnicOmrSupport/src/ethnic_omr/preprocess.py" in archive.namelist()
        assert "EthnicOmrSupport/src/ethnic_omr/reconcile.py" in archive.namelist()
        assert "EthnicOmrSupport/src/ethnic_omr/roundtrip.py" in archive.namelist()
        assert "EthnicOmrSupport/ReviewPDF.command" in archive.namelist()
    print("已构建并校验安装包：", target)
