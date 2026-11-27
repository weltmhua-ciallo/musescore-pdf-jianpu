"""Count printed cells and logical bars separately, in written (not playback) order."""
from __future__ import annotations

import copy
import xml.etree.ElementTree as ET
from .preprocess import connected_systems
from .reconcile import (_align, _bar_boundaries, _cells, _expected, _measure_state,
                        _num, _rest_for_source_cell, _systems)


def _part_counts(part):
    measures=part.findall('{*}measure')
    ranges=[]
    issues=[]
    last_end={}
    for ordinal,m in enumerate(measures,1):
        for style in m.findall('{*}attributes/{*}measure-style'):
            mark=style.find('{*}multiple-rest')
            if mark is None:
                continue
            scope=style.get('number','all')
            text=(mark.text or '').strip()
            if not text.isascii() or not text.isdigit() or len(text)>4 or int(text)<1:
                issues.append(dict(code='INVALID_MULTIREST_COUNT',measure=m.get('number'),staff=scope))
                continue
            count = int(text)
            if count == 1:
                # MuseScore also emits this declaration for isolated full rests.
                continue
            end = ordinal + count - 1
            ranges.append(dict(start=ordinal,end=end,staff=scope))
            overlaps=any(last>=ordinal for key,last in last_end.items() if scope=='all' or key in ('all',scope))
            if end>len(measures) or overlaps:
                issues.append(dict(code='MULTIREST_RANGE_CONFLICT',measure=m.get('number'),staff=scope))
            elif any(n.find('{*}rest') is None for bar in measures[ordinal-1:end] for n in bar.findall('{*}note')
                     if scope=='all' or n.findtext('{*}staff','1')==scope):
                issues.append(dict(code='NOTES_INSIDE_MULTIREST',measure=m.get('number'),staff=scope))
            last_end[scope]=max(end,last_end.get(scope,0))
    return dict(id=part.get('id'),logical=len(measures),rest_ranges=ranges,issues=issues)


def _native_zero_width_groups_match(measures, staff, bars):
    """MuseScore exports width=0 on every measure of a compressed group.

    Compare ordinary cell widths to the PDF and require a full geometric rest
    in each zero-width cell. Ignore the printed count in this alignment step
    so a wrong native count still shows up in the independent comparison.
    """
    index = 0
    ordinary = 0
    groups = 0
    left = staff['left']
    for j, right in enumerate(bars):
        if index >= len(measures):
            return False
        measure = measures[index]
        width = _num(measure.get('width'))
        count = measure.findtext('attributes/measure-style/multiple-rest') or '1'
        if not count.isascii() or not count.isdigit() or len(count) > 3 or int(count) < 1:
            return False
        length = int(count)
        block = measures[index:index + length]
        if width == 0 and length > 1:
            if (len(block) != length or not _rest_for_source_cell(staff, bars, j, 0)
                    or any(_num(m.get('width')) != 0 or any(n.find('rest') is None
                           for n in m.findall('note')) for m in block)):
                return False
            groups += 1
        elif (length == 1 and width is not None and width > 0
              and abs(width * staff['gap'] / 10 - (right - left)) <= staff['gap'] * .8):
            ordinary += 1
        else:
            return False
        index += length
        left = right
    return index == len(measures) and ordinary > 0 and groups > 0


def _ensemble_counts(result, pages):
    """Count vertically simultaneous staves once per printed system."""
    rows = []
    ranges = []
    ordinal = 1
    number_offset = None
    for page in pages:
        systems = connected_systems(page)
        if not systems or any(len(staves) < 2 for staves in systems):
            return result
        for staves in systems:
            reference = None
            counts = None
            labels = {s['printed_start'] for s in staves if s.get('printed_start') is not None}
            if len(labels) > 1:
                return result
            if labels:
                offset = labels.pop() - ordinal
                if number_offset is not None and offset != number_offset:
                    return result
                number_offset = offset
            for staff in staves:
                gap = staff['gap']
                bars = [x for x in _bar_boundaries(staff) if x > staff['left'] + gap * .8]
                if (not bars or bars[0] - staff['left'] < 3 * gap or abs(bars[-1] - staff['right']) > gap
                        or reference is not None and (len(reference) != len(bars)
                        or any(abs(a-b) > gap * .55 for a, b in zip(reference, bars)))):
                    return result
                marks = [_rest_for_source_cell(staff, bars, j, 0) for j in range(len(bars))]
                values = [m['count'] if m else 1 for m in marks]
                if (sum(m is not None for m in marks) != len(staff.get('multiple_rests', []))
                        or counts is not None and counts != values):
                    return result
                reference, counts = bars, values
            rows.append(dict(page=page['page'], system=staves[0]['system'], staves=len(staves),
                             printed_cells=len(counts), start=ordinal, logical=sum(counts)))
            for count in counts:
                if count > 1:
                    ranges.append([ordinal, ordinal + count - 1])
                ordinal += count
    result.update(systems=rows, source_logical=ordinal-1, source_rest_ranges=ranges,
                  source_printed_cells=sum(r['printed_cells'] for r in rows),
                  status='counts_agree' if all(p['logical'] == ordinal-1
                                              for p in result['project_parts']) else 'difference')
    return result


