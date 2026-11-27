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
pdf_path=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "选择对应的原始 PDF 五线谱" of type {"com.adobe.pdf"})') || exit 0
score_path=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "选择已经保存的 MuseScore 工程（.mscz）或 MusicXML")') || exit 0
"$python_bin" -m ethnic_omr.cli compare "$pdf_path" "$score_path" --output "$HOME/Documents/MuseScore4/OMR-runs" --reveal
result=$?
if [ "$result" -eq 0 ]; then
  echo '对照完成。请查看原生 PDF、consistency.md 和 comparison.html；原工程未改动。'
else
  echo '对照未完成，请查看终端提示及运行目录中的日志。'
fi
read -r -p '按回车关闭…' ignored
exit "$result"
