"""Resolve real WeChat mentions from current members; never trust model IDs."""
import json
from pathlib import Path
import re
import time

import paths

def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def mention_intent(text):
    if re.search(r'(?:不要|不用|别|不必).{0,8}(?:@|艾特|提醒|通知)|以后.{0,20}(?:叫|喊|称呼)|举例|引用|假设',text):
        return None
    if re.search(r'(?:帮我|帮忙|请|可以|能不能|麻烦|你|鲸鲸|再|记得|直接).{0,8}(?:@|艾特)|^(?:@一下|@下|艾特)',text):
        return 'explicit'
    if re.search(r'(?:帮我|帮忙|替我|代我|麻烦).{0,4}(?:问|提醒|通知|告诉)|(?:你|鲸鲸|请)[，,\s]*(?:问|提醒|通知|告诉)(?:一下|下|一声)?',text):
        return 'relay'
    return None

def fetch_members(wx,chat):
    wx('groups','members','refresh',chat)
    members=[]
    cursor=None
    while True:
        args=['groups','members','list',chat]
        if cursor:
            args += ['--cursor',cursor]
        page=wx(*args)
        members.extend(page.get('items',[]))
        cursor=page.get('nextCursor')
        if not cursor:
            return members

def aliases(members,people,self_id):
    result={}
    for member in members:
        mid=member.get('id')
        if not mid or mid==self_id:
            continue
        person=people.get(mid,{})
        names=[member.get(k) for k in ('displayName','nickname','mentionName')]
        names += [person.get(k) for k in ('addressAs','nickname','familiarName','realName')]
        for name in names:
            if isinstance(name,str) and name.strip() and name not in ('未指定','未命名群成员'):
                result.setdefault(name.strip(),set()).add(mid)
    return result

def named_targets(text,index):
    spans=[]
    for name in index:
        for match in re.finditer(re.escape(name),text):
            spans.append((match.start(),match.end(),name))
    accepted=[]
    for start,end,name in sorted(spans,key=lambda v:-(v[1]-v[0])):
        if not any(start<b and end>a for a,b,_ in accepted):
            accepted.append((start,end,name))
    result=[]
    for _,_,name in sorted(accepted):
        if len(index[name])!=1:
            return [],True
        mid=next(iter(index[name]))
        if mid not in result:
            result.append(mid)
    return result,False

def directed_target(answer,index,sender=None):
    for name in sorted(index,key=len,reverse=True):
        if re.match(r'^'+re.escape(name)+r'[，,：:\s]',answer.strip()):
            ids=index[name]
            return list(ids) if len(ids)==1 and sender not in ids else []
    return []

def plan_mentions(text,msg,members,people,settings,prior,context=None,now=None):
    kind=mention_intent(text)
    plan={'requested':bool(kind),'targets':[],'labels':[],'reply':None,'notice':None}
    if not kind:
        return plan
    if re.search(r'@所有人|艾特所有人|@全体|艾特全体',text):
        plan['notice']='请指定要提醒的群成员，我这次没有@所有人。'
        return plan
    self_id=settings['selfAccountId']
    index=aliases(members,people,self_id)
    member_ids={m.get('id') for m in members}
    raw=msg.get('mentions') or {}
    targets=[]
    if raw.get('state')=='known':
        targets=list(dict.fromkeys(x for x in raw.get('userIds',[]) if x!=self_id))
        if any(x not in member_ids for x in targets):
            plan['notice']='没能确认被@的对象还在这个群里，这次先不提醒。'
            return plan
    if not targets:
        targets,ambiguous=named_targets(text,index)
        if ambiguous:
            plan['notice']='这个称呼对应不止一位群成员，请直接@你要找的那位。'
            return plan
    previous=None
    for row in reversed(prior[-12:]):
        if row.get('role')!='assistant':
            continue
        answer=row.get('content','')
        addressed=directed_target(answer,index)
        if addressed and (not targets or any(x in addressed for x in targets)):
            previous=answer
            if not targets and context and 0<= (time.time() if now is None else now)-context['at']<=settings.get('contextSeconds',600) and re.search(r'(?:@|艾特).{0,6}(?:他|她|一下|下)|提醒.{0,3}(?:他|她)',text):
                targets=addressed
            break
    now=time.time() if now is None else now
    if not targets and context and 0<=now-context['at']<=settings.get('contextSeconds',600) and re.search(r'他|她|刚才|上面',text):
        targets=[x for x in context['targets'] if x in member_ids and x!=self_id]
        previous=context.get('body')
    if not targets:
        plan['notice']='你想让我@哪位？可以直接@对方，或者说一下我认识的称呼。'
        return plan
    if len(targets)>settings.get('maxMembersPerReply',3):
        plan['notice']='这次要提醒的人比较多，请分开指定。'
        return plan
    plan['targets']=targets
    plan['labels']=[people.get(mid,{}).get('addressAs') or next((m.get('displayName') for m in members if m.get('id')==mid),None) or '这位群友' for mid in targets]
    # A pure "@ him, he may not have seen it" request resends the directed
    # question directly; it does not depend on another successful model call.
    if kind=='explicit' and not re.search(r'问|提醒.{0,8}(?:明天|今天|开会)|通知|告诉|转告',text):
        plan['reply']=previous or '请看一下上面的消息。'
    return plan

def prepare_mention_plan(root,wx,msg,prior,context=None):
    root=Path(root)
    settings=read(root/'mention-policy.json')
    if not settings.get('enabled'):
        return {'requested':False,'targets':[],'labels':[],'reply':None,'notice':None}
    people={p['id']:p for p in read(root/paths.RELATIONSHIPS)['people']}
    members=fetch_members(wx,msg['threadId'])
    return plan_mentions(msg.get('body',''),msg,members,people,settings,prior,context)

def automatic_mention_ids(root,wx,msg,answer,known_members):
    root=Path(root)
    settings=read(root/'mention-policy.json')
    if not settings.get('enabled') or not settings.get('automaticDirectedQuestions',True):
        return []
    if not re.search(r'[？?]|要不要|是不是|准备|打算|想不想',answer):
        return []
    people={p['id']:p for p in read(root/paths.RELATIONSHIPS)['people']}
    index=aliases(known_members,people,settings['selfAccountId'])
    ids=directed_target(answer,index,msg.get('senderId'))
    if not ids:
        return []
    # Check current membership again before notifying a third party.
    current={m.get('id') for m in fetch_members(wx,msg['threadId'])}
    return [mid for mid in ids if mid in current]

def mention_args(ids):
    return [part for mid in dict.fromkeys(ids) for part in ('--mention',mid)]