def measure_counts(data, preparation):
    root=ET.fromstring(data)
    parts=root.findall('{*}part')
    result={'project_parts':[_part_counts(p) for p in parts],
            'source_logical':None,'source_printed_cells':None,'source_rest_ranges':[],
            'rows':[],'status':'unassessed'}
    pages=preparation.get('pages',[])
    if not parts or not pages or any(p.get('status') not in ('vector', 'vector_detected')
                                     or not p.get('staves') for p in pages):
        return result
    if (len(parts) > 1 or any(s.text != '1' for s in root.findall('.//{*}staves') + root.findall('.//{*}note/{*}staff'))
            or any(len(group) > 1 for page in pages for group in connected_systems(page))):
        return _ensemble_counts(result, pages)
    source=[(p['page'],i,st) for p in pages for i,st in enumerate(p['staves'],1)]
    systems=_systems(parts[0].findall('measure'))
    if len(source)!=len(systems) or any(s[0]!=engine[0] for s,engine in zip(source,systems)):
        return result
    ordinal=1
    consistent=True
    ranges=[]
    for i,((page,number,st),(_,ms)) in enumerate(zip(source,systems)):
        cells=_cells(ms)
        alignment=_align(st,cells) if cells else None
        bars=alignment['bars'][alignment['start']:] if alignment else _bar_boundaries(st)
        # A system's left border consumes no measure.
        bars=[x for x in bars if x>st['left']+.8*st['gap']]
        if not bars or abs(st['right']-bars[-1])>4*st['gap']:
            return result
        counts=[]
        for j in range(len(bars)):
            mark=_rest_for_source_cell(st,bars,j,0)
            counts.append(mark['count'] if mark else 1)
        complete=sum(c>1 for c in counts)==len(st.get('multiple_rests',[]))
        start=st.get('printed_start')
        next_start=source[i+1][2].get('printed_start') if i+1<len(source) else None
        span=next_start-start if start is not None and next_start is not None else None
        total=sum(counts)
        geometry_matches = alignment is not None or _native_zero_width_groups_match(ms, st, bars)
        supported = complete and (geometry_matches or span == total) and (span is None or span == total)
        empty_pitched=[]
        if alignment and not alignment['unmatched']:
            for cell,(idx,_) in zip(cells,alignment['pairs']):
                m=cell['measures'][0]
                if cell['count']!=1 or len(m):
                    continue
                left=st['left'] if idx==alignment['start'] else alignment['bars'][idx-1]
                right=alignment['bars'][idx]
                heads=[s for s in st.get('symbols',{}).get('shapes',[]) if s['kind']=='head' and left<s['x']<right]
                if len(heads)>=2:
                    empty_pitched.append(m.get('number'))
        consistent &= supported
        result['rows'].append(dict(page=page,staff=number,printed_start=start,next_printed_start=next_start,
                                   printed_cells=len(bars),source_logical=total,project_logical=len(ms),
                                   label_span=span,source_consistent=supported,empty_cells_with_heads=empty_pitched))
        for c in counts:
            if c>1:
                ranges.append([ordinal,ordinal+c-1])
            ordinal+=c
    # Verify nonconsecutive labels as well, allowing excerpts with a numbering offset.
    offset=None
    ordinal=1
    for row in result['rows']:
        if row['printed_start'] is not None:
            delta=row['printed_start']-ordinal
            if offset is not None and delta!=offset:
                consistent=False
            offset=delta
        ordinal+=row['source_logical']
    result['source_printed_cells']=sum(r['printed_cells'] for r in result['rows'])
    if consistent:
        result.update(source_logical=ordinal-1,source_rest_ranges=ranges,
                      status='counts_agree' if all(r['source_logical']==r['project_logical'] for r in result['rows']) else 'difference')
    else:
        result['status']='source_conflict'
    return result


def retry_rows(report):
    return {(r['page'],r['staff']) for r in report['rows'] if r['source_consistent'] and
            (r['empty_cells_with_heads'] or r['label_span']==r['source_logical'] and r['source_logical']>r['project_logical'])}


def _events(measure):
    return [(n.findtext('pitch/step'),n.findtext('pitch/alter','0'),n.findtext('pitch/octave'),
             n.find('rest') is not None,n.findtext('duration'),n.findtext('voice','1'),n.find('chord') is not None)
            for n in measure.findall('note')]


