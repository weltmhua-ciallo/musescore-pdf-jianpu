from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path, PurePosixPath

from .musicxml import validate_musicxml, write_review_csv, review_stage
from .ensemble import PartMappingError, prepare_linked_book, verify_linked_export
from .courtesy_recovery import recover_courtesy_clef_errors
from .instrument_labels import recover_instrument_labels
from .octave_recovery import recover_octave_shifts
from .preprocess import clean_colored_notes, connected_systems, prepare_pdf, meter_review, remove_misplaced_measure_credits, restore_vector_title
from .reconcile import reconcile_source
from .rhythm_recovery import recover_merged_measures
from .roundtrip import create_roundtrip
from .barcounts import measure_counts, retry_rows, recover_missing_bars

ROOT = Path(__file__).resolve().parents[2]
MAX_XML = 64 * 1024 * 1024


def tool(command: str) -> list[str]:
    # An unquoted application path may itself contain spaces.
    if os.name == "nt":
        # Windows paths may contain spaces and backslashes. Additional arguments
        # belong in the settings.json array, so the path never needs shell parsing.
        return [command.strip('"')]
    return [command] if Path(command).is_file() else shlex.split(command)


def windows_programs(relative):
    roots = [os.getenv("ProgramW6432"), os.getenv("ProgramFiles")]
    local = os.getenv("LOCALAPPDATA")
    if local:
        roots.append(str(Path(local) / "Programs"))
    return [str(Path(root) / relative) for root in roots if root]


def find_musescore() -> str | None:
    candidates = [os.getenv("MUSESCORE_EXECUTABLE")]
    if os.name == "nt":
        candidates.extend(windows_programs("MuseScore 4/bin/MuseScore4.exe"))
    else:
        candidates.extend(["/Applications/MuseScore 4.app/Contents/MacOS/mscore",
                           "/Applications/MuseScore Studio 4.app/Contents/MacOS/mscore"])
    candidates.extend([shutil.which("MuseScore4"), shutil.which("mscore")])
    return next((p for p in candidates if p and Path(p).is_file()), None)


def find_audiveris(command=None) -> list[str]:
    config = ROOT / "settings.json"
    if not command:
        command = os.getenv("AUDIVERIS_CMD")
    if not command and config.is_file():
        command = json.loads(config.read_text(encoding="utf-8-sig")).get("audiveris_command")
    if not command:
        candidates = [shutil.which("audiveris")]
        if os.name == "nt":
            candidates.extend(windows_programs("Audiveris/Audiveris.exe"))
        else:
            candidates.extend(["/Applications/Audiveris.app/Contents/MacOS/Audiveris",
                               str(Path.home() / "Applications/Audiveris.app/Contents/MacOS/Audiveris")])
        command = next((p for p in candidates if p and Path(p).is_file()), None)
    if not command:
        raise ValueError("未找到 Audiveris。请安装引擎，在 settings.json 设置 audiveris_command，或设置 AUDIVERIS_CMD。")
    if not isinstance(command, (str, list)):
        raise ValueError("Audiveris 命令应为可执行文件路径或字符串数组。")
    parts = command if isinstance(command, list) else tool(command)
    if not parts or not all(isinstance(p, str) and p for p in parts):
        raise ValueError("Audiveris 命令应为可执行文件路径或字符串数组。")
    if not shutil.which(parts[0]):
        raise ValueError("Audiveris 可执行文件不存在或不可执行：" + parts[0])
    return parts


