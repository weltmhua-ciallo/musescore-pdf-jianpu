from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from fractions import Fraction
from pathlib import Path


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def children(element: ET.Element, name: str):
    return [item for item in element if local(item.tag) == name]


def text(element: ET.Element | None, name: str, default: str = "") -> str:
    if element is None:
        return default
    for item in element.iter():
        if local(item.tag) == name:
            return (item.text or default).strip()
    return default


def load_template(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def canonical_part(name: str, template: dict) -> tuple[str, str] | None:
    folded = name.casefold()
    for part in template["parts"]:
        if any(token.casefold() in folded for token in part["match"]):
            return part["name"], part["family"]
    return None


def part_names(root: ET.Element) -> dict[str, str]:
    result = {}
    for score_part in root.iter():
        if local(score_part.tag) == "score-part":
            pid = score_part.attrib.get("id", "")
            result[pid] = (text(score_part, "part-name") or text(score_part, "instrument-name")
                           or text(score_part, "part-abbreviation") or pid)
    return result


def notation_types(note: ET.Element, name: str) -> list[str]:
    """Return MusicXML notation types (e.g. glissando start/stop) for one note."""
    return [item.attrib.get("type", "") for item in note.iter() if local(item.tag) == name]


def direct(element: ET.Element, name: str) -> ET.Element | None:
    return next((item for item in element if local(item.tag) == name), None)


def direct_text(element: ET.Element, name: str, default: str = "") -> str:
    item = direct(element, name)
    return (item.text or default).strip() if item is not None else default


def decimal(value: str) -> Fraction | None:
    """Read the MusicXML decimal value without floating point timing drift."""
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value):
        return None
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError):
        return None


def positive_integer(value: str) -> int | None:
    if not re.fullmatch(r"\+?[0-9]+", value):
        return None
    try:
        parsed = int(value)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


# A numbered time signature is local to a staff; the same denominator or several
# beat/beat-type pairs are both legal. The interchangeable meter is only an
# alternative notation, not an extra duration. An explicit senza-misura is free
# time rather than an omitted opening signature.
def quarter_capacity(time: ET.Element) -> tuple[str, Fraction | None]:
    if direct(time, "senza-misura") is not None:
        return "free", None
    pairs: list[tuple[str, str]] = []
    pending = None
    for item in time:
        tag = local(item.tag)
        if tag == "beats":
            if pending is not None:
                return "invalid", None
            pending = (item.text or "").strip()
        elif tag == "beat-type":
            if pending is None:
                return "invalid", None
            pairs.append((pending, (item.text or "").strip()))
            pending = None
    if pending is not None or not pairs:
        return "invalid", None
    total = Fraction(0)
    for numerator, denominator in pairs:
        values = [positive_integer(x.strip()) for x in numerator.split("+")]
        divisor = positive_integer(denominator)
        if divisor is None or any(x is None for x in values):
            return "invalid", None
        total += Fraction(sum(values) * 4, divisor)
    return "metered", total


TYPE_QUARTERS = {
    "maxima": Fraction(32), "long": Fraction(16), "breve": Fraction(8),
    "whole": Fraction(4), "half": Fraction(2), "quarter": Fraction(1),
    "eighth": Fraction(1, 2), "32nd": Fraction(1, 8),
    **{str(x) + "th": Fraction(4, x) for x in (16, 64, 128, 256, 512, 1024)},
}

