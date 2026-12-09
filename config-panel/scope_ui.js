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
