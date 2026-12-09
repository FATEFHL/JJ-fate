
from pathlib import Path as _LayoutPath
import sys as _layout_sys
PROJECT_ROOT = _LayoutPath(__file__).resolve().parents[2]
_layout_sys.path.insert(0, str(PROJECT_ROOT))
_layout_sys.path.insert(0, str(PROJECT_ROOT / "config-panel"))

from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import threading
import time
from unittest.mock import patch
import server

http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
threading.Thread(target=http.serve_forever,daemon=True).start()
conn=HTTPConnection('127.0.0.1',http.server_port)
headers={'Host':'127.0.0.1:6180','Origin':'http://127.0.0.1:6180','Content-Type':'application/json'}
def request(method,path,extra={}):
 conn.request(method,path,'{}' if method=='POST' else None,headers|extra)
 response=conn.getresponse();body=response.read();return response.status,json.loads(body)
try:
 assert request('GET','/api/scope-catalog')[0]==401
 assert request('POST','/api/scope-catalog/refresh')[0]==401
 server.SESSIONS['test-scope-session']={'csrf':'test-csrf','expires':time.time()+60}
 auth={'Cookie':'jj_session=test-scope-session'}
 data={'contacts':[{'id':'test','displayName':'测试'}],'groups':[],'partial':False,'warnings':[]}
 with patch.object(server,'scope_catalog',return_value=data) as read:
  assert request('GET','/api/scope-catalog',auth)==(200,data)
  read.assert_called_once_with(server.ROOT)
  assert request('POST','/api/scope-catalog/refresh',auth)[0]==403
  assert request('POST','/api/scope-catalog/refresh',auth|{'X-CSRF-Token':'test-csrf','Origin':'http://invalid.example'})[0]==403
  assert request('POST','/api/scope-catalog/refresh',auth|{'X-CSRF-Token':'test-csrf'})==(200,data)
  assert read.call_args.kwargs=={'refresh':True}
finally:
 server.SESSIONS.pop('test-scope-session',None)
 conn.close();http.shutdown();http.server_close()
print('PASS: cached-list and refresh endpoints enforce login, CSRF and Origin. Catalog mocked; no config writes or WeChat calls.')
