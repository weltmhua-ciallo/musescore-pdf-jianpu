"""Local, evidence-scoped comparison of a source PDF and a native MuseScore export.

This module never treats matching page or notation counts as proof of OMR accuracy.
It preserves the editable score, the actual MuseScore PDF, the exported MusicXML,
and a page-by-page comparison for manual verification.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
from html import escape
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import xml.etree.ElementTree as ET
import zipfile

from .barcounts import measure_counts
from .preprocess import mark_connected_staves, printed_measure_start, normalized_edges, staff_groups, staff_evidence, source_marks
from .preprocess import merge_staff_segments as _merge_staff_segments


def _run(command, log: Path, timeout: int, env=None):
    """Use an independent conversion process; never interact with an open score."""
    with log.open('wb') as output:
        proc = subprocess.Popen([str(x) for x in command], stdout=output,
                                stderr=subprocess.STDOUT, env=env,
                                start_new_session=(os.name == 'posix'))
        try:
            code = proc.wait(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            if os.name == 'posix':
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                proc.kill()
            proc.wait()
            raise
    if code:
        raise RuntimeError(f'命令退出码 {code}；详细日志：{log}')


def pdf_inventory(path: Path) -> dict:
    """Read page size/count even if vector evidence is not available.

    Vector line/staff recognition covers only supported clean five-line layouts.
    Image scans, rotation and unrecognized/short systems stay unassessed.
    """
    pages = []
    warnings = []
    try:
        import pdfplumber
    except ImportError:
        pdfplumber = None
    if pdfplumber is not None:
        with pdfplumber.open(path) as pdf:
            for number, page in enumerate(pdf.pages, 1):
                row = {'page': number, 'width': round(page.width, 3),
                       'height': round(page.height, 3), 'staves': [], 'status': 'unassessed'}
                if page.rotation or page.images or tuple(page.mediabox[:2]) != (0, 0) or (
                        page.cropbox and tuple(page.cropbox) != tuple(page.mediabox)):
                    row['reason'] = '图像、旋转或非默认页面框；未判断谱线和小节线。'
                else:
                    try:
                        edges = normalized_edges(page)
                        groups = staff_groups(_merge_staff_segments(edges, page.width), page.width)
                        if groups:
                            words = page.extract_words()
                            for staff in groups:
                                row['staves'].append({**staff,
                                    **staff_evidence(edges, page.chars, staff),
                                    'printed_start': printed_measure_start(words, staff),
                                    **source_marks(page.chars, page.rects, staff, page.lines)})
                            mark_connected_staves(row['staves'], edges)
                            row['status'] = 'vector_detected'
                        else:
                            row['reason'] = '未检测到满足规则的长五线谱线组。'
                    except (ValueError, KeyError, TypeError, IndexError) as exc:
                        row['reason'] = '向量谱线分析失败：' + str(exc)
                pages.append(row)
        return {'page_count': len(pages), 'pages': pages, 'warnings': warnings}
    try:
        from pypdf import PdfReader
    except ImportError:
        return {'page_count': None, 'pages': [], 'warnings': ['缺少 pdfplumber / pypdf，无法自动检查 PDF 页面。']}
    with path.open('rb') as f:
        for number, page in enumerate(PdfReader(f).pages, 1):
            width, height = float(page.mediabox.width), float(page.mediabox.height)
            if page.rotation in (90, 270):
                width, height = height, width
            pages.append({'page': number, 'width': round(width, 3), 'height': round(height, 3),
                          'staves': [], 'status': 'unassessed', 'reason': '没有 pdfplumber 向量分析库。'})
    return {'page_count': len(pages), 'pages': pages, 'warnings': ['缺少 pdfplumber，只检查页面数与尺寸。']}


def _tag(element):
    return element.tag.rsplit('}', 1)[-1]


def _children(element, name):
    return [] if element is None else [e for e in element if _tag(e) == name]


def _child(element, name):
    return next(iter(_children(element, name)), None)


def _value(element, name, default=''):
    child = _child(element, name)
    return (child.text or '').strip() if child is not None else default


def _num(value, fallback=Fraction(0)):
    try:
        return Fraction(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return fallback


def _time(element):
    beats = tuple((x.text or '').strip() for x in _children(element, 'beats'))
    types = tuple((x.text or '').strip() for x in _children(element, 'beat-type'))
    return (beats, types)


def _notation_entries(note):
    """Count elementary musical notation marks; do not count XML containers."""
    for notations in _children(note, 'notations'):
        for item in notations:
            kind = _tag(item)
            if kind in ('articulations', 'ornaments', 'technical'):
                for x in item:
                    yield (kind + ':' + _tag(x), x.get('type', ''),
                           (x.text or '').strip())
            elif kind not in ('tied',):  # tie is represented independently by <tie> or <tied>
                yield (kind, item.get('type', ''), (item.text or '').strip())


def musicxml_inventory(path: Path) -> dict:
    """Represent editable data at normalized quarter-note positions.

    IDs/voice numbering/serialization and XML divisions may legitimately change.
    Comparing event attachment is much more useful than total note counts alone.
    This inventory measures XML-to-MuseScore loss, not original PDF recognition.
    """
    root = ET.parse(path).getroot()
    if _tag(root) != 'score-partwise':
        raise ValueError('需要 score-partwise MusicXML。')
    parts = []
    totals = Counter()
    seen_meters = Counter()
    seen_rests = Counter()
    seen_dynamics = Counter()
    for pi, part in enumerate(_children(root, 'part'), 1):
        measures = []
        divisions = Fraction(1)
        staves = 1
        current_meter = {}
        current_key = {}
        staff_settings = {}
        for mi, measure in enumerate(_children(part, 'measure'), 1):
            pos = Fraction(0)
            prior_onset = Fraction(0)
            events = Counter()
            rhythms = Counter()
            notations = Counter()
            directions = Counter()
            voice_groups = defaultdict(Counter)
            attributes = Counter()
            breaks = Counter()
            label = measure.get('number', str(mi))
            for item in measure:
                kind = _tag(item)
                if kind == 'attributes':
                    value = _num(_value(item, 'divisions'), divisions)
                    if value > 0:
                        divisions = value
                    try:
                        staves = max(staves, int(_value(item, 'staves', '1')))
                    except ValueError:
                        pass
                    for t in _children(item, 'time'):
                        sig = _time(t)
                        number = t.get('number', 'all')
                        if current_meter.get(number) != sig:
                            current_meter[number] = sig
                            attributes[('time', number, str(sig))] += 1
                        if sig[0] and sig[1]:
                            seen_meters['+'.join(sig[0]) + '/' + '+'.join(sig[1])] += 1
                    for k in _children(item, 'key'):
                        sig = (_value(k, 'fifths'), _value(k, 'mode'))
                        number = k.get('number', 'all')
                        if current_key.get(number) != sig:
                            current_key[number] = sig
                            attributes[('key', number, str(sig))] += 1
                    for tag in ('clef', 'transpose'):
                        for setting in _children(item, tag):
                            scope = setting.get('number', '1' if tag == 'clef' else 'all')
                            if tag == 'clef':
                                value = (_value(setting, 'sign'), _value(setting, 'line'),
                                         _value(setting, 'clef-octave-change', '0'))
                            else:
                                value = (_value(setting, 'diatonic', '0'), _value(setting, 'chromatic', '0'),
                                         _value(setting, 'octave-change', '0'), _child(setting, 'double') is not None)
                            if staff_settings.get((tag, scope)) != value:
                                staff_settings[tag, scope] = value
                                attributes[(tag, scope, str((str(pos), value)))] += 1
                    for style in _children(item, 'measure-style'):
                        for rest in _children(style, 'multiple-rest'):
                            try:
                                count = int(rest.text or '')
                                if count > 1:
                                    seen_rests[count] += 1
                                    attributes[('multiple-rest', style.get('number', 'all'), str(count))] += 1
                            except ValueError:
                                pass
                elif kind in ('backup', 'forward'):
                    pos += (-1 if kind == 'backup' else 1) * _num(_value(item, 'duration')) / divisions
                elif kind == 'note':
                    grace = _child(item, 'grace') is not None
                    chord = _child(item, 'chord') is not None
                    duration = _num(_value(item, 'duration')) / divisions
                    onset = prior_onset if chord else pos
                    if not chord:
                        prior_onset = onset
                        if not grace:
                            pos += duration
                    staff = _value(item, 'staff', '1')
                    voice = _value(item, 'voice', '1')
                    pitch = _child(item, 'pitch')
                    rest = _child(item, 'rest')
                    unpitched = _child(item, 'unpitched')
                    if pitch is not None:
                        symbol = ('pitch', _value(pitch, 'step'), str(_num(_value(pitch, 'alter'))), _value(pitch, 'octave'))
                        totals['pitched_notes'] += 1
                    elif rest is not None:
                        symbol = ('rest',)
                        totals['rests'] += 1
                    elif unpitched is not None:
                        symbol = ('unpitched', _value(unpitched, 'display-step'), _value(unpitched, 'display-octave'))
                        totals['unpitched_notes'] += 1
                    else:
                        symbol = ('unknown',)
                        totals['unknown_notes'] += 1
                    # Track note timings independently from displayed note type/dots.
                    event = (staff, str(onset), str(duration), 'grace' if grace else 'normal', *symbol)
                    events[event] += 1
                    if symbol[0] != 'rest':
                        voice_groups[(staff, voice)][event] += 1
                    rhythms[(*event, _value(item, 'type'), len(_children(item, 'dot')),
                             _child(item, 'cue') is not None)] += 1
                    poskey = (staff, str(onset), ':'.join(symbol))
                    ties = {x.get('type', '') for x in _children(item, 'tie')}
                    for n in _children(item, 'notations'):
                        ties.update(x.get('type', '') for x in _children(n, 'tied'))
                    for t in ties:
                        if t:
                            notations[(*poskey, 'tie', t, '')] += 1
                    for mark in _notation_entries(item):
                        notations[(*poskey, *mark)] += 1
                    for l in _children(item, 'lyric'):
                        notations[(*poskey, 'lyric', l.get('number', ''), _value(l, 'text'))] += 1
                    totals['chord_tones'] += int(chord)
                    totals['grace_notes'] += int(grace)
                elif kind == 'direction':
                    offset = _num(_value(item, 'offset')) / divisions
                    loc = (_value(item, 'staff', '1'), str(pos+offset))
                    for dtype in _children(item, 'direction-type'):
                        for mark in dtype:
                            mk = _tag(mark)
                            if mk == 'dynamics':
                                for dynamic in mark:
                                    dv = _tag(dynamic) if _tag(dynamic) != 'other-dynamics' else (dynamic.text or '').strip()
                                    seen_dynamics[dv] += 1
                                    directions[(*loc, 'dynamic', dv)] += 1
                            elif mk in ('wedge', 'rehearsal', 'words', 'metronome', 'pedal', 'octave-shift', 'dashes', 'bracket', 'coda', 'segno'):
                                value = ':'.join([mark.get('type', ''), ''.join(mark.itertext()).strip()])
                                directions[(*loc, mk, value)] += 1
                elif kind == 'barline':
                    for repeat in _children(item, 'repeat'):
                        directions[('barline', item.get('location', ''), 'repeat', repeat.get('direction', ''))] += 1
                    for ending in _children(item, 'ending'):
                        directions[('barline', item.get('location', ''), 'ending', ending.get('number', ''), ending.get('type', ''))] += 1
                elif kind == 'print' and mi>1:
                    if item.get('new-page') == 'yes':
                        breaks['new-page'] += 1
                    elif item.get('new-system') == 'yes':
                        breaks['new-system'] += 1
            # Canonical groups ignore local voice number renumbering.
            voice_partition = Counter(tuple(sorted(group.items())) for group in voice_groups.values())
            measures.append({'number': label, 'ordinal': mi, 'events': events,
                             'rhythms': rhythms, 'notations': notations, 'directions': directions,
                             'attributes': attributes, 'voice_partition': voice_partition,
                             'breaks': breaks})
        parts.append({'ordinal': pi, 'measure_count': len(measures), 'staves': staves, 'measures': measures})
    return {'parts': parts, 'totals': dict(totals), 'meters': dict(seen_meters),
            'multirests': dict(seen_rests), 'dynamics': dict(seen_dynamics)}


def _check(identifier, status, detail, source=None, output=None, **extra):
    return {'id': identifier, 'status': status, 'detail': detail,
            'source': source, 'output': output, **extra}


def _bar_count(staff):
    # Combine close lines of a double/repeat bar and exclude initial borders.
    group = []
    for x in sorted(staff.get('barlines', [])):
        if x <= staff['left'] + staff['gap'] * .8:
            continue
        if not group or x - group[-1] > staff['gap'] * .65:
            group.append(x)
        else:
            group[-1] = x
    return len(group)


def compare_pdf_layout(source, output):
    checks = []
    a, b = source['page_count'], output['page_count']
    if a is None or b is None:
        return [_check('page_count', 'unknown', '无法取得页数。', a, b)]
    checks.append(_check('page_count', 'match' if a == b else 'difference',
                         'PDF 页数（分页不同会影响逐页对应）。', a, b))
    dims_a = [[p['width'], p['height']] for p in source['pages']]
    dims_b = [[p['width'], p['height']] for p in output['pages']]
    same_dims = a == b and all(max(abs(x-y) for x, y in zip(xa, xb)) <= 1 for xa, xb in zip(dims_a, dims_b))
    checks.append(_check('page_sizes', 'match' if same_dims else 'difference',
                         '页面尺寸单位 pt（每一维容许 1 pt 的导出舍入误差）。', dims_a, dims_b))
    count_a = [len(p['staves']) if p['status'] == 'vector_detected' else None for p in source['pages']]
    count_b = [len(p['staves']) if p['status'] == 'vector_detected' else None for p in output['pages']]
    all_detected = all(x is not None for x in count_a+count_b)
    detectable = a == b and all_detected
    checks.append(_check('printed_staff_total', ('match' if sum(count_a)==sum(count_b) else 'difference') if all_detected else 'unknown',
                         '检测到的长五线谱线组总数，供不同分页的结果参考；不等同总系统数。', sum(count_a) if all_detected else None, sum(count_b) if all_detected else None))
    checks.append(_check('printed_staff_geometry', ('match' if count_a == count_b else 'difference') if detectable else 'unknown',
                         '逐页已检测的长五线谱线组数量。短末行、图像谱、非五线谱可能不可检测；这不是系统数或音符数。', count_a, count_b))
    bar_a = [[_bar_count(s) for s in p['staves']] if p['status'] == 'vector_detected' else None for p in source['pages']]
    bar_b = [[_bar_count(s) for s in p['staves']] if p['status'] == 'vector_detected' else None for p in output['pages']]
    comparable = detectable and count_a == count_b and all(x > 0 for row in bar_a+bar_b for x in row)
    checks.append(_check('printed_barlines', ('match' if bar_a == bar_b else 'difference') if comparable else 'unknown',
                         '按页与谱表的已检测小节线列；合并双线/反复线，排除起始边线。不同版式、跨谱表和缩略休止时不可等同逻辑小节数量。', bar_a, bar_b))
    if detectable and count_a == count_b:
        source_geometry = [[[round(s['top'], 2), round(s['left'], 2), round(s['right'], 2), round(s['gap'], 2)] for s in p['staves']] for p in source['pages']]
        output_geometry = [[[round(s['top'], 2), round(s['left'], 2), round(s['right'], 2), round(s['gap'], 2)] for s in p['staves']] for p in output['pages']]
        near = all(max(abs(x-y) for x, y in zip(sa, sb)) <= 2 for pa, pb in zip(source_geometry, output_geometry) for sa, sb in zip(pa,pb))
        checks.append(_check('staff_positions', 'match' if near else 'difference',
                             '按页检测到的谱表顶线、左右端点及线间距，单位 pt，允许 2 pt 差异；不检验其他符号位置。', source_geometry, output_geometry))
    else:
        checks.append(_check('staff_positions', 'unknown', '页/谱表无法可靠逐一对应，未宣称位置一致。'))
    return checks


def compare_musicxml(source, output):
    if source is None:
        return [_check('native_import', 'unknown', '输入已是原生 MuseScore 工程，未声称其与原 PDF 音符一致；只重新导出核对。')]
    a, b = source['parts'], output['parts']
    shape_a = [(p['measure_count'], p['staves']) for p in a]
    shape_b = [(p['measure_count'], p['staves']) for p in b]
    checks = [_check('native_part_structure', 'match' if shape_a == shape_b else 'difference',
                     'MusicXML 导入前与 MuseScore 再导出的分部逻辑小节数、最大谱表数。', shape_a, shape_b)]
    keys = {'events': ('native_note_events', '音符/休止的谱表、相对拍位、时值、音高和倚音状态'),
            'rhythms': ('native_written_rhythm', '记谱类型、附点与提示音'),
            'voice_partition': ('native_voices', '同谱表的声部分组（忽略声部编号变化）'),
            'notations': ('native_notation_marks', '连奏、延音、奏法及歌词位置标记'),
            'directions': ('native_directions', '力度、发夹、速度、反复及文字等位置标记'),
            'attributes': ('native_attributes', '谱号、调号、拍号、移调及缩略休止声明'),
            'breaks': ('native_explicit_breaks', '显式 MusicXML 系统/分页断点（自动换行可能更多）')}
    if shape_a != shape_b:
        for _, (identifier, label) in keys.items():
            checks.append(_check(identifier, 'unknown', label + '：分部/小节无法按序可靠对应。'))
        return checks
    for key, (identifier, label) in keys.items():
        diffs = []
        for pa, pb in zip(a,b):
            for ma, mb in zip(pa['measures'], pb['measures']):
                ca, cb = ma[key], mb[key]
                if ca != cb:
                    diffs.append({'part':pa['ordinal'], 'measure_index':ma['ordinal'],
                                  'source_number':ma['number'], 'output_number':mb['number'],
                                  'missing_or_changed':sum((ca-cb).values()),
                                  'added_or_changed':sum((cb-ca).values()),
                                  'source_examples':[repr(x) for x in list(ca-cb)[:6]],
                                  'output_examples':[repr(x) for x in list(cb-ca)[:6]]})
        checks.append(_check(identifier, 'difference' if diffs else 'match',
                             label+'；为导入前后数据比较，差异可能是合理的记谱规范化，也可能是丢失。',
                             different_measures=len(diffs), locations=diffs[:200], locations_truncated=len(diffs)>200))
    return checks


def compare_source_marks(source, native):
    """Source PDF printed evidence (not complete) vs exported MusicXML inventory."""
    meters = Counter()
    rests = Counter()
    dynamics = Counter()
    for p in source.get('pages', []):
        for staff in p.get('staves', []):
            for mark in staff.get('meters', []):
                meters[f'{mark["beats"]}/{mark["beat_type"]}'] += 1
            for mark in staff.get('multiple_rests', []):
                rests[mark['count']] += 1
            for mark in staff.get('dynamics', []):
                dynamics[mark['text']] += 1
    checks=[]
    for identifier, evidence, exported, detail in (
        ('source_meter_evidence', meters, native['meters'], '原 PDF 中可读的拍号数字与原生导出 XML 拍号种类。反复、提示拍号会影响数量，因此这里只比较是否出现该拍号。'),
        ('source_dynamic_evidence', dynamics, native['dynamics'], '原 PDF 中可读的力度字形与原生导出 XML 力度种类；不保证位置、次数或全部力度。'),
        ('source_multirest_evidence', rests, native['multirests'], '逐种比较原 PDF 已读到的缩略数字与工程再导出时的出现次数，额外或缺少的组均需核对。')):
        if not evidence:
            status='unknown'
        elif identifier == 'source_multirest_evidence':
            # Use multiplicity only for a single-part, single-staff score: a
            # printed total can duplicate the same rest group across staves.
            if len(native['parts']) == 1 and native['parts'][0]['staves'] == 1:
                status='match' if evidence==Counter(exported) else 'difference'
            else:
                status='unknown'
        else:
            status='match' if set(evidence) <= set(exported) else 'difference'
        checks.append(_check(identifier, status, detail, dict(evidence), exported,
                             not_seen=[str(x) for x in evidence if x not in exported]))
    counts=source.get('measure_counts',{})
    if not counts.get('systems') and counts.get('source_logical') is not None and len(native['parts'])==1 and native['parts'][0]['staves']==1:
        part=native['parts'][0]
        total=counts['source_logical']
        actual=[]
        for m in part['measures']:
            for (kind,_,value),times in m['attributes'].items():
                if kind=='multiple-rest':
                    actual.extend([[m['ordinal'],m['ordinal']+int(value)-1]]*times)
        expected=counts['source_rest_ranges']
        checks.append(_check('source_logical_measures','match' if total==part['measure_count'] else 'difference',
                             '原谱按印刷顺序展开后的估计小节数，与工程再导出的实际小节数。',total,part['measure_count']))
        checks.append(_check('source_rest_ranges','match' if expected==actual else 'difference',
                             '逐组比较多小节休止的起止序号。原生重新分组或增加缩略也会列为差异。',expected,actual))
    elif counts.get('systems') and counts.get('source_logical') is not None and native['parts']:
        total = counts['source_logical']
        totals = [part['measure_count'] for part in native['parts']]
        checks.append(_check('source_logical_measures', 'match' if all(n == total for n in totals) else 'difference',
                             '同一谱组按印刷顺序计数一次，并逐个核对工程分部。', total, totals))
        expected = counts['source_rest_ranges']
        groups = {}
        for part in native['parts']:
            for staff in range(1, part['staves'] + 1):
                ranges = []
                for measure in part['measures']:
                    for (kind, scope, count), repeats in measure['attributes'].items():
                        if kind == 'multiple-rest' and scope in ('all', str(staff)):
                            start = measure['ordinal']
                            ranges.extend([[start, start + int(count) - 1]] * repeats)
                groups[f"{part['ordinal']}/{staff}"] = ranges
        checks.append(_check('source_rest_ranges', 'match' if all(r == expected for r in groups.values()) else 'difference',
                             '原谱各行共同印出的缩略休止区间，与工程每个分部及谱表逐一比对。', expected, groups))
    else:
        checks.append(_check('source_logical_measures', 'unknown', '原谱小节线或分谱对应关系不足，展开后总数待核对。'))
        checks.append(_check('source_rest_ranges', 'unknown', '原谱缩略区间未能逐一定位。'))
    if counts.get('systems'):
        printed = sorted({row['staves'] for row in counts['systems']})
        exported = sum(part['staves'] for part in native['parts'])
        status = ('match' if printed == [exported] else
                  'difference' if exported < max(printed) else 'unknown')
        checks.append(_check('source_staff_count', status, '比较同时印出的谱表行数与工程声明；隐藏谱表需人工核对。',
                             printed, exported))
    return checks


def _preview(pdf, folder, timeout, pages, limit=50):
    pp = shutil.which('pdftoppm')
    if not pp:
        raise RuntimeError('缺少 Poppler 的 pdftoppm，跳过页图预览。')
    folder.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    if os.name == 'posix' and not env.get('FONTCONFIG_FILE'):
        # The bundled macOS Poppler may otherwise repeatedly attempt to write
        # a read-only global font cache. Use this run's disposable cache.
        import sys
        if sys.platform == 'darwin':
            cache = folder/'fontcache'
            cache.mkdir(exist_ok=True)
            conf = folder/'fonts.conf'
            conf.write_text('<?xml version="1.0"?><fontconfig><dir>/System/Library/Fonts</dir><dir>/Library/Fonts</dir><cachedir>'+escape(str(cache))+'</cachedir></fontconfig>', encoding='utf-8')
            env['FONTCONFIG_FILE']=str(conf)
    last = min(pages or limit, limit)
    _run([pp, '-f', '1', '-l', str(last), '-scale-to', '1500', '-png', pdf, folder/'page'], folder/'render.log', timeout, env=env)
    images = sorted(folder.glob('page-*.png'), key=lambda p:int(p.stem.rsplit('-',1)[1]))
    if not images:
        raise RuntimeError('Poppler 未输出对照页图。')
    return images


def write_reports(report, destination, source_previews=(), output_previews=()):
    destination = Path(destination)
    (destination/'consistency.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    names = {'match':'所查证据一致', 'difference':'差异待复核', 'unknown':'未能判断'}
    labels = {'page_count':'页数', 'page_sizes':'纸张尺寸', 'printed_staff_total':'检测谱表总数',
              'printed_staff_geometry':'逐页谱表数', 'printed_barlines':'检测小节线列', 'staff_positions':'谱表几何位置',
              'native_import':'原生工程输入', 'native_part_structure':'原生导入分部与小节',
              'native_note_events':'音符与休止事件', 'native_written_rhythm':'附点与记谱时值',
              'native_voices':'声部结构', 'native_notation_marks':'连线、奏法及歌词',
              'native_directions':'速度、力度及反复', 'native_attributes':'谱号、调拍号、移调与休止声明',
              'native_explicit_breaks':'显式分行分页', 'source_meter_evidence':'原谱可读拍号',
              'source_dynamic_evidence':'原谱可读力度', 'source_multirest_evidence':'原谱可读休止缩略',
              'source_staff_count':'同一谱组的谱表数','source_rest_ranges':'缩略休止起止小节','source_logical_measures':'展开后小节总数'}
    def desc_value(value):
        if value is None:
            return '—'
        text=json.dumps(value,ensure_ascii=False,separators=(',',':'))
        return text if len(text)<180 else text[:177]+'…'
    lines = ['# 原谱与 MuseScore 原生 PDF 对照', '',
        '**待人工确认。** 检查通过只代表对应证据未发现差异，不代表原谱全部音符、符号和布局已正确。',
        '', '本目录保留可编辑 `editable.mscz`、MuseScore 从该工程重新导出的 `musescore-export.pdf`，及 `musescore-roundtrip.musicxml`。',
        '', '| 检查 | 结果 | 范围 |', '|---|---|---|']
    for check in report['checks']:
        label=labels.get(check['id'],check['id'])
        lines.append(f'| {label} | {names[check["status"]]} | {check["detail"].replace("|", "／")} |')
    lines += ['', '逐小节差异及证据值见 `consistency.json`。`comparison.html` 提供按页并排核对；页码相同不等于乐句已对齐。', '']
    for warning in report['warnings']:
        lines.append('- '+warning)
    (destination/'consistency.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    cells=[]
    for number in range(1, max(len(source_previews),len(output_previews))+1):
        row=[]
        for preview, label in ((source_previews,'原始 PDF'),(output_previews,'MuseScore 导出 PDF')):
            row.append(f'<div><h3>{label} · 第 {number} 页</h3>' +
                       (f'<img loading="lazy" alt="{label} 第 {number} 页" src="{escape(preview[number-1].relative_to(destination).as_posix(),quote=True)}">' if number<=len(preview) else '<p>该页不存在或未生成预览</p>')+'</div>')
        cells.append('<section class="pair">'+''.join(row)+'</section>')
    def row(c):
        values = '' if c.get('source') is None and c.get('output') is None else '<p class="small">原值：'+escape(desc_value(c.get('source')))+'<br>导出：'+escape(desc_value(c.get('output')))+'</p>'
        locations=c.get('locations',[])
        details=''
        if locations:
            details='<details><summary>查看 '+str(c.get('different_measures',len(locations)))+' 个差异小节</summary><ul>' + ''.join(
                f'<li>分部 {l["part"]} · 小节 {escape(l["source_number"])} → {escape(l["output_number"])}：原值缺少/变化 {l["missing_or_changed"]} 项，新增/变化 {l["added_or_changed"]} 项</li>' for l in locations[:30])+'</ul><p>全部检测位置请查看 JSON 报告。</p></details>'
        return f'<tr><td>{escape(labels.get(c["id"],c["id"]))}</td><td class="{escape(c["status"])}">{names[c["status"]]}</td><td>{escape(c["detail"])}{values}{details}</td></tr>'
    table=''.join(row(c) for c in report['checks'])
    warnings=''.join(f'<li>{escape(w)}</li>' for w in report['warnings'])
    (destination/'comparison.html').write_text('''<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>原谱与 MuseScore 导出对照</title><style>
body{max-width:1550px;margin:auto;padding:16px;background:#f4f5f7;color:#23282e;font:15px/1.6 system-ui,sans-serif}header,table,.pair{background:white;border:1px solid #ddd;border-radius:8px;padding:14px;margin-bottom:14px}h1{font-size:24px;margin:0}table{border-collapse:collapse;width:100%}td,th{padding:8px;border-bottom:1px solid #ddd;text-align:left;vertical-align:top}.match{color:#236c40}.difference{color:#ad381b}.unknown{color:#755c18}.small{font-size:13px;overflow-wrap:anywhere;color:#424c59}.pair{display:grid;grid-template-columns:1fr 1fr;gap:12px;align-items:start}.pair img{width:100%;height:auto;border:1px solid #ccd0d4}.pair h3{margin-top:0}.pair p{text-align:center}a{color:#275e9c}@media(max-width:750px){.pair{grid-template-columns:1fr}}
</style><header><h1>原谱与 MuseScore 原生导出对照</h1><p>待人工确认：检查一致不代表每个音符和符号正确。以下仅按物理页顺序并排显示，分行分页不同不能保证小节对齐。</p><p><a href="editable.mscz">可编辑工程</a> · <a href="musescore-export.pdf">MuseScore 导出 PDF</a> · <a href="musescore-roundtrip.musicxml">原生再导出 MusicXML</a> · <a href="consistency.json">详细差异 JSON</a></p></header><table><thead><tr><th>检测项</th><th>结果</th><th>说明</th></tr></thead><tbody>'''+table+'</tbody></table><ul>'+warnings+'</ul>'+''.join(cells)+'</html>', encoding='utf-8')


def _layout_distance(source, output):
    """Only compare fully detected vector pages; smaller is better."""
    def counts(inv):
        pages = inv.get('pages', [])
        if not pages or any(p.get('status') != 'vector_detected' for p in pages):
            return None
        return [len(p['staves']) for p in pages]
    before, after = counts(source), counts(output)
    if before is None or after is None:
        return None
    from itertools import zip_longest
    return (abs(len(before)-len(after)), abs(sum(before)-sum(after)),
            sum(abs(a-b) for a,b in zip_longest(before,after,fillvalue=0)))


def _can_refine_layout(input_xml, original, output, native_inventory):
    distance = _layout_distance(original, output)
    if distance is None or not any(distance):
        return False
    if output['page_count'] <= original['page_count'] and sum(len(p['staves']) for p in output['pages']) <= sum(len(p['staves']) for p in original['pages']):
        return False
    parts = native_inventory.get('parts', [])
    if len(parts)!=1 or parts[0].get('staves')!=1:
        return False
    root=ET.parse(input_xml).getroot()
    parts_xml=_children(root,'part')
    if len(parts_xml)!=1:
        return False
    measures=_children(parts_xml[0],'measure')
    breaks=sum(1 for m in measures[1:] if any(p.get('new-system')=='yes' or p.get('new-page')=='yes' for p in _children(m,'print')))
    return bool(measures) and breaks+1==sum(len(p['staves']) for p in original['pages'])


def _refine_layout(executable, input_xml, destination, original, export_inventory, native_inventory, timeout):
    """Try one denser native style only if all checked musical data is unchanged."""
    audit={'status':'not_applicable'}
    if not _can_refine_layout(input_xml,original,export_inventory,native_inventory):
        return export_inventory,native_inventory,audit
    editable=destination/'editable.mscz'
    out_pdf=destination/'musescore-export.pdf'
    out_xml=destination/'musescore-roundtrip.musicxml'
    try:
        with zipfile.ZipFile(editable) as archive:
            style=ET.fromstring(archive.read('score_style.mss'))
        density=style.find('./Style/spacingDensity')
        if density is None or float(density.text)!=1:
            return export_inventory,native_inventory,audit
        candidate=destination/'layout-candidate'
        candidate.mkdir()
        density.text='1.5'
        candidate_style=candidate/'spacing.mss'
        ET.ElementTree(style).write(candidate_style,encoding='utf-8',xml_declaration=True)
        candidate_score=candidate/'candidate.mscz'
        candidate_pdf=candidate/'candidate.pdf'
        candidate_xml=candidate/'candidate.musicxml'
        _run([executable,'-S',candidate_style,'-o',candidate_score,editable],candidate/'style.log',timeout)
        _run([executable,'-o',candidate_pdf,candidate_score],candidate/'export-pdf.log',timeout)
        _run([executable,'-o',candidate_xml,candidate_score],candidate/'export-musicxml.log',timeout)
        candidate_layout=pdf_inventory(candidate_pdf)
        candidate_music=musicxml_inventory(candidate_xml)
        semantic=[c for c in compare_musicxml(native_inventory,candidate_music) if c['id']!='native_explicit_breaks']
        before,after=_layout_distance(original,export_inventory),_layout_distance(original,candidate_layout)
        dims_ok=all(any(abs(p['width']-q['width'])<=1 and abs(p['height']-q['height'])<=1 for q in original['pages']) for p in candidate_layout['pages'])
        audit={'status':'rejected','spacing_density':[1,1.5],'layout_distance_before':before,'layout_distance_after':after,
               'semantic_checks':[{k:c[k] for k in ('id','status')} for c in semantic]}
        # Every metric must be non-worsening, with at least one improvement.
        if after is not None and dims_ok and all(x<=y for x,y in zip(after,before)) and after!=before and all(c['status']=='match' for c in semantic):
            backup=destination/'layout-before'
            backup.mkdir()
            for original_file in (editable,out_pdf,out_xml):
                shutil.copy2(original_file,backup/original_file.name)
            try:
                for src,dst in ((candidate_score,editable),(candidate_pdf,out_pdf),(candidate_xml,out_xml)):
                    shutil.copy2(src,dst)
            except OSError:
                for dst in (editable,out_pdf,out_xml):
                    shutil.copy2(backup/dst.name,dst)
                raise
            audit['status']='accepted'
            return candidate_layout,candidate_music,audit
    except (OSError,ValueError,RuntimeError,KeyError,TypeError,ET.ParseError,zipfile.BadZipFile,subprocess.TimeoutExpired) as exc:
        audit={'status':'failed','error':str(exc)}
    return export_inventory,native_inventory,audit


def create_roundtrip(source_pdf: Path, musicxml: Path, destination: Path,
                     musescore_executable: str | Path, timeout=120, *, source_evidence=None) -> dict:
    """Generate the editable score, then export PDF and XML from that exact .mscz.

    Existing target files are never overwritten. Native score input is copied
    (.mscz) or converted to a new .mscz (.mscx), never saved back to source.
    A successful report remains review_required; missing evidence stays unknown.
    """
    source_pdf, musicxml, destination = map(lambda p: Path(p).resolve(), (source_pdf,musicxml,destination))
    if not source_pdf.is_file() or not musicxml.is_file():
        raise FileNotFoundError('原 PDF 和输入乐谱必须是已存在的文件。')
    if musicxml.suffix.lower() not in ('.musicxml','.xml','.mscz','.mscx'):
        raise ValueError('输入乐谱需为 MusicXML、MSCZ 或 MSCX。')
    if not isinstance(timeout,(int,float)) or timeout<=0:
        raise ValueError('timeout 必须大于 0。')
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        raise FileExistsError('一致性核验需使用新的空目录，避免覆盖已编辑的乐谱：'+str(destination))
    native = musicxml.suffix.lower() in ('.mscz','.mscx')
    input_inventory = None if native else musicxml_inventory(musicxml)
    extraction_failed = False
    try:
        original_inventory = pdf_inventory(source_pdf)
    except (ValueError, OSError, RuntimeError, TypeError, KeyError) as exc:
        original_inventory = {'page_count':None,'pages':[],'warnings':['原 PDF 信息提取失败：'+str(exc)]}
        extraction_failed = True
    editable = destination/'editable.mscz'
    out_pdf = destination/'musescore-export.pdf'
    out_xml = destination/'musescore-roundtrip.musicxml'
    if musicxml.suffix.lower()=='.mscz':
        shutil.copy2(musicxml,editable)
    else:
        _run([musescore_executable,'-o',editable,musicxml],destination/'import.log',timeout)
    if not editable.is_file() or not editable.stat().st_size:
        raise RuntimeError('MuseScore 未生成可编辑工程，检查 import.log。')
    _run([musescore_executable,'-o',out_pdf,editable],destination/'export-pdf.log',timeout)
    if not out_pdf.is_file():
        raise RuntimeError('MuseScore 未生成 PDF，检查 export-pdf.log。')
    with out_pdf.open('rb') as f:
        if not f.read(1024).lstrip().startswith(b'%PDF-'):
            raise RuntimeError('MuseScore 输出不是有效 PDF。')
    _run([musescore_executable,'-o',out_xml,editable],destination/'export-musicxml.log',timeout)
    if not out_xml.is_file():
        raise RuntimeError('MuseScore 未生成再导出 MusicXML，检查 export-musicxml.log。')
    native_inventory = musicxml_inventory(out_xml)
    try:
        export_inventory = pdf_inventory(out_pdf)
    except (ValueError, OSError, RuntimeError, TypeError, KeyError) as exc:
        export_inventory = {'page_count':None,'pages':[],'warnings':['导出 PDF 信息提取失败：'+str(exc)]}
        extraction_failed = True
    layout_refinement={'status':'not_applicable'}
    if not native and not extraction_failed:
        export_inventory,native_inventory,layout_refinement=_refine_layout(
            musescore_executable,musicxml,destination,original_inventory,export_inventory,native_inventory,timeout)
    checks = compare_pdf_layout(original_inventory,export_inventory)
    checks += compare_musicxml(input_inventory,native_inventory)
    evidence = source_evidence if source_evidence and any(
        page.get('staves') for page in source_evidence.get('pages', [])
    ) else original_inventory
    if 'measure_counts' not in evidence:
        reference_xml = out_xml if native else musicxml
        evidence = {**evidence, 'measure_counts': measure_counts(reference_xml.read_bytes(), evidence)}
    checks += compare_source_marks(evidence, native_inventory)
    warnings = ['原始 PDF 并非音符级答案：未验证原谱每一个音高、时值、连线、奏法及排版位置。',
                'MuseScore 字体、排版引擎与其他制谱软件不完全相同。页数相同或图像接近并不能证明音乐语义一致。',
                *original_inventory['warnings'], *export_inventory['warnings']]
    if layout_refinement['status']=='accepted':
        warnings.append('已采用经比较改善的原生谱面密度（1→1.5）；所检查的音乐数据保持一致。原始导出保留于 layout-before/，仍须检查实际拥挤或避让。')
    elif layout_refinement['status'] in ('rejected','failed'):
        warnings.append('原生密度候选未通过验证，保留首次导出；详情见 layout_refinement。')
    previews = [[],[]]
    for idx,(pdf,inv,label) in enumerate(((source_pdf,original_inventory,'source'),(out_pdf,export_inventory,'export'))):
        try:
            previews[idx] = _preview(pdf,destination/'previews'/label,timeout,inv['page_count'])
            if inv['page_count'] is None or inv['page_count']>len(previews[idx]):
                warnings.append(label+' 的预览最多包含前 50 页；其余页请直接打开 PDF。')
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
            warnings.append(label+' 预览生成失败：'+str(exc))
    report = {'status':'incomplete' if extraction_failed or original_inventory['page_count'] is None or export_inventory['page_count'] is None or not all(previews) else 'needs_review',
              'review_required':True,'may_claim_exact_match':False,'input_pdf':str(source_pdf),'input_score':str(musicxml),
              'native_input':native,'checks':checks,'warnings':warnings,
              'layout_refinement':layout_refinement,
              'summary':dict(Counter(c['status'] for c in checks)),
              'outputs':{'editable_score':editable.name,'pdf':out_pdf.name,'roundtrip_musicxml':out_xml.name,
                         'report_json':'consistency.json','report_markdown':'consistency.md','comparison_html':'comparison.html'},
              'native_inventory':{k:v for k,v in native_inventory.items() if k!='parts'},
              'preview_pages':{'source':len(previews[0]),'export':len(previews[1])}}
    write_reports(report,destination,*previews)
    return report
