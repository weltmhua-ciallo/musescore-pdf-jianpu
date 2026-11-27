// MuseScore Studio 4: local PDF workflow, no score uploads.
import QtQuick 2.9
import QtQuick.Controls 2.2
import QtQuick.Layouts 1.3
import MuseScore 3.0

MuseScore {
    id: root
    title: "五线谱 PDF 识别"
    menuPath: "Plugins.五线谱 PDF 识别.扫描与复核"
    version: "0.9.0"
    description: "本地 PDF 识别、可编辑 MuseScore 工程和原谱/导出 PDF 一致性复核。"
    categoryCode: "composing-arranging-tools"
    pluginType: "dialog"
    requiresScore: false
    width: 720
    height: 530

    function launch(tool) {
        var windows = Qt.platform.os === "windows"
        var name = tool === "guide" ? (windows ? "Windows安装说明.txt" : "README.md")
                                    : tool + (windows ? ".cmd" : ".command")
        var opened = Qt.openUrlExternally(Qt.resolvedUrl("EthnicOmrSupport/" + name))
        status.text = opened ? "已请求打开本地工具。识别在终端运行；完成后会打开结果文件夹。" : "请打开插件目录中的 EthnicOmrSupport，双击 " + name + "。"
    }
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 22
        spacing: 14
        Label { text: "PDF 五线谱识别与一致性复核 · 0.9.0"; font.pixelSize: 22 }
        Label {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            text: "选择独奏、键盘、合唱或合奏的五线谱 PDF。Audiveris 初读后，插件按调号 → 拍号 → 音符 → 表情记号校订，再用 MuseScore 生成可编辑工程和 PDF。"
        }
        RowLayout {
            Button { text: "识别 PDF 并导出对照"; onClicked: root.launch("ScanPDF") }
            Button { text: "校订后重新对照"; onClicked: root.launch("ReviewPDF") }
            Button { text: "检查识别环境"; onClicked: root.launch("CheckEnvironment") }
            Button { text: "使用说明"; onClicked: root.launch("guide") }
        }
        Label {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            text: "识别完成后：\n1. 在 score-XX/native-review/ 打开 editable.mscz（可编辑谱面），并查看 consistency.md、comparison.html 和原生 PDF。\n2. 对照原谱，用 MuseScore 校订漏音、节奏、调拍号、力度、休止与特殊演奏法。\n3. 保存校订后的工程，点击“校订后重新对照”分别选原 PDF 与 MSCZ，生成新报告和 PDF，无需再次识别。\n4. 需要简谱时打开校订工程，再运行“简谱译谱台”。"
        }
        Label {
            id: status
            Layout.fillWidth: true
            Layout.fillHeight: true
            wrapMode: Text.WordWrap
            text: "每次识别或复核使用独立目录。原始 PDF、引擎导出和校订审计均保留；不覆盖当前打开的乐谱。自动对照结果始终待人工确认。"
        }
    }
}
