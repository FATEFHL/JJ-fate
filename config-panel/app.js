'use strict';
const $=s=>document.querySelector(s);
const sections=[['overview','◈','总览','让鲸鲸，更像你熟悉的鲸鲸。','查看当前配置与运行状态，从这里开始调整鲸鲸。'],['persona','◎','人设','每一句话，都有鲸鲸的样子。','编辑完整人物设定，保存后用于后续对话。'],['relationships','♧','人物关系','记住熟悉的人，叫对每一个称呼。','按微信账号识别人物；同一个人的多个账号可填写相同人物编号。'],['policy','≋','对话策略','给聊天留一点恰到好处的分寸。','调整回复习惯、群聊参与和表情使用方式。'],['scope','▦','聊天范围','决定鲸鲸在哪里、和谁聊天。','只有允许名单里的私聊和群聊会进入自动回复流程。'],['models','⌘','模型接入','让合适的模型，负责合适的事情。','分别设置文字对话、主图片识别和备用图片识别接口。'],['generation','✧','图片生成','表情与创作，各自有合适的画笔。','表情图自动入库绑定；明确绘图请求生成对话图片，并保存到独立创作目录。'],['voice','♫','语音设置','把声音，也调成喜欢的样子。','配置语音回复、Edge TTS与BreezeBlue；选择服务并确认保存后生效。'],['catalog','▧','素材与触发','让每一张图，都出现在合适的时候。','管理素材内容、启用状态、描述与触发词。上传、删除和编辑都在确认保存后生效。']];
// Fallback labels when the catalog is unavailable. Kept empty so no
// chat identifiers are hardcoded in the client bundle.
const groupNames={};
// Show the host this panel is actually served from (absent in test sandboxes).
try{const hostLabel=document.getElementById('panel-host');if(hostLabel)hostLabel.textContent=location.host;}catch(e){}
let state=null,original=null,draft=null,uploads=[],keys={},current='overview',busy=false,filter='';
const clone=x=>structuredClone(x);
const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
function button(text,cls,fn){const b=el('button',cls,text);b.type='button';b.addEventListener('click',fn);return b;}
function dirty(){return draft&&JSON.stringify(draft)!==JSON.stringify(original)||uploads.length>0||Object.keys(keys).length>0;}
function changed(){const d=dirty();$('#draft-badge').textContent=d?'有未保存的修改':'已与主机同步';$('#draft-badge').classList.toggle('draft',!!d);$('#save').disabled=!d||busy;$('#discard').disabled=!d||busy;$('#reload').disabled=busy;$('#logout').disabled=busy;$('#save-state').textContent=busy?'正在校验并保存…':d?'修改尚未应用':'当前配置已载入';$('#save-hint').textContent=busy?'正在备份并重载机器人，请稍候。':'修改仅保留在页面，确认后才会生效。';}
function toast(text){$('#toast').textContent=text;$('#toast').hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>$('#toast').hidden=true,6500);}
async function api(path,body){const options={method:body?'POST':'GET',headers:{}};if(body){options.headers={'Content-Type':'application/json','X-CSRF-Token':state?.csrf||''};options.body=JSON.stringify(body);}const r=await fetch(path,options);const data=await r.json();if(!r.ok){if(r.status===401&&path!='/api/login')showLogin();throw Error(data.error||'请求失败');}return data;}
function showLogin(){clearTimeout(accountTimer);accountState=null;accountQR=null;$('#workspace').hidden=true;$('#login').hidden=false;}
async function load(){const result=await api('/api/config');state=result;original=clone(result.config);draft=clone(result.config);uploads=[];keys={};breezeCatalog={models:[],voices:[],nextPageToken:'',hasMore:false,search:'',voiceType:'all',revision:null};$('#login').hidden=true;$('#workspace').hidden=false;$('#service').textContent=result.service==='active'?'● 机器人运行中':'○ 机器人 '+result.service;$('#service').classList.toggle('off',result.service!=='active');render();changed();refreshAccount();}
function card(title,description){const c=el('section','card');const h=el('div','card-head'),t=el('div');t.append(el('h2','',title));if(description)t.append(el('p','muted',description));h.append(t);c.append(h);return c;}
function notice(text,amber=false){return el('div','notice'+(amber?' amber':''),text);}
function field(obj,key,label,options={}){const l=el('label','field'+(options.wide?' wide':''));l.append(el('span','',label));let n;
 if(options.type==='select'){n=el('select');for(const value of options.values){const o=el('option','',value);o.value=value;n.append(o);}}
 else n=el(options.area?'textarea':'input');
 if(n.tagName==='INPUT')n.type=options.secret?'password':options.number?'number':'text';
 n.setAttribute('aria-label',label);if(options.cls)n.className=options.cls;if(options.placeholder)n.placeholder=options.placeholder;
 if(options.number){if(options.min!==undefined)n.min=options.min;if(options.max!==undefined)n.max=options.max;n.step=options.step||'1';}
 n.value=options.percent?Math.round((obj[key]||0)*100):Array.isArray(obj[key])?obj[key].join(options.lines?'\n':'、'):obj[key]??'';
 if(options.readonly)n.readOnly=true;
 n.addEventListener('input',()=>{obj[key]=options.percent?Number(n.value)/100:options.number?Number(n.value):options.array?n.value.split(options.lines?/\n/:/[、,，\n]/).map(x=>x.trim()).filter(Boolean):n.value;changed();});
 if(options.secret)n.autocomplete='new-password';l.append(n);if(options.hint)l.append(el('small','',options.hint));return l;}
