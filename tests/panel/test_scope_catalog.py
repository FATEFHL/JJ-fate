
from pathlib import Path as _LayoutPath
import sys as _layout_sys
PROJECT_ROOT = _LayoutPath(__file__).resolve().parents[2]
_layout_sys.path.insert(0, str(PROJECT_ROOT))
_layout_sys.path.insert(0, str(PROJECT_ROOT / "config-panel"))

import json
from pathlib import Path
import tempfile
from unittest.mock import patch
import scope_catalog as c

with tempfile.TemporaryDirectory() as temp:
 root=Path(temp)
 config=root/'autoreply-config.json';config.write_text('{"privateIds":["bound"],"groupIds":["old@chatroom"]}')
 before=config.read_bytes()
 calls=[]
 def wx(root,deadline,*args):
  calls.append(args)
  if args[1]=='sync':return {'state':'succeeded'}
  if args[0]=='contacts':
   if '--cursor' not in args:
    return {'items':[{'id':'bound','displayName':'已绑定的人'},{'id':'new','nickname':'新联系人'},{'id':c.SELF_ID},{'id':'filehelper'},{'id':'official','classification':{'category':'official_account'}},{'id':'g@chatroom'}],'nextCursor':'two','coverage':{'partial':False}}
   return {'items':[{'id':'new','nickname':'新联系人'},{'id':'another','nickname':'另一个人'}]}
  return {'items':[{'id':'g@chatroom','name':'新群','isInGroup':True},{'id':'left@chatroom','name':'已退群','isInGroup':False}], 'coverage':{'partial':True}}
 with patch.object(c,'wx',wx):
  result=c.catalog(root)
  assert {x['id'] for x in result['contacts']}=={'bound','new','another'}
  assert [x['id'] for x in result['groups']]==['g@chatroom'] and result['partial']
  assert all(args[1]=='list' for args in calls) and not (root/'.scope-catalog.json').exists()
  calls.clear()
  result=c.catalog(root,refresh=True)
  assert sum(args[1]=='sync' for args in calls)==2
  assert (root/'.scope-catalog.json').stat().st_mode & 0o777==0o600
  calls.clear();assert c.catalog(root)==result and not calls
 with patch.object(c,'wx',side_effect=TimeoutError):
  failed=c.catalog(root,refresh=True)
  assert failed['contacts']==result['contacts'] and failed['groups']==result['groups']
  assert failed['partial'] and len(failed['warnings'])==4
 with patch.object(c,'wx',return_value={'items':[],'nextCursor':'same'}):
  try:c.entries(root,'contacts',10**20);raise AssertionError('Loop accepted')
  except ValueError:pass
 assert config.read_bytes()==before
print('PASS: contact/group pagination, bound-contact inclusion, filtering, partial catalog, sync, cache, failures preserving lists, loop detection, no chat-scope changes or sends.')
