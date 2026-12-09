"""Offline real-handler tests for emotional sticker text/voice/image replies."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import ast,contextlib,hashlib,json,sqlite3,tempfile,time,unittest
from PIL import Image
from inbound_stickers import is_sticker,STICKER_TYPE,unavailable_text
from image_intent import classify_image_request
from voice_reply import voice_mode
ROOT=Path(__file__).resolve().parents[2]
HANDLER=next(n for n in ast.parse((ROOT/'wechat_autoreply.py').read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='handle')
class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);root=Path(self.tmp.name)
  (root/'config').mkdir(exist_ok=True)
  (root/'config/persona.md').write_text('你是鲸鲸。')
  self.image=root/'sticker.png';Image.new('RGB',(64,64),'white').save(self.image)
  self.db=sqlite3.connect(':memory:');self.addCleanup(self.db.close);self.db.execute('CREATE TABLE handled(id TEXT PRIMARY KEY,status TEXT)')
  self.current={'id':'sticker-1','senderId':'dad','threadId':'chat','direction':'incoming','type':47,'body':None,'createdAt':'2026-12-08T14:55:54+08:00'}
  self.sent=[];self.voices=[];self.assets=[];self.remembered=[];self.creative=[];self.calls=[];self.status='primary'
  self.policy={'voice_policy':{'enabled':True,'proactive_probability':1.0},'sticker_policy':{'semantic_matching':True},'groups':{}}
  def wx(*args):
   if args[:2]==('messages','get'):return dict(self.current)
   if args[:2]==('messages','send'):self.sent.append(args);return {'state':'accepted'}
   raise AssertionError(args)
  owner=self
  class Pipe:
   def reply(self,text,image,identity,prior,**kwargs):
    owner.calls.append({'text':text,'image':image,'identity':json.loads(identity)})
    vision={'status':owner.status,'analysis':'小狗比心，表达亲近。' if owner.status in ('primary','fallback') else None} if image else None
    return {'reply':'嘿，接住你的比心啦～','vision':vision}
  def voice(*args):self.voices.append(args[4]);return {'state':'accepted'}
  def asset(*args):self.assets.append((args[5],args[6]));return None
  ns=dict(ROOT=root,db=self.db,people={'dad':{'id':'dad','nickname':'爸爸','relationship':'爸爸'}},roster_cache={},wx=wx,pipe=Pipe(),json=json,hashlib=hashlib,time=time,
   learn_introduction=lambda *a:None,history=lambda c:[],remember=lambda *a:self.remembered.append(a),load_policy=lambda:self.policy,history_requested=lambda t:False,
   classify_image_request=classify_image_request,is_sticker=is_sticker,STICKER_TYPE=STICKER_TYPE,sticker_unavailable_text=unavailable_text,
   inbound_image=lambda *a:self.image,inbound_sticker=lambda *a:self.image,is_quote=lambda m:False,resolve_quote=lambda *a:(None,None),resolve_creation_text=lambda *a:'',needs_creation_reference=lambda t:False,
   bare_creation=lambda t:False,pending_creation_subject=lambda *a:None,refers_to_image=lambda t:False,is_image_request=lambda t:False,recent_image=lambda *a:None,voice_mode=voice_mode,refers_to_voice=lambda t:False,
   mention_intent=lambda t:None,known_group_members=lambda c:[],span=lambda *a,**k:contextlib.nullcontext(),emit=lambda *a,**k:None,natural_text=lambda t:t,mention_args=lambda ids:[],
   send_voice_reply=voice,maybe_send_asset=asset,resolve_research_plan=lambda *a:None,send_creative_image=lambda *a,**k:self.creative.append(a),subprocess=__import__('subprocess'))
  ns['self_account_id'] = lambda: ''
  exec(compile(ast.Module(body=[HANDLER],type_ignores=[]),'sticker-handler','exec'),ns);self.ns=ns
 def handle(self):self.ns['handle']({'data':{'direction':'incoming','threadId':'chat','messageId':self.current['id']}},{'privateIds':['chat'],'groupIds':[]})
 def test_bare_sticker_can_use_voice_and_semantic_asset_without_drawing(self):
  self.handle();call=self.calls[0]
  self.assertEqual(call['text'],'');self.assertEqual(call['identity']['inputModality'],'sticker');self.assertEqual(call['identity']['responseDelivery'],'proactive')
  self.assertEqual(len(self.voices),1);self.assertEqual(len(self.assets),1);self.assertFalse(self.sent);self.assertFalse(self.creative)
  self.assertIn('微信表情包',self.remembered[0][2])
  self.handle();self.assertEqual(len(self.voices),1);self.assertEqual(len(self.assets),1)
 def test_text_policy_still_allows_text_and_image(self):
  self.policy['voice_policy']['enabled']=False;self.handle()
  self.assertEqual(len(self.sent),1);self.assertFalse(self.voices);self.assertEqual(len(self.assets),1)
 def test_no_random_asset_when_semantic_matching_is_disabled(self):
  self.policy['sticker_policy']['semantic_matching']=False;self.handle();self.assertFalse(self.assets)
 def test_fetch_failure_has_no_image_or_guessed_asset(self):
  def fail(*a):raise RuntimeError('offline fetch error')
  self.ns['inbound_sticker']=fail;self.handle()
  self.assertIsNone(self.calls[0]['image']);self.assertIn('没能取得图片',self.calls[0]['text']);self.assertFalse(self.assets)
 def test_unrecognized_sticker_has_no_asset(self):
  self.status='unrecognized';self.handle();self.assertFalse(self.assets)
 def test_fallback_recognition_allows_semantic_image(self):
  self.status='fallback';self.handle();self.assertEqual(len(self.assets),1)
 def test_caption_text_only_request_blocks_voice(self):
  self.current['body']='今天好累，只用文字回复';self.handle()
  self.assertEqual(self.calls[0]['text'],self.current['body']);self.assertFalse(self.voices);self.assertEqual(len(self.sent),1)
 def test_regular_image_keeps_existing_delivery(self):
  self.current['type']=3;self.handle();self.assertEqual(len(self.voices),1);self.assertEqual(len(self.assets),1)
if __name__=='__main__':unittest.main()