function toggle(obj,key,label,hint=''){const l=el('label','toggle-field'),text=el('div');text.append(el('span','',label));if(hint)text.append(el('small','',hint));const i=el('input');i.type='checkbox';i.checked=obj[key]!==false;i.addEventListener('change',()=>{obj[key]=i.checked;changed();});l.append(text,i);return l;}
function fields(...items){const d=el('div','fields');d.append(...items);return d;}
function badge(text){return el('span','badge',text);}
function overview(){const frag=document.createDocumentFragment(),hero=el('section','card hero');hero.append(el('div','hero-watermark','鲸'),el('p','eyebrow','A LITTLE WHALE, YOUR WAY'),el('h2','',`你好，${draft.relationships.personaName||'鲸鲸'}。`),el('p','muted','从人设到声音，从熟悉的人到一张恰好的表情图，把每一个小细节安排妥当。所有更改，都由你最后确认。'));frag.append(hero);
 const stats=el('div','stats');for(const [label,value,hint] of [['人物关系',draft.relationships.people.length,'按账号识别身份'],['可聊群组',draft.scope.groupIds.length,'仅允许名单内参与'],['私聊对象',draft.scope.privateIds.length,'仅允许名单内回复'],['可用素材',draft.catalog.items.filter(x=>x.enabled!==false).length,'已启用素材数量']]){const s=el('div','stat');s.append(el('label','',label),el('strong','',String(value)),el('small','',hint));stats.append(s);}frag.append(stats);
 const cols=el('div','two-col'),routes=card('当前模型分工','接口参数在「模型接入」中调整。');for(const [name,value] of [['文字对话',draft.models.chatModel],['图片识别',draft.models.visionModel],['备用识图',draft.models.fallbackVisionModel]]){const r=el('div','route-status');r.append(el('b','',name),el('span','',value));routes.append(r);}const flow=card('生效方式','打开页面时读取本机上的当前配置。');for(const text of ['01  修改表单，变化只保留在当前页面','02  点击「确定保存」，查看变更分区','03  确认后校验、备份、写入并重载'])flow.append(el('p','route-status',text));flow.append(notice('表情图和对话创作图已分流：表情复用或扩库，明确绘图作品保存到创作目录。'));cols.append(routes,flow);frag.append(cols);
const security=card('管理密码','首次启动自动生成，登录后在此修改。');
const currentPw=el('input');currentPw.type='password';currentPw.autocomplete='current-password';currentPw.setAttribute('aria-label','当前密码');
const nextPw=el('input');nextPw.type='password';nextPw.autocomplete='new-password';nextPw.setAttribute('aria-label','新密码');
const pwRow=el('div','two-col');const pwCurrent=el('label','field');pwCurrent.append(el('span','','当前密码'),currentPw);
const pwNext=el('label','field');pwNext.append(el('span','','新密码（至少 8 位）'),nextPw);pwRow.append(pwCurrent,pwNext);
const pwButton=el('button','primary','更新密码');pwButton.type='button';const pwMessage=el('p','muted','');
pwButton.addEventListener('click',async()=>{pwButton.disabled=true;pwMessage.textContent='';try{await api('/api/password',{current:currentPw.value,next:nextPw.value});currentPw.value='';nextPw.value='';pwMessage.textContent='密码已更新，下次登录请使用新密码。';}catch(e){pwMessage.textContent=e.message;}finally{pwButton.disabled=false;}});
security.append(pwRow,pwButton,pwMessage);frag.append(security);return frag;}
function persona(){const c=card('完整人物设定','保留原有 Markdown 文本格式，直接编辑当前人设。');c.append(field(draft,'persona','人物设定正文',{area:true,cls:'persona',hint:'后续对话读取保存后的正文；不会自动清空已有聊天历史。'}));return c;}
let contactsState={items:[],loaded:false,error:'',partial:false};
const pendingPeople=new WeakSet();
async function fetchContacts(){try{const data=await api('/api/contacts');contactsState={...data,loaded:true,error:''};}catch(e){contactsState={items:[],loaded:false,error:e.message,partial:false};throw e;}}
function relationships(){
 const c=card('人物关系表','账号ID用于匹配身份，昵称和真实姓名仅作关系信息。新增人物可选择微信当前可读、尚未绑定关系的联系人。');
 c.querySelector('.card-head').append(button('+ 添加人物','secondary',async event=>{
  const oldDraft=draft,b=event.currentTarget;b.disabled=true;b.textContent='正在读取联系人…';
  try{await fetchContacts();}catch(e){toast(e.message);}
  if(draft!==oldDraft||$('#workspace').hidden)return;
  const person={id:'',nickname:'',relationship:'',addressAs:'未指定'};
  pendingPeople.add(person);draft.relationships.people.push(person);filter='';render();changed();
  if(current==='relationships')document.querySelector('.relation-row:last-child')?.scrollIntoView({behavior:'smooth',block:'center'});
 }));
 const search=el('input','search');search.placeholder='搜索昵称、关系、账号…';search.value=filter;search.addEventListener('input',()=>{filter=search.value;renderRelations();});c.append(search);const list=el('div');c.append(list);
 function renderRelations(){
  list.replaceChildren();draft.relationships.people.forEach((person,index)=>{
   if(filter&&!JSON.stringify(person).toLowerCase().includes(filter.toLowerCase()))return;
   const row=el('div','relation-row'),top=el('div','row-title'),title=el('div','row-title');title.append(el('div','avatar',(person.nickname||'新').slice(0,1)));
   if(pendingPeople.has(person)){
    const picker=el('div','contact-picker'),select=el('select');select.setAttribute('aria-label','选择未绑定的微信联系人');
    const placeholder=el('option','',contactsState.loaded?'请选择微信联系人（可手动填写）':'联系人读取失败，可重试或手动填写');placeholder.value='';select.append(placeholder);
    const used=new Set(draft.relationships.people.filter(x=>x!==person).map(x=>x.id));
    const choices=contactsState.items.filter(x=>!used.has(x.id));
    for(const contact of choices){const label=contact.displayName===contact.nickname?contact.nickname:contact.displayName+'（昵称：'+contact.nickname+'）';const option=el('option','',label+' · '+contact.id);option.value=contact.id;select.append(option);}
    select.value=choices.some(x=>x.id===person.id)?person.id:'';
    select.addEventListener('change',()=>{const contact=choices.find(x=>x.id===select.value);if(!contact)return;person.id=contact.id;person.nickname=contact.nickname;renderRelations();changed();});
    const refresh=button('↻ 重新读取','quiet',async()=>{refresh.disabled=true;try{await fetchContacts();}catch(e){toast(e.message);}finally{if(current==='relationships')renderRelations();}});
    const hint=el('small','contact-hint',contactsState.error?'读取失败，可手动填写。':contactsState.partial?'仅展示当前可读取的部分通讯录，已排除绑定和草稿中已选择的账号。':choices.length?'已排除已绑定和草稿中已选择的账号；选择后只填入ID和昵称。':'暂无未绑定联系人，可重新读取或手动填写。');
    picker.append(select,hint);title.append(picker,refresh);
   }else title.append(el('h3','',person.nickname||'新人物'));
   top.append(title,button('移除','quiet danger',()=>{draft.relationships.people.splice(index,1);renderRelations();changed();}));
   row.append(top,fields(field(person,'id','微信账号ID'),field(person,'nickname','昵称'),field(person,'relationship','与鲸鲸的关系'),field(person,'addressAs','直接称呼'),field(person,'realName','真实姓名（可选）'),field(person,'familiarName','熟悉的叫法（可选）'),field(person,'personId','同一人物编号（可选）'),field(person,'wechatAlias','微信号（可选）')));list.append(row);
  });
 }
 renderRelations();return c;
}

