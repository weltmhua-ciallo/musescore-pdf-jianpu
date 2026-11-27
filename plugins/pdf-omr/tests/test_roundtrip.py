"""Independent fixtures for PDF/semantic comparison; no user score content."""
from pathlib import Path
import hashlib
import importlib.util
import json
import tempfile
import unittest
from unittest.mock import patch

from ethnic_omr.roundtrip import (
    _merge_staff_segments, compare_pdf_layout, compare_musicxml,
    compare_source_marks, create_roundtrip, musicxml_inventory, pdf_inventory,
)
from ethnic_omr.preprocess import staff_groups


def _xml(divisions=4, voice='1', extra=''):
    return f'''<?xml version="1.0"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Test</part-name></score-part></part-list>
<part id="P1"><measure number="1"><attributes><divisions>{divisions}</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
<direction><direction-type><dynamics><p/></dynamics></direction-type></direction>
<note><pitch><step>C</step><octave>4</octave></pitch><duration>{divisions}</duration><voice>{voice}</voice><type>quarter</type><notations><slur type="start" number="1"/></notations></note>
<note><chord/><pitch><step>E</step><octave>4</octave></pitch><duration>{divisions}</duration><voice>{voice}</voice><type>quarter</type></note>
<note><pitch><step>D</step><octave>4</octave></pitch><duration>{2*divisions}</duration><voice>{voice}</voice><type>half</type><notations><slur type="stop" number="1"/></notations></note>
<note><rest/><duration>{divisions}</duration><voice>{voice}</voice><type>quarter</type></note>
<backup><duration>{4*divisions}</duration></backup>
<note><pitch><step>G</step><octave>3</octave></pitch><duration>{4*divisions}</duration><voice>8</voice><type>whole</type></note>
</measure>{extra}</part></score-partwise>'''


class RoundtripSemanticTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def xml_inv(self,name,text):
        path=self.root/name
        path.write_text(text,encoding='utf-8')
        return musicxml_inventory(path)

    def test_divisions_and_voice_ids_do_not_cause_semantic_false_differences(self):
        a=self.xml_inv('input.musicxml',_xml(divisions=4,voice='1'))
        b=self.xml_inv('output.musicxml',_xml(divisions=12,voice='5').replace('<voice>8</voice>','<voice>6</voice>'))
        self.assertTrue(all(x['status']=='match' for x in compare_musicxml(a,b)))
        self.assertEqual(a['totals']['pitched_notes'],4)
        self.assertEqual(a['totals']['chord_tones'],1)

    def test_changed_pitch_and_removed_slur_localized_even_if_note_count_identical(self):
        a=self.xml_inv('a.xml',_xml())
        b=self.xml_inv('b.xml',_xml().replace('<step>D</step>','<step>F</step>').replace('<slur type="start" number="1"/>',''))
        self.assertEqual(a['totals']['pitched_notes'],b['totals']['pitched_notes'])
        checks={x['id']:x for x in compare_musicxml(a,b)}
        for identifier in ('native_note_events','native_notation_marks'):
            self.assertEqual(checks[identifier]['status'],'difference')
            self.assertEqual(checks[identifier]['locations'][0]['measure_index'],1)

    def test_changed_part_measure_inventory_disables_positional_claims(self):
        a=self.xml_inv('a.xml',_xml())
        b=self.xml_inv('b.xml',_xml(extra='<measure number="2"/>'))
        checks={x['id']:x for x in compare_musicxml(a,b)}
        self.assertEqual(checks['native_part_structure']['status'],'difference')
        self.assertEqual(checks['native_note_events']['status'],'unknown')
        self.assertEqual(compare_musicxml(None,b)[0]['status'],'unknown')

    def test_rest_multiplicity_and_absent_glyphs_do_not_claim_match(self):
        native=self.xml_inv('a.xml',_xml(extra='<measure number="2"><attributes><measure-style><multiple-rest>3</multiple-rest></measure-style></attributes></measure>'))
        source={'pages':[{'staves':[{'meters':[], 'dynamics':[], 'multiple_rests':[{'count':3},{'count':3}]}]}]}
        result={x['id']:x for x in compare_source_marks(source,native)}
        self.assertEqual(result['source_multirest_evidence']['status'],'difference')
        self.assertEqual(result['source_meter_evidence']['status'],'unknown')

    def test_create_roundtrip_exports_native_pdf_from_same_saved_score(self):
        pdf=self.root/'source.pdf'; pdf.write_bytes(b'%PDF-1.4\n')
        score=self.root/'source.musicxml'; score.write_text(_xml(),encoding='utf-8')
        destination=self.root/'new'
        original_hash=hashlib.sha256(score.read_bytes()).hexdigest()
        commands=[]
        def fake_run(command, log, timeout, env=None):
            commands.append(command)
            out=Path(command[2]); log.write_text('fake test converter')
            if out.suffix=='.mscz':out.write_bytes(b'editable')
            elif out.suffix=='.pdf':out.write_bytes(b'%PDF-1.4\n')
            elif out.suffix=='.musicxml':out.write_text(_xml(),encoding='utf-8')
        def fake_preview(pdf,folder,timeout,count):
            folder.mkdir(parents=True);out=folder/'page-1.png';out.write_bytes(b'preview');return [out]
        geometry={'page_count':1,'pages':[{'width':612,'height':792,'status':'unassessed','staves':[]}],'warnings':[]}
        with patch('ethnic_omr.roundtrip._run',side_effect=fake_run),patch('ethnic_omr.roundtrip.pdf_inventory',return_value=geometry),patch('ethnic_omr.roundtrip._preview',side_effect=fake_preview):
            report=create_roundtrip(pdf,score,destination,'fake-native-command')
            self.assertEqual(report['status'],'needs_review')
            self.assertFalse(report['may_claim_exact_match'])
            self.assertTrue(report['review_required'])
            self.assertEqual(Path(commands[0][-1]),score.resolve())
            self.assertEqual(Path(commands[1][-1]),(destination/'editable.mscz').resolve())
            self.assertEqual(Path(commands[2][-1]),(destination/'editable.mscz').resolve())
            for name in report['outputs'].values():self.assertTrue((destination/name).is_file())
            self.assertIn('previews/source/page-1.png',(destination/'comparison.html').read_text())
            self.assertEqual(json.loads((destination/'consistency.json').read_text())['status'],'needs_review')
            self.assertEqual(hashlib.sha256(score.read_bytes()).hexdigest(),original_hash)
            with self.assertRaises(FileExistsError):create_roundtrip(pdf,score,destination,'fake-native-command')
            # An existing native project is copied exactly, without re-importing XML.
            native=self.root/'edited.mscz';native.write_bytes(b'edited score bytes')
            copied=self.root/'edited-check'
            commands.clear()
            native_report=create_roundtrip(pdf,native,copied,'fake-native-command')
            self.assertEqual(len(commands),2)
            self.assertEqual((copied/'editable.mscz').read_bytes(),native.read_bytes())
            self.assertEqual({c['id']:c['status'] for c in native_report['checks']}['native_import'],'unknown')
            self.assertTrue(native_report['native_input'])


