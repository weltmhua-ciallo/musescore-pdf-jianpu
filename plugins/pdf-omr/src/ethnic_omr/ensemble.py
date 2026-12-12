"""Recover stable ensemble parts from Audiveris's per-system assignments."""
from __future__ import annotations

from copy import copy, deepcopy
from pathlib import Path
import shutil
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from .roundtrip import musicxml_inventory


class PartMappingError(ValueError):
    """The available evidence does not support a lossless regrouping."""


def read_xml(archive, member):
    info = archive.getinfo(member)
    if info.file_size > 32 * 1024 * 1024:
        raise PartMappingError("Audiveris 项目的谱页 XML 超出检查上限。")
    return ET.fromstring(archive.read(info))


def staff_configuration(part):
    return tuple(tuple(sorted(staff.attrib.items())) for staff in part.findall('staff-configuration'))


def prepare_linked_book(original: Path, destination: Path):
    """Create a private .omr copy with locked, position-proven part assignments.

    Return None for scores where the number of parts already agrees. Reject
    changing instrumentation, inconsistent identifiers and disputed labels.
    """
    with ZipFile(original) as source:
        book = read_xml(source, 'book.xml')
        scores = book.findall('score')
        if book.tag != 'book' or len(scores) != 1:
            return None
        score = scores[0]
        sheets = book.findall('sheet')
        ref_systems = [system for sheet in sheets for system in sheet.findall('page/system')]
        logical_parts = score.findall('logical-part')
        sizes = {len(system.findall('part')) for system in ref_systems}
        if not sizes or len(logical_parts) <= min(sizes):
            return None
        if len(sizes) != 1 or min(sizes) < 2 or len(ref_systems) < 2:
            raise PartMappingError("每行参与的乐器数不同，无法按固定谱表顺序归并。")
        if score.get('logicals-locked') in ('true', '1'):
            raise PartMappingError("已有锁定的分部设置。")
        pages = [(sheet.get('number'), page.get('id')) for sheet in sheets for page in sheet.findall('page')]
        score_pages = [(page.get('sheet-number'), page.get('sheet-page-id')) for page in score.findall('page')]
        if not pages or pages != score_pages or len(set(pages)) != len(pages):
            raise PartMappingError("引擎的乐章与谱页清单不一致。")

        by_id = {part.get('id'): part for part in logical_parts}
        systems = [system.findall('part') for system in ref_systems]
        assignments = [[part.get('logical-id') for part in row] for row in systems]
        slot_ids = [list(dict.fromkeys(slot)) for slot in zip(*assignments)]
        ids = [part_id for slot in slot_ids for part_id in slot]
        if (len(ids) != len(set(ids)) or set(ids) != set(by_id) or len(by_id) != len(logical_parts)
                or any(not part_id or not part_id.isascii() or not part_id.isdecimal() for part_id in ids)):
            raise PartMappingError("有分部编号跨越多个谱表位置，或编号与分部表不一致。")
        configurations = [staff_configuration(part) for part in systems[0]]
        for row in systems:
            if any(part.get('manual') in ('true', '1') for part in row):
                raise PartMappingError("引擎项目已经包含手动分部设置。")
            if [staff_configuration(part) for part in row] != configurations or not all(configurations):
                raise PartMappingError("谱表数量或配置随谱行变化。")

        linked_parts = []
        for slot, (fragments, configuration) in enumerate(zip(slot_ids, configurations), 1):
            entries = [by_id[part_id] for part_id in fragments]
            if any(staff_configuration(entry) != configuration for entry in entries):
                raise PartMappingError("分部表中的谱表配置和实际谱行不一致。")
            names = {entry.get('name').strip().casefold().rstrip('.') for entry in entries
                     if entry.get('name', '').strip()}
            programs = {entry.get('midi-program') for entry in entries if entry.get('midi-program')}
            if len(names) > 1 or len(programs) > 1:
                raise PartMappingError("同一谱表位置的片段有不同乐器名或音色设置。")
            chosen = next((entry for entry in entries if entry.get('name')), entries[0])
            linked = deepcopy(chosen)
            linked.set('id', str(slot))
            if programs:
                linked.set('midi-program', next(iter(programs)))
            linked_parts.append(linked)

        changed_slots = [i for i, ids_in_slot in enumerate(slot_ids) if len(ids_in_slot) > 1]
        revised_sheets = {}
        revised_size = 0
        clefs = {i: set() for i in changed_slots}
        for sheet in sheets:
            number = sheet.get('number', '')
            if not number.isascii() or not number.isdecimal():
                raise PartMappingError("谱页编号格式不受支持。")
            member = f'sheet#{number}/sheet#{number}.xml'
            page_xml = read_xml(source, member)
            refs = sheet.findall('page')
            physical = page_xml.findall('page')
            if [p.get('id') for p in refs] != [p.get('id') for p in physical]:
                raise PartMappingError("谱页内容与索引不同步。")
            for ref, actual in zip(refs, physical):
                reference_rows = ref.findall('system')
                actual_rows = actual.findall('system')
                if len(reference_rows) != len(actual_rows):
                    raise PartMappingError("谱行数量与引擎索引不符。")
                for reference, system in zip(reference_rows, actual_rows):
                    reference_parts = reference.findall('part')
                    physical_parts = system.findall('part')
                    if [p.get('logical-id') for p in reference_parts] != [p.get('id') for p in physical_parts]:
                        raise PartMappingError("谱行的分部编号与引擎索引不符。")
                    clef_by_id = {c.get('id'): c.get('kind') for c in system.findall('sig/inters/clef')}
                    for i, (reference_part, part) in enumerate(zip(reference_parts, physical_parts)):
                        staves = part.findall('staff')
                        if len(staves) != len(configurations[i]) or part.get('dummy') in ('true', '1'):
                            raise PartMappingError("谱表数不同或谱行中存在占位分部。")
                        if i in clefs:
                            signature = tuple(clef_by_id.get(staff.findtext('header/clef')) for staff in staves)
                            clefs[i].add(signature)
                        reference_part.set('logical-id', str(i+1))
                        reference_part.set('manual', 'true')
                        part.set('id', str(i+1))
            revised_sheets[member] = ET.tostring(page_xml, encoding='utf-8', xml_declaration=True)
            revised_size += len(revised_sheets[member])
            if revised_size > 128 * 1024 * 1024:
                raise PartMappingError("Audiveris 项目的总谱 XML 超出检查上限。")

        if any(len(signatures) != 1 or None in next(iter(signatures)) for signatures in clefs.values()):
            raise PartMappingError("待归并片段的行首谱号缺失或不一致。")
        score.set('logicals-locked', 'true')
        for entry in logical_parts:
            score.remove(entry)
        for i, entry in enumerate(linked_parts):
            score.insert(i, entry)
        revised_sheets['book.xml'] = ET.tostring(book, encoding='utf-8', xml_declaration=True)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with ZipFile(destination, 'x') as output:
            for info in source.infolist():
                if info.filename in revised_sheets:
                    output.writestr(copy(info), revised_sheets[info.filename])
                else:
                    with source.open(info) as stream, output.open(copy(info), 'w') as target:
                        shutil.copyfileobj(stream, target)
        return {
            'systems': assignments,
            'fragments': slot_ids,
            'staff_counts': [len(config) for config in configurations],
        }


