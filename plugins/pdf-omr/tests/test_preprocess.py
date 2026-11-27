"""Independent fixtures only: no reference score or extracted fonts."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import io
from contextlib import redirect_stdout

from ethnic_omr.preprocess import staff_groups, staff_evidence, prepare_pdf, meter_review
from ethnic_omr import cli
import test_pipeline
from test_pipeline import mxl, ROOT

HAS_PDF = all(importlib.util.find_spec(m) for m in ('pdfplumber','pypdf','reportlab'))


def horizontal(y):
    return dict(orientation='h',top=y,bottom=y,x0=40,x1=460,width=420)


def vertical(x,a,b):
    return dict(orientation='v',top=a,bottom=b,x0=x,x1=x,width=0,linewidth=.7)


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.lines=[horizontal(y) for y in (100,105,110,115,120)]
        self.staff=staff_groups(self.lines,500)[0]

    def test_only_full_staff_aligned_dash_column_repaired(self):
        edges=self.lines+[vertical(200,a,b) for a,b in ((100,103.75),(107.5,111.25),(115,118.75))]
        edges += [vertical(250,100,120),vertical(300,100,115)] # bar and stem
        edges += [vertical(350,a,b) for a,b in ((103,105),(108,110),(113,115))] # articulation-like
        evidence=staff_evidence(edges,[],self.staff)
        self.assertEqual([r['x'] for r in evidence['repairs']],[200])
        self.assertEqual(evidence['barlines'],[200,250])

    def test_irregular_staff_and_unequal_width_rejected(self):
        self.assertEqual(staff_groups([horizontal(y) for y in (100,105,110,116,120)],500),[])
        self.lines[2]['x1']=440
        self.assertEqual(staff_groups(self.lines,500),[])

    def test_meter_requires_music_font_alignment_and_unique_pair(self):
        def digit(text,x,y,font='Maestro'):
            return dict(text=text,x0=x,x1=x+5,top=y,fontname=font,size=20)
        chars=[digit('4',220,105),digit('8',220,115),digit('3',280,105,'Times'),digit('4',280,115,'Times')]
        self.assertEqual([(m['beats'],m['beat_type']) for m in staff_evidence([],chars,self.staff)['meters']],[(4,8)])
        chars.append(digit('4',220,115))
        self.assertEqual(staff_evidence([],chars,self.staff)['meters'],[])

    def test_review_flags_absent_signature_without_modifying_xml(self):
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/'score.xml';path.write_text('<score-partwise><part><measure><attributes><time><beats>6</beats><beat-type>8</beat-type></time></attributes></measure></part></score-partwise>')
            original=path.read_bytes()
            evidence={'pages':[{'page':3,'staves':[{'meters':[{'x':100,'beats':6,'beat_type':8},{'x':200,'beats':4,'beat_type':8}]}]}]}
            report=meter_review(evidence,[path])
            self.assertEqual([m['missing_in_exports'] for m in report['meters']],[False,True])
            self.assertEqual(path.read_bytes(),original)


@unittest.skipUnless(HAS_PDF,'Optional PDF dependencies not installed')
class PdfTests(unittest.TestCase):
    def test_independent_pdf_overlay_preserves_source_and_unaffected_page(self):
        from reportlab.pdfgen import canvas
        from pypdf import PdfReader
        with tempfile.TemporaryDirectory() as t:
            source=Path(t)/'source.pdf';target=Path(t)/'prepared.pdf'
            c=canvas.Canvas(str(source),pagesize=(500,500))
            for y in (100,105,110,115,120):c.line(40,500-y,460,500-y)
            for a,b in ((100,103.75),(107.5,111.25),(115,118.75)):c.line(200,500-a,200,500-b)
            c.showPage();c.drawString(40,400,'Independent unchanged page');c.save()
            digest=hashlib.sha256(source.read_bytes()).digest()
            report=prepare_pdf(source,target)
            self.assertEqual(report['dashed_barlines_reinforced'],1)
            self.assertEqual(hashlib.sha256(source.read_bytes()).digest(),digest)
            a,b=PdfReader(source),PdfReader(target)
            self.assertEqual(len(a.pages),len(b.pages))
            self.assertEqual(a.pages[1].get_contents().get_data(),b.pages[1].get_contents().get_data())
            with self.assertRaises(FileExistsError):prepare_pdf(source,target)

    def test_raster_and_rotated_pages_not_repaired(self):
        from reportlab.pdfgen import canvas
        from reportlab.lib.utils import ImageReader
        from PIL import Image
        from pypdf import PdfReader, PdfWriter
        with tempfile.TemporaryDirectory() as t:
            source=Path(t)/'source.pdf';target=Path(t)/'prepared.pdf'
            c=canvas.Canvas(str(source),pagesize=(500,500));c.drawImage(ImageReader(Image.new('RGB',(5,5),'white')),20,20,5,5);c.showPage();c.drawString(20,20,'Rotation');c.save()
            reader=PdfReader(source);writer=PdfWriter();writer.add_page(reader.pages[0]);writer.add_page(reader.pages[1].rotate(90))
            rotated=Path(t)/'rotated.pdf'
            with rotated.open('wb') as f:writer.write(f)
            report=prepare_pdf(rotated,target)
            self.assertEqual(report['status'],'unchanged');self.assertFalse(target.exists())
            self.assertTrue(all(p['status']=='skipped_image_or_rotation' for p in report['pages']))


class PreparationPipelineTests(unittest.TestCase):
    def setUp(self):
        self.helper=test_pipeline.PipelineTests();self.helper.setUp();self.addCleanup(self.helper.doCleanups)

    def test_enhanced_input_used_and_original_preserved(self):
        h=self.helper;mxl(h.root/'movement.mxl',h.xml)
        command=h.engine("import sys,pathlib,shutil\na=sys.argv;assert pathlib.Path(a[-1]).name=='recognition-prepared.pdf';out=pathlib.Path(a[a.index('-output')+1]);shutil.copy2(pathlib.Path(__file__).with_name('movement.mxl'),out/'result.mxl')")
        args=h.arguments(command);args.preprocess='required'
        def prep(source,destination):
            destination.write_bytes(b'%PDF-enhanced fixture')
            return {'status':'prepared','dashed_barlines_reinforced':1,'pages':[]}
        with patch.object(cli,'prepare_pdf',side_effect=prep),redirect_stdout(io.StringIO()):cli.convert(args)
        run=next(args.output.iterdir());m=json.loads((run/'manifest.json').read_text())
        self.assertEqual(m['recognition_input'],'recognition-prepared.pdf')
        self.assertEqual((run/'source.pdf').read_bytes(),args.pdf.read_bytes())
        self.assertTrue((run/'source-review.md').exists())

    def test_required_failure_stops_engine_auto_falls_back(self):
        h=self.helper;mxl(h.root/'movement.mxl',h.xml)
        command=h.engine("import sys,pathlib,shutil\na=sys.argv;assert pathlib.Path(a[-1]).name=='source.pdf';out=pathlib.Path(a[a.index('-output')+1]);shutil.copy2(pathlib.Path(__file__).with_name('movement.mxl'),out/'result.mxl')")
        args=h.arguments(command);args.preprocess='required'
        with patch.object(cli,'prepare_pdf',side_effect=ImportError('dependency missing')),redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError,'预处理失败'):cli.convert(args)
            failed=next(args.output.iterdir());self.assertFalse((failed/'audiveris.log').exists())
            args.preprocess='auto';self.assertEqual(cli.convert(args),0)
        success=next(r for r in args.output.iterdir() if r!=failed)
        self.assertEqual(json.loads((success/'preprocessing.json').read_text())['status'],'skipped')

class FilledRectangleTests(unittest.TestCase):
    def test_filled_rectangles_make_single_centerline(self):
        from types import SimpleNamespace
        from ethnic_omr.preprocess import normalized_edges
        rects=[dict(x0=40,x1=460,top=y,bottom=y+.48,width=420,height=.48) for y in (100,105,110,115,120)]
        page=SimpleNamespace(rects=rects,edges=[dict(object_type='rect_edge',orientation='h',top=y,x0=40,x1=460,width=420) for y in (100,100.48,105,105.48)])
        edges=normalized_edges(page)
        self.assertEqual(len(edges),5)
        groups=staff_groups(edges,500)
        self.assertEqual(len(groups),1);self.assertAlmostEqual(groups[0]['top'],100.24)

    def test_opus_meter_and_multidigit_rest_require_geometry(self):
        from ethnic_omr.preprocess import source_marks
        staff={'left':40,'right':460,'top':100,'bottom':120,'gap':5}
        def char(text,x,y,font='OpusStd'):
            return dict(text=text,x0=x,x1=x+5,top=y,size=20,fontname=font)
        chars=[char('2',50,100),char('4',50,110),char('1',220,87),char('3',225,87),char('m',200,129,'OpusTextStd'),char('f',205,129,'OpusTextStd')]
        self.assertEqual(staff_evidence([],chars,staff)['meters'][0]['beats'],2)
        bar=dict(x0=200,x1=250,width=50,top=108.3,bottom=111.7,height=3.4)
        caps=[dict(x0=x-.5,x1=x+.5,width=1,top=105,bottom=115,height=10) for x in (200,250)]
        marks=source_marks(chars,[bar]+caps,staff)
        self.assertEqual(marks['multiple_rests'][0]['count'],13)
        self.assertEqual(marks['dynamics'][0]['text'],'mf')
        self.assertFalse(source_marks(chars,[bar]+caps[:1],staff)['multiple_rests'])
        self.assertFalse(source_marks(chars,[bar],staff)['multiple_rests'])

    def test_rest_inventory_includes_multiplicity_and_dynamics_are_semantic(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'score.xml';p.write_text('<score-partwise><part><measure><direction><direction-type><words>mf</words></direction-type></direction><attributes><measure-style><multiple-rest>5</multiple-rest></measure-style></attributes></measure></part></score-partwise>')
            prep={'pages':[{'page':1,'staves':[{'meters':[],'dynamics':[{'text':'mf'}],'multiple_rests':[{'count':5},{'count':5}]}]}]}
            report=meter_review(prep,[p])
            self.assertTrue(report['dynamics'][0]['missing_in_exports'])
            self.assertFalse(report['rest_count_inventory_matches'])

class RasterPipelineTests(unittest.TestCase):
    def test_font_risk_auto_selects_raster_without_changing_original(self):
        h=test_pipeline.PipelineTests();h.setUp();self.addCleanup(h.doCleanups)
        mxl(h.root/'movement.mxl',h.xml)
        command=h.engine("import sys,pathlib,shutil\na=sys.argv;assert pathlib.Path(a[-1]).suffix=='.tif';out=pathlib.Path(a[a.index('-output')+1]);shutil.copy2(pathlib.Path(__file__).with_name('movement.mxl'),out/'result.mxl')")
        args=h.arguments(command);args.preprocess='required';args.renderer='auto';args.recognition_dpi=300
        def raster(source,folder,dpi,timeout):
            folder.mkdir();p=folder/'recognition.tif';p.write_bytes(b'fixture');return p
        evidence={'status':'unchanged','pages':[],'font_mismatches':[{'font':'independent malformed fixture'}]}
        with patch.object(cli,'prepare_pdf',return_value=evidence),patch.object(cli,'raster_input',side_effect=raster),patch.object(cli.shutil,'which',return_value='/fixture/tool'),redirect_stdout(io.StringIO()):
            cli.convert(args)
        run=next(args.output.iterdir());manifest=json.loads((run/'manifest.json').read_text())
        self.assertEqual(manifest['renderer']['used'],'poppler')
        self.assertEqual((run/'source.pdf').read_bytes(),args.pdf.read_bytes())

    def test_missing_poppler_stops_font_risk_instead_of_native_fallback(self):
        h=test_pipeline.PipelineTests();h.setUp();self.addCleanup(h.doCleanups)
        args=h.arguments('fixture');args.preprocess='required';args.renderer='auto'
        evidence={'status':'unchanged','pages':[],'font_mismatches':[{'font':'fixture'}]}
        with patch.object(cli,'find_audiveris',return_value=['fixture']),patch.object(cli,'prepare_pdf',return_value=evidence),patch.object(cli.shutil,'which',return_value=None),redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError,'Poppler'):cli.convert(args)
        self.assertFalse(next(args.output.iterdir()).joinpath('audiveris.log').exists())

class InitialMeterTests(unittest.TestCase):
    def test_restore_only_missing_opening_meter_and_preserve_notes(self):
        from ethnic_omr.preprocess import restore_initial_meter
        import xml.etree.ElementTree as E
        data=b'<score-partwise><part><measure number="1"><attributes><divisions>4</divisions><clef/></attributes><note><duration>8</duration></note></measure></part></score-partwise>'
        prep={'pages':[{'page':1,'staves':[{'left':40,'gap':5,'meters':[{'x':60,'beats':2,'beat_type':4,'evidence':'independent fixture'}]}]}]}
        result,audit=restore_initial_meter(data,prep)
        self.assertEqual(len(audit),1)
        self.assertEqual(E.fromstring(result).findtext('.//beats'),'2')
        self.assertEqual(E.tostring(E.fromstring(data).find('.//note')),E.tostring(E.fromstring(result).find('.//note')))
        self.assertEqual(restore_initial_meter(result,prep),(result,[]))
        self.assertEqual(restore_initial_meter(data.replace(b'<clef/>',b'<staves>2</staves>'),prep),(data.replace(b'<clef/>',b'<staves>2</staves>'),[]))
        prep['pages'][0]['staves'][0]['meters'][0]['x']=300
        self.assertEqual(restore_initial_meter(data,prep),(data,[]))


class FragmentedStaffGeometryTests(unittest.TestCase):
    def test_merge_measure_segments_not_separate_columns(self):
        from ethnic_omr.preprocess import merge_staff_segments, staff_groups
        def h(y, left, right):
            return dict(orientation='h',top=y,bottom=y,x0=left,x1=right,width=right-left)
        edges = [h(y,a,b) for y in (100,105,110,115,120)
                 for a,b in ((50,150),(150.5,250),(250.5,350),(350.5,450))]
        self.assertEqual(staff_groups(edges,500), [])
        groups = staff_groups(merge_staff_segments(edges,500),500)
        self.assertEqual(len(groups),1)
        self.assertEqual((groups[0]['left'],groups[0]['right']),(50,450))
        separated = [h(y,a,b) for y in (100,105,110,115,120)
                     for a,b in ((50,130),(190,270),(330,410))]
        self.assertEqual(staff_groups(merge_staff_segments(separated,500),500), [])


class MisplacedCreditTests(unittest.TestCase):
    def test_only_position_matched_numeric_credit_removed(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch
        from ethnic_omr.preprocess import remove_misplaced_measure_credits
        import xml.etree.ElementTree as E
        data=b'<score-partwise><defaults><scaling><millimeters>12.7</millimeters><tenths>72</tenths></scaling><page-layout><page-height>1600</page-height><page-margins><left-margin>80</left-margin><top-margin>100</top-margin><bottom-margin>100</bottom-margin></page-margins></page-layout></defaults><credit page="1"><credit-words default-x="180" default-y="1312">35</credit-words></credit><credit page="1"><credit-words default-x="180" default-y="1312">36</credit-words></credit><credit page="1"><credit-type>page number</credit-type><credit-words default-x="180" default-y="1312">35</credit-words></credit></score-partwise>'
        prep={'pages':[{'page':1,'status':'vector','height':700,'staves':[{'gap':5,'left':50,'top':100}]}]}
        words=[{'text':'35','x0':50,'top':86,'bottom':94}]
        page=SimpleNamespace(extract_words=lambda:words)
        class Doc:
            pages=[page]
            def __enter__(self):return self
            def __exit__(self,*args):pass
        with patch.dict(sys.modules,{'pdfplumber':SimpleNamespace(open=lambda p:Doc())}):
            result,audit=remove_misplaced_measure_credits(data,'fixture.pdf',prep)
        self.assertEqual(len(audit),1)
        self.assertEqual([c.findtext('credit-words') for c in E.fromstring(result).findall('credit')],['36','35'])

    def test_vector_title_exact_text_and_no_ambiguous_overwrite(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch
        from ethnic_omr.preprocess import restore_vector_title
        import xml.etree.ElementTree as E
        raw=b'<score-partwise><movement-title>Incorrect OCR</movement-title><defaults><scaling><millimeters>12.7</millimeters><tenths>72</tenths></scaling><page-layout><page-height>1600</page-height><page-margins><left-margin>80</left-margin><top-margin>100</top-margin><bottom-margin>100</bottom-margin></page-margins></page-layout></defaults><credit page="1"><credit-words default-x="580" default-y="1400">Incorrect OCR</credit-words></credit><part-list/><part id="P1"><measure/></part></score-partwise>'
        prep={'pages':[{'page':1,'status':'vector','width':500,'height':700,'staves':[{'top':150,'gap':5}]}]}
        words=[{'text':'独立示例','size':22,'fontname':'Test','top':40,'bottom':62,'x0':206,'x1':294}]
        page=SimpleNamespace(extract_words=lambda **kw:words)
        class Doc:
            pages=[page]
            def __enter__(self):return self
            def __exit__(self,*args):pass
        with patch.dict(sys.modules,{'pdfplumber':SimpleNamespace(open=lambda p:Doc())}):
            result,audit=restore_vector_title(raw,raw,'fixture.pdf',prep)
            self.assertEqual(len(audit),1)
            self.assertEqual(E.fromstring(result).findtext('work/work-title'),'独立示例')
            self.assertEqual(E.fromstring(result).findtext('credit/credit-words'),'独立示例')
            different=raw.replace(b'default-x="580"',b'default-x="100"')
            self.assertEqual(restore_vector_title(different,different,'fixture.pdf',prep),(different,[]))
