"""Evidence-only vector PDF preparation. Never invent notes or change the source."""
from __future__ import annotations
import io
from itertools import groupby
import re
from pathlib import Path
from .symbols import staff_symbols


def normalized_edges(page):
    """Filled thin rectangles have two outlines, but represent one printed line."""
    edges = [e for e in page.edges if e.get('object_type') != 'rect_edge']
    for rect in page.rects:
        w, h = rect['width'], rect['height']
        if h <= 1.2 and w >= 10*h:
            y = (rect['top'] + rect['bottom']) / 2
            edges.append({**rect, 'orientation':'h', 'top':y, 'bottom':y, 'height':0})
        elif w <= 1.2 and h >= 10*w:
            x = (rect['x0'] + rect['x1']) / 2
            edges.append({**rect, 'orientation':'v', 'x0':x, 'x1':x, 'width':0, 'linewidth':w})
    return edges


def merge_staff_segments(edges, page_width):
    """Join collinear staff segments touching at measure boundaries.

    MuseScore can draw a staff as one piece per measure, rather than a single
    full-width line. Keep original vertical edges for barline and repair
    evidence; only use the merged horizontal edges for locating staff groups.
    """
    rows = []
    for edge in sorted((e for e in edges if e.get('orientation') == 'h' and
                        e['width'] > 4), key=lambda e: (e['top'], e['x0'])):
        if rows and abs(edge['top'] - rows[-1][0]['top']) <= .18:
            rows[-1].append(edge)
        else:
            rows.append([edge])
    merged = []
    for row in rows:
        spans = []
        for edge in sorted(row, key=lambda e: e['x0']):
            if spans and edge['x0'] <= spans[-1][1] + 1.5:
                spans[-1][1] = max(spans[-1][1], edge['x1'])
            else:
                spans.append([edge['x0'], edge['x1']])
        for left, right in spans:
            if right - left > page_width * .3:
                y = row[0]['top']
                merged.append({'orientation': 'h', 'top': y, 'bottom': y,
                               'width': right-left, 'x0': left, 'x1': right, 'height': 0})
    return merged


def mark_connected_staves(staves, edges):
    """Find system boundaries from vertical rules spanning adjacent staves."""
    verticals = [edge for edge in edges if edge.get('orientation') == 'v']
    system = 0
    previous = None
    for staff in staves:
        linked = []
        if previous:
            gap = min(previous['gap'], staff['gap'])
            for edge in verticals:
                x = edge['x0']
                if (max(previous['left'], staff['left']) - gap * .2 <= x <= min(previous['right'], staff['right']) + gap * .2
                        and edge['top'] <= previous['bottom'] + .5 and edge['bottom'] >= staff['top'] - .5):
                    linked.append(x)
        if not linked or not (any(abs(x - staff['left']) < staff['gap'] for x in linked)
                              or max(linked) - min(linked) > 2 * staff['gap']):
            system += 1
        staff['system'] = system
        previous = staff
    # A bar drawn through several staves can be one long stroke. Count it on
    # each staff it crosses, but leave isolated note stems out of this pass.
    for upper, lower in zip(staves, staves[1:]):
        if upper['system'] != lower['system']:
            continue
        for edge in verticals:
            if edge['top'] > upper['bottom'] + .5 or edge['bottom'] < lower['top'] - .5:
                continue
            for staff in (upper, lower):
                x = edge['x0']
                if (edge['top'] <= staff['top'] + .5 and edge['bottom'] >= staff['bottom'] - .5
                        and staff['left'] - .5 <= x <= staff['right'] + .5
                        and not any(abs(x - old) < .3 for old in staff['barlines'])):
                    staff['barlines'].append(x)
                    staff['barlines'].sort()


def connected_systems(page):
    staves = page.get('staves', [])
    if any('system' not in staff for staff in staves):
        return []
    return [list(group) for _, group in groupby(staves, key=lambda staff: staff['system'])]


def printed_measure_start(words, staff):
    gap = staff['gap']
    candidates = [word['text'] for word in words
                  if word['text'].isascii() and word['text'].isdigit() and len(word['text']) <= 4
                  and abs(word['x0'] - staff['left']) < 1.5 * gap
                  and staff['top'] - 5 * gap < word['top'] < staff['top'] - .6 * gap]
    return int(candidates[0]) if len(candidates) == 1 else None


