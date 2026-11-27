import QtQuick 2.9
import QtQuick.Controls 2.2
import QtQuick.Layouts 1.3
import MuseScore 3.0
import FileIO 3.0

MuseScore {
    id: root
    title: "简谱译谱台"
    menuPath: "Plugins.简谱译谱台"
    version: "1.9.1"
    description: "从当前乐谱生成可编辑、可打印的本地简谱；保留 MusicXML 中间文件。"
    categoryCode: "composing-arranging-tools"
    pluginType: "dialog"
    requiresScore: true
    width: 560
    height: 290
    FileIO { id: xmlFile }
    FileIO { id: templateFile; source: Qt.resolvedUrl("workbench.html") }
    FileIO { id: outputFile }
    property string lastOutput: ""
    // Dialog plugins in Studio 4 initialise through component construction.
    Timer { interval: 250; running: true; repeat: false; onTriggered: root.generate() }

    function localPath(value) {
        var s = String(value)
        if (s.indexOf("file://") === 0) {
            var path = s.substring(7)
            // A nonempty file URL authority identifies a network share.
            s = decodeURIComponent(path.charAt(0) === "/" ? path : "//" + path)
            if (/^\/[A-Za-z]:/.test(s)) s = s.substring(1)
        }
        return s
    }
    function generate() {
        try {
            if (!curScore) throw new Error("请先打开乐谱。")
            // Score.filePath is not exposed consistently by the Studio 4 API.
            // Use the writable user-installed plugin folder instead.
            var stem = "Jianpu-" + Date.now()
            var xmlUrl = Qt.resolvedUrl(stem + ".musicxml")
            var htmlUrl = Qt.resolvedUrl(stem + ".html")
            var xmlPath = localPath(xmlUrl)
            if (!writeScore(curScore, xmlPath, "musicxml")) throw new Error("MusicXML 导出失败，请检查乐谱目录的写入权限。")
            xmlFile.source = xmlPath
            var xml = xmlFile.read()
            if (!xml || xml.indexOf("score-partwise") < 0) throw new Error("没有读到有效的 MusicXML。")
            var template = templateFile.read()
            if (!template || template.indexOf("__SCORE_PAYLOAD__") < 0) throw new Error("找不到 workbench.html，请保持它与插件在同一文件夹。")
            // Escape '<' so score metadata can never terminate the script element.
            var payload = JSON.stringify(xml).replace(/</g, "\\u003c").replace(/\u2028/g, "\\u2028").replace(/\u2029/g, "\\u2029")
            outputFile.source = localPath(htmlUrl)
            if (!outputFile.write(template.replace("__SCORE_PAYLOAD__", function() { return payload }))) throw new Error("简谱文件保存失败。")
            lastOutput = localPath(htmlUrl)
            message.text = "已生成简谱和 MusicXML：\n" + lastOutput + "\n在简谱界面选择「自定义排版」可设置换行、换页和小节宽度。"
            Qt.openUrlExternally(htmlUrl)
        } catch (e) { message.text = String(e) }
    }
    ColumnLayout {
        anchors.fill: parent; anchors.margins: 20; spacing: 16
        Label { text: "简谱译谱台 · MuseScore 4"; font.pixelSize: 21 }
        Label { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: "读取当前乐谱，默认只显示原谱可见的谱表。\n生成本地编辑页，可切换声部；不修改原谱。" }
        Button { text: "生成简谱并打开编辑页"; onClicked: root.generate() }
        Label { id: message; Layout.fillWidth: true; Layout.fillHeight: true; wrapMode: Text.WordWrap; text: "PDF 扫描谱请先经 Audiveris 转为 MusicXML，再用 MuseScore 打开并校对。" }
    }
}
