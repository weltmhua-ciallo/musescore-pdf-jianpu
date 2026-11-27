from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET

from ethnic_omr.reconcile import reconcile_source


def score(*measures, defaults=''):
    return ('<score-partwise version="4.0">' + defaults + '<part id="P1">' + ''.join(measures) + '</part></score-partwise>').encode()


def music(number, width, *, start='', attributes='', note_x='20', duration='8'):
    return (f'<measure number="{number}" width="{width}">{start}{attributes}'
            f'<note default-x="{note_x}"><pitch><step>C</step><octave>4</octave></pitch>'
            f'<duration>{duration}</duration><voice>1</voice></note></measure>')


def attrs(*, divisions=4, beats=2, beat_type=4):
    return (f'<attributes><divisions>{divisions}</divisions><time><beats>{beats}</beats>'
            f'<beat-type>{beat_type}</beat-type></time></attributes>')


def rest(number, width=None, count=None, *, duration=16, note_suffix='', bar_suffix=''):
    w = f' width="{width}"' if width is not None else ''
    style = f'<attributes><measure-style><multiple-rest>{count}</multiple-rest></measure-style></attributes>' if count else ''
    return (f'<measure number="{number}"{w}>{style}<note print-object="no"><rest measure="yes"/>'
            f'<duration>{duration}</duration>{note_suffix}</note>{bar_suffix}</measure>')


def staff(bars, *, left=50, right=200, top=50, rests=(), meters=(), dynamics=()):
    return {'left': left, 'right': right, 'top': top, 'bottom': top+20, 'gap': 5,
            'barlines': bars, 'multiple_rests': list(rests), 'meters': list(meters), 'dynamics': list(dynamics)}


def mark(count, x, right):
    return {'count': count, 'x': x, 'right': right, 'evidence': 'music-font count plus H-shaped rest'}


def meter(beats, denominator, x):
    return {'beats': beats, 'beat_type': denominator, 'x': x, 'evidence': 'aligned music-font digits'}


def dynamic(text, x):
    return {'text': text, 'x': x, 'top': 78, 'evidence': 'embedded music-font text'}


def source(*staves, width=240, height=300):
    return {'status': 'unchanged', 'pages': [{'page': 1, 'status': 'vector', 'width': width, 'height': height, 'staves': list(staves)}]}


def measure_elements(data):
    return ET.fromstring(data).findall('part/measure')


def pitch_contents(data):
    return [(n.findtext('pitch/step'), n.findtext('pitch/octave'), n.findtext('duration')) for n in ET.fromstring(data).findall('.//note') if n.find('pitch') is not None]


