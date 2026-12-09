"""Contact catalog pagination/filtering without reading real personal contacts."""

from pathlib import Path as _LayoutPath
import sys as _layout_sys
PROJECT_ROOT = _LayoutPath(__file__).resolve().parents[2]
_layout_sys.path.insert(0, str(PROJECT_ROOT))
_layout_sys.path.insert(0, str(PROJECT_ROOT / "config-panel"))

import json
import subprocess
from unittest.mock import patch
import server

def contact(ident,nickname,category='unknown',**kwargs):
    return dict(id=ident,nickname=nickname,classification={'category':category},**kwargs)
pages=[{'items':[contact('bound','已有关系'),contact('filehelper','文件助手','system'),
    contact('wxid_self00000000000','鲸鲸'),contact('room@chatroom','群组'),
    contact('new-a','原昵称',displayName='备注甲',remark='备注甲')],
    'nextCursor':'page-two','coverage':{'partial':True}},
    {'items':[contact('new-b',None,displayName='乙'),contact('new-a','原昵称',displayName='备注甲')],'nextCursor':None}]
calls=[]
class Result:
    returncode=0
    def __init__(self,page):self.stdout=json.dumps(page)
def run(args,**kwargs):
    calls.append(args)
    return Result(pages[len(calls)-1])
with patch.object(server,'read_config',lambda:{'relationships':{'people':[{'id':'bound'}]}}),patch.object(server,'self_account_id',lambda *a:'wxid_self00000000000'),patch.object(server.subprocess,'run',run):
    result=server.readable_contacts()
assert len(calls)==2 and '--cursor' not in calls[0] and calls[1][-2:]==['--cursor','page-two']
assert {x['id'] for x in result['items']}=={'new-a','new-b'}
assert next(x for x in result['items'] if x['id']=='new-a')['nickname']=='原昵称'
assert next(x for x in result['items'] if x['id']=='new-b')['nickname']=='乙'
assert result['partial'] is True
with patch.object(server.subprocess,'run',side_effect=subprocess.TimeoutExpired('wx',20)):
    try:server.readable_contacts();raise AssertionError('timeout ignored')
    except subprocess.TimeoutExpired:pass
with patch.object(server.subprocess,'run',return_value=Result({'items':[],'nextCursor':'repeated'})):
    try:server.readable_contacts();raise AssertionError('cursor loop ignored')
    except ValueError:pass
print('PASS: contact pagination, deduplication, bound/self/system/group exclusions, original nickname vs remark, display fallback, partial catalog and failures; no real contacts read or config writes')
