"""Remove Audiveris placeholder rests from falsely compressed 4/4 bars."""
from __future__ import annotations

import io
from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

from .ensemble import read_xml
from .musicxml import decimal, positive_integer


def four_beat_measures(measures):
    """Yield the constant divisions for each unambiguous 4/4 measure."""
    divisions = None
    meter = None
    for measure in measures:
        timing_started = False
        timing_changed_mid_measure = False
        for item in measure:
            if item.tag in ('note', 'backup', 'forward'):
                timing_started = True
            if item.tag != 'attributes':
                continue
            attributes = item
            value = attributes.findtext('divisions')
            if value is not None:
                next_divisions = positive_integer(value)
                timing_changed_mid_measure |= timing_started and next_divisions != divisions
                divisions = next_divisions
            times = attributes.findall('time')
            if times:
                timing_changed_mid_measure |= timing_started
                meter = (
                    len(times) == 1 and not times[0].get('number')
                    and [x.text for x in times[0].findall('beats')] == ['4']
                    and [x.text for x in times[0].findall('beat-type')] == ['4']
                )
        yield divisions if meter and not timing_changed_mid_measure else None


def is_full_bar(children, capacity):
    """Verify terminal timing and capacity including chord and backup semantics."""
    cursor = peak = 0
    chord_start = None
    pitched = False
    for item in children:
        if item.tag in ('backup', 'forward', 'note'):
            duration = decimal(item.findtext('duration', ''))
            if item.tag == 'note' and item.find('grace') is not None:
                return False
            if duration is None or duration <= 0:
                return False
            if item.tag == 'note':
                if item.get('print-object') != 'no':
                    pitched |= item.find('pitch') is not None or item.find('unpitched') is not None
                if item.find('chord') is not None:
                    if chord_start is None:
                        return False
                    peak = max(peak, chord_start + duration)
                    continue
                chord_start = cursor
            else:
                chord_start = None
            cursor += -duration if item.tag == 'backup' else duration
            if cursor < 0:
                return False
            peak = max(peak, cursor)
    return pitched and cursor == peak == capacity


def placeholder_suffix(first, second, first_divisions, second_divisions):
    """Recognize only the count-one annotation and invisible appended whole rest."""
    if (not first_divisions or not second_divisions or first.get('implicit') == 'yes'
            or second.get('implicit') == 'yes'):
        return ()
    children = list(first)
    if len(children) < 3:
        return ()
    style, rest = children[-2:]
    if (style.tag != 'attributes' or style.attrib or [e.tag for e in style] != ['measure-style']
            or style[0].attrib or [e.tag for e in style[0]] != ['multiple-rest']
            or style[0][0].attrib or (style[0][0].text or '').strip() != '1'
            or rest.tag != 'note' or rest.attrib != {'print-object': 'no'}
            or [e.tag for e in rest] != ['rest', 'duration']
            or rest[0].attrib != {'measure': 'yes'} or len(rest[0])
            or decimal(rest.findtext('duration', '')) != 4 * first_divisions):
        return ()
    cutoff = len(children) - 2
    previous = children[cutoff - 1]
    if (previous.tag == 'backup' and not previous.attrib and [e.tag for e in previous] == ['duration']
            and decimal(previous.findtext('duration', '')) == 4 * first_divisions):
        cutoff -= 1
    if (second.find('attributes/measure-style/multiple-rest') is None
            and is_full_bar(children[:cutoff], 4 * first_divisions)
            and is_full_bar(second, 4 * second_divisions)):
        return tuple(children[cutoff:])
    return ()


def start_of_system(measure):
    if measure.find("print[@new-page='yes']") is not None:
        return 'page'
    if measure.find("print[@new-system='yes']") is not None:
        return 'system'
    return None


def staff_span(staff, x):
    lines = staff.findall('lines/line')
    if len(lines) != 5:
        raise ValueError('Unsupported staff geometry')
    ys = []
    for line in (lines[0], lines[-1]):
        points = [(float(p.get('x')), float(p.get('y'))) for p in line.findall('point')]
        if not points or x < points[0][0] or x > points[-1][0]:
            raise ValueError('Boundary is outside the staff')
        ys.append(round(min(points, key=lambda pair: abs(pair[0] - x))[1]))
    return tuple(ys)


def visible_boundary(image, staves, x, gap):
    """Read aligned, near-solid vertical ink within every staff."""
    spans = [staff_span(staff, x) for staff in staves]
    tolerance = max(1, round(gap / 3))
    if (not spans or x - tolerance < 1 or x + tolerance >= image.width - 1
            or any(top < 0 or bottom >= image.height or bottom - top < 3 * gap
                   for top, bottom in spans)):
        return False
    ink = image.load()
    for column in range(x - tolerance, x + tolerance + 1):
        if all(
            sum(min(ink[column - 1, y], ink[column, y], ink[column + 1, y]) < 80
                for y in range(top, bottom + 1)) * 10 >= 9 * (bottom - top + 1)
            for top, bottom in spans
        ):
            return True
    return False