def _matches_source(measure,st,left,right,scale,state):
    """Limit donor material to one complete voice with independently located heads."""
    exp=_expected(state)
    notes=measure.findall('note')
    if (not exp or not notes or any(c.tag not in ('note','direction') for c in measure) or
            len({n.findtext('voice','1') for n in notes})!=1 or
            any(n.find('grace') is not None or n.find('unpitched') is not None or
                n.find('instrument') is not None or not (n.findtext('duration') or '').isdigit() for n in notes)):
        return False
    if sum(int(n.findtext('duration')) for n in notes if n.find('chord') is None)!=exp:
        return False
    heads=sorted(s['x'] for s in st.get('symbols',{}).get('shapes',[]) if s['kind']=='head' and left<s['x']<right)
    positions=[_num(n.get('default-x')) for n in notes if n.find('pitch') is not None]
    return (bool(heads) and None not in positions and len(heads)==len(positions) and
            all(abs(x-(left+t*scale))<st['gap']*.48 for x,t in zip(heads,sorted(positions))))


def _tonal_context(measures):
    state={}
    contexts={}
    for m in measures:
        for a in m.findall('attributes'):
            for tag in ('key','clef','transpose'):
                el=a.find(tag)
                if el is not None:
                    state[tag]=tuple((e.tag,e.text) for e in el)
        contexts[m]=state.copy()
    return contexts


def recover_missing_bars(primary, alternate, prep, targets):
    """Recover verified empty bars and row-tail omissions from a second reading."""
    a,b=ET.fromstring(primary),ET.fromstring(alternate)
    rows=[]
    states=[]
    tonal=[]
    source=[(p['page'],i,s) for p in prep['pages'] for i,s in enumerate(p['staves'],1)]
    for root in (a,b):
        if (len(root.findall('part'))!=1 or any(s.text!='1' for s in root.findall('.//staves')+root.findall('.//note/staff'))):
            return primary,[]
        measures=root.findall('part/measure')
        sequence=_systems(measures)
        if len(sequence)!=len(source) or any(p!=src[0] for (p,_),src in zip(sequence,source)):
            return primary,[]
        rows.append(sequence)
        states.append(_measure_state(measures))
        tonal.append(_tonal_context(measures))
    part=a.find('part')
    if any(m.tag!='measure' or not m.get('number','').isascii() or not m.get('number','').isdigit() for m in part):
        return primary,[]
    audit=[]
    for i,(page,num,st) in enumerate(source):
        if (page,num) not in targets:
            continue
        old=_cells(rows[0][i][1])
        new=_cells(rows[1][i][1])
        aligned=_align(st,new) if new else None
        if not old or not aligned or aligned['unmatched'] or len(new)-len(old) not in (0,1):
            continue
        adds_bar=len(new)>len(old)
        if adds_bar and (old[-1]['count']!=1 or new[-1]['count']!=1 or new[-2]['count']!=1):
            continue
        prefix=old[:-1] if adds_bar else old
        if any(u['count']!=v['count'] or abs(u['width']-v['width'])>4 for u,v in zip(prefix,new)):
            continue
        last=old[-1]['measures'][0]
        merged=adds_bar and abs(old[-1]['width']-new[-2]['width']-new[-1]['width'])<=4
        if adds_bar and not merged and abs(old[-1]['width']-new[-2]['width'])>4:
            continue
        # Stage an entire row before applying any replacements.
        replacements=[]
        for j,cell in enumerate(new):
            existing=old[j]['measures'][0] if j<len(old) else None
            donor=cell['measures'][0]
            if existing is not None and len(existing):
                if existing is last and merged:
                    if (_events(last)!=_events(donor) or any(_num(n.get('default-x')) is None or
                            not 0<=float(n.get('default-x'))<cell['width'] for n in last.findall('note'))):
                        break
                continue
            k=aligned['pairs'][j][0]
            left=st['left'] if k==aligned['start'] else aligned['bars'][k-1]
            anchor=existing if existing is not None else last
            state=states[0][anchor]
            div,meter=states[1][donor]
            if (cell['count']!=1 or div!=state[0] or meter is not None and meter!=state[1]
                    or tonal[0][anchor]!=tonal[1][donor] or
                    not _matches_source(donor,st,left,aligned['bars'][k],aligned['scale'],state)):
                break
            replacements.append((existing,donor))
        else:
            if not replacements or adds_bar and replacements[-1][0] is not None:
                continue
            for existing,donor in replacements:
                if existing is None:
                    part.insert(list(part).index(last)+1,copy.deepcopy(donor))
                else:
                    existing.extend(copy.deepcopy(list(donor)))
            if merged:
                last.set('width',str(new[-2]['width']))
            audit.append(dict(action='recover_missing_bar_from_rescan' if adds_bar else 'recover_empty_bar_from_rescan',
                              page=page,staff=num,restored_bars=int(adds_bar),filled_empty_bars=len(replacements)-int(adds_bar),
                              evidence='aligned bar ends, notehead positions and complete duration'))
    if not audit:
        return primary,[]
    if any(item['restored_bars'] for item in audit):
        for index,m in enumerate(part,int(part[0].get('number'))):
            m.set('number',str(index))
    return ET.tostring(a,encoding='utf-8',xml_declaration=True),audit
