/* Executes the production render/stream helpers without a browser or network. */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.resolve(__dirname,'../braid_client/static');
const messenger=fs.readFileSync(path.join(root,'messenger.js'),'utf8');
const channels=fs.readFileSync(path.join(root,'channels.js'),'utf8');
const esc=messenger.slice(messenger.indexOf('  const esc ='),messenger.indexOf('\n',messenger.indexOf('  const esc =')));
const render=channels.slice(channels.indexOf('  function inlineMarkdown('),channels.indexOf('  function backendLabel('));
const streaming=messenger.slice(messenger.indexOf('  async function stream('),messenger.indexOf('  function toast('));
const context={assert,TextDecoder,TextEncoder,ReadableStream,Response,Uint8Array,JSON,Error,Promise,csrf:'test-csrf',isPreview:false};
vm.createContext(context);
vm.runInContext(esc+'\nconst E=esc;\n'+render+'\n'+streaming+'\nthis.markdown=markdown;this.stream=stream;',context);
const formatted=context.markdown('# Heading\n\n**strong** and `exact <tag>`.\n\n<script>alert(1)</script>\n\n[bad](javascript:alert(1))\n\n[good](https://example.test/)\n\n```js\n<script>\n```\n\n- first\n- second\n\n| A | B |\n| --- | --- |\n| safe | value |');
assert(formatted.includes('<h2>Heading</h2>'));
assert(formatted.includes('<strong>strong</strong>'));
assert(formatted.includes('<code>exact &lt;tag&gt;</code>'));
assert(!formatted.includes('<script>'));
assert(!formatted.includes('href="javascript:'));
assert(formatted.includes('href="https://example.test/"'));
assert(formatted.includes('<pre><code>&lt;script&gt;</code></pre>'));
assert(formatted.includes('<ul><li>first</li><li>second</li></ul>'));
assert(formatted.includes('<table>'));

(async()=>{
  let controller,cancelled=false;
  const events=[];
  context.fetch=async(url,options)=>{
    assert.equal(url,'/api/messenger/chat/stream');
    assert.equal(options.headers['X-Braid-CSRF'],'test-csrf');
    assert.equal(JSON.parse(options.body).backend,'openai');
    return new Response(new ReadableStream({start(c){controller=c;},cancel(){cancelled=true;}}),{headers:{'content-type':'text/event-stream'}});
  };
  const task=context.stream('chat/stream',{backend:'openai'},(event,data)=>events.push({event,data}));
  const raw=new TextEncoder().encode('event: token\r\ndata: {"text":"🧵live"}\r\n\r\n');
  // Split a multibyte character and CRLF: the browser must decode both correctly.
  const split=raw.indexOf(240)+2;
  controller.enqueue(raw.slice(0,split));
  controller.enqueue(raw.slice(split,raw.length-1));
  controller.enqueue(raw.slice(raw.length-1));
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(events[0].data.text,'🧵live'); // Visible before stream ends.
  controller.enqueue(new TextEncoder().encode('event: result\ndata: {"turn":{"state":"done"}}\n\n'));
  controller.close();
  await task;
  assert.equal(events[1].event,'result');
  context.fetch=async()=>new Response('event: error\ndata: {"error":"Server disconnected"}\n\n',{headers:{'content-type':'text/event-stream'}});
  await assert.rejects(context.stream('chat/stream',{},()=>{}),/Server disconnected/);
  context.fetch=async()=>new Response('event: token\ndata: {"text":"partial"}\n\n',{headers:{'content-type':'text/event-stream'}});
  await assert.rejects(context.stream('chat/stream',{},()=>{}),/before the answer was confirmed/);
  console.log('PASS production Markdown safety, split UTF-8/CRLF, incremental stream, SSE error and incomplete-stream handling');
})().catch(error=>{console.error(error);process.exitCode=1;});