class RoundtripGeometryTests(unittest.TestCase):
    def test_layout_refinement_requires_fully_detected_and_explicit_source_rows(self):
        from ethnic_omr.roundtrip import _layout_distance, _can_refine_layout
        staff={'top':100,'left':40,'right':440,'gap':5}
        def inv(counts):
            return {'page_count':len(counts),'pages':[{'status':'vector_detected','staves':[staff]*n} for n in counts]}
        original,expanded=inv([2,1]),inv([2,1,1])
        self.assertEqual(_layout_distance(original,expanded),(1,1,1))
        self.assertEqual(_layout_distance(original,original),(0,0,0))
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'score.musicxml'
            p.write_text('<score-partwise><part><measure/><measure><print new-system="yes"/></measure><measure><print new-page="yes"/></measure></part></score-partwise>')
            self.assertTrue(_can_refine_layout(p,original,expanded,{'parts':[{'staves':1}]}))
            self.assertFalse(_can_refine_layout(p,original,expanded,{'parts':[{'staves':2}]}))
            self.assertFalse(_can_refine_layout(p,original,original,{'parts':[{'staves':1}]}))
            p.write_text('<score-partwise><part><measure/><measure/></part></score-partwise>')
            self.assertFalse(_can_refine_layout(p,original,expanded,{'parts':[{'staves':1}]}))

    def test_native_segmented_staff_recognized_without_merging_distant_lines(self):
        # Five touching per-measure strokes; a distant mark at the same height
        # cannot extend the staff or fabricate a second horizontal system.
        edges=[]
        for y in (100,105,110,115,120):
            for x0,x1 in ((40,120),(120.8,180),(180.7,260),(290,320)):
                edges.append({'orientation':'h','top':y,'bottom':y,'x0':x0,'x1':x1,'width':x1-x0})
        staves=staff_groups(_merge_staff_segments(edges,600),600)
        self.assertEqual(len(staves),1)
        self.assertEqual(staves[0]['left'],40)
        self.assertEqual(staves[0]['right'],260)

    def test_layout_different_counts_are_not_claimed_as_aligned(self):
        staff={'top':100,'left':40,'right':440,'gap':5,'barlines':[40,150,290,439,440]}
        def page(staves,status='vector_detected'):
            return {'status':status,'width':612,'height':792,'staves':staves}
        original={'page_count':1,'pages':[page([staff])]}
        other={'page_count':2,'pages':[page([staff]),page([staff])]}
        checks={x['id']:x for x in compare_pdf_layout(original,other)}
        self.assertEqual(checks['page_count']['status'],'difference')
        self.assertEqual(checks['printed_staff_total']['status'],'difference')
        self.assertEqual(checks['printed_barlines']['status'],'unknown')
        unknown={'page_count':1,'pages':[page([],'unassessed')]}
        self.assertEqual({x['id']:x['status'] for x in compare_pdf_layout(original,unknown)}['printed_staff_geometry'],'unknown')

    @unittest.skipUnless(importlib.util.find_spec('pdfplumber') and importlib.util.find_spec('reportlab'), 'optional PDF libraries unavailable')
    def test_vector_pdf_geometry_measured_from_independent_segmented_lines(self):
        from reportlab.pdfgen import canvas
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'score.pdf'
            c=canvas.Canvas(str(p),pagesize=(600,800))
            for y in (680,685,690,695,700):
                for x0,x1 in ((40,180),(180.5,320),(320.6,500)):
                    c.line(x0,y,x1,y)
            for x in (40,180,320,500):c.line(x,680,x,700)
            c.showPage(); c.save()
            a=pdf_inventory(p)
            self.assertEqual(a['page_count'],1)
            self.assertEqual(a['pages'][0]['status'],'vector_detected')
            self.assertEqual(len(a['pages'][0]['staves']),1)
            checks={x['id']:x for x in compare_pdf_layout(a,a)}
            self.assertEqual(checks['printed_barlines']['source'],[[3]])
            self.assertEqual(checks['printed_barlines']['status'],'match')


if __name__=='__main__':unittest.main()
