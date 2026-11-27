"""Positioned source symbols for narrowly verifiable editing repairs."""
from __future__ import annotations

import xml.etree.ElementTree as ET


def staff_symbols(page, staff):
    gap, top = staff['gap'], staff['top']
    left, right = staff['left'], staff['right']
    marks, meters, shapes, stems, obstacles = [], [], [], [], []
    for c in page.chars:
        name = c['fontname'].split('+')[-1]
        if name not in ('Leland', 'Bravura', 'Petaluma', 'Maestro'):
            continue
        matrix = c.get('matrix')
        if not matrix or matrix[1] or matrix[2] or not left <= c['x0'] < right:
            continue
        y = (page.height - matrix[5] - top) / gap
        if not -5 <= y <= 9:
            continue
        code = ord(c['text']) if len(c['text']) == 1 else -1
        marks.append(dict(x=c['x0'], end=c['x1'], y=y, code=code, name=name,
                          full=abs(c['size']/gap-4) < .12))
    digits = [m for m in marks if m['full'] and m['name'] != 'Maestro' and 0xe080 <= m['code'] <= 0xe089]
    groups = []
    for level in (1, 3):
        row = []
        for m in sorted((m for m in digits if abs(m['y']-level)<.16), key=lambda m:m['x']):
            if row and (m['x']-row[-1]['end'] > gap*.35 or row[-1]['name'] != m['name']):
                groups.append((level, row))
                row = []
            row.append(m)
        if row:
            groups.append((level, row))
    for level, group in groups:
        if level != 1 or len(group)>2:
            continue
        center = (group[0]['x'] + group[-1]['end'])/2
        lower = [r for n,r in groups if n==3 and len(r)<=2 and r[0]['name']==group[0]['name']
                 and abs((r[0]['x']+r[-1]['end'])/2-center)<gap*.4]
        if len(lower)==1:
            value=lambda r: int(''.join(str(m['code']-0xe080) for m in r))
            a,b=value(group),value(lower[0])
            if a and b in (1,2,4,8,16,32,64):
                meters.append(dict(x=group[0]['x'], beats=a, beat_type=b, evidence='aligned music-font digits'))
    for m in marks:
        if m['full'] and abs(m['y']-2)<.15:
            code=m['code']
            common = code==0xe08a or (m['name']=='Maestro' and code==ord('c'))
            cut = code==0xe08b
            if common or cut:
                meters.append(dict(x=m['x'], beats=2 if cut else 4, beat_type=2 if cut else 4,
                                   evidence='centered common-time glyph', symbol='cut' if cut else 'common'))
    for e in page.lines:
        if not left <= e['x0'] <= right or e['bottom'] < top-5*gap or e['top'] > top+9*gap:
            continue
        if e['width'] < .06*gap and 1.7*gap < e['height'] < 8*gap:
            stems.append(dict(x=e['x0'], top=(e['top']-top)/gap, bottom=(e['bottom']-top)/gap))
        elif e['height']>.12*gap or (e.get('linewidth') or 0)>.22*gap:
            obstacles.append((e['x0'],e['x1']))
    for e in page.curves + page.rects:
        if e['x1'] < left or e['x0'] > right or e['bottom']<top-5*gap or e['top']>top+9*gap:
            continue
        if e['height']>15*gap or e['height']<.12*gap:
            continue
        obstacles.append((e['x0'],e['x1']))
        if e['object_type']!='curve' or not e['fill']:
            continue
        path=''.join(p[0] for p in e['path'])
        w,h=e['width']/gap,e['height']/gap
        # Paired with the surrounding printed events and the XML bar duration.
        if path=='mccccccclllh' and .98<w<1.13 and 1.72<h<1.9 and abs((e['top']-top)/gap-1.2)<.2:
            shapes.append(dict(kind='rest8',x=e['x0']))
        if path=='mcccch' and 1.28<w<1.46 and .97<h<1.12:
            shapes.append(dict(kind='head',x=e['x0']))
        if path=='mcccch' and .22<w<.55 and .22<h<.55:
            shapes.append(dict(kind='dot',x=e['x0']))
        if path=='mcccccccccccccclh' and 1.06<w<1.28 and 2.78<h<3.05:
            shapes.append(dict(kind='flag8down',x=e['x0']))
    return dict(glyphs=marks, stems=stems, shapes=shapes, obstacles=obstacles), meters


