// DOM unit checks for selection/async scan state; no browser or training calls.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
class Element {
    constructor(tag='input') { this.tag = tag; this.children = []; this.listeners = {}; this._value = ''; this.textContent = ''; this.disabled = false; }
    get value() { return this._value; }
    set value(value) { this._value = String(value); }
    appendChild(child) { this.children.push(child); return child; }
    replaceChildren(...children) { this.children = children; this._value = this.tag === 'select' ? (children[0]?.value || '') : ''; }
    set innerHTML(value) { this.children = []; }
    addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
    async fire(name) { for (const fn of this.listeners[name] || []) await fn(); }
}
const elements = new Map();
const html = fs.readFileSync(path.join(__dirname, '../static/index.html'), 'utf8');
for (const match of html.matchAll(/<(\w+)\b[^>]*\bid="([^"]+)"[^>]*>/g)) {
    const el = new Element(match[1]);
    el.value = match[0].match(/\bvalue="([^"]*)"/)?.[1] || '';
    elements.set(match[2], el);
}
const get = id => { assert(elements.has(id), `Missing element ${id}`); return elements.get(id); };
const root = 'D:/workspace/tools/lora-studio/input-models';
const primary = {name:'model', path:root+'/model', supported:true, reason:''};
const bad = {name:'bad', path:root+'/bad', supported:false, reason:'Incomplete'};
const alternate = root+'/group';
let pendingResolve;
let stored = {};
let operatorReply = async () => ({ready:true, mode:'qwen_fla'});
const calls = [];
let modelReply = async selected => selected === root ? [primary, bad] : [];
const context = vm.createContext({
    document: {documentElement:{}, querySelectorAll:selector => selector === '*' ? [...elements.values()] : [], getElementById:get, querySelector:() => new Element('tbody'), createElement:tag => new Element(tag)},
    Option: class extends Element { constructor(text, value) { super('option'); this.textContent=text; this.value=value; } },
    fetch: async (url, options={}) => {
        calls.push({url, options});
        const parsed = new URL(url, 'http://local');
        let data;
        if (parsed.pathname === '/token') data={token:'test'};
        else if (parsed.pathname === '/defaults') data={model_input_dir:root, model_output_dir:'D:/out', data_input_dir:'D:/data', default_train_file:'D:/data/test.jsonl', default_python_exe:'python'};
        else if (parsed.pathname === '/models') data=await modelReply(parsed.searchParams.get('model_input_dir'));
        else if (parsed.pathname === '/config') data=stored;
        else if (parsed.pathname === '/accelerators') data=[{id:'none',name:'Off'}, {id:'qwen_fla',name:'Qwen',description:'FLA'}];
        else if (parsed.pathname === '/acceleration/check') data=await operatorReply();
        else if (['/jobs','/adapters'].includes(parsed.pathname)) data=[];
        else throw new Error('Unexpected request '+url);
        return {ok:true, headers:{get:()=> 'application/json'}, json:async()=>data};
    },
    setInterval:()=>{}, console, alert:()=>{}, confirm:()=>{throw new Error('Training confirmation must not occur');}
});
(async () => {
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/language.js'), 'utf8'), context);
    await vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/app.js'), 'utf8'), context);
    assert.equal(get('model-select').value, primary.path);
    assert.equal(get('model-select').children.find(x=>x.value===bad.path).disabled, true);
    assert.equal(elements.has('model-path'), false);
    assert.equal(get('acceleration').value, 'none');
    const before = calls.length;
    get('language').value='en';
    await get('language').fire('change');
    assert.match(get('model-scan-status').textContent, /Models found: 2. Available: 1/);
    assert.equal(get('model-select').value, primary.path);
    assert.equal(calls.length, before);
    get('language').value='zh-CN';
    await get('language').fire('change');
    assert.match(get('model-scan-status').textContent, /扫描完成/);
    get('acceleration').value='qwen_fla';
    get('precision').value='bf16';
    await get('acceleration').fire('change');
    await get('check-acceleration').fire('click');
    assert.match(get('acceleration-status').textContent, /检查通过/);
    await get('save-config').fire('click');
    assert.equal(JSON.parse(calls.find(x=>x.url==='/config' && x.options.method==='POST').options.body).acceleration, 'qwen_fla');
    let operatorResolve;
    operatorReply=()=>new Promise(resolve=>{operatorResolve=resolve;});
    const oldCheck=get('check-acceleration').fire('click');
    get('acceleration').value='none';
    await get('acceleration').fire('change');
    operatorResolve({ready:true,mode:'qwen_fla'});
    await oldCheck;
    assert.match(get('acceleration-status').textContent, /待检测/);
    assert.equal(get('start-training').disabled, true);
    // Changing roots immediately removes stale selection and prevents starting.
    get('input-models-dir').value=alternate;
    await get('input-models-dir').fire('input');
    assert.equal(get('model-select').value, '');
    assert.equal(get('start-training').disabled, true);
    await get('input-models-dir').fire('change');
    assert.equal(get('model-select').disabled, true);
    assert.match(get('model-scan-status').textContent, /未发现模型/);
    // Older slow scans cannot overwrite a newer root's result.
    modelReply = selected => selected === alternate ? new Promise(resolve=>{pendingResolve=resolve;}) : Promise.resolve([primary]);
    const slow = get('scan-models').fire('click');
    get('input-models-dir').value=root;
    await get('input-models-dir').fire('input');
    await get('input-models-dir').fire('change');
    pendingResolve([{...primary, path:alternate+'/old'}]);
    await slow;
    assert.equal(get('model-select').value, primary.path);
    // Old configurations never inject out-of-root model options.
    stored={model_path:'D:/workspace/shared/old', target_modules:'all-linear'};
    await get('load-config').fire('click');
    assert.equal(get('model-select').value, '');
    assert.match(get('model-scan-status').textContent, /原选择不在当前目录/);
    assert.equal(get('target-modules').value, 'all-linear');
    stored={model_input_dir:root, model_path:primary.path, acceleration:'qwen_fla',precision:'bf16'};
    await get('load-config').fire('click');
    assert.equal(get('model-select').value, primary.path);
    assert.equal(get('acceleration').value, 'qwen_fla');
    modelReply = async () => {throw new Error('Directory unavailable');};
    await get('scan-models').fire('click');
    assert.equal(get('model-select').value, '');
    assert.equal(get('model-select').disabled, true);
    assert.match(get('model-scan-status').textContent, /扫描失败/);
    assert.equal(calls.some(x=>x.url.includes('/jobs/start')), false);
    console.log('PASS: initial scan, unavailable options, root change, empty/error states, stale responses, config restoration, no training');
})().catch(error=>{console.error(error);process.exitCode=1;});
