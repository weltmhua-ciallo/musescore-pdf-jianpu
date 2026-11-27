"""Reconcile unambiguous, position-matched source PDF evidence with MusicXML.

Edits use staff-specific or position-matched single-staff vector evidence. PDF
bar geometry is not musical ground truth for notes or for ambiguous polyphony.
Recognition output is retained separately by the caller; all repairs are audited.
"""
from __future__ import annotations

import copy
import math
import xml.etree.ElementTree as ET
from fractions import Fraction
from typing import NamedTuple
from .preprocess import connected_systems, restore_opening_time
from .symbols import opening_clef, header_key, set_key, recover_voices, recover_rest, explicit_accidentals


def _num(value):
    try:
        value = float(value)
    except (ValueError, TypeError):
        return None
    return value if math.isfinite(value) else None


def _positive_int(value):
    try:
        n = int(value)
    except (ValueError, TypeError):
        return None
    return n if n > 0 else None


def _measure_state(measures):
    divisions = None
    meter = None
    states = {}
    for m in measures:
        for attrs in m.findall('attributes'):
            if attrs.find('divisions') is not None:
                divisions = _positive_int(attrs.findtext('divisions'))
            if attrs.find('time') is not None:
                t = attrs.find('time')
                b = _positive_int(t.findtext('beats'))
                d = _positive_int(t.findtext('beat-type'))
                meter = (b, d) if b and d and len(t.findall('beats')) == 1 and len(t.findall('beat-type')) == 1 else None
        states[m] = (divisions, meter)
    return states


def _systems(measures):
    rows, current = [], []
    page = 1
    for m in measures:
        p = m.find('print')
        new_page = p is not None and p.get('new-page') == 'yes'
        new_system = p is not None and p.get('new-system') == 'yes'
        if current and (new_page or new_system):
            rows.append((page, current))
            current = []
            page += int(new_page)
        current.append(m)
    if current:
        rows.append((page, current))
    return rows


def _cells(measures):
    """Audiveris exports multi-rests as an explicit first cell plus expanded bars."""
    cells, index = [], 0
    while index < len(measures):
        m = measures[index]
        width = _num(m.get('width'))
        r = m.find('attributes/measure-style/multiple-rest')
        count = _positive_int(r.text) if r is not None else 1
        if not width or width <= 0 or count is None or count > 999 or index + count > len(measures):
            return None
        block = measures[index:index + count]
        if any(x.get('width') or x.find('print') is not None for x in block[1:]):
            return None
        cells.append({'measures': block, 'width': width, 'count': count, 'marker': r})
        index += count
    return cells


def _bar_boundaries(staff):
    """Collapse closely spaced double/end bars; retain the rightmost print line."""
    gap = staff['gap']
    boundaries = []
    for x in sorted(staff.get('barlines', [])):
        if not math.isfinite(x) or x < staff['left'] - gap or x > staff['right'] + gap:
            return []
        if boundaries and x - boundaries[-1] < gap * .8:
            boundaries[-1] = x
        else:
            boundaries.append(x)
    return boundaries


def _align(staff, cells):
    """One-to-one monotonic assignment of exported cell ends to source bars."""
    bars = _bar_boundaries(staff)
    gap, left, right = staff['gap'], staff['left'], staff['right']
    # A heavy terminal bar may have a slightly wider than normal spacing
    # between thin and thick strokes. Accept the wider cluster only when the
    # XML itself explicitly has a terminal double/final bar at this row end.
    if bars and cells and len(bars) >= 2 and gap * .8 <= bars[-1] - bars[-2] <= gap * 1.25 and right - bars[-1] <= gap:
        terminal = cells[-1]['measures'][-1]
        if any(b.get('location', 'right') == 'right' and b.findtext('bar-style') in ('light-light', 'light-heavy', 'heavy-light', 'heavy-heavy') for b in terminal.findall('barline')):
            bars.pop(-2)
    if not bars or not cells or gap <= 0 or right <= left or not (right - 4 * gap <= bars[-1] <= right + gap):
        return None
    scale = (bars[-1] - left) / sum(c['width'] for c in cells)
    if not (.9 * gap / 10 <= scale <= 1.1 * gap / 10):
        return None
    end, last = left, -1
    pairs = []
    for cell in cells:
        end += cell['width'] * scale
        possibles = [(abs(x - end), i) for i, x in enumerate(bars) if i > last and abs(x - end) <= gap * .8]
        # More than one candidate means an ambiguous short cell, not confidence.
        if len(possibles) != 1:
            return None
        delta, idx = possibles[0]
        pairs.append((idx, delta))
        last = idx
    if last != len(bars) - 1:
        return None
    # At a system start a repeat can create an extra boundary left of the notes.
    # Accept that exception only with an explicit left barline in the engine XML.
    start = 0
    first = cells[0]['measures'][0]
    if pairs[0][0] == 1 and bars[0] - left < gap * 10 and any(b.get('location') == 'left' and b.find('repeat') is not None for b in first.findall('barline')):
        start = 1
    matched = {i for i, _ in pairs}
    unmatched = [i for i in range(start, len(bars)) if i not in matched]
    return {'bars': bars, 'scale': scale, 'pairs': pairs, 'start': start,
            'unmatched': unmatched, 'max_error_pt': max(d for _, d in pairs)}


def _full_rest_note(measure, expected=None):
    notes = measure.findall('note')
    if len(notes) != 1:
        return None
    n = notes[0]
    r = n.find('rest')
    if (r is None or r.get('measure') != 'yes' or n.find('pitch') is not None or n.find('unpitched') is not None
            or n.find('backup') is not None or any(c.tag not in ('rest', 'duration', 'voice', 'staff', 'type') for c in n)
            or _positive_int(n.findtext('duration')) is None
            or (expected is not None and _positive_int(n.findtext('duration')) != expected)):
        return None
    return n


