
from pathlib import Path as _LayoutPath
import sys as _layout_sys
PROJECT_ROOT = _LayoutPath(__file__).resolve().parents[2]
_layout_sys.path.insert(0, str(PROJECT_ROOT))

import ast
import hashlib
import json
from pathlib import Path
import random
import sqlite3
import tempfile
import time
from outgoing_mentions import (mention_intent,plan_mentions,automatic_mention_ids,
    prepare_mention_plan,mention_args)

settings={'enabled':True,'selfAccountId':'bot','contextSeconds':600,'maxMembersPerReply':3,'automaticDirectedQuestions':True}
members=[{'id':'horse','displayName':'抖落三两'},{'id':'sister','displayName':'樱月'},{'id':'bot','displayName':'鲸鲸'}]
people={'horse':{'id':'horse','nickname':'抖落三两','addressAs':'小马弟弟'},'sister':{'id':'sister','addressAs':'樱月姐姐'}}
prior=[{'role':'assistant','content':'小马弟弟，樱月姐姐让我来问一下，你今晚打算吃点什么呀？'}]
message={'senderId':'sister','threadId':'group@chatroom','direction':'incoming','type':1,'mentions':{'state':'known','userIds':[]}}
text='鲸鲸，你可以@一下小马弟弟，他可能没看到'
plan=plan_mentions(text,message,members,people,settings,prior)
assert plan['targets']==['horse'] and plan['reply']==prior[-1]['content']
assert plan_mentions('你问一下小马弟弟晚上准备吃什么',message,members,people,settings,prior)['targets']==['horse']
assert mention_intent('不要@小马弟弟') is None
assert mention_intent('鲸鲸，以后看到@抖落三两就叫他小马弟弟') is None
assert mention_intent('小马弟弟在哪家公司呀') is None
assert plan_mentions('鲸鲸，你@一下不存在的人',message,members,people,settings,prior)['notice']
assert not plan_mentions('鲸鲸，你@一下他',message,members,people,settings,prior)['targets']
ctx={'targets':['horse'],'body':prior[-1]['content'],'at':100}
assert plan_mentions('鲸鲸，你@一下他',message,members,people,settings,prior,ctx,now=110)['targets']==['horse']
assert not plan_mentions('鲸鲸，你@一下他',message,members,people,settings,prior,ctx,now=800)['targets']
collision=members+[{'id':'other','displayName':'小马弟弟'}]
assert plan_mentions(text,message,collision,people,settings,prior)['notice']
actual=dict(message,mentions={'state':'known','userIds':['horse','bot']})
assert plan_mentions(text,actual,collision,people,settings,prior)['targets']==['horse']
missing=dict(message,mentions={'state':'known','userIds':['not-in-group']})
assert not plan_mentions(text,missing,members,people,settings,prior)['targets']
assert not plan_mentions('鲸鲸，帮我@所有人',message,members,people,settings,prior)['targets']
assert mention_args(['horse','horse','sister'])==['--mention','horse','--mention','sister']