function policy(){const frag=document.createDocumentFragment(),p=draft.policy;const c=card('聊天表达','这些设置用于后续回复的语气和形式。');c.append(fields(field(p,'names','唤醒名称',{array:true,hint:'以顿号或逗号分隔，如：鲸鲸、鲸鲸、鲸鲸'}),field(p,'additionalInstructions','额外对话要求',{area:true,wide:true,hint:'保存后作为受信任的对话规则使用。'})));const nums=el('div','fields'),arr=p.directMessages.usualReplySentences;nums.append(field(arr,0,'通常最少回复几句',{number:true,min:1,max:10}),field(arr,1,'通常最多回复几句',{number:true,min:1,max:10}));c.append(nums);frag.append(c);
 const g=card('群聊参与','群参与概率与冷却以这里的数值为准。');g.append(toggle(p.groups,'replyToExplicitMention','回应明确 @ 鲸鲸'),toggle(p.groups,'replyToDirectQuestion','回应直接提问与上下文接话'),toggle(p.groups,'evaluateNameReferences','识别消息里的唤醒名称'),fields(field(draft.scope,'randomProbability','自然参与机会（%）',{percent:true,number:true,min:0,max:100,hint:'仍需模型判断话题适合自然参与。'}),field(draft.scope,'randomCooldownSeconds','每群自然参与冷却（秒）',{number:true,min:0,max:86400})));frag.append(g);
 const expr=card('颜文字与 Emoji','概率是允许使用的机会，实际添加与否由回复内容决定。');expr.append(fields(field(p.expression_policy,'kaomoji_probability','颜文字概率（%）',{percent:true,number:true,min:0,max:100}),field(p.expression_policy,'emoji_probability','Emoji 概率（%）',{percent:true,number:true,min:0,max:100}),field(p.expression_policy,'max_decorations_per_message','每条最多装饰数',{number:true,min:0,max:5})));frag.append(expr,voicePolicyCard(),notice('当前监听仍逐条处理消息，连续短消息合并尚未实现。聊天记忆按会话隔离；这些状态不会因保存配置而清空。'));return frag;}
