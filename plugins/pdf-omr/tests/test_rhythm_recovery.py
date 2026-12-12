"""Independent fixtures for Audiveris's false count-one multirest export."""
import importlib.util
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from ethnic_omr.rhythm_recovery import recover_merged_measures


HAS_PIL = importlib.util.find_spec('PIL') is not None


def make_book(path, visible=True, marker=True, extra=False):
    from PIL import Image, ImageDraw

    book = ET.fromstring('<book><score><page sheet-number="1" sheet-page-id="1"/></score></book>')
    sheet = ET.fromstring('<sheet><scale><interline main="10"/></scale><page id="1"><system/></page></sheet>')
    system = sheet.find('page/system')
    ET.SubElement(system, 'stack', {'id': '1', 'left': '30', 'right': '150',
                                     'expected': '1', 'duration': '1'})
    if marker:
        system[-1].set('special', 'MULTI_REST')
    ET.SubElement(system, 'stack', {'id': '1', 'left': '150', 'right': '270',
                                     'expected': '1', 'duration': '1'})
    if extra:
        ET.SubElement(system, 'stack', {'id': '2', 'left': '270', 'right': '350',
                                        'expected': '1', 'duration': '1', 'special': 'MULTI_REST'})
    bitmap = Image.new('L', (360, 220), 255)
    draw = ImageDraw.Draw(bitmap)
    for pid, top in ((1, 35), (2, 120)):
        part = ET.SubElement(system, 'part', {'id': str(pid)})
        staff = ET.SubElement(part, 'staff')
        lines = ET.SubElement(staff, 'lines')
        for y in range(top, top + 41, 10):
            line = ET.SubElement(lines, 'line')
            for x in ('30', '350'):
                ET.SubElement(line, 'point', {'x': x, 'y': str(y)})
            draw.line((30, y, 350, y), fill=0)
        if visible:
            draw.line((150, top, 150, top+40), fill=0, width=3)
        for x in (30, 270, 350):
            draw.line((x, top, x, top+40), fill=0, width=3)
    image = io.BytesIO()
    bitmap.save(image, format='PNG')
    with ZipFile(path, 'w') as archive:
        archive.writestr('book.xml', ET.tostring(book))
        archive.writestr('sheet#1/sheet#1.xml', ET.tostring(sheet))
        archive.writestr('sheet#1/BINARY.png', image.getvalue())


def make_musicxml(extra=False, count='1', hidden=True):
    root = ET.Element('score-partwise')
    for pid in ('P1', 'P2'):
        part = ET.SubElement(root, 'part', {'id': pid})
        first = ET.SubElement(part, 'measure', {'number': '1'})
        first.append(ET.fromstring(
            '<attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
        ))
        first.append(ET.fromstring(
            '<note default-x="7"><pitch><step>C</step><octave>4</octave></pitch>'
            '<duration>8</duration><voice>1</voice><type>whole</type></note>'
        ))
        marker = ET.fromstring('<attributes><measure-style><multiple-rest/></measure-style></attributes>')
        marker.find('measure-style/multiple-rest').text = count
        if pid == 'P2':
            first.append(ET.fromstring('<backup><duration>8</duration></backup>'))
        first.append(marker)
        rest = ET.fromstring('<note><rest measure="yes"/><duration>8</duration></note>')
        if hidden:
            rest.set('print-object', 'no')
        first.append(rest)
        second = ET.SubElement(part, 'measure', {'number': '1'})
        second.append(ET.fromstring(
            '<note default-x="7"><pitch><step>D</step><octave>4</octave></pitch>'
            '<duration>8</duration><voice>1</voice><type>whole</type></note>'
        ))
        if extra:
            genuine = ET.fromstring(
                '<measure number="2"><attributes><measure-style><multiple-rest>2</multiple-rest>'
                '</measure-style></attributes><note><rest measure="yes"/><duration>8</duration></note></measure>'
            )
            part.append(genuine)
    return ET.tostring(root)


@unittest.skipUnless(HAS_PIL, 'Pillow is needed for raster geometry evidence')
class RhythmRecoveryTests(unittest.TestCase):
    def test_removes_hidden_placeholders_without_moving_events_or_bars(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'score.omr'
            make_book(path)
            original = make_musicxml()
            data, audit = recover_merged_measures(original, path)
            before, after = map(ET.fromstring, (original, data))
            self.assertEqual(audit[0]['action'], 'repair_false_multirest')
            self.assertEqual(audit[0]['staves_verified'], 2)
            self.assertTrue(audit[0]['renumbered'])
            for left, right in zip(before.findall('part'), after.findall('part')):
                self.assertEqual([m.get('number') for m in right.findall('measure')], ['1', '2'])
                self.assertEqual([ET.tostring(n) for n in left.findall('measure/note') if n.find('pitch') is not None],
                                 [ET.tostring(n) for n in right.findall('measure/note')])
            self.assertFalse(after.findall('.//backup'))
            self.assertFalse(after.findall('.//multiple-rest'))
            self.assertEqual(recover_merged_measures(data, path), (data, []))

    def test_requires_physical_barline_and_count_one_invisible_rest(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'score.omr'
            for visible, marker, count, hidden in (
                (False, True, '1', True), (True, False, '1', True),
                (True, True, '2', True), (True, True, '1', False),
            ):
                with self.subTest(visible=visible, marker=marker, count=count, hidden=hidden):
                    make_book(path, visible=visible, marker=marker)
                    original = make_musicxml(count=count, hidden=hidden)
                    self.assertEqual(recover_merged_measures(original, path), (original, []))

    def test_retains_genuine_multi_rest_and_preserves_ambiguous_numbering(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'score.omr'
            make_book(path, extra=True)
            original = make_musicxml(extra=True)
            data, audit = recover_merged_measures(original, path)
            before, after = map(ET.fromstring, (original, data))
            self.assertFalse(audit[0]['renumbered'])
            for left, right in zip(before.findall('part'), after.findall('part')):
                self.assertEqual(ET.tostring(left.findall('measure')[2]), ET.tostring(right.findall('measure')[2]))
