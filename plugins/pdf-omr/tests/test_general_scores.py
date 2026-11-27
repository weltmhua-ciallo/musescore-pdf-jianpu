import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from ethnic_omr.barcounts import measure_counts
from ethnic_omr.musicxml import validate_musicxml
from ethnic_omr.preprocess import mark_connected_staves
from ethnic_omr.reconcile import reconcile_source
from ethnic_omr.roundtrip import compare_musicxml, musicxml_inventory
from ethnic_omr.symbols import header_key, staff_pitch
from test_reconcile import mark, meter, source, staff


def glyph(code, x, y):
    return dict(code=code, x=x, end=x+4, y=y, full=True, name='Leland')


def piano_staves():
    rows = [staff([100, 150], right=150), staff([100, 150], top=100, right=150)]
    for row, clef, y in zip(rows, (0xe050, 0xe062), (3, 1)):
        row.update(system=1, symbols={'glyphs': [glyph(clef, 51, y)]}, meters=[meter(4, 4, 72)])
    return rows


PIANO = b"""<score-partwise><part-list><score-part id="k"><part-name>Prepared keyboard X</part-name></score-part></part-list>
<part id="k"><measure number="1"><attributes><staves>2</staves><clef number="1"><sign>G</sign><line>2</line></clef>
<clef number="2"><sign>F</sign><line>4</line></clef></attributes></measure><measure number="2"/></part></score-partwise>"""


class GeneralScoreTests(unittest.TestCase):
    def test_unknown_instruments_do_not_require_mapping(self):
        with tempfile.TemporaryDirectory() as folder:
            xml = Path(folder) / 'a.xml'
            xml.write_bytes(PIANO)
            report = validate_musicxml(xml)
            self.assertIsNone(report['template'])
            self.assertEqual(report['parts']['k']['canonical'], 'Prepared keyboard X')
            self.assertEqual(report['parts']['k']['staves'], 2)
            self.assertNotIn('UNKNOWN_PART', [i['code'] for i in report['issues']])

    def test_shared_bar_and_new_system(self):
        rows = [staff([], top=t) for t in (50, 80, 150)]
        edges = [dict(orientation='v', x0=x, top=50, bottom=100) for x in (50, 100, 200)]
        mark_connected_staves(rows, edges)
        self.assertEqual([s['system'] for s in rows], [1, 1, 2])
        self.assertEqual(rows[0]['barlines'], [50, 100, 200])
        self.assertEqual(rows[1]['barlines'], rows[0]['barlines'])

    def test_grand_staff_rest_group_counted_once(self):
        rows = piano_staves()
        for row in rows:
            row['multiple_rests'] = [mark(4, 105, 145)]
        report = measure_counts(PIANO, source(*rows))
        self.assertEqual(report['source_logical'], 5)
        self.assertEqual(report['source_rest_ranges'], [[2, 5]])
        self.assertEqual(report['status'], 'difference')
        rows[1]['multiple_rests'] = []
        self.assertIsNone(measure_counts(PIANO, source(*rows))['source_logical'])

    def test_missing_header_restored_only_with_matching_staff_evidence(self):
        rows = piano_staves()
        out, audit, report = reconcile_source(PIANO, source(*rows))
        self.assertEqual(ET.fromstring(out).findtext('.//time/beats'), '4')
        self.assertEqual(len(report['opening_staves']), 2)
        self.assertEqual({c['action'] for c in audit}, {'restore_ensemble_opening_key', 'restore_ensemble_opening_meter'})
        self.assertFalse(reconcile_source(out, source(*rows))[1])
        rows[1]['meters'] = [meter(3, 4, 72)]
        other, _, _ = reconcile_source(PIANO, source(*rows))
        self.assertIsNone(ET.fromstring(other).find('.//time'))
        rows[1]['symbols']['glyphs'] = [glyph(0xe05c, 51, 2)]
        out, audit, report = reconcile_source(PIANO, source(*rows))
        self.assertEqual(out, PIANO)
        self.assertFalse(audit)
        self.assertEqual(report['issues'][0]['code'], 'PRINTED_CLEF_REVIEW')

    def test_bass_alto_tenor_and_written_key(self):
        for clef, y, expected in [(('F', 4), 1, ('F', 0, 3)), (('C', 3), 2, ('C', 0, 4)),
                                  (('C', 4), 1, ('C', 0, 4)), (('G', 2), 3, ('G', 0, 4))]:
            self.assertEqual(staff_pitch(y, 0, clef), expected)
        bass = {'glyphs': [glyph(0xe062, 51, 1), glyph(0xe262, 58, 1)]}
        self.assertEqual(header_key(bass, 50, meter(4, 4, 67), 5, True, 100, ('F', 4)), 1)
        self.assertIsNone(header_key(bass, 50, meter(4, 4, 67), 5, True, 100, ('C', 3)))

    def test_percussion_and_transposition_survive_generic_review(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / 'a.xml'
            p.write_text('<score-partwise><part-list><score-part id="P"><part-name>Custom kit</part-name></score-part>'
                         '</part-list><part id="P"><measure number="1"><attributes><divisions>1</divisions>'
                         '<clef><sign>percussion</sign><line>2</line></clef></attributes><note><unpitched>'
                         '<display-step>D</display-step><display-octave>5</display-octave></unpitched>'
                         '<duration>1</duration><voice>1</voice><type>quarter</type></note></measure></part></score-partwise>')
            self.assertFalse(validate_musicxml(p)['summary']['errors'])
            self.assertEqual(musicxml_inventory(p)['totals']['unpitched_notes'], 1)
            original = PIANO.replace(b'<staves>', b'<transpose><chromatic>-2</chromatic></transpose><staves>')
            p.write_bytes(original)
            transposing = musicxml_inventory(p)
            p.write_bytes(PIANO)
            comparison = compare_musicxml(transposing, musicxml_inventory(p))
            self.assertEqual(next(c['status'] for c in comparison if c['id'] == 'native_attributes'), 'difference')
