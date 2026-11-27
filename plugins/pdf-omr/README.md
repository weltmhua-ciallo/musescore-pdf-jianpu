# 五线谱 PDF 识别 0.9.0

在 Windows 或 macOS 本地调用 Audiveris 读取印刷五线谱，输出 MusicXML，再由 MuseScore 4 排版导出可编辑工程及对照 PDF。可处理独奏、合唱、键盘及合奏等不同编制。对可定位的矢量 PDF，还可用原谱位置核对小节线、多小节休止、调拍号和部分音符。手写、低清扫描、复杂声部和特殊记谱需要逐项人工校订。

## Windows 配置

解压 Windows 合辑并按 [Windows 安装与试用](scripts/windows/Windows安装说明.txt) 配置。安装包内同一份指南位于 `EthnicOmrSupport/Windows安装说明.txt`，可由插件窗口的「使用说明」打开。

## macOS 配置

1. 安装 MuseScore Studio 4、Python 3.9 或更新版本，以及适合本机的 Audiveris。先确认 Audiveris 可以单独启动。[Audiveris 安装说明](https://audiveris.github.io/audiveris/_pages/tutorials/install/binaries/)
2. 在 MuseScore 插件目录中并列放置 `EthnicOmrReview.qml` 与 `EthnicOmrSupport/`。启用插件后选择「检查识别环境」。若引擎没有自动找到，将支持目录中的 `settings.example.json` 复制为 `settings.json`，把 `audiveris_command` 中的路径改成实际安装位置。命令有多个参数时按数组逐项填写。
3. 如需矢量谱面分析及逐页对照，安装 Poppler 和下列 Python 库。默认插件目录下可用以下命令配置独立的 Python 环境；若 MuseScore 使用自定义插件目录，请相应修改最后一行。

   ```sh
   python3 -m venv "$HOME/Library/Application Support/EthnicOmr/venv"
   "$HOME/Library/Application Support/EthnicOmr/venv/bin/python" -m pip install 'pdfplumber>=0.11,<0.12' 'pypdf>=5,<7' 'reportlab>=4,<5' 'Pillow>=10,<13'
   printf '%s\n' "$HOME/Library/Application Support/EthnicOmr/venv/bin/python" > "$HOME/Documents/MuseScore4/Plugins/EthnicOmrSupport/runtime-python.txt"
   ```

   如 `pdftoppm` 不在搜索路径内，将它所在的目录写入 `EthnicOmrSupport/runtime-tools.txt`。再次运行「检查识别环境」查看引擎、PDF 处理库及 MuseScore 的检测结果。

## 扫描与校订

运行「识别 PDF 并导出对照」，在文件选择器中选择原谱。每次运行会在 `~/Documents/MuseScore4/OMR-runs/` 下单独保存结果。先看各乐章 `score-XX/` 的复核清单及小节计数，再打开 `native-review/editable.mscz`，对照原谱检查调号、拍号、音高、时值和表情记号。如果原生导出未完成，可从保留的 MusicXML 继续校对。

校订并保存工程后，用「校订后重新对照」选取原 PDF 和工程。查看新的 `consistency.md` 和 `comparison.html`。自动比对报告可用于定位疑点，最终结果需由读谱者确认。要排成简谱，可在此时运行「简谱译谱台」。

## 从源码测试

在本插件的源码目录中运行以下命令。可选依赖见 `pyproject.toml`。

```sh
PYTHONPATH=src python3 -m unittest discover -s tests
PYTHONPATH=src python3 -m ethnic_omr.cli validate examples/mini-orchestra.musicxml --report runs/sample/validation.json
```
