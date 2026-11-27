import argparse
import csv
import importlib.util
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile
from contextlib import redirect_stdout

from ethnic_omr import cli
from ethnic_omr.musicxml import write_review_csv

ROOT = Path(__file__).resolve().parents[1]


def mxl(target, payload, member="score.musicxml"):
    with zipfile.ZipFile(target, "w") as z:
        z.writestr("META-INF/container.xml", '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="' + member + '"/></rootfiles></container>')
        z.writestr(member, payload)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="omr test 中文 ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.xml = (ROOT / "examples/mini-orchestra.musicxml").read_bytes()

    def test_mxl_rootfile_namespace_and_utf8(self):
        source = self.root / "示例.mxl"
        mxl(source, self.xml, "scores/总谱.musicxml")
        self.assertEqual(cli.musicxml_bytes(source), self.xml)

    def test_mxl_no_traversal_or_oversized_members(self):
        source = self.root / "bad.mxl"
        mxl(source, self.xml, "../escape.xml")
        with self.assertRaisesRegex(ValueError, "不安全"):
            cli.musicxml_bytes(source)
        mxl(source, self.xml)
        with patch.object(cli, "MAX_XML", 50):
            with self.assertRaisesRegex(ValueError, "64 MB"):
                cli.musicxml_bytes(source)
        self.assertFalse((self.root.parent / "escape.xml").exists())

    def test_non_score_xml_rejected(self):
        p = self.root / "junk.xml"
        p.write_text("<configuration/>")
        with self.assertRaisesRegex(ValueError, "score-partwise"):
            cli.musicxml_bytes(p)

    def engine(self, body):
        path = self.root / "fake engine.py"
        path.write_text(body)
        return shlex.join([sys.executable, str(path)])

    def arguments(self, command):
        p = self.root / "input 中文 ; literal.pdf"
        p.write_bytes(b"%PDF-1.4\nIndependent pipeline fixture, not a recognition test.")
        return argparse.Namespace(pdf=p, output=self.root / "runs", dpi=400,
            omr_command=command, template=ROOT / "templates/chinese-orchestra.json",
            render_pages=False, timeout=10, reveal=False)

    def test_real_subprocess_contract_multimovement_and_rerun(self):
        fixture = self.root / "movement.mxl"
        mxl(fixture, self.xml)
        second = self.root / "second.mxl"
        mxl(second, (ROOT / "examples/features.musicxml").read_bytes())
        command = self.engine('''import sys, pathlib, shutil
args=sys.argv[1:]
assert args[:3]==['-batch','-export','-save']
assert args[-2]=='--'
out=pathlib.Path(args[args.index('-output')+1]); out.mkdir(exist_ok=True)
assert pathlib.Path(args[-1]).read_bytes().startswith(b'%PDF-')
shutil.copy2(sys.argv[0].replace('fake engine.py','movement.mxl'),out/'movement 1.mxl')
shutil.copy2(sys.argv[0].replace('fake engine.py','second.mxl'),out/'movement 2.mxl')
(out/'metadata.xml').write_text('<metadata/>')
''')
        args = self.arguments(command)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.convert(args), 0)
            self.assertEqual(cli.convert(args), 0)
        runs = list(args.output.iterdir())
        self.assertEqual(len(runs), 2)
        for run in runs:
            manifest = json.loads((run / "manifest.json").read_text())
            self.assertEqual(manifest["status"], "needs_review")
            self.assertEqual(len(manifest["outputs"]), 2)
            self.assertTrue((run / "source.pdf").exists())
            self.assertTrue((run / "audiveris.log").exists())
            for item in manifest["outputs"]:
                target = run / item["musicxml"]
                self.assertTrue(target.is_file())
                self.assertTrue(target.with_name("review-queue.csv").is_file())

    def test_failure_retains_manifest_and_log(self):
        args = self.arguments(self.engine("import sys\nprint('independent engine failure')\nsys.exit(7)"))
        with redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, "7"):
            cli.convert(args)
        run = next(args.output.iterdir())
        self.assertEqual(json.loads((run / "manifest.json").read_text())["status"], "failed")
        self.assertIn("engine failure", (run / "audiveris.log").read_text())

    def test_missing_output_is_failure(self):
        args = self.arguments(self.engine("pass"))
        with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "未产出"):
            cli.convert(args)
        self.assertEqual(json.loads(next(args.output.glob("*/manifest.json")).read_text())["status"], "failed")

    def test_doctor_keeps_startup_diagnostic_after_cleanup(self):
        command = self.engine("import sys\nprint('Missing runtime fixture')\nsys.exit(1)")
        captured = io.StringIO()
        with redirect_stdout(captured):
            self.assertEqual(cli.doctor(argparse.Namespace(omr_command=command)), 2)
        result = json.loads(captured.getvalue())
        self.assertFalse(result["ready_for_scan"])
        self.assertIn("Missing runtime fixture", result["audiveris"])

    def test_missing_engine_does_not_create_job(self):
        args = self.arguments("/does-not-exist/audiveris")
        with self.assertRaisesRegex(ValueError, "不存在"):
            cli.convert(args)
        self.assertFalse(args.output.exists())

    @unittest.skipUnless(os.name == "posix", "POSIX process groups")
    def test_timeout_stops_child_processes(self):
        marker = self.root / "child survived"
        child = "import time,pathlib;time.sleep(1);pathlib.Path(" + repr(str(marker)) + ").touch()"
        parent = "import subprocess,sys,time;subprocess.Popen([sys.executable,'-c'," + repr(child) + "]);time.sleep(20)"
        with self.assertRaises(subprocess.TimeoutExpired):
            cli.run_process([sys.executable, "-c", parent], self.root / "log", 0.3)
        time.sleep(1.2)
        self.assertFalse(marker.exists())

    def test_review_csv_uses_priority(self):
        p = self.root / "review.csv"
        write_review_csv({"issues": [{"severity": "error", "part": '笛,"一"', "code": "TEST"}]}, p)
        with p.open() as stream:
            row = list(csv.DictReader(stream))[0]
        self.assertEqual(row["priority"], "P0")
        self.assertEqual(row["part"], '笛,"一"')

    def test_review_queue_orders_source_and_xml_findings_together(self):
        path=self.root/'review.csv'
        items=[dict(code=c,severity=s) for c,s in [('SLUR_START_WITHOUT_STOP','error'),('INVALID_PITCH','error'),
               ('INVALID_KEY_SIGNATURE','info'),('TIE_STOP_WITHOUT_START','warning')]]
        write_review_csv({'issues':items},path,[dict(code='TIME_SIGNATURE_AMBIGUOUS',page=2,measure='4')])
        with path.open() as stream:
            rows=list(csv.DictReader(stream))
        self.assertEqual([i['stage'] for i in rows],['调号','拍号','音符','音符','表情记号'])
        self.assertEqual([i['priority'] for i in rows],['P2','P1','P0','P1','P0'])
        self.assertIn('原谱页=2',rows[1]['action'])

    def test_sync_preserves_settings_scores_other_plugins(self):
        spec = importlib.util.spec_from_file_location("sync_installed", ROOT / "scripts/sync_installed.py")
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        destination = self.root / "plugins"
        support = destination / "EthnicOmrSupport"
        support.mkdir(parents=True)
        for p in [support / "settings.json", support / "runtime-python.txt", support / "score.musicxml", destination / "other.qml"]:
            p.write_text("preserve")
        with redirect_stdout(io.StringIO()):
            module.sync(destination)
            module.sync(destination)
        for p in [support / "settings.json", support / "runtime-python.txt", support / "score.musicxml", destination / "other.qml"]:
            self.assertEqual(p.read_text(), "preserve")
        self.assertEqual((destination / "EthnicOmrReview.qml").read_bytes(), (ROOT / "musescore-legacy-plugin/EthnicOmrReview.qml").read_bytes())
        self.assertTrue(os.access(support / "ScanPDF.command", os.X_OK))

    def test_native_import_refuses_overwrite(self):
        target = self.root / "reviewed.mscz"; target.write_text("precious")
        args = argparse.Namespace(musicxml=self.root / "source.xml", output=target, musescore=None)
        with self.assertRaisesRegex(ValueError, "已存在"):
            cli.musescore_import(args)
        self.assertEqual(target.read_text(), "precious")

    def test_convert_single_export_runs_native_comparison_and_preserves_raw_export(self):
        fixture = self.root / "movement.mxl"
        mxl(fixture, self.xml)
        command = self.engine("""import sys, pathlib, shutil
args=sys.argv[1:]
out=pathlib.Path(args[args.index('-output')+1])
shutil.copy2(pathlib.Path(__file__).with_name('movement.mxl'),out/'movement.mxl')
""")
        args = self.arguments(command)
        args.roundtrip = "auto"; args.musescore = "fixture-mscore"
        with patch.object(cli, "create_roundtrip", return_value={"status": "needs_review"}) as native, redirect_stdout(io.StringIO()):
            self.assertEqual(cli.convert(args), 0)
        native.assert_called_once()
        run = next(args.output.iterdir())
        manifest = json.loads((run / "manifest.json").read_text())
        output = manifest["outputs"][0]
        self.assertEqual(output["roundtrip"]["status"], "needs_review")
        self.assertFalse(output["roundtrip"]["may_claim_exact_match"])
        self.assertTrue((run / output["source_alignment"]).exists())
        self.assertEqual((run / output["musicxml"]).with_name("engine-export.musicxml").read_bytes(), self.xml)

    def test_auto_roundtrip_failure_preserves_corrected_xml_and_failure_diagnostic(self):
        folder = self.root / "native-review"
        args = argparse.Namespace(roundtrip="auto", musescore="fixture-mscore")
        with patch.object(cli, "create_roundtrip", side_effect=RuntimeError("export fixture failed")), redirect_stdout(io.StringIO()):
            result = cli.export_comparison(self.root/"source.pdf", self.root/"score.musicxml", folder, args, None)
        self.assertEqual(result["status"], "incomplete")
        self.assertTrue(result["review_required"])
        self.assertFalse(result["may_claim_exact_match"])
        self.assertIn("export fixture failed", (folder/"roundtrip-failure.json").read_text())

    def test_compare_edited_native_score_does_not_modify_original_files(self):
        pdf = self.root / "source.pdf"; pdf.write_bytes(b"%PDF-1.4\nindependent fixture")
        score = self.root / "edited.mscz"; score.write_bytes(b"preserved native score")
        args = argparse.Namespace(pdf=pdf, score=score, output=self.root/"rechecks",
                                  musescore="fixture-mscore", reveal=False, roundtrip_timeout=12)
        with patch.object(cli, "create_roundtrip", return_value={"status":"needs_review"}) as native, redirect_stdout(io.StringIO()):
            self.assertEqual(cli.compare(args), 0)
        supplied_pdf, supplied_score, destination, executable = native.call_args.args
        self.assertEqual(supplied_score, score.resolve())
        self.assertEqual(supplied_pdf.read_bytes(), pdf.read_bytes())
        self.assertEqual(score.read_bytes(), b"preserved native score")
        self.assertEqual(executable, "fixture-mscore")
        self.assertEqual(native.call_args.kwargs["timeout"], 12)


if __name__ == "__main__":
    unittest.main()