let scopeCatalog={contacts:[],groups:[],loaded:false,loading:false,partial:false,warnings:[],error:''};
let scopeQuery='';
async function fetchScopeCatalog(refresh=false){
 if(scopeCatalog.loading)return;
 scopeCatalog.loading=true;
 if(current==='scope')render();
 try{
  const data=await api(refresh?'/api/scope-catalog/refresh':'/api/scope-catalog',refresh?{}:undefined);
  scopeCatalog={...scopeCatalog,...data,error:'',loaded:true,loading:true};
  if(refresh)toast(`已读取 ${data.contacts.length} 位联系人、${data.groups.length} 个群聊。勾选后保存才会生效。`);
 }catch(e){scopeCatalog.error=e.message;scopeCatalog.loaded=true;toast(e.message);}
 finally{scopeCatalog.loading=false;if(current==='scope')render();}
}
function scopeChoices(key){
 const fallback=key==='privateIds'?draft.relationships.people.map(p=>({id:p.id,displayName:p.nickname||p.addressAs||p.id})):Object.entries(groupNames).map(([id,displayName])=>({id,displayName}));
 const choices=new Map(fallback.map(x=>[x.id,x]));
 for(const item of scopeCatalog[key==='privateIds'?'contacts':'groups'])choices.set(item.id,item);
 for(const id of draft.scope[key])if(!choices.has(id))choices.set(id,{id,displayName:'已选对象（暂未读取到名称）'});
 return [...choices.values()].sort((a,b)=>a.displayName.localeCompare(b.displayName,'zh-CN'));
}
function scope(){
 const frag=document.createDocumentFragment(),s=draft.scope,c=card('自动回复总开关','关闭后仍可访问配置工作台。');
 c.append(toggle(s,'enabled','启用鲸鲸自动回复'));frag.append(c);
 const controls=card('联系人与群聊','刷新只更新可勾选列表，不改变已选范围和页面里的修改。勾选后确认保存才生效。');
 const refresh=button(scopeCatalog.loading?'正在读取联系人与群聊…':'刷新联系人与群聊','secondary',()=>fetchScopeCatalog(true));refresh.disabled=scopeCatalog.loading;
 controls.querySelector('.card-head').append(refresh);
 const search=el('input');search.type='search';search.placeholder='搜索昵称、群名或ID';search.setAttribute('aria-label','搜索联系人与群聊');search.value=scopeQuery;
 search.addEventListener('input',()=>{scopeQuery=search.value;for(const row of document.querySelectorAll('.scope-list .check-item'))row.hidden=!row.dataset.search.includes(scopeQuery.trim().toLocaleLowerCase());});
 controls.append(search);
 if(scopeCatalog.readAt)controls.append(el('p','muted','列表读取时间：'+new Date(scopeCatalog.readAt*1000).toLocaleString('zh-CN')));
 if(scopeCatalog.error)controls.append(notice('读取失败：'+scopeCatalog.error+'；已有列表和勾选已保留。',true));
 if(scopeCatalog.partial)controls.append(notice('当前列表可能不完整。微信尚未同步的联系人或群聊可能不会显示，可刷新重试或手动填写ID。',true));
 for(const warning of scopeCatalog.warnings||[])controls.append(el('p','muted',warning));
 frag.append(controls);
 for(const [key,title] of [['privateIds','私聊允许名单'],['groupIds','群聊允许名单']]){
  const choices=scopeChoices(key),box=card(title,`已选 ${s[key].length} 项 · 当前可选 ${choices.length} 项`),list=el('div','scope-list');
  for(const item of choices){
   const {id,displayName}=item,l=el('label','check-item'),i=el('input');i.type='checkbox';i.checked=s[key].includes(id);
   l.dataset.search=[displayName,item.nickname||'',id].join(' ').toLocaleLowerCase();l.hidden=!l.dataset.search.includes(scopeQuery.trim().toLocaleLowerCase());
   const t=el('div');t.append(el('span','',displayName),el('small','id-text',id));
   i.addEventListener('change',()=>{s[key]=i.checked?[...new Set([...s[key],id])]:s[key].filter(x=>x!==id);render();changed();});l.append(i,t);list.append(l);
  }
  if(!choices.length)list.append(el('p','muted',scopeCatalog.loading?'正在读取…':'暂无候选，请点击上方刷新按钮。'));
  box.append(list,field(s,key,'允许名单完整ID（每行一个）',{array:true,lines:true,area:true,hint:'保留所有已选择和手动填写的ID；未在列表中的对象也不会被自动移除。'}));frag.append(box);
 }
 if(!scopeCatalog.loaded&&!scopeCatalog.loading)queueMicrotask(()=>fetchScopeCatalog(false));
 return frag;
}

function keyField(role){const holder=el('div'),obj={value:keys[role]||''};holder.className='field';const f=field(obj,'value',role==='breezeblue'?'BreezeBlue API Key（留空保留）':'API Key（留空保留原密钥）',{secret:true,placeholder:state.keyPresent[role]?'已配置 · 不回显':role==='breezeblue'?'尚未配置 · 请填写独立API Key':'未设置 · 使用默认密钥',hint:'密钥仅写入小主机专用文件，不会通过读取接口回显。'});f.querySelector('input').addEventListener('input',()=>{if(obj.value)keys[role]=obj.value;else delete keys[role];changed();});holder.append(f);return holder;}
function models(){const frag=document.createDocumentFragment(),m=draft.models,c=card('默认 OpenAI 兼容接口','文字和识图的独立接口留空时，使用此默认配置。');c.append(fields(field(m,'baseUrl','API 基础地址',{hint:'通常以 /v1 结尾，程序会追加 /chat/completions。'}),field(m,'timeoutSeconds','请求超时（秒）',{number:true,min:5,max:300}),keyField('default')));frag.append(c);
 for(const [role,key,title,desc] of [['chat','chatModel','文字对话','对话回复、群聊判断与素材选择。'],['vision','visionModel','主图片识别','先分析真实图片，再把观察结果交给文字模型。'],['fallback','fallbackVisionModel','备用图片识别','主识图失败时自动尝试。']]){const box=card(title,desc);box.classList.add('model-card');box.querySelector('.card-head').append(badge(role==='chat'?'文字':'视觉'));const route=m.routes?.[role]||{};const routeProxy={baseUrl:route.baseUrl||''};const endpoint=field(routeProxy,'baseUrl','独立 API 基础地址（可选）',{placeholder:'留空沿用默认接口'});endpoint.querySelector('input').addEventListener('input',()=>{m.routes??={};m.routes[role]??={};m.routes[role].baseUrl=routeProxy.baseUrl;changed();});box.append(fields(field(m,key,'模型名称'),endpoint,keyField(role)));frag.append(box);}return frag;}