# Compare only accidentals with an unambiguous nominal pitch alteration.
# No inference from key signature or the absence of an accidental is made:
# carry, cancellation, cautionary and independent voices can be ambiguous.
ACCIDENTALS = {
    "natural": Fraction(0), "sharp": Fraction(1), "flat": Fraction(-1),
    "double-sharp": Fraction(2), "sharp-sharp": Fraction(2), "flat-flat": Fraction(-2),
    "natural-sharp": Fraction(1), "natural-flat": Fraction(-1),
    "triple-sharp": Fraction(3), "triple-flat": Fraction(-3),
    "quarter-sharp": Fraction(1, 2), "quarter-flat": Fraction(-1, 2),
    "three-quarters-sharp": Fraction(3, 2), "three-quarters-flat": Fraction(-3, 2),
}
STEP_SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def _pitch_value(note: ET.Element, issue) -> Fraction | None:
    kinds = [item for item in note if local(item.tag) in {"pitch", "unpitched", "rest"}]
    if len(kinds) != 1:
        issue("error", "INVALID_NOTE_KIND", "音符必须唯一声明 pitch、rest 或 unpitched。")
        return None
    pitch = kinds[0]
    if local(pitch.tag) != "pitch":
        return None
    step, octave = direct_text(pitch, "step"), direct_text(pitch, "octave")
    alter = decimal(direct_text(pitch, "alter", "0"))
    if step not in STEP_SEMITONES or not octave.isdecimal() or len(octave) != 1 or alter is None:
        issue("error", "INVALID_PITCH", "音高 step、octave 或 alter 无效，须核对原谱。")
        return None
    accidental = direct_text(note, "accidental")
    if accidental in ACCIDENTALS and ACCIDENTALS[accidental] != alter:
        issue("warning", "ACCIDENTAL_PITCH_MISMATCH",
              f"临时变音记号 {accidental} 与实际音高 alter={alter} 不符；请检查导出谱面和回放。")
    return Fraction((int(octave) + 1) * 12 + STEP_SEMITONES[step]) + alter


def _check_notated_duration(note: ET.Element, duration: Fraction | None, full_rest: bool, issue):
    """Written rhythm versus the encoded playing length, not a claim of source error."""
    note_type = direct_text(note, "type")
    factor = Fraction(1)
    modification = direct(note, "time-modification")
    if modification is not None:
        actual = positive_integer(text(modification, "actual-notes"))
        normal = positive_integer(text(modification, "normal-notes"))
        if actual is None or normal is None:
            issue("error", "INVALID_TIME_MODIFICATION", "连音或震音的实际/正常音符数量必须为正整数。")
            return
        factor = Fraction(normal, actual)
    if not note_type or duration is None or full_rest:
        return
    if note_type not in TYPE_QUARTERS:
        issue("warning", "UNKNOWN_NOTE_TYPE", f"无法核对书写音符类型 {note_type} 的时值。")
        return
    dots = len(children(note, "dot"))
    if dots > 8:
        issue("warning", "UNUSUAL_DOT_COUNT", f"检测到 {dots} 个附点，请检查是否误识。")
        return
    notated = TYPE_QUARTERS[note_type] * (2 - Fraction(1, 2**dots)) * factor
    if notated != duration:
        issue("warning", "NOTATED_DURATION_MISMATCH",
              f"书写音型、附点及连音比对应 {notated} 四分音符，编码时值为 {duration}；请核对演奏与印刷节奏。")


def _span_inventory(issues, features, spans, pname, canonical):
    """Report unmatched symbols conservatively, without assuming XML order.

    Numbered slurs and similar spans may start in a later document position
    because backup is used to encode another staff. Matching endpoint counts
    (not a full visual comparison) avoids false claims about those valid cases.
    """
    def position(event):
        return event["measure_index"], Fraction(event["offset_quarters"])

    for (tag, group), endpoints in spans.items():
        starts = sorted(endpoints["start"], key=position)
        stops = sorted(endpoints["stop"], key=position)
        # For numbered musical spans that do not rely on unordered endpoint
        # counts, preserve the existing glissando feature when the pairing is
        # unambiguous enough to identify its score positions.
        if tag == "glissando":
            for start, stop in zip(starts, stops):
                if position(start) <= position(stop):
                    features.append({"type": "harp_glissando" if canonical == "竖琴" else "glissando",
                                     "part": pname, "start_measure": start["measure"],
                                     "end_measure": stop["measure"], "voice": stop.get("voice", "1"),
                                     "number": group, "message": "检测到刮奏/滑奏起止；请人工确认方向、时值跨度及演奏法文字。"})
        paired = min(len(starts), len(stops))
        for kind, extras in (("START_WITHOUT_STOP", starts[paired:]),
                             ("STOP_WITHOUT_START", stops[paired:])):
            for event in extras:
                issues.append({"severity": "warning", "code": f"{tag.upper()}_{kind}",
                               "part": pname, **event,
                               "message": f"{tag}（编号/音高 {group}）的起止数量不一致；位置为待核对候选，选段和跨谱表需人工确认。"})