def _expected(state):
    divisions, meter = state
    if divisions is None or meter is None:
        return None
    duration = Fraction(divisions * meter[0] * 4, meter[1])
    return int(duration) if duration.denominator == 1 else None


def _rest_for_source_cell(staff, bars, i, first):
    left = staff['left'] if i == first else bars[i - 1]
    right = bars[i]
    gap = staff['gap']
    marks = [m for m in staff.get('multiple_rests', [])
             if left < m['x'] < m['right'] < right + gap * .15 and
             ((right - m['right'] < gap * 3 and (i == first or m['x'] - left < gap * 5))
              or abs((right-m['right'])-(m['x']-left))<gap and m['right']-m['x']>(right-left)*.45) and
             m.get('evidence') == 'music-font count plus H-shaped rest']
    return marks[0] if len(marks) == 1 else None


def _meters_at_cell(staff, left, right, first):
    """Explicit time signature immediately following a bar, not a courtesy at end."""
    max_distance = staff['gap'] * (14 if first else 4)
    marks = [m for m in staff.get('meters', []) if left <= m['x'] < min(right - staff['gap'] * .25, left + max_distance)
             and m.get('evidence') in ('aligned music-font digits','centered common-time glyph')]
    return marks


def _insert_time(m, new, symbol=None):
    attrs_list = m.findall('attributes')
    if len(attrs_list) > 1 or attrs_list and any(el.tag in ('note', 'backup', 'forward') for el in list(m)[:list(m).index(attrs_list[0])]):
        return False
    attrs = attrs_list[0] if attrs_list else None
    if attrs is None:
        attrs = ET.Element('attributes')
        ix = 0
        while ix < len(m) and m[ix].tag == 'print':
            ix += 1
        m.insert(ix, attrs)
    old = attrs.find('time')
    if old is not None:
        if old.get('number') or len(old.findall('beats')) != 1 or len(old.findall('beat-type')) != 1 or len(old) != 2:
            return False
        ix = list(attrs).index(old)
        attrs.remove(old)
    else:
        ix = 0
        while ix < len(attrs) and attrs[ix].tag in ('divisions', 'key'):
            ix += 1
    time = ET.Element('time')
    if symbol in ('common','cut'):
        time.set('symbol',symbol)
    ET.SubElement(time, 'beats').text = str(new[0])
    ET.SubElement(time, 'beat-type').text = str(new[1])
    attrs.insert(ix, time)
    return True


_DYNAMIC_TAGS = {'p', 'pp', 'ppp', 'pppp', 'f', 'ff', 'fff', 'ffff', 'mp', 'mf', 'fp', 'sf', 'sfz', 'sffz', 'rfz', 'fz', 'sfp', 'sfpp'}


