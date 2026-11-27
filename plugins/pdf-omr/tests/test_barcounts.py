import tempfile
import unittest
from pathlib import Path

from ethnic_omr.barcounts import measure_counts, recover_missing_bars, retry_rows
from ethnic_omr.preprocess import source_marks
from ethnic_omr.reconcile import reconcile_source
from ethnic_omr.roundtrip import compare_source_marks, musicxml_inventory
from test_reconcile import attrs, mark, measure_elements, music, rest, score, source, staff


class BarCountTests(unittest.TestCase):
    def test_count_expanded_rest_once_and_ignore_double_bar(self):
        data = score(music(1, 100, attributes=attrs()), rest(2, 100, 3), rest(3), rest(4))
        prep = source(staff([100, 148, 150], right=150, rests=[mark(3, 109, 141)]))
        report = measure_counts(data, prep)
        self.assertEqual(report['status'], 'counts_agree')
        self.assertEqual(report['source_printed_cells'], 2)
        self.assertEqual(report['source_logical'], 4)
        self.assertEqual(report['source_rest_ranges'], [[2, 4]])

    def test_native_zero_width_group_checked_against_independent_printed_count(self):
        prep = source(staff([100, 150, 200], rests=[mark(12, 105, 145)]))
        data = score(music(1, 100, attributes=attrs()), rest(2, 0, 2), rest(3, 0), music(4, 100))
        report = measure_counts(data, prep)
        self.assertEqual(report['source_logical'], 14)
        self.assertEqual(report['source_rest_ranges'], [[2, 13]])
        self.assertEqual(report['status'], 'difference')
        self.assertIsNone(measure_counts(data.replace(b'width="100"', b'width="50"'), prep)['source_logical'])

    def test_native_single_measure_rest_is_not_a_multirest(self):
        data = score(rest(1, 100, 1), rest(2, 100, 2), rest(3))
        part = measure_counts(data, {})['project_parts'][0]
        self.assertEqual(part['logical'], 3)
        self.assertEqual(part['rest_ranges'], [dict(start=2, end=3, staff='all')])

    def test_missing_final_bar_copied_only_after_source_position_check(self):
        opening = music(1, 100, attributes=attrs())
        data = score(opening, music(2, 200))
        complete = score(opening, music(2, 100), music(3, 100))
        row = staff([100, 150, 200])
        row['symbols'] = {'shapes': [dict(kind='head', x=160)]}
        fixed, changes = recover_missing_bars(data, complete, source(row), {(1, 1)})
        measures = measure_elements(fixed)
        self.assertEqual([m.get('number') for m in measures], ['1', '2', '3'])
        self.assertEqual(changes[0]['restored_bars'], 1)
        wrong = complete.replace(b'<step>C</step>', b'<step>D</step>')
        self.assertEqual(recover_missing_bars(data, wrong, source(row), {(1, 1)}), (data, []))

    def test_conflicting_row_numbers_hold_rest_correction(self):
        first = staff([100, 150], right=150, rests=[mark(5, 105, 145)])
        second = staff([100], right=100, top=100)
        first['printed_start'], second['printed_start'] = 10, 13
        data = score(music(1, 100, attributes=attrs()), rest(2, 100, 2), rest(3),
                     music(4, 100, start='<print new-system="yes"/>'))
        prep = source(first, second)
        corrected, changes, _ = reconcile_source(data, prep)
        self.assertFalse(changes)
        self.assertEqual(corrected, data)
        report = measure_counts(data, prep)
        self.assertEqual(report['status'], 'source_conflict')
        self.assertIsNone(report['source_logical'])

    def test_missing_marker_and_two_digit_count(self):
        prep = source(staff([100, 150], right=150, rests=[mark(12, 105, 145)]))
        data = score(music(1, 100, attributes=attrs()), rest(2, 100))
        fixed, _, _ = reconcile_source(data, prep)
        self.assertEqual(measure_counts(fixed, prep)['source_rest_ranges'], [[2, 13]])
        self.assertEqual(len(measure_elements(fixed)), 13)
        self.assertEqual(reconcile_source(fixed, prep)[1], [])

    def test_zero_divisions_can_expand_uniform_group_preserving_duration(self):
        prep = source(staff([100, 150], right=150, rests=[mark(12, 105, 145)]))
        data = score(music(1, 100, attributes=attrs(divisions=0)), rest(2, 100, 2, duration=1),
                     rest(3, duration=1))
        fixed, _, _ = reconcile_source(data, prep)
        measures = measure_elements(fixed)
        self.assertEqual(len(measures), 13)
        self.assertEqual([m.findtext('note/duration') for m in measures[1:]], ['1'] * 12)

    def test_stroked_rest_with_smufl_count_requires_both_caps(self):
        row = staff([], top=100)
        def line(left, right, top, bottom, thickness):
            return dict(x0=left, x1=right, top=top, bottom=bottom,
                        width=right-left, height=bottom-top, linewidth=thickness)
        bar = line(70, 130, 110, 110, 3)
        caps = [line(x, x, 105, 115, .6) for x in (70, 130)]
        digits = [dict(x0=x, x1=x+4, text=chr(0xe080+d), fontname='Leland',
                       top=111, y1=189, matrix=[1, 0, 0, 1, x, 207]) for x, d in [(95, 1), (100, 2)]]
        marks = source_marks(digits, [], row, [bar, bar, *caps])['multiple_rests']
        self.assertEqual([m['count'] for m in marks], [12])
        self.assertEqual(source_marks(digits, [], row, [bar, caps[0]])['multiple_rests'], [])

    def test_partial_raster_score_only_reports_project_evidence_per_part(self):
        part = '<part id="{}">' + rest(1, 100, 3) + music(2, 100) + rest(3) + '</part>'
        data = ('<score-partwise>' + part.format('P1') + part.format('P2') + '</score-partwise>').encode()
        report = measure_counts(data, {'pages': [{'status': 'raster'}]})
        self.assertIsNone(report['source_logical'])
        self.assertEqual([p['logical'] for p in report['project_parts']], [3, 3])
        self.assertEqual(report['project_parts'][1]['issues'][0]['code'], 'NOTES_INSIDE_MULTIREST')

    def test_secondary_read_needs_matching_noteheads_and_complete_duration(self):
        opening = music(1, 100, attributes=attrs())
        data = score(opening, '<measure number="2" width="100"/>')
        donor = music(2, 100, duration='4')
        extra_note = donor[donor.index('<note'):donor.index('</measure>')].replace('default-x="20"', 'default-x="60"')
        donor = donor.replace('</measure>', extra_note + '</measure>')
        row = staff([100, 150], right=150)
        row['symbols'] = {'shapes': [dict(kind='head', x=x) for x in (110, 130)]}
        prep = source(row)
        targets = retry_rows(measure_counts(data, prep))
        self.assertEqual(targets, {(1, 1)})
        recovered, changes = recover_missing_bars(data, score(opening, donor), prep, targets)
        self.assertEqual(changes[0]['filled_empty_bars'], 1)
        self.assertEqual(len(measure_elements(recovered)[1].findall('note/pitch')), 2)
        for mismatch in (donor.replace('default-x="60"', 'default-x="25"'),
                         donor.replace('<duration>4', '<duration>3')):
            self.assertEqual(recover_missing_bars(data, score(opening, mismatch), prep, targets), (data, []))

    def test_native_rest_shift_detected_even_if_totals_and_count_match(self):
        data = score(music(1, 100, attributes=attrs()), rest(2, 100, 2), rest(3), rest(4, 100))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'scan.musicxml'
            path.write_bytes(data)
            native = musicxml_inventory(path)
        prep = source(staff([], rests=[mark(2, 105, 145)]))
        prep['measure_counts'] = dict(source_logical=4, source_rest_ranges=[[3, 4]])
        checks = {c['id']: c['status'] for c in compare_source_marks(prep, native)}
        self.assertEqual(checks['source_multirest_evidence'], 'match')
        self.assertEqual(checks['source_logical_measures'], 'match')
        self.assertEqual(checks['source_rest_ranges'], 'difference')
