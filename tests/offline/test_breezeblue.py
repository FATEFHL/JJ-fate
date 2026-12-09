"""Protocol, secret handling and provider fallback tests; all API calls mocked."""

from pathlib import Path as _LayoutPath
import sys as _layout_sys
PROJECT_ROOT = _LayoutPath(__file__).resolve().parents[2]
_layout_sys.path.insert(0, str(PROJECT_ROOT))

import io
import json
from pathlib import Path
import subprocess
import tempfile
import urllib.error
from unittest.mock import patch
import breezeblue_client as blue
import voice_reply as voice

class Response:
    status=200
    def __init__(self,raw,mime='application/json'):
        self.raw=raw;self.headers={'Content-Type':mime}
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def read(self,limit):return self.raw[:limit]

with tempfile.TemporaryDirectory() as temp:
    root=Path(temp);config=dict(blue.DEFAULT_CONFIG,voiceId='voc_testvoice',instructions='自然轻柔')
    with patch.object(blue.urllib.request,'build_opener') as opener:
        try:blue.request(root,config,'models');raise AssertionError('missing key accepted')
        except blue.BreezeError:pass
        opener.assert_not_called()
    (root/blue.KEYFILE).write_text('dummy-key-never-real')
    audio=root/'fixture.mp3'
    subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i','sine=frequency=440:duration=0.5','-c:a','libmp3lame',str(audio)],check=True)
    raw=audio.read_bytes();calls=[]
    class Opener:
        def open(self,request,timeout):
            calls.append(request)
            if '/models' in request.full_url:
                return Response(json.dumps([{'model_id':'breeze-tts-2','name':'Breeze 2','languages':[{'language_id':'zh'}]}]).encode())
            if '/voices' in request.full_url:
                assert 'next_page_token=next' in request.full_url
                return Response(json.dumps({'voices':[{'voice_id':'voc_testvoice','name':'测试音色','language_code':'zh','voice_type':'personal','secret':'never-forward'}],'has_more':False,'next_page_token':None}).encode())
            return Response(raw,'audio/mpeg')
    with patch.object(blue.urllib.request,'build_opener',return_value=Opener()):
        result=blue.catalog(root,config,search='温柔',voice_type='personal',page_token='next')
        assert result['voices'][0]['id']=='voc_testvoice' and 'secret' not in str(result)
        target=root/'result.mp3';blue.synthesize(root,config,'你好，鲸鲸。',target)
        assert target.read_bytes()==raw
    request=calls[-1];body=json.loads(request.data)
    assert request.full_url=='https://api.breeze.blue/v1/text-to-speech/voc_testvoice?output_format=mp3'
    assert request.get_header('Xi-api-key')=='dummy-key-never-real'
    assert request.get_header('User-agent')=='JingjingPanel/1.0'
    assert body=={'text':'你好，鲸鲸。','model_id':'breeze-tts-2','language_code':'zh','instructions':'自然轻柔','voice_settings':{'guidance_scale':1.0}}
    assert all('dummy-key' not in c.full_url for c in calls)
    error=urllib.error.HTTPError('https://api.breeze.blue/v1/models',401,'upstream dummy-key-never-real',{},None)
    with patch.object(blue.urllib.request,'build_opener') as opener:
        opener.return_value.open.side_effect=error
        try:blue.request(root,config,'models');raise AssertionError('401 accepted')
        except blue.BreezeError as e:assert '401' in str(e) and 'dummy-key' not in str(e)
    gate=urllib.error.HTTPError('https://api.breeze.blue/v1/models',403,'blocked',{},io.BytesIO(b'{"error_code":1010}'))
    with patch.object(blue.urllib.request,'build_opener') as opener:
        opener.return_value.open.side_effect=gate
        try:blue.request(root,config,'models');raise AssertionError('gateway rejection accepted')
        except blue.BreezeError as e:assert '1010' in str(e) and '客户端标识' in str(e)
    with patch.object(blue.urllib.request,'build_opener') as opener:
        opener.return_value.open.return_value=Response(b'{"error":"not audio"}')
        try:blue.synthesize(root,config,'hi',target);raise AssertionError('JSON accepted as audio')
        except blue.BreezeError:pass
    voice.ROOT=root
    cfg={'provider':'breezeblue','voice':'zh-CN-XiaoyiNeural','rate':'+2%','pitch':'+0Hz','volume':'+0%','breezeblue':config}
    def produce(*args):Path(args[-1]).write_bytes(raw)
    with patch.object(blue,'synthesize',side_effect=produce) as primary,patch.object(voice,'synthesize_edge') as fallback:
        assert voice.synthesize('你好',cfg,target)>0
        assert primary.call_count==1;fallback.assert_not_called()
    with patch.object(blue,'synthesize',side_effect=blue.BreezeError('test')) as primary,patch.object(voice,'synthesize_edge',side_effect=produce) as fallback:
        assert voice.synthesize('你好',cfg,target)>0
        assert primary.call_count==fallback.call_count==1
    cfg['breezeblue']=dict(config,fallbackToEdge=False)
    with patch.object(blue,'synthesize',side_effect=blue.BreezeError('test')),patch.object(voice,'synthesize_edge') as fallback:
        try:voice.synthesize('你好',cfg,target);raise AssertionError('disabled fallback executed')
        except blue.BreezeError:pass
        fallback.assert_not_called()
print('PASS: saved-key-only auth, safe errors/no secret echo, official URL, model/voice directory & pagination, MP3 protocol/decoding, primary routing, one-attempt Edge fallback, disabled fallback; no upstream requests or messages')
