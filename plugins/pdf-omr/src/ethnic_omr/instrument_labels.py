"""Resolve printed instrument names using repeated staff-margin evidence."""
from __future__ import annotations

from collections import defaultdict
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

from .ensemble import read_xml


# Concert-pitch instruments with unambiguous short labels and staff clefs.
INSTRUMENTS = {
    'piano': ('Piano', 'Pno.', 1, ('TREBLE', 'BASS'), {'pno', 'piano', '钢琴', '鋼琴'}),
    'violin': ('Violin', 'Vln.', 41, ('TREBLE',), {'vln', 'vn', 'violin', '小提琴'}),
    'viola': ('Viola', 'Vla.', 42, ('ALTO',), {'vla', 'viola', '中提琴'}),
    'cello': ('Violoncello', 'Vc.', 43, ('BASS',), {'vc', 'vlc', 'cello', 'violoncello', '大提琴'}),
    'flute': ('Flute', 'Fl.', 74, ('TREBLE',), {'fl', 'flute', '长笛', '長笛'}),
    'oboe': ('Oboe', 'Ob.', 69, ('TREBLE',), {'ob', 'oboe', '双簧管', '雙簧管'}),
    'bassoon': ('Bassoon', 'Bsn.', 71, ('BASS',), {'bsn', 'bassoon', '大管'}),
}
ALIASES = {alias: instrument for instrument, spec in INSTRUMENTS.items() for alias in spec[-1]}
LETTER_CONFUSIONS = {'vin': 'violin', 'fi': 'flute'}
GENERIC = {'', 'voice', 'part', 'instrument', 'staff'}


def label_key(label):
    return re.sub(r'[.\s]+', '', label).casefold()


def select_label(readings, existing):
    """Require uncontradicted, repeatable OCR at the same physical position."""
    by_instrument = defaultdict(list)
    for sample, label, confidence, clefs in readings:
        key = label_key(label)
        instrument = ALIASES.get(key) or LETTER_CONFUSIONS.get(key)
        if instrument and confidence >= .75:
            if clefs != INSTRUMENTS[instrument][3]:
                return None, []
            by_instrument[instrument].append((sample, label, key in ALIASES))
    if len(by_instrument) != 1:
        return None, []
    instrument, evidence = next(iter(by_instrument.items()))
    if existing and existing != instrument:
        return None, []
    sheets = {sample[0] for sample, _, _ in evidence}
    systems = {sample for sample, _, _ in evidence}
    exact = {sample for sample, _, explicit in evidence if explicit}
    if len(exact) >= 2 or (len(systems) >= 3 and len(sheets) >= 2):
        return instrument, [{'page': sample[0], 'system': sample[1], 'text': label}
                            for sample, label, _ in evidence]
    return None, []


def part_label_box(staves):
    first = staves[0].findall('lines/line')
    last = staves[-1].findall('lines/line')
    if len(first) != 5 or len(last) != 5:
        return None
    top = float(first[0].find('point').get('y'))
    gap = (float(first[-1].find('point').get('y')) - top) / 4
    if gap <= 0:
        return None
    center = (top + float(last[-1].find('point').get('y'))) / 2
    right = round(min(float(s.get('left')) for s in staves) - 1.1 * gap)
    if right <= 0:
        return None
    return (max(0, right - round(12 * gap)), max(0, round(center - 1.35 * gap)),
            right, round(center + 1.35 * gap))


def crop_labels(book_path, folder, candidates):
    from PIL import Image, ImageOps

    images = {}
    sample_counts = defaultdict(int)
    with ZipFile(book_path) as archive:
        book = read_xml(archive, 'book.xml')
        if len(book.findall('score')) != 1:
            return images
        for sheet in book.findall('sheet')[:12]:
            number = sheet.get('number', '')
            if not number.isascii() or not number.isdecimal():
                continue
            directory = f'sheet#{number}'
            member = f'{directory}/BINARY.png'
            if member not in archive.namelist() or archive.getinfo(member).file_size > 20 * 1024 * 1024:
                continue
            sheet_xml = read_xml(archive, f'{directory}/sheet#{number}.xml')
            with Image.open(io.BytesIO(archive.read(member))) as image:
                if image.width * image.height > 32_000_000:
                    continue
                gray = image.convert('L')
                for ordinal, system in enumerate(sheet_xml.findall('page/system'), 1):
                    clef_kinds = {c.get('id'): c.get('kind') for c in system.findall('sig/inters/clef')}
                    for part in system.findall('part'):
                        pid = 'P' + part.get('id', '')
                        if pid not in candidates or sample_counts[pid] >= 12:
                            continue
                        staves = part.findall('staff')
                        if not staves:
                            continue
                        box = part_label_box(staves)
                        if box is None or box[2] >= gray.width or box[3] >= gray.height:
                            continue
                        clefs = tuple(clef_kinds.get(staff.findtext('header/clef')) for staff in staves)
                        crop = gray.crop(box)
                        if crop.getextrema()[0] > 170:
                            continue
                        path = folder / f'label-{len(images)}.png'
                        ImageOps.expand(crop, border=16, fill=255).save(path)
                        sample_counts[pid] += 1
                        images[path.name] = (path, pid, (int(number), ordinal), clefs)
    return images