function generation(){
 const g=draft.generation,creative=g.creativeImages,frag=document.createDocumentFragment();
 const shared=card('共享生图接口','两类图像共用接口与API Key，分别选择模型和触发策略。');shared.append(fields(field(g,'baseUrl','生图 API 基础地址（可选）',{placeholder:'留空沿用默认模型接口'}),keyField('generation')));frag.append(shared);
 const backup=g.backupRoute??={enabled:false,name:'KKKKK',baseUrl:'https://image.kuaipao.pro/v2',model:'gpt-image-2.5-1k',apiKeyFile:'.panel-generation-backup-key',supportsReference:false};
 const backupCard=card('备用生图线路','主线路返回429或服务端错误时尝试一次备用线路；不因超时自动重复生成。');backupCard.append(toggle(backup,'enabled','启用备用生图线路'),fields(field(backup,'name','线路名称'),field(backup,'baseUrl','备用 API 基础地址'),field(backup,'model','备用模型'),keyField('generationBackup')),notice(backup.supportsReference?'已验证带参考图生成，可用于表情包和对话创作图。':'目前仅用于无参考图的对话创作；参考图能力未验证。'));frag.append(backupCard);
 const sticker=card('① 表情包图像 · 生成并加入素材库','先复用已有表情；需要发图但没有合适素材时，使用固定鲸鲸参考生成、检查、入库并绑定关键词。');
 sticker.append(toggle(g,'enabled','启用表情图自动生成'),toggle(g,'proactiveGenerationEnabled','允许合适的对话主动生成缺少的表情','遵循主动配图概率、聊天冷却和语义判断；需要表情时才生成。'),notice('使用抱抱参考图和角色模板。明确索要表情或对话适合配表情时优先查库；文字可选，可生成无字纯图表情；明确要求配字时才必须有文字。新图通过角色、主题与文字策略检查后加入素材库并发送。'),fields(field(g,'model','表情图生成模型'),field(g,'referenceFiles','固定角色参考图',{area:true,array:true,lines:true,readonly:true}),field(g,'dailyLimit','每日表情生图上限',{number:true,min:1,max:200}),field(g,'minimumIntervalSeconds','表情生图最小间隔（秒）',{number:true,min:0,max:3600}),field(g,'timeoutSeconds','表情生图超时（秒）',{number:true,min:15,max:180}),field(g,'promptTemplate','表情图通用模板',{area:true,wide:true,cls:'persona',hint:'保留{title}和{scene}，替换素材主题与动作，固定角色和画风；主题名不代表必须写在图上，支持无字表情。'})));frag.append(sticker);
 const art=card('② 对话创作图像 · 直接发送并归档','例如“画一只大螃蟹”“绘制一幅山水画”“生成一张照片”。仅明确的图像创作要求触发。');
 art.append(toggle(creative,'enabled','启用明确绘图指令生成'),notice('根据本轮绘图要求生成画面，通过图片检查后发到当前聊天，保存到创作图像目录。创作图像独立归档，不进入表情素材库。'),fields(field(creative,'model','对话创作模型'),field(creative,'storageDirectory','创作图像保存目录',{readonly:true}),field(creative,'dailyLimit','每日创作图像上限',{number:true,min:1,max:200}),field(creative,'minimumIntervalSeconds','创作图像最小间隔（秒）',{number:true,min:0,max:3600}),field(creative,'timeoutSeconds','创作图像超时（秒）',{number:true,min:15,max:180}),field(creative,'promptTemplate','对话图像提示词模板',{area:true,wide:true,hint:'保留{request}，这里填入用户本轮明确的绘图要求。'})));frag.append(art,notice('修改需点击确定保存。后台新增表情素材后，旧草稿保存会提示版本冲突；重新读取后再编辑。'));return frag;
}

