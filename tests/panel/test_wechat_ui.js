'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element{
 constructor(){this.children=[];this.hidden=false;this.classList={toggle(){}};}
 append(...nodes){this.children.push(...nodes);}
 addEventListener(){}
 setAttribute(){}
 querySelector(){return this.head??=new Element();}
}
const elements=new Map(),calls=[];
const sandbox={structuredClone,console,clearTimeout(){},setTimeout(){return 1;},
 document:{hidden:false,querySelector(s){if(!elements.has(s))elements.set(s,new Element());return elements.get(s);},createElement(){return new Element();},createDocumentFragment(){return new Element();}},
 window:{addEventListener(){},confirm(){return true;}},location:{hash:'#overview'}};
const code=fs.readFileSync(__dirname+'/../../config-panel/app.js','utf8').replace(/load\(\)\.catch\(e=>\{showLogin\(\);[^\n]+\n?$/,'');
vm.createContext(sandbox);vm.runInContext(code,sandbox);
const run=code=>vm.runInContext(code,sandbox);
(async()=>{
 sandbox.response={authenticated:false,connection:'disconnected',checkedAt:1,attempt:{id:'one',kind:'login',state:'awaiting_approval',qrAvailable:true,qrGeneration:1}};
 sandbox.fakeAPI=async(path,body)=>{calls.push({path,body});return path==='/api/wechat/qr'?{image:'data:image/png;base64,fixture'}:structuredClone(sandbox.response);};
 run("api=fakeAPI; state={csrf:'token'};draft={persona:'unsaved draft'};original={persona:'original'};");
 await run('refreshAccount()');
 assert.equal(run('draft.persona'),'unsaved draft');
 assert.equal(run('accountPending()'),true);
 assert.equal(run('accountQR.key'),'one:1');
 await run('refreshAccount()');
 assert.equal(calls.filter(c=>c.path==='/api/wechat/qr').length,1);
 sandbox.response.attempt.qrGeneration=2;
 await run('refreshAccount()');
 assert.equal(run('accountQR.key'),'one:2');
 sandbox.response.attempt.state='succeeded';sandbox.response.authenticated=true;sandbox.response.connection='online';
 await run('refreshAccount()');
 assert.equal(run('accountQR'),null);
 const card=run('account()').children[0],buttons=card.children.find(n=>n.className==='account-actions').children;
 assert.equal(buttons[0].disabled,true);assert.equal(buttons[1].disabled,true);assert.equal(buttons[3].disabled,false);
 sandbox.fakeAPI=async()=>{throw Error('unavailable');};run('api=fakeAPI');
 await run('refreshAccount()');
 assert.equal(elements.get('#wechat-service').textContent,'微信状态未知');
 assert.equal(run('draft.persona'),'unsaved draft');
 run('showLogin()');assert.equal(run('accountQR'),null);assert.equal(run('accountState'),null);
 console.log('PASS: draft preservation, QR generation refresh, terminal QR removal, online action controls, failure state and session cleanup.');
})().catch(error=>{console.error(error);process.exitCode=1;});