def _reconcile_dynamics(measure, marks, left, scale, gap):
    """Use an explicit music-font mark only at an unambiguous note anchor.

    Direction attachment is positional and chronological. A source mark outside
    a note's anchor zone, overlapping multiple anchors/voices, or conflicting
    with unpositioned words is left for review; it is not converted speculatively.
    """
    changes, issues, matched = [], [], 0
    if not marks:
        return changes, issues, matched
    notes = [n for n in measure.findall('note') if n.find('chord') is None]
    if (not notes or measure.find('backup') is not None or measure.find('forward') is not None or
            len({n.findtext('voice', '1') for n in notes}) != 1 or
            any(n.find('grace') is not None or n.get('print-object') == 'no' or _num(n.get('default-x')) is None for n in notes) or
            any(_num(d.findtext('offset', '0')) != 0 for d in measure.findall('direction'))):
        return changes, [{'code': 'DYNAMIC_POSITION_UNCERTAIN', 'source_dynamic': m['text'], 'source_x': m['x']} for m in marks], matched
    anchors = {}
    pending = []
    for el in measure:
        if el.tag == 'direction':
            pending.append(el)
        elif el.tag == 'note' and el.find('chord') is None:
            anchors[el] = pending
            pending = []
    # MusicXML can anchor a direction to a later sounding note while retaining
    # a relative-x over an earlier rest (a common Audiveris export). Check the
    # explicit visual position before treating chronological attachment as a
    # mismatch. This avoids duplicating correct, deliberately shifted marks.
    existing = []
    for n, dirs in anchors.items():
        for d in dirs:
            for x in d.findall('direction-type/dynamics'):
                absolute = _num(x.get('default-x'))
                relative = _num(x.get('relative-x'))
                if len(x) == 1 and (absolute is not None or relative is not None):
                    px = left + ((absolute if absolute is not None else _num(n.get('default-x'))) + (relative or 0)) * scale
                    existing.append((x, x[0].tag, px))
    note_marks = {n: [] for n in notes}
    used = set()
    for m in marks:
        positioned = [x for x, value, px in existing if value == m['text'] and abs(px - m['x']) <= gap * .9 and x not in used]
        if len(positioned) == 1:
            used.add(positioned[0])
            matched += 1
            continue
        if len(positioned) > 1:
            issues.append({'code': 'DYNAMIC_POSITION_UNCERTAIN', 'source_dynamic': m['text'], 'source_x': m['x']})
            continue
        candidates = sorted((abs(left + _num(n.get('default-x')) * scale - m['x']), i) for i, n in enumerate(notes))
        if candidates[0][0] > gap * .9 or len(candidates) > 1 and candidates[1][0] - candidates[0][0] < gap * .4:
            issues.append({'code': 'DYNAMIC_POSITION_UNCERTAIN', 'source_dynamic': m['text'], 'source_x': m['x']})
        else:
            note_marks[notes[candidates[0][1]]].append(m)
    for n, source_marks in note_marks.items():
        if not source_marks:
            continue
        if len(source_marks) != 1:
            issues.append({'code': 'DYNAMIC_POSITION_UNCERTAIN', 'source_dynamic': ','.join(m['text'] for m in source_marks),
                           'source_x': source_marks[0]['x']})
            continue
        mark = source_marks[0]
        expected = mark['text']
        dirs = anchors.get(n, [])
        dynamic_elements = [(d, x) for d in dirs for x in d.findall('direction-type/dynamics')]
        note_dynamics = n.findall('notations/dynamics')
        same = any(len(x) == 1 and x[0].tag == expected for _, x in dynamic_elements) or any(len(x) == 1 and x[0].tag == expected for x in note_dynamics)
        if same:
            matched += 1
            continue
        # A different dynamic elsewhere in the same bar may be a misplaced OCR
        # mark. Never duplicate it while its temporal attachment is uncertain.
        elsewhere = [x for d in measure.findall('direction') if d not in dirs for x in d.findall('direction-type/dynamics')]
        elsewhere += [x for note in notes if note is not n for x in note.findall('notations/dynamics')]
        if expected not in _DYNAMIC_TAGS or note_dynamics or elsewhere or pending:
            issues.append({'code': 'DYNAMIC_POSITION_MISMATCH', 'source_dynamic': expected, 'source_x': mark['x']})
            continue
        if len(dirs) == 1 and len(dynamic_elements) == 1 and len(dynamic_elements[0][1]) == 1 and dynamic_elements[0][1][0].tag in _DYNAMIC_TAGS:
            d, x = dynamic_elements[0]
            # Reject composite directions with other notation or text.
            dtype = d.find('direction-type')
            if len(d.findall('direction-type')) != 1 or len(dtype) != 1:
                issues.append({'code': 'DYNAMIC_POSITION_MISMATCH', 'source_dynamic': expected, 'source_x': mark['x']})
                continue
            old = x[0].tag
            x[0].tag = expected
            d.set('placement', 'below')
            # A stale numeric playback level would conflict with the corrected
            # semantic marking. Preserve any unrelated playback attributes.
            for sound in d.findall('sound'):
                if 'dynamics' in sound.attrib:
                    del sound.attrib['dynamics']
                    if not sound.attrib and not len(sound):
                        d.remove(sound)
            changes.append({'action': 'restore_positioned_dynamic', 'old': old, 'new': expected, 'source_x': mark['x'],
                            'evidence': mark['evidence'], 'note': 'one matching musical-font mark at a unique note anchor; pitched events unchanged'})
        elif not dirs:
            d = ET.Element('direction', {'placement': 'below'})
            dtype = ET.SubElement(d, 'direction-type')
            ET.SubElement(ET.SubElement(dtype, 'dynamics'), expected)
            measure.insert(list(measure).index(n), d)
            changes.append({'action': 'restore_positioned_dynamic', 'old': None, 'new': expected, 'source_x': mark['x'],
                            'evidence': mark['evidence'], 'note': 'one matching musical-font mark at a unique note anchor; pitched events unchanged'})
        else:
            issues.append({'code': 'DYNAMIC_POSITION_MISMATCH', 'source_dynamic': expected, 'source_x': mark['x']})
    return changes, issues, matched


def _correct_rest_count(cell, mark, state):
    old, count = cell['count'], _positive_int(mark.get('count'))
    if count is None or count < 2 or count > 999:
        return None
    expected = _expected(state)
    if any(_full_rest_note(m) is None for m in cell['measures']):
        return None
    if any(any(c.tag != 'note' for c in m) for m in cell['measures'][1:]):
        return None
    # Do not discard a marker or other notation from a continuation measure.
    first = cell['measures'][0]
    if any(x.tag not in ('print', 'attributes', 'barline', 'direction', 'note') for x in first):
        return None
    template = _full_rest_note(first)
    if expected is None:
        # Some Audiveris whole-note-only exports specify zero divisions. A
        # printed count can still expand an explicit, uniform rest group.
        durations = {m.findtext('note/duration') for m in cell['measures']}
        if (state[0] is not None or state[1] is None or cell['marker'] is None
                or count == old or len(durations) != 1):
            return None
    if cell['marker'] is None:
        attrs=first.findall('attributes')
        if (len(attrs)>1 or attrs and (attrs[0].find('measure-style') is not None
                or list(first).index(attrs[0])>list(first).index(template))):
            return None
        if not attrs:
            attrs=[ET.Element('attributes')]
            first.insert(int(first.find('print') is not None),attrs[0])
        cell['marker']=ET.SubElement(ET.SubElement(attrs[0],'measure-style'),'multiple-rest')
    duration_changes = sum(expected is not None and _positive_int(m.findtext('note/duration')) != expected for m in cell['measures'])
    if count == old and not duration_changes:
        return None
    block = cell['measures'][:count]
    while len(block) < count:
        m = ET.Element('measure', {'number': first.get('number', '1')})
        m.append(copy.deepcopy(template))
        block.append(m)
    cell['marker'].text = str(count)
    cell['measures'] = block
    cell['count'] = count
    # ``rest measure=yes`` specifies the complete measure. A stale absolute
    # duration after a divisions/time change is an engine error, not a partial
    # rest. Rebase only these source-confirmed placeholders to the active meter.
    if expected is not None:
        for m in block:
            m.find('note/duration').text = str(expected)
    return {'old_count': old, 'duration_changes': duration_changes, 'duration': expected}