class ReconcileTests(unittest.TestCase):
    def test_score_wide_priority_with_late_key_and_earlier_expression(self):
        # Early dynamic, later time change and rest, final key change.
        opening=attrs().replace('</attributes>','<clef><sign>G</sign><line>2</line></clef></attributes>')
        data=score(music(1,100,attributes=opening),rest(2,100,2),rest(3),music(4,100))
        s=staff([100,150,200],rests=[mark(2,105,145)],meters=[meter(3,4,102),meter(3,4,161)],
                dynamics=[dynamic('p',60)])
        def glyph(code,x,y):
            return dict(code=code,x=x,end=x+4,y=y,full=True,name='Leland')
        s['symbols']=dict(glyphs=[glyph(0xe050,51,3),glyph(0xe262,153,0)],shapes=[],stems=[],obstacles=[])
        out,audit,_=reconcile_source(data,source(s))
        self.assertEqual([a['action'] for a in audit],['restore_printed_key','restore_positioned_time_signature',
                         'restore_multiple_rest_duration','restore_positioned_dynamic'])
        ms=measure_elements(out)
        self.assertEqual(ms[-1].findtext('attributes/key/fifths'),'1')
        self.assertEqual([m.findtext('note/duration') for m in ms[1:3]],['12','12'])
        self.assertIsNotNone(ms[0].find('direction/direction-type/dynamics/p'))

    def test_conflicting_meter_defers_dependent_rest_until_a_clear_change(self):
        data=score(music(1,100,attributes=attrs()),rest(2,100,2),rest(3),
                   rest(4,100,2),rest(5),rest(6,100,2),rest(7))
        s=staff([100,150,200,250],right=250,rests=[mark(2,105,145),mark(2,155,195),mark(2,205,245)],
                meters=[meter(3,4,103),meter(6,8,108),meter(3,4,203)])
        out,_,report=reconcile_source(data,source(s))
        self.assertIn('TIME_SIGNATURE_AMBIGUOUS',[i['code'] for i in report['issues']])
        self.assertEqual([m.findtext('note/duration') for m in measure_elements(out)[1:]],['16','16','16','16','12','12'])

    def test_positioned_rest_count_and_duration(self):
        data = score(music(1, 100, attributes=attrs()), rest(2, 100, 2), rest(3), music(4, 100))
        prep = source(staff([100, 150, 200], rests=[mark(5, 105, 145)]))
        result, audit, report = reconcile_source(data, prep)
        out = measure_elements(result)
        self.assertEqual(len(out), 7)
        self.assertEqual([m.get('number') for m in out], list(map(str, range(1, 8))))
        self.assertEqual(out[1].findtext('attributes/measure-style/multiple-rest'), '5')
        self.assertTrue(all(m.findtext('note/duration') == '8' for m in out[1:6]))
        self.assertEqual(pitch_contents(result), pitch_contents(data))
        self.assertEqual(report['status'], 'aligned')
        self.assertTrue(any(a['action'] == 'restore_multiple_rest_count' and a['old_count'] == 2 and a['count'] == 5 for a in audit))

    def test_do_not_discard_musical_content_in_continuation(self):
        data = score(music(1, 100, attributes=attrs()), rest(2, 100, 2), rest(3, bar_suffix='<direction><direction-type><words>keep</words></direction-type></direction>'), music(4, 100))
        prep = source(staff([100, 150, 200], rests=[mark(5, 105, 145)]))
        result, audit, report = reconcile_source(data, prep)
        self.assertEqual(result, data)
        self.assertEqual(audit, [])
        self.assertIn('MULTIPLE_REST_COUNT_MISMATCH', [x['code'] for x in report['issues']])

    def test_confirmed_rest_duration_only(self):
        data = score(music(1, 100, attributes=attrs()), rest(2, 100, 2), rest(3), music(4, 100))
        prep = source(staff([100, 150, 200], rests=[mark(2, 105, 145)]))
        out, audit, _ = reconcile_source(data, prep)
        self.assertEqual(len(measure_elements(out)), len(measure_elements(data)))
        self.assertEqual(audit[0]['action'], 'restore_multiple_rest_duration')
        self.assertEqual([m.findtext('note/duration') for m in measure_elements(out)[1:3]], ['8', '8'])

    def test_multirest_terminal_double_bar_goes_after_the_last_logical_rest(self):
        data = score(music(1,100,attributes=attrs()), rest(2,100,2,duration=8,bar_suffix='<barline location="right"><bar-style>light-light</bar-style></barline>'), rest(3,duration=8),music(4,100))
        prep=source(staff([100,147.5,150,200],rests=[mark(5,105,143)]))
        out,audit,_=reconcile_source(data,prep)
        ms=measure_elements(out)
        self.assertEqual(len(ms),7)
        self.assertIsNone(ms[1].find('barline'))
        self.assertEqual(ms[5].findtext('barline/bar-style'),'light-light')
        self.assertTrue(any(a['action']=='restore_multiple_rest_terminal_barline' for a in audit))
        # A lone source bar or a more complicated repeat is not proof of the
        # terminal double bar; the existing XML is preserved for review.
        out,audit,_=reconcile_source(data,source(staff([100,150,200],rests=[mark(2,105,143)])))
        self.assertEqual(out,data)
        self.assertEqual(audit,[])

    def test_restore_positioned_meter_not_outside_end_courtesy(self):
        data = score(music(1, 100, attributes=attrs()), music(2, 100), music(3, 80))
        prep = source(staff([100, 150, 190], meters=[meter(6, 8, 105), meter(3, 4, 195)]))
        out, audit, _ = reconcile_source(data, prep)
        self.assertEqual(measure_elements(out)[1].findtext('attributes/time/beats'), '6')
        self.assertEqual(measure_elements(out)[1].findtext('attributes/time/beat-type'), '8')
        self.assertIsNone(measure_elements(out)[2].find('attributes/time'))
        self.assertEqual(pitch_contents(out), pitch_contents(data))
        self.assertEqual(len(audit), 1)

    def test_missing_leading_rest_splits_only_empty_source_cell(self):
        start = '<print new-system="yes"/>'
        inherited = '<attributes><key><fifths>-1</fifths></key></attributes>'
        first = music(1, 300, attributes=attrs())
        second = music(2, 200, start=start, attributes=inherited, note_x='120')
        third = music(3, 100)
        data = score(first, second, third)
        prep = source(staff([200]), staff([100,150,200], top=100, rests=[mark(13,65,95)]))
        out, audit, report = reconcile_source(data, prep)
        ms = measure_elements(out)
        self.assertEqual(len(ms), 16)
        self.assertEqual(ms[1].findtext('attributes/measure-style/multiple-rest'), '13')
        self.assertEqual(ms[1].find('print').get('new-system'), 'yes')
        self.assertEqual(ms[1].findtext('attributes/key/fifths'), '-1')
        self.assertIsNone(ms[14].find('print'))
        self.assertAlmostEqual(float(ms[14].find('note').get('default-x')), 20)
        self.assertEqual(pitch_contents(out), pitch_contents(data))
        self.assertEqual(report['status'], 'aligned')
        self.assertTrue(any(a['action'] == 'restore_missing_multiple_rest' for a in audit))

    def test_missing_rest_never_splits_a_pitched_event_in_the_claimed_rest(self):
        data = score(music(1,300,attributes=attrs()), music(2,200,start='<print new-system="yes"/>',note_x='20'),music(3,100))
        prep = source(staff([200]),staff([100,150,200],top=100,rests=[mark(13,65,95)]))
        out, audit, report = reconcile_source(data, prep)
        self.assertEqual(out,data)
        self.assertEqual(audit,[])
        self.assertIn('MERGED_SOURCE_CELLS',[x['code'] for x in report['issues']])

    def test_mismatched_rows_or_multi_staff_skip_corrections(self):
        data = score(music(1,100,attributes=attrs()),music(2,200))
        prep = source(staff([100,200]),staff([200],top=100))
        out,audit,report = reconcile_source(data,prep)
        self.assertEqual(out,data)
        self.assertEqual(audit,[])
        self.assertEqual(report['status'],'not_aligned')
        data = data.replace(b'<divisions>4</divisions>',b'<divisions>4</divisions><staves>2</staves>')
        out,audit,report = reconcile_source(data,source(staff([100,200])))
        self.assertEqual(out,data)
        self.assertEqual(audit,[])
        self.assertEqual(report['status'],'not_aligned')

    def test_page_size_rebase_matches_source_and_keeps_margins(self):
        defaults = ('<defaults><scaling><millimeters>7.055555556</millimeters><tenths>40</tenths></scaling>'
                    '<page-layout><page-height>640</page-height><page-width>440</page-width>'
                    '<page-margins type="both"><left-margin>20</left-margin><right-margin>20</right-margin>'
                    '<top-margin>20</top-margin><bottom-margin>20</bottom-margin></page-margins></page-layout></defaults>')
        layout = ('<print><system-layout><system-margins><left-margin>70</left-margin><right-margin>70</right-margin>'
                  '</system-margins><top-system-distance>120</top-system-distance></system-layout></print>')
        data=score(music(1,260,start=layout,attributes=attrs()),defaults=defaults)
        out,audit,report=reconcile_source(data,source(staff([165],left=35,right=165,top=60),width=200,height=300))
        r=ET.fromstring(out)
        self.assertAlmostEqual(float(r.findtext('defaults/page-layout/page-width')),400,places=2)
        self.assertAlmostEqual(float(r.findtext('defaults/page-layout/page-height')),600,places=2)
        self.assertEqual(float(r.findtext('defaults/page-layout/page-margins/top-margin')),20)
        self.assertAlmostEqual(float(r.findtext('.//print/system-layout/top-system-distance')),100,places=2)
        self.assertAlmostEqual(float(r.findtext('.//print/system-layout/system-margins/left-margin')),50,places=2)
        self.assertTrue(report['page_geometry']['applied'])
        self.assertEqual(pitch_contents(out),pitch_contents(data))
        bad=data.replace(b'<page-width>440</page-width>',b'<page-width>500</page-width>')
        out,audit,report=reconcile_source(bad,source(staff([165],left=35,right=165,top=60),width=200,height=300))
        self.assertEqual(out,bad)
        self.assertFalse(report['page_geometry']['applied'])

    def test_positioned_dynamic_insert_and_correct(self):
        data = score(music(1,100,attributes=attrs()), music(2,200))
        prep = source(staff([100,200], dynamics=[dynamic('mf',57),dynamic('p',107)]))
        out,audit,_=reconcile_source(data,prep)
        self.assertEqual([a['action'] for a in audit], ['restore_positioned_dynamic','restore_positioned_dynamic'])
        self.assertEqual([d[0].tag for d in ET.fromstring(out).findall('.//direction-type/dynamics')],['mf','p'])
        self.assertEqual(pitch_contents(out),pitch_contents(data))
        wrong=data.replace(b'<note default-x="20">',b'<direction placement="above"><direction-type><dynamics><f/></dynamics></direction-type><sound dynamics="100"/></direction><note default-x="20">',1)
        out,audit,_=reconcile_source(wrong,prep)
        self.assertEqual(audit[0]['old'],'f')
        self.assertEqual(ET.fromstring(out).find('.//direction').get('placement'),'below')
        self.assertIsNone(ET.fromstring(out).find('.//direction/sound'))

    def test_dynamic_ambiguous_or_conflicting_not_fabricated(self):
        data=score(music(1,100,attributes=attrs()),music(2,200))
        prep=source(staff([100,200],dynamics=[dynamic('p',80)]))
        out,audit,report=reconcile_source(data,prep)
        self.assertEqual(out,data)
        self.assertEqual(audit,[])
        self.assertIn('DYNAMIC_POSITION_UNCERTAIN',[x['code'] for x in report['issues']])
        conflicting=data.replace(b'<note default-x="20">',b'<direction><direction-type><words>keep text</words></direction-type></direction><note default-x="20">',1)
        out,audit,report=reconcile_source(conflicting,source(staff([100,200],dynamics=[dynamic('mf',57)])))
        self.assertEqual(out,conflicting)
        self.assertEqual(audit,[])
        self.assertIn('DYNAMIC_POSITION_MISMATCH',[x['code'] for x in report['issues']])

    def test_direction_relative_x_can_match_earlier_rest_position(self):
        m='<measure number="1" width="300">'+attrs()+'<note default-x="20"><rest/><duration>4</duration><voice>1</voice></note><direction><direction-type><dynamics relative-x="-34"><mp/></dynamics></direction-type></direction><note default-x="50"><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice></note></measure>'
        data=score(m)
        out,audit,report=reconcile_source(data,source(staff([200],dynamics=[dynamic('mp',58)])))
        self.assertEqual(out,data)
        self.assertEqual(audit,[])
        self.assertEqual(report['rows'][0]['positioned_dynamics_matched'],1)
        self.assertEqual(report['issues'],[])

    def test_wider_terminal_double_bar_not_mistaken_for_missing_measure(self):
        m=music(1,300,attributes=attrs()).replace('</measure>','<barline location="right"><bar-style>light-heavy</bar-style></barline></measure>')
        data=score(m)
        out,audit,report=reconcile_source(data,source(staff([195,200])))
        self.assertEqual(out,data)
        self.assertEqual(audit,[])
        self.assertEqual(report['issues'],[])
        unmarked=data.replace(b'<barline location="right"><bar-style>light-heavy</bar-style></barline>',b'')
        _,_,report=reconcile_source(unmarked,source(staff([195,200])))
        self.assertIn('MERGED_SOURCE_CELLS',[x['code'] for x in report['issues']])


if __name__ == '__main__':
    unittest.main()
