from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from ethnic_omr.courtesy_recovery import recover_courtesy_clef_errors

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = ImageDraw = None


XML = b'''<score-partwise>
<part id="P1">
<measure number="1" width="171.5">
  <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
  <note><pitch><step>D</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
  <backup><duration>8</duration></backup>
  <note><rest measure="yes"/><duration>11</duration><voice>5</voice><staff>2</staff></note>
  <backup><duration>11</duration></backup>
  <forward><duration>7</duration><voice>6</voice><staff>2</staff></forward>
  <note default-x="147"><pitch><step>F</step><octave>2</octave></pitch><duration>4</duration><voice>6</voice><type>half</type><staff>2</staff></note>
  <note default-x="147"><chord/><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>6</voice><type>half</type><staff>2</staff></note>
  <barline location="right"><bar-style>light-light</bar-style></barline>
</measure>
<measure number="2"><print new-page="yes"/><note><rest measure="yes"/><duration>8</duration></note></measure>
</part>
<part id="P2">
<measure number="1">
  <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
  <note><rest measure="yes"/><duration>11</duration></note>
</measure>
<measure number="2"><print new-page="yes"/><note><rest measure="yes"/><duration>8</duration></note></measure>
</part>
</score-partwise>'''


def make_staff(part, staff_id, top):
    staff = ET.SubElement(part, 'staff', id=staff_id)
    ET.SubElement(ET.SubElement(staff, 'header'), 'clef').text = '21'
    lines = ET.SubElement(staff, 'lines')
    for y in range(top, top + 81, 20):
        line = ET.SubElement(lines, 'line')
        ET.SubElement(line, 'point', x='45', y=str(y))
        ET.SubElement(line, 'point', x='405', y=str(y))


def symbol(inters, tag, identifier, bounds, **attributes):
    element = ET.SubElement(inters, tag, id=identifier, staff='2', **attributes)
    ET.SubElement(element, 'bounds', **dict(zip(('x', 'y', 'w', 'h'), map(str, bounds))))


def make_sheet(next_sheet):
    sheet = ET.Element('sheet')
    system = ET.SubElement(ET.SubElement(sheet, 'page', id='1'), 'system')
    ET.SubElement(system, 'stack', expected='1', duration='1' if next_sheet else '11/8',
                  excess='0' if next_sheet else '3/8', left='50', right='393')
    part = ET.SubElement(system, 'part', id='1')
    make_staff(part, '1', 16)
    make_staff(part, '2', 140 if next_sheet else 120)
    measure = ET.SubElement(part, 'measure')
    other = ET.SubElement(system, 'part', id='2')
    ET.SubElement(other, 'measure')
    sig = ET.SubElement(system, 'sig')
    inters = ET.SubElement(sig, 'inters')
    symbol(inters, 'clef', '21', (60, 100, 54, 180),
           shape='G_CLEF_8VB' if next_sheet else 'F_CLEF')
    if not next_sheet:
        voice = ET.SubElement(measure, 'voice', id='6', excess='3/8')
        ET.SubElement(ET.SubElement(ET.SubElement(voice, 'slots'), 'entry'), 'value', chord='31', status='BEGIN')
        ET.SubElement(measure, 'voice', id='5', attrib={'measure-rest-chord': '32'})
        symbol(inters, 'head-chord', '31', (326, 139, 34, 91))
        symbol(inters, 'rest-chord', '32', (194, 149, 24, 10))
        symbol(inters, 'head', '33', (328, 142, 25, 22), shape='NOTEHEAD_VOID')
        symbol(inters, 'head', '34', (332, 205, 26, 22), shape='NOTEHEAD_VOID')
        relations = ET.SubElement(sig, 'relations')
        for target in ('33', '34'):
            ET.SubElement(ET.SubElement(relations, 'relation', source='31', target=target), 'containment')
    return ET.tostring(sheet)


def draw_sheet(next_sheet, match):
    image = Image.new('L', (460, 320), 255)
    canvas = ImageDraw.Draw(image)
    top = 140 if next_sheet else 120
    for y in range(top, top + 81, 20):
        canvas.line((45, y, 405, y), fill=0, width=3)
    glyph = Image.new('L', (54, 180), 0)
    strokes = ImageDraw.Draw(glyph)
    strokes.line([(25, 8), (18, 41), (33, 79), (38, 125), (28, 150), (17, 144)], fill=255, width=7)
    strokes.ellipse((6, 58, 46, 116), fill=255)
    strokes.ellipse((15, 71, 34, 102), fill=0)
    strokes.ellipse((17, 151, 36, 165), outline=255, width=4)
    strokes.ellipse((15, 163, 39, 179), outline=255, width=4)
    if next_sheet:
        image.paste(0, (60, 100), glyph)
    elif match:
        image.paste(0, (323, 104), glyph.resize((43, 144), Image.Resampling.NEAREST))
    else:
        canvas.ellipse((327, 142, 352, 164), outline=0, width=3)
        canvas.ellipse((332, 205, 358, 227), outline=0, width=3)
        canvas.line((349, 138, 349, 206), fill=0, width=3)
    out = BytesIO()
    image.save(out, 'PNG')
    return out.getvalue()


def fixture(folder, match):
    path = Path(folder) / 'scan.omr'
    with ZipFile(path, 'w') as archive:
        archive.writestr('book.xml', '<book><sheet number="1"/><sheet number="2"/><score>'
                         '<page sheet-number="1" sheet-page-id="1"/>'
                         '<page sheet-number="2" sheet-page-id="1"/></score></book>')
        for page in (1, 2):
            archive.writestr(f'sheet#{page}/sheet#{page}.xml', make_sheet(page == 2))
            archive.writestr(f'sheet#{page}/BINARY.png', draw_sheet(page == 2, match))
    return path


@skipUnless(Image is not None, 'requires Pillow')
class CourtesyRecoveryTests(TestCase):
    def test_recognizes_inking_of_repeated_clef_and_removes_only_excess(self):
        with TemporaryDirectory() as folder:
            repaired, audit = recover_courtesy_clef_errors(XML, fixture(folder, True))
        root = ET.fromstring(repaired)
        self.assertEqual(audit[0]['action'], 'remove_courtesy_clef_note_error')
        self.assertEqual(audit[0]['removed_notes'], 2)
        self.assertEqual(root.findall('.//note/pitch/step')[0].text, 'D')
        self.assertEqual(len(root.findall('.//note/pitch')), 1)
        self.assertEqual([node.text for node in root.findall('.//note/duration')], ['8'] * 5)
        self.assertEqual(root.findtext('.//barline/bar-style'), 'light-light')

    def test_rejects_real_note_heads_and_does_not_change_score(self):
        with TemporaryDirectory() as folder:
            self.assertEqual(recover_courtesy_clef_errors(XML, fixture(folder, False)), (XML, []))

    def test_midi_event_with_tie_disables_auto_correction(self):
        tied = XML.replace(b'<octave>2</octave></pitch>', b'<octave>2</octave></pitch><tie type="start"/>')
        with TemporaryDirectory() as folder:
            self.assertEqual(recover_courtesy_clef_errors(tied, fixture(folder, True)), (tied, []))