def source_marks(chars, rects, staff, lines=()):
    """Read embedded glyphs only when their staff and graphic evidence are clear."""
    gap, top, bottom = staff['gap'], staff['top'], staff['bottom']
    near = [c for c in chars if staff['left'] <= c['x0'] <= staff['right']]
    dynamic_chars = sorted((c for c in near if re.search(r'OpusText|Maestro|Bravura|Emmentaler', c.get('fontname',''),re.I)
        and len(c['text']) == 1 and c['text'] in 'pmfsrz' and bottom < c['top'] < bottom+gap*7), key=lambda c:(c['top'],c['x0']))
    groups=[]
    for c in dynamic_chars:
        if groups and abs(c['top']-groups[-1][-1]['top']) < gap*.2 and -.2 <= c['x0']-groups[-1][-1]['x1'] < gap*.8:
            groups[-1].append(c)
        else:groups.append([c])
    valid={'p','pp','ppp','pppp','f','ff','fff','ffff','mp','mf','fp','sf','sfz','sffz','rfz','fz','sfp','sfpp'}
    dynamics=[{'text':''.join(c['text'] for c in g),'x':g[0]['x0'],'top':g[0]['top'],'evidence':'embedded music-font text'} for g in groups if ''.join(c['text'] for c in g) in valid]
    rests=[]
    # A multi-rest needs a thick horizontal bar, both end caps and a number above it.
    pieces=list(rects)
    for line in lines:
        thickness=line.get('linewidth') or 0
        if line['height']<.1 and line['width']>gap*3 and gap*.34<thickness<gap:
            pieces.append({**line,'height':thickness,'top':line['top']-thickness/2,'bottom':line['bottom']+thickness/2})
        elif line['width']<.1 and 0<thickness<gap*.3 and gap*1.7<line['height']<gap*2.3:
            pieces.append(line)
    for bar in pieces:
        if not (staff['left']<=bar['x0']<bar['x1']<=staff['right'] and bar['width']>gap*3 and gap*.34<bar['height']<gap and abs((bar['top']+bar['bottom'])/2-(top+gap*2))<gap*.25):continue
        caps=[e for e in pieces if e['width']<gap*.3 and gap*1.7<e['height']<gap*2.3 and abs((e['top']+e['bottom'])/2-(top+gap*2))<gap*.25]
        if not all(any(abs((e['x0']+e['x1'])/2-x)<gap*.3 for e in caps) for x in (bar['x0'],bar['x1'])):continue
        digits=[]
        for c in near:
            value=c['text']
            if not value or not bar['x0']<c['x0']<bar['x1']:
                continue
            digit_y=c['top']
            if len(value)==1 and 0xe080<=ord(value)<=0xe089:
                matrix=c.get('matrix')
                if not matrix or matrix[1] or matrix[2] or 'y1' not in c:
                    continue
                digit_y=c['top']+c['y1']-matrix[5]
                value=str(ord(value)-0xe080)
            if top-gap*5<digit_y<top-gap*.45 and value.isascii() and value.isdigit() and re.search(r'Opus|Maestro|Leland|Bravura|Emmentaler',c.get('fontname',''),re.I):
                digits.append({**c,'value':value})
        digits.sort(key=lambda c:c['x0'])
        if not digits or len(digits)>3 or any(not (-.15*gap<=b['x0']-a['x1']<=gap) or abs(b['top']-a['top'])>.25*gap or b['fontname']!=a['fontname'] for a,b in zip(digits,digits[1:])):continue
        value=''.join(c['value'] for c in digits)
        if value.isascii() and value.isdigit() and 2<=int(value)<=999:
            center=(digits[0]['x0']+digits[-1]['x1'])/2
            if abs(center-(bar['x0']+bar['x1'])/2)<gap*1.5 and not any(abs(m['x']-bar['x0'])<.15*gap and abs(m['right']-bar['x1'])<.15*gap for m in rests):
                rests.append({'count':int(value),'x':bar['x0'],'right':bar['x1'],'evidence':'music-font count plus H-shaped rest'})
    return {'dynamics':dynamics,'multiple_rests':rests}


