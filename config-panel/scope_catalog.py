"""Selectable chat catalog. Never writes reply configuration or sends messages."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time

REFRESH_LOCK=threading.Lock()
from identity import self_account_id

SELF_ID = self_account_id()

def wx(root,deadline,*args):
    remaining=deadline-time.monotonic()
    if remaining<=0:
        raise TimeoutError('Catalog deadline')
    command=['docker','compose','exec','-T','--interactive=false','wechat','wx',
        '--token-file','/run/secrets/wechat-api-token','--account','validation','--json',*args]
    result=subprocess.run(command,cwd=root,capture_output=True,text=True,timeout=min(20,remaining))
    if result.returncode:
        raise ValueError('Catalog unavailable')
    return json.loads(result.stdout)

def partial_coverage(coverage):
    if isinstance(coverage,dict):
        return bool(coverage.get('partial'))
    return isinstance(coverage,str) and ('partial' in coverage or 'unverified' in coverage)

def entries(root,kind,deadline):
    items={}
    partial=False
    cursor=None
    seen=set()
    for _ in range(100):
        args=[kind,'list','--limit','100']
        if cursor:
            args+=['--cursor',cursor]
        page=wx(root,deadline,*args)
        partial=partial or partial_coverage(page.get('coverage'))
        for item in page.get('items',[]):
            ident=item.get('id')
            if kind=='chats' and str(item.get('peerId','')).endswith('@chatroom'):
                ident=item['peerId']
            if not isinstance(ident,str) or not ident or ident==SELF_ID:
                continue
            if kind=='contacts':
                category=(item.get('classification') or {}).get('category')
                if ident.endswith('@chatroom') or ident in ('filehelper','fmessage','medianote','floatbottle','newsapp') or category not in (None,'unknown','person','contact','friend','individual'):
                    continue
            elif not ident.endswith('@chatroom') or item.get('isInGroup') is False:
                continue
            name=item.get('displayName') or item.get('name') or item.get('nickname') or ident
            items[ident]={'id':ident,'displayName':name,'nickname':item.get('nickname') or name}
        cursor=page.get('nextCursor')
        if not cursor:
            return sorted(items.values(),key=lambda x:(x['displayName'].casefold(),x['id'])),partial
        if cursor in seen:
            raise ValueError('Catalog pagination loop')
        seen.add(cursor)
    raise ValueError('Catalog page limit')

def cached(root):
    try:
        data=json.loads((Path(root)/'.scope-catalog.json').read_text())
        if isinstance(data.get('contacts'),list) and isinstance(data.get('groups'),list):
            return data
    except (OSError,ValueError,AttributeError):
        pass
    return None

def discover_groups(root,listed,deadline,refresh=False):
    """New groups can have messages before appearing in the group catalog."""
    groups={item['id']:item for item in listed}
    warnings=[]
    partial=False
    try:
        conversations,partial=entries(root,'chats',deadline)
    except (OSError,ValueError,subprocess.TimeoutExpired,TimeoutError):
        return listed,True,['会话列表暂时读取失败，新群可能尚未显示；请稍后刷新。']
    fetched=0
    for chat in conversations:
        ident=chat['id']
        if ident in groups:
            continue
        try:
            if refresh and fetched<20:
                fetched+=1
                result=wx(root,deadline,'groups','refresh',ident,'--wait','5')
                if result.get('state')!='succeeded':
                    partial=True
            details=wx(root,deadline,'groups','get',ident)
            if details.get('isInGroup') is False:
                continue
            name=details.get('name') or details.get('displayName') or chat['displayName']
            groups[ident]={'id':ident,'displayName':name,'nickname':name}
            if name==ident:
                partial=True
        except (OSError,ValueError,subprocess.TimeoutExpired,TimeoutError):
            # Keep the discovered ID selectable even when its name is unavailable.
            groups[ident]=chat
            partial=True
    if partial:
        warnings.append('部分新群的名称或成员状态尚未确认，已保留能读取到的会话；可稍后再次刷新。')
    return sorted(groups.values(),key=lambda x:(x['displayName'].casefold(),x['id'])),partial,warnings

def catalog(root,refresh=False):
    root=Path(root)
    previous=cached(root)
    if not refresh and previous is not None:
        return previous
    if not REFRESH_LOCK.acquire(blocking=False):
        raise ValueError('联系人与群聊正在刷新，请稍后重试')
    try:
        data={'contacts':[],'groups':[],'partial':False,'warnings':[],
            'readAt':time.time(),'refreshed':bool(refresh)}
        deadline=time.monotonic()+65
        for kind,label in (('contacts','联系人'),('groups','群聊')):
            if refresh:
                try:
                    result=wx(root,deadline,kind,'sync','--wait','8')
                    if result.get('state')!='succeeded' or partial_coverage(result.get('coverage')):
                        data['warnings'].append(label+'同步可能尚未完成，当前展示已能读取的记录。')
                        data['partial']=True
                except (OSError,ValueError,subprocess.TimeoutExpired,TimeoutError):
                    data['warnings'].append(label+'同步暂未完成，已尝试读取现有记录。')
                    data['partial']=True
            try:
                data[kind],partial=entries(root,kind,deadline)
                if kind=='groups':
                    data[kind],discovery_partial,warnings=discover_groups(root,data[kind],deadline,refresh)
                    partial=partial or discovery_partial
                    data['warnings'].extend(warnings)
                data['partial']=data['partial'] or partial
            except (OSError,ValueError,subprocess.TimeoutExpired,TimeoutError):
                data[kind]=(previous or {}).get(kind,[])
                data['partial']=True
                data['warnings'].append(label+'读取失败，保留上次列表；可稍后重试或手动填写ID。')
        if refresh:
            fd,path=tempfile.mkstemp(prefix='.scope-catalog-',dir=root)
            try:
                with os.fdopen(fd,'w',encoding='utf-8') as stream:
                    json.dump(data,stream,ensure_ascii=False)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(path,root/'.scope-catalog.json')
            finally:
                Path(path).unlink(missing_ok=True)
        return data
    finally:
        REFRESH_LOCK.release()
