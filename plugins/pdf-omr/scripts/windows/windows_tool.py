"""Windows entry point installed alongside the local OMR runtime."""
import os
import subprocess
import sys
from pathlib import Path

SUPPORT = Path(__file__).resolve().parent


def documents_dir():
    import winreg

    key_name = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_name) as key:
            path, _ = winreg.QueryValueEx(key, "Personal")
            return Path(os.path.expandvars(path))
    except OSError:
        return Path.home() / "Documents"


def run_cli(arguments):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SUPPORT / "src")
    tools_file = SUPPORT / "runtime-tools.txt"
    if tools_file.exists():
        tools_dir = tools_file.read_text(encoding="utf-8-sig").strip()
        if Path(tools_dir).is_dir() and tools_dir:
            env["PATH"] = tools_dir + os.pathsep + env.get("PATH", "")
    return subprocess.run([sys.executable, "-m", "ethnic_omr.cli", *arguments],
                          cwd=SUPPORT, env=env).returncode


def choose_files(review):
    import tkinter as tk
    from tkinter import filedialog

    window = tk.Tk()
    window.withdraw()
    try:
        pdf = filedialog.askopenfilename(parent=window, title="选择原始五线谱 PDF",
                                         filetypes=[("PDF 乐谱", "*.pdf")])
        if not pdf:
            return []
        if not review:
            return [pdf]
        score = filedialog.askopenfilename(parent=window, title="选择已校订的 MuseScore 工程或 MusicXML",
                                           filetypes=[("乐谱", "*.mscz *.mscx *.musicxml *.xml")])
        return [pdf, score] if score else []
    finally:
        window.destroy()


def run(action):
    if action == "CheckEnvironment":
        return run_cli(["doctor"])
    if action not in ("ScanPDF", "ReviewPDF"):
        raise ValueError("未知的插件操作。")
    review = action == "ReviewPDF"
    if not review:
        status = run_cli(["doctor"])
        if status:
            return status
    selected = choose_files(review)
    if not selected:
        return 0
    output = documents_dir() / "MuseScore4" / "OMR-runs"
    arguments = ["compare" if review else "convert", *selected, "--output", str(output), "--reveal"]
    return run_cli(arguments)


if __name__ == "__main__":
    try:
        status = run(sys.argv[1])
    except ImportError:
        print("文件选择器需要 Tcl/Tk，请用 Python 安装程序启用 Tcl/Tk 后重试。", file=sys.stderr)
        status = 2
    except (OSError, ValueError, IndexError) as exc:
        print("启动失败：" + str(exc), file=sys.stderr)
        status = 2
    sys.exit(status)
