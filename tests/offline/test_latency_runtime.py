"""No live WeChat or model calls: queue durability, ordering, parallelism, shutdown."""

from pathlib import Path as _LayoutPath
import sys as _layout_sys
PROJECT_ROOT = _LayoutPath(__file__).resolve().parents[2]
_layout_sys.path.insert(0, str(PROJECT_ROOT))

import json
import os
from pathlib import Path
import signal
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import latency_runtime as runtime
from conversation_flow import needs_identity_check, classify_group


def event(n,chat='a',mid=None):
    return {'cursor':str(n),'kind':'message.committed',
            'createdAt':'2026-11-06T14:00:00+00:00',
            'data':{'threadId':chat,'messageId':mid or str(n),'direction':'incoming'}}


def init_fake_worker():
    pass


def fake_handler(e, config):
    root=Path(config['testRoot'])
    mid=e['data']['messageId']
    with (root/'work.jsonl').open('a') as f:
        f.write(json.dumps([mid,'start',time.time()])+'\n')
    time.sleep(.7 if e['data']['threadId']=='a' else .08)
    with (root/'work.jsonl').open('a') as f:
        f.write(json.dumps([mid,'end',time.time()])+'\n')


class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.db=runtime.connect(self.root/'test.db')
        self.db.executescript('CREATE TABLE state(k TEXT PRIMARY KEY,v TEXT); CREATE TABLE handled(id TEXT PRIMARY KEY,status TEXT);')
        self.db.execute("INSERT INTO state VALUES('cursor','0')")
        self.db.commit()
        self.config={'enabled':True,'privateIds':['a','b'],'groupIds':[], 'testRoot':str(self.root)}
        self.inbox=runtime.Inbox(self.db)

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def test_durable_order_and_deduplication(self):
        self.inbox.accept(event(1),self.config)
        self.inbox.accept(event(2),self.config)
        self.inbox.accept(event(3,'b'),self.config)
        self.inbox.accept(event(3,'b'),self.config)
        self.assertEqual(self.db.execute('select count(*) from latency_inbox').fetchone()[0],3)
        self.inbox.start('1')
        self.assertEqual(self.inbox.next({'a'})[0],'3')
        # A process killed after intake leaves an acknowledged, recoverable message.
        self.db.close()
        self.db=runtime.connect(self.root/'test.db')
        self.inbox=runtime.Inbox(self.db)
        self.assertEqual(self.inbox.next(set())[0],'1')
        self.inbox.start('1');self.inbox.finish('1')
        self.assertEqual(self.inbox.next(set())[0],'2')

    def test_retry_does_not_pass_a_message_in_same_chat(self):
        self.inbox.accept(event(1),self.config);self.inbox.accept(event(2),self.config)
        self.inbox.start('1');self.inbox.finish('1',failed=True)
        self.assertIsNone(self.inbox.next(set()))
        self.db.execute("INSERT INTO handled VALUES('1','submitting')");self.db.commit()
        self.inbox.finish('1',failed=True)
        self.assertEqual(self.inbox.next(set())[0],'2')

    def test_allowlist_and_outgoing(self):
        self.inbox.accept(event(1,'outsider'),self.config)
        e=event(2);e['data']['direction']='outgoing'
        self.inbox.accept(e,self.config)
        self.assertEqual(self.db.execute('select count(*) from latency_inbox').fetchone()[0],0)
        self.assertEqual(self.db.execute("select v from state where k='cursor'").fetchone()[0],'2')

    def test_media_keeps_container_paths(self):
        self.assertEqual(runtime.command_for(self.root,('messages','send','a','--text','hello'))[0],str(self.root/'wx-native'))
        for args in [('messages','media','a','m','--output','/var/lib/agent-wechat/in.jpg'),
                     ('messages','send','a','--image','/var/lib/agent-wechat/out.jpg'),
                     ('messages','send','a','--voice','/var/lib/agent-wechat/out.mp3')]:
            command=runtime.command_for(self.root,args)
            self.assertEqual(command[:3],['docker','exec','agent-wechat-validation-wechat-1'])

    def test_global_sticker_gate_does_not_block_other_workers(self):
        import fcntl
        import media_reply
        with patch.object(media_reply,'ROOT',self.root), patch.object(media_reply,'_maybe_send_asset_unlocked',return_value={'state':'accepted'}) as send:
            with (self.root/'.media-send.lock').open('a') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                self.assertIsNone(media_reply.maybe_send_asset(None,None,None,'a','1','今天真开心','好呀'))
                self.assertEqual(media_reply.maybe_send_asset(None,None,None,'a','1','发哭哭表情','')['state'],'generation_busy')
                send.assert_not_called()
            self.assertEqual(media_reply.maybe_send_asset(None,None,None,'a','1','发哭哭表情','')['state'],'accepted')

    def test_stream_parallelism_fifo_and_shutdown(self):
        # Executable fake event stream exits after delivery, exercising reconnect/dedupe.
        stream=self.root/'stream'
        events=[event(1),event(2),event(3,'b')]
        stream.write_text('#!/usr/bin/env python3\nimport time\n'+''.join('print('+repr(json.dumps(e))+',flush=True)\n' for e in events)+'time.sleep(10)\n')
        stream.chmod(0o700)
        (self.root/'latency-config.json').write_text('{"workers":2}')
        (self.root/'autoreply-config.json').write_text(json.dumps(self.config))
        stop=False
        def stopped():
            nonlocal stop
            return stop
        def request_stop(*_):
            nonlocal stop
            stop=True
        previous=signal.signal(signal.SIGTERM,request_stop)
        # Stop while second message is running; it must complete before shutdown.
        timer=threading.Timer(1.05,lambda:os.kill(os.getpid(),signal.SIGTERM))
        try:
            original_emit=runtime.emit
            def emit_with_timer(name, **fields):
                original_emit(name, **fields)
                if name=='listener_ready':
                    timer.start()
            with patch.object(runtime,'native_command',return_value=[str(stream)]), patch.object(runtime,'emit',side_effect=emit_with_timer):
                runtime.run_listener(self.root,self.db,fake_handler,init_fake_worker,stopped)
        finally:
            timer.join();signal.signal(signal.SIGTERM,previous)
        records=[json.loads(line) for line in (self.root/'work.jsonl').read_text().splitlines()]
        times={(mid,action):t for mid,action,t in records}
        self.assertLess(times['3','start'],times['1','end'])
        self.assertGreaterEqual(times['2','start'],times['1','end'])
        self.assertIn(('2','end'),times)
        self.assertEqual(self.db.execute("select count(*) from latency_inbox where state='done'").fetchone()[0],3)

    def test_identity_fast_path_is_conservative(self):
        current={'nickname':'小狗','addressAs':'爸爸'}
        self.assertFalse(needs_identity_check('热乎乎的烤红薯很适合冬天。',current))
        for answer in ['爸爸可以休息啦','妈妈好','你是妈妈','小狗今天开心吗','亲爱的，晚安','老王，晚上好','园园阿姨好']:
            self.assertTrue(needs_identity_check(answer,current),answer)

    def test_group_followup_keeps_existing_local_path(self):
        class Pipe:
            def call(self,*a,**k):raise AssertionError('unexpected model call')
        self.assertEqual(classify_group(Pipe(),'然后呢','a',[],('a',100),110),'FOLLOWUP')

    def test_model_checks_and_repair(self):
        from model_pipeline import ModelPipeline
        identity=json.dumps({'currentSender':{'id':'test','addressAs':'爸爸'}})
        for answers,count in [(['今天适合在家休息。'],1),
                              (['爸爸可以好好休息。','OK'],2),
                              (['妈妈可以好好休息。','WRONG','今天适合在家休息。','OK'],4)]:
            pipe=ModelPipeline()
            calls=[]
            def call(*args,**kwargs):
                calls.append(1)
                return answers[len(calls)-1]
            pipe.call=call
            result=pipe.reply('今天有什么安排',relationship_context=identity)
            self.assertNotIn('妈妈',result['reply'])
            self.assertEqual(len(calls),count)


if __name__=='__main__':
    unittest.main()
