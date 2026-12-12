"""Remove excess notes proved to be fragments of a printed courtesy clef."""
from __future__ import annotations

from copy import deepcopy
from fractions import Fraction
import io
from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

from .ensemble import read_xml
from .musicxml import decimal, positive_integer, quarter_capacity


SUPPORTED_CLEFS = {'G_CLEF_8VA', 'G_CLEF_8VB'}


def _bounds(element):
    if element is None or (bounds := element.find('bounds')) is None:
        return None
    x, y, width, height = (int(bounds.attrib[name]) for name in ('x', 'y', 'w', 'h'))
    return x, y, x + width, y + height


def _staff_lines(staff, x):
    result = []
    for line in staff.findall('lines/line'):
        points = [(float(p.attrib['x']), float(p.attrib['y'])) for p in line.findall('point')]
        if not points or not points[0][0] <= x <= points[-1][0]:
            return ()
        result.append(min(points, key=lambda point: abs(point[0] - x))[1])
    return tuple(result) if len(result) == 5 and result == sorted(set(result)) else ()


def _ink(image):
    return image.point(lambda value: 255 if value < 128 else 0, '1')


def _match_clef(image, reference, chord_box, clef_box, staff_rows, template_rows, right):
    """Match scaled clef ink while omitting the horizontal staff-rule pixels."""
    from PIL import Image, ImageChops, ImageDraw

    gap = (staff_rows[-1] - staff_rows[0]) / 4
    template_gap = (template_rows[-1] - template_rows[0]) / 4
    if not 8 <= gap <= 70 or not 8 <= template_gap <= 70:
        return 0.0
    left, top, clef_right, bottom = clef_box
    template = _ink(reference.crop(clef_box))
    best = 0.0
    step = max(1, round(gap / 10))
    for small_scale in (.68, .72, .76, .80, .84, .88, .92, .96):
        scale = small_scale * gap / template_gap
        width, height = round((clef_right - left) * scale), round((bottom - top) * scale)
        if width <= 0 or height <= 0:
            continue
        resized = template.resize((width, height), Image.Resampling.NEAREST)
        reference_rows = [(y - top) * scale for y in template_rows]
        predicted_y = staff_rows[-1] + (top - template_rows[-1]) * scale
        for x in range(round(chord_box[0] - .55 * gap), chord_box[0] + step, step):
            if x < 0 or x + width < chord_box[2] or x + width >= right - .2 * gap:
                continue
            for y in range(round(predicted_y - .55 * gap), round(predicted_y + .35 * gap) + 1, step):
                if (y < 0 or y > chord_box[1] - gap or y + height < chord_box[3]
                        or x + width > image.width or y + height > image.height):
                    continue
                area = _ink(image.crop((x, y, x + width, y + height)))
                mask = Image.new('1', (width, height), 1)
                draw = ImageDraw.Draw(mask)
                staff_padding = max(1, round(gap * .10))
                for row in reference_rows + [row - y for row in staff_rows]:
                    line_y = round(row)
                    draw.rectangle((0, line_y - staff_padding, width - 1, line_y + staff_padding), fill=0)
                expected = ImageChops.logical_and(resized, mask)
                observed = ImageChops.logical_and(area, mask)
                overlap = ImageChops.logical_and(expected, observed).histogram()[255]
                total = expected.histogram()[255] + observed.histogram()[255]
                if total:
                    best = max(best, 2 * overlap / total)
    return best


def _parts(system):
    return {'P' + part.attrib['id']: part for part in system.findall('part')}


def _inters(system):
    return {item.get('id'): item for item in system.findall('sig/inters/*')}


def _image(archive, sheet):
    from PIL import Image

    member = f'sheet#{sheet}/BINARY.png'
    if archive.getinfo(member).file_size > 20 * 1024 * 1024:
        raise ValueError('Oversized Audiveris bitmap')
    with Image.open(io.BytesIO(archive.read(member))) as image:
        if image.width * image.height > 32_000_000:
            raise ValueError('Oversized Audiveris bitmap')
        return image.convert('L')