def staff_groups(edges, page_width):
    lines = sorted((e for e in edges if e.get('orientation') == 'h' and e['width'] > page_width * .3), key=lambda e: (e['top'], e['x0']))
    unique = []
    for line in lines:
        if not unique or abs(line['top'] - unique[-1]['top']) > .3:
            unique.append(line)
    groups = []
    for i in range(len(unique) - 4):
        row = unique[i:i + 5]
        gaps = [b['top'] - a['top'] for a, b in zip(row, row[1:])]
        gap = sum(gaps) / 4
        if 2 <= gap <= 15 and max(abs(g - gap) for g in gaps) < gap * .08 and max(e['x0'] for e in row) - min(e['x0'] for e in row) < 1 and max(e['x1'] for e in row) - min(e['x1'] for e in row) < 1:
            if groups and row[0]['top'] <= groups[-1]['bottom']:
                continue
            groups.append({'top':row[0]['top'], 'bottom':row[-1]['top'], 'left':row[0]['x0'], 'right':row[0]['x1'], 'gap':gap})
    return groups


def staff_evidence(edges, chars, staff):
    top, bottom, gap = staff['top'], staff['bottom'], staff['gap']
    columns = []
    for e in sorted((e for e in edges if e.get('orientation') == 'v' and staff['left']-1 <= e['x0'] <= staff['right']+1 and e['top'] >= top-.4 and e['bottom'] <= bottom+.4), key=lambda e:e['x0']):
        if not columns or abs(columns[-1][0]['x0']-e['x0']) > .3:
            columns.append([])
        columns[-1].append(e)
    repairs, bars = [], []
    for col in columns:
        pieces = sorted({(round(e['top'],3),round(e['bottom'],3)) for e in col})
        x = col[0]['x0']
        if len(pieces)==1 and abs(pieces[0][0]-top)<.5 and abs(pieces[0][1]-bottom)<.5:
            bars.append(x)
        elif len(pieces)>=3 and abs(pieces[0][0]-top)<.5 and pieces[-1][1]>=bottom-gap*.35 and all(gap*.4 <= b-a <= gap*.95 for a,b in pieces) and all(gap*.3 <= c-b <= gap for (_,b),(c,_) in zip(pieces,pieces[1:])):
            repairs.append({'x':x,'top':top,'bottom':bottom,'width':max(.5,min(1.2,col[0].get('linewidth',.7))), 'evidence_segments':pieces})
            bars.append(x)
    meters=[]
    digits=[c for c in chars if c['text'] in '123456789' and len(c['text'])==1 and re.search(r'Maestro|Opus|Bravura|Emmentaler|Petaluma',c.get('fontname',''),re.I) and staff['left']<=c['x0']<=staff['right']]
    for a in digits:
        # Opus digit boxes align at staff top; Maestro boxes start one gap lower.
        offset=0 if re.search(r'Opus',a['fontname'],re.I) else 1
        if abs(a['top']-(top+gap*offset))>gap*.25: continue
        matches=[b for b in digits if b['text'] in '1248' and abs(b['top']-(top+(offset+2)*gap))<gap*.25 and abs((a['x0']+a['x1'])/2-(b['x0']+b['x1'])/2)<gap*.5 and a['fontname']==b['fontname'] and abs(a['size']-b['size'])<.1]
        if len(matches)==1:
            meters.append({'x':a['x0'],'beats':int(a['text']),'beat_type':int(matches[0]['text']), 'evidence':'aligned music-font digits'})
    return {'repairs':repairs,'barlines':sorted(bars),'meters':meters}


def colored_vector_marks(page, staves):
    """Only consider clearly coloured drawing paths well outside printed staves."""
    def colored(value):
        return (isinstance(value, (list, tuple)) and len(value) == 3
                and max(value) - min(value) >= .18 and min(value) < .8)
    if not staves or any(colored(c.get('non_stroking_color')) for c in page.chars):
        return False
    left = min(s['left'] for s in staves)
    right = max(s['right'] + 5*s['gap'] for s in staves)
    for path in page.curves + page.lines:
        if not colored(path.get('stroking_color')):
            continue
        if path['top'] <= staves[0]['top'] or path['bottom'] >= staves[-1]['bottom']:
            continue
        if path['x0'] > right:
            return True
        if path['x0'] < left or path['x1'] > right:
            continue
        if any(upper['bottom'] + 6*upper['gap'] < path['top']
               and path['bottom'] < lower['top'] - 6*lower['gap']
               for upper, lower in zip(staves, staves[1:])):
            return True
    return False


