# MuseScore 4 五线谱识别与简谱排版

两个可独立使用的本地插件，也可以接力完成从印刷五线谱 PDF 到简谱 PDF 的转换。扫描得到的乐谱可在 MuseScore 中校订，简谱可在浏览器中编辑、排版和打印。

| 插件 | 输入 | 主要输出 |
| --- | --- | --- |
| 五线谱 PDF 识别 0.9.4 | 印刷五线谱 PDF | MusicXML、可编辑的 MuseScore 工程、原谱与导出谱的对照报告 |
| 简谱译谱台 1.9.1 | 已打开的 MuseScore 乐谱，或本地 MusicXML | 可编辑的简谱 HTML 和打印用 PDF |

## 安装到 Windows

在 Releases 下载文件名以 `-Windows.zip` 结尾的合辑。选择「全部解压缩」，将 `EthnicOmrReview.qml`、`EthnicOmrSupport` 和 `JianpuStudio` 一起复制到 MuseScore 偏好设置中显示的插件目录，然后在「管理插件」启用两项插件。默认目录是「文档\MuseScore4\Plugins」。

安装包内的 `EthnicOmrSupport/Windows安装说明.txt` 提供扫描引擎配置、环境检查和示例试用步骤。简谱插件可独立使用。开发者可运行 `python scripts/build_release.py --platform Windows` 生成同样的安装包。[Windows 安装与试用](plugins/pdf-omr/scripts/windows/Windows安装说明.txt)

## 安装到 macOS

1. 使用双插件 ZIP，或从仓库根目录运行下列命令生成安装包。打包只需要 Python 3.9 或更新版本。

   ```sh
   python3 scripts/build_release.py
   ```

2. 在 MuseScore 的偏好设置中查看「文件夹 → 插件」。将 ZIP 解压到该插件目录，确认 `EthnicOmrReview.qml`、`EthnicOmrSupport/`、`JianpuStudio/` 三项并列。已有旧版或校对稿时，可从仓库根目录使用下列命令合并更新。若插件目录设在别处，请替换目标路径。

   ```sh
   mkdir -p "$HOME/Documents/MuseScore4/Plugins"
   ditto -x -k dist/MuseScore4-PDF-0.9.4-Jianpu-1.9.1-macOS.zip "$HOME/Documents/MuseScore4/Plugins"
   ```

3. 在 MuseScore 插件管理中启用「五线谱 PDF 识别」和「简谱译谱台」。扫描插件使用 macOS 的本地文件选择器和终端，需要另装 Audiveris；简谱插件可单独使用。扫描环境及可选依赖见[识别插件说明](plugins/pdf-omr/README.md)。

## 试用

- **已有 PDF**　运行「五线谱 PDF 识别」，先检查识别环境，再选择「识别 PDF 并导出对照」。打开结果中的 `native-review/editable.mscz`，对照原谱校订调号、拍号、音高、时值和演奏记号。低清、手写及密集多声部谱面的识别结果尤其需要人工核对。
- **已有 MuseScore 工程**　打开总谱或分谱，运行「简谱译谱台」。展开「自定义排版」，点选小节设置换行、换页、小节宽度和行前留白。用「保存可编辑副本」保留修改，用「打印 / PDF」导出成品。[简谱插件说明](plugins/JianpuStudio/使用说明.md)
- **先看独立示例**　解压安装包后，在浏览器打开 `JianpuStudio/example-jianpu.html`。从源码试用时，打开 `plugins/JianpuStudio/workbench.html`，选择「打开本地 MusicXML」，载入同目录的 `example.musicxml`。

## 发布新版

1. 先更新并试用本机安装的插件，把这次可发布的源码和版本号同步到本仓库。在根目录运行 `python3 scripts/build_release.py --check-installed "$HOME/Documents/MuseScore4/Plugins"`，核对安装包与本机运行文件。决定发布本次更新后，在 GitHub Desktop 提交并点 **Push origin**。每次推送到 `main`，GitHub Actions 都会运行两套插件测试并校验双插件 ZIP。可以在此次运行的 **Artifacts → macos-plugins 或 windows-plugins** 先下载测试包。
2. 准备给用户更新时，打开仓库的 **Actions → 双插件测试与发布 → Run workflow**，选择 `main`，填写新的合辑版本号（例如 `v1.0.1`）。也可以从要发布的提交推送同名 Git 标签来启动同一流程。
3. 测试通过后，GitHub 自动创建标签和发布说明，将两个平台的 ZIP 加入 **Releases → Assets**，随后发布。ZIP 文件名取自两个插件各自的版本号。日常推送只执行测试和打包。

如果附件上传中断，在该次 Actions 运行中选择 **Re-run failed jobs**，流程会继续处理自己的草稿。版本标签指向其他提交时，请使用新版本号。流程使用 GitHub 自动提供的令牌，发布任务使用仓库内容写入权限。

## 开发与测试

PDF 识别源码、测试及小型示例位于 `plugins/pdf-omr/`。在该目录运行 `PYTHONPATH=src python3 -m unittest discover -s tests`。安装 `.[preprocess]` 可运行依赖 PDF 处理库的测试。简谱插件源码在 `plugins/JianpuStudio/`，在该目录使用 Node.js 运行 `npm install` 和 `npm test`。这些开发依赖只用于测试。

安装包从两套源码和指定示例重建，产物位于 `dist/`。单独分发随包字体时请一并保留对应许可。[第三方组件与字体](THIRD_PARTY.md)
