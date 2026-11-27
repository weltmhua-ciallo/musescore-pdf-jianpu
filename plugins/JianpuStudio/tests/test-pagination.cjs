// Exercise the actual pagination code with a DOM-like append/remove model.
// Appending an attached child moves it to the end, exactly as in a browser.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync(require('node:path').join(__dirname,'../workbench.html'),'utf8');
const code=html.slice(html.indexOf('function measureHeadHTML'),html.indexOf('function render(){'));
const context={esc:String};vm.createContext(context);vm.runInContext(code+';globalThis.api={measureHeadHTML,paginateSystems};',context);
function scenario(heights,limit=9){
 const pages=[];function newPage(){const p={children:[],header:pages.length?40:180,getBoundingClientRect:()=>({top:0}),append(s){s.remove();s.parent=this;this.children.push(s)}};pages.push(p);return p}
 const first=newPage(),sections=heights.map((height,id)=>({id,height,parent:null,remove(){if(this.parent)this.parent.children.splice(this.parent.children.indexOf(this),1);this.parent=null},getBoundingClientRect(){const p=this.parent,index=p.children.indexOf(this);return {bottom:p.header+p.children.slice(0,index+1).reduce((n,s)=>n+s.height+10,0)-10}}}));
 sections.forEach(s=>first.append(s));context.api.paginateSystems(sections,first,newPage,limit);
 return pages;
}
const packed=scenario(Array(20).fill(110));assert.deepEqual(packed.map(p=>p.children.length),[7,8,5],'first page keeps multiple systems even when all were measured in it');
assert.deepEqual(packed.flatMap(p=>p.children.map(s=>s.id)),Array.from({length:20},(_,i)=>i),'every system occurs once in score order');
assert.deepEqual(scenario([100,100,100]).map(p=>p.children.length),[3],'short score stays on first page');
assert.deepEqual(scenario(Array(8).fill(100),3).map(p=>p.children.length),[3,3,2],'configured system limit still works');
assert.deepEqual(scenario([900,300,300]).map(p=>p.children.length),[1,2],'oversized first system does not create a blank title page');
const header=context.api.measureHeadHTML('1','Allegro ♩ = 152','1=C <span class="meter">4/4</span>');
assert.match(header,/<div class="number">1<\/div><div class="direction">Allegro ♩ = 152<\/div><div class="badge">/);
assert.doesNotMatch(header,/<br|measure-label/,'tempo, key and meter share the same flex row');
console.log('PASS: actual DOM move semantics, multi-system first page, complete order, capacity, explicit page limit, no blank title page, combined tempo/key/meter header.');