def run_process(command, log: Path, timeout: int):
    """No shell; timeout/cancel stops the Java process group as well as its launcher."""
    with log.open("wb") as output:
        proc = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT,
                                start_new_session=(os.name == "posix"))
        try:
            code = proc.wait(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            if os.name == "posix":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                proc.kill()
            proc.wait()
            raise
    if code:
        raise RuntimeError(f"识别工具退出码 {code}；详细日志：{log}")


def doctor(args) -> int:
    checks = {"python": sys.version.split()[0], "musescore": find_musescore(),
              "pdftoppm_optional": shutil.which("pdftoppm"),
              "vector_preprocessing": all(importlib.util.find_spec(m) is not None for m in ("pdfplumber", "pypdf", "reportlab"))}
    checks["pdf_roundtrip_available"] = bool(checks["musescore"] and checks["pdftoppm_optional"] and checks["vector_preprocessing"])
    try:
        command = find_audiveris(args.omr_command)
        # Test the launcher itself, including any bundled Java runtime.
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / "check.log"
            try:
                run_process(command + ["-help"], log, 30)
            except (RuntimeError, subprocess.TimeoutExpired) as exc:
                detail = log.read_text(encoding="utf-8", errors="replace")[-1600:]
                raise ValueError("Audiveris 启动检查失败：" + (detail.strip() or type(exc).__name__)) from exc
        checks["audiveris"] = "可运行"
        ready = True
        if sys.platform == "darwin":
            tessdata = Path(os.getenv("TESSDATA_PREFIX", str(Path.home() / "Library/Application Support/AudiverisLtd/audiveris/tessdata")))
            checks["ocr_languages"] = sorted(p.stem for p in tessdata.glob("*.traineddata") if p.stat().st_size > 0)
            if not checks["ocr_languages"]:
                checks["ocr_notice"] = "尚未安装 OCR 字库，请在 Audiveris 的 Tools → Languages 中安装 eng 等所需语言。"
                ready = False
    except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        checks["audiveris"] = str(exc)
        ready = False
    checks["ready_for_scan"] = ready
    print(json.dumps(checks, ensure_ascii=False, indent=2))
    return 0 if ready else 2


def render_pdf(pdf: Path, pages: Path, dpi: int, timeout=600) -> list[Path]:
    pages.mkdir(parents=True, exist_ok=True)
    run_process(["pdftoppm", "-r", str(dpi), "-png", str(pdf), str(pages / "page")],
                pages / "render.log", timeout)
    return sorted(pages.glob("page-*.png"))


def raster_input(pdf, folder, dpi, timeout, *, scan_ranges=None, colored_pages=None, cleanup_report=None):
    """Poppler font rendering fallback. TIFF keeps page order without PDF re-encoding."""
    from PIL import Image
    folder.mkdir(parents=True, exist_ok=True)
    env=os.environ.copy()
    if sys.platform == 'darwin' and not env.get('FONTCONFIG_FILE'):
        from xml.sax.saxutils import escape
        cache=folder/'fontcache';cache.mkdir(exist_ok=True)
        config=folder/'fonts.conf'
        config.write_text('<?xml version="1.0"?><fontconfig><dir>/System/Library/Fonts</dir><cachedir>'+escape(str(cache))+'</cachedir></fontconfig>')
        env['FONTCONFIG_FILE']=str(config)
    with (folder/'render.log').open('wb') as log:
        color_args = [] if colored_pages else ['-gray']
        subprocess.run(['pdftoppm','-r',str(dpi),*color_args,'-png',str(pdf),str(folder/'page')],
            stdout=log,stderr=subprocess.STDOUT,check=True,timeout=timeout,env=env)
    pages=sorted(folder.glob('page-*.png'),key=lambda p:int(p.stem.rsplit('-',1)[1]))
    if not pages:raise ValueError('Poppler 未生成页图。')
    target=folder/'recognition.tif'
    images=[]
    try:
        for number,p in enumerate(pages,1):
            with Image.open(p) as im:
                if colored_pages and number in colored_pages:
                    gray, regions = clean_colored_notes(im.convert('RGB'))
                    if cleanup_report is not None:
                        cleanup_report.append({'page': number, 'regions': regions})
                else:
                    gray=im.convert('L')
            if scan_ranges and number in scan_ranges:
                low,high=scan_ranges[number]
                gray=gray.point([max(0,min(255,round(255*(v-low)/(high-low)))) for v in range(256)])
            images.append(gray)
        images[0].save(target,save_all=True,append_images=images[1:],compression='tiff_deflate',dpi=(dpi,dpi))
    finally:
        for im in images:im.close()
    return target


def musicxml_bytes(source: Path) -> bytes:
    if source.suffix.lower() != ".mxl":
        if source.stat().st_size > MAX_XML:
            raise ValueError("MusicXML 文件超过 64 MB。")
        data = source.read_bytes()
    else:
        with zipfile.ZipFile(source) as archive:
            def read_member(name):
                member = PurePosixPath(name)
                if member.is_absolute() or ".." in member.parts or "\\" in name:
                    raise ValueError("MXL 包含不安全路径。")
                info = archive.getinfo(name)
                if info.file_size > MAX_XML:
                    raise ValueError("MXL 解压后的 XML 超过 64 MB。")
                return archive.read(info)
            container = ET.fromstring(read_member("META-INF/container.xml"))
            roots = [e.get("full-path") for e in container.iter()
                     if e.tag.rsplit("}", 1)[-1] == "rootfile" and e.get("full-path")]
            if not roots:
                raise ValueError("MXL 缺少主 MusicXML 文件。")
            data = read_member(roots[0])
    root = ET.fromstring(data)
    if root.tag.rsplit("}", 1)[-1] != "score-partwise":
        raise ValueError("仅支持 score-partwise MusicXML；此文件不是可用的分部总谱。")
    return data


def collect_exports(omr: Path):
    """Distinct movements, without assuming each is aligned to the complete PDF."""
    seen = set()
    exports = []
    for source in sorted(p for p in omr.rglob("*") if p.suffix.lower() in {".mxl", ".xml", ".musicxml"}):
        if source.suffix.lower() == ".xml" and ET.parse(source).getroot().tag.rsplit("}", 1)[-1] != "score-partwise":
            continue
        data = musicxml_bytes(source)
        digest = hashlib.sha256(data).hexdigest()
        if digest not in seen:
            seen.add(digest)
            exports.append(data)
    return exports


def regroup_ensemble(data, original_xml, omr, work, command, timeout):
    books = list(omr.rglob('*.omr'))
    if len(books) != 1:
        return data, None
    linked_book = work / 'linked.omr'
    try:
        plan = prepare_linked_book(books[0], linked_book)
        if plan is None:
            return data, None
        print("检测到跨谱行拆裂的乐器分部，正在归并并核验乐谱内容。", flush=True)
        run_process(command + ['-batch', '-export', '-output', str(work), '--', str(linked_book)],
                    work / 'audiveris.log', min(timeout, 120))
        exports = collect_exports(work)
        if len(exports) != 1:
            raise PartMappingError("归并后未得到唯一的 MusicXML 导出。")
        linked_xml = work / 'linked.musicxml'
        linked_xml.write_bytes(exports[0])
        measures = verify_linked_export(original_xml, linked_xml, plan)
        return exports[0], {
            'status': 'applied', 'source_parts': sum(map(len, plan['fragments'])),
            'linked_parts': len(plan['fragments']), 'systems': len(plan['systems']),
            'measures_per_part': measures,
            'parts': [{'part': f'P{i}', 'fragments': ids, 'staves': staff_count}
                      for i, (ids, staff_count) in enumerate(zip(plan['fragments'], plan['staff_counts']), 1)],
        }
    except (OSError, ValueError, KeyError, ET.ParseError, zipfile.BadZipFile, RuntimeError, subprocess.SubprocessError) as exc:
        return data, {'status': 'review', 'reason': str(exc)}


def export_comparison(original, target, folder, args, preparation):
    """Automatic native export is a review artifact, never a certificate of accuracy."""
    mode = getattr(args, "roundtrip", "off")
    if mode == "off":
        return {"status": "disabled"}
    executable = getattr(args, "musescore", None) or find_musescore()
    try:
        if not executable:
            raise ValueError("未找到 MuseScore 4")
        print("正在生成可编辑工程、原生 PDF 和逐页一致性复核…", flush=True)
        return create_roundtrip(original, target, folder, executable,
                                timeout=getattr(args, "roundtrip_timeout", 300),
                                source_evidence=preparation)
    except Exception as exc:
        folder.mkdir(parents=True, exist_ok=True)
        result = {"status": "incomplete", "may_claim_exact_match": False,
                  "review_required": True, "error": str(exc)}
        (folder / "roundtrip-failure.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("原生导出/对照未完成，保留识别结果：" + str(exc), flush=True)
        if mode == "required":
            raise
        return result


def retry_missing_measures(data, corrected, preparation, pdf, engine, run, args):
    targets=retry_rows(measure_counts(corrected,preparation))
    if not targets or getattr(args,'measure_retry','auto')=='off' or not shutil.which('pdftoppm'):
        return data, [], None
    folder=run/'measure-rescan'
    folder.mkdir()
    dpi=400 if getattr(args,'recognition_dpi',300)!=400 else 300
    record={'dpi':dpi,'target_rows':sorted(targets),'status':'unresolved'}
    print(f'检测到漏小节或工程空小节中有印刷音头，正在本机以 {dpi} DPI 复读。',flush=True)
    try:
        colored_pages = {p['page'] for p in preparation['pages'] if p.get('colored_note_candidate')
                         and getattr(args,'renderer','native') != 'native'}
        cleanup = []
        options = {'colored_pages': colored_pages, 'cleanup_report': cleanup} if colored_pages else {}
        image=raster_input(pdf,folder/'pages',dpi,args.timeout,**options)
        if cleanup:
            record['colored_note_cleanup'] = cleanup
        output=folder/'engine'
        output.mkdir()
        run_process(engine+['-batch','-export','-save','-output',str(output),'--',str(image)],
                    folder/'audiveris.log',args.timeout)
        alternatives=collect_exports(output)
        if len(alternatives)==1:
            updated,changes=recover_missing_bars(data,alternatives[0],preparation,targets)
            if changes:
                record['status']='applied'
                return updated,changes,record
    except (OSError,ValueError,RuntimeError,ImportError,ET.ParseError,zipfile.BadZipFile,subprocess.SubprocessError) as exc:
        record.update(status='failed',reason=str(exc))
    return data,[],record


def convert(args: argparse.Namespace) -> int:
    pdf = args.pdf.resolve()
    if not pdf.is_file() or pdf.suffix.lower() != ".pdf":
        raise ValueError("请选择存在的 PDF 文件。")
    with pdf.open("rb") as stream:
        if b"%PDF-" not in stream.read(1024):
            raise ValueError("文件内容不是 PDF。")
    if pdf.stat().st_size > 100 * 1024 * 1024:
        raise ValueError("PDF 超过 100 MB，请先按乐章拆分。")
    command = find_audiveris(args.omr_command)
    if args.render_pages and not shutil.which("pdftoppm"):
        raise ValueError("页图预览需要 pdftoppm；安装 Poppler 或去掉 --render-pages。")
    args.output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix=pdf.stem + "-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-",
                                dir=args.output.resolve()))
    omr, deliver = run / "02-omr", run / "03-deliverables"
    omr.mkdir(); deliver.mkdir()
    original = run / "source.pdf"
    shutil.copy2(pdf, original)
    manifest = {"input_pdf": str(pdf), "source_copy": original.name, "status": "running",
                "dpi": args.dpi if args.render_pages else None, "rendered_pages": [], "outputs": []}
    def save():
        (run / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    save()
    print("本地识别中，较长总谱可能需要数分钟。结果目录：" + str(run), flush=True)
    try:
        if args.render_pages:
            manifest["rendered_pages"] = [p.name for p in render_pdf(original, run / "01-pages", args.dpi, args.timeout)]
        recognition_input = original
        mode = getattr(args, "preprocess", "off")
        preparation = {"status": "disabled", "pages": []}
        if mode != "off":
            try:
                prepared = run / "recognition-prepared.pdf"
                preparation = prepare_pdf(original, prepared)
                if preparation["status"] == "prepared":
                    recognition_input = prepared
            except Exception as exc:
                if mode == "required":
                    raise ValueError("PDF 预处理失败：" + str(exc)) from exc
                preparation = {"status": "skipped", "pages": [], "reason": str(exc)}
                print("PDF 预处理不可用，使用原始副本识别：" + str(exc), flush=True)
        (run / "preprocessing.json").write_text(json.dumps(preparation, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest["preprocessing"] = {"mode": mode, "status": preparation["status"],
            "dashed_barlines_reinforced": preparation.get("dashed_barlines_reinforced", 0),
            "excluded_annotations": preparation.get("excluded_annotations", 0),
            "report": "preprocessing.json"}
        renderer=getattr(args,'renderer','native')
        scan_ranges={p['page']:p['scan_ink_range'] for p in preparation['pages'] if p.get('scan_ink_range')}
        colored_pages={p['page'] for p in preparation['pages'] if p.get('colored_note_candidate')}
        use_poppler=renderer=='poppler' or (renderer=='auto' and (bool(preparation.get('font_mismatches'))
                    or bool((scan_ranges or colored_pages) and shutil.which('pdftoppm'))))
        manifest['renderer']={'requested':renderer,'used':'native'}
        if colored_pages:
            manifest['renderer']['colored_note_candidates'] = sorted(colored_pages)
        if use_poppler:
            if not shutil.which('pdftoppm'):
                raise ValueError('此 PDF 存在字体封装风险，需要 Poppler。请安装或配置 pdftoppm；可用 --renderer native 明确选择原生渲染对照。')
            raster_args=(recognition_input,run/'01-recognition-pages',getattr(args,'recognition_dpi',300),args.timeout)
            options = {'scan_ranges': scan_ranges} if scan_ranges else {}
            cleanup = []
            if colored_pages:
                options.update(colored_pages=colored_pages, cleanup_report=cleanup)
            recognition_input=raster_input(*raster_args,**options)
            if colored_pages:
                manifest['renderer']['colored_note_cleanup'] = cleanup
            manifest['renderer']['used']='poppler'
            manifest['renderer']['contrast_adjusted_pages']=sorted(scan_ranges)
            print('使用 Poppler 页图识别。淡印扫描增强页数：'+str(len(scan_ranges)),flush=True)
        manifest["recognition_input"] = str(recognition_input.relative_to(run))
        save()
        print("识别副本增强的小节线：" + str(preparation.get("dashed_barlines_reinforced", 0)), flush=True)
        print("排除独立 PDF 批注：" + str(preparation.get("excluded_annotations", 0)), flush=True)
        # Official CLI: export implies transcription. Save .omr for manual correction.
        run_process(command + ["-batch", "-export", "-save", "-output", str(omr), "--", str(recognition_input)],
                    run / "audiveris.log", args.timeout)
        diagnostic=(run/'audiveris.log').read_text(encoding='utf-8',errors='replace')
        manifest['engine_warnings']=[line for line in diagnostic.splitlines() if 'WARN' in line or 'ERROR' in line or 'Exception:' in line]
        exports = collect_exports(omr)
        for index, data in enumerate(exports, 1):
            folder = deliver / f"score-{index:02d}"
            folder.mkdir()
            target = folder / (pdf.stem + ".musicxml")
            engine_xml = folder/'engine-export.musicxml'
            engine_xml.write_bytes(data)
            grouping = None
            if len(exports) == 1:
                raw_data = data
                data, grouping = regroup_ensemble(data, engine_xml, omr, folder/'ensemble-reexport',
                                                  command, args.timeout)
                if grouping is None:
                    books = list(omr.rglob('*.omr'))
                elif grouping['status'] == 'applied':
                    books = [folder/'ensemble-reexport'/'linked.omr']
                else:
                    books = []
                score_book = books[0] if len(books) == 1 else None
                labels = []
                if score_book is not None:
                    data, labels = recover_instrument_labels(data, score_book, ROOT)
                data, corrections = remove_misplaced_measure_credits(data, original, preparation)
                if grouping and grouping['status'] == 'applied':
                    corrections.append({'action': 'regroup_ensemble_parts', **grouping})
                corrections.extend(labels)
                base=data
                data, aligned_corrections, alignment = reconcile_source(base, preparation)
                retry_pdf=run/'recognition-prepared.pdf' if preparation['status']=='prepared' else original
                updated,changes,retry=retry_missing_measures(base,data,preparation,retry_pdf,command,run,args)
                if retry:
                    manifest['measure_rescan']=retry
                if changes:
                    data,aligned_corrections,alignment=reconcile_source(updated,preparation)
                    corrections.extend(changes)
                corrections.extend(aligned_corrections)
                data, title_corrections = restore_vector_title(data, raw_data, original, preparation)
                corrections.extend(title_corrections)
                if score_book is not None and not changes:
                    data, courtesy_corrections = recover_courtesy_clef_errors(data, score_book)
                    corrections.extend(courtesy_corrections)
                    for correction in courtesy_corrections:
                        if correction.get('following_clef_requires_review'):
                            alignment.setdefault('issues', []).append({
                                'code': 'FOLLOWING_CLEF_PITCH_REVIEW', 'part': correction['part'],
                                'page': correction['page'], 'staff': correction['staff'],
                                'measure': correction['measure'] + 1,
                            })
                    data, octave_corrections = recover_octave_shifts(data, score_book, ROOT)
                    corrections.extend(octave_corrections)
                    data, rhythm_corrections = recover_merged_measures(data, score_book)
                    corrections.extend(rhythm_corrections)
            else:
                corrections = []
                alignment = {"status": "unassessed", "changes_applied": 0,
                             "reason": "多份乐章导出无法可靠对齐同一整份原 PDF，不跨乐章套用原谱证据"}
            if grouping:
                alignment['ensemble_grouping'] = grouping
                if grouping['status'] == 'review':
                    alignment.setdefault('issues', []).append({'code': 'ENSEMBLE_PART_MAPPING_REVIEW',
                                                               'reason': grouping['reason']})
            counts=measure_counts(data,preparation if len(exports)==1 else {})
            (folder/'measure-counts.json').write_text(json.dumps(counts,ensure_ascii=False,indent=2),encoding='utf-8')
            for part_count in counts['project_parts']:
                alignment.setdefault('issues',[]).extend(dict(item,part=part_count['id']) for item in part_count['issues'])
            if counts.get('systems') and counts['status'] == 'difference':
                alignment.setdefault('issues', []).append(dict(code='PART_MEASURE_COUNT_MISMATCH',
                    source_total=counts['source_logical'], part_totals=[p['logical'] for p in counts['project_parts']]))
            for row in counts['rows']:
                if not row['source_consistent'] or row['project_logical']!=row['source_logical'] or row['empty_cells_with_heads']:
                    alignment.setdefault('issues',[]).append(dict(code='MEASURE_COUNT_REVIEW',**row))
            (folder / "source-alignment.json").write_text(json.dumps(alignment, ensure_ascii=False, indent=2), encoding="utf-8")
            (folder/'source-corrections.json').write_text(json.dumps(corrections,ensure_ascii=False,indent=2),encoding='utf-8')
            target.write_bytes(data)
            report = validate_musicxml(target, args.template)
            (folder / "validation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            write_review_csv(report, folder / "review-queue.csv", alignment.get("issues", []))
            overflow_positions = sorted({item['measure_index'] for item in report['issues']
                                         if item['code'] == 'MEASURE_OVERFLOW'})
            output = {"musicxml": str(target.relative_to(run)), "summary": report["summary"],
                      "measure_counts":str((folder/'measure-counts.json').relative_to(run)),
                      "overflow_measure_positions": overflow_positions,
                      "source_corrections": corrections,
                      "source_alignment": str((folder / "source-alignment.json").relative_to(run)),
                      "source_alignment_summary": {
                          "status": alignment.get("status"),
                          "aligned_rows": alignment.get("aligned_rows"),
                          "uncertain_rows": alignment.get("uncertain_rows"),
                          "issues": len(alignment.get("issues", [])),
                      }}
            manifest["outputs"].append(output)
            save()
            if len(exports) == 1:
                comparison = export_comparison(original, target, folder / "native-review", args, {**preparation,'measure_counts':counts})
                output["roundtrip"] = {"status": comparison["status"],
                                       "report_directory": str((folder / "native-review").relative_to(run)) if comparison["status"] != "disabled" else None,
                                       "may_claim_exact_match": False}
            elif getattr(args, "roundtrip", "off") != "off":
                output["roundtrip"] = {"status": "unassessed", "may_claim_exact_match": False,
                                       "reason": "多乐章请拆分原 PDF 后分别对照，避免将单一乐章与全曲错误比较。"}
                if getattr(args, "roundtrip", "off") == "required":
                    raise ValueError("多乐章原谱无法自动对齐；请按乐章拆分 PDF 后重新识别或分别复核。")
            save()
        if not manifest["outputs"]:
            raise ValueError("Audiveris 未产出有效 MusicXML/MXL。请查看 audiveris.log，并在 Audiveris 中校对 .omr。")
        # Check evidence against the union of movements; do not rewrite musical data.
        evidence = meter_review(preparation, [run / o["musicxml"] for o in manifest["outputs"]])
        (run / "source-review.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        lines = ["# 原谱证据复核", "", "按调号 → 拍号 → 音符 → 表情记号核对。review-queue.csv 按此顺序列出已发现的问题；同类问题按严重程度排序。", ""]
        lines += ["## 手写标记过滤", "",
                  f"- 从识别副本排除了 {preparation.get('excluded_annotations', 0)} 个独立 PDF 批注。原谱保留。",
                  "- 彩色笔迹仅在定位到五线谱且远离音乐符号的区域过滤。灰黑笔迹或贴近谱面的笔迹需人工核对。"]
        if colored_pages:
            cleaned = manifest['renderer'].get('colored_note_cleanup', [])
            lines.append("- 彩色笔迹候选页：" + "、".join(map(str, sorted(colored_pages))) +
                         "；实际过滤区域：" + str(sum(len(p['regions']) for p in cleaned)) +
                         "。详见 manifest.json；没有经过过滤的候选页请人工复核。")
        if manifest['engine_warnings']:
            lines += ["## 引擎警告", "", "引擎产出了文件，但日志包含警告；请检查原始 audiveris.log。"]
            lines.extend("- "+line for line in manifest['engine_warnings'][:40])
        lines += ["", "## 调号", ""]
        for output in manifest["outputs"]:
            for part in ET.parse(run / output['musicxml']).getroot().findall('{*}part'):
                keys = []
                for m in part.findall('{*}measure'):
                    for key in m.findall('{*}attributes/{*}key'):
                        fifths = key.findtext('{*}fifths')
                        value = '自定义调号'
                        if fifths is not None:
                            try:
                                count = int(fifths)
                                value = (str(abs(count))+(' 个升号' if count>0 else ' 个降号')) if count else '无升降号'
                            except ValueError:
                                value = '调号数值待核对'
                        keys.append('第 '+m.get('number','?')+' 小节 '+value)
                lines.append('- '+part.get('id','?')+' 工程调号记录：'+('，'.join(keys) if keys else '未显式标注')+'。请对照原谱升降号。')
        lines += ["", "## 拍号", ""]
        for item in evidence["meters"]:
            lines.append(f"- 第 {item['page']} 页，第 {item['staff']} 个谱表，x={item['x']:.1f} pt：{item['beats']}/{item['beat_type']}；{item['status']}。")
        if not evidence["meters"]:
            lines.append("未提取到可靠的成对拍号数字，请逐页检查原谱。")
        lines += ["", "## 音符与休止", "", "按小节核对音高、临时升降号、声部和时值。"]
        for item in evidence["multiple_rests"]:
            lines.append(f"- 第 {item['page']} 页，第 {item['staff']} 个谱表：连续休止 {item['count']} 小节。")
        if evidence["multiple_rests"]:
            state="一致" if evidence["rest_count_inventory_matches"] else "不一致，请核对缩略休止是否漏识或拆分"
            if any(len(group) > 1 for page in preparation.get('pages', []) for group in connected_systems(page)):
                lines.append("总谱中同一缩略休止可能印在多个谱表。可定位的共同区间见原生工程复核报告。")
            else:
                lines.append("原谱与导出的多小节休止数量清单："+state+"。")
        lines += ["", "## 表情记号", "", "核对力度、渐强渐弱与乐句连线在音符上的位置。"]
        for item in evidence["dynamics"]:
            state="导出未见此力度" if item["missing_in_exports"] else "导出含同值力度，仍需核对位置"
            lines.append(f"- 第 {item['page']} 页，第 {item['staff']} 个谱表：{item['text']}；{state}。")
        lines += ["", "## 可编辑工程与 PDF 对照", "",
                  "逐份检查 source-alignment.json（定位证据）、source-corrections.json（自动校订审计）和 validation.json（编辑结构检查）。",
                  "native-review/ 内的 PDF 由真正的 MuseScore 谱件重新导出；不是原 PDF 背景或拼图。始终标记为待校对。"]
        for output in manifest["outputs"]:
            result = output.get("roundtrip", {"status": "disabled"})
            counts=json.loads((run/output['measure_counts']).read_text(encoding='utf-8'))
            numbers='、'.join(str(p['logical']) for p in counts['project_parts'])
            lines.append(f"- 原谱按缩略展开的小节数：{counts['source_logical'] if counts['source_logical'] is not None else '待核对'}。工程各分部小节数：{numbers}。逐行对照见 measure-counts.json。")
            lines.append("- " + output["musicxml"] + "：原生对照状态 " + result["status"] + "；" + (result.get("report_directory") or result.get("reason") or "未生成对照"))
            alignment = json.loads((run / output["source_alignment"]).read_text(encoding="utf-8"))
            grouping = alignment.get('ensemble_grouping')
            if grouping and grouping['status'] == 'applied':
                lines.append(f"- 乐器分部从 {grouping['source_parts']} 个归并为 {grouping['linked_parts']} 个。"
                             f"已核对 {grouping['systems']} 个谱行的音符、休止、声部、时值及记号。")
            elif grouping:
                lines.append("- 乐器分部待复核：" + grouping['reason'])
            overflow = output.get('overflow_measure_positions', [])
            if overflow:
                locations = '、'.join(str(position) for position in overflow)
                lines.append(f"- 超拍仍待核对，按工程小节顺序定位至第 {locations} 小节。"
                             "各受影响分部见 review-queue.csv。")
            for correction in output.get('source_corrections', []):
                if correction['action'] == 'restore_ensemble_part_name':
                    lines.append(f"- {correction['part']} 的谱面标签确认为 {correction['name']}，"
                                 f"依据 {len(correction['margin_labels'])} 处左侧乐器名。")
                elif correction['action'] == 'restore_octave_shift':
                    lines.append(f"- {correction['part']} 第 {correction['staff']} 谱表，工程第 "
                                 f"{correction['start_index']} 至 {correction['end_index']} 小节恢复高八度线，"
                                 f"调整 {correction['raised_notes']} 个音符的播放音高。")
                elif correction['action'] == 'repair_false_multirest':
                    lines.append(f"- 第 {correction['page']} 页第 {correction['system']} 个谱行，"
                                 f"已校正工程第 {correction['measure_ordinal']} 小节误加的缩略休止。"
                                 f"核对了 {correction['staves_verified']} 个谱表的小节线。")
                elif correction['action'] == 'remove_courtesy_clef_note_error':
                    lines.append(f"- {correction['part']} 第 {correction['staff']} 谱表，工程第 "
                                 f"{correction['measure']} 小节已排除提示谱号误读的 "
                                 f"{correction['removed_notes']} 个音符。随后的谱号与音高仍需核对。")
            lines.append("  - 原谱位置对齐：" + str(alignment.get("status", "unassessed")) +
                         "；已对齐行数 " + str(alignment.get("aligned_rows", "未评估")) +
                         "；未确认行数 " + str(alignment.get("uncertain_rows", "未评估")) +
                         "；自动校订 " + str(len(output.get("source_corrections", []))) + " 项。")
            if alignment.get("reason"):
                lines.append("  - " + str(alignment["reason"]))
            for issue in sorted(alignment.get("issues", []), key=lambda item: review_stage(item["code"])):
                lines.append("  - 原第 " + str(issue.get("page", "?")) + " 页，第 " +
                             str(issue.get("staff", "?")) + " 谱行，识别小节 " +
                             str(issue.get("measure", "?")) + "：" + str(issue.get("code", "REVIEW")) +
                             "。详见 source-alignment.json。")
        (run / "source-review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        manifest["source_review"] = "source-review.md"
        manifest["status"] = "needs_review"
    except (Exception, KeyboardInterrupt) as exc:
        manifest["status"] = "cancelled" if isinstance(exc, KeyboardInterrupt) else "failed"
        manifest["error"] = str(exc) or "用户取消"
        save()
        raise
    save()
    print(json.dumps({"run": str(run), "status": manifest["status"], "outputs": manifest["outputs"]}, ensure_ascii=False, indent=2))
    if args.reveal:
        reveal_folder(deliver)
    return 0


def validate(args) -> int:
    with tempfile.TemporaryDirectory() as temp:
        xml = Path(temp) / "score.musicxml"
        xml.write_bytes(musicxml_bytes(args.musicxml))
        report = validate_musicxml(xml, args.template)
    report["source"] = str(args.musicxml.resolve())
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        write_review_csv(report, args.report.with_name("review-queue.csv"))
    print(json.dumps(report["summary"], ensure_ascii=False))
    return 1 if report["summary"]["errors"] else 0


def musescore_import(args) -> int:
    source, output = args.musicxml.resolve(), args.output.resolve()
    if output.exists():
        raise ValueError("目标文件已存在；请选择新文件名，避免覆盖校订工程。")
    executable = args.musescore or find_musescore()
    if not executable:
        raise ValueError("未找到 MuseScore 4，请使用 --musescore 指定。")
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([executable, "-o", str(output), str(source)], check=True, timeout=180)
    print(json.dumps({"musicxml": str(source), "mscz": str(output)}, ensure_ascii=False))
    return 0


def compare(args) -> int:
    """Recheck an edited native score against its original PDF, without modifying either."""
    pdf, score = args.pdf.resolve(), args.score.resolve()
    if not pdf.is_file() or pdf.suffix.lower() != ".pdf":
        raise ValueError("请选择存在的原始 PDF。")
    if not score.is_file() or score.suffix.lower() not in {".mscz", ".mscx", ".musicxml", ".xml"}:
        raise ValueError("请选择已编辑的 .mscz/.mscx 或 MusicXML 文件。")
    if pdf.stat().st_size > 100 * 1024 * 1024:
        raise ValueError("原 PDF 超过 100 MB，请先按乐章拆分。")
    with pdf.open("rb") as stream:
        if b"%PDF-" not in stream.read(1024):
            raise ValueError("文件内容不是 PDF。")
    args.output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="recheck-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-", dir=args.output.resolve()))
    original = run / "source.pdf"
    shutil.copy2(pdf, original)
    args.roundtrip = "required"
    print("本地原谱复核目录：" + str(run), flush=True)
    report = export_comparison(original, score, run / "native-review", args, None)
    print(json.dumps({"run": str(run), "status": report["status"], "report": str(run / "native-review" / "consistency.md")}, ensure_ascii=False, indent=2))
    if args.reveal:
        reveal_folder(run / "native-review")
    return 0


def reveal_folder(folder):
    if os.name == "nt":
        os.startfile(str(folder))
    elif sys.platform == "darwin":
        subprocess.run(["open", str(folder)], check=True)


def positive(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("必须大于 0")
    return number


def main() -> None:
    parser = argparse.ArgumentParser(prog="ethnic-omr", description="本地 PDF 五线谱→MusicXML→MuseScore 校对")
    sub = parser.add_subparsers(required=True)
    cv = sub.add_parser("convert", help="本地识别 PDF 并生成复核报告")
    cv.add_argument("pdf", type=Path); cv.add_argument("--output", type=Path, default=Path("runs"))
    cv.add_argument("--dpi", type=int, choices=range(150, 601), default=400, metavar="150..600")
    cv.add_argument('--renderer',choices=('auto','native','poppler'),default='auto',help='auto 在检测到 PDF 字体封装风险时使用 Poppler 页图')
    cv.add_argument('--recognition-dpi',type=int,choices=range(200,451),default=300,metavar='200..450')
    cv.add_argument("--preprocess", choices=("auto", "off", "required"), default="auto", help="向量 PDF 小节线增强；auto 缺依赖时保留诊断并用原谱，required 失败即停止")
    cv.add_argument("--render-pages", action="store_true", help="额外用 Poppler 导出预览页图；不改变 Audiveris 输入")
    cv.add_argument("--omr-command"); cv.add_argument("--timeout", type=positive, default=1800)
    cv.add_argument("--reveal", action="store_true", help="完成后打开结果文件夹")
    cv.add_argument("--template", type=Path, help="可选乐器别名表；默认按原谱分部识别"); cv.set_defaults(func=convert)
    cv.add_argument("--measure-retry",choices=("auto","off"),default="auto",help="原谱显示漏小节或有音小节被留空时，以另一分辨率在本机复读一次")
    cv.add_argument("--roundtrip", choices=("auto", "off", "required"), default="auto",
                    help="自动生成 MuseScore 可编辑工程和 PDF 对照；required 在导出失败时停止")
    cv.add_argument("--musescore", help="MuseScore 4 可执行文件路径")
    cv.add_argument("--roundtrip-timeout", type=positive, default=300, help="每一原生导出步骤超时秒数")
    dr = sub.add_parser("doctor", help="检测本地识别引擎是否可运行")
    dr.add_argument("--omr-command"); dr.set_defaults(func=doctor)
    va = sub.add_parser("validate", help="校验 MusicXML 或压缩 MXL")
    va.add_argument("musicxml", type=Path); va.add_argument("--template", type=Path, help="可选乐器别名表；默认按原谱分部识别")
    va.add_argument("--report", type=Path); va.set_defaults(func=validate)
    mi = sub.add_parser("musescore-import", help="将人工复核后的 MusicXML 转为新 .mscz")
    mi.add_argument("musicxml", type=Path); mi.add_argument("--output", type=Path, required=True)
    mi.add_argument("--musescore"); mi.set_defaults(func=musescore_import)
    cp = sub.add_parser("compare", help="复核校订后的 MuseScore 工程与原 PDF（不重扫）")
    cp.add_argument("pdf", type=Path); cp.add_argument("score", type=Path)
    cp.add_argument("--output", type=Path, default=Path("runs"))
    cp.add_argument("--musescore"); cp.add_argument("--roundtrip-timeout", type=positive, default=300)
    cp.add_argument("--reveal", action="store_true"); cp.set_defaults(func=compare)
    args = parser.parse_args()
    try:
        code = args.func(args)
    except KeyboardInterrupt:
        print("已取消；已生成的日志与中间文件保留在本地。", file=sys.stderr); code = 130
    except (OSError, ValueError, RuntimeError, KeyError, ET.ParseError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        print("处理失败：" + str(exc), file=sys.stderr); code = 2
    raise SystemExit(code)


if __name__ == "__main__":
    main()
