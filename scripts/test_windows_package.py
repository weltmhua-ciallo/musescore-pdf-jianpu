"""Exercise the extracted Windows distribution using only independent examples."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch
import zipfile


def check(archive_path):
    with tempfile.TemporaryDirectory(prefix="MuseScore Windows ") as temp:
        folder = Path(temp) / "乐谱 #1 & 2"
        with zipfile.ZipFile(archive_path) as archive:
            assert archive.testzip() is None
            names = set(archive.namelist())
            assert not any(name.endswith(".command") for name in names)
            for tool in ("ScanPDF", "ReviewPDF", "CheckEnvironment"):
                data = archive.read("EthnicOmrSupport/" + tool + ".cmd")
                assert b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")
            archive.extractall(folder)
        support = folder / "EthnicOmrSupport"
        spec = importlib.util.spec_from_file_location("windows_tool", support / "windows_tool.py")
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        example = folder / "JianpuStudio/example.musicxml"
        report = folder / "复核 #1.json"
        assert launcher.run_cli(["validate", str(example), "--report", str(report)]) == 0
        assert json.loads(report.read_text(encoding="utf-8"))["source"] == str(example.resolve())
        pdf = str(folder / "测试 & 练习 #1.pdf")
        score = str(folder / "校订稿.mscz")
        for action, files, command in (("ScanPDF", [pdf], "convert"), ("ReviewPDF", [pdf, score], "compare")):
            with patch.object(launcher, "choose_files", return_value=files), \
                 patch.object(launcher, "documents_dir", return_value=folder), \
                 patch.object(launcher, "run_cli", return_value=0) as cli:
                assert launcher.run(action) == 0
                assert cli.call_args.args[0] == [command, *files, "--output", str(folder / "MuseScore4/OMR-runs"), "--reveal"]
                calls = [call.args[0][0] for call in cli.call_args_list]
                assert calls == (["doctor", "convert"] if action == "ScanPDF" else ["compare"])
        with patch.object(launcher, "choose_files", return_value=[]), patch.object(launcher, "run_cli") as cli:
            assert launcher.run("ReviewPDF") == 0
            cli.assert_not_called()
        with patch.object(launcher, "run_cli", return_value=2), patch.object(launcher, "choose_files") as choose:
            assert launcher.run("ScanPDF") == 2
            choose.assert_not_called()
        if os.name == "nt":
            # Use the installed batch launcher and an isolated stand-in for Audiveris -help.
            assert launcher.documents_dir().is_absolute()
            config = support / "settings.json"
            config.write_text(json.dumps({"audiveris_command": [sys.executable, "-c",
                              "import sys; sys.exit(0 if sys.argv[1:] == ['-help'] else 9)"]}), encoding="utf-8-sig")
            env = dict(os.environ, ETHNIC_OMR_PYTHON=sys.executable)
            env.pop("AUDIVERIS_CMD", None)
            process = subprocess.run(["cmd.exe", "/d", "/c", "CheckEnvironment.cmd"], cwd=support,
                                     env=env, input=b"\r\n", capture_output=True, timeout=60)
            assert process.returncode == 0 and b'"ready_for_scan": true' in process.stdout, (process.stdout, process.stderr)
    print("Windows 安装包测试通过。")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