def _relocate_rest_end_barline(cell, staff, source_end):
    """A source multi-rest's printed terminal double bar belongs after its last
    logical measure. Audiveris attaches it to the first expanded measure; that
    incorrectly breaks MuseScore's multirest into 1 + N-1. Move only plain
    terminal double/final bars with independent physical double-line evidence.
    """
    group = cell['measures']
    if len(group) < 2 or any(_full_rest_note(m) is None for m in group):
        return None
    start, end = group[0], group[-1]
    if any(any(c.tag != 'note' for c in m) for m in group[1:]):
        return None
    right = [b for b in start.findall('barline') if b.get('location', 'right') == 'right']
    if len(right) != 1 or len(right[0]) != 1 or right[0][0].tag != 'bar-style':
        return None
    style = right[0].findtext('bar-style')
    if style not in ('light-light', 'light-heavy', 'heavy-light', 'heavy-heavy'):
        return None
    gap = staff['gap']
    lines = sorted({x for x in staff['barlines'] if source_end - gap * .9 <= x <= source_end + gap * .1})
    if len(lines) < 2 or lines[-1] - lines[0] < gap * .2 or lines[-1] - lines[0] > gap * .9:
        return None
    start.remove(right[0])
    end.append(right[0])
    return style


def _insert_missing_first_rest(staff, align, first_cell, mark, state):
    """Split only a geometrically empty leading rest cell from its merged note bar.

    The original note events and anchored marks stay attached to the music cell.
    Reject other merged/ambiguous cells rather than inventing pitched material.
    """
    first = first_cell['measures'][0]
    source_bar = align['bars'][align['start']]
    if (first_cell['count'] != 1 or first_cell['marker'] is not None or align['pairs'][0][0] != align['start'] + 1
            or align['unmatched'] != [align['start']] or not first.findall('note')):
        return None
    expected = _expected(state)
    count = _positive_int(mark.get('count'))
    if expected is None or count is None or count < 2 or count > 999:
        return None
    split = (source_bar - staff['left']) / align['scale']
    margin = staff['gap'] / align['scale'] * .3
    notes = first.findall('note')
    if not all(_num(n.get('default-x')) is not None and split + margin < _num(n.get('default-x')) <= first_cell['width'] + margin for n in notes):
        return None
    if any(c.tag not in ('print', 'attributes', 'direction', 'barline', 'note', 'backup', 'forward') for c in first):
        return None
    # All directions must be local dynamics, confirmed by source position after
    # the split; words, rehearsal, wedges and other unanchored marks are unsafe.
    source_dynamics = [d for d in staff.get('dynamics', []) if source_bar <= d['x'] < align['bars'][align['pairs'][0][0]]]
    for d in first.findall('direction'):
        if d.find('offset') is not None or len(d.findall('direction-type')) != 1 or d.find('direction-type/dynamics') is None:
            return None
        values = d.find('direction-type/dynamics')
        if len(values) != 1 or not any(source['text'] == values[0].tag for source in source_dynamics):
            return None
    if any(b.get('location') != 'left' or b.find('bar-style') is None or b.findtext('bar-style') != 'regular' or len(b) != 1 for b in first.findall('barline')):
        return None
    # Move only opening print and attributes, never a mid-measure change.
    attrs = first.findall('attributes')
    if len(attrs) > 1 or any(a.find('measure-style') is not None or a.find('time') is not None for a in attrs):
        return None
    if attrs and list(first).index(attrs[0]) > min(list(first).index(n) for n in notes):
        return None
    inserted = ET.Element('measure', {'number': first.get('number', '1'), 'width': f'{split:.3f}'})
    p = first.find('print')
    if p is not None:
        first.remove(p)
        inserted.append(p)
    leading = attrs[0] if attrs else ET.Element('attributes')
    if attrs:
        first.remove(leading)
    inserted.append(leading)
    style = ET.SubElement(leading, 'measure-style')
    ET.SubElement(style, 'multiple-rest').text = str(count)
    template = ET.Element('note', {'print-object': 'no'})
    ET.SubElement(template, 'rest', {'measure': 'yes'})
    ET.SubElement(template, 'duration').text = str(expected)
    inserted.append(template)
    block = [inserted]
    for _ in range(count - 1):
        m = ET.Element('measure', {'number': first.get('number', '1')})
        m.append(copy.deepcopy(template))
        block.append(m)
    first.set('width', f'{first_cell["width"] - split:.3f}')
    for n in notes:
        n.set('default-x', f'{_num(n.get("default-x")) - split:.3f}')
    return block