def validate_musicxml(source: Path, template_path: Path | None = None) -> dict:
    """Check editable notation and exact rhythmic timelines; not source fidelity proof."""
    root = ET.parse(source).getroot()
    template = load_template(template_path) if template_path is not None else None
    names = part_names(root)
    issues: list[dict] = []
    recognized: dict[str, dict] = {}
    features: list[dict] = []
    for pid, raw_name in names.items():
        mapped = canonical_part(raw_name, template) if template else None
        if mapped:
            recognized[pid] = {"source": raw_name, "canonical": mapped[0], "family": mapped[1]}
        else:
            recognized[pid] = {"source": raw_name, "canonical": raw_name, "family": None}
            if template:
                issues.append({"severity": "info", "code": "UNKNOWN_PART", "part": raw_name,
                               "message": "此分部保留原名，当前选用的别名表中没有对应名称。"})

    parts = children(root, "part") if local(root.tag) == "score-partwise" else []
    timing_coverage = {"measures": 0, "fixed_meter_checked": 0, "implicit": 0,
                       "partial_or_unmetered": 0, "unreliable": 0}
    if not parts:
        issues.append({"severity": "error", "code": "NO_PARTS",
                       "message": "MusicXML 不是含有可编辑 part 的 score-partwise 乐谱。"})
    part_measure_counts = {part.get("id", ""): len(children(part, "measure")) for part in parts}
    if len(set(part_measure_counts.values())) > 1:
        issues.append({"severity": "warning", "code": "PART_MEASURE_COUNT_MISMATCH",
                       "message": "各乐器的小节节点数不同；请对照原谱的缩略休止、独立拍号与缺失小节。",
                       "part_measure_counts": part_measure_counts})
    seen_ids: set[str] = set()
    for part in parts:
        pid = part.attrib.get("id", "")
        pname = names.get(pid, pid)
        if not pid or pid in seen_ids or pid not in names:
            issues.append({"severity": "error", "code": "INVALID_PART_ID", "part": pname,
                           "message": "乐器 part ID 缺失、重复或不在 part-list 内。"})
        seen_ids.add(pid)
        divisions: Fraction | None = None
        # Meter map stores a default and any numbered staff-specific overrides.
        meters: dict[str, tuple[str, Fraction | None]] = {}
        spans = defaultdict(lambda: {"start": [], "stop": []})
        previous_staff_by_voice: dict[str, str] = {}
        cross_staff_detected = False
        declared_staves = 1
        measures = children(part, "measure")
        if not measures:
            issues.append({"severity": "error", "code": "EMPTY_PART", "part": pname,
                           "message": "此乐器没有可编辑小节。"})
        for measure_index, measure in enumerate(measures, 1):
            timing_coverage["measures"] += 1
            number = measure.attrib.get("number", "?")
            cursor = Fraction(0)
            peak = Fraction(0)
            staff_peaks: dict[str, Fraction] = defaultdict(Fraction)
            intervals: dict[tuple[str, str], list[tuple[Fraction, Fraction]]] = defaultdict(list)
            chord_anchor = None
            meter_changed_midbar = False
            timeline_valid = True
            divisions_missing_reported = False
            missing_voice_reported = False
            divisions_boundaries: set[Fraction] = set()
            note_count = 0

            def issue(severity, code, message, **context):
                issues.append({"severity": severity, "code": code, "part": pname,
                               "measure": number, "measure_index": measure_index,
                               "message": message, **context})

            def event_context(staff, voice, onset):
                return {"staff": staff, "voice": voice, "offset_quarters": str(onset)}

            def span(tag, group, kind, staff, voice, onset):
                if kind not in ("start", "stop"):
                    return
                spans[tag, group][kind].append({"measure": number, "measure_index": measure_index,
                                                **event_context(staff, voice, onset)})

            def duration_for(item):
                nonlocal timeline_valid, divisions_missing_reported
                amount = decimal(direct_text(item, "duration"))
                if amount is None or amount <= 0:
                    issue("error", "INVALID_DURATION", f"{local(item.tag)} 缺少有效正数 duration。",
                          offset_quarters=str(cursor))
                    timeline_valid = False
                    return None
                if divisions is None:
                    if not divisions_missing_reported:
                        issue("warning", "MISSING_DIVISIONS", "缺少有效 divisions；暂以 1 作内部定位，不能确认节奏。")
                        divisions_missing_reported = True
                    timeline_valid = False
                return amount / (divisions or Fraction(1))

            if not measure.get("number", "").strip():
                issue("error", "MISSING_MEASURE_NUMBER", "小节缺少 MusicXML number，无法可靠定位。")
            for item in measure:
                tag = local(item.tag)
                if tag == "attributes":
                    div = direct(item, "divisions")
                    if div is not None:
                        value = decimal((div.text or "").strip())
                        if value is None or value <= 0:
                            issue("error", "INVALID_DIVISIONS", "divisions 必须为有效正数。")
                            divisions = None
                            timeline_valid = False
                        else:
                            if cursor and divisions is not None and divisions != value:
                                divisions_boundaries.add(cursor)
                            divisions = value
                    staves = direct(item, "staves")
                    if staves is not None:
                        value = positive_integer((staves.text or "").strip())
                        if value is None or value > 1024:
                            issue("error", "INVALID_STAVES", "staves 必须是合理范围内（1–1024）的正整数。")
                        else:
                            declared_staves = value
                    for time in children(item, "time"):
                        staff = time.get("number", "*")
                        state = quarter_capacity(time)
                        previous_meter = meters.get(staff, meters.get("*"))
                        already_timed = bool(peak) if staff == "*" else bool(staff_peaks.get(staff))
                        if cursor or (already_timed and previous_meter != state):
                            meter_changed_midbar = True
                        if state[0] == "invalid":
                            issue("warning", "INVALID_METER", "无法计算此拍号；未按默认 4/4 猜测。", staff=staff)
                        if staff == "*":
                            meters.clear()
                        meters[staff] = state
                    for key in children(item, "key"):
                        fifths = direct(key, "fifths")
                        if fifths is not None:
                            if not re.fullmatch(r"[+-]?[0-9]+", (fifths.text or "").strip()):
                                issue("warning", "INVALID_KEY_SIGNATURE", "调号 fifths 无法解析，请核对原谱。")
                        else:
                            steps = [((n.text or "").strip()) for n in children(key, "key-step")]
                            alters = [decimal((n.text or "").strip()) for n in children(key, "key-alter")]
                            if len(steps) != len(alters) or any(s not in STEP_SEMITONES for s in steps) or any(a is None for a in alters):
                                issue("warning", "INVALID_KEY_SIGNATURE", "自定义调号的音名与变音值未能成对解析。")
                    for clef in children(item, "clef"):
                        if direct_text(clef, "sign") not in {"G", "F", "C", "percussion", "TAB", "jianpu", "none"}:
                            issue("warning", "INVALID_CLEF", "谱号 sign 缺失或未知，需人工核对音高位置。")
                    continue
                if tag in ("backup", "forward"):
                    chord_anchor = None
                    duration = duration_for(item)
                    if duration is None:
                        continue
                    target = cursor + (-duration if tag == "backup" else duration)
                    if any((target < boundary <= cursor if tag == "backup" else cursor < boundary < target)
                           for boundary in divisions_boundaries):
                        issue("warning", "TIMING_CROSSES_DIVISIONS", "backup/forward 跨越小节内 divisions 变化，时值定位不可靠。",
                              offset_quarters=str(cursor))
                        timeline_valid = False
                    if timeline_valid and target < 0:
                        issue("error", "BACKUP_BEFORE_MEASURE", "backup 退至小节起点之前。", offset_quarters=str(cursor))
                        timeline_valid = False
                    cursor = target
                    peak = max(peak, cursor)
                    if tag == "forward":
                        staff = text(item, "staff")
                        if staff:
                            staff_peaks[staff] = max(staff_peaks[staff], cursor)
                    continue
                if tag == "direction":
                    # The offset changes the direction's placement, not the note cursor.
                    delta = decimal(text(item, "offset", "0"))
                    if delta is None:
                        issue("warning", "INVALID_DIRECTION_OFFSET", "乐谱记号的 offset 无法定位。")
                        delta = Fraction(0)
                    onset = cursor + delta / (divisions or Fraction(1))
                    for symbol in item.iter():
                        name = local(symbol.tag)
                        if name not in {"wedge", "octave-shift", "dashes", "bracket"}:
                            continue
                        kind = symbol.get("type", "")
                        if kind in {"up", "down", "crescendo", "diminuendo"}:
                            kind = "start"
                        span(name, symbol.get("number", "1"), kind,
                             text(item, "staff", "1"), text(item, "voice", ""), onset)
                    continue
                if tag != "note":
                    continue
                note = item
                note_count += 1
                voice_explicit = direct_text(note, "voice")
                staff = direct_text(note, "staff", "1")
                grace = direct(note, "grace") is not None
                cue = direct(note, "cue") is not None
                chord_tone = direct(note, "chord") is not None
                voice = voice_explicit or (chord_anchor[3] if chord_tone and chord_anchor is not None else "1")
                rest = direct(note, "rest")
                is_pitched = direct(note, "pitch") is not None
                duration = None if grace else duration_for(note)
                onset = cursor
                if chord_tone:
                    if chord_anchor is None or chord_anchor[2] != grace or chord_anchor[3] != voice:
                        issue("error", "ORPHAN_CHORD_TONE", "和弦附属音没有同声部、同倚音状态的前导音。",
                              **event_context(staff, voice, onset))
                        timeline_valid = False
                    else:
                        onset, anchor_duration, _, _, anchor_rest = chord_anchor
                        if rest is not None or anchor_rest:
                            issue("error", "REST_IN_CHORD", "和弦附属音或前导音是休止符。",
                                  **event_context(staff, voice, onset))
                        if duration is not None and anchor_duration is not None and duration > anchor_duration:
                            issue("error", "CHORD_DURATION_EXCEEDS_ANCHOR", "和弦附属音时值超过前导音，可能无法按原谱显示。",
                                  **event_context(staff, voice, onset))
                else:
                    chord_anchor = (onset, duration, grace, voice, rest is not None)
                    if duration is not None:
                        cursor += duration
                context = event_context(staff, voice, onset)

                def note_issue(severity, code, message):
                    issue(severity, code, message, **context)

                staff_number = positive_integer(staff)
                if staff_number is None:
                    note_issue("error", "INVALID_STAFF", "音符的 staff 不是有效正整数。")
                elif staff_number > declared_staves:
                    note_issue("warning", "UNDECLARED_STAFF", "音符所在谱表超出 staves 声明；请核对编辑时的乐器布局。")
                if not voice_explicit and not grace and not missing_voice_reported:
                    note_issue("info", "MISSING_VOICE", "该小节含未声明 voice 的音符；复杂多声部请人工核对。")
                    missing_voice_reported = True
                if not chord_tone and staff != previous_staff_by_voice.get(voice, staff):
                    cross_staff_detected = True
                    features.append({"type": "cross_staff", "part": pname, "measure": number, "voice": voice,
                                     "from_staff": previous_staff_by_voice[voice], "to_staff": staff,
                                     "message": "检测到同一 voice 编号跨谱表；请确认跨谱表演奏或独立谱表的声部归属。"})
                if not chord_tone:
                    previous_staff_by_voice[voice] = staff
                pitch_value = _pitch_value(note, note_issue)
                expected = meters.get(staff, meters.get("*", ("missing", None)))[1]
                full_rest = rest is not None and (rest.get("measure") == "yes" or
                            (onset == 0 and duration == expected and direct_text(note, "type") in {"whole", "breve"}))
                _check_notated_duration(note, duration if divisions is not None else None, full_rest, note_issue)
                if duration is not None:
                    end = onset + duration
                    peak = max(peak, end)
                    staff_peaks[staff] = max(staff_peaks[staff], end)
                    if voice_explicit and not chord_tone and not cue:
                        intervals[staff, voice].append((onset, end))
                if is_pitched and pitch_value is not None:
                    for tie in children(note, "tie"):
                        span("tie", str(pitch_value), tie.get("type", ""), staff, voice, onset)
                    # A written tie and its sounding counterpart are separate
                    # representations. Counting them separately avoids duplicates
                    # within a single inventory, and permits notation-only ties.
                    for tied in (n for n in note.iter() if local(n.tag) == "tied"):
                        span("tied", str(pitch_value), tied.get("type", ""), staff, voice, onset)
                for symbol in note.iter():
                    name = local(symbol.tag)
                    if name in {"glissando", "slide", "slur", "tuplet", "wavy-line"}:
                        span(name, symbol.get("number", "1"), symbol.get("type", ""), staff, voice, onset)

            # Only diagnose timing with a reliable cursor. Sparse voices and
            # forwards are legal: no individual voice is required to fill a bar.
            if measure_index == 1 and "*" not in meters and any(str(s) not in meters for s in range(1, declared_staves + 1)):
                issue("warning", "MISSING_INITIAL_TIME", "首小节未声明全部谱表的拍号，时值检查暂不完整；请对照原谱。")
            if not note_count:
                # One measure can contain only attributes (e.g. an excerpt),
                # so report as a review item rather than inventing a rest.
                issue("warning", "EMPTY_MEASURE", "小节没有可编辑音符或休止符；请核对静默间隔或是否漏识。")
            if meter_changed_midbar:
                issue("info", "MID_MEASURE_TIME_CHANGE", "小节内拍号发生变化，跳过常规整小节容量判断。")
            if timeline_valid:
                for (staff, voice), ranges in intervals.items():
                    last_end = None
                    for onset, end in sorted(ranges):
                        if last_end is not None and onset < last_end:
                            issue("error", "VOICE_OVERLAP", "同一声部/谱表的非和弦音符时值重叠。",
                                  **event_context(staff, voice, onset))
                            break
                        last_end = end
            if not timeline_valid or meter_changed_midbar:
                timing_coverage["unreliable"] += 1
            elif measure.get("implicit") == "yes":
                timing_coverage["implicit"] += 1
            elif not note_count and peak == 0:
                timing_coverage["unreliable"] += 1
            else:
                active_staffs = set(staff_peaks) | {str(s) for s in range(1, declared_staves + 1)}
                capacities = {s: meters.get(s, meters.get("*", ("missing", None)))[1] for s in active_staffs}
                known = set(capacities.values())
                if len(known) == 1 and None not in known:
                    timing_coverage["fixed_meter_checked"] += 1
                    expected = next(iter(known))
                    if peak > expected:
                        issue("error", "MEASURE_OVERFLOW", f"小节最大时点 {peak} 四分音符超过拍号容量 {expected}。")
                    elif peak < expected:
                        issue("warning", "MEASURE_UNDERFILL", f"小节最大时点 {peak} 小于拍号容量 {expected}；请核对漏音、休止及不完整小节。")
                else:
                    timing_coverage["partial_or_unmetered"] += 1
                    # Polymeter: only definite overflows of explicitly metered
                    # staves are checked. Global cursor and underfill cannot be
                    # attributed reliably to one independent staff's meter.
                    for staff, end in staff_peaks.items():
                        expected = capacities[staff]
                        if expected is not None and end > expected:
                            issue("error", "MEASURE_OVERFLOW", f"谱表最大时点 {end} 超过其拍号容量 {expected}。", staff=staff)
        if pid in recognized:
            recognized[pid]['measures'] = len(measures)
            recognized[pid]['staves'] = max([1] + [positive_integer(e.text or "") or 1 for e in part.iter()
                                                   if local(e.tag) in ('staves', 'staff')])
        _span_inventory(issues, features, spans, pname, recognized.get(pid, {}).get("canonical"))
        if declared_staves < 2 and cross_staff_detected:
            issues.append({"severity": "warning", "code": "CROSS_STAFF_WITHOUT_TWO_STAVES", "part": pname,
                           "message": "检测到跨谱表，但乐器未声明至少两行谱表。"})
    return {"source": str(source), "template": template["name"] if template else None, "parts": recognized, "features": features, "issues": issues,
            "timing_coverage": timing_coverage,
            "summary": {"errors": sum(x["severity"] == "error" for x in issues),
                        "warnings": sum(x["severity"] == "warning" for x in issues),
                        "info": sum(x["severity"] == "info" for x in issues)}}