def prepare_pdf(source:Path, destination:Path):
    import pdfplumber
    from pypdf import PdfReader, PdfWriter
    from reportlab.pdfgen import canvas
    pages=[]
    with pdfplumber.open(source) as doc:
        for number,page in enumerate(doc.pages,1):
            # Raster/rotated pages do not provide trustworthy vector evidence.
            if page.rotation or page.images or tuple(page.mediabox[:2]) != (0, 0) or (page.cropbox and tuple(page.cropbox) != tuple(page.mediabox)):
                record={'page':number,'status':'skipped_image_or_rotation','staves':[]}
                if page.rotation==0 and len(page.images)==1 and not page.chars and not page.curves and not page.lines:
                    image=page.images[0]
                    w,h=image.get('srcsize',(0,0))
                    if (0<w*h<=32_000_000 and image['width']>=page.width*.94 and image['height']>=page.height*.94
                            and image.get('bits',0)==8):
                        record['scan_image_candidate']=True
                pages.append(record);continue
            edges=normalized_edges(page)
            staves=staff_groups(merge_staff_segments(edges,page.width),page.width)
            labels = page.extract_words() if staves else []
            for staff in staves:
                evidence=staff_evidence(edges,page.chars,staff)
                symbols, meters=staff_symbols(page,staff)
                evidence['meters'].extend(meters)
                staff.update(evidence, symbols=symbols, printed_start=printed_measure_start(labels, staff),
                             **source_marks(page.chars,page.rects,staff,page.lines))
            mark_connected_staves(staves, edges)
            record = {'page':number,'status':'vector' if staves else 'no_staff_geometry',
                      'width':page.width,'height':page.height,'staves':staves}
            if colored_vector_marks(page, staves):
                record['colored_note_candidate'] = True
            pages.append(record)
    # Some PDFs label raw CFF bytes as TrueType FontFile2. PDFBox may render
    # the embedded music glyphs incorrectly. Record only the type mismatch.
    reader=PdfReader(source)
    # PDF review annotations are separate from the printed page content.
    # Preserve links, form fields and embedded page graphics.
    markup_types = {'/Ink', '/Text', '/Highlight', '/Underline', '/StrikeOut',
                    '/Squiggly', '/Caret', '/Popup', '/Line', '/Square',
                    '/Circle', '/Polygon', '/PolyLine'}
    removed_annotations = 0
    font_mismatches=[]
    for number,page in enumerate(reader.pages,1):
        markup = []
        for ref in (page['/Annots'] if '/Annots' in page else []):
            annotation = ref.get_object()
            subtype = str(annotation.get('/Subtype', ''))
            if subtype in markup_types:
                markup.append({'type': subtype, 'rect': [float(v) for v in annotation.get('/Rect', [])]})
        if markup:
            pages[number-1]['excluded_annotations'] = markup
            removed_annotations += len(markup)
        if pages[number-1].get('scan_image_candidate'):
            try:
                image=page.images[0].image
                if image is not None and image.mode in ('L','RGB'):
                    bounds=faint_scan_bounds(image)
                    if bounds:
                        pages[number-1]['scan_ink_range']=bounds
                    if image.mode == 'RGB':
                        preview, regions = clean_colored_notes(image)
                        preview.close()
                        if regions:
                            pages[number-1]['colored_note_candidate'] = True
            except (ValueError,KeyError,IndexError,OSError,NotImplementedError):
                pass
        resources=page.get('/Resources',{}).get_object()
        for ref in resources.get('/Font',{}).get_object().values() if '/Font' in resources else []:
            font=ref.get_object()
            for descendant in font.get('/DescendantFonts',[]):
                desc=descendant.get_object().get('/FontDescriptor')
                if desc and '/FontFile2' in desc.get_object():
                    data=desc.get_object()['/FontFile2'].get_data()
                    if data[:4] not in (b'\x00\x01\x00\x00',b'true',b'ttcf',b'OTTO'):
                        font_mismatches.append({'page':number,'font':str(font.get('/BaseFont','unknown')),
                            'reason':'FontFile2 does not contain a recognized sfnt header'})
    repairs=sum(len(s['repairs']) for p in pages for s in p['staves'])
    if repairs or removed_annotations:
        writer=PdfWriter(clone_from=reader)
        if removed_annotations:
            writer.remove_annotations(list(markup_types))
        for page,data in zip(writer.pages,pages):
            marks=[r for s in data['staves'] for r in s['repairs']]
            if marks:
                stream=io.BytesIO();c=canvas.Canvas(stream,pagesize=(data['width'],data['height']))
                for mark in marks:
                    c.setLineWidth(mark['width']);c.line(mark['x'],data['height']-mark['top'],mark['x'],data['height']-mark['bottom'])
                c.save();stream.seek(0);page.merge_page(PdfReader(stream).pages[0])
        with destination.open('xb') as out:writer.write(out)
    return {'status':'prepared' if repairs or removed_annotations else 'unchanged',
            'dashed_barlines_reinforced':repairs, 'excluded_annotations':removed_annotations,
            'pages':pages,'font_mismatches':font_mismatches,
            'note':'Review annotations are excluded from the recognition copy. Printed content is preserved except evidenced barline repairs.'}