def _page_geometry(root, rows, pages, audit, report):
    """Correct the engine's extra page padding only with demonstrable geometry.

    Audiveris commonly stores raw absolute system margins in page-relative
    fields and adds page-padding dimensions. Preserve a positive margin and
    rebase system coordinates to it. Do not infer layout in ambiguous cases.
    """
    defaults = root.find('defaults')
    if defaults is None:
        return
    mm = _num(defaults.findtext('scaling/millimeters'))
    tenths = _num(defaults.findtext('scaling/tenths'))
    sizes = [(p.get('width'), p.get('height')) for p in pages]
    if not mm or not tenths or mm <= 0 or tenths <= 0 or any(not w or not h for w, h in sizes):
        return
    w, h = sizes[0]
    if any(abs(a - w) > .5 or abs(b - h) > .5 for a, b in sizes):
        return
    scale = mm / tenths * 72 / 25.4
    layout = defaults.find('page-layout')
    if layout is None:
        return
    width, height = layout.find('page-width'), layout.find('page-height')
    oldw, oldh = _num(layout.findtext('page-width')), _num(layout.findtext('page-height'))
    if not oldw or not oldh or width is None or height is None:
        return
    report['page_geometry'] = {'source_dimensions_pt': [w, h], 'engine_dimensions_pt': [oldw * scale, oldh * scale], 'applied': False}
    if abs(oldw * scale - w) < 1 and abs(oldh * scale - h) < 1:
        return
    margins = layout.findall('page-margins')
    sides = ('left', 'right', 'top', 'bottom')
    if len(margins) != 1 or margins[0].get('type', 'both') != 'both':
        return
    elements = {s: margins[0].find(s + '-margin') for s in sides}
    vals = {s: _num(e.text) if e is not None else None for s, e in elements.items()}
    if any(v is None or v < 0 for v in vals.values()):
        return
    tol = 2.0
    if abs((oldw - vals['left'] - vals['right']) * scale - w) > tol or abs((oldh - vals['top'] - vals['bottom']) * scale - h) > tol:
        return
    source_rows = [(p['page'], st) for p in pages for st in p['staves']]
    mins = {'left': min(st['left'] for _, st in source_rows), 'right': min(w - st['right'] for _, st in source_rows),
            'top': min(p['staves'][0]['top'] for p in pages), 'bottom': min(h - p['staves'][-1]['bottom'] for p in pages)}
    new_margins = {s: min(vals[s], math.floor(mins[s] / scale)) for s in sides}
    if any(v <= 0 for v in new_margins.values()):
        return
    changes = []
    for (page, measures), (source_page, staff) in zip(rows, source_rows):
        sy = measures[0].find('print/system-layout')
        if page != source_page or sy is None:
            return
        le, ri = sy.find('system-margins/left-margin'), sy.find('system-margins/right-margin')
        if le is None or ri is None or _num(le.text) is None or _num(ri.text) is None:
            return
        # Verify absolute raw coordinates, allowing final-bar courtesy symbols.
        if abs(_num(le.text) * scale - staff['left']) > staff['gap'] * 1.5 or abs(_num(ri.text) * scale - (w - staff['right'])) > staff['gap'] * 4:
            return
        changes.extend([(le, max(0, staff['left'] / scale - new_margins['left'])),
                        (ri, max(0, (w - staff['right']) / scale - new_margins['right']))])
        td = sy.find('top-system-distance')
        if td is not None:
            if _num(td.text) is None or abs(_num(td.text) * scale - staff['top']) > staff['gap'] * 2:
                return
            changes.append((td, max(0, staff['top'] / scale - new_margins['top'])))
    width.text, height.text = f'{w / scale:.3f}', f'{h / scale:.3f}'
    for s, value in new_margins.items():
        elements[s].text = f'{value:.3f}'
    for element, value in changes:
        element.text = f'{value:.3f}'
    report['page_geometry'].update({'applied': True, 'corrected_dimensions_pt': [w, h], 'page_margins_tenths': new_margins})
    audit.append({'action': 'restore_source_page_geometry', 'source_dimensions_pt': [w, h], 'engine_dimensions_pt': [oldw * scale, oldh * scale],
                  'evidence': 'uniform vector pages and absolute system positions; existing page padding exactly explains size difference',
                  'note': 'preserved source breaks and positive page margins; native editor may reflow layout'})


class PrintedHeader(NamedTuple):
    key: int | None
    meter_marks: list
    clef: tuple | None
    location: dict


def _signature_passes(root, measures, plans, preparation, audit):
    """Resolve keys across the score, then times, before editing any note."""
    clefs = root.findall('.//attributes/clef')
    declared = {(c.findtext('sign'), _positive_int(c.findtext('line'))) for c in clefs}
    stable_clef = (next(iter(declared)) if len(declared) == 1 and not any(c.find('clef-octave-change') is not None for c in clefs)
                   and root.find('.//octave-shift') is None and root.find('.//transpose') is None else None)
    headers = {}
    issues = {}
    for page, number, staff, cells, aligned in plans:
        if not aligned:
            continue
        symbols = staff.get('symbols') or {}
        gap = staff['gap']
        visible = opening_clef(symbols, staff['left'], gap)
        clef = visible if visible == stable_clef else None
        previous = aligned['start']-1
        for cell,(index,_) in zip(cells,aligned['pairs']):
            if index==previous+1:
                first = index==aligned['start']
                left = staff['left'] if first else aligned['bars'][previous]
                right = aligned['bars'][index]
                m = cell['measures'][0]
                marks = _meters_at_cell(staff,left,right,first)
                meter = marks[0] if len(marks)==1 else None
                source_key = header_key(symbols,left,meter,gap,m is measures[0],right,clef) if clef else None
                headers[m] = PrintedHeader(source_key,marks,clef,dict(page=page,staff=number,engine_measure=m.get('number')))
            previous=index

    verified_keys = {}
    fifths = 0
    for m in measures:
        if m.find('attributes/key') is not None:
            try:
                fifths = int(m.findtext('attributes/key/fifths'))
            except (TypeError,ValueError):
                fifths = None
        if m not in headers:
            continue
        source_key,location = headers[m].key,headers[m].location
        if source_key is None:
            continue
        if source_key!=fifths:
            if not set_key(m,source_key):
                issues.setdefault(m,[]).append(dict(code='KEY_SIGNATURE_AMBIGUOUS',source_fifths=source_key))
                continue
            audit.append(dict(action='restore_printed_key',old=fifths,new=source_key,**location,
                              evidence='positioned key glyphs in written clef order'))
            fifths=source_key
            issues.setdefault(m,[]).append(dict(code='CHECK_INHERITED_PITCHES_AFTER_KEY_REPAIR',source_fifths=source_key))
        verified_keys[m]=fifths

    if measures and measures[0] not in headers:
        audit.extend(restore_opening_time(root,preparation))
    original_states = _measure_state(measures)
    states = {}
    inherited = None
    for m in measures:
        divisions, original = original_states[m]
        if m.find('attributes/time') is not None:
            inherited = original
        header=headers.get(m)
        if header and len(header.meter_marks)>1:
            issues.setdefault(m,[]).append(dict(code='TIME_SIGNATURE_AMBIGUOUS',source=header.meter_marks))
            inherited=None
        elif header and header.meter_marks:
            meter,location=header.meter_marks[0],header.location
            new=(meter['beats'],meter['beat_type'])
            if new!=inherited:
                if _insert_time(m,new,meter.get('symbol')):
                    audit.append(dict(action='restore_missing_initial_meter' if m is measures[0] and inherited is None
                                      else 'restore_positioned_time_signature',old=inherited,new=list(new),
                                      beats=new[0],beat_type=new[1],source_x=meter['x'],evidence=meter['evidence'],**location))
                    inherited=new
                else:
                    issues.setdefault(m,[]).append(dict(code='TIME_SIGNATURE_AMBIGUOUS',source=meter))
                    inherited=None
        states[m]=(divisions,inherited)
    return headers,verified_keys,states,issues


