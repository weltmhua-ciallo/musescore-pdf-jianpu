#!/bin/bash
cd -- "$(dirname -- "$0")" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
if [ -f runtime-tools.txt ]; then
  IFS= read -r tools_path < runtime-tools.txt
  if [ -d "$tools_path" ]; then export PATH="$tools_path:$PATH"; fi
fi
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
python_bin="${ETHNIC_OMR_PYTHON:-/usr/bin/python3}"
if [ -z "${ETHNIC_OMR_PYTHON:-}" ] && [ -f runtime-python.txt ]; then
  IFS= read -r python_bin < runtime-python.txt
fi
if [ ! -x "$python_bin" ]; then
  echo "Python 运行环境不可用：$python_bin。请按 README 配置 runtime-python.txt。"
  exit 2
fi
"$python_bin" -m ethnic_omr.cli doctor
if [ "$?" -ne 0 ]; then
  echo '请先按 README.md 配置 Audiveris。曲谱尚未交给识别引擎。'
  read -r -p '按回车关闭…' ignored
  exit 2
fi
pdf_path=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "选择要在本机识别的 PDF 五线谱" of type {"com.adobe.pdf"})') || exit 0
"$python_bin" -m ethnic_omr.cli convert "$pdf_path" --output "$HOME/Documents/MuseScore4/OMR-runs" --roundtrip auto --reveal
result=$?
if [ "$result" -eq 0 ]; then
  echo '识别输出已保存。请打开 native-review/ 中的 editable.mscz 与对照报告；若原生导出未完成，可从 MusicXML 导入 MuseScore。'
else
  echo '本次识别未完成。请查看上方错误及运行目录中的日志。'
fi
read -r -p '按回车关闭…' ignored
exit "$result"