def _glyph_clef(glyph):
    sign = {0xe050: 'G', 0xe05c: 'C', 0xe062: 'F'}.get(glyph['code'])
    if glyph.get('name') == 'Maestro' and glyph['code'] == ord('&'):
        sign = 'G'
    line = 5 - round(glyph['y'])
    if sign and glyph['full'] and 1 <= line <= 5 and abs(glyph['y'] - (5-line)) < .16:
        return sign, line
    return None


def opening_clef(symbols, left, gap):
    clefs = [clef for glyph in symbols.get('glyphs', []) if left <= glyph['x'] < left + 4 * gap
             for clef in [_glyph_clef(glyph)] if clef]
    return clefs[0] if len(clefs) == 1 else None


def header_key(symbols, left, meter, gap, opening, right=None, clef=('G', 2)):
    """Read the key up to the meter, or a clearly separated first note after a clef."""
    if meter is None:
        if right is None:
            return None
        glyphs=sorted((m for m in symbols['glyphs'] if left<=m['x']<right),key=lambda m:m['x'])
        if not glyphs or _glyph_clef(glyphs[0]) != clef or glyphs[0]['x']-left>4*gap:
            return None
        stop=next((m for m in glyphs if m['full'] and m['code'] in (0xe0a2,0xe0a3,0xe0a4)),None)
        if stop is None:
            return None
        prefix=[m for m in glyphs if m['x']<stop['x']]
        # A single accidental adjacent to a note can belong to that note.
        if len(prefix)<2 or stop['x']-prefix[-1]['end']<1.5*gap or prefix[1]['x']-prefix[0]['end']>2*gap:
            return None
    else:
        prefix=sorted((m for m in symbols['glyphs'] if left<=m['x']<meter['x']-.18*gap),key=lambda m:m['x'])
    clefs=[m for m in prefix if _glyph_clef(m) == clef]
    if clefs:
        if len(clefs)!=1:
            return None
        prefix=[m for m in prefix if m['x']>clefs[0]['x']]
    if not prefix:
        return 0 if opening and clefs else None
    if (len(prefix)>7 or meter is not None and meter['x']-prefix[-1]['end']>2*gap or
            any(b['x']-a['end']>gap for a,b in zip(prefix,prefix[1:]))):
        return None
    for code,sign,positions in ((0xe262,1,[0,1.5,-.5,1,2.5,.5,2]),(0xe260,-1,[2,.5,2.5,1,3,1.5,3.5])):
        if not all(m['code'] == code and m['full'] for m in prefix):
            continue
        if clef == ('G', 2):
            if all(abs(m['y'] - y) < .16 for m, y in zip(prefix, positions)):
                return sign * len(prefix)
        else:
            order = 'FCGDAEB' if sign == 1 else 'BEADGCF'
            pitches = [staff_pitch(m['y'], 0, clef) for m in prefix]
            if all(-1 <= m['y'] <= 4.5 and pitch and pitch[0] == step
                   for m, pitch, step in zip(prefix, pitches, order)):
                return sign * len(prefix)
    return None


def set_key(measure, fifths):
    attrs=measure.find('attributes')
    if attrs is None:
        attrs=ET.Element('attributes')
        measure.insert(int(measure.find('print') is not None),attrs)
    if len(measure.findall('attributes'))!=1 or any(e.tag in ('note','backup','forward') for e in list(measure)[:list(measure).index(attrs)]):
        return False
    old=attrs.find('key')
    if old is not None:
        if old.attrib or [e.tag for e in old] != ['fifths']:
            return False
        old.find('fifths').text=str(fifths)
    else:
        key=ET.Element('key')
        ET.SubElement(key,'fifths').text=str(fifths)
        attrs.insert(int(attrs.find('divisions') is not None),key)
    return True


def staff_pitch(y, fifths, clef=('G', 2)):
    half_spaces=round(2*y)
    if abs(2*y-half_spaces)>.18:
        return None
    sign, line = clef
    anchor = {'G': 4*7+4, 'F': 3*7+3, 'C': 4*7}[sign]
    octave, step_index = divmod(anchor + 2*(5-line) - half_spaces, 7)
    step='CDEFGAB'[step_index]
    alter=int(step in 'FCGDAEB'[:max(0,fifths)])-int(step in 'BEADGCF'[:max(0,-fifths)])
    return step,alter,octave


