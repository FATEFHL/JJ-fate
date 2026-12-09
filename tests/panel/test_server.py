"""Exercise real config commit and HTTP handlers in an isolated temporary root."""

from pathlib import Path as _LayoutPath
import sys as _layout_sys
PROJECT_ROOT = _LayoutPath(__file__).resolve().parents[2]
_layout_sys.path.insert(0, str(PROJECT_ROOT))
_layout_sys.path.insert(0, str(PROJECT_ROOT / "config-panel"))

import base64
import copy
import fcntl
import hashlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
from unittest.mock import patch
from PIL import Image
import server as panel

source=panel.ROOT
with tempfile.TemporaryDirectory() as temp:
    panel.ROOT=Path(temp)
    panel.AUTH=panel.ROOT/'.panel-auth.json'
    for file in panel.FILES.values():
        (panel.ROOT/file).parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(source/file,panel.ROOT/file)
    for item in panel.read_config()['catalog']['items']:
        shutil.copy2(source/'media-library'/item['file'],panel.ROOT/'media-library'/item['file'])
    fixture_voice=panel.read_config()['voice']
    fixture_voice['provider']='edge-tts'  # Isolate provider-switch tests from live selection.
    (panel.ROOT/'voice-config.json').write_text(json.dumps(fixture_voice))
    (panel.ROOT/'.magpie-api-key').write_text('test-key-not-real')
    if panel.read_config()['voice']['provider']=='breezeblue':
        (panel.ROOT/panel.breeze.KEYFILE).write_text('isolated-existing-blue-key')
    sqlite3.connect(panel.ROOT/'autoreply.sqlite3').close()
    original=panel.read_config()
    state={'running':True,'starts':0,'stops':0}
    class Result:
        returncode=0
    def service(action):
        if action=='stop': state['running']=False;state['stops']+=1
        if action=='start': state['running']=True;state['starts']+=1
        return Result()
    def payload(data=None): return {'config':copy.deepcopy(data or panel.read_config()),'revision':panel.revision()}
    salt=b'isolated-test-salt'
    panel.AUTH.write_text(json.dumps({'salt':salt.hex(),'hash':hashlib.scrypt(b'test-password',salt=salt,n=16384,r=8,p=1).hex()}))
    with patch.object(panel,'service',service),patch.object(panel,'status',lambda:'active' if state['running'] else 'inactive'),patch.object(panel.time,'sleep',lambda _:None):
        rev=panel.revision()
        panel.read_config()
        assert panel.revision()==rev and state['stops']==0
        with (panel.ROOT/'.image-generation.lock').open('a') as busy:
            fcntl.flock(busy,fcntl.LOCK_EX|fcntl.LOCK_NB)
            try:panel.commit(payload());raise AssertionError('Save interrupted a running generation')
            except ValueError as exc:assert '正在生成图片' in str(exc)
            assert panel.revision()==rev and state['stops']==0
        p=payload()
        p['config']['generation'].update(enabled=True,model='antigravity/gemini-3.1-flash-image',
            promptTemplate='固定人物画风与参考限制。'*20+'{title} {scene}',referenceFiles=['media-library/hug.png'],
            dailyLimit=20,minimumIntervalSeconds=30,timeoutSeconds=120,onlyExplicitRequests=True)
        panel.validate(p['config'],panel.read_config(),{})
        assert panel.revision()==rev and state['stops']==0
        p['config']['generation']['creativeImages']={'enabled':True,'model':'antigravity/gemini-3.1-flash-image',
            'storageDirectory':'creative-images','promptTemplate':'根据用户明确的图像要求创作，保持主体与风格一致。'*4+'{request}',
            'dailyLimit':20,'minimumIntervalSeconds':30,'timeoutSeconds':120}
        panel.validate(p['config'],panel.read_config(),{})
        for key,value in [('storageDirectory','../../elsewhere'),('dailyLimit',0),('promptTemplate','no slot'),('enabled','yes')]:
            bad=copy.deepcopy(p);bad['config']['generation']['creativeImages'][key]=value
            try:panel.commit(bad);raise AssertionError('invalid creative settings saved')
            except ValueError:pass
            assert panel.revision()==rev and state['stops']==0
        for key,value in [('promptTemplate','missing slots'),('dailyLimit',0),('proactiveGenerationEnabled','yes'),('referenceFiles',['../../secret'])]:
            bad=copy.deepcopy(p);bad['config']['generation'][key]=value
            try:panel.commit(bad);raise AssertionError('invalid image generation settings saved')
            except ValueError:pass
            assert panel.revision()==rev and state['stops']==0
        bad=payload();bad['config']['scope']['randomProbability']=1.5
        try: panel.commit(bad);raise AssertionError('invalid probability saved')
        except ValueError: pass
        assert panel.revision()==rev and state['stops']==0
        for field,value in [('proactive_probability',1.2),('enabled','yes'),('max_characters',10000)]:
            bad=payload();bad['config']['policy'].setdefault('voice_policy',{})[field]=value
            try: panel.commit(bad);raise AssertionError('invalid voice policy saved')
            except ValueError: pass
            assert panel.revision()==rev and state['stops']==0
        stale=payload();stale['revision']='stale'
        try:panel.commit(stale);raise AssertionError('stale saved')
        except ValueError:pass
        p=payload();p['config']['persona']+='\n隔离保存测试'
        result=panel.commit(p)
        assert result['ok'] and state['running'] and state['starts']==1
        assert panel.read_config()['persona'].endswith('隔离保存测试')
        assert (panel.ROOT/'backups'/result['backup']/'config/persona.md').read_text()==original['persona']
        assert (panel.ROOT/'.magpie-api-key').read_text()=='test-key-not-real'
        # A failure during multi-file write restores every previous file.
        before=panel.revision();p=payload();p['config']['persona']+='\nrollback';p['config']['scope']['randomProbability']=.123
        atomic=panel.atomic;tripped=[False]
        def fail_once(path,raw):
            if path==panel.ROOT/'autoreply-config.json' and not tripped[0]:
                tripped[0]=True
                raise OSError('injected')
            atomic(path,raw)
        with patch.object(panel,'atomic',fail_once):
            try:panel.commit(p);raise AssertionError('failure did not propagate')
            except OSError:pass
        assert tripped[0] and panel.revision()==before and state['running']
        raw=io.BytesIO();Image.new('RGB',(8,8),'blue').save(raw,format='PNG')
        name='upload-isolatedtest.png';p=payload();p['uploads']=[{'file':name,'base64':base64.b64encode(raw.getvalue()).decode()}]
        p['config']['catalog']['items'].append({'id':'isolatedtest','file':name,'tags':['测试'],'description':'测试','enabled':True})
        assert not (panel.ROOT/'media-library'/name).exists()
        panel.commit(p)
        assert (panel.ROOT/'media-library'/name).is_file()
        p=payload();p['config']['catalog']['items']=[i for i in p['config']['catalog']['items'] if i['id']!='isolatedtest'];p['keys']={'vision':'new-test-key'}
        panel.commit(p)
        assert not (panel.ROOT/'media-library'/name).exists()
        assert panel.read_config()['models']['routes']['vision']['apiKeyFile']=='.panel-vision-key'
        assert (panel.ROOT/'.panel-vision-key').read_text()=='new-test-key'
        # BreezeBlue credentials save independently while the original voice stays active.
        current_voice=copy.deepcopy(panel.read_config()['voice'])
        p=payload();p['config']['voice']['breezeblue']=dict(panel.breeze.DEFAULT_CONFIG)
        p['keys']={'breezeblue':'dummy-blue-never-real'}
        panel.commit(p)
        assert (panel.ROOT/panel.breeze.KEYFILE).read_text()=='dummy-blue-never-real'
        assert (panel.ROOT/panel.breeze.KEYFILE).stat().st_mode & 0o777 == 0o600
        assert all(panel.read_config()['voice'][k]==v for k,v in current_voice.items() if k!='breezeblue')
        before=panel.revision();p=payload();p['config']['voice']['provider']='breezeblue'
        try:panel.commit(p);raise AssertionError('empty BreezeBlue voice enabled')
        except ValueError:pass
        assert before==panel.revision()
        p['config']['voice']['breezeblue']['voiceId']='voc_testvoice'
        panel.commit(p)
        assert panel.read_config()['voice']['provider']=='breezeblue'
        p=payload();p['config']['voice']['provider']='edge-tts';panel.commit(p)
        http=ThreadingHTTPServer(('127.0.0.1',0),panel.Handler)
        thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
        conn=HTTPConnection('127.0.0.1',http.server_port)
        headers={'Host':'127.0.0.1:6180','Origin':'http://127.0.0.1:6180','Content-Type':'application/json'}
        def request(method,path,data=None,extra=None):
            conn.request(method,path,json.dumps(data) if data is not None else None,headers| (extra or {}))
            r=conn.getresponse();return r.status,dict(r.getheaders()),r.read()
        assert request('GET','/api/config')[0]==401
        assert request('GET','/api/contacts')[0]==401
        assert request('POST','/api/login',{'password':'wrong'})[0]==401
        code,h,_=request('POST','/api/login',{'password':'test-password'})
        assert code==200
        auth={'Cookie':h['Set-Cookie'].split(';')[0]}
        code,_,body=request('GET','/api/config',extra=auth)
        config=json.loads(body)
        with patch.object(panel,'readable_contacts',lambda:{'items':[{'id':'new','nickname':'新联系人'}],'partial':False}):
            rev_before=panel.revision()
            code,_,contact_body=request('GET','/api/contacts',extra=auth)
            assert code==200 and json.loads(contact_body)['items'][0]['id']=='new'
            assert panel.revision()==rev_before
        assert code==200 and b'test-key-not-real' not in body and b'new-test-key' not in body and b'dummy-blue-never-real' not in body
        with patch.object(panel.breeze,'catalog',return_value={'models':[],'voices':[],'hasMore':False,'nextPageToken':''}):
            before=panel.revision()
            assert request('GET','/api/breezeblue/catalog',extra=auth)[0]==200
            assert panel.revision()==before
        assert request('POST','/api/save',payload(),auth)[0]==403
        auth['X-CSRF-Token']=config['csrf']
        assert request('POST','/api/save',payload(),auth|{'Origin':'http://evil.invalid'})[0]==403
        assert request('GET','/media/%2e%2e%2f.magpie-api-key',extra=auth)[0]==404
        before=panel.revision()
        assert request('GET','/api/config',extra=auth)[0]==200 and before==panel.revision()
        assert request('POST','/api/save',payload(),auth)[0]==200
        assert request('POST','/api/password',{'current':'wrong','next':'brand-new-pass'},auth)[0]==403
        assert request('POST','/api/password',{'current':'test-password','next':'short'},auth)[0]==400
        assert request('POST','/api/password',{'current':'test-password','next':'brand-new-pass'},auth)[0]==200
        assert request('POST','/api/login',{'password':'test-password'})[0]==401
        assert request('POST','/api/login',{'password':'brand-new-pass'})[0]==200
        http.shutdown();conn.close()
print('PASS: inert reads, validation, revision conflicts, save/reload, backup, rollback, upload/delete, secret preservation, login, password rotation, CSRF, path protection. All config writes isolated; no WeChat sends or model calls.')