REVIEW_STAGES = ('调号', '拍号', '音符', '表情记号', '工程结构')


def review_stage(code):
    if code in ('INVALID_KEY_SIGNATURE','KEY_SIGNATURE_AMBIGUOUS'):
        return 0
    if code in ('MISSING_INITIAL_TIME','INVALID_METER','MID_MEASURE_TIME_CHANGE','TIME_SIGNATURE_AMBIGUOUS'):
        return 1
    if code.startswith(('DYNAMIC_', 'WEDGE_', 'SLUR_', 'GLISSANDO_', 'SLIDE_', 'WAVY-LINE_', 'PEDAL_', 'DASHES_', 'BRACKET_')) or code=='INVALID_DIRECTION_OFFSET':
        return 3
    if code in ('UNKNOWN_PART','INVALID_PART_ID','NO_PARTS','EMPTY_PART','PART_MEASURE_COUNT_MISMATCH',
                'MISSING_MEASURE_NUMBER','BAR_GEOMETRY_MISMATCH','SYSTEM_ALIGNMENT','UNMATCHED_SOURCE_BARS','MERGED_SOURCE_CELLS',
                'ENSEMBLE_PART_MAPPING_REVIEW'):
        return 4
    # Ties and tuplets affect playback duration; accidentals belong to the note.
    return 2