def explicit_accidentals(m,symbols,left,right,origin,scale,gap,clef=('G', 2)):
    """Read only printed alterations at a uniquely identified head and octave."""
    heads=[]
    signs=[]
    for g in symbols['glyphs']:
        if not g['full'] or not left<=g['x']<right:
            continue
        c=g['code']
        maestro=g['name']=='Maestro'
        if c in ((ord('œ'),ord('˙'),ord('w')) if maestro else (0xe0a2,0xe0a3,0xe0a4)):
            heads.append(g)
        else:
            values={ord('#'):1,ord('b'):-1,ord('n'):0} if maestro else {0xe260:-1,0xe261:0,0xe262:1}
            if c in values:
                signs.append((g,values[c]))
    changes, unresolved=[],[]
    notes=[]
    for n in m.findall('note'):
        if n.find('pitch') is None:
            continue
        try:
            x=origin+float(n.get('default-x'))*scale
        except (ValueError,TypeError):
            return [],[]
        notes.append((n,x))
    for g,alter in signs:
        candidates=[h for h in heads if .02*gap < h['x']-g['x'] < 3.5*gap and
                    -.12*gap <= h['x']-g['end'] <= gap*.48 and abs(h['y']-g['y'])<.13]
        if len(candidates)!=1:
            continue
        h=candidates[0]
        # A key-signature accidental may happen to occupy the first note's staff line.
        # Require a tight gap to the head and exclude signatures, repeated signs and meters.
        if any(g['x']<s['x']<h['x'] for s in symbols['glyphs'] if s!=g):
            continue
        source=staff_pitch(h['y'],0,clef)
        if source is None:
            continue
        step,_,octave=source
        cluster=[n for n,x in notes if abs(x-h['x'])<.52*gap]
        xml=[n for n in cluster if n.findtext('pitch/step')==step and n.findtext('pitch/octave')==str(octave)]
        if len(xml)!=1:
            unresolved.append({'source_x':h['x'],'step':step,'octave':octave,'alter':alter})
            continue
        n=xml[0]
        later=sorted(((ox,other) for other,ox in notes if ox>h['x']+.5*gap and
                      other.findtext('pitch/step')==step and other.findtext('pitch/octave')==str(octave)),
                     key=lambda pair:pair[0])
        lane=[(h['x'],n)]+later
        if all(note.findtext('pitch/alter','0')==str(alter) for _,note in lane):
            continue
        name={1:'sharp',-1:'flat',0:'natural'}[alter]
        # The printed alteration lasts until the barline in this octave.
        # Require every later head on this line to match, and exclude unknown
        # glyphs or another accidental at this height. Never cross a barline.
        source_lane=sorted((v for v in heads if v['x']>=h['x'] and abs(v['y']-h['y'])<.13),key=lambda v:v['x'])
        conflict=any(v not in heads and v['x']>=h['x'] and abs(v['y']-h['y'])<.18
                     and v['code'] not in (ord('.'),0xe1e7) for v in symbols['glyphs'] if v['x']<right)
        valid=(len(lane)==len(source_lane) and not conflict and
               all(abs(ox-v['x'])<gap*.52 for (ox,_),v in zip(lane,source_lane)) and
               len({note.findtext('voice','1') for _,note in lane})==1)
        tied=False
        for _,note in lane:
            a=note.find('accidental')
            if (note.get('print-object')=='no' or note.find('grace') is not None or note.find('cue') is not None or
                    a is not None and (a.attrib or a.text not in ('sharp','flat','natural') or note is not n and a.text!=name)):
                valid=False
            ties=note.findall('tie')+note.findall('notations/tied')
            types={t.get('type') for t in ties}
            if not types.issubset({'start','stop'}) or any(t.get('number','1')!='1' for t in ties) or ('stop' in types)!=tied:
                valid=False
            tied='start' in types
        if not valid or tied:
            unresolved.append({'source_x':h['x'],'step':step,'octave':octave,'alter':alter})
            continue
        updates=[]
        for ox,note in lane:
            old=note.findtext('pitch/alter','0')
            if old==str(alter):
                continue
            pitch=note.find('pitch')
            acc=pitch.find('alter')
            if acc is None:
                acc=ET.Element('alter')
                pitch.insert(1,acc)
            acc.text=str(alter)
            updates.append(dict(x=ox,old=old,new=alter))
        a=n.find('accidental')
        if a is None:
            a=ET.Element('accidental')
            index=next((i for i,c in enumerate(n) if c.tag in ('time-modification','stem','notehead','notehead-text',
                       'staff','beam','notations','lyric','play','listen')),len(n))
            n.insert(index,a)
        a.text=name
        changes.append(dict(action='restore_printed_accidental',step=step,octave=octave,new=alter,notes=updates,
                            source_x=h['x'],evidence='printed accidental and position-matched heads at the same octave until the barline'))
    return changes,unresolved


