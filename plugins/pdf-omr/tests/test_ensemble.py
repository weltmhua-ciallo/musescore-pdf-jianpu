"""Independent Audiveris fixture. No reference score data."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from ethnic_omr import cli
from ethnic_omr.ensemble import PartMappingError, prepare_linked_book, verify_linked_export


def make_book(path, second=('1', '3'), clef='BASS', label=None):
    book = ET.Element('book')
    score = ET.SubElement(book, 'score')
    for identifier, name in [('1', 'Flute'), ('2', 'Cello'), ('3', label)]:
        logical = ET.SubElement(score, 'logical-part', id=identifier, attrib={'staff-count': '1'})
        if name:
            logical.set('name', name)
        ET.SubElement(logical, 'staff-configuration', attrib={'line-count': '5'})
    with ZipFile(path, 'w', ZIP_DEFLATED) as archive:
        for number, row in enumerate([('1', '2'), second], 1):
            index = ET.SubElement(book, 'sheet', number=str(number))
            ref = ET.SubElement(ET.SubElement(index, 'page', id='1'), 'system')
            ET.SubElement(score, 'page', attrib={'sheet-number': str(number), 'sheet-page-id': '1'})
            sheet = ET.Element('sheet')
            system = ET.SubElement(ET.SubElement(sheet, 'page', id='1'), 'system', id=str(number))
            inters = ET.SubElement(ET.SubElement(system, 'sig'), 'inters')
            for position, part_id in enumerate(row):
                ref_part = ET.SubElement(ref, 'part', attrib={'logical-id': part_id})
                ET.SubElement(ref_part, 'staff-configuration', attrib={'line-count':'5'})
                staff = ET.SubElement(ET.SubElement(system, 'part', id=part_id), 'staff', id=str(position))
                ET.SubElement(ET.SubElement(staff, 'header'), 'clef').text = str(position)
                ET.SubElement(inters, 'clef', id=str(position), kind='TREBLE' if position == 0 else
                              ('BASS' if number == 1 else clef))
            archive.writestr(f'sheet#{number}/sheet#{number}.xml', ET.tostring(sheet))
        archive.writestr('book.xml', ET.tostring(book))


def musicxml(parts):
    root = ET.Element('score-partwise')
    for index, steps in enumerate(parts, 1):
        part = ET.SubElement(root, 'part', id=f'P{index}')
        for number, step in enumerate(steps, 1):
            measure = ET.SubElement(part, 'measure', number=str(number))
            if number == 2:
                ET.SubElement(measure, 'print', attrib={'new-page': 'yes'})
            note = ET.SubElement(measure, 'note')
            if step:
                pitch = ET.SubElement(note, 'pitch')
                ET.SubElement(pitch, 'step').text = step
                ET.SubElement(pitch, 'octave').text = '4'
            else:
                ET.SubElement(note, 'rest')
            ET.SubElement(note, 'duration').text = '4'
            ET.SubElement(note, 'type').text = 'whole'
    return ET.tostring(root)


class EnsembleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.engine_folder = self.folder / 'engine'
        self.engine_folder.mkdir()
        self.book = self.engine_folder / 'source.omr'
        self.linked = self.folder / 'changed' / 'linked.omr'
        self.before = self.engine_folder / 'export.musicxml'
        self.before.write_bytes(musicxml([('G','A'), ('C',None), (None,'D')]))

    def test_regroup_keeps_index_in_sync_and_preserves_events(self):
        make_book(self.book)
        original = self.book.read_bytes()
        plan = prepare_linked_book(self.book, self.linked)
        self.assertEqual(plan['fragments'], [['1'], ['2','3']])
        self.assertEqual(plan['systems'], [['1','2'], ['1','3']])
        self.assertEqual(self.book.read_bytes(), original)
        with ZipFile(self.linked) as archive:
            book = ET.fromstring(archive.read('book.xml'))
            self.assertEqual(book.find('score').get('logicals-locked'), 'true')
            self.assertEqual([p.get('logical-id') for p in book.findall('sheet/page/system/part')],
                             ['1','2','1','2'])
            second = ET.fromstring(archive.read('sheet#2/sheet#2.xml'))
            self.assertEqual([p.get('id') for p in second.findall('page/system/part')], ['1','2'])
        output = self.folder/'linked.musicxml'
        output.write_bytes(musicxml([('G','A'), ('C','D')]))
        self.assertEqual(verify_linked_export(self.before, output, plan), 2)
        output.write_bytes(musicxml([('G','A'), ('C','E')]))
        with self.assertRaisesRegex(PartMappingError, '音乐内容'):
            verify_linked_export(self.before, output, plan)

    def test_ambiguous_book_is_not_rewritten(self):
        for settings in ({'second': ('1',)}, {'second': ('3','1')}, {'clef':'ALTO'}, {'label':'Bassoon'}):
            with self.subTest(settings=settings):
                make_book(self.book, **settings)
                with self.assertRaises(PartMappingError):
                    prepare_linked_book(self.book, self.linked)
                self.assertFalse(self.linked.exists())

    def test_cli_adopts_only_verified_reexport(self):
        make_book(self.book)
        old = self.before.read_bytes()
        for pitch, expected in [('D','applied'), ('E','review')]:
            with self.subTest(pitch=pitch):
                def export(command, log, timeout):
                    self.assertIn('-export', command)
                    (log.parent/'result.musicxml').write_bytes(musicxml([('G','A'), ('C',pitch)]))

                with patch.object(cli, 'run_process', side_effect=export):
                    data, report = cli.regroup_ensemble(old, self.before, self.engine_folder,
                                                        self.folder/pitch, ['fake-audiveris'], 30)
                self.assertEqual(report['status'], expected)
                self.assertEqual(data, musicxml([('G','A'), ('C','D')]) if expected=='applied' else old)
