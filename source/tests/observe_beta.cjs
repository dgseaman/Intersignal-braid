const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const src=fs.readFileSync(path.join(__dirname,'../braid_client/static/observe.js'),'utf8');
const select={value:'',replaceChildren(...options){this.options=options}};
const elements={obSaved:select,obFilter:{value:''},obDownload:{},obCopyJson:{}};
let blob,clicked=false,removed=false,revoked=false,message='';
const receipt={fixed_digest:'a'.repeat(64),frames:{A:'α',B:'β'},runs:[{raw:'<think>🧵</think>',rating:null}]};
const ctx={receipt,Blob,navigator:{},$:id=>elements[id],time:String,Option:class{constructor(label,id){this.label=label;this.value=id}},
  D:()=>({api:async()=>({items:[{created:1,model:'mock-26',proposition:'Local AI',id:'abcd1234'},
    {created:2,model:'qwen',proposition:'Second',id:'bbbb1234'}]})}),channel:'qa',session:1,
  progress:m=>message=m,action:fn=>fn(()=>true),panel:{append(){}},
  document:{createElement:()=>({click(){clicked=this.download},remove(){removed=true}})},
  URL:{createObjectURL:b=>{blob=b;return 'blob:test'},revokeObjectURL:u=>revoked=u},
  setTimeout:fn=>fn()};
vm.createContext(ctx);
vm.runInContext(src.slice(src.indexOf('  let savedItems='),src.indexOf('  function card('))+
 src.slice(src.indexOf('  function receiptJSON()'),src.indexOf("  $('obSave').onclick")),ctx);
(async()=>{
 await ctx.refreshSaved();
 assert.equal(select.options.length,3);assert.match(select.options[1].label,/mock-26 · Local AI · abcd12/);
 elements.obFilter.value='QWEN';elements.obFilter.oninput();assert.equal(select.options[1].value,'bbbb1234');
 elements.obFilter.value='missing';elements.obFilter.oninput();assert.equal(select.options.length,1);
 await elements.obCopyJson.onclick();assert.match(message,/Download JSON/);assert.equal(clicked,false);
 await elements.obDownload.onclick();assert.match(clicked,/^Braid-Observe-a{12}-\d+\.json$/);
 assert.deepEqual(JSON.parse(await blob.text()),receipt);assert.ok(removed);assert.equal(revoked,'blob:test');
 console.log('PASS labels, filtering, denied clipboard and UTF-8 JSON download');
})().catch(e=>{console.error(e);process.exitCode=1});
