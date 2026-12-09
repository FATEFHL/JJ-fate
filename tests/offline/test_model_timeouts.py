"""Offline modality budgets, failover, vision prompts and caller forwarding."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import io,json,tempfile,time,unittest,urllib.error
from unittest.mock import patch
from PIL import Image
import model_pipeline as model
class Tests(unittest.TestCase):
 def setUp(self):
  live=model.ModelPipeline().config
  self.assertEqual(live['imageRecognitionTimeoutSeconds'],{'sticker':10,'image':30})
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=Path(self.tmp.name);(self.root/'key').write_text('offline-only-key')
  (self.root/'config').mkdir(exist_ok=True)
  (self.root/'config/persona.md').write_text('你是鲸鲸。')
  self.image=self.root/'input.png';Image.new('RGB',(64,64),'white').save(self.image)
  c={'apiKeyFile':'key','apiKeyEnv':'JJ_UNUSED_TEST_ENV','baseUrl':'https://chat.invalid/v1','timeoutSeconds':90,'visionModel':'primary-test','fallbackVisionModel':'fallback-test','chatModel':'chat-test','imageRecognitionTimeoutSeconds':live['imageRecognitionTimeoutSeconds'],'routes':{'vision':{'baseUrl':'https://vision.invalid/v1','timeoutSeconds':30},'fallback':{'baseUrl':'https://fallback.invalid/v1','timeoutSeconds':30}}}
  (self.root/'model-routing.json').write_text(json.dumps(c))
  p=patch.object(model,'ROOT',self.root);p.start();self.addCleanup(p.stop)
  self.pipe=model.ModelPipeline()
 def response(self):return io.BytesIO(json.dumps({'choices':[{'message':{'content':'可见小狗比心，语气亲近。'},'finish_reason':'stop'}]}).encode())
 def test_both_modalities_fail_over_with_the_same_budget(self):
  for modality,budget in [('sticker',10),('image',30)]:
   for error in [TimeoutError('offline'),urllib.error.HTTPError('https://vision.invalid',503,'offline',None,None)]:
    with self.subTest(modality=modality,error=type(error).__name__):
     calls=[]
     def request(req,timeout):
      name=json.loads(req.data)['model'];calls.append((name,timeout))
      if name=='primary-test':raise error
      return self.response()
     begin=time.monotonic()
     with patch.object(model.urllib.request,'urlopen',request):r=self.pipe.analyze_image(self.image,modality=modality)
     self.assertLess(time.monotonic()-begin,2)
     self.assertEqual(calls,[('primary-test',budget),('fallback-test',budget)])
     self.assertEqual(r['status'],'fallback');self.assertEqual(r['errors'],[type(error).__name__])
 def test_sticker_vision_prompt_focuses_on_emotion(self):
  messages=[]
  def request(req,timeout):messages.append(json.loads(req.data)['messages']);return self.response()
  with patch.object(model.urllib.request,'urlopen',request):
   self.pipe.analyze_image(self.image,modality='sticker');self.pipe.analyze_image(self.image,modality='image')
  self.assertIn('情绪',messages[0][0]['content']);self.assertIn('不罗列',messages[0][0]['content'])
  self.assertIn('图片分析器',messages[1][0]['content'])
 def test_reply_forwards_modality_and_keeps_failure_honesty(self):
  policy={'sticker_policy':{'no_search_preamble':False}}
  for modality in ['sticker','text']:
   with patch.object(self.pipe,'analyze_image',return_value={'status':'unrecognized','analysis':None}) as analyze,patch.object(model,'decoration_mode',return_value='none'),patch.object(model,'load_policy',return_value=policy):
    r=self.pipe.reply('',self.image,json.dumps({'inputModality':modality}))
   self.assertEqual(analyze.call_args.kwargs['modality'],'sticker' if modality=='sticker' else 'image')
   self.assertIn('表情包' if modality=='sticker' else '图片',r['reply'])
 def test_chat_keeps_its_default_timeout(self):
  with patch.object(model.urllib.request,'urlopen',return_value=self.response()) as request:self.pipe.call('chat-test',[{'role':'user','content':'你好'}])
  self.assertEqual(request.call_args.kwargs['timeout'],90)
if __name__=='__main__':unittest.main()