function voicePolicyCard(){const p=draft.policy.voice_policy??={enabled:false,reply_on_voice_request:true,reply_on_speak_request:true,reply_on_sing_request:true,proactive_probability:.1,respect_text_only:true,fallback_to_text:true,send_text_alongside:false,max_characters:250};const c=card('语音回复策略','明确要求优先；其他已决定回复的消息按主动概率选择语音，不会额外扩大聊天范围。');c.append(toggle(p,'enabled','启用语音回复'),toggle(p,'reply_on_voice_request','明确要求发语音时使用语音'),toggle(p,'reply_on_speak_request','明确要求说话、朗读时使用语音'),toggle(p,'reply_on_sing_request','明确要求唱歌时使用语音','目前仅有朗读能力，会如实说明不能唱出旋律。'),fields(field(p,'proactive_probability','主动语音概率（%）',{percent:true,number:true,min:0,max:100,hint:'普通回复初始为10%；明确请求不受此概率限制。'}),field(p,'max_characters','单条语音正文上限（字）',{number:true,min:50,max:600,hint:'同时限制音频不超过55秒；过长时按失败策略回退文字。'})),toggle(p,'respect_text_only','尊重只发文字、不要语音的要求'),toggle(p,'fallback_to_text','生成语音失败时回退文字','仅在尚未提交发送时回退；发送结果不明确时不自动重复发送。'),toggle(p,'send_text_alongside','发送语音时同时附带文字'));return c;}
let breezeCatalog={models:[],voices:[],nextPageToken:'',hasMore:false,search:'',voiceType:'all',revision:null};
function voice(){
 const v=draft.voice,frag=document.createDocumentFragment();
 const provider=card('语音服务','选择后仍需点击底部确定保存才会切换。');
 provider.append(fields(field(v,'provider','当前语音服务',{type:'select',values:['edge-tts','breezeblue'],hint:'edge-tts为现有小艺；breezeblue为新的云端语音服务。'})),notice('先在下方填写BreezeBlue API Key并保存，再读取模型和音色。选好后，将当前语音服务切换为breezeblue并再次确认保存。尚未切换时，小艺照常使用。'));
 frag.append(provider,breezeSettingsCard(),voicePolicyCard());
 const c=card('Edge TTS / 小艺参数','保留现有小艺声音；选择edge-tts或BreezeBlue失败回退时使用。');
 c.querySelector('.card-head').append(el('span','badge',state.capabilities.voice?'微信原生语音发送已验证':'语音发送待验证'));
 c.append(fields(field(v,'voice','发音人',{hint:'例如 zh-CN-XiaoyiNeural、zh-CN-XiaoxiaoNeural、zh-CN-YunxiNeural'}),field(v,'rate','语速',{hint:'-100% 到 +100%，例如 +2%'}),field(v,'pitch','音调',{hint:'-100Hz 到 +100Hz，例如 +0Hz'}),field(v,'volume','音量',{hint:'-100% 到 +100%，例如 +0%'})));
 frag.append(c,notice('已接入本地语音识别（最长120秒，识别可能有误）；当前不把语音朗读冒充带旋律演唱。BreezeBlue尚需填Key后进行实际合成验证。'));return frag;
}
function breezeSettingsCard(){
 const bb=draft.voice.breezeblue??={baseUrl:'https://api.breeze.blue/v1',modelId:'breeze-tts-2',voiceId:'',languageCode:'zh',instructions:'',guidanceScale:1,timeoutSeconds:35,fallbackToEdge:true};
 const c=card('BreezeBlue 接入','独立API Key、生成模型和音色Voice ID；读取目录不会生成语音。');
 c.querySelector('.card-head').append(el('span','badge'+(state.keyPresent.breezeblue?'':' off'),state.keyPresent.breezeblue?'Key已保存 · 待合成验证':'等待填写API Key'));
 c.append(fields(keyField('breezeblue'),field(bb,'baseUrl','BreezeBlue API地址',{readonly:true})));
 const toolbar=el('div','fields'),searchState={value:breezeCatalog.search},sourceState={value:breezeCatalog.voiceType};
 const search=field(searchState,'value','搜索音色',{placeholder:'昵称、音色ID或风格描述'}),source=field(sourceState,'value','音色来源',{type:'select',values:['all','default','personal'],hint:'all全部；default公共音色；personal你保存的音色。'});toolbar.append(search,source);c.append(toolbar);
 const actions=el('div','inline-actions');
 const read=button('读取模型和音色','secondary',()=>readBreeze(false));
 const more=button('加载更多音色','quiet',()=>readBreeze(true));more.hidden=!breezeCatalog.hasMore;
 const info=el('small','key-state',breezeCatalog.voices.length?'已读取'+breezeCatalog.voices.length+'个音色':'保存Key后点击读取，可选模型和音色将显示在下方。');actions.append(read,more,info);c.append(actions);
 async function readBreeze(append){
  if(!state.keyPresent.breezeblue){toast('请先填写BreezeBlue API Key，并点击确定保存。');return;}
  if(keys.breezeblue||JSON.stringify(bb)!==JSON.stringify(original.voice.breezeblue)){toast('目录使用已保存的BreezeBlue参数，请先保存或撤销本页相关修改。');return;}
  if(append&&(searchState.value!==breezeCatalog.search||sourceState.value!==breezeCatalog.voiceType)){toast('搜索条件已改变，请先重新读取。');return;}
  const requestRevision=state.revision;read.disabled=more.disabled=true;info.textContent='正在读取BreezeBlue目录…';
  try{
   const q=new URLSearchParams({search:searchState.value,voiceType:sourceState.value});
   if(append&&breezeCatalog.nextPageToken)q.set('pageToken',breezeCatalog.nextPageToken);
   const data=await api('/api/breezeblue/catalog?'+q);if(state.revision!==requestRevision)return;
   const voices=append?[...breezeCatalog.voices,...data.voices]:data.voices;
   breezeCatalog={...data,voices:[...new Map(voices.map(x=>[x.id,x])).values()],search:searchState.value,voiceType:sourceState.value,revision:state.revision};
   if(current==='voice')render();
  }catch(e){info.textContent=e.message;toast(e.message);}finally{read.disabled=more.disabled=false;}
 }
 function choose(obj,key,label,items,hint){
  const l=el('label','field');l.append(el('span','',label));const select=el('select');select.setAttribute('aria-label',label);
  const list=[...items];if(obj[key]&&!list.some(x=>x.id===obj[key]))list.unshift({id:obj[key],name:'已设置：'+obj[key]});
  if(!obj[key]){const blank=el('option','','请选择音色（或在下方填写Voice ID）');blank.value='';select.append(blank);}
  for(const item of list){const option=el('option','',item.name+' · '+item.id);option.value=item.id;select.append(option);}
  select.value=obj[key]||'';select.addEventListener('change',()=>{obj[key]=select.value;render();changed();});l.append(select,el('small','',hint));return l;
 }
 const presets=[{id:'breeze-tts-2',name:'Breeze TTS 2（中文/英文）'},{id:'breeze-tts-2-multilingual',name:'Breeze TTS 2 Multilingual'}];
 c.append(fields(choose(bb,'modelId','BreezeBlue生成模型',breezeCatalog.models.length?breezeCatalog.models:presets,'预置项来自官方文档，实际可用列表以保存Key后读取为准。'),choose(bb,'voiceId','BreezeBlue音色选择',breezeCatalog.voices,'选择后填入对应Voice ID，确认保存后使用。'),field(bb,'voiceId','音色Voice ID（可手动填写）',{placeholder:'voc_…',hint:'支持官网已有音色或你设计并保存的音色。'}),field(bb,'languageCode','合成语言',{hint:'默认zh中文；en英文；留空由模型处理。读取音色时使用已保存的语言筛选。'}),field(bb,'instructions','演绎指令（可选）',{area:true,wide:true,hint:'与台词使用相同语言，例如：自然轻柔、有一点调皮，不要播音腔。'}),field(bb,'guidanceScale','演绎指令强度',{number:true,min:1,max:10,step:.1}),field(bb,'timeoutSeconds','BreezeBlue超时（秒）',{number:true,min:5,max:35})));
 c.append(toggle(bb,'fallbackToEdge','BreezeBlue生成失败时使用小艺兜底','不会自动重复请求BreezeBlue；备用小艺也失败时仍按回复策略处理。'));return c;
}

