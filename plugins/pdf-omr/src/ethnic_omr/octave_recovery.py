"""Recover printed, above-staff 8va on whole-measure spans."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
import io
from pathlib import Path
import re
import subprocess
import tempfile
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from .ensemble import read_xml
from .instrument_labels import label_reader, read_labels


@dataclass(frozen=True)
class DashLine:
    left: int
    right: int
    y: int


@dataclass(frozen=True)
class Span:
    part: str
    staff: int
    start: int
    end: int
    page: int
    system: int
    line: DashLine


def staff_geometry(staff):
    lines = staff.findall('lines/line')
    if len(lines) != 5:
        return None
    top = float(lines[0].find('point').get('y'))
    bottom = float(lines[-1].find('point').get('y'))
    gap = (bottom - top) / 4
    return float(staff.get('left')), float(staff.get('right')), top, bottom, gap


def dash_groups(row, x, gap):
    """Find long, approximately periodic groups of short horizontal strokes."""
    group = []
    for match in re.finditer(rb'\x00+', row):
        left, right = match.start() + x, match.end() + x
        width = right - left
        if not .35*gap <= width <= 1.22*gap:
            continue
        if group:
            previous = group[-1]
            step = left - previous[0]
            if (not .95*gap <= step <= 2.8*gap or left - previous[1] < .20*gap
                    or (len(group) > 1 and abs(step - (previous[0] - group[-2][0])) > .23*gap)):
                if len(group) >= 8:
                    yield group
                group = []
        group.append((left, right))
    if len(group) >= 8:
        yield group


def downward_hook(image, right, y, gap):
    x0, x1 = right - max(2, round(.45*gap)), right + 1
    pixels = image.crop((x0, y, x1, y+round(1.65*gap))).tobytes()
    width = x1-x0
    # A thin descending line at a fixed x, terminating well above the staff.
    for x in range(width):
        column = pixels[x::width]
        run = len(column) - len(column.lstrip(b'\x00'))
        if .58*gap <= run <= 1.43*gap and b'\x00' not in column[run:]:
            return True
    return False


def find_dash_lines(image, geometry, above=None):
    left, right, top, _, gap = geometry
    if not 6 <= gap <= 70:
        return []
    x0, x1 = max(0, int(left)), min(image.width, round(right + .5*gap))
    y0 = max(round(top-6*gap), 0 if above is None else round(above+2*gap), 0)
    y1 = round(top-1.1*gap)
    if x1 <= x0 or not 0 <= y0 < y1 < image.height:
        return []
    pixels = image.crop((x0, y0, x1, y1)).tobytes()
    width = x1-x0
    candidates = []
    for i in range(y1-y0):
        y = y0+i
        for group in dash_groups(pixels[i*width:(i+1)*width], x0, gap):
            right = group[-1][1]
            if not downward_hook(image, right, y, gap):
                continue
            # A printed digit is sometimes the first apparent dash at its top.
            # The actual dashes have white space underneath.
            while len(group) >= 8:
                a, b = group[0]
                test = image.crop((a, y+round(.32*gap), b, y+round(.62*gap)))
                if test.getextrema()[0] > 127:
                    break
                group = group[1:]
            if len(group) < 8:
                continue
            left = group[0][0]
            if not any(abs(c.y-y) < .35*gap and abs(c.left-left) < .6*gap
                       and abs(c.right-right) < .6*gap for c in candidates):
                candidates.append(DashLine(left, right, y))
    return candidates


def label_crop(image, line, gap):
    from PIL import ImageOps

    box = (max(0, round(line.left-2.1*gap)), max(0, round(line.y-.25*gap)),
           round(line.left-.10*gap), round(line.y+2.05*gap))
    crop = image.crop(box)
    ink = ImageOps.invert(crop).getbbox()
    if ink is None:
        return None
    width, height = ink[2]-ink[0], ink[3]-ink[1]
    if not (.57*gap <= width <= 1.95*gap and .85*gap <= height <= 1.83*gap):
        return None
    digit_center = box[0] + (ink[0]+ink[2])/2
    return ImageOps.expand(crop.crop(ink), border=20, fill=255), digit_center


def system_starts(measures):
    starts = [0]
    for i, measure in enumerate(measures[1:], 1):
        layout = measure.find('print')
        if layout is not None and any(layout.get(key) == 'yes' for key in ('new-system', 'new-page')):
            starts.append(i)
    return starts


def part_staff_onsets(measure, divisions, staff):
    """Written time in whole notes. Preserve backup and chord semantics."""
    time = Fraction(0)
    onset = None
    onsets = set()
    for child in measure:
        if child.tag in ('note', 'backup', 'forward'):
            if child.tag == 'note' and child.find('grace') is not None:
                if child.findtext('staff', '1') == str(staff):
                    return set()
                continue
            duration = Fraction(child.findtext('duration')) / (4*divisions)
            if child.tag in ('backup', 'forward'):
                time += duration if child.tag == 'forward' else -duration
                onset = None
                if time < 0:
                    return set()
                continue
            chord = child.find('chord') is not None
            if not chord:
                onset = time
                time += duration
            if child.find('pitch') is not None and child.findtext('staff', '1') == str(staff) and onset is not None:
                onsets.add(onset)
    return onsets


def divisions_per_measure(measures):
    current = 0
    values = []
    for measure in measures:
        declarations = [item for item in measure.findall('attributes') if item.find('divisions') is not None]
        if declarations:
            current = int(declarations[-1].findtext('divisions'))
        if len(declarations) > 1 or (declarations and any(
            child.tag in ('note', 'backup', 'forward') for child in list(measure)[:list(measure).index(declarations[0])]
        )):
            # A single global division value is invalid in this measure.
            values.append(0)
        else:
            values.append(current)
    return values


def measure_pitch_bounds(measure, divisions, staff, stack, interline):
    left = int(stack.get('left'))
    right = int(stack.get('right'))
    exported_width = float(measure.get('width')) * interline / 10
    if abs(exported_width - (right-left)) > max(.65*interline, .028*(right-left)):
        return None
    slots = {}
    for slot in stack.findall('slot'):
        onset = Fraction(slot.get('time-offset'))
        # A duplicate onset with different horizontal position is ambiguous.
        x = left + int(slot.get('x-offset'))
        if slots.setdefault(onset, x) != x:
            return None
    onsets = part_staff_onsets(measure, divisions, staff)
    if onsets and onsets.issubset(slots):
        return slots[min(onsets)], slots[max(onsets)], right
    return None


def measure_span(line, digit_center, measures, divisions, staff, stacks, gap, interline):
    start = end = None
    for i, (measure, division, stack) in enumerate(zip(measures, divisions, stacks)):
        if division <= 0:
            return None
        bounds = measure_pitch_bounds(measure, division, staff, stack, interline)
        if bounds is None:
            if start is not None:
                return None
            continue
        first, last, bar = bounds
        if start is None and abs(first-digit_center) <= .88*gap and first <= line.left + .35*gap:
            start = i
        if start is not None and .23*gap <= line.right-last <= 2.65*gap and -.4*gap <= bar-line.right <= 2.55*gap:
            end = i
            break
        if line.right < last:
            return None
    return (start, end) if start is not None and end is not None else None


def collect_label_crops(book_path, temp, measures_by_part):
    from PIL import Image

    images = {}
    recognized_parts = set()
    with ZipFile(book_path) as archive:
        book = read_xml(archive, 'book.xml')
        scores = book.findall('score')
        if len(scores) != 1:
            return {}
        pages = [(s.get('number'), p.get('id'), p) for s in book.findall('sheet') for p in s.findall('page')]
        if [(number, pid) for number, pid, _ in pages] != [
            (p.get('sheet-number'), p.get('sheet-page-id')) for p in scores[0].findall('page')
        ]:
            return {}
        row_count = sum(len(p.findall('system')) for _, _, p in pages)
        starts_by_part = {pid: system_starts(measures) + [len(measures)]
                          for pid, measures in measures_by_part.items()}
        divisions_by_part = {pid: divisions_per_measure(measures) for pid, measures in measures_by_part.items()}
        row_index = 0
        for number, pid, reference in pages:
            if not number or not number.isascii() or not number.isdecimal():
                return {}
            directory = f'sheet#{number}'
            sheet = read_xml(archive, f'{directory}/{directory}.xml')
            interline = float(sheet.find('scale/interline').get('main'))
            physical = sheet.find(f"page[@id='{pid}']")
            if physical is None:
                return {}
            systems = physical.findall('system')
            refs = reference.findall('system')
            if len(systems) != len(refs):
                return {}
            member = f'{directory}/BINARY.png'
            if member not in archive.namelist() or archive.getinfo(member).file_size > 20*1024*1024:
                row_index += len(systems)
                continue
            with Image.open(io.BytesIO(archive.read(member))) as binary:
                if binary.width*binary.height > 32_000_000:
                    row_index += len(systems)
                    continue
                image = binary.convert('L')
            above = None
            for local_index, (system, ref) in enumerate(zip(systems, refs), 1):
                stacks = system.findall('stack')
                parts = system.findall('part')
                if [p.get('id') for p in parts] != [p.get('logical-id') for p in ref.findall('part')]:
                    return {}
                recognized = {mark.get('staff') for mark in system.findall('sig/inters/octave-shift')}
                if None in recognized:
                    return {}
                for part in parts:
                    part_id = 'P' + part.get('id', '')
                    starts = starts_by_part.get(part_id, [])
                    for staff_index, staff in enumerate(part.findall('staff'), 1):
                        if staff.get('id') in recognized:
                            recognized_parts.add(part_id)
                        geometry = staff_geometry(staff)
                        if geometry is None:
                            above = None
                            continue
                        gap = geometry[-1]
                        if len(starts) == row_count+1 and starts[row_index+1]-starts[row_index] == len(stacks):
                            first, last = starts[row_index:row_index+2]
                            measures = measures_by_part[part_id][first:last]
                            divisions = divisions_by_part[part_id][first:last]
                            for line in find_dash_lines(image, geometry, above):
                                label = label_crop(image, line, gap)
                                if label is None:
                                    continue
                                crop, center = label
                                bounds = measure_span(line, center, measures, divisions, staff_index, stacks,
                                                      gap, interline)
                                if bounds is not None:
                                    destination = temp / f'octave-{len(images)}.png'
                                    crop.save(destination)
                                    images[destination.name] = (destination, Span(
                                        part_id, staff_index, first+bounds[0], first+bounds[1],
                                        int(number), local_index, line
                                    ))
                        above = geometry[-2]
                row_index += 1
    return {name: item for name, item in images.items() if item[1].part not in recognized_parts}


def octave_direction(measure, staff, kind):
    index = 0
    while index < len(measure) and measure[index].tag in ('print', 'attributes'):
        index += 1
    direction = ET.Element('direction', placement='above')
    direction_type = ET.SubElement(direction, 'direction-type')
    ET.SubElement(direction_type, 'octave-shift', type=kind, size='8', number='1')
    if staff > 1 or any(note.find('staff') is not None for note in measure.findall('note')):
        ET.SubElement(direction, 'staff').text = str(staff)
    measure.insert(index, direction)


def raise_octave(measures, staff, first, last):
    """Raise written pitch data for playback, adding MusicXML display shift."""
    if last+1 >= len(measures):
        return 0
    pitches = []
    ties = defaultdict(int)
    effective_octave = '0'
    for measure in measures[:first]:
        for clef in measure.findall('attributes/clef'):
            if clef.get('number', '1') == str(staff):
                effective_octave = clef.findtext('clef-octave-change', '0')
    if effective_octave != '0':
        return 0
    for measure in measures[first:last+1]:
        for clef in measure.findall('attributes/clef'):
            if (clef.get('number', '1') == str(staff)
                    and clef.findtext('clef-octave-change', '0') != '0'):
                return 0
        for note in measure.findall('note'):
            if note.findtext('staff', '1') != str(staff):
                continue
            pitch = note.find('pitch')
            if pitch is None:
                if note.find('rest') is None:
                    return 0
                continue
            octave = pitch.find('octave')
            if octave is None or octave.text not in tuple(map(str, range(9))):
                return 0
            pitch_id = (note.findtext('voice', ''), pitch.findtext('step'),
                        pitch.findtext('alter', '0'), octave.text)
            types = {tie.get('type') for tie in note.findall('tie') + note.findall('notations/tied')}
            if 'stop' in types:
                ties[pitch_id] -= 1
                if ties[pitch_id] < 0:
                    return 0
            if 'start' in types:
                ties[pitch_id] += 1
            pitches.append(octave)
    if not pitches or any(ties.values()):
        return 0
    for octave in pitches:
        octave.text = str(int(octave.text)+1)
    octave_direction(measures[first], staff, 'down')
    octave_direction(measures[last+1], staff, 'stop')
    return len(pitches)


def same_printed_digit(first, second):
    from PIL import Image, ImageChops, ImageOps

    normalized = []
    for path in (first, second):
        with Image.open(path) as image:
            inverted = ImageOps.invert(image.convert('L'))
            normalized.append(inverted.crop(inverted.getbbox()).resize((32, 40), Image.Resampling.NEAREST))
    intersection = ImageChops.darker(*normalized).histogram()[255]
    union = ImageChops.lighter(*normalized).histogram()[255]
    return union > 0 and intersection / union >= .82


def confirmed_spans(images, readings):
    recognized = {}
    conflicts = set()
    for reading in readings:
        filename = reading.get('file')
        label = re.sub(r'\s+', '', reading['text']).casefold()
        if filename not in images or reading['confidence'] < .70:
            continue
        if label in {'8', '8va', '(8)', '(8va)'}:
            recognized[filename] = label
        else:
            conflicts.add(filename)
    confirmed = {images[name][1]: f'OCR {label}' for name, label in recognized.items()}
    # Many engravers repeat a bare 8 at the following line. Only accept a
    # visually identical glyph next to a directly read 8 on this exact staff,
    # with both lines and endpoints already checked independently.
    for name, (path, span) in images.items():
        if name in recognized or name in conflicts:
            continue
        for other, label in recognized.items():
            anchor_path, anchor = images[other]
            if (label == '8' and span.part == anchor.part and span.staff == anchor.staff and span.page == anchor.page
                    and abs(span.system-anchor.system) == 1
                    and (span.end+1 == anchor.start or anchor.end+1 == span.start)
                    and same_printed_digit(path, anchor_path)):
                confirmed[span] = 'same printed 8 as adjacent system'
                break
    return confirmed


def recover_octave_shifts(data: bytes, book_path: Path, support: Path):
    """Apply only explicitly recognized 8va with visually proven endpoints."""
    root = ET.fromstring(data)
    measures = {part.get('id'): part.findall('measure') for part in root.findall('part')
                if part.find('.//octave-shift') is None and part.find('.//transpose') is None}
    if not measures:
        return data, []
    try:
        reader = label_reader(support)
        if not reader:
            return data, []
        with tempfile.TemporaryDirectory(prefix='omr-octave-labels-') as folder:
            temp = Path(folder)
            images = collect_label_crops(book_path, temp, measures)
            if not images:
                return data, []
            readings = read_labels(reader, images, temp)
            confirmed = confirmed_spans(images, readings)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ImportError,
            ZeroDivisionError, ET.ParseError, BadZipFile, subprocess.SubprocessError):
        return data, []
    spans = defaultdict(dict)
    for span in confirmed:
        spans[(span.part, span.staff)].setdefault((span.start, span.end), span)
    audit = []
    for (pid, staff), candidates in spans.items():
        ranges = []
        for span in sorted(candidates.values(), key=lambda item: (item.start, item.end)):
            if ranges and span.start <= ranges[-1][-1].end:
                # Overlapping separate lines are ambiguous for one staff.
                ranges = []
                break
            if ranges and span.start == ranges[-1][-1].end+1:
                ranges[-1].append(span)
            else:
                ranges.append([span])
        for evidence in ranges:
            first, last = evidence[0].start, evidence[-1].end
            count = raise_octave(measures[pid], staff, first, last)
            if count:
                audit.append({'action': 'restore_octave_shift', 'part': pid, 'staff': staff,
                              'start_measure': measures[pid][first].get('number'),
                              'end_measure': measures[pid][last].get('number'),
                              'start_index': first+1, 'end_index': last+1, 'raised_notes': count,
                              'evidence': [{'page': span.page, 'system': span.system, 'label': confirmed[span],
                                            'dash_line_px': [span.line.left, span.line.y, span.line.right]}
                                           for span in evidence]})
    return (ET.tostring(root, encoding='utf-8', xml_declaration=True) if audit else data), audit