def label_reader(support: Path):
    tesseract = shutil.which('tesseract')
    if tesseract:
        return 'tesseract', tesseract
    if sys.platform == 'darwin':
        for helper in (support/'ReadPartLabels.swift', support/'scripts/ReadPartLabels.swift'):
            if helper.is_file():
                select = subprocess.run(['/usr/bin/xcode-select', '-p'], capture_output=True, timeout=5)
                if select.returncode == 0:
                    return 'vision', str(helper)
    return None


def read_labels(reader, images, folder):
    kind, executable = reader
    if kind == 'vision':
        env = dict(os.environ, CLANG_MODULE_CACHE_PATH=str(folder/'module-cache'))
        result = subprocess.run(['/usr/bin/swift', executable, *(str(item[0]) for item in images.values())],
                                env=env, capture_output=True, timeout=45, check=True)
        return json.loads(result.stdout)
    rows = []
    deadline = time.monotonic() + 40
    for filename, (path, *_) in images.items():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        result = subprocess.run(
            [executable, str(path), 'stdout', '--psm', '7', '-l', 'eng', 'tsv'],
            capture_output=True, encoding='utf-8', errors='replace', timeout=min(5, remaining), check=True,
        )
        words = [line.split('\t', 11) for line in result.stdout.splitlines()[1:] if line.startswith('5\t')]
        words = [w for w in words if len(w) == 12 and w[-1].strip()]
        if words:
            rows.append({'file': filename, 'text': ' '.join(w[-1] for w in words),
                         'confidence': min(float(w[-2]) for w in words) / 100})
    return rows


def apply_name(part, instrument):
    name, abbreviation, program, _, _ = INSTRUMENTS[instrument]
    part.find('part-name').text = name
    short = part.find('part-abbreviation')
    if short is not None:
        short.text = abbreviation
    # Update only the single Voice Oohs placeholder assigned by the OMR
    # engine. Keep explicit MusicXML instruments and MIDI assignments.
    instruments = part.findall('score-instrument')
    midi = part.findall('midi-instrument')
    if (len(instruments) == len(midi) == 1 and instruments[0].get('id') == midi[0].get('id')
            and instruments[0].findtext('instrument-name') == 'Voice Oohs'
            and midi[0].findtext('midi-program') == '54'):
        instruments[0].find('instrument-name').text = name
        midi[0].find('midi-program').text = str(program)


def recover_instrument_labels(data, book_path, support):
    root = ET.fromstring(data)
    parts = {p.get('id'): p for p in root.findall('part-list/score-part') if p.find('part-name') is not None}
    candidates = {}
    for pid, part in parts.items():
        current = part.findtext('part-name', '')
        key = label_key(current)
        installed = ALIASES.get(key)
        if key in GENERIC or (installed and current != INSTRUMENTS[installed][0]):
            candidates[pid] = installed
    if len(parts) < 2 or not candidates:
        return data, []
    try:
        reader = label_reader(support)
        if reader is None:
            return data, []
        with tempfile.TemporaryDirectory(prefix='omr-part-labels-') as temp:
            folder = Path(temp)
            images = crop_labels(book_path, folder, candidates)
            if not images:
                return data, []
            rows = read_labels(reader, images, folder)
    except (OSError, ValueError, AttributeError, KeyError, ImportError, ET.ParseError, BadZipFile,
            subprocess.SubprocessError):
        return data, []

    readings = defaultdict(list)
    for row in rows:
        if row['file'] in images:
            _, pid, sample, clefs = images[row['file']]
            readings[pid].append((sample, row['text'], row['confidence'], clefs))
    audit = []
    for pid, existing in candidates.items():
        instrument, evidence = select_label(readings[pid], existing)
        if instrument:
            part = parts[pid]
            old = part.findtext('part-name', '')
            apply_name(part, instrument)
            audit.append({'action': 'restore_ensemble_part_name', 'part': pid, 'old': old,
                          'name': part.findtext('part-name'), 'margin_labels': evidence,
                          'ocr': reader[0]})
    return (ET.tostring(root, encoding='utf-8', xml_declaration=True) if audit else data), audit