def _ensemble_opening(parts, pages, report):
    """Map an unambiguous first system in part-list order, without guessing playback instruments."""
    if not pages or pages[0].get('status') != 'vector':
        return []
    groups = connected_systems(pages[0])
    if not groups or len(groups[0]) < 2:
        return []
    first = groups[0]
    layout = []
    for part in parts:
        measure = part.find('measure')
        if measure is None:
            return []
        size = _positive_int(measure.findtext('attributes/staves', '1'))
        if size is None or len(layout) + size > len(first):
            return []
        layout.extend((part, measure, n) for n in range(1, size + 1))
    if len(layout) != len(first):
        report['issues'].append(dict(code='SYSTEM_ALIGNMENT', source_staves=len(first), project_staves=len(layout)))
        return []
    top_bars = _bar_boundaries(first[0])
    if not top_bars:
        return []
    by_part = {}
    for staff, (part, measure, number) in zip(first, layout):
        gap = staff['gap']
        bars = _bar_boundaries(staff)
        if len(bars) != len(top_bars) or any(abs(x-y) > gap*.55 for x, y in zip(bars, top_bars)):
            return []
        ends = [x for x in bars if x > staff['left'] + 3*gap]
        if not ends:
            return []
        symbols = staff.get('symbols', {})
        clef = opening_clef(symbols, staff['left'], gap)
        marks = _meters_at_cell(staff, staff['left'], ends[0], True)
        meters = {(m['beats'], m['beat_type'], m.get('symbol')) for m in marks}
        meter = marks[0] if len(meters) == 1 else None
        key = header_key(symbols, staff['left'], meter, gap, True, ends[0], clef) if clef and meter else None
        data = dict(staff=number, clef=clef, key=key, meter=next(iter(meters)) if meter else None)
        by_part.setdefault(part, []).append(data)
    audit = []
    report['opening_staves'] = []
    for part, headers in by_part.items():
        pid = part.get('id')
        m = part.find('measure')
        report['opening_staves'].extend(dict(h, part=pid) for h in headers)
        attrs = m.findall('attributes')
        if len(attrs) != 1 or list(m).index(attrs[0]) > sum(c.tag == 'print' for c in m):
            continue
        xml_clefs = {c.get('number', '1'): (c.findtext('sign'), _positive_int(c.findtext('line')))
                     for c in attrs[0].findall('clef')}
        for h in headers:
            if h['clef'] and xml_clefs.get(str(h['staff'])) != h['clef']:
                report['issues'].append(dict(code='PRINTED_CLEF_REVIEW', part=pid, staff=h['staff'],
                                             measure=m.get('number'), printed=h['clef']))
        # A matching written clef on each staff anchors the order. Keep
        # staff-specific keys, transpositions and conflicting meters for review.
        if any(not h['clef'] or xml_clefs.get(str(h['staff'])) != h['clef'] for h in headers):
            continue
        keys = {h['key'] for h in headers}
        meters = {h['meter'] for h in headers}
        if len(keys) == 1 and None not in keys and not attrs[0].findall('transpose'):
            key = keys.pop()
            if attrs[0].find('key') is None and set_key(m, key):
                audit.append(dict(action='restore_ensemble_opening_key', part=pid, measure=m.get('number'), fifths=key))
            elif not any(k.get('number') for k in attrs[0].findall('key')) and attrs[0].findtext('key/fifths') != str(key):
                report['issues'].append(dict(code='KEY_SIGNATURE_AMBIGUOUS', part=pid, measure=m.get('number'), source_fifths=key))
        times = attrs[0].findall('time')
        if not times and len(meters) == 1 and None not in meters:
            beats, beat_type, symbol = next(iter(meters))
            if _insert_time(m, (beats, beat_type), symbol):
                audit.append(dict(action='restore_ensemble_opening_meter', part=pid, measure=m.get('number'),
                                  beats=beats, beat_type=beat_type))
        else:
            for h in headers:
                if not h['meter']:
                    continue
                specific = [t for t in times if t.get('number') == str(h['staff'])]
                candidates = specific or [t for t in times if t.get('number') is None]
                expected = tuple(str(value) for value in h['meter'][:2])
                if len(candidates) != 1 or (candidates[0].findtext('beats'), candidates[0].findtext('beat-type')) != expected:
                    report['issues'].append(dict(code='TIME_SIGNATURE_AMBIGUOUS', part=pid, staff=h['staff'],
                                                 measure=m.get('number'), source_meter=h['meter'][:2]))
    report.update(status='opening_checked', scope='opening headers of connected staves', changes_applied=len(audit))
    return audit


