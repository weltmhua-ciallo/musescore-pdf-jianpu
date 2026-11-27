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
result=$?
read -r -p '按回车关闭…' ignored
exit "$result"
