import unittest
import importlib.util
import xml.etree.ElementTree as ET
from types import SimpleNamespace

from ethnic_omr.preprocess import faint_scan_bounds
from ethnic_omr.symbols import staff_symbols, header_key, set_key, explicit_accidentals, recover_voices, recover_rest


def glyph(code,x,y):
    return dict(code=code,x=x,end=x+5,y=y,full=True,name='Leland')


class SourceSymbolTests(unittest.TestCase):
    def test_key_after_clef_does_not_require_printed_meter(self):
        s={'glyphs':[glyph(0xe050,10,3),glyph(0xe262,18,0),glyph(0xe0a4,34,1)]}
        self.assertEqual(header_key(s,10,None,5,False,60),1)
        s['glyphs'][-1]=glyph(0xe0a4,24,0)
        self.assertIsNone(header_key(s,10,None,5,False,60))

    def test_meter_reads_complete_digits(self):
        def char(n,x,y):
            return dict(text=chr(0xe080+n),fontname='subset+Leland',matrix=(1,0,0,1,x,200-50-y*5),
                        x0=x,x1=x+5,size=20)
        page=SimpleNamespace(height=200,chars=[char(1,20,1),char(2,25.1,1),char(8,22.5,3)],lines=[],curves=[],rects=[])
        _,ms=staff_symbols(page,dict(gap=5,top=50,left=10,right=100))
        self.assertEqual([(m['beats'],m['beat_type']) for m in ms],[(12,8)])
        page.chars.pop()
        self.assertEqual(staff_symbols(page,dict(gap=5,top=50,left=10,right=100))[1],[])

    def test_explicit_header_key_and_ambiguous_prefix(self):
        s={'glyphs':[glyph(0xe262,12,0),glyph(0xe262,18,1.5)]}
        self.assertEqual(header_key(s,10,{'x':26},5,False),2)
        m=ET.fromstring('<measure><attributes><divisions>4</divisions><key><fifths>-1</fifths></key><time/></attributes></measure>')
        self.assertTrue(set_key(m,2))
        self.assertEqual(m.findtext('attributes/key/fifths'),'2')
        s['glyphs'][1]['y']=1
        self.assertIsNone(header_key(s,10,{'x':26},5,False))
        self.assertIsNone(header_key({'glyphs':[]},10,{'x':26},5,False))

    def test_single_verified_accidental_changes_playback_and_spelling(self):
        s={'glyphs':[glyph(0xe262,13,1),glyph(0xe0a4,19,1)]}
        m=ET.fromstring('<measure><note default-x="18"><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><type>quarter</type><stem>down</stem></note></measure>')
        changes,issues=explicit_accidentals(m,s,10,60,10,.5,5)
        self.assertEqual((len(changes),issues),(1,[]))
        self.assertEqual(m.findtext('note/pitch/alter'),'1')
        self.assertEqual(m.findtext('note/accidental'),'sharp')
        self.assertEqual(explicit_accidentals(m,s,10,60,10,.5,5),([],[]))

    def test_tied_accidental_stays_for_review(self):
        m=ET.fromstring('<measure><note default-x="18"><pitch><step>D</step><octave>5</octave></pitch><tie type="start"/></note></measure>')
        s={'glyphs':[glyph(0xe262,13,1),glyph(0xe0a4,19,1)]}
        before=ET.tostring(m)
        changes,issues=explicit_accidentals(m,s,10,60,10,.5,5)
        self.assertEqual((len(changes),len(issues)),(0,1))
        self.assertEqual(ET.tostring(m),before)

    def test_accidental_carries_through_closed_tie_only_in_the_same_octave(self):
        def note(x,octave,tie=''):
            return f'<note default-x="{x}"><pitch><step>D</step><octave>{octave}</octave></pitch>{tie}</note>'
        m=ET.fromstring('<measure>'+note(18,5,'<tie type="start"/>')+note(40,5,'<tie type="stop"/>')+note(40,4)+'</measure>')
        s={'glyphs':[glyph(0xe262,13,1),glyph(0xe0a4,19,1),glyph(0xe0a4,30,1),glyph(0xe0a4,30,4.5)]}
        changes,issues=explicit_accidentals(m,s,10,60,10,.5,5)
        self.assertFalse(issues)
        self.assertEqual(len(changes[0]['notes']),2)
        self.assertEqual([n.findtext('pitch/alter') for n in m.findall('note')],['1','1',None])
        self.assertEqual(len(m.findall('note/accidental')),1)

    def test_later_natural_does_not_retroactively_change_earlier_notes(self):
        m=ET.fromstring('<measure><note default-x="18"><pitch><step>D</step><octave>5</octave></pitch></note>'
                        '<note default-x="48"><pitch><step>D</step><octave>5</octave></pitch></note></measure>')
        s={'glyphs':[glyph(0xe262,13,1),glyph(0xe0a4,19,1),glyph(0xe261,28,1),glyph(0xe0a4,34,1)]}
        changes,_=explicit_accidentals(m,s,10,60,10,.5,5)
        self.assertFalse(changes)
        self.assertEqual(len(m.findall('note/pitch/alter')),0)

    def two_lanes(self):
        # 2/4: two upper quarters against a lower half, same first beat.
        s={'glyphs':[glyph(0xe0a4,20,2),glyph(0xe0a3,20,4),glyph(0xe0a4,40,1)],
           'stems':[dict(x=25,top=-1,bottom=1.9),dict(x=20,top=4.1,bottom=7),dict(x=45,top=-2,bottom=.9)],
           'obstacles':[]}
        m=ET.fromstring('<measure><note><voice>1</voice></note><backup><duration>2</duration></backup><note><voice>2</voice></note></measure>')
        return m,s

    def test_two_voices_with_unique_stems_and_full_duration(self):
        m,s=self.two_lanes()
        self.assertIsNotNone(recover_voices(m,s,10,60,.5,5,(2,4),0,2))
        self.assertEqual([n.findtext('duration') for n in m.findall('note')],['2','2','4'])
        self.assertEqual([n.findtext('pitch/step') for n in m.findall('note')],['B','D','E'])
        self.assertEqual(m.findtext('backup/duration'),'4')

    def test_incomplete_or_ambiguous_voices_preserve_original(self):
        for defect in ('beam','tie','missingstem','missingbeat','accidental','duplicate'):
            m,s=self.two_lanes()
            if defect=='beam':s['obstacles']=[(25,45)]
            if defect=='tie':ET.SubElement(m.find('note'),'tie',type='start')
            if defect=='missingstem':s['stems'].pop()
            if defect=='missingbeat':s['glyphs'].pop()
            if defect=='accidental':s['glyphs'].append(glyph(0xe262,35,1))
            if defect=='duplicate':s['stems'].append(s['stems'][0])
            before=ET.tostring(m)
            self.assertIsNone(recover_voices(m,s,10,60,.5,5,(2,4),0,2),defect)
            self.assertEqual(ET.tostring(m),before)

    def test_missing_rest_requires_all_positions_and_total(self):
        m=ET.fromstring('<measure><note default-x="10"><pitch/><duration>2</duration></note><note default-x="40"><pitch/><duration>4</duration></note></measure>')
        s={'shapes':[dict(kind='head',x=15),dict(kind='rest8',x=21),dict(kind='head',x=30)]}
        self.assertIsNone(recover_rest(m,s,10,60,10,.5,5,12,4))
        self.assertIsNotNone(recover_rest(m,s,10,60,10,.5,5,8,4))
        self.assertEqual(m.findall('note')[1].findtext('duration'),'2')
        self.assertIsNotNone(m.findall('note')[1].find('rest'))

    @unittest.skipUnless(importlib.util.find_spec('PIL'),'Pillow optional')
    def test_contrast_only_for_faint_printed_ink(self):
        from PIL import Image
        for ink,paper,expected in [(175,245,[175,245]),(0,255,None),(240,245,None)]:
            im=Image.new('L',(100,100),paper)
            im.paste(ink,(10,0,14,100))
            self.assertEqual(faint_scan_bounds(im),expected)
