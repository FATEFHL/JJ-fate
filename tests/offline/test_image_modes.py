"""Image mode routing and independent creative archive. All I/O is isolated."""

from pathlib import Path as _LayoutPath
import sys as _layout_sys
PROJECT_ROOT = _LayoutPath(__file__).resolve().parents[2]
_layout_sys.path.insert(0, str(PROJECT_ROOT))

import ast
import base64
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import urllib.error
from unittest.mock import patch
from image_intent import classify_image_request, resolve_creation_text, needs_creation_reference, bare_creation
import image_backend
import creative_generation as art

cases={'画一只大螃蟹':'creation','@鲸鲸 帮我画一只大螃蟹':'creation','绘制一幅山水画':'creation',
 '鲸画一个小猫钓鱼的插画':'creation','@鲸 画一只大螃蟹':'creation','鲸鲸画一只大龙虾':'creation',
 '创作一幅夕阳图像':'creation','生成一张照片':'creation','来一张大螃蟹照片':'creation','我想要一张海边照片':'creation',
 '发哭哭表情':'sticker','生成一张学习表情包':'sticker','画个摸鱼表情':'sticker','发一张你的照片':'sticker',
 '发一张自己的插画':'sticker','来张抱抱图':'sticker','不要画一只大螃蟹':None,'只用文字，画一只大螃蟹':None,
 '这张照片真好看':None,'如何生成图片':None,'生成图像怎么收费':None,'你会画图吗':None,'画面真好看':None,
 '比如“画一只大螃蟹”这句话会触发吗':None,'他让我画一只大螃蟹':None,'看看这张图里有什么':None}
for text,want in cases.items():assert classify_image_request(text)==want,(text,classify_image_request(text),want)
SOURCE=PROJECT_ROOT
raw=(SOURCE/'media-library/fainted.jpg').read_bytes()
class Pipe:
 config={'visionModel':'vision','fallbackVisionModel':'fallback'}
 approved=True
 def __init__(self):self.calls=[]
 def call(self,*args,**kwargs):
  self.calls.append((args,kwargs))
  return json.dumps({'approved':self.approved,'matchesRequest':self.approved,'issues':[]})
with tempfile.TemporaryDirectory() as temp:
 root=Path(temp);art.ROOT=root;pipe=Pipe()
 (root/'media-library').mkdir();sentinel=b'{"enabled":true,"items":[]}'
 (root/'media-library/catalog.json').write_bytes(sentinel);(root/'asset-search.sqlite3').write_bytes(b'untouched-index')
 cfg={'enabled':False,'creativeImages':dict(art.DEFAULT_CONFIG,minimumIntervalSeconds=0)}
 def save(): (root/'image-generation.json').write_text(json.dumps(cfg))
 save()
 (root/'model-routing.json').write_text(json.dumps({'baseUrl':'http://local.invalid/v1','apiKeyFile':'.key'}));(root/'.key').write_text('isolated-key')
 captured=[]
 class Response:
  def __enter__(self):return self
  def __exit__(self,*args):pass
  def read(self):return json.dumps({'model':'test-image','data':[{'b64_json':base64.b64encode(raw).decode()}]}).encode()
 def open_request(req,**kwargs):captured.append(req);return Response()
 with patch.object(image_backend.urllib.request,'urlopen',open_request):
  result=art.generate_for_conversation(pipe,'画一只大螃蟹','one')
  assert result['state']=='ready' and Path(result['file']).is_file()
  assert 'creative-images' in Path(result['file']).parts
  assert art.generate_for_conversation(pipe,'画一只大螃蟹','one')['file']==result['file']
  assert len(captured)==1
  request=captured[0];body=json.loads(request.data)
  assert request.full_url.endswith('/images/generations') and 'image' not in body
  assert '大螃蟹' in body['prompt'] and '女仆' not in body['prompt'] and '抱抱' not in body['prompt']
  assert (root/'media-library/catalog.json').read_bytes()==sentinel and (root/'asset-search.sqlite3').read_bytes()==b'untouched-index'
  assert art.generate_for_conversation(pipe,'画一座山','no-review')['state']=='ready'
  assert pipe.calls==[],pipe.calls
  cfg['creativeImages']['dailyLimit']=2;save()
  assert art.generate_for_conversation(pipe,'画一只猫','limit')['state']=='creative_daily_limit'
  assert art.generate_for_conversation(pipe,'今天看见一只猫','ordinary')['state']=='creative_not_requested'
 cfg['creativeImages']['dailyLimit']=20;save()
 with patch.object(art,'draw_image',side_effect=image_backend.ImageBackendError(429)):
  assert art.generate_for_conversation(pipe,'画一朵花','rate-limit')['state']=='creative_rate_limited'
 with patch.object(image_backend.urllib.request,'urlopen',side_effect=urllib.error.HTTPError('http://local.invalid',429,'isolated-key',{},None)):
  try:image_backend.draw_image(root,cfg['creativeImages'],'画一朵花');raise AssertionError('429 ignored')
  except image_backend.ImageBackendError as error:assert error.status_code==429 and 'isolated-key' not in str(error)
 database=sqlite3.connect(':memory:');sent=[]
 def wx(*args):sent.append(args);return {'state':'accepted'}
 with patch.object(art,'generate_for_conversation',return_value=result),patch.object(art.subprocess,'run'):
  assert art.send_creative_image(database,wx,pipe,'chat','mid','画一只大螃蟹')['state']=='accepted'
  assert art.send_creative_image(database,wx,pipe,'chat','mid','画一只大螃蟹')['state']=='creative_already_attempted'
  assert len(sent)==1 and '--image' in sent[0]
 with patch.object(art,'generate_for_conversation',return_value=result),patch.object(art.subprocess,'run'):
  def lost(*args):raise TimeoutError()
  assert art.send_creative_image(database,lost,pipe,'chat','unknown','画一只大螃蟹')['state']=='unknown'
  assert art.send_creative_image(database,wx,pipe,'chat','unknown','画一只大螃蟹')['state']=='creative_already_attempted'
 assert (root/'media-library/catalog.json').read_bytes()==sentinel

