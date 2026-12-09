
from pathlib import Path as _LayoutPath
import sys as _layout_sys
PROJECT_ROOT = _LayoutPath(__file__).resolve().parents[2]
_layout_sys.path.insert(0, str(PROJECT_ROOT))

import ast
import base64
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import random
import sqlite3
import tempfile
import time
from unittest.mock import patch
import inbound_quotes as q
import model_pipeline as model
from reply_format import clean_history

people={'dad':{'id':'dad','nickname':'爸爸账号','addressAs':'爸爸'},'mom':{'id':'mom','addressAs':'妈妈'}}
message=dict(id='current',senderId='mom',threadId='chat',direction='incoming',type=49,appMessageType=57,body='鲸鲸可以看到引用内容吗',
    quote={'type':1,'senderId':'dad','serverId':'123','direction':'incoming','embeddedText':'鲸鲸会做番茄牛腩吗'})
def forbidden(*a,**kw):raise AssertionError('Unexpected external or nearby-image lookup')
context,image=q.resolve_quote(forbidden,message,people)
assert context['text']=='鲸鲸会做番茄牛腩吗' and context['author']=='爸爸' and image is None
assert message['body']=='鲸鲸可以看到引用内容吗'

# Pin the bot's own account id: this test must not depend on deployment config.
SELF='self-account'; q.SELF_ID=SELF
image_quote=dict(message,quote={'type':3,'senderId':SELF,'serverId':'555','direction':'outgoing','embeddedImage':True})
original={'id':'original','threadId':'chat','serverId':'555','senderId':SELF,'type':3,'direction':'outgoing'}
calls=[]
def wx(*args):
    calls.append(args)
    if '--cursor' not in args:
        return {'items':[dict(original,id='wrong-chat',threadId='other'),dict(original,id='wrong-sender',senderId='dad'),dict(original,id='nearby',serverId='999')], 'nextCursor':'second'}
    return {'items':[original]}
context,image=q.resolve_quote(wx,image_quote,people)
assert image==original and context['authorIsAssistant'] and context['imageStatus']=='located'
assert len(calls)==2 and all(a[:3]==('messages','list','chat') for a in calls)
with patch.object(q,'exact_original',return_value=None):
    unresolved,none=q.resolve_quote(forbidden,image_quote,people)
    assert none is None and unresolved['imageStatus']=='unavailable'
assert q.exact_original(forbidden,dict(image_quote,quote={'type':3})) is None
with patch.object(q,'exact_original',side_effect=RuntimeError):
    unresolved,none=q.resolve_quote(forbidden,image_quote,people)
    assert unresolved['lookupError']=='RuntimeError' and none is None