function catalog(){const frag=document.createDocumentFragment(),cat=draft.catalog,p=draft.policy.sticker_policy,c=card('素材发送策略','触发词用于本地检索，描述帮助模型判断图片是否符合当前话题。');c.append(toggle(cat,'enabled','启用素材库'),toggle(p,'direct_send_on_request','明确索图时直接匹配并发送','仍需有可用匹配；不会把没有的图片说成已经发出。'),toggle(p,'semantic_matching','按话题语义选择素材'),toggle(p,'avoid_repeated_stickers','主动配图避免连续重复'),fields(field(p,'proactive_probability','主动配图机会（%）',{percent:true,number:true,min:0,max:100}),field(cat,'chatCooldownSeconds','同聊天主动配图冷却（秒）',{number:true,min:0,max:86400}),field(cat,'globalCooldownSeconds','全局主动配图冷却（秒）',{number:true,min:0,max:86400})));frag.append(c);
 const actions=el('div','top-actions');actions.append(el('h2','',`素材库 / ${cat.items.length}`));const upload=el('input');upload.type='file';upload.accept='image/png,image/jpeg,image/webp,image/gif';upload.multiple=true;upload.hidden=true;upload.addEventListener('change',async()=>{try{for(const file of upload.files){if(file.size>8*1024*1024)throw Error('单张图片不能超过8MB');if(uploads.length>=30)throw Error('单次最多上传30张');const ext={'image/png':'png','image/jpeg':'jpg','image/webp':'webp','image/gif':'gif'}[file.type];if(!ext)throw Error('只支持PNG、JPEG、WebP和GIF');const data=await new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(r.result);r.onerror=reject;r.readAsDataURL(file);});const id='upload-'+Array.from(crypto.getRandomValues(new Uint8Array(8)),b=>b.toString(16).padStart(2,'0')).join(''),name=id+'.'+ext;uploads.push({file:name,base64:data.split(',')[1],preview:data});cat.items.push({id,file:name,enabled:true,description:file.name.replace(/\.[^.]+$/,''),tags:[]});}render();changed();}catch(e){toast(e.message);render();changed();}});actions.append(upload,button('+ 上传素材','secondary',()=>upload.click()));frag.append(actions,notice('明确索图先匹配触发词；普通配图还受概率、话题适配、冷却与去重影响。每张图的描述可补充「适合何时使用」及「不适合何时使用」。删除素材会在保存时备份后移出素材库。'));
 const grid=el('div','assets-grid');cat.items.forEach((item,index)=>{const asset=el('article','asset'),imageBox=el('div','asset-image'),img=el('img');img.src=uploads.find(x=>x.file===item.file)?.preview||'/media/'+encodeURIComponent(item.file);img.alt=item.description||item.id;img.loading='lazy';imageBox.append(img);const body=el('div','asset-body'),top=el('div','asset-top');top.append(el('strong','',item.id));const enabled=el('label','inline-actions'),check=el('input');check.type='checkbox';check.checked=item.enabled!==false;check.addEventListener('change',()=>{item.enabled=check.checked;changed();});enabled.append(check,el('small','', '启用'));top.append(enabled);body.append(top,field(item,'id','素材ID'),field(item,'description','画面与使用场景',{area:true}),field(item,'tags','触发词',{array:true,area:true,hint:'顿号或逗号分隔，保存后自动更新检索索引。'}));const bottom=el('div','asset-bottom');bottom.append(el('span','',uploads.some(x=>x.file===item.file)?'待上传 · 尚未保存':item.file),button('删除','quiet danger',()=>{cat.items.splice(index,1);uploads=uploads.filter(x=>x.file!==item.file);render();changed();}));body.append(bottom);asset.append(imageBox,body);grid.append(asset);});frag.append(grid);if(!cat.items.length)frag.append(el('div','empty','素材库为空，点击上传添加第一张图片。'));return frag;}