# Test the actual listener branch without starting its loop or sending messages.
tree=ast.parse((PROJECT_ROOT/'wechat_autoreply.py').read_text())
functions=ast.Module(body=[n for n in tree.body if isinstance(n,ast.FunctionDef)],type_ignores=[])
for message,kind in [('画一只大螃蟹','creation'),('发哭哭表情','sticker')]:
 db=sqlite3.connect(':memory:');db.executescript('CREATE TABLE handled(id TEXT PRIMARY KEY,status TEXT);CREATE TABLE history(chat TEXT,role TEXT,body TEXT);CREATE TABLE cooldown(chat TEXT PRIMARY KEY,at REAL);')
 events=[]
 def fake_wx(*args):
  if args[:2]==('messages','get'):return {'type':1,'body':message,'senderId':'dad'}
  events.append('text');return {'state':'accepted'}
 def action(mode):
  events.append(mode)
  return {'state':'accepted','phase':'completed','result':{'nativeReceipt':{'status':'server_accepted','serviceCode':0}}}
 ns=dict(globals(),ROOT=SOURCE,people={},pipe=Pipe(),mention_args=lambda ids:[],learn_introduction=lambda *a:None,voice_mode=lambda *a:None,refers_to_image=lambda t:False,
  is_image_request=lambda t:classify_image_request(t) is not None,natural_text=lambda t:t,
  load_policy=lambda:{'voice_policy':{}},send_creative_image=lambda *a, **kw:action('creation'),maybe_send_asset=lambda *a:action('sticker'))
 ns['is_quote'] = lambda message: False
 ns['history_requested'] = lambda text: False
 ns['refers_to_voice'] = lambda text: False
 ns['emit'] = lambda *args, **kwargs: None
 ns.update(is_sticker=lambda m: isinstance(m,dict) and m.get('type')==47, STICKER_TYPE=47, sticker_unavailable_text=lambda: '')
 ns['self_account_id'] = lambda: ''
 exec(compile(functions,'listener','exec'),ns);ns['wx']=fake_wx
 event={'data':{'direction':'incoming','threadId':'dad','messageId':'message'}}
 ns['handle'](event,{'privateIds':['dad']});ns['handle'](event,{'privateIds':['dad']})
 assert events==[kind,'text'],events
print('PASS: explicit/narrative/negative routing, no-reference creative endpoint, independent archive/catalog/index, no model review on generated art, caps, creation-only explicit trigger, send dedup/uncertainty, listener image-before-text mode dispatch; no actual API calls or messages')
