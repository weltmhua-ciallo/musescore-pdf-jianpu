const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const {xml2js} = require('xml-js');
// Minimal XML DOM adapter for exercising the actual conversion functions without a browser.
class X {
 constructor(n){this.tagName=n.name;this.attrs=n.attributes||{};this.children=(n.elements||[]).filter(x=>x.type==='element').map(x=>new X(x));this.textContent=(n.elements||[]).map(x=>x.text|| (x.type==='element'?new X(x).textContent:'')).join('');this.id=this.attrs.id}
 getAttribute(k){return this.attrs[k]??null}
 querySelector(s){return this.querySelectorAll(s)[0]||null}
 querySelectorAll(s){s=s.replace(/^:scope\s*>\s*/,'>');const tokens=s.replace(/>/g,' > ').trim().split(/\s+/);let current=[this],direct=false;
  const desc=n=>n.children.flatMap(x=>[x,...desc(x)]);
  for(const t of tokens){if(t==='>'){direct=true;continue}const m=/^([^\[]+)(?:\[([^=]+)="([^"]+)"\])?$/.exec(t);current=current.flatMap(n=>(direct?n.children:desc(n)).filter(x=>x.tagName===m[1]&&(!m[2]||x.attrs[m[2]]===m[3])));direct=false}return current}
}
const root = require('node:path').resolve(__dirname, '..');
const html=fs.readFileSync(root+'/workbench.html','utf8');
const code=html.match(/<script>\n([\s\S]*?)<\/script>/)[1].split("let xml='',score,selected;")[0];
const controls={tonic:{value:'auto'},shift:{value:0},sounding:{value:'written'}};
const context={document:{getElementById:id=>controls[id]},DOMParser:class{parseFromString(s){return new X(xml2js(s))}}};
vm.createContext(context);vm.runInContext(code+';globalThis.api={parse,number,eventHTML,midi,visibleLanes,dynamicsHTML,reviewScore,padDisplayLanes,meterDuration};',context);
const {parse,number,eventHTML}=context.api, score=parse(fs.readFileSync(root+'/example.musicxml','utf8'));
assert.equal(score.lanes.length,2);assert.equal(score.lanes[0].measures.length,4);
assert.equal(score.lanes[0].measures[0].events[3].duration,1.5);
assert.equal(score.lanes[0].measures[0].events[3].dots,1);
assert.equal(score.lanes[0].measures[1].events[2].pitches.length,2);
assert.equal(score.lanes[0].measures[2].key,1);assert.equal(score.lanes[0].measures[2].time,'3/4');
assert.equal(score.lanes[0].measures[3].events[0].tuplet,'3');
assert.match(number({step:'C',alter:0,octave:5},0,0),/class="high"/);
assert.match(number({step:'B',alter:0,octave:3},0,0),/class="low"/);
assert.match(number({step:'F',alter:1,octave:4},0,0),/class="accidental">♯<\/span><span class="pitch">4/);
assert.doesNotMatch(number({step:'F',alter:1,octave:4},1,0),/♯/);
controls.shift.value=2;assert.match(number({step:'C',alter:0,octave:4},0,0),/>1/);
controls.tonic.value='C';assert.match(number({step:'C',alter:0,octave:4},0,0),/>2/);
controls.shift.value=0;controls.tonic.value='auto';
assert.match(eventHTML(score.lanes[0].measures[0].events[1],score.lanes[0].measures[0]),/beam1/);
assert.match(eventHTML({...score.lanes[0].measures[0].events[0],duration:3,type:'half',dots:1},score.lanes[0].measures[0]),/<span>−<\/span><span>−<\/span>/);
assert.match(number({step:'C',alter:0,octave:6},0,0),/<span>·<\/span><span>·<\/span>/);
const enriched=fs.readFileSync(root+'/example.musicxml','utf8').replace('<note>','<direction><direction-type><words>Moderato</words><dynamics><mp/></dynamics></direction-type></direction><note>');
const marked=parse(enriched);assert.equal(marked.lanes[0].measures[0].directions[0].dynamic,'mp');assert.equal(marked.lanes[0].measures[0].directions[0].words,'Moderato');
new vm.Script(html.match(/<script>\n([\s\S]*?)<\/script>/)[1]);console.log('PASS: XML import, voices, chords, dots, key/time changes, tuplets, octave marks, accidentals, transpose, duration display, complete script syntax.');
const layoutCode=html.slice(html.indexOf('function measureEventsHTML'),html.indexOf('function render(){'));
vm.runInContext(layoutCode+';globalThis.layout={systemBreaks,measureEventsHTML,restDisplayLanes,fullRest};',context);
const dense={events:Array.from({length:16},()=>({duration:.25,dots:0}))};const lane={measures:Array.from({length:20},()=>dense)};
const small=context.layout.systemBreaks([lane],20,0,21,3),large=context.layout.systemBreaks([lane],20,0,32,3);
assert.equal(small[0][0],0);assert.equal(small.at(-1)[1],20);assert.ok(large.length>=small.length);small.slice(1).forEach((r,i)=>assert.equal(r[0],small[i][1]));
assert.equal(context.layout.systemBreaks([lane],20,4,21,3).length,5);
console.log('PASS: density-aware wrapping, contiguous measure coverage, fixed-bar mode, larger-font wrapping.');
const spaced=Array.from({length:9},(_,i)=>({events:Array.from({length:i===4?1:8},()=>({duration:i===4?4:.5})),newSystem:i===5}));
const balanced=context.layout.systemBreaks([{measures:spaced}],9,0,21,3,true);
assert.ok(balanced.every(r=>r[1]-r[0]>=2),'small orphan before source break is merged or rebalanced');
assert.deepEqual(JSON.parse(JSON.stringify(balanced.flatMap(([a,b])=>Array.from({length:b-a},(_,i)=>a+i)))),Array.from({length:9},(_,i)=>i));
const tail={measures:Array.from({length:9},()=>({events:[{duration:1}]}))};
assert.ok(context.layout.systemBreaks([tail],9,0,21,3).every(r=>r[1]-r[0]>=2),'eight-plus-one tail is balanced');
assert.equal(context.layout.systemBreaks([tail],9,1,21,3).length,9,'explicit one-bar mode is respected');
assert.equal(context.layout.systemBreaks([{measures:[{events:Array.from({length:80},()=>({duration:.25}))},{events:[{duration:1}]}]}],2,0,21,3).length,2,'oversized measure is not forced into overflowing combination');
console.log('PASS: orphan merge/rebalance, complete ordering, tail balancing, explicit one-bar mode, oversized-bar protection.');
const beamCode=html.slice(html.indexOf('function beamSegments'),html.indexOf('function engrave('));
vm.runInContext(beamCode+';globalThis.beamSegments=beamSegments;',context);
const note=(left,right,under,beams=[])=>({left,right,bottom:30,under,beams});
let segments=context.beamSegments([note(0,10,2,[{level:1,type:'begin'}]),note(20,30,2,[{level:1,type:'end'}])],3);
assert.equal(segments.length,3,'one shared primary beam and two secondary beams');
assert.equal(segments[0].x1,0);assert.equal(segments[0].x2,30,'beam spans glyph edges');
assert.equal(segments[1].y,35,'secondary beam sits below primary');
segments=context.beamSegments([note(0,10,4)],3);assert.equal(segments.length,4,'64th note retains four lines');
segments=context.beamSegments([note(0,10,1,[{level:1,type:'begin'}]),note(20,30,0)],3);assert.equal(segments.length,1,'incomplete group falls back to individual underline');
console.log('PASS: rhythm line geometry, no duplicate primary lines, four-level notation, incomplete-group fallback.');
const regression=parse(fs.readFileSync(root+'/chord-layout.musicxml','utf8'));
assert.equal(regression.title,'和弦与隐藏谱表检查');assert.equal(regression.composer,'独立测试示例');
assert.equal(context.api.visibleLanes(regression.lanes,'all').length,1);assert.equal(context.api.visibleLanes(regression.lanes,'allIncludingHidden').length,2);
assert.ok(regression.lanes[1].measures.every(m=>m.hidden),'hidden staff persists after first measure');
const chord=regression.lanes[0].measures[1].events[0],chordHTML=eventHTML(chord,regression.lanes[0].measures[1]);
assert.equal((chordHTML.match(/class="extension"><span>−<\/span><span>−<\/span><span>−<\/span>/g)||[]).length,3,'each chord tone owns its whole-note duration');
assert.equal((chordHTML.match(/class="tone"/g)||[]).length,3);
assert.equal(chord.ties.filter(t=>t.start).length,1);assert.equal(chord.ties.find(t=>t.start).pitch,'G:0:4','upper chord tone tie is preserved');
assert.equal(regression.lanes[0].measures[2].events[0].ties.filter(t=>t.stop).length,1);
assert.equal(eventHTML({...chord,hidden:true},regression.lanes[0].measures[1]),'','invisible notes are not cue notes');
const sourceRows=context.layout.systemBreaks([regression.lanes[0]],4,0,21,3,true);assert.equal(sourceRows[0][1],2,'respect explicit source system break');
console.log('PASS: printed credits, hidden-staff persistence, visible-only default, per-tone duration and ties, invisible notes, source line breaks.');
const base=score.lanes[0].measures[0].events[0],m=score.lanes[0].measures[0];
const even=context.layout.measureEventsHTML({...m,events:[0,1,2,3].map((_,i)=>({...base,id:900+i,duration:1,type:'quarter',dots:0,onset:i}))});
assert.match(even,/grid-template-columns:minmax\(min-content,1fr\) minmax\(min-content,1fr\) minmax\(min-content,1fr\) minmax\(min-content,1fr\)/,'four equal notes occupy four equal tracks');
const mixed=context.layout.measureEventsHTML({...m,events:[{...base,id:910,duration:2,type:'half',dots:0},{...base,id:911,duration:1,type:'quarter',dots:0},{...base,id:912,duration:1,type:'quarter',dots:0}]});
assert.match(mixed,/grid-template-columns:minmax\(min-content,2fr\) minmax\(min-content,1fr\) minmax\(min-content,1fr\)/,'half note and its dash share twice the space of a quarter');
assert.match(mixed,/--rhythm-cells:2/);assert.match(chordHTML,/--rhythm-cells:4/,'each whole chord tone has four equal cells');
assert.equal((chordHTML.match(/<span>−<\/span>/g)||[]).length,9,'all nine chord extension marks remain separate');
assert.doesNotMatch(mixed,/beatgroup/,'original beam groups must not compress rhythmic distribution');
console.log('PASS: equal quarter spacing, mixed durations, separate extension cells, chord beat alignment and unclumped beam groups.');
const dynamicsSource=fs.readFileSync(root+'/example.musicxml','utf8').replace('<note>',`<direction><direction-type><dynamics><sf/><mp/></dynamics></direction-type><offset>12</offset><voice>1</voice></direction><direction><direction-type><dynamics><other-dynamics>p subito</other-dynamics></dynamics></direction-type></direction><direction print-object="no"><direction-type><dynamics><fff/></dynamics></direction-type></direction><direction><direction-type><wedge type="crescendo" number="2"/></direction-type></direction><note>`).replace('<type>quarter</type><lyric>', '<type>quarter</type><notations><dynamics><fp/></dynamics></notations><lyric>');
const dynamicsScore=parse(dynamicsSource),dynamics=dynamicsScore.lanes[0].measures[0].directions;
assert.ok(dynamics.some(d=>d.dynamic==='sfmp'&&d.onset===1&&d.voice==='1'));
assert.ok(dynamics.some(d=>d.dynamic==='p subito'));assert.ok(dynamics.some(d=>d.dynamic==='fp'&&d.onset===0));assert.ok(!dynamics.some(d=>d.dynamic==='fff'));
assert.equal(dynamicsScore.lanes[1].measures[0].directions.some(d=>d.dynamic==='sfmp'),false,'explicit voice must not leak into the late-created second voice');
assert.ok(dynamics.some(d=>d.wedges?.some(w=>w.type==='crescendo'&&w.number==='2')));
assert.match(context.api.dynamicsHTML(dynamicsScore.lanes[0].measures[0]),/data-onset="1"[^>]*>sfmp<\/span>/);
const geometry=html.slice(html.indexOf('function timeAnchor'),html.indexOf('function alignSystem'));
vm.runInContext(geometry+';globalThis.dynamicGeometry={timeAnchor,packDynamicRow,cutWedgeSpan,wedgeSpans};',context);
const dg=context.dynamicGeometry;
assert.equal(dg.timeAnchor([{onset:0,duration:4,left:0,right:200,head:25}],2,200),125,'mid-whole-note dynamic aligns with its third beat');
assert.equal(dg.timeAnchor([{onset:0,duration:4,left:0,right:200,head:25}],4,200),200);
const labels=dg.packDynamicRow([{x:10,width:20},{x:15,width:20},{x:90,width:20}],100);
assert.ok(labels.every(p=>p.left>=0&&p.left+p.width<=100));labels.slice(1).forEach((p,i)=>assert.ok(p.left>=labels[i].left+labels[i].width+4.99,'one-row labels remain separated'));
const denseLabels=dg.packDynamicRow(Array.from({length:12},(_,i)=>({x:i*8,width:20})),100);
assert.ok(denseLabels.every(p=>p.scale<1&&p.left>=-1e-6&&p.left+p.width<=100+1e-6));
const pieces=dg.cutWedgeSpan({start:0,end:100},[{left:0,right:20},{left:45,right:55},{left:80,right:100}]);
assert.equal(pieces.length,2);assert.equal(pieces[0].start,25);assert.equal(pieces[0].end,40);assert.equal(pieces[1].start,60);assert.equal(pieces[1].end,75);
const wedges=dg.wedgeSpans([{type:'crescendo',number:'1',x:10},{type:'continue',number:'1',x:100},{type:'stop',number:'1',x:250},{type:'diminuendo',number:'2',x:260},{type:'stop',number:'2',x:350},{type:'stop',number:'3',x:360}]);
assert.equal(wedges.spans.length,2);assert.equal(wedges.spans[0].type,'crescendo');assert.equal(wedges.spans[1].type,'diminuendo');assert.equal(wedges.unmatched,1);
console.log('PASS: compound/custom/note dynamics, offsets, voice isolation, hidden symbols, beat anchoring, single-row label spacing, dense labels, wedge gaps around text, wedge direction and start/stop matching.');
const restMeasure=i=>({index:i,number:String(i+1),time:'4/4',key:0,trans:0,directions:[],events:[{id:2000+i,pitches:[],onset:0,duration:4,type:'whole',slurs:[]}]});
const restLane={id:'rest',measures:Array.from({length:10},(_,i)=>restMeasure(i))};
const compact=context.layout.restDisplayLanes([restLane],true)[0];
assert.equal(compact.measures.length,1);assert.equal(compact.measures[0].restCount,10);assert.equal(compact.measures[0].restEnd,'10');assert.equal(restLane.measures.length,10);
assert.match(context.layout.measureEventsHTML(compact.measures[0]),/\[1–10\]/);
assert.equal(context.layout.restDisplayLanes([restLane],false)[0].measures.length,10);
const changed={...restLane,measures:restLane.measures.map(m=>({...m,key:m.index>=5?1:0}))};assert.equal(context.layout.restDisplayLanes([changed],true)[0].measures.length,2);
const annotated={...restLane,measures:restLane.measures.map(m=>m.index===4?{...m,restBarrier:true}:m)};assert.equal(context.layout.restDisplayLanes([annotated],true)[0].measures.length,3);
const sounding={...restLane,id:'notes',measures:restLane.measures.map(m=>({...m,events:[{...m.events[0],pitches:[{step:'C',alter:0,octave:4}]}]}))};assert.equal(context.layout.restDisplayLanes([restLane,sounding],true)[0].measures.length,10);
assert.equal(context.layout.fullRest({...restMeasure(0),events:[]}),false);assert.equal(context.layout.fullRest({...restMeasure(0),events:[{...restMeasure(0).events[0],duration:3}]}),false);
const wedged={...restLane,measures:restLane.measures.map(m=>({...m,directions:m.index===0?[{wedges:[{type:'crescendo',number:'1'}]}]:m.index===9?[{wedges:[{type:'stop',number:'1'}]}]:[]}))};assert.equal(context.layout.restDisplayLanes([wedged],true)[0].measures.length,10);
console.log('PASS: multimeasure rest count/range, reversible display, key changes, annotations, sounding voices, empty/incomplete bars and active hairpins.');
// Local structural checks are independent of source visibility and never mutate music.
const review=context.api.reviewScore;
const fixture={title:'Independent review fixture',lanes:[{id:'P1:1:1',name:'Voice 1',measures:[{
 index:0,number:'A',sourcePage:2,time:'4/4',
 events:[{id:1,pitches:[{step:'C',alter:0,octave:4}],onset:0,duration:4,ties:[{pitch:'C:0:4',start:true,stop:false}],slurs:[{type:'start',number:'1'}]}],
 directions:[{wedges:[{type:'crescendo',number:'1'}]}]
}]}]};
let findings=review(fixture);assert.deepEqual(Array.from(findings,x=>x.code).sort(),['SLUR_START','TIE_START','WEDGE_START']);
assert.ok(findings.every(x=>x.measureNumber==='A'&&x.sourcePage===2&&x.lane==='P1:1:1'));
const beforeReview=JSON.stringify(fixture);review(fixture);assert.equal(JSON.stringify(fixture),beforeReview);
const finish={index:1,number:'B',time:'4/4',events:[{id:2,pitches:[{step:'C',alter:0,octave:4}],onset:0,duration:4,ties:[{pitch:'C:0:4',stop:true,start:false}],slurs:[{type:'stop',number:'1'}]}],directions:[{wedges:[{type:'stop',number:'1'}]}]};
fixture.lanes[0].measures.push(finish);assert.equal(review(fixture).length,0,'cross-measure matching preserved');
finish.events[0].duration=5;assert.ok(review(fixture).some(x=>x.code==='OVERFULL'));finish.events[0].duration=4;
finish.events.push({id:3,pitches:[],onset:3,duration:1});assert.ok(review(fixture).some(x=>x.code==='VOICE_OVERLAP'));finish.events.pop();
finish.events[0].pitches=[];assert.ok(review(fixture).some(x=>x.code==='STALE_TIE'));finish.events[0].pitches=[{step:'C',alter:0,octave:4}];
fixture.lanes.push({id:'P2:1:1',name:'Voice 2',measures:[{index:0,number:'1',time:'4/4',events:[{id:4,pitches:[],duration:4,onset:0}]}]});
assert.ok(review(fixture).some(x=>x.code==='MEASURE_COUNT'));const padded=context.api.padDisplayLanes(fixture.lanes);assert.equal(padded[1].measures.length,2);assert.ok(padded[1].measures[1].missing);assert.equal(fixture.lanes[1].measures.length,1);
assert.match(context.layout.measureEventsHTML(padded[1].measures[1]),/缺少小节数据/);
assert.equal(context.api.meterDuration('3+2/8'),2.5);assert.equal(context.api.meterDuration('free'),null);
const sparse={lanes:[{id:'v',name:'sparse',measures:[{index:0,number:'0',time:'4/4',implicit:true,events:[{onset:2,duration:1,pitches:[]}]}]}]};assert.equal(review(sparse).length,0,'sparse voices and pickups are not fabricated into missing notes');
const graceFixture=JSON.parse(JSON.stringify(sparse));graceFixture.lanes[0].measures[0].events=[{onset:0,duration:0,grace:true,pitches:[],slurs:[{type:'start',number:'1'}]},{onset:0,duration:1,pitches:[],slurs:[{type:'stop',number:'1'}]}];assert.equal(review(graceFixture).length,0,'grace slurs are not lost');
const measured={available:500,widths:[230,230,230,230]};
assert.deepEqual(JSON.parse(JSON.stringify(context.layout.systemBreaks([lane],4,4,21,3,false,measured))),[[0,2],[2,4]],'actual glyph widths constrain fixed bar count');
assert.deepEqual(JSON.parse(JSON.stringify(context.layout.systemBreaks([lane],4,0,21,3,false,{available:500,widths:[100,100,100,100]}))),[[0,4]],'same note counts can pack differently with measured width');
assert.equal(context.layout.systemBreaks([lane],4,1,21,3,false,measured).length,4,'explicit one bar setting retained');
const pagesXml=fs.readFileSync(root+'/example.musicxml','utf8').replace('<measure number="2">','<measure number="2"><print new-page="yes"/>');
const sourcePaged=parse(pagesXml);assert.equal(sourcePaged.lanes[0].measures[1].sourcePage,2);assert.equal(sourcePaged.lanes[0].measures[2].sourcePage,2);
console.log('PASS: non-mutating localized review, tie/slur/wedge endpoints, grace slurs, missing data placeholders, pickup/sparse-voice safety, actual-width wrapping, source page tracking.');
// Exercise the actual measurement pass with supplied DOM geometry, not a visual renderer.
{
let probeRemoved=0,geometry=[70,300,80,120],available=500;
controls.size={value:21};controls.measureNumbers={value:'system'};
const originalGet=context.document.getElementById;
context.document.getElementById=id=>id==='pages'?{append(){}}:originalGet(id);
context.document.createElement=()=>({className:'',children:[],style:{},dataset:{},setAttribute(){},append(node){this.children.push(node)},remove(){probeRemoved++},getBoundingClientRect(){return {width:this.className==='line'?available:geometry.shift()}}});
vm.runInContext('globalThis.measureLayout=measureLayout',context);
const measuredLanes=[{measures:[m,m]},{measures:[m,m]}];
const widthsMeasured=context.measureLayout(measuredLanes,2);
assert.equal(widthsMeasured.available,500);assert.equal(widthsMeasured.widths[1],304);assert.ok(widthsMeasured.widths[0]>=84);assert.equal(probeRemoved,1);
available=0;geometry=[70,300,80,120];assert.equal(context.measureLayout(measuredLanes,2),null);assert.equal(probeRemoved,2,'hidden probe is always removed');
console.log('PASS: actual width-probe lifecycle, content-box budget, maximum width across voices, cleanup and unavailable-layout fallback (synthetic DOM geometry).');

}
// 1.6: OMR-facing import must preserve uncertainties and source rest declarations.
{
const fixture=(attributes,body)=>`<score-partwise><part-list><score-part id="P1"><part-name>Independent fixture</part-name></score-part></part-list><part id="P1"><measure number="1"><attributes><divisions>4</divisions>${attributes}</attributes>${body}</measure></part></score-partwise>`;
const rest='<note><rest measure="yes"/><duration>16</duration><voice>1</voice><type>whole</type></note>';
const missing=parse(fixture('',rest));assert.equal(missing.lanes[0].measures[0].time,'?/?');assert.ok(context.api.reviewScore(missing).some(i=>i.code==='UNKNOWN_METER'));
assert.equal(context.layout.fullRest(missing.lanes[0].measures[0]),false);
const additive=parse(fixture('<time><beats>3</beats><beat-type>8</beat-type><beats>2</beats><beat-type>8</beat-type></time>',rest));
assert.equal(additive.lanes[0].measures[0].time,'3+2/8');
const mixedMeter=parse(fixture('<time><beats>3</beats><beat-type>8</beat-type><beats>2</beats><beat-type>4</beat-type></time>',rest));assert.equal(mixedMeter.lanes[0].measures[0].time,'?/?');
const tempo=parse(fixture('<time><beats>4</beats><beat-type>4</beat-type></time>','<direction><direction-type><metronome><beat-unit>quarter</beat-unit><beat-unit-dot/><per-minute>72</per-minute></metronome></direction-type></direction>'+rest));assert.equal(tempo.lanes[0].measures[0].directions[0].tempo,'quarter· = 72');
const shortRun=parse(fixture('<time><beats>4</beats><beat-type>4</beat-type></time><measure-style><multiple-rest>13</multiple-rest></measure-style>',rest));assert.equal(shortRun.lanes[0].measures.length,1);assert.equal(shortRun.lanes[0].measures[0].sourceRestCount,13);assert.ok(context.api.reviewScore(shortRun).some(i=>i.code==='MULTI_REST_SOURCE'));
const completeXml=fixture('<time><beats>4</beats><beat-type>4</beat-type></time><measure-style><multiple-rest>2</multiple-rest></measure-style>',rest).replace('</part></score-partwise>','<measure number="2">'+rest+'</measure></part></score-partwise>');
const complete=parse(completeXml);assert.ok(!context.api.reviewScore(complete).some(i=>i.code==='MULTI_REST_SOURCE'));assert.equal(context.layout.restDisplayLanes(complete.lanes,true)[0].measures[0].restCount,2);
const interrupted=parse(completeXml.replace('<measure number="2">'+rest,'<measure number="2">'+rest.replace('<rest measure="yes"/>','<pitch><step>C</step><octave>4</octave></pitch>')));assert.ok(context.api.reviewScore(interrupted).some(i=>i.code==='MULTI_REST_SOURCE'));
console.log('PASS: missing-meter uncertainty, additive/mixed meters, dotted tempo, source multi-rest diagnostics, no invented measures, valid rest grouping and interrupted runs.');
}
{
const rest=(i)=>({index:i,number:String(i+1),key:0,time:'4/4',directions:[],events:[{id:8000+i,pitches:[],onset:0,duration:4,slurs:[]}]});
const primary={id:'P1:1:1',measures:[rest(0),rest(1),rest(2)]},sparse={id:'P1:1:2',measures:primary.measures.map(m=>({...m,events:[]}))};
assert.equal(context.layout.restDisplayLanes([primary,sparse],true)[0].measures[0].restCount,3,'same-staff silent sparse lane does not block compression');
assert.equal(context.layout.restDisplayLanes([sparse],true)[0].measures.length,3,'empty lane alone never proves a rest');
const different={...sparse,id:'P2:1:2'};assert.equal(context.layout.restDisplayLanes([primary,different],true)[0].measures.length,3,'different part is not inferred silent');
const before=JSON.stringify([primary,sparse]);primary.measures[0].sourceRestCount=3;assert.ok(!context.api.reviewScore({lanes:[primary,sparse]}).some(i=>i.code==='MULTI_REST_SOURCE'));
sparse.measures[1].events=[{id:9000,pitches:[{step:'C',alter:0,octave:4}],duration:1,onset:0}];assert.equal(context.api.reviewScore({lanes:[primary,sparse]}).filter(i=>i.code==='MULTI_REST_SOURCE').length,1,'sounding secondary voice blocks and reports once per staff');
assert.equal(context.layout.restDisplayLanes([primary,sparse],true)[0].measures.length,3);
console.log('PASS: sparse same-staff rest compression, independent-part safety, source rest checks across voices and one diagnostic per staff.');
}
{
vm.runInContext(';globalThis.systemLanes=systemLanes;globalThis.emptyVoiceHTML=emptyVoiceHTML;',context);
const bars=Array.from({length:12},(_,i)=>({index:i,number:String(i+1),directions:[{voice:'',dynamic:'f',tempo:'quarter = 120'}],events:[]}));
const lead={id:'P1:1:1',voice:'1',measures:bars.map(m=>({...m,events:[{id:100+m.index,pitches:[{step:'C',octave:4,alter:0}],duration:1,onset:0}]}))};
const extra={id:'P1:1:2',voice:'2',measures:bars.map(m=>m.index===9?{...m,events:[{id:200,pitches:[{step:'E',octave:4,alter:0}],duration:1,onset:0}]}:m)};
const before=JSON.stringify([lead,extra]);assert.equal(context.systemLanes([lead,extra],0,8,'all').length,1,'empty second voice and its inherited common markings create no row');
assert.equal(context.systemLanes([lead,extra],8,12,'all').length,2,'later real secondary notes are retained');
assert.equal(context.systemLanes([extra],0,8,extra.id).length,1,'explicit individual voice retains inspection gaps');
assert.equal(JSON.stringify([lead,extra]),before,'no events or source metadata deleted');
const missing={...extra,measures:extra.measures.map((m,i)=>i===1?{...m,missing:true}:m)};assert.equal(context.systemLanes([lead,missing],0,8,'all').length,2,'real missing data is never hidden');
const marked={...extra,measures:extra.measures.map((m,i)=>i===1?{...m,directions:[{voice:'2',dynamic:'mp'}]}:m)};assert.equal(context.systemLanes([lead,marked],0,8,'all').length,2,'explicit secondary-voice marking is retained');
assert.doesNotMatch(context.emptyVoiceHTML(),/无音符|continuation/);
console.log('PASS: system-level sparse voice filtering, no shared-header duplication, retained later notes, explicit voice inspection, real missing data and voice-specific directions.');
}

// Exercise the grouping data used by both measuring and drawing.
{
 const planFor=(measures)=>context.rhythmPlan({lanes:[{measures}]});
 const note=(id,onset,more={})=>({id,onset,duration:1/3,type:'eighth',pitches:[{}],tuplet:'3',normalNotes:'2',...more});
 const bar=(events,time='4/4')=>({time,events});
 const events=Array.from({length:6},(_,i)=>note(i+1,i/3,i===1?{pitches:[]}:{}));
 const plan=planFor([bar(events)]);
 assert.equal(plan.members.get(1)[0].last,3);
 assert.equal(plan.members.get(4)[0].last,6);
 assert.equal(plan.members.get(2)[0],plan.members.get(1)[0]);
 assert.notEqual(plan.autoBeams.get(3)[0].group,plan.autoBeams.get(4)[0].group);
 assert.equal(planFor([bar(events.slice(0,2))]).uncertain.size,2);
 const spaced=events.slice(0,3).map((e,i)=>({...e,onset:e.onset+(i?1:0)}));
 assert.equal(planFor([bar(spaced)]).members.size,0);
 const beam=plan.autoBeams.get(2);
 const clipped=context.beamSegments([{left:1,right:3,bottom:21,under:1,beams:beam},{left:6,right:9,bottom:21,under:1,beams:plan.autoBeams.get(3)}],3);
 assert.equal(clipped.length,1);assert.equal(clipped[0].x2,9);
 const normal=Array.from({length:6},(_,i)=>note(i,i/2,{tuplet:'',duration:.5}));
 const compound=planFor([bar(normal,'6/8')]);
 assert.equal(compound.autoBeams.get(0)[0].group,compound.autoBeams.get(2)[0].group);
 assert.notEqual(compound.autoBeams.get(2)[0].group,compound.autoBeams.get(3)[0].group);
 const mark=(type,number,count)=>({type,number,count});
 const nested=[note(10,0,{tupletMarks:[mark('start','1','5')]}),note(11,1/3,{tupletMarks:[mark('start','2','3')]}),
  note(12,0),note(13,1/3,{tupletMarks:[mark('stop','2')]}),note(14,2/3,{tupletMarks:[mark('stop','1')]})];
 const cross=planFor([bar(nested.slice(0,2)),bar(nested.slice(2))]);
 assert.equal(cross.members.get(12).length,2);
 assert.equal(cross.members.get(12)[0].first,11);assert.equal(cross.members.get(12)[1].last,14);
 const mixed=planFor([bar([note(20,0,{duration:2/3,type:'quarter',normalType:'eighth'}),note(21,2/3,{normalType:'eighth'})])]);
 assert.equal(mixed.members.get(20)[0].last,21);
 console.log('PASS: adjacent, nested, cross-bar, incomplete and mixed-duration tuplets; rests, clipped chord beams and compound-meter beats.');
}
