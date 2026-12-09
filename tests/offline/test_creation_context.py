"""Reference editing intent, payload, generation provenance and handler routing."""

from pathlib import Path as _LayoutPath
import sys as _layout_sys
PROJECT_ROOT = _LayoutPath(__file__).resolve().parents[2]
_layout_sys.path.insert(0, str(PROJECT_ROOT))

import ast
import base64
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
from PIL import Image

import creative_generation as creative
import image_backend
from inbound_images import inbound_image
from image_context import recent_image
from image_intent import classify_image_request, resolve_creation_text, needs_creation_reference, pending_creation_subject

REQUEST = '鲸鲸可以在这个基础上画一个更完整的头像素描吗'


class Tests(unittest.TestCase):
    def test_reuse_legacy_cache_and_unique_missing_download(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);cache=root/'bot-media';cache.mkdir()
            legacy=cache/('bot-'+hashlib.sha256(b'mid').hexdigest()+'.jpg')
            Image.new('RGB',(64,64),'white').save(legacy)
            def no_download(*args):raise AssertionError('Cached image must not be exported again')
            self.assertEqual(inbound_image(root,no_download,'chat','mid'),legacy)
            exports=[]
            def wx(*args):exports.append(args[-1]);return {'state':'available'}
            def copy(command,**kwargs):
                if command[1] == 'cp':
                    Image.new('RGB',(64,64),'white').save(command[-1],format='PNG')
                return __import__('subprocess').CompletedProcess(command, 0)
            with patch('inbound_images.subprocess.run',copy):
                first=inbound_image(root,wx,'chat','new-mid')
                second=inbound_image(root,wx,'chat','new-mid')
            self.assertEqual(first,second)
            self.assertEqual(len(exports),1)
            self.assertIn('inbound-image-',exports[0])
    def test_intent_and_followup(self):
        for text in (REQUEST, '直接画一张', '帮我根据这张草图完善成头像素描', '画一个小猫'):
            self.assertEqual(classify_image_request(text), 'creation', text)
        for text in ('这个基础上怎么画素描', '你会画画吗', '不要画一张', '我刚画了一张图', '画图模型怎么接入'):
            self.assertIsNone(classify_image_request(text), text)
        prior = [{'role':'user','content':json.dumps({'senderId':'me','message':REQUEST})}]
        resolved = resolve_creation_text('直接画一张', prior, 'me')
        self.assertIn(REQUEST, resolved)
        self.assertTrue(needs_creation_reference(resolved))
        self.assertEqual(resolve_creation_text('直接画一张', prior, 'other'), '直接画一张')
    def test_pending_subject_after_asking(self):
        # 追问过画什么之后，用户只回一个主题词也要变成真正的绘图指令。
        asked=[{'role':'assistant','content':'想画什么内容呀？可以告诉鲸鲸主题，或者发一张参考图。'}]
        self.assertEqual(pending_creation_subject('小猫钓鱼', asked), '画小猫钓鱼')
        self.assertEqual(pending_creation_subject('鲸 小猫钓鱼', asked), '画小猫钓鱼')
        self.assertIsNone(pending_creation_subject('小猫钓鱼', []))
        self.assertIsNone(pending_creation_subject('为什么没画出来', asked))
        self.assertIsNone(pending_creation_subject('发个表情', asked))
        self.assertIsNone(pending_creation_subject('算了', asked))

    def test_reference_scope(self):
        current = {'senderId':'me','threadId':'chat','createdAt':'2026-11-07T20:15:00+08:00'}
        other = {'id':'other-image','senderId':'other','threadId':'chat','direction':'incoming','type':3,'createdAt':'2026-11-07T20:14:00+08:00'}
        self.assertIsNone(recent_image(current, [other], same_sender_only=True))
        own = dict(other,id='my-image',senderId='me')
        self.assertEqual(recent_image(current, [other, own], same_sender_only=True)['id'], 'my-image')

    def test_reference_is_sent_to_edits_as_real_png(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root/'sketch.jpg'
            Image.new('RGB', (64,64), 'white').save(reference)
            (root/'model-routing.json').write_text(json.dumps({'apiKeyFile':'.test-key','baseUrl':'https://test.invalid/v1'}))
            (root/'.test-key').write_text('test-only')
            requests=[]
            class Response:
                def __enter__(self):return self
                def __exit__(self,*args):pass
                def read(self):return json.dumps({'data':[{'b64_json':base64.b64encode(b'test-image').decode()}]}).encode()
            def fake(request, **kwargs):
                requests.append(request)
                return Response()
            with patch.object(image_backend.urllib.request,'urlopen',fake):
                image_backend.draw_image(root, {'model':'test'}, '完善素描', reference)
            self.assertTrue(requests[0].full_url.endswith('/images/edits'))
            body=json.loads(requests[0].data)
            raw=base64.b64decode(body['image'].split(',')[1])
            self.assertEqual(Image.open(io.BytesIO(raw)).format,'PNG')

    def test_reference_generation_and_missing_image(self):
        with patch.object(creative,'draw_image',side_effect=AssertionError('Missing reference must not generate')):
            self.assertEqual(creative.generate_for_conversation(None,REQUEST,'missing')['state'],'creative_reference_missing')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);reference=root/'reference.png'
            Image.new('RGB',(32,32),'white').save(reference)
            output=io.BytesIO();Image.new('RGB',(1024,1024),'white').save(output,format='PNG')
            cfg=dict(creative.DEFAULT_CONFIG,minimumIntervalSeconds=0)
            with patch.object(creative,'ROOT',root),patch.object(creative,'config',return_value=cfg),patch.object(creative,'draw_image',return_value=(output.getvalue(),'test')) as draw:
                result=creative.generate_for_conversation(None,REQUEST,'one',reference=reference)
            self.assertEqual(result['state'],'ready')
            self.assertEqual(draw.call_args.args[3],reference)
            self.assertIn('用户参考图',draw.call_args.args[2])

    def test_real_handler_enters_creation_and_passes_reference(self):
        root=PROJECT_ROOT
        node=next(n for n in ast.parse((root/'wechat_autoreply.py').read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='handle')
        with tempfile.TemporaryDirectory() as directory:
            runtime=Path(directory);db=sqlite3.connect(':memory:');db.execute('CREATE TABLE handled(id TEXT PRIMARY KEY,status TEXT)')
            message={'id':'draw-one','senderId':'me','threadId':'chat','body':REQUEST,'type':1,'createdAt':'2026-11-07T20:15:00+08:00'}
            original={'id':'sketch','senderId':'me','threadId':'chat','direction':'incoming','type':3,'createdAt':'2026-11-07T20:14:00+08:00'}
            rows=[];sent=[];draws=[]
            def wx(*args):
                if args[:2]==('messages','get'):return message
                if args[:2]==('messages','list'):return {'items':[original]}
                if args[:2]==('messages','media'):return {'state':'available'}
                if args[:2]==('messages','send'):sent.append(args);return {'state':'accepted'}
                raise AssertionError(args)
            def copy(command,**kwargs):
                Image.new('RGB',(32,32),'white').save(command[-1],format='JPEG')
            def draw(*args,**kwargs):
                reference=kwargs.get('reference')
                if reference is not None:self.assertTrue(Path(reference).is_file())
                draws.append((args,kwargs))
                return {'state':'accepted','phase':'completed','result':{'nativeReceipt':{'status':'server_accepted','serviceCode':0}}}
            ns=dict(db=db,ROOT=runtime,Path=Path,wx=wx,people={},history=lambda chat:rows,pipe=object(),json=json,hashlib=hashlib,time=time,
                learn_introduction=lambda *a:None,history_requested=lambda t:False,load_policy=lambda:{},classify_image_request=classify_image_request,
                resolve_creation_text=resolve_creation_text,needs_creation_reference=needs_creation_reference,
                pending_creation_subject=pending_creation_subject,
                bare_creation=__import__('image_intent').bare_creation,refers_to_image=lambda t:False,is_image_request=lambda t:True,recent_image=recent_image,
                inbound_image=inbound_image,
                subprocess=__import__('subprocess'),voice_mode=lambda *a:None,refers_to_voice=lambda t:False,
                span=lambda *a,**k:contextlib.nullcontext(),send_creative_image=draw,natural_text=lambda t:t,
                mention_args=lambda ids:[],emit=lambda *a,**k:None,remember=lambda *a:None)
            ns['is_quote'] = lambda message: False
            ns['emit'] = lambda *args, **kwargs: None
            ns.update(is_sticker=lambda m: isinstance(m,dict) and m.get('type')==47, STICKER_TYPE=47, sticker_unavailable_text=lambda: '')
            ns['self_account_id'] = lambda: ''
            exec(compile(ast.Module(body=[node],type_ignores=[]),'image-handler-test','exec'),ns)
            event={'data':{'direction':'incoming','threadId':'chat','messageId':'draw-one'}}
            with patch.object(ns['subprocess'],'run',copy):
                ns['handle'](event,{'privateIds':['chat']})
                rows.append({'role':'user','content':json.dumps({'senderId':'me','message':REQUEST})})
                message['body']='直接画一张';message['id']='draw-two';event['data']['messageId']='draw-two'
                ns['handle'](event,{'privateIds':['chat']})
                ns['handle'](event,{'privateIds':['chat']})
                # 追问过画什么之后，用户只回一个主题词也要真的去画。
                rows.append({'role':'assistant','content':'想画什么内容呀？可以告诉鲸鲸主题，或者发一张参考图。'})
                message['body']='小猫钓鱼';message['id']='draw-three';event['data']['messageId']='draw-three'
                ns['handle'](event,{'privateIds':['chat']})
            self.assertEqual(len(draws),3)
            self.assertEqual(draws[2][0][5],'画小猫钓鱼')
            self.assertIn(REQUEST,draws[1][0][5])
            self.assertEqual(len(sent),3)
            self.assertIn('这张给你～',sent[0])
            self.assertIn('这张给你～',sent[2])


if __name__=='__main__':unittest.main()
