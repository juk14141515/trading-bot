const assert=require('assert'), fs=require('fs'), vm=require('vm');
class Node {
  constructor(tag){this.tag=tag;this.children=[];this.textContent='';this.dataset={};this.listeners={};this.open=false;this.value='';this.classList={toggle:()=>true};}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  addEventListener(name,fn){this.listeners[name]=fn;}
  setAttribute(){}
  scrollIntoView(){}
  focus(){}
  querySelector(selector){return this.children.find(node=>node.tag===selector);}
  querySelectorAll(selector){return this.children.filter(node=>selector==='[data-role]' && node.dataset.role);}
  set innerHTML(value){throw new Error('Untrusted HTML must never be rendered');}
}
(async()=>{
  const nodes=new Map(), get=id=>{if(!nodes.has(id))nodes.set(id,new Node(id));return nodes.get(id);};
  const payload={fresh:true,last_tick:Date.now()/1000,generated_at:new Date().toISOString(),task_total:2,
    brief:{fresh:true,headline:'Research visibility needs attention',engine_known:true,engine_summary:'Last engine observation: RUNNING / GREEN',counts:{completed:1},actions:[],roles:[{id:'test',name:'Test analyst',label:'Review needed',state:'needs_review',group:'Research',why:'Evidence needs review',next_step:'Inspect the report'}]},
    roles:[{id:'test',name:'Test analyst',mission:'<img src=x onerror=alert(1)>',cadence:300,status:'completed',findings:['Untrusted <script>'],metrics:{source:'<svg>'}}],
    activity:[{at:Date.now()/1000,role:'test',event:'completed',detail:'Done'}],experiments:[],notes:[]};
  let phase=0;
  vm.runInNewContext(fs.readFileSync('new_ponder_site/static/research_team.js','utf8'),{
    document:{hidden:false,getElementById:get,createElement:tag=>new Node(tag),querySelectorAll:()=>[],addEventListener(){}},
    fetch:async(url,options)=>{assert.strictEqual(url,'/api/research/team');assert(!options.method || options.method==='GET');phase++;return phase===2?{status:304}:{ok:true,status:200,headers:{get:()=> 'test-etag'},json:async()=>payload};},
    AbortController:class{constructor(){this.signal={};}abort(){}},setTimeout:()=>1,clearTimeout(){},setInterval(){},Date,Set,Array,Number,JSON,String,Math
  });
  const settle=()=>new Promise(resolve=>setImmediate(resolve));await settle();
  let card=get('team-roles').children[0];assert(card.children.some(node=>node.textContent.includes('<img')));
  card.querySelector('details').open=true;
  await get('team-refresh').listeners.click();await settle();assert.strictEqual(get('team-roles').children[0],card);
  await get('team-refresh').listeners.click();await settle();assert(get('team-roles').children[0].querySelector('details').open);
  const ask=async value=>{get('team-question').value=value;get('team-question-form').listeners.submit({preventDefault(){}});await settle();return get('team-conversation').children[get('team-conversation').children.length-1].children[1].textContent;};
  assert((await ask('Is the bot running?')).includes('RUNNING / GREEN'));
  assert((await ask('buy shares now')).includes('cannot execute commands'));
  assert((await ask('what is wrong?')).includes('RUNNING / GREEN'));
  assert.strictEqual(phase,3);console.log('PASS: safe rendering, GET-only polling, preserved details and grounded command-guide answers');
})().catch(error=>{console.error(error);process.exitCode=1;});
