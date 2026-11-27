# 第三方组件与字体

| 项目 | 本项目中的用途 | 许可或来源 |
| --- | --- | --- |
| Gentium Book 7.000 | 简谱显示、打印和离线字体 | SIL Open Font License 1.1。[随包许可](plugins/JianpuStudio/fonts/OFL.txt) · [字体来源清单](plugins/JianpuStudio/fonts/manifest.json) |
| Bodoni Moda | 演奏分谱的数字字体 | SIL Open Font License 1.1。[随包许可](plugins/JianpuStudio/fonts/BodoniModa-OFL.txt) · [字体来源](https://github.com/google/fonts/tree/main/ofl/bodonimoda) |
| Audiveris | 由扫描插件在本机启动的外部识谱引擎，需另行安装 | [Audiveris 项目](https://github.com/Audiveris/audiveris) |
| MuseScore Studio | 插件宿主及可编辑乐谱的排版、导出工具，需另行安装 | [MuseScore Studio 项目](https://github.com/musescore/MuseScore) |

扫描插件可选的 Python 依赖列于 [pyproject.toml](plugins/pdf-omr/pyproject.toml)，Poppler 用于本地 PDF 光栅化。简谱转换和排版的实现参考过 Music Translator for macOS 对排版结果进行测量及复核的思路。[参考项目](https://github.com/dingle2001/music-translator-macos)
