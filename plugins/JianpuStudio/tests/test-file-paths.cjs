const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const qml = fs.readFileSync(path.join(__dirname, '../JianpuStudio4.qml'), 'utf8');
const functions = qml.slice(qml.indexOf('    function localPath'), qml.indexOf('    ColumnLayout {'));
for (const [base, native] of [
    ['file:///C:/%E4%B9%90%E8%B0%B1%20%231%25/', 'C:/乐谱 #1%/'],
    ['file://server/share/My%20Scores/', '//server/share/My Scores/'],
    ['file:///Users/example/My%20Scores/', '/Users/example/My Scores/'],
]) {
    let written, opened;
    const context = {
        Date: { now: () => 123 }, curScore: {}, message: {}, lastOutput: '',
        Qt: { resolvedUrl: name => new URL(name, base).href, openUrlExternally: url => { opened = url; } },
        writeScore: (_, filename) => { written = filename; return true; },
        xmlFile: { read: () => '<score-partwise/>' }, templateFile: { read: () => '__SCORE_PAYLOAD__' },
        outputFile: { write: () => true },
    };
    vm.runInNewContext(functions + '\ngenerate()', context);
    assert.equal(written, native + 'Jianpu-123.musicxml');
    assert.equal(context.xmlFile.source, written);
    assert.equal(context.outputFile.source, native + 'Jianpu-123.html');
    assert.equal(opened, base + 'Jianpu-123.html');
}
console.log('PASS: Windows drive, network share and macOS output paths.');