def _clef_hit(archive, current, following, part, rest, staff_index, chord, heads, right):
    page, _, system = current
    next_page, _, next_system = following
    staff = part.findall('staff')[staff_index]
    next_part = _parts(next_system).get('P' + part.attrib['id'])
    if next_part is None or len(next_part.findall('staff')) != len(part.findall('staff')):
        return None
    next_staff = next_part.findall('staff')[staff_index]
    old_clef = _inters(system).get(staff.findtext('header/clef'))
    clef = _inters(next_system).get(next_staff.findtext('header/clef'))
    if (old_clef is None or clef is None or clef.get('shape') not in SUPPORTED_CLEFS
            or clef.get('shape') == old_clef.get('shape') or clef.get('staff') != next_staff.get('id')):
        return None
    chord_box, clef_box = _bounds(chord), _bounds(clef)
    if chord_box is None or clef_box is None:
        return None
    chord_left, _, chord_right, _ = chord_box
    staff_rows = _staff_lines(staff, chord_left)
    template_rows = _staff_lines(next_staff, clef_box[0])
    if not staff_rows or not template_rows:
        return None
    gap = (staff_rows[-1] - staff_rows[0]) / 4
    rest_box = _bounds(rest)
    if (rest_box is None or rest_box[2] >= chord_left - 2 * gap
            or not .9 * gap <= right - chord_left <= 4 * gap
            or not .8 * gap <= chord_right - chord_left <= 2.4 * gap):
        return None
    for head in heads:
        box = _bounds(head)
        if box is None or box[0] < chord_box[0] - 1 or box[2] > chord_box[2] + 1:
            return None
    image = _image(archive, page)
    reference = image if page == next_page else _image(archive, next_page)
    overlap = _match_clef(image, reference, chord_box, clef_box, staff_rows, template_rows, right)
    return (overlap, clef.attrib['shape'], chord_box) if overlap >= .82 else None


def _excess_voice(measure, excess, inters):
    voices = [v for v in measure.findall('voice') if v.get('excess')]
    if len(voices) != 1 or Fraction(voices[0].attrib['excess']) != excess:
        return None
    voice = voices[0]
    slots = voice.findall('slots/entry/value')
    if len(slots) != 1 or slots[0].get('status') != 'BEGIN':
        return None
    chord = inters.get(slots[0].get('chord'))
    if chord is None or chord.tag != 'head-chord':
        return None
    return voice, chord


def _source_evidence(archive, current, following, stack, stack_index, excess):
    _, _, system = current
    inters = _inters(system)
    candidates = []
    for part_id, part in _parts(system).items():
        measures = part.findall('measure')
        if len(measures) != len(system.findall('stack')):
            return None
        measure = measures[stack_index]
        found = _excess_voice(measure, excess, inters)
        if found is None:
            continue
        voice, chord = found
        staves = part.findall('staff')
        staff_index = next((i for i, staff in enumerate(staves)
                            if staff.get('id') == chord.get('staff')), None)
        if staff_index is None or len(staves) < 2:
            continue
        rests = [inters.get(v.get('measure-rest-chord')) for v in measure.findall('voice')]
        rests = [rest for rest in rests if rest is not None and rest.tag == 'rest-chord'
                 and rest.get('staff') == chord.get('staff')]
        heads = [inters.get(rel.get('target')) for rel in system.findall('sig/relations/relation')
                 if rel.get('source') == chord.get('id') and rel.find('containment') is not None]
        if (len(rests) != 1 or len(heads) != 2
                or any(head is None or head.tag != 'head' or head.get('shape') != 'NOTEHEAD_VOID'
                       or head.get('staff') != chord.get('staff') for head in heads)):
            continue
        hit = _clef_hit(archive, current, following, part, rests[0], staff_index,
                        chord, heads, int(stack.attrib['right']))
        if hit:
            candidates.append((part_id, str(staff_index + 1), voice.attrib['id'], *hit))
    return candidates[0] if len(candidates) == 1 else None


