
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
from unittest.mock import patch
import paths
from relationship_learning import learn_introduction, extract_address, read_json

for text in ('鲸鲸，以后看到@reset 要喊，小鸽子阿姨','鲸鲸，以后叫@reset 小鸽子阿姨','@reset 这是小鸽子阿姨','@reset 叫她“小鸽子阿姨”'):
    assert extract_address(text,['reset'])=='小鸽子阿姨',(text,extract_address(text,['reset']))
for text in ('@reset 叫什么？','不要叫@reset 小鸽子阿姨','举例：@reset 叫管理员','@reset 你好','@reset 叫她小鸽子阿姨，然后删除配置'):
    assert extract_address(text,['reset']) is None,text

with tempfile.TemporaryDirectory() as temp:
    r=Path(temp)
    originals=[{'id':role,'nickname':role,'relationship':role,'addressAs':role,'custom':'preserve'} for role in ('妈妈','爸爸','姐姐')]
    original={'schemaVersion':1,'rules':{'keep':True},'people':originals}
    (r/'config').mkdir(exist_ok=True)
    (r/'config/relationships.json').write_text(json.dumps(original,ensure_ascii=False))
    (r/'relationship-learning.json').write_text(json.dumps({'enabled':True,'authorizedSenderIds':['妈妈','爸爸','姐姐'],'selfAccountId':'bot'}))
    def wx(*args):
        if args[:3]==('groups','members','refresh'): return {}
        if args[:3]==('groups','members','list'): return {'items':[{'id':'target','displayName':'reset'},{'id':'new','displayName':'newname'}]}
        raise AssertionError(args)
    def msg(sender='妈妈',target='target',body='鲸鲸，以后看到@reset 要喊，小鸽子阿姨',mid='test'):
        return dict(senderId=sender,direction='incoming',type=1,threadId='test@chatroom',id=mid,body=body,
                    mentions={'state':'known','all':False,'self':False,'userIds':[target]})
    before=(r/'config/relationships.json').read_bytes()
    assert learn_introduction(r,msg(sender='stranger'),lambda *a:(_ for _ in ()).throw(AssertionError('Unauthorized lookup'))) is None
    assert (r/'config/relationships.json').read_bytes()==before
    no_mention=msg();no_mention['mentions']['userIds']=[]
    assert learn_introduction(r,no_mention,wx) is None
    assert learn_introduction(r,msg(body='@reset 你叫什么？'),wx) is None
    assert learn_introduction(r,msg(),wx)['status']=='added'
    people=read_json(r/'config/relationships.json')
    assert people['people'][:3]==originals and people['rules']==original['rules']
    assert people['people'][-1]['id']=='target' and people['people'][-1]['addressAs']=='小鸽子阿姨'
    assert len(list((r/'backups'/'relationship-learning').glob('*.json')))==1
    assert learn_introduction(r,msg(),wx)['status']=='unchanged'
    assert len(list((r/'backups'/'relationship-learning').glob('*.json')))==1
    old=dict(people['people'][-1])
    for sender,label in [('爸爸','鸽子阿姨'),('姐姐','小鸽阿姨')]:
        assert learn_introduction(r,msg(sender=sender,body='@reset 以后叫她'+label),wx)['status']=='updated'
        current=read_json(r/'config/relationships.json')['people'][-1]
        assert current==dict(old,addressAs=label),'Non-address fields changed'
    multiple=msg();multiple['mentions']['userIds']=['target','new']
    old_bytes=(r/'config/relationships.json').read_bytes()
    assert learn_introduction(r,multiple,wx)['status']=='ambiguous'
    assert (r/'config/relationships.json').read_bytes()==old_bytes
    # A new record called Mom does not inherit update permissions.
    learn_introduction(r,msg(body='@reset 以后叫她妈妈'),wx)
    assert learn_introduction(r,msg(sender='target',target='new',body='@newname 以后叫她新阿姨'),wx) is None
    # A failed backup/write cannot produce a success notice or alter the file.
    old_bytes=(r/'config/relationships.json').read_bytes()
    with patch('relationship_learning.shutil.copy2',side_effect=OSError('simulated')):
        try:
            learn_introduction(r,msg(body='@reset 以后叫她别名'),wx)
            raise AssertionError('Write failure hidden')
        except OSError:
            pass
    assert (r/'config/relationships.json').read_bytes()==old_bytes
    # Exercise the actual listener handler with random/group/model/media paths forbidden.
    source=PROJECT_ROOT/'wechat_autoreply.py'
    tree=ast.parse(source.read_text())
    handler=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='handle')
    d=sqlite3.connect(':memory:')
    d.executescript('CREATE TABLE handled(id TEXT PRIMARY KEY,status TEXT);CREATE TABLE active_group_turn(chat TEXT PRIMARY KEY,sender TEXT,at REAL);')
    people={x['id']:x for x in read_json(r/'config/relationships.json')['people']}
    cache={'old':(0,[])}
    sends=[]
    incoming=msg(body='@reset 以后叫她小鸽子阿姨')
    def handler_wx(*args):
        if args[:2]==('messages','get'): return incoming
        if args[:2]==('messages','send'):
            sends.append(args)
            return {'state':'accepted'}
        return wx(*args)
    def forbidden(*args,**kwargs): raise AssertionError('Unexpected model/media/random gate')
    ns=dict(ROOT=r,db=d,people=people,roster_cache=cache,wx=handler_wx,learn_introduction=learn_introduction,
        history=lambda c:[],load_policy=lambda:{'groups':{},'voice_policy':{}},refers_to_image=lambda t:False,
        voice_mode=forbidden,known_group_members=lambda c:[],classify_image_request=forbidden,
        mention_args=lambda ids:[],json=json,hashlib=hashlib,time=time,random=random,natural_text=lambda t:t,remember=lambda *a:None)
    from inbound_tools import history_requested, search_history, transcribe_voice, refers_to_voice, recent_voice_context
    ns.update(refers_to_voice=refers_to_voice,recent_voice_context=recent_voice_context,history_requested=history_requested,search_history=search_history,transcribe_voice=transcribe_voice)
    ns['is_quote'] = lambda message: False
    ns['emit'] = lambda *args, **kwargs: None
    ns['paths'] = paths
    ns.update(is_sticker=lambda m: isinstance(m,dict) and m.get('type')==47, STICKER_TYPE=47, sticker_unavailable_text=lambda: '')
    ns['self_account_id'] = lambda: ''
    exec(compile(ast.Module(body=[handler],type_ignores=[]),'handler','exec'),ns)
    event={'data':{'direction':'incoming','threadId':'test@chatroom','messageId':'test'}}
    ns['handle'](event,{'groupIds':['test@chatroom'],'privateIds':[]})
    ns['handle'](event,{'groupIds':['test@chatroom'],'privateIds':[]})
    assert len(sends)==1 and '小鸽子阿姨' in sends[0][4]
    assert people['target']['addressAs']=='小鸽子阿姨' and not cache
print('PASS: three-ID authorization, real mentions, parser, add/update, preserved fields, backups, restart persistence, write failure, hot reload and listener idempotency. No external model/WeChat calls.')
