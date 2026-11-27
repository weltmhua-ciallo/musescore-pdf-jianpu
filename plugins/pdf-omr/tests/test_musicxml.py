import json
from pathlib import Path
import unittest

from ethnic_omr.musicxml import validate_musicxml


ROOT = Path(__file__).resolve().parents[1]


class MusicXmlValidationTests(unittest.TestCase):
    def test_sample_is_structurally_valid(self):
        report = validate_musicxml(ROOT / "examples/mini-orchestra.musicxml", ROOT / "templates/chinese-orchestra.json")
        self.assertEqual(report["summary"]["errors"], 0)
        self.assertEqual(report["parts"]["P1"]["canonical"], "高音笙")

    def test_report_is_json_serializable(self):
        report = validate_musicxml(ROOT / "examples/mini-orchestra.musicxml", ROOT / "templates/chinese-orchestra.json")
        json.dumps(report, ensure_ascii=False)

    def test_identifies_guzheng_harp_glissando_and_cross_staff(self):
        report = validate_musicxml(ROOT / "examples/features.musicxml", ROOT / "templates/chinese-orchestra.json")
        self.assertEqual(report["parts"]["P1"]["canonical"], "古筝")
        self.assertEqual(report["parts"]["P2"]["canonical"], "竖琴")
        self.assertTrue(any(event["type"] == "harp_glissando" for event in report["features"]))
        self.assertTrue(any(event["type"] == "cross_staff" for event in report["features"]))

class TimingRegressionTests(unittest.TestCase):
    def test_divisions_changes_do_not_change_meter_and_pickup_exempt(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'score.xml';p.write_text('''<score-partwise><part-list><score-part id="P1"><part-name>二胡</part-name></score-part></part-list><part id="P1"><measure number="0" implicit="yes"><attributes><divisions>4</divisions><time><beats>2</beats><beat-type>4</beat-type></time></attributes><note><rest/><duration>4</duration><voice>1</voice></note></measure><measure number="1"><attributes><divisions>12</divisions></attributes><note><rest/><duration>24</duration><voice>1</voice></note></measure></part></score-partwise>''')
            self.assertEqual(validate_musicxml(p,ROOT/'templates/chinese-orchestra.json')['summary']['errors'],0)

    def test_missing_initial_time_is_explicit(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'score.xml';p.write_text('<score-partwise><part-list><score-part id="P1"><part-name>二胡</part-name></score-part></part-list><part id="P1"><measure number="1"><note><rest/><duration>4</duration></note></measure></part></score-partwise>')
            self.assertTrue(any(x['code']=='MISSING_INITIAL_TIME' for x in validate_musicxml(p,ROOT/'templates/chinese-orchestra.json')['issues']))