sections.splice(1,0,['account','◉','微信账号','微信账号与登录状态。','查看微信是否在线，恢复登录或管理当前登录会话。']);
let accountState=null,accountError='',accountBusy=false,accountLoading=false,accountTimer=null,accountQR=null;
const attemptLabels={starting:'正在启动登录',resuming:'正在恢复登录',awaiting_approval:'请在手机微信确认登录',authenticating:'正在验证登录',succeeded:'操作已完成',failed:'操作失败，请重试',cancelled:'登录已取消',canceled:'登录已取消',expired:'登录已过期，请重试',queued:'操作已排队',running:'正在处理'};
function accountPending(){return accountState?.attempt&&!['succeeded','failed','cancelled','canceled','expired'].includes(accountState.attempt.state);}
function updateWechatBadge(){const online=!accountError&&accountState?.authenticated&&accountState.connection==='online';const n=$('#wechat-service');n.textContent=accountError?'微信状态未知':!accountState?'微信状态读取中':online?'● 微信在线':'○ 微信未在线';n.classList.toggle('off',!online);}
async function refreshAccount(){
 if(accountLoading||$('#workspace').hidden)return;
 accountLoading=true;
 try{
  accountState=await api('/api/wechat/status');accountError='';
  const op=accountState.attempt;
  if(accountPending()&&op.qrAvailable){
   const key=op.id+':'+op.qrGeneration;
   if(accountQR?.key!==key){accountQR=null;const data=await api('/api/wechat/qr');accountQR={key,image:data.image};}
  }else accountQR=null;
 }catch(e){accountError=e.message;accountQR=null;}
 finally{accountLoading=false;updateWechatBadge();if(current==='account'&&!$('#workspace').hidden&&!busy)render();scheduleAccount();}
}
function scheduleAccount(){clearTimeout(accountTimer);if(!$('#workspace').hidden)accountTimer=setTimeout(refreshAccount,document.hidden?30000:accountPending()?2000:15000);}
async function accountAction(action){
 if(accountBusy||busy)return;
 if(action==='logout'&&!window.confirm('退出微信后，鲸鲸将停止收发微信消息，直到重新登录。确定退出微信？'))return;
 accountBusy=true;if(current==='account')render();
 try{await api('/api/wechat/action',{action});accountQR=null;toast(action==='logout'?'已提交退出微信操作':action==='cancel'?'已提交取消登录':'已发起登录，请查看下方进度。');}
 catch(e){toast(e.message);}
 finally{accountBusy=false;await refreshAccount();if(current==='account')render();}
}
function account(){
 const frag=document.createDocumentFragment(),c=card('微信登录状态','账号操作即时生效；页面中的配置草稿会保留。');
 const refresh=button(accountLoading?'正在读取…':'刷新状态','secondary',refreshAccount);refresh.disabled=accountLoading||accountBusy;c.querySelector('.card-head').append(refresh);
 if(accountError)c.append(notice(accountError+'；下方旧状态仅供参考。',true));
 if(accountState){
  const online=!accountError&&accountState.authenticated&&accountState.connection==='online';
  c.append(badge(accountError?'状态未知':online?'微信在线':'微信未在线'));
  for(const [label,value] of [['微信账号',accountState.ownUsername||accountState.alias||'尚未登录'],['连接状态',accountError?'读取失败':online?'已连接':accountState.authenticated?'已登录，连接尚未恢复':'需要重新登录'],['消息接收',accountError?'未知':accountState.incomingTransport==='native_push'?'实时接收已连接':'尚未连接'],['最近检查',new Date(accountState.checkedAt*1000).toLocaleString('zh-CN')]]){const row=el('div','route-status');row.append(el('b','',label),el('span','',value));c.append(row);}
  if(!accountError&&!online)c.append(notice('微信未在线时无法正常收发消息。点击重新登录；如需二维码，可选择扫码登录。',true));
 }
 const actions=el('div','account-actions');
 for(const [action,label,style] of [['login','重新登录','primary'],['qr-login','扫码登录','secondary'],['cancel','取消登录','secondary'],['logout','退出微信','quiet danger']]){
  const b=button(label,style,()=>accountAction(action));
  b.disabled=accountBusy||accountLoading||!!accountError||!accountState||(action==='cancel'?!accountPending()||accountState.attempt.kind==='logout':!!accountPending()||(['login','qr-login'].includes(action)&&accountState.authenticated&&accountState.connection==='online'));
  actions.append(b);
 }
 c.append(actions);frag.append(c);
 const op=accountState?.attempt;
 if(op){const progress=card(op.kind==='logout'?'退出微信进度':'登录进度',attemptLabels[op.state]||'正在处理，请稍候。');
  progress.setAttribute('aria-live','polite');
  if(accountPending()&&op.kind!=='logout')progress.append(notice('请打开手机微信，留意登录确认。如出现二维码，请用手机微信扫描并确认。登录等待约五分钟，过期后可重新发起。'));
  if(op.phoneNetworkCheck)progress.append(notice('请让手机与小主机连接同一网络，并在手机微信上完成确认。',true));
  if(accountQR){const img=el('img','account-qr');img.src=accountQR.image;img.alt='微信登录二维码，请使用手机微信扫描';progress.append(img);}
  frag.append(progress);
 }
 return frag;
}
const views={overview,account,persona,relationships,policy,scope,models,generation,voice,catalog};
function render(){current=location.hash.slice(1)||'overview';if(!views[current])current='overview';const s=sections.find(x=>x[0]===current);$('#crumb').textContent=s[2];$('#page-title').textContent=s[3];$('#page-desc').textContent=s[4];$('#nav').replaceChildren();for(const [id,icon,label] of sections){const a=el('a',id===current?'active':'');a.href='#'+id;a.append(el('span','',icon),document.createTextNode(label));$('#nav').append(a);}$('#content').replaceChildren(views[current]());changed();}
function reset(){draft=clone(original);uploads=[];keys={};render();changed();}
$('#login-form').addEventListener('submit',async event=>{event.preventDefault();const b=event.target.querySelector('button');b.disabled=true;$('#login-error').textContent='';try{await api('/api/login',{password:$('#password').value});$('#password').value='';await load();}catch(e){$('#login-error').textContent=e.message;}finally{b.disabled=false;}});
$('#reload').addEventListener('click',async()=>{if(dirty()){toast('请先保存或撤销页面中的修改，再重新读取。');return;}try{await load();toast('已重新读取当前配置');}catch(e){toast(e.message);}});
$('#discard').addEventListener('click',()=>{reset();toast('页面修改已撤销，未写入小主机');});
$('#save').addEventListener('click',()=>{if(!dirty()||busy)return;const changedSections=Object.keys(draft).filter(k=>JSON.stringify(draft[k])!==JSON.stringify(original[k]));$('#change-summary').replaceChildren(...changedSections.map(k=>badge(sections.find(x=>x[0]===k)?.[2]||k)));if(Object.keys(keys).length)$('#change-summary').append(badge('接口密钥'));$('#confirm').showModal();});
$('#cancel-save').addEventListener('click',()=>$('#confirm').close());
$('#confirm').addEventListener('cancel',event=>{if(busy)event.preventDefault();});
$('#confirm-save').addEventListener('click',async()=>{if(busy)return;busy=true;$('#confirm-save').disabled=true;$('#cancel-save').disabled=true;$('#content').inert=true;$('#nav').inert=true;changed();try{const result=await api('/api/save',{revision:state.revision,config:draft,keys,uploads:uploads.map(({file,base64})=>({file,base64}))});$('#confirm').close();await load();toast(result.message+(result.backup?'\n备份：'+result.backup:''));}catch(e){$('#confirm').close();toast('未保存：'+e.message);}finally{busy=false;$('#confirm-save').disabled=false;$('#cancel-save').disabled=false;$('#content').inert=false;$('#nav').inert=false;changed();}});
$('#logout').addEventListener('click',async()=>{if(dirty()){toast('请先保存或撤销修改，再退出登录。');return;}try{await api('/api/logout',{});showLogin();}catch(e){toast(e.message);}});
window.addEventListener('hashchange',()=>{if(draft&&!busy){render();if(current==='account')refreshAccount();}});
window.addEventListener('beforeunload',event=>{if(dirty()){event.preventDefault();event.returnValue='';}});
load().catch(e=>{showLogin();if(e.message!=='请先登录')$('#login-error').textContent=e.message;});
