"""Synthetic printed notation and handwritten markup, without private scores."""
import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

from ethnic_omr.preprocess import clean_colored_notes, prepare_pdf


HAS_PDF = all(importlib.util.find_spec(m) for m in ('pdfplumber', 'pypdf', 'reportlab', 'PIL'))


@unittest.skipUnless(HAS_PDF, 'Optional PDF dependencies not installed')
class HandwrittenMarksTests(unittest.TestCase):
    def test_pdf_annotation_layer_excluded_only_on_recognition_copy(self):
        from pypdf import PdfReader, PdfWriter
        from pypdf.annotations import Link, Text
        from pypdf.generic import DictionaryObject, NameObject, RectangleObject, ArrayObject, FloatObject
        from reportlab.pdfgen import canvas

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            base, source, prepared = (folder / name for name in ('base.pdf', 'source.pdf', 'prepared.pdf'))
            c = canvas.Canvas(str(base), pagesize=(500, 500))
            for y in (100, 105, 110, 115, 120):
                c.line(50, 500-y, 450, 500-y)
            c.drawString(50, 460, 'Independent printed score')
            c.save()
            writer = PdfWriter(clone_from=base)
            writer.add_annotation(0, Text(rect=(100, 200, 120, 220), text='review note'))
            writer.add_annotation(0, DictionaryObject({
                NameObject('/Type'): NameObject('/Annot'),
                NameObject('/Subtype'): NameObject('/Ink'),
                NameObject('/Rect'): RectangleObject((90, 200, 150, 260)),
                NameObject('/InkList'): ArrayObject([ArrayObject([FloatObject(v) for v in (90, 200, 150, 260)])]),
            }))
            writer.add_annotation(0, Link(rect=(50, 450, 100, 470), url='https://example.invalid/'))
            writer.write(source)
            original = source.read_bytes()
            report = prepare_pdf(source, prepared)
            self.assertEqual(report['status'], 'prepared')
            self.assertEqual(report['excluded_annotations'], 2)
            self.assertEqual(source.read_bytes(), original)
            output = PdfReader(prepared).pages[0]
            self.assertEqual([obj.get_object()['/Subtype'] for obj in output['/Annots']], ['/Link'])
            self.assertEqual(output.get_contents().get_data(), PdfReader(source).pages[0].get_contents().get_data())

    @staticmethod
    def score_image():
        from PIL import Image, ImageDraw
        image = Image.new('RGB', (1000, 1000), 'white')
        draw = ImageDraw.Draw(image)
        for y in (180, 600):
            for line in range(5):
                draw.line((100, y+line*10, 800, y+line*10), fill='black', width=2)
            # Black notehead/stem, and coloured notation legally near the staff.
            draw.ellipse((220,y-20,232,y-11), fill='black')
            draw.line((225,y-16,240,y-16), fill='black')
            draw.line((232,y-15,232,y-48), fill='black', width=2)
            draw.ellipse((350,y-24,365,y-14), fill='blue')
            draw.text((400,y+53), 'mf', fill='red')
        draw.text((300,50), 'Title', fill='red')
        draw.line((300,380,340,410,365,385), fill='blue', width=5)
        draw.line((925,300,940,350,960,320), fill='red', width=5)
        draw.line((500,390,535,410), fill='black', width=5)
        return image

    def test_isolated_colored_marks_removed_but_music_and_neutral_ink_preserved(self):
        image = self.score_image()
        gray = image.convert('L')
        filtered, report = clean_colored_notes(image)
        self.assertEqual(len(report), 2)
        self.assertEqual(filtered.getpixel((320,395)), 255)
        self.assertEqual(filtered.getpixel((940,350)), 255)
        for box in ((0,0,1000,280), (100,540,800,720), (495,380,545,420)):
            self.assertEqual(filtered.crop(box).tobytes(), gray.crop(box).tobytes())
        self.assertEqual(clean_colored_notes(gray)[1], [])

    def test_no_geometry_or_crossing_protected_boundary_leaves_ink(self):
        from PIL import Image, ImageDraw
        blank = Image.new('RGB', (1000, 1000), 'white')
        ImageDraw.Draw(blank).line((300,380,365,410), fill='blue', width=6)
        self.assertEqual(clean_colored_notes(blank)[1], [])
        image = self.score_image()
        ImageDraw.Draw(image).line((500,240,500,420), fill='red', width=6)
        filtered, _ = clean_colored_notes(image)
        self.assertEqual(filtered.getpixel((500,390)), image.convert('L').getpixel((500,390)))

    def test_embedded_rgb_scan_activates_cleanup(self):
        from reportlab.pdfgen import canvas
        from reportlab.lib.utils import ImageReader
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'scan.pdf'
            c = canvas.Canvas(str(source), pagesize=(500,500))
            c.drawImage(ImageReader(self.score_image()), 0, 0, 500, 500)
            c.save()
            report = prepare_pdf(source, Path(temp) / 'prepared.pdf')
            self.assertTrue(report['pages'][0]['colored_note_candidate'])

    @unittest.skipUnless(shutil.which('pdftoppm'), 'Poppler unavailable')
    def test_vector_marks_and_actual_rendering_pipeline(self):
        from PIL import Image
        from reportlab.pdfgen import canvas
        from ethnic_omr.cli import raster_input
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            source = folder / 'vector.pdf'
            c = canvas.Canvas(str(source), pagesize=(500,500))
            for y in (100, 300):
                c.setStrokeColorRGB(0,0,0)
                for line in range(5):
                    c.line(50,500-y-line*5,400,500-y-line*5)
                c.setFillColorRGB(0,0,0)
                c.ellipse(100,500-y-15,108,500-y-9,fill=1)
            c.setStrokeColorRGB(0,0,1)
            c.setLineWidth(2)
            c.line(170,290,190,275)
            c.line(190,275,205,295)
            c.save()
            report = prepare_pdf(source, folder / 'prepared.pdf')
            self.assertTrue(report['pages'][0]['colored_note_candidate'])
            cleanup = []
            result = raster_input(source, folder/'render', 144, 30,
                                  colored_pages={1}, cleanup_report=cleanup)
            self.assertEqual(len(cleanup[0]['regions']), 1)
            with Image.open(result) as page:
                self.assertEqual(page.getpixel((380,450)), 255)
                self.assertLess(page.getpixel((600,200)), 150)