def chromatic_ink(image):
    """Strongly coloured ink, excluding nearly neutral printed ink."""
    from PIL import ImageChops
    r, g, b = image.convert('RGB').split()
    high = ImageChops.lighter(ImageChops.lighter(r, g), b)
    low = ImageChops.darker(ImageChops.darker(r, g), b)
    saturation = ImageChops.subtract(high, low).point(lambda v: 255 if v >= 45 else 0)
    dark_enough = low.point(lambda v: 255 if v < 205 else 0)
    return ImageChops.multiply(saturation, dark_enough)


def clean_colored_notes(image):
    """Remove isolated coloured ink only in well-separated non-musical regions.

    Require five evenly spaced neutral staff lines. Protect the entire height
    of each staff plus six spaces on either side, the header/footer, and the
    left margin (instrument names). A region touching its protected boundary
    is kept intact. Neutral ink is never erased.
    """
    from PIL import Image, ImageChops
    gray = image.convert('L')
    if image.mode != 'RGB':
        return gray, []
    sample = image.copy()
    sample.thumbnail((1400, 2000), Image.Resampling.BOX)
    w, h = sample.size
    color = chromatic_ink(sample)
    if not color.getbbox():
        return gray, []
    neutral = ImageChops.multiply(sample.convert('L').point(lambda v: 255 if v < 150 else 0),
                                 ImageChops.invert(color))
    projection = neutral.resize((1, h), Image.Resampling.BOX)
    rows = [y for y in range(h) if projection.getpixel((0, y)) >= 90]
    bands = []
    for y in rows:
        if bands and y == bands[-1][-1] + 1:
            bands[-1].append(y)
        else:
            bands.append([y])
    centers = [(band[0] + band[-1]) // 2 for band in bands]
    staves = []
    for i in range(len(centers) - 4):
        five = centers[i:i+5]
        gap = (five[-1] - five[0]) / 4
        if not (4 <= gap <= 40 and all(abs(b-a-gap) <= max(1, gap*.12) for a,b in zip(five,five[1:]))):
            continue
        if staves and five[0] <= staves[-1][1]:
            continue
        spans = [neutral.crop((0, y, w, y+1)).getbbox() for y in five]
        if not all(spans):
            continue
        if min(s[2] for s in spans) - max(s[0] for s in spans) < w*.35:
            continue
        staves.append((five[0], five[-1], gap, max(s[2] for s in spans), min(s[0] for s in spans)))
    if not staves:
        return gray, []
    # Inter-system blank regions, plus a distant right-hand margin. Header,
    # footer and the left margin can contain legitimate printed metadata.
    safe = []
    left = min(staff[4] for staff in staves)
    right = min(w, int(max(staff[3] + 5*staff[2] for staff in staves) + 1))
    for upper, lower in zip(staves, staves[1:]):
        y0 = int(upper[1] + 6*upper[2] + 1)
        y1 = int(lower[0] - 6*lower[2])
        if y1 > y0:
            safe.append((left, y0, right, y1))
    if right < w:
        safe.append((right, staves[0][0], w, staves[-1][1]))
    regions = []
    full_color = chromatic_ink(image)
    for box in safe:
        local = color.crop(box)
        ink = local.getbbox()
        if not ink or sum(local.histogram()[255:]) < 12:
            continue
        # Retain a mark if it may cross into adjacent musical content.
        if (ink[0] < 2 and box[0] > 0 or ink[1] < 2 or
                ink[2] > local.width-2 and box[2] < w or ink[3] > local.height-2):
            continue
        area = tuple(round(v * (image.width/w if i%2 == 0 else image.height/h)) for i,v in enumerate(box))
        mask = full_color.crop(area)
        count = mask.histogram()[255]
        if count:
            gray.paste(255, area, mask)
            regions.append({'box_fraction': [round(v / (image.width if i%2 == 0 else image.height), 5)
                                              for i,v in enumerate(area)], 'pixels': count})
    return gray, regions


def faint_scan_bounds(image):
    """Detect a light background with faint but distinct ink; ignore blank pages."""
    from PIL import Image
    sample=image.copy()
    sample.thumbnail((1200,1600),Image.Resampling.NEAREST)
    hist=sample.convert('L').histogram()
    count=sum(hist)
    def quantile(fraction):
        running=0
        for level,n in enumerate(hist):
            running+=n
            if running>=count*fraction:
                return level
    low, high=quantile(.003),quantile(.90)
    if (100<=low and 180<=high and 20<=high-low<=110 and
            .004*count<=sum(hist[:(low+high)//2+1])<=.22*count and
            sum(hist[high-8:])>=count*.72):
        return [low,high]
    return None


def meter_review(preparation, xml_paths):
    """Flag source signatures absent in all exports; never infer position or change XML."""
    import xml.etree.ElementTree as ET
    signatures = set()
    exported_dynamics=set()
    exported_rests=[]
    for path in xml_paths:
        root=ET.parse(path).getroot()
        for e in root.iter():
            tag=e.tag.rsplit("}",1)[-1]
            if tag=="dynamics":exported_dynamics.update(x.tag.rsplit("}",1)[-1] for x in e)
            if tag=="multiple-rest" and (e.text or "").isdigit():exported_rests.append(int(e.text))
        for time in root.iter():
            if time.tag.rsplit("}", 1)[-1] == "time":
                values = {e.tag.rsplit("}", 1)[-1]: e.text for e in time}
                signatures.add((values.get("beats"), values.get("beat-type")))
    meters = []
    dynamics=[]
    rests=[]
    for page in preparation.get("pages", []):
        for number, staff in enumerate(page["staves"], 1):
            for dynamic in staff.get("dynamics",[]):
                dynamics.append({**dynamic,"page":page["page"],"staff":number,
                    "missing_in_exports":dynamic["text"] not in exported_dynamics})
            for rest in staff.get("multiple_rests",[]):
                rests.append({**rest,"page":page["page"],"staff":number})
            for meter in staff["meters"]:
                present = (str(meter["beats"]), str(meter["beat_type"])) in signatures
                meters.append({**meter, "page": page["page"], "staff": number,
                    "status": "导出含同值拍号，仍需核对位置" if present else "导出未见此拍号，优先人工复核",
                    "missing_in_exports": not present})
    return {"meters": meters, "dynamics":dynamics, "multiple_rests":rests,
        "rest_count_inventory_matches": sorted(r['count'] for r in rests)==sorted(exported_rests),
        "exported_multiple_rest_counts":exported_rests,
        "comparison_scope":"whole-export inventory only; positions and individual occurrences require review",
        "automatic_musicxml_changes": 0}


def restore_initial_meter(data, preparation):
    """Restore only an absent opening meter with unambiguous first-staff evidence."""
    import xml.etree.ElementTree as ET
    root=ET.fromstring(data)
    audit = restore_opening_time(root, preparation)
    return (ET.tostring(root,encoding='utf-8',xml_declaration=True),audit) if audit else (data,[])


def restore_opening_time(root, preparation):
    import xml.etree.ElementTree as ET
    # Namespaced/multiple-part scores require explicit per-staff mapping.
    parts=root.findall('part')
    if len(parts)!=1:return []
    measure=parts[0].find('measure')
    if measure is None:return []
    attrs=measure.find('attributes')
    if attrs is not None and (attrs.find('time') is not None or attrs.findtext('staves','1').strip()!='1'):return []
    pages=preparation.get('pages',[])
    if not pages or pages[0].get('page')!=1 or not pages[0].get('staves'):return []
    staff=pages[0]['staves'][0]
    meters=[m for m in staff.get('meters',[]) if m['x']<staff['left']+staff['gap']*14]
    if len(meters)!=1:return []
    meter=meters[0]
    if attrs is None:
        attrs=ET.Element('attributes');measure.insert(0,attrs)
    time=ET.Element('time')
    if meter.get('symbol') in ('common','cut'):
        time.set('symbol',meter['symbol'])
    ET.SubElement(time,'beats').text=str(meter['beats'])
    ET.SubElement(time,'beat-type').text=str(meter['beat_type'])
    # MusicXML order: divisions, key, time, staves, part-symbol, instruments, clef...
    index=0
    while index<len(attrs) and attrs[index].tag in ('divisions','key'):index+=1
    attrs.insert(index,time)
    audit=[{'action':'restore_missing_initial_meter','measure':measure.get('number'),
        'beats':meter['beats'],'beat_type':meter['beat_type'],'source_page':1,
        'source_x':meter['x'],'evidence':meter.get('evidence'),'note':'raw engine export retained; no notes or durations changed'}]
    return audit


def remove_misplaced_measure_credits(data, source, preparation):
    """Remove only numeric page credits proved to be printed measure labels.

    Audiveris sometimes classifies system-start numbers as score credits.
    Require a unique matching numeral at the original staff start and matching
    absolute coordinates under the engine's declared scaling and padding.
    Other text and ambiguous numbers remain untouched.
    """
    import xml.etree.ElementTree as ET
    pages=preparation.get('pages',[])
    if not pages or any(p.get('status')!='vector' for p in pages):
        return data,[]
    root=ET.fromstring(data)
    layout=root.find('defaults/page-layout')
    if layout is None:
        return data,[]
    try:
        scale=float(root.findtext('defaults/scaling/millimeters'))/float(root.findtext('defaults/scaling/tenths'))*72/25.4
        height=float(layout.findtext('page-height'))
        margin=layout.find('page-margins')
        left=float(margin.findtext('left-margin'))
        top=float(margin.findtext('top-margin'))
        bottom=float(margin.findtext('bottom-margin'))
        if scale<=0 or any(abs((height-top-bottom)*scale-p['height'])>2 for p in pages):
            return data,[]
    except (TypeError,ValueError,AttributeError,ZeroDivisionError):
        return data,[]
    try:
        import pdfplumber
        with pdfplumber.open(source) as doc:
            words={i:list(p.extract_words()) for i,p in enumerate(doc.pages,1)}
    except (ImportError,OSError,ValueError):
        return data,[]
    audit=[]
    for credit in root.findall('credit'):
        if len(credit)!=1 or credit.find('credit-words') is None:
            continue
        word=credit.find('credit-words')
        value=(word.text or '').strip()
        if not (value.isascii() and value.isdecimal() and 0<int(value)<10000):
            continue
        try:
            page=int(credit.get('page','1'))
            evidence=pages[page-1]
            if page<1 or evidence['page']!=page:
                continue
            x=(float(word.get('default-x'))-left)*scale
            y=(height-float(word.get('default-y'))-top)*scale
        except (IndexError,TypeError,ValueError,KeyError):
            continue
        hits=[]
        for staff in evidence['staves']:
            gap=staff['gap']
            for v in words.get(page,[]):
                if (v['text']==value and abs(v['x0']-staff['left'])<gap*1.5
                    and staff['top']-gap*5 < v['top'] < staff['top']-gap*.6
                    and abs(v['x0']-x)<gap*1.5 and abs(v['bottom']-y)<gap*2):
                    hits.append(v)
        if len(hits)==1:
            root.remove(credit)
            audit.append({'action':'remove_misplaced_measure_number_credit','page':page,
                          'value':value,'source_x':hits[0]['x0'],'source_top':hits[0]['top'],
                          'evidence':'same printed system-start numeral and position; preserve original measure numbering'})
    return (ET.tostring(root,encoding='utf-8',xml_declaration=True),audit) if audit else (data,[])


def restore_vector_title(data, raw_data, source, preparation):
    """Restore a unique, large centered title from literal PDF text, never OCR."""
    import xml.etree.ElementTree as ET
    import unicodedata
    pages=preparation.get('pages',[])
    if not pages or pages[0].get('status')!='vector' or not pages[0].get('staves'):
        return data,[]
    page=pages[0]; width,height=page['width'],page['height']
    ceiling=min(height*.16, page['staves'][0]['top']-page['staves'][0]['gap']*2)
    try:
        import pdfplumber
        with pdfplumber.open(source) as pdf:
            words=pdf.pages[0].extract_words(extra_attrs=['size','fontname'])
    except (ImportError,OSError,ValueError):
        return data,[]
    lines=[]
    for word in sorted(words,key=lambda w:(w['top'],w['x0'])):
        s=word.get('text','')
        if (word.get('size',0)<16 or word['bottom']>ceiling or not s
            or any(unicodedata.category(c) in ('Co','Cc','Cs') for c in s)
            or re.search(r'Maestro|Opus|Bravura|Emmentaler|Petaluma',word.get('fontname',''),re.I)):
            continue
        matches=[row for row in lines if abs(row[0]['top']-word['top'])<2 and abs(row[0]['size']-word['size'])<1]
        if len(matches)==1:matches[0].append(word)
        else:lines.append([word])
    candidates=[]
    for row in lines:
        row=sorted(row,key=lambda w:w['x0'])
        left,right=row[0]['x0'],row[-1]['x1']
        size=row[0]['size']
        if abs((left+right)/2-width/2)>width*.10 or right-left>width*.85 or any(b['x0']-a['x1']>size*1.5 for a,b in zip(row,row[1:])):
            continue
        compact=''.join(w['text'] for w in row)
        if len(compact)<2 or not any(c.isalpha() for c in compact):
            continue
        text=compact if all('\u3400'<=c<='\u9fff' for c in compact) else ' '.join(w['text'] for w in row)
        candidates.append((size,left,right,min(w['top'] for w in row),max(w['bottom'] for w in row),text))
    if not candidates:
        return data,[]
    candidates.sort(reverse=True)
    size,left,right,top,bottom,title=candidates[0]
    if len(candidates)>1 and candidates[1][0]>=size*.85:
        return data,[]
    root,raw=ET.fromstring(data),ET.fromstring(raw_data)
    if len(root.findall('part'))!=1:
        return data,[]
    try:
        scale=float(raw.findtext('defaults/scaling/millimeters'))/float(raw.findtext('defaults/scaling/tenths'))*72/25.4
        raw_layout=raw.find('defaults/page-layout'); rawheight=float(raw_layout.findtext('page-height'))
        margin=raw_layout.find('page-margins')
        rawleft=float(margin.findtext('left-margin'));rawtop=float(margin.findtext('top-margin'));rawbottom=float(margin.findtext('bottom-margin'))
        padding=abs((rawheight-rawtop-rawbottom)*scale-height)<2
        if not padding and abs(rawheight*scale-height)>2:
            return data,[]
        outheight=float(root.findtext('defaults/page-layout/page-height'))
    except (AttributeError,TypeError,ValueError,ZeroDivisionError):
        return data,[]
    removed=[]
    for credit in root.findall('credit'):
        if credit.get('page','1')!='1':
            continue
        ctype=credit.findtext('credit-type')
        words2=credit.findall('credit-words')
        if ctype not in (None,'title') or len(words2)!=1:
            continue
        w=words2[0]
        try:
            x=(float(w.get('default-x'))-(rawleft if padding else 0))*scale
            y=(rawheight-float(w.get('default-y'))-(rawtop if padding else 0))*scale
        except (TypeError,ValueError):
            continue
        if left-size<=x<=right+size and top-size*.4<=y<=bottom+size*.75:
            removed.append(w.text or '')
            root.remove(credit)
    old=root.findtext('work/work-title') or root.findtext('movement-title')
    # Existing title not backed by matching geometry: report rather than overwrite.
    if old and old!=title and old not in removed:
        return data,[]
    if old==title and not removed:
        return data,[]
    work=root.find('work')
    if work is None:
        work=ET.Element('work');root.insert(0,work)
    title_el=work.find('work-title')
    if title_el is None:title_el=ET.SubElement(work,'work-title')
    title_el.text=title
    mt=root.find('movement-title')
    if mt is not None:mt.text=title
    credit=ET.Element('credit',{'page':'1'})
    ET.SubElement(credit,'credit-type').text='title'
    ET.SubElement(credit,'credit-words',{'default-x':f'{(left+right)/2/scale:.3f}',
        'default-y':f'{outheight-top/scale:.3f}','justify':'center','halign':'center','valign':'top',
        'font-size':f'{size:.2f}'}).text=title
    index=next((i for i,e in enumerate(root) if e.tag in ('part-list','part')),len(root))
    root.insert(index,credit)
    return ET.tostring(root,encoding='utf-8',xml_declaration=True),[{'action':'restore_literal_pdf_title',
        'old':old,'new':title,'removed_misplaced_credits':removed,'source_page':1,'source_bbox_pt':[left,top,right,bottom],
        'evidence':'unique centered large embedded PDF text; not OCR'}]