with tempfile.TemporaryDirectory() as temp:
    root=Path(temp)
    (root/'config').mkdir(exist_ok=True)
    (root/'config/persona.md').write_text('你是鲸鲸，依据真实取得的内容回答。')
    image_file=root/'quoted.png'
    image_file.write_bytes(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='))
    pipe=model.ModelPipeline.__new__(model.ModelPipeline)
    pipe.config={'chatModel':'chat','visionModel':'vision','fallbackVisionModel':'fallback'}
    captured=[]
    def fake_call(name,messages,route='chat',timeout_seconds=None):
        captured.append((name,messages,route))
        if name in ('vision','fallback'):
            assert timeout_seconds == 30
            assert 'currentQuestion' in messages[1]['content'][0]['text']
            return '这是一张蓝色背景的鲸鲸角色插画。'
        return '可以看到引用的内容。'
    pipe.call=fake_call
    policy={'sticker_policy':{'no_search_preamble':True},'directMessages':{}}
    identity=json.dumps({'currentSender':{'id':'mom','nickname':'当前发言者'},'chatKind':'private'})
    with patch.object(model,'ROOT',root),patch.object(model,'load_policy',return_value=policy),patch.object(model,'decoration_mode',return_value='none'),patch.object(model,'enforce_decorations',side_effect=lambda value,mode:value):
        text_context,_=q.resolve_quote(forbidden,message,people)
        answer=pipe.reply(message['body'],relationship_context=identity,quoted_context=text_context)
        messages=captured[-1][1]
        assert json.loads(messages[-2]['content'])['message']==message['body']
        assert '番茄牛腩' in ''.join(x['content'] for x in messages if isinstance(x['content'],str))
        assert '引用别人或鲸鲸的话不代表当前用户说过' in messages[0]['content']
        assert '优先回答本轮正文' in messages[0]['content']
        context['imageStatus']='retrieved'
        pipe.reply('引用的图片是什么？',image_file,identity,quoted_context=context)
        messages=captured[-1][1]
        assert any('引用消息中的图片观察资料' in x['content'] for x in messages if isinstance(x['content'],str))
        assert any('"imageStatus": "recognized"' in x['content'] for x in messages if isinstance(x['content'],str))
        with patch.object(pipe,'analyze_image',return_value={'status':'unrecognized','analysis':None,'errors':['test']}):
            pipe.reply('引用图没关系，先回应我的文字',image_file,identity,quoted_context=context)
            assert json.loads(captured[-1][1][-2]['content'])['message']=='引用图没关系，先回应我的文字'
            assert any('"imageStatus": "unrecognized"' in x['content'] for x in captured[-1][1] if isinstance(x['content'],str))
        pipe.reply('引用的图片是什么？',None,identity,quoted_context=unresolved)
        assert any('"imageStatus": "unavailable"' in x['content'] for x in captured[-1][1] if isinstance(x['content'],str))

    # Execute the actual listener handler with all external sends/model calls mocked.
    source=PROJECT_ROOT/'wechat_autoreply.py'
    tree=ast.parse(source.read_text())
    handler=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='handle')
    db=sqlite3.connect(':memory:')
    db.executescript('CREATE TABLE handled(id TEXT PRIMARY KEY,status TEXT);')
    sent=[];remembered=[]
    incoming=image_quote
    def handler_wx(*args):
        if args[:2]==('messages','get'):return incoming
        if args[:2]==('messages','list'):return {'items':[original]}
        if args[:2]==('messages','send'):
            sent.append(args);return {'state':'accepted'}
        raise AssertionError(args)
    class FakePipe:
        def reply(self,text,image,identity,prior,**kwargs):
            assert text==message['body'] and '暂未支持' not in text
            assert image==image_file and kwargs['quoted_context']['imageStatus']=='retrieved'
            return {'reply':'可以看到引用的那张角色插画。'}
    ns=dict(ROOT=root,db=db,people=people,wx=handler_wx,learn_introduction=lambda *a:None,
        history=lambda c:[],load_policy=lambda:{'voice_policy':{}},history_requested=lambda t:False,
        classify_image_request=lambda t:None,is_quote=q.is_quote,resolve_quote=q.resolve_quote,
        pending_creation_subject=lambda *a:None,
        preview_quote=q.preview_quote,quote_routing_text=q.quote_routing_text,
        inbound_image=lambda *a:image_file,recent_image=forbidden,
        voice_mode=lambda *a:None,known_group_members=lambda c:[],refers_to_voice=lambda t:False,
        resolve_research_plan=forbidden,span=lambda *a,**k:nullcontext(),pipe=FakePipe(),
        json=json,time=time,random=random,hashlib=hashlib,natural_text=lambda t:t,mention_args=lambda ids:[],
        maybe_send_asset=lambda *a:None,emit=lambda *a,**k:None,
        remember=lambda chat,role,text:remembered.append((role,text)))
    ns.update(is_sticker=lambda m: isinstance(m,dict) and m.get('type')==47, STICKER_TYPE=47, sticker_unavailable_text=lambda: '')
    ns['self_account_id'] = lambda: ''
    exec(compile(ast.Module(body=[handler],type_ignores=[]),'handler','exec'),ns)
    event={'data':{'direction':'incoming','threadId':'chat','messageId':'current'}}
    ns['handle'](event,{'privateIds':['chat'],'groupIds':[]})
    ns['handle'](event,{'privateIds':['chat'],'groupIds':[]})
    assert len(sent)==1
    record=json.loads(next(body for role,body in remembered if role=='user'))
    assert record['message']==message['body'] and record['quotedMessage']['authorIsAssistant']
    cleaned=clean_history([{'role':'user','content':json.dumps(record)}])
    assert '引用的旧内容' in cleaned[0]['content']
print('PASS: text/image quotes, original author/current speaker separation, exact same-chat/sender/server-ID matching, outgoing images, pagination, unavailable/download/vision failure, current question preserved, model context, history and listener dedupe. No external sends or model calls.')