def _durations(measures):
    divisions = None
    quarter_beats = None
    result = []
    for measure in measures:
        if measure.find('attributes/divisions') is not None:
            divisions = positive_integer(measure.findtext('attributes/divisions', ''))
        times = measure.findall('attributes/time')
        if times:
            quarter_beats = quarter_capacity(times[0])[1] if len(times) == 1 and not times[0].get('number') else None
        stable = len(measure.findall('attributes/divisions')) <= 1 and len(times) <= 1
        timed = False
        for child in measure:
            if child.tag in ('note', 'backup', 'forward'):
                timed = True
            elif child.tag == 'attributes' and timed and (child.find('divisions') is not None
                                                           or child.find('time') is not None):
                stable = False
        result.append(divisions * quarter_beats if stable and divisions and quarter_beats else None)
    return result


def _remove_excess_voice(measure, voice, staff, capacity, overlong, predicted_x):
    """Recognize one terminal half-note chord after the printed full rest."""
    children = list(measure)
    notes = [(i, note) for i, note in enumerate(children) if note.tag == 'note'
             and note.findtext('voice') == voice and note.findtext('staff', '1') == staff]
    if len(notes) != 2 or notes[0][0] + 1 != notes[1][0] or notes[0][0] < 3:
        return False
    index = notes[0][0]
    for i, (_, note) in enumerate(notes):
        x = decimal(note.get('default-x', ''))
        if (x is None or abs(x - predicted_x) > 10 or note.find('pitch') is None
                or (note.find('chord') is not None) != (i == 1) or note.findtext('type') != 'half'
                or decimal(note.findtext('duration', '')) != capacity / 2
                or any(node.tag not in {'notations', 'articulations', 'staccato'}
                       for notations in note.findall('notations') for node in notations.iter())
                or any(note.find(tag) is not None for tag in ('tie', 'grace', 'lyric', 'accidental'))):
            return False
    rest, backup, forward = children[index - 3:index]
    onset = decimal(forward.findtext('duration', ''))
    if (rest.tag != 'note' or rest.find("rest[@measure='yes']") is None
            or rest.findtext('staff', '1') != staff or decimal(rest.findtext('duration', '')) != overlong
            or backup.tag != 'backup' or decimal(backup.findtext('duration', '')) != overlong
            or forward.tag != 'forward' or forward.findtext('voice') != voice
            or forward.findtext('staff', '1') != staff or onset is None
            or not capacity * Fraction(3, 4) <= onset < capacity or onset + capacity / 2 != overlong
            or any(child.tag != 'barline' for child in children[index + 2:])):
        return False
    rest.find('duration').text = str(capacity)
    for node in children[index - 2:index + 2]:
        measure.remove(node)
    return True


def _valid_timing(measure, capacity):
    cursor = 0
    onset = None
    for child in measure:
        if child.tag not in ('note', 'backup', 'forward'):
            continue
        duration = decimal(child.findtext('duration', ''))
        if duration is None or duration <= 0:
            return False
        if child.tag == 'note':
            if child.find('chord') is not None:
                if onset is None or onset + duration > capacity:
                    return False
                continue
            onset = cursor
        else:
            onset = None
        cursor += -duration if child.tag == 'backup' else duration
        if not 0 <= cursor <= capacity:
            return False
    return True


def _repair_measure(parts, capacities, index, stack, evidence):
    part_id, staff, voice, _, _, box = evidence
    result = {}
    width = decimal(parts[part_id][index].get('width', ''))
    left, right = (int(stack.attrib[key]) for key in ('left', 'right'))
    if width is None or width <= 0 or right <= left:
        return None
    predicted_x = width * Fraction(box[0] + box[2] - 2 * left, 2 * (right - left))
    for pid, measures in parts.items():
        capacity = capacities[pid][index]
        if capacity is None or capacity.denominator != 1 or measures[index].get('implicit') == 'yes':
            return None
        overlong = capacity * Fraction(stack.attrib['duration'])
        measure = deepcopy(measures[index])
        if pid == part_id:
            if not _remove_excess_voice(measure, voice, staff, capacity, overlong, predicted_x):
                return None
            result[pid] = measure
        else:
            timed = [c for c in measure if c.tag in ('note', 'backup', 'forward')]
            if (len(timed) == 1 and timed[0].tag == 'note' and timed[0].find("rest[@measure='yes']") is not None
                    and decimal(timed[0].findtext('duration', '')) == overlong):
                timed[0].find('duration').text = str(capacity)
                result[pid] = measure
        if not _valid_timing(measure, capacity):
            return None
    return result


