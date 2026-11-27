"""Independent, synthetic MusicXML regression fixtures for editability checks."""
from pathlib import Path
import tempfile
import unittest

from ethnic_omr.musicxml import validate_musicxml, write_review_csv


ROOT = Path(__file__).resolve().parents[1]


class EditabilityValidationTests(unittest.TestCase):
    @staticmethod
    def attrs(time='<time><beats>4</beats><beat-type>4</beat-type></time>', div='12', extra=''):
        return f'<attributes><divisions>{div}</divisions>{time}{extra}</attributes>'

    @staticmethod
    def note(duration='12', voice='1', staff='1', *, pitch='C', octave='4', alter='0',
             chord=False, grace=False, tail=''):
        return ('<note>' + ('<grace/>' if grace else '') + ('<chord/>' if chord else '') +
                f'<pitch><step>{pitch}</step><alter>{alter}</alter><octave>{octave}</octave></pitch>' +
                (f'<duration>{duration}</duration>' if not grace else '') +
                f'<voice>{voice}</voice><staff>{staff}</staff>' + tail + '</note>')

    def report(self, measures):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / 'score.musicxml'
            data = ('<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>二胡</part-name>'
                    '</score-part></part-list><part id="P1">' + measures + '</part></score-partwise>')
            p.write_text(data, encoding='utf-8')
            report = validate_musicxml(p, ROOT / 'templates/chinese-orchestra.json')
            self.assertEqual(p.read_text(encoding='utf-8'), data)
        return report

    def issue_codes(self, report):
        return {i['code'] for i in report['issues']}

    def test_sparse_second_voice_and_forward_preserve_bar_capacity(self):
        # Independent sparse voice: a note at beat 3 is legitimate without
        # padding this voice with a visible rest.
        report = self.report('<measure number="1">' + self.attrs() + self.note('48') +
                             '<backup><duration>48</duration></backup><forward><duration>24</duration>'
                             '<voice>2</voice><staff>1</staff></forward>' + self.note('12', '2') + '</measure>')
        self.assertEqual(report['summary']['errors'], 0)
        self.assertFalse({'MEASURE_UNDERFILL', 'MEASURE_OVERFLOW'} & self.issue_codes(report))
        self.assertEqual(report['timing_coverage']['fixed_meter_checked'], 1)

    def test_overflow_detected_with_forward_even_when_note_sum_fits(self):
        report = self.report('<measure number="1">' + self.attrs() +
                             '<forward><duration>12</duration></forward>' + self.note('48') + '</measure>')
        self.assertIn('MEASURE_OVERFLOW', self.issue_codes(report))

    def test_cursor_overlap_and_invalid_backup(self):
        report = self.report('<measure number="1">' + self.attrs() + self.note('24') +
                             '<backup><duration>12</duration></backup>' + self.note('24') + '</measure>' +
                             '<measure number="2"><backup><duration>12</duration></backup>' + self.note('12') + '</measure>')
        self.assertTrue({'VOICE_OVERLAP', 'BACKUP_BEFORE_MEASURE'} <= self.issue_codes(report))
        self.assertEqual(report['timing_coverage']['unreliable'], 1)

    def test_multiple_denominators_and_additive_time(self):
        report = self.report('<measure number="1">' + self.attrs('<time><beats>2</beats><beat-type>4</beat-type>'
                             '<beats>3</beats><beat-type>8</beat-type></time>') + self.note('42') + '</measure>' +
                             '<measure number="2">' + self.attrs('<time><beats>3+2</beats><beat-type>8</beat-type></time>') +
                             self.note('30') + '</measure>')
        self.assertEqual(report['summary']['errors'], 0)
        self.assertEqual(report['timing_coverage']['fixed_meter_checked'], 2)
        self.assertNotIn('MEASURE_UNDERFILL', self.issue_codes(report))

    def test_free_time_does_not_assume_4_4(self):
        report = self.report('<measure number="1">' + self.attrs('<time><senza-misura/></time>') + self.note('90') + '</measure>')
        self.assertFalse({'MEASURE_OVERFLOW', 'MISSING_INITIAL_TIME'} & self.issue_codes(report))
        self.assertEqual(report['timing_coverage']['partial_or_unmetered'], 1)

    def test_staff_specific_meter_allows_polymeter(self):
        times = ('<time number="1"><beats>3</beats><beat-type>4</beat-type></time>'
                 '<time number="2"><beats>5</beats><beat-type>4</beat-type></time>')
        report = self.report('<measure number="1">' + self.attrs(times, extra='<staves>2</staves>') + self.note('36') +
                             '<backup><duration>36</duration></backup>' + self.note('60', staff='2') + '</measure>')
        self.assertNotIn('MEASURE_OVERFLOW', self.issue_codes(report))
        self.assertEqual(report['timing_coverage']['partial_or_unmetered'], 1)

    def test_mid_measure_divisions_change_and_exact_decimal_duration(self):
        report = self.report('<measure number="1">' + self.attrs(div='1.5') + self.note('3') +
                             '<attributes><divisions>12</divisions></attributes>' + self.note('24') + '</measure>')
        self.assertEqual(report['summary']['errors'], 0)
        self.assertEqual(report['timing_coverage']['fixed_meter_checked'], 1)
        self.assertNotIn('MEASURE_UNDERFILL', self.issue_codes(report))

    def test_mid_measure_backup_across_divisions_flagged(self):
        report = self.report('<measure number="1">' + self.attrs(div='4') + self.note('8') +
                             '<attributes><divisions>12</divisions></attributes><backup><duration>24</duration></backup>' +
                             self.note('24', voice='2') + '</measure>')
        self.assertIn('TIMING_CROSSES_DIVISIONS', self.issue_codes(report))
        self.assertEqual(report['timing_coverage']['unreliable'], 1)

    def test_chord_anchor_not_double_counted_and_shorter_tone_allowed(self):
        report = self.report('<measure number="1">' + self.attrs() + self.note('48') +
                             self.note('24', pitch='E', chord=True) + '</measure>')
        self.assertEqual(report['summary']['errors'], 0)
        self.assertNotIn('MEASURE_UNDERFILL', self.issue_codes(report))

    def test_invalid_chords_and_pitches_are_located(self):
        report = self.report('<measure number="1">' + self.attrs() + self.note('12', chord=True) +
                             self.note('12', pitch='H') + self.note('24', pitch='E', chord=True) + '</measure>')
        issues = {i['code']: i for i in report['issues']}
        self.assertTrue({'ORPHAN_CHORD_TONE', 'INVALID_PITCH', 'CHORD_DURATION_EXCEEDS_ANCHOR'} <= issues.keys())
        self.assertEqual(issues['INVALID_PITCH']['measure_index'], 1)
        self.assertEqual(issues['INVALID_PITCH']['staff'], '1')

    def test_written_dotted_tuplet_and_explicit_accidental(self):
        triplet = '<type>quarter</type><dot/><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>'
        valid = self.note('12', alter='1', tail='<accidental>sharp</accidental>' + triplet)
        wrong = self.note('36', alter='0', tail='<accidental>flat</accidental><type>half</type>')
        report = self.report('<measure number="1">' + self.attrs() + valid + wrong + '</measure>')
        issues = [i for i in report['issues'] if i['code'] in {'ACCIDENTAL_PITCH_MISMATCH', 'NOTATED_DURATION_MISMATCH'}]
        self.assertEqual(len(issues), 2)
        self.assertEqual({i['offset_quarters'] for i in issues}, {'1'})

    def test_full_measure_rest_uses_meter_not_whole_symbol(self):
        report = self.report('<measure number="1">' + self.attrs('<time><beats>2</beats><beat-type>4</beat-type></time>') +
                             '<note><rest measure="yes"/><duration>24</duration><type>whole</type></note></measure>')
        self.assertNotIn('NOTATED_DURATION_MISMATCH', self.issue_codes(report))

    def test_span_pairing_does_not_assume_document_order(self):
        # Stop on staff 1 is recorded before start on staff 2.
        report = self.report('<measure number="1">' + self.attrs(extra='<staves>2</staves>') +
                             '<forward><duration>36</duration></forward>' +
                             self.note('12', tail='<notations><slur number="1" type="stop"/></notations>') +
                             '<backup><duration>48</duration></backup>' + self.note('48', voice='2', staff='2',
                             tail='<notations><slur number="1" type="start"/></notations>') + '</measure>')
        self.assertFalse(any(code.startswith('SLUR_') for code in self.issue_codes(report)))

    def test_unmatched_engraving_and_enharmonic_tie(self):
        tie_start = '<tie type="start"/><notations><tied type="start"/></notations>'
        tie_stop = '<tie type="stop"/><notations><tied type="stop"/></notations>'
        report = self.report('<measure number="1">' + self.attrs() + self.note('48', alter='1', tail=tie_start) + '</measure>' +
                             '<measure number="2"><direction><direction-type><wedge type="crescendo"/></direction-type></direction>' +
                             self.note('48', pitch='D', alter='-1', tail=tie_stop + '<notations><tuplet type="start"/></notations>') + '</measure>')
        codes = self.issue_codes(report)
        self.assertTrue({'WEDGE_START_WITHOUT_STOP', 'TUPLET_START_WITHOUT_STOP'} <= codes)
        self.assertFalse(any(code.startswith(('TIE_', 'TIED_')) for code in codes))

    def test_bad_durations_do_not_cascade_into_false_bar_capacity(self):
        report = self.report('<measure number="1">' + self.attrs(div='0') + self.note('48') + '</measure>' +
                             '<measure number="2">' + self.attrs() + self.note('-12') + '</measure>')
        self.assertTrue({'INVALID_DIVISIONS', 'INVALID_DURATION'} <= self.issue_codes(report))
        self.assertFalse({'MEASURE_UNDERFILL', 'MEASURE_OVERFLOW'} & self.issue_codes(report))
        self.assertEqual(report['timing_coverage']['unreliable'], 2)

    def test_key_and_clef_metadata(self):
        report = self.report('<measure number="1">' + self.attrs(extra='<key/><clef><sign>none</sign></clef>') +
                             self.note('48') + '</measure>' + '<measure number="2">' +
                             self.attrs(extra='<key><key-step>D</key-step></key><clef><sign>Q</sign></clef>') +
                             self.note('48') + '</measure>')
        errors = [i for i in report['issues'] if i['code'] in {'INVALID_KEY_SIGNATURE', 'INVALID_CLEF'}]
        self.assertEqual(len(errors), 2)
        self.assertEqual({i['measure'] for i in errors}, {'2'})

    def test_review_queue_priority_and_location(self):
        report = self.report('<measure number="1">' + self.attrs() + self.note('24', pitch='H') + '</measure>')
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / 'review.csv'
            write_review_csv(report, p)
            import csv
            with p.open() as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(rows[0]['priority'], 'P0')
            self.assertIn('谱表=1', rows[0]['action'])
            self.assertIn('起点(四分音符)=0', rows[0]['action'])
