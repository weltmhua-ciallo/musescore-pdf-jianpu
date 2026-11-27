// Run the real SVG engraver against measured-node fixtures. This checks geometry,
// not browser CSS layout; the two kinds of validation must not be confused.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync(require('node:path').join(__dirname,'../workbench.html'),'utf8');
const code=html.slice(html.indexOf('function beamSegments'),html.indexOf("$('controls').addEventListener"));
const pitches=['G','E','C'].map(step=>({step,alter:0,octave:4}));
const key=p=>p.step+':0:4';
const event=(id,start,stop,under=0)=>({id,pitches,ties:pitches.map(p=>({pitch:key(p),start:start&&p.step==='G',stop:stop&&p.step==='G'})),beams:under?[{level:1,type:id===1?'begin':'end'}]:[],slurs:[]});
function node(e,x,under){
 const tones=pitches.map((p,rank)=>{const y=60+rank*42,r={left:x,right:x+60,top:y,bottom:y+21,width:60},head={...r,right:x+10,width:10};return {dataset:{pitch:key(p)},querySelector:s=>({getBoundingClientRect:()=>s==='.notation'?r:head}),querySelectorAll:()=>[]}});
 return {dataset:{id:String(e.id)},style:{getPropertyValue:()=>String(under)},querySelectorAll:s=>s==='.tone'?tones:[]};
}
function run(split,under=0,wrongStop=false){
 const a=event(1,true,false,under),b=event(2,false,true,under);if(wrongStop)b.ties.forEach(t=>t.stop=false);
 const groups=split?[[node(a,30,under)],[node(b,30,under)]]:[[node(a,80,under),node(b,180,under)]];
 const lines=groups.map(nodes=>({dataset:{lane:'demo'},getBoundingClientRect:()=>({left:0,top:0,width:300,height:190}),querySelectorAll:s=>s==='[data-id]'?nodes:[],insertAdjacentHTML(_,svg){this.svg=svg}}));
 const controls={layout:{value:'performance'},size:{value:'21'}};
 const context={$:id=>controls[id],pitchKey:key,getComputedStyle:()=>({fontSize:'21px'}),score:{lanes:[{measures:[{events:[a,b]}]}]},document:{querySelectorAll:s=>s==='.line'?lines:[]}};
 vm.createContext(context);vm.runInContext(code+';engrave();',context);
 return lines.map(l=>l.svg);
}
let svg=run(false)[0];assert.equal((svg.match(/<path /g)||[]).length,1,'only upper tied pitch gets a tie');assert.match(svg,/M85,56 /,'tie anchors to digit, not center of long duration');assert.match(svg,/185,56/);
svg=run(false,1)[0];assert.equal((svg.match(/<path /g)||[]).length,4,'one tie and one shared beam per chord row');
assert.equal((run(false,0,true)[0].match(/<path /g)||[]).length,0,'missing matching tie-stop must not connect unrelated notes');
const split=run(true);assert.equal(split.length,2);split.forEach(s=>assert.equal((s.match(/<path /g)||[]).length,1));assert.match(split[1],/M0,56 /,'cross-system continuation starts at left margin');
console.log('PASS: actual SVG engraver — pitch-specific chord ties, digit anchors, per-tone beams, unmatched stop rejection, cross-system continuation.');
const curveContext={};vm.createContext(curveContext);vm.runInContext(code+';globalThis.curveGeometry=curveGeometry;',curveContext);
const a={x:0,y:60},b={x:200,y:60};
for(const obstacle of [{x:100,y:10},{x:25,y:25},{x:175,y:15}]){
 const curve=curveContext.curveGeometry(a,b,[obstacle],10);let lo=0,hi=1;
 for(let i=0;i<32;i++){const t=(lo+hi)/2,u=1-t,x=3*50*u*u*t+3*150*u*t*t+200*t*t*t;if(x<obstacle.x)lo=t;else hi=t}
 const t=(lo+hi)/2,u=1-t,y=60*u*u*u+3*curve.control*u*t+60*t*t*t;
 assert.ok(y<=obstacle.y-2.9,'curve clears the actual obstacle, including near an endpoint');
}
console.log('PASS: curved slur clearance at center and both shoulders.');