def recover_voices(m, symbols, left, right, scale, gap, meter, fifths, divisions, clef=('G', 2)):
    """Recover a plain two-voice bar only when stems, rests, onsets and totals agree."""
    if not divisions or not meter or fifths is None or m.get('implicit')=='yes':
        return None
    if any(e.tag not in ('print','attributes','note','backup','forward') for e in m):
        return None
    notes=m.findall('note')
    if {n.findtext('voice','1') for n in notes}!={'1','2'} or any(
            n.get('print-object')=='no' or any(e.tag not in ('pitch','rest','duration','voice','type','stem','dot','staff') for e in n)
            for n in notes):
        return None
    if any(x<right-gap*.15 and end>left+gap*.15 for x,end in symbols['obstacles']):
        return None
    gs=sorted((g for g in symbols['glyphs'] if left<=g['x']<right),key=lambda g:g['x'])
    events=[]
    stems=[s for s in symbols['stems'] if left+.3*gap<s['x']<right-.3*gap]
    used=set()
    for g in gs:
        c=g['code']
        if not g['full'] or g['name']=='Maestro':
            return None
        if not events and (0xe080<=c<=0xe08b or c in (0xe050,0xe05c,0xe062,0xe260,0xe262) and
                           any(v['x']>g['x'] and left<=v['x']<right and 0xe080<=v['code']<=0xe08b for v in gs)):
            continue
        if c==0xe4e5:
            # A rest must occupy the same beat-column as the other voice.
            voice=2 if g['y']>=4.5 else 1 if g['y']<=-.5 else None
            if not voice:
                return None
            events.append((voice,g['x'],None,1))
            continue
        if c not in (0xe0a3,0xe0a4):
            return None
        matches=[]
        for i,s in enumerate(stems):
            if abs(s['x']-g['end'])<gap*.22 and abs(s['bottom']-g['y'])<.35 and s['top']<g['y']-1.8:
                matches.append((i,1))
            if abs(s['x']-g['x'])<gap*.22 and abs(s['top']-g['y'])<.35 and s['bottom']>g['y']+1.8:
                matches.append((i,2))
        pitch=staff_pitch(g['y'],fifths,clef)
        if not pitch or len(matches)!=1 or matches[0][0] in used:
            return None
        used.add(matches[0][0])
        events.append((matches[0][1],g['x'],pitch,2 if c==0xe0a3 else 1))
    if len(used)!=len(stems):
        return None
    voices=[[e for e in events if e[0]==v] for v in (1,2)]
    columns={}
    children=[]
    for voice,lane in enumerate(voices,1):
        if not lane or not any(e[2] for e in lane):
            return None
        if voice==2:
            backup=ET.Element('backup')
            ET.SubElement(backup,'duration').text=str(pos*divisions)
            children.append(backup)
        pos=0
        for _,x,pitch,beats in lane:
            columns.setdefault(pos,[]).append(x)
            note=ET.Element('note',{'default-x':f'{(x-left)/scale:.2f}'})
            if pitch:
                step,alter,octave=pitch
                p=ET.SubElement(note,'pitch')
                ET.SubElement(p,'step').text=step
                if alter:
                    ET.SubElement(p,'alter').text=str(alter)
                ET.SubElement(p,'octave').text=str(octave)
            else:
                ET.SubElement(note,'rest')
            ET.SubElement(note,'duration').text=str(beats*divisions)
            ET.SubElement(note,'voice').text=str(voice)
            ET.SubElement(note,'type').text='quarter' if beats==1 else 'half'
            if pitch:
                ET.SubElement(note,'stem').text='up' if voice==1 else 'down'
            children.append(note)
            pos+=beats
        if pos*meter[1]!=4*meter[0]:
            return None
    previous=None
    for onset in sorted(columns):
        xs=columns[onset]
        if max(xs)-min(xs)>gap*.45 or previous is not None and min(xs)-previous<gap:
            return None
        previous=max(xs)
    # Preserve a valid existing bar including its engraving overrides.
    def signature(e):
        return (e.tag,e.findtext('duration'),e.findtext('voice'),e.findtext('type'),e.findtext('pitch/step'),
                e.findtext('pitch/alter','0'),e.findtext('pitch/octave'),len(e.findall('dot')))
    old=[c for c in m if c.tag in ('note','forward','backup')]
    if list(map(signature,old))==list(map(signature,children)):
        return None
    if list(m)[-len(old):]!=old:
        return None
    m[:]=list(m)[:-len(old)]+children
    return dict(action='recover_two_voices',old_notes=len(notes),new_notes=len(events),
                evidence='SMuFL heads/rests, unique stems, independent key and meter, synchronized columns and complete voice durations')