def reconcile_source(data: bytes, preparation: dict):
    """Return ``(xml_bytes, correction_audit, alignment_report)``.

    Reconcile explicit source marks and narrowly supported note sequences.
    If mapping is ambiguous preserve the MusicXML and report it.
    """
    root = ET.fromstring(data)
    result = {'status': 'not_aligned', 'aligned_rows': 0, 'uncertain_rows': 0, 'rows': [], 'issues': [], 'changes_applied': 0,
              'scope': 'single-staff position-matched vector source evidence; not proof of note-level equivalence'}
    audit = []
    parts = root.findall('part')
    pages = preparation.get('pages', [])
    if (len(parts) != 1 or any(len(group) > 1 for page in pages for group in connected_systems(page))
            or any(_positive_int(x.text) != 1 for x in root.findall('.//attributes/staves'))
            or any(x.text not in ('1', None) for x in root.findall('.//note/staff'))):
        audit = _ensemble_opening(parts, pages, result)
        if result['status'] == 'not_aligned':
            result['reason'] = 'ensemble staff association could not be verified'
        return (ET.tostring(root, encoding='utf-8', xml_declaration=True) if audit else data), audit, result
    if not pages or any(p.get('status') != 'vector' or not p.get('staves') for p in pages):
        result['reason'] = 'no reliable one-part one-staff vector mapping'
        initial = restore_opening_time(root,preparation)
        result['changes_applied']=len(initial)
        return (ET.tostring(root,encoding='utf-8',xml_declaration=True) if initial else data), initial, result
    part = parts[0]
    measures = part.findall('measure')
    rows = _systems(measures)
    source_rows = [(p['page'], i + 1, st) for p in pages for i, st in enumerate(p['staves'])]
    result.update({'source_systems': len(source_rows), 'xml_systems': len(rows), 'xml_measures_before': len(measures)})
    if len(rows) != len(source_rows) or any(page != source_page for (page, _), (source_page, _, _) in zip(rows, source_rows)):
        result['reason'] = 'system or page counts differ; no positional correction'
        result['issues'].append({'code': 'SYSTEM_ALIGNMENT', 'source_systems': len(source_rows), 'xml_systems': len(rows)})
        initial=restore_opening_time(root,preparation)
        result['changes_applied']=len(initial)
        return (ET.tostring(root,encoding='utf-8',xml_declaration=True) if initial else data), initial, result
    _page_geometry(root, rows, pages, audit, result)
    plans = []
    for (_,row),(page,number,staff) in zip(rows,source_rows):
        cells=_cells(row)
        plans.append((page,number,staff,cells,_align(staff,cells) if cells else None))
    headers,verified_keys,states,signature_issues = _signature_passes(root,measures,plans,preparation,audit)
    pending_dynamics = []
    output, all_complete = [], True
    count_changed = False
    for row_index, (page,number,staff,cells,aligned) in enumerate(plans):
        row = rows[row_index][1]
        row_result = {'page': page, 'staff': number, 'first_xml_measure': row[0].get('number'), 'xml_measures_before': len(row),
                      'source_barlines': len(_bar_boundaries(staff)), 'xml_printed_cells': len(cells) if cells else None, 'issues': []}
        result['rows'].append(row_result)
        def issue(code, **extra):
            event = {'code': code, 'page': page, 'staff': number, **extra}
            row_result['issues'].append(event)
            result['issues'].append(event)
        if aligned is None:
            result['uncertain_rows'] += 1
            row_result['status'] = 'unmatched'
            issue('BAR_GEOMETRY_MISMATCH')
            output.extend(row)
            all_complete = False
            continue
        result['aligned_rows'] += 1
        row_result.update({'status': 'aligned', 'max_alignment_error_pt': round(aligned['max_error_pt'], 3),
                           'unmatched_bars_pt': [round(aligned['bars'][i], 3) for i in aligned['unmatched']]})
        bars = aligned['bars']
        unmatched = set(aligned['unmatched'])
        # Consecutive printed row numbers give an independent logical span,
        # including any abbreviated rests. A conflict cannot justify expansion.
        here=staff.get('printed_start')
        following=source_rows[row_index+1][2].get('printed_start') if row_index+1<len(source_rows) else None
        rest_counts_allowed=True
        if here is not None and following is not None:
            start=aligned['start']
            span=len(bars)-start
            for j in range(start,len(bars)):
                mark=_rest_for_source_cell(staff,bars,j,start)
                if mark:
                    span+=mark['count']-1
            rest_counts_allowed=span==following-here
            if not rest_counts_allowed:
                issue('PRINTED_MEASURE_SPAN_CONFLICT',printed_span=following-here,detected_span=span)
        row_result['positioned_dynamics_checked'] = 0
        row_result['positioned_dynamics_matched'] = 0
        next_staff_top = source_rows[row_index + 1][2]['top'] if row_index + 1 < len(source_rows) and source_rows[row_index + 1][0] == page else float('inf')
        inserted_count = 0
        if rest_counts_allowed and aligned['unmatched'] == [aligned['start']]:
            first_cell = cells[0]
            mark = _rest_for_source_cell(staff, bars, aligned['start'], aligned['start'])
            state = states[first_cell['measures'][0]]
            if mark and not staff.get('meters'):
                block = _insert_missing_first_rest(staff, aligned, first_cell, mark, state)
                if block:
                    output.extend(block)
                    count_changed = True
                    inserted_count = len(block)
                    unmatched.remove(aligned['start'])
                    audit.append({'action': 'restore_missing_multiple_rest', 'page': page, 'staff': number, 'engine_measure': row_result['first_xml_measure'],
                                  'count': len(block), 'source_x': mark['x'], 'evidence': mark['evidence'],
                                  'note': 'split an empty source rest cell; original music events retained with rebased x positions'})
        previous_idx = aligned['start'] - 1
        for index, (cell, (source_idx, _)) in enumerate(zip(cells, aligned['pairs'])):
            m = cell['measures'][0]
            inherited_meter = states[m][1]
            for item in signature_issues.get(m,[]):
                issue(measure=m.get('number'),**item)
            ambiguous_cell = source_idx - previous_idx > 1 and not (index == 0 and inserted_count and source_idx - previous_idx == 2)
            if not ambiguous_cell:
                source_left = staff['left'] if source_idx == aligned['start'] else bars[source_idx - 1]
                symbols = staff.get('symbols')
                if symbols and cell['count']==1:
                    gap = staff['gap']
                    origin = staff['left'] if index==0 and not inserted_count else source_left
                    header = headers.get(m)
                    clef = header.clef if header else None
                    change = None
                    if m in verified_keys and header.meter_marks and inherited_meter is not None:
                        change = recover_voices(m,symbols,source_left,bars[source_idx],aligned['scale'],gap,
                                                inherited_meter,verified_keys[m],states[m][0],clef)
                    if change is None:
                        change = recover_rest(m,symbols,source_left,bars[source_idx],origin,aligned['scale'],gap,
                                              _expected((states[m][0],inherited_meter)),states[m][0])
                    if change:
                        audit.append(dict(change,page=page,staff=number,engine_measure=m.get('number')))
                    if clef:
                        changes,uncertain=explicit_accidentals(m,symbols,source_left,bars[source_idx],origin,aligned['scale'],gap,clef)
                        audit.extend(dict(c,page=page,staff=number,engine_measure=m.get('number')) for c in changes)
                        for mark in uncertain:
                            issue('PITCH_ACCIDENTAL_REVIEW',measure=m.get('number'),**mark)
                mark = _rest_for_source_cell(staff, bars, source_idx, aligned['start'])
                if mark is not None and rest_counts_allowed:
                    old = _correct_rest_count(cell, mark, (states[m][0], inherited_meter))
                    if old is not None:
                        changed = old['old_count'] != cell['count']
                        count_changed |= changed
                        audit.append({'action': 'restore_multiple_rest_count' if changed else 'restore_multiple_rest_duration',
                                      'page': page, 'staff': number, 'engine_measure': m.get('number'),
                                      'old_count': old['old_count'], 'count': cell['count'], 'source_x': mark['x'], 'evidence': mark['evidence'],
                                      'duration_changes': old['duration_changes'], 'duration_divisions': old['duration'],
                                      'note': 'only explicit full-measure rests changed; existing duration retained when divisions are unknown'})
                    elif cell['count'] != mark['count']:
                        issue('MULTIPLE_REST_COUNT_MISMATCH', measure=m.get('number'), source_count=mark['count'], xml_count=cell['count'])
                    if cell['count'] == mark['count'] and cell['marker'] is not None:
                        style = _relocate_rest_end_barline(cell, staff, bars[source_idx])
                        if style:
                            audit.append({'action': 'restore_multiple_rest_terminal_barline', 'page': page, 'staff': number,
                                          'engine_measure': m.get('number'), 'count': cell['count'], 'bar_style': style,
                                          'source_x': bars[source_idx], 'evidence': 'H-shaped source rest and its terminal double bar geometry',
                                          'note': 'moved plain right barline to the final logical rest; prevents native import splitting 1 + N-1'})
                elif mark is None and cell['marker'] is not None and cell['count'] > 1:
                    issue('MULTIPLE_REST_NO_POSITIONED_SOURCE_EVIDENCE', measure=m.get('number'), xml_count=cell['count'])
                dynamics = [d for d in staff.get('dynamics', []) if source_left <= d['x'] < bars[source_idx]
                            and d.get('evidence') == 'embedded music-font text' and d.get('text') in _DYNAMIC_TAGS
                            and d.get('top', staff['bottom']) < next_staff_top - staff['gap'] * 2]
                if dynamics:
                    pending_dynamics.append((row_result,m,dynamics,source_left,aligned['scale'],staff['gap']))
            else:
                issue('MERGED_SOURCE_CELLS', measure=m.get('number'), source_bar_positions_pt=[round(x, 3) for x in bars[previous_idx+1:source_idx]])
            previous_idx = source_idx
            output.extend(cell['measures'])
        if unmatched:
            issue('UNMATCHED_SOURCE_BARS', positions_pt=[round(bars[i], 3) for i in sorted(unmatched)])
            row_result['status'] = 'partial'
        row_result['xml_measures_after'] = inserted_count + sum(len(c['measures']) for c in cells)
        if row_result['issues']:
            all_complete = False
    # Only now are every note, rest and split measure in their final positions.
    for row_result,m,marks,left,scale,gap in pending_dynamics:
        changes, problems, matched = _reconcile_dynamics(m,marks,left,scale,gap)
        row_result['positioned_dynamics_checked'] += len(marks)
        row_result['positioned_dynamics_matched'] += matched
        location = dict(page=row_result['page'],staff=row_result['staff'])
        audit.extend(dict(c,engine_measure=m.get('number'),**location) for c in changes)
        for problem in problems:
            event=dict(problem,measure=m.get('number'),**location)
            row_result['issues'].append(event)
            result['issues'].append(event)
            all_complete=False
    result['xml_measures_after'] = len(output)
    # Normalize XML ordinal identifiers only when geometry confirms all cells.
    # If missing musical bars remain, use ordinal numbers for newly expanded
    # measures, but explicitly mark them editorial, not verified printed labels.
    if count_changed or (all_complete and measures and measures[0].get('number') == '1' and len({m.get('number') for m in measures}) != len(measures)):
        start = measures[0].get('number', '1')
        if start.isdecimal() and all(m.get('number', '').isdecimal() for m in measures):
            for i, m in enumerate(output, int(start)):
                m.set('number', str(i))
            audit.append({'action': 'normalize_measure_ordinals', 'count': len(output), 'printed_numbering_verified': False,
                          'note': 'sequential MusicXML ordinals; implicit bars and unmatched musical cells require printed numbering review'})
        # The old part may include metadata in unusual scores; only replace its
        # measure list after confirming that it has no other direct children.
        if any(child.tag != 'measure' for child in part):
            result.update({'status': 'not_aligned', 'reason': 'unsupported part contents', 'changes_applied': 0})
            return data, [], result
        part[:] = output
    result['status'] = 'aligned' if all_complete else 'partial'
    result['changes_applied'] = len(audit)
    return (ET.tostring(root, encoding='utf-8', xml_declaration=True), audit, result) if audit else (data, audit, result)