with tempfile.TemporaryDirectory() as temp:
    root=Path(temp)
    (root/'mention-policy.json').write_text(json.dumps(settings))
    (root/'config').mkdir(exist_ok=True)
    (root/'config/relationships.json').write_text(json.dumps({'people':list(people.values())},ensure_ascii=False))
    sends=[]
    incoming=dict(message,body=text,id='first')
    def wx(*args):
        if args[:2]==('messages','get'): return incoming
        if args[:3]==('groups','members','refresh'): return {}
        if args[:3]==('groups','members','list'): return {'items':members}
        if args[:2]==('messages','send'):
            sends.append(args)
            return {'state':'accepted'}
        raise AssertionError(args)
    assert automatic_mention_ids(root,wx,message,prior[-1]['content'],members)==['horse']
    assert automatic_mention_ids(root,wx,dict(message,senderId='horse'),prior[-1]['content'],members)==[]
    assert automatic_mention_ids(root,wx,message,'我觉得小马弟弟说得有道理。',members)==[]
    # Newly learned/manual address changes resolve on the next request.
    renamed={'people':[dict(people['horse'],addressAs='马马'),people['sister']]}
    (root/'config/relationships.json').write_text(json.dumps(renamed,ensure_ascii=False))
    assert prepare_mention_plan(root,wx,dict(message,body='鲸鲸，你@一下马马'),[])['targets']==['horse']
    (root/'config/relationships.json').write_text(json.dumps({'people':list(people.values())},ensure_ascii=False))
    source=PROJECT_ROOT/'wechat_autoreply.py'
    tree=ast.parse(source.read_text())
    handler=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='handle')
    d=sqlite3.connect(':memory:')
    d.executescript('CREATE TABLE handled(id TEXT PRIMARY KEY,status TEXT);CREATE TABLE active_group_turn(chat TEXT PRIMARY KEY,sender TEXT,at REAL);CREATE TABLE mention_turns(chat TEXT PRIMARY KEY,targets TEXT,body TEXT,at REAL);')
    class FakePipe:
        def reply(self,text,image,identity,history,**kwargs):
            if json.loads(identity)['outgoingMentionTargets']:
                assert '小马弟弟' in json.loads(identity)['outgoingMentionTargets']
                return {'reply':'小马弟弟，今晚准备吃什么呀？'}
            return {'reply':'普通文字回复。'}
    ns=dict(ROOT=root,db=d,people=dict(people),roster_cache={},wx=wx,learn_introduction=lambda *a:None,
        history=lambda c:list(prior),load_policy=lambda:{'groups':{},'voice_policy':{}},refers_to_image=lambda t:False,
        voice_mode=lambda *a:None,known_group_members=lambda c:members,classify_image_request=lambda t:None,
        pending_creation_subject=lambda *a:None,
        json=json,hashlib=hashlib,time=time,random=random,natural_text=lambda t:t,remember=lambda *a:None,
        mention_intent=mention_intent,prepare_mention_plan=prepare_mention_plan,automatic_mention_ids=automatic_mention_ids,
        mention_args=mention_args,pipe=FakePipe(),maybe_send_asset=lambda *a:None)
    from inbound_tools import history_requested, search_history, transcribe_voice, refers_to_voice, recent_voice_context
    ns.update(refers_to_voice=refers_to_voice,recent_voice_context=recent_voice_context,history_requested=history_requested,search_history=search_history,transcribe_voice=transcribe_voice)
    ns['is_quote'] = lambda message: False
    ns['emit'] = lambda *args, **kwargs: None
    ns['resolve_research_plan'] = lambda *args: None
    ns['span'] = lambda *args, **kwargs: __import__('contextlib').nullcontext()
    ns.update(is_sticker=lambda m: isinstance(m,dict) and m.get('type')==47, STICKER_TYPE=47, sticker_unavailable_text=lambda: '')
    ns['self_account_id'] = lambda: ''
    exec(compile(ast.Module(body=[handler],type_ignores=[]),'handler','exec'),ns)
    config={'groupIds':['group@chatroom'],'privateIds':['private']}
    def handle(mid):
        ns['handle']({'data':{'direction':'incoming','threadId':incoming['threadId'],'messageId':mid}},config)
    handle('first')
    handle('first')
    assert len(sends)==1 and '--mention' in sends[-1] and sends[-1][sends[-1].index('--mention')+1]=='horse'
    assert d.execute('SELECT targets FROM mention_turns').fetchone()[0]=='["horse"]'
    incoming=dict(message,body='鲸鲸，你问一下小马弟弟晚上准备吃什么',id='relay')
    handle('relay')
    assert '--mention' in sends[-1]
    incoming=dict(message,body='鲸鲸，帮我@不认识的人',id='unknown')
    handle('unknown')
    assert '--mention' not in sends[-1] and '哪位' in sends[-1][4]
    incoming=dict(message,threadId='private',body='鲸鲸，你@一下小马弟弟',id='private')
    handle('private')
    assert '--mention' not in sends[-1]
print('PASS: screenshot resend, relay, real mention flags, dedupe, current membership, ambiguity, negatives, aliases, fresh context, auto directed questions, private chats and newly learned names. All sends mocked.')