def verify_linked_export(original, linked, plan):
    """Reject a re-export if any active measure differs in musical content."""
    before = musicxml_inventory(original)['parts']
    after = musicxml_inventory(linked)['parts']
    before_ids = [p.get('id') for p in ET.parse(original).getroot().findall('part')]
    after_ids = [p.get('id') for p in ET.parse(linked).getroot().findall('part')]
    slots = dict(zip(before_ids, before))
    expected_ids = {'P'+part_id for fragments in plan['fragments'] for part_id in fragments}
    if (set(slots) != expected_ids or len(slots) != len(before)
            or after_ids != [f'P{i}' for i in range(1, len(plan['fragments'])+1)]):
        raise PartMappingError("MusicXML 中的分部数或编号与归并计划不符。")
    count = before[0]['measure_count']
    if any(part['measure_count'] != count for part in before + after):
        raise PartMappingError("重新导出改变了小节总数。")
    starts = [i for i, measure in enumerate(before[0]['measures']) if i == 0 or measure['breaks']]
    if len(starts) != len(plan['systems']):
        raise PartMappingError("MusicXML 的谱行边界与谱页索引不符。")
    for index, part in enumerate(after):
        if part['staves'] != plan['staff_counts'][index]:
            raise PartMappingError("重新导出改变了分部的谱表数。")
        fragments = plan['fragments'][index]
        keys = ('events', 'rhythms', 'voice_partition', 'notations', 'directions', 'attributes', 'breaks', 'number')
        for row, (start, end) in enumerate(zip(starts, starts[1:] + [count])):
            active = plan['systems'][row][index]
            original_measures = slots['P'+active]['measures']
            inactive = [slots['P'+fragment]['measures'] for fragment in fragments if fragment != active]
            for i in range(start, end):
                if any(measures[i]['voice_partition'] for measures in inactive):
                    raise PartMappingError("另一分部片段同一小节也有实际音符。")
                if any(original_measures[i][key] != part['measures'][i][key] for key in keys):
                    raise PartMappingError(f"归并改变了第 {index+1} 分部第 {i+1} 小节的音乐内容。")
    return count