def confirmed_boundaries(book_path, part_ids, measure_count, breaks, candidates):
    """Map consecutive MusicXML measures to the engine's physical stacks."""
    from PIL import Image

    confirmed = {}
    with ZipFile(book_path) as archive:
        book = read_xml(archive, 'book.xml')
        scores = book.findall('score')
        if len(scores) != 1:
            return {}
        pages = scores[0].findall('page')
        page_numbers = [positive_integer(page.get('sheet-number', '')) for page in pages]
        if page_numbers != list(range(1, len(pages) + 1)):
            return {}
        ordinal = 0
        physical_breaks = []
        for number, page_ref in zip(page_numbers, pages):
            member_prefix = f'sheet#{number}'
            sheet = read_xml(archive, f'{member_prefix}/sheet#{number}.xml')
            page_id = page_ref.get('sheet-page-id')
            physical_pages = sheet.findall('page')
            if len(physical_pages) != 1 or physical_pages[0].get('id') != page_id:
                return {}
            page = physical_pages[0]
            image = None
            for row, system in enumerate(page.findall('system'), 1):
                stack_list = system.findall('stack')
                expected_break = None if ordinal == 0 else ('page' if row == 1 else 'system')
                if not stack_list or ordinal >= measure_count or breaks[ordinal] != expected_break:
                    return {}
                physical_breaks.extend([expected_break] + [None] * (len(stack_list) - 1))
                for index in range(1, len(stack_list)):
                    position = ordinal + index - 1
                    if position not in candidates:
                        continue
                    previous, following = stack_list[index - 1:index + 1]
                    if (previous.get('special') != 'MULTI_REST' or following.get('special')
                            or previous.get('id') != following.get('id')
                            or any(stack.get('expected') != '1' or stack.get('duration') != '1'
                                   for stack in (previous, following))):
                        continue
                    physical_parts = system.findall('part')
                    if [f"P{part.get('id')}" for part in physical_parts] != part_ids:
                        continue
                    gap = float(sheet.find('scale/interline').get('main'))
                    x = round(float(following.get('left')))
                    if (not 3 <= gap <= 100 or abs(float(previous.get('right')) - x) > gap / 5
                            or x - float(previous.get('left')) < 5 * gap
                            or float(following.get('right')) - x < 5 * gap):
                        continue
                    if image is None:
                        filename = f'{member_prefix}/BINARY.png'
                        if archive.getinfo(filename).file_size > 20 * 1024 * 1024:
                            continue
                        try:
                            with Image.open(io.BytesIO(archive.read(filename))) as bitmap:
                                if bitmap.width * bitmap.height > 32_000_000:
                                    continue
                                image = bitmap.convert('L')
                        except Image.DecompressionBombError:
                            continue
                    staves = [staff for part in physical_parts for staff in part.findall('staff')]
                    if len(staves) >= len(part_ids) and visible_boundary(image, staves, x, gap):
                        confirmed[position] = {'page': number, 'system': row, 'boundary_x': x,
                                               'staves_verified': len(staves)}
                ordinal += len(stack_list)
            if image is not None:
                image.close()
        if physical_breaks != breaks:
            return {}
    return confirmed


def recover_merged_measures(data: bytes, book_path: Path) -> tuple[bytes, list[dict]]:
    """Correct false count-one multi-rests with matching 4/4 and raster evidence."""
    try:
        root = ET.fromstring(data)
        parts = root.findall('part')
        if root.tag != 'score-partwise' or len(parts) < 2:
            return data, []
        bars = [part.findall('measure') for part in parts]
        sequence = [m.get('number', '') for m in bars[0]]
        breaks = [start_of_system(m) for m in bars[0]]
        if not sequence or any(
            [m.get('number', '') for m in row] != sequence or [start_of_system(m) for m in row] != breaks
            for row in bars[1:]
        ):
            return data, []
        pairs = {}
        capacities = [list(four_beat_measures(row)) for row in bars]
        for index, (number, following) in enumerate(zip(sequence, sequence[1:])):
            if number != following or breaks[index + 1]:
                continue
            suffixes = [placeholder_suffix(row[index], row[index + 1], div[index], div[index + 1])
                        for row, div in zip(bars, capacities)]
            if all(suffixes):
                pairs[index] = suffixes
        if not pairs:
            return data, []
        confirmed = confirmed_boundaries(book_path, [p.get('id') for p in parts], len(sequence), breaks, pairs)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ImportError, ET.ParseError, BadZipFile):
        return data, []
    if not confirmed:
        return data, []

    expected = []
    number = 1
    for index in range(len(sequence)):
        expected.append(str(number))
        number += index not in confirmed
    confirmed_rests = {suffix[-2].find('measure-style/multiple-rest')
                       for index in confirmed for suffix in pairs[index]}
    renumbered = expected == sequence and all(
        rest in confirmed_rests for rest in root.findall('.//multiple-rest')
    )
    if renumbered:
        for row in bars:
            for ordinal, measure in enumerate(row, 1):
                measure.set('number', str(ordinal))
    audit = []
    for index, evidence in confirmed.items():
        for row, suffix in zip(bars, pairs[index]):
            for child in suffix:
                row[index].remove(child)
        audit.append({
            'action': 'repair_false_multirest',
            'original_measure_number': sequence[index],
            'measure_ordinal': index + 1,
            'measure_number': bars[0][index].get('number'),
            'following_measure_ordinal': index + 2,
            'removed_placeholder_rests': len(parts),
            'renumbered': renumbered,
            **evidence,
        })
    return ET.tostring(root, encoding='utf-8', xml_declaration=True), audit
