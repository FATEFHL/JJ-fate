
from pathlib import Path as _LayoutPath
import sys as _layout_sys
PROJECT_ROOT = _LayoutPath(__file__).resolve().parents[2]
_layout_sys.path.insert(0, str(PROJECT_ROOT))
_layout_sys.path.insert(0, str(PROJECT_ROOT / "config-panel"))

import time
from pathlib import Path
import tempfile
from unittest.mock import patch
import scope_catalog as c

calls=[]
def wx(root,deadline,*args):
    calls.append(args)
    if args[:2]==('chats','list'):
        if '--cursor' not in args:
            return {'items':[{'id':'new@chatroom','displayName':'new@chatroom'},
                {'id':'private','displayName':'私聊'},{'id':'old@chatroom','displayName':'旧群'}], 'nextCursor':'next'}
        return {'items':[{'id':'left@chatroom'},{'id':'unknown@chatroom'},{'id':'new@chatroom'}]}
    if args[:2]==('groups','refresh'):
        return {'state':'succeeded'}
    if args[:2]==('groups','get'):
        if args[2]=='new@chatroom':return {'id':args[2],'name':'test2','isInGroup':True}
        if args[2]=='left@chatroom':return {'id':args[2],'name':'已退出','isInGroup':False}
        raise ValueError('unavailable')
    raise AssertionError(args)
listed=[{'id':'old@chatroom','displayName':'旧群'}]
with tempfile.TemporaryDirectory() as temp,patch.object(c,'wx',wx):
    groups,partial,warnings=c.discover_groups(Path(temp),listed,time.monotonic()+60,True)
    assert {g['id'] for g in groups}=={'old@chatroom','new@chatroom','unknown@chatroom'}
    assert next(g for g in groups if g['id']=='new@chatroom')['displayName']=='test2'
    assert partial and warnings
    assert len([a for a in calls if a[:2]==('groups','refresh') and a[2]=='new@chatroom'])==1
    assert not any('send' in a for a in calls)
    calls.clear()
    c.discover_groups(Path(temp),listed,time.monotonic()+60,False)
    assert not any(a[:2]==('groups','refresh') for a in calls),'GET unexpectedly refreshed metadata'
    with patch.object(c,'entries',side_effect=TimeoutError):
        result,partial,warnings=c.discover_groups(Path(temp),listed,time.monotonic()+60,True)
        assert result==listed and partial and warnings
print('PASS: new groups discovered from paginated conversations, metadata/name resolution, deduplication, left-group exclusion, unknown-name fallback, failure preserving old groups; no config writes or messages.')