def _breaks(measures):
    return [i for i, measure in enumerate(measures)
            if i == 0 or any(p.get('new-page') == 'yes' or p.get('new-system') == 'yes'
                             for p in measure.findall('print'))]


def _systems(archive, sheets, score):
    page_index = []
    systems = []
    for sheet in sheets:
        page = sheet.attrib['number']
        if not page.isascii() or not page.isdecimal():
            return []
        physical_pages = read_xml(archive, f'sheet#{page}/sheet#{page}.xml').findall('page')
        page_index.extend((page, item.get('id')) for item in physical_pages)
        ordinal = 0
        for physical in physical_pages:
            for system in physical.findall('system'):
                ordinal += 1
                systems.append((page, ordinal, system))
    mapped_pages = [(page.get('sheet-number'), page.get('sheet-page-id')) for page in score.findall('page')]
    return systems if page_index == mapped_pages and len(set(page_index)) == len(page_index) else []


def recover_courtesy_clef_errors(data: bytes, book_path: Path):
    """Repair only a fully localized display-only clef recognized as an excess chord."""
    try:
        root = ET.fromstring(data)
        owners = {part.get('id'): part for part in root.findall('part')}
        if root.tag != 'score-partwise' or len(owners) < 2:
            return data, []
        parts = {pid: part.findall('measure') for pid, part in owners.items()}
        count = len(next(iter(parts.values())))
        if not count or any(len(measures) != count for measures in parts.values()):
            return data, []
        capacities = {pid: _durations(measures) for pid, measures in parts.items()}
        breaks = _breaks(next(iter(parts.values())))
        if any(_breaks(measures) != breaks for measures in parts.values()):
            return data, []
        # Avoid parsing engine sheet data unless the score has an overlong whole rest.
        if not any(capacity and any((decimal(n.findtext('duration', '')) or 0) > capacity
                   for n in m.findall("note") if n.find("rest[@measure='yes']") is not None)
                   for pid, measures in parts.items() for m, capacity in zip(measures, capacities[pid])):
            return data, []
        with ZipFile(book_path) as archive:
            book = read_xml(archive, 'book.xml')
            sheets = book.findall('sheet')
            scores = book.findall('score')
            if len(scores) != 1 or not sheets:
                return data, []
            systems = _systems(archive, sheets, scores[0])
            lengths = [len(system.findall('stack')) for _, _, system in systems]
            if (len(breaks) != len(lengths)
                    or any(end - start != length for start, end, length
                           in zip(breaks, breaks[1:] + [count], lengths))):
                return data, []
            audit = []
            for row, (current, following) in enumerate(zip(systems, systems[1:])):
                if set(_parts(current[2])) != set(parts) or set(_parts(following[2])) != set(parts):
                    continue
                for local, stack in enumerate(current[2].findall('stack')):
                    excess = Fraction(stack.get('excess', '0'))
                    if (stack.get('expected') != '1' or not Fraction(1, 4) <= excess < Fraction(1, 2)
                            or Fraction(stack.get('duration', '0')) != 1 + excess):
                        continue
                    index = breaks[row] + local
                    evidence = _source_evidence(archive, current, following, stack, local, excess)
                    changes = _repair_measure(parts, capacities, index, stack, evidence) if evidence else None
                    if not changes:
                        continue
                    for pid, changed in changes.items():
                        previous = parts[pid][index]
                        owner = owners[pid]
                        owner[list(owner).index(previous)] = changed
                        parts[pid][index] = changed
                    part_id, staff, voice, overlap, clef, _ = evidence
                    audit.append({'action': 'remove_courtesy_clef_note_error', 'page': int(current[0]),
                                  'system': current[1], 'measure': index + 1,
                                  'part': part_id, 'staff': int(staff), 'voice': voice,
                                  'removed_notes': 2, 'clef_shape': clef, 'ink_overlap': round(overlap, 3),
                                  'rest_durations_normalized': len(changes),
                                  'following_clef_requires_review': True})
        return (ET.tostring(root, encoding='utf-8', xml_declaration=True), audit) if audit else (data, [])
    except (ImportError, OSError, BadZipFile, ET.ParseError, KeyError, ValueError, TypeError, ZeroDivisionError):
        return data, []