def recover_rest(m, symbols, left, right, origin, scale, gap, expected, div):
    """An omitted printed eighth rest in a complete, otherwise aligned single voice."""
    if not expected or not div or div%2 or m.get('implicit')=='yes' or m.find('forward') is not None or m.find('backup') is not None:
        return None
    notes=m.findall('note')
    if not notes or len({n.findtext('voice','1') for n in notes})!=1 or any(
            any(n.find(k) is not None for k in ('grace','cue','chord','time-modification')) or
            n.get('print-object')=='no' or not (n.findtext('duration') or '').isdigit() for n in notes):
        return None
    shapes=[s for s in symbols['shapes'] if left<=s['x']<right]
    marks=[s for s in shapes if s['kind'] in ('rest8','head')]
    if len(marks)!=len(notes)+1:
        return None
    marks.sort(key=lambda s:s['x'])
    try:
        anchors=[origin+float(n.get('default-x'))*scale for n in notes]
    except (TypeError,ValueError):
        return None
    if anchors!=sorted(anchors):
        return None
    missing=[]
    index=0
    for mark in marks:
        if index<len(notes) and abs(anchors[index]-mark['x'])<gap*.45:
            if (notes[index].find('rest') is not None)!=(mark['kind']=='rest8'):
                return None
            index+=1
        else:
            if mark['kind']!='rest8':
                return None
            missing.append((index,mark['x']))
    if len(missing)!=1 or index!=len(notes):
        return None
    i,x=missing[0]
    if i==0 or i==len(notes) or min(x-anchors[i-1],anchors[i]-x)<gap:
        return None
    previous,following=notes[i-1:i+1]
    total=sum(int(n.findtext('duration')) for n in notes)+div//2
    undot=False
    if total!=expected:
        undot=(previous.findtext('type')=='eighth' and len(previous.findall('dot'))==1 and
               int(previous.findtext('duration'))*4==div*3 and (total-expected)*4==div and
               any(s['kind']=='flag8down' and abs(s['x']-anchors[i-1])<gap*.25 for s in shapes) and
               not any(s['kind']=='dot' and anchors[i-1]<s['x']<x for s in shapes))
        if not undot:
            return None
    tie_start=previous.findall('tie[@type="start"]')+previous.findall('notations/tied[@type="start"]')
    tie_stop=following.findall('tie[@type="stop"]')+following.findall('notations/tied[@type="stop"]')
    if bool(tie_start)!=bool(tie_stop):
        return None
    if tie_start and (any(previous.findtext('pitch/'+k)!=following.findtext('pitch/'+k) for k in ('step','alter','octave')) or
                      any(e.get('number','1')!='1' for e in tie_start+tie_stop)):
        return None
    for n,ties in ((previous,tie_start),(following,tie_stop)):
        for t in ties:
            (n if t.tag=='tie' else n.find('notations')).remove(t)
    if undot:
        previous.remove(previous.find('dot'))
        previous.find('duration').text=str(div//2)
    rest=ET.Element('note',{'default-x':f'{(x-origin)/scale:.2f}'})
    ET.SubElement(rest,'rest')
    ET.SubElement(rest,'duration').text=str(div//2)
    ET.SubElement(rest,'voice').text=previous.findtext('voice','1')
    ET.SubElement(rest,'type').text='eighth'
    # Directions between the notes retain their attachment to the following note.
    m.insert(list(m).index(previous)+1,rest)
    return dict(action='restore_printed_eighth_rest',source_x=x,removed_false_dot=undot,
                removed_interrupted_tie=bool(tie_start),evidence='printed eighth rest, one-to-one neighboring events and complete bar duration')
