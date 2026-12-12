"""Independent examples for printed octave lines and conservative fallbacks."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from ethnic_omr.octave_recovery import (
    DashLine, Span, confirmed_spans, divisions_per_measure, recover_octave_shifts,
)


def fixture(folder, hook=True, tie=False, recognized=False):
    from PIL import Image, ImageDraw

    image = Image.new('L', (360, 220), 255)
    draw = ImageDraw.Draw(image)
    for y in range(100, 141, 10):
        draw.line((30,y,310,y), fill=0)
    for x in range(126, 253, 14):
        draw.line((x,70,x+7,70), fill=0, width=2)
    if hook:
        draw.line((259,70,259,78), fill=0)
    draw.ellipse((109,71,118,78), outline=0, width=2)
    draw.ellipse((108,77,119,84), outline=0, width=2)
    encoded = BytesIO()
    image.save(encoded, format='PNG')
    book = folder/'score.omr'
    sheet = ET.fromstring("""<sheet><scale><interline main="10"/></scale>
        <page id="1"><system id="1"><stack left="30" right="268">
        <slot x-offset="84" time-offset="0"/><slot x-offset="212" time-offset="1/2"/>
        </stack><stack left="268" right="310"><slot x-offset="17" time-offset="0"/></stack>
        <part id="1"><staff left="30" right="310" id="1"><lines/></staff></part>
        <sig><inters/></sig></system></page></sheet>""")
    lines = sheet.find('page/system/part/staff/lines')
    for y in range(100, 141, 10):
        ET.SubElement(ET.SubElement(lines, 'line'), 'point', y=str(y))
    if recognized:
        ET.SubElement(sheet.find('page/system/sig/inters'), 'octave-shift', staff='1')
    with ZipFile(book, 'w') as archive:
        archive.writestr('book.xml', """<book><sheet number="1"><page id="1"><system>
            <part logical-id="1"/></system></page></sheet>
            <score><page sheet-number="1" sheet-page-id="1"/></score></book>""")
        archive.writestr('sheet#1/sheet#1.xml', ET.tostring(sheet))
        archive.writestr('sheet#1/BINARY.png', encoded.getvalue())
    root = ET.fromstring("""<score-partwise><part id="P1">
        <measure number="1" width="238">
          <attributes><divisions>1</divisions><staves>2</staves></attributes>
          <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><staff>1</staff></note>
          <note><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><staff>1</staff></note>
          <backup><duration>4</duration></backup>
          <note><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><voice>5</voice><staff>2</staff></note>
        </measure>
        <measure number="2" width="42">
          <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><staff>1</staff></note>
        </measure>
        </part></score-partwise>""")
    if tie:
        notes = root.findall('part/measure/note')
        ET.SubElement(notes[1], 'tie', type='start')
        ET.SubElement(notes[-1], 'tie', type='stop')
    return book, ET.tostring(root)


class OctaveRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        try:
            import PIL
        except ImportError:
            self.skipTest('Pillow is an optional dependency')

    def run_fixture(self, *, recognized_text='8', **options):
        book, data = fixture(self.folder, **options)
        with patch('ethnic_omr.octave_recovery.label_reader', return_value=('vision', 'test')), \
             patch('ethnic_omr.octave_recovery.read_labels', side_effect=lambda reader, images, folder: [
                 {'file': name, 'text': recognized_text, 'confidence': 1.0} for name in images
             ]):
            out, audit = recover_octave_shifts(data, book, self.folder)
        return data, out, audit

    def test_confirmed_whole_measure_octava_changes_only_target_staff(self):
        _, out, audit = self.run_fixture()
        self.assertEqual(len(audit), 1)
        self.assertEqual((audit[0]['staff'], audit[0]['start_measure'], audit[0]['end_measure']), (1, '1', '1'))
        root = ET.fromstring(out)
        self.assertEqual([p.text for p in root.findall('.//pitch/octave')], ['6','6','3','5'])
        first, second = root.findall('part/measure')
        self.assertEqual(first.find('direction/direction-type/octave-shift').get('type'), 'down')
        self.assertEqual(second.find('direction/direction-type/octave-shift').get('type'), 'stop')
        self.assertEqual(first.findtext('direction/staff'), '1')

    def test_missing_hook_conflicting_digit_or_outgoing_tie_skip(self):
        for options in ({'hook':False}, {'recognized_text':'6'}, {'tie':True}, {'recognized':True}):
            with self.subTest(options=options):
                source, out, audit = self.run_fixture(**options)
                self.assertEqual(out, source)
                self.assertFalse(audit)

    def test_identical_glyph_can_confirm_adjacent_system(self):
        from PIL import Image, ImageDraw
        image = Image.new('L', (52,52), 255)
        draw = ImageDraw.Draw(image)
        draw.ellipse((19,12,32,27), outline=0, width=3)
        draw.ellipse((19,24,32,39), outline=0, width=3)
        first_path, second_path = self.folder/'a.png', self.folder/'b.png'
        image.save(first_path)
        image.save(second_path)
        first = Span('P1', 1, 0, 2, 1, 1, DashLine(100,200,90))
        second = Span('P1', 1, 3, 5, 1, 2, DashLine(100,200,190))
        images = {'a.png':(first_path,first), 'b.png':(second_path,second)}
        labels = [{'file':'a.png', 'text':'8', 'confidence': 1.0}]
        self.assertIn(second, confirmed_spans(images, labels))
        self.assertNotIn(second, confirmed_spans(images, labels+[
            {'file':'b.png', 'text':'6', 'confidence': 1.0}
        ]))

    def test_measure_with_midstream_divisions_is_not_reliably_mapped(self):
        root = ET.fromstring("""<part><measure><attributes><divisions>2</divisions></attributes>
            <note/><attributes><divisions>3</divisions></attributes></measure><measure/></part>""")
        self.assertEqual(divisions_per_measure(root.findall('measure')), [0,3])