def write_review_csv(report: dict, destination: Path, source_issues=()) -> None:
    rows = ["priority,part,measure,issue,action,stage"]
    ranks = {"error": 0, "warning": 1, "info": 2}
    issues = list(report['issues'])
    for finding in source_issues:
        issues.append(dict(finding,severity='warning',message='核对原谱定位证据，见 source-alignment.json'))
    for item in sorted(issues, key=lambda item: (review_stage(item["code"]),ranks[item["severity"]])):
        priority = {"error": "P0", "warning": "P1", "info": "P2"}[item["severity"]]
        location = " ".join(f"{label}={item[key]}" for key, label in
                            (("page","原谱页"), ("measure_index", "序号"), ("staff", "谱表"), ("voice", "声部"), ("offset_quarters", "起点(四分音符)")) if item.get(key) is not None)
        action = (location + " " if location else "") + (item.get("message", "") + "；" if item.get("message") else "") + "对照原谱，修正后在 MuseScore 回放检查"
        values = [priority, item.get("part", ""), item.get("measure", ""), item.get("code", ""), action, REVIEW_STAGES[review_stage(item["code"])]]
        rows.append(",".join('"' + str(value).replace('"', '""') + '"' for value in values))
    destination.write_text("\n".join(rows) + "\n", encoding="utf-8")
