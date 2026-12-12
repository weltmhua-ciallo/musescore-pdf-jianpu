"""Independent regression cases for instrument name and playback recovery."""
from pathlib import Path
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from ethnic_omr.instrument_labels import recover_instrument_labels, select_label


class LabelEvidenceTests(unittest.TestCase):
    def test_confusable_short_label_needs_repetition_across_pages(self):
        violin = [
            ((1, 1), 'Vin.', .90, ('TREBLE',)),
            ((1, 2), 'VIn.', .95, ('TREBLE',)),
            ((2, 1), 'Vin', .92, ('TREBLE',)),
        ]
        self.assertIsNone(select_label(violin[:2], None)[0])
        self.assertEqual(select_label(violin, None)[0], 'violin')
        self.assertIsNone(select_label(violin + [((2, 2), 'Fl.', .95, ('TREBLE',))], None)[0])
        self.assertIsNone(select_label(violin, 'flute')[0])
        wrong_clef = [(sample, word, conf, ('ALTO',)) for sample, word, conf, _ in violin]
        self.assertIsNone(select_label(wrong_clef, None)[0])

    def test_exact_names_need_two_distinct_staff_rows(self):
        flute = [((1, 1), 'Fl.', .85, ('TREBLE',)), ((1, 2), 'Flute', .85, ('TREBLE',))]
        self.assertIsNone(select_label(flute[:1]*2, None)[0])
        self.assertEqual(select_label(flute, None)[0], 'flute')

    def test_recovery_changes_metadata_without_changing_note_or_staff(self):
        data = b"""<score-partwise><part-list>
            <score-part id="P1"><part-name>Voice</part-name><part-abbreviation>Voice</part-abbreviation>
            <score-instrument id="I1"><instrument-name>Voice Oohs</instrument-name></score-instrument>
            <midi-instrument id="I1"><midi-program>54</midi-program></midi-instrument></score-part>
            <score-part id="P2"><part-name>Solo Oboe 2</part-name></score-part></part-list>
            <part id="P1"><measure number="1"><note><pitch><step>G</step><octave>4</octave></pitch>
            <duration>1</duration><voice>2</voice><staff>1</staff></note></measure></part></score-partwise>"""
        images = {'a.png': (Path('a.png'), 'P1', (1, 1), ('TREBLE',)),
                  'b.png': (Path('b.png'), 'P1', (1, 2), ('TREBLE',))}
        readings = [{'file': name, 'text': 'Vln.', 'confidence': .95} for name in images]
        with patch('ethnic_omr.instrument_labels.label_reader', return_value=('vision', 'fixture')), \
             patch('ethnic_omr.instrument_labels.crop_labels', return_value=images), \
             patch('ethnic_omr.instrument_labels.read_labels', return_value=readings):
            output, audit = recover_instrument_labels(data, Path('book.omr'), Path('.'))
        original, result = map(ET.fromstring, (data, output))
        self.assertEqual([p.text for p in result.findall('.//part-name')], ['Violin', 'Solo Oboe 2'])
        self.assertEqual(result.findtext('.//midi-program'), '41')
        self.assertEqual(ET.tostring(original.find('.//note')), ET.tostring(result.find('.//note')))
        self.assertEqual(audit[0]['part'], 'P1')
