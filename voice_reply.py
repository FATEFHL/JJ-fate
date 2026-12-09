"""Explicit or probabilistic native voice replies; never retry an uncertain send."""
import asyncio
import hashlib
import json
from pathlib import Path
import random
import re
import subprocess
import sys
import time
import breezeblue_client as breeze

ROOT = Path(__file__).resolve().parent
DEFAULT_POLICY = dict(enabled=False, reply_on_voice_request=True,
    reply_on_speak_request=True, reply_on_sing_request=True,
    proactive_probability=0.1, respect_text_only=True,
    fallback_to_text=True, send_text_alongside=False, max_characters=250)


def voice_mode(text, policy, draw=None):
    p = dict(DEFAULT_POLICY, **policy)
    if not p['enabled']:
        return None
    constraints = re.sub(r'(?:别|不要|不用)(?:用|发)?文字','',text)
    if p['respect_text_only'] and re.search(r'(不要|别|不用|不想听|不方便听|禁止)[^，,。;；！!？?\n]{0,6}(语音|声音|说话|唱)|只.{0,4}(文字|打字)|用文字|打字回复', constraints):
        return None
    if p['reply_on_sing_request'] and (re.search(r'唱(首|个|一首|一下|两句)|来首歌|唱歌(吧|呀|给)|(?:给我|请|想听|能不能|可以).{0,6}唱歌',text)
            or re.fullmatch(r'(?:鲸鲸|你)?[，,\s]*唱歌[！!。呀吧~～]*',text)):
        return 'sing_requested'
    if p['reply_on_voice_request'] and re.search(r'(发|来|用|给|要|想听|听听|换成).{0,10}(语音|声音)|语音.{0,6}(回复|回答|说)|说给我听',text):
        return 'explicit'
    if p['reply_on_speak_request'] and (re.search(r'说(一?句话?|两句|点什么)|说话[呀吧呗]|开口.{0,4}(说|讲)|念(一下|一段|给)|读(出来|给我听)|朗读(一下|这|下|给|一|：|:)',text)
            or re.fullmatch(r'(?:鲸鲸|你)?[，,\s]*说话[！!。~～]*',text)):
        return 'explicit'
    return 'proactive' if (random.random() if draw is None else draw) < p['proactive_probability'] else None


def speech_text(text):
    # Remove decorative emoticons/markdown, preserving ordinary parenthetical prose.
    text = re.sub(r'\([^()\n]{0,30}[ω▽≧≦｡･〃﹏ಥಠ><^][^()\n]{0,30}\)', '', text)
    text = re.sub('[\U0001F000-\U0001FAFF\u2600-\u27BF\u200d\ufe0f]', '', text)
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
    return re.sub(r'[*#`~]+','',text).strip()


def synthesize_edge(text, config, destination):
    import edge_tts
    async def work():
        communicator = edge_tts.Communicate(text,config['voice'],rate=config['rate'],
            volume=config['volume'],pitch=config['pitch'],connect_timeout=10,receive_timeout=25)
        await asyncio.wait_for(communicator.save(str(destination)),timeout=40)
    asyncio.run(work())


def validate_audio(destination):
    probe = subprocess.run(['ffprobe','-v','error','-show_entries','format=duration',
        '-of','json',str(destination)],capture_output=True,text=True,check=True,timeout=10)
    seconds = float(json.loads(probe.stdout)['format']['duration'])
    if not 0.2 <= seconds <= 55 or not 100 < destination.stat().st_size <= 2*1024*1024:
        raise ValueError('Voice duration/size out of range')
    return seconds


def synthesize(text, config, destination):
    """Use the selected provider, then validate a short decodable result."""
    provider=config.get('provider','edge-tts')
    if provider=='breezeblue':
        bb=dict(breeze.DEFAULT_CONFIG,**config.get('breezeblue',{}))
        try:
            breeze.synthesize(ROOT,bb,text,destination)
            return validate_audio(destination)
        except Exception as exc:
            destination.unlink(missing_ok=True)
            if not bb['fallbackToEdge']:
                raise
            print(json.dumps({'event':'breezeblue_fallback_to_edge','type':type(exc).__name__}),file=sys.stderr,flush=True)
            synthesize_edge(text,config,destination)
    elif provider=='edge-tts':
        synthesize_edge(text,config,destination)
    else:
        raise ValueError('Unsupported voice provider')
    return validate_audio(destination)


def prepare_voice(answer, policy, mid):
    text = speech_text(answer)
    if not text or len(text)>policy.get('max_characters',250):
        raise ValueError('Voice text empty or too long')
    directory=ROOT/'bot-voice'
    directory.mkdir(exist_ok=True)
    target=directory/('voice-'+hashlib.sha256(mid.encode()).hexdigest()+'.mp3')
    config=json.loads((ROOT/'voice-config.json').read_text(encoding='utf-8-sig'))
    python=ROOT/'.voice-venv/bin/python'
    try:
        process = subprocess.run([str(python),str(ROOT/'voice_reply.py'),'--synthesize',str(target)],
            input=json.dumps({'text':text,'config':config}),text=True,capture_output=True,check=True,timeout=100)
        if '"breezeblue_fallback_to_edge"' in process.stderr:
            print(json.dumps({'event':'breezeblue_fallback_to_edge'}),flush=True)
        if not target.is_file() or target.stat().st_size<100:
            raise ValueError('Empty voice file')
        destination='/var/lib/agent-wechat/'+target.name
        with target.open('rb') as stream:
            subprocess.run(['docker','exec','-i','agent-wechat-validation-wechat-1','sh','-c',
                'cat > '+destination],stdin=stream,capture_output=True,check=True,timeout=20)
        return target,destination
    except Exception:
        target.unlink(missing_ok=True)
        raise


def send_voice_reply(db, wx, chat, mid, answer, policy):
    db.execute('CREATE TABLE IF NOT EXISTS voice_sends(message_id TEXT PRIMARY KEY,chat TEXT,status TEXT,job TEXT,at REAL)')
    old=db.execute('SELECT status FROM voice_sends WHERE message_id=?',(mid,)).fetchone()
    if old:
        return {'state':'unknown','voiceDuplicateSuppressed':True}
    db.execute('INSERT INTO voice_sends VALUES (?,?,?,?,?)',(mid,chat,'preparing',None,time.time()));db.commit()
    target=None
    try:
        target,destination=prepare_voice(answer,policy,mid)
    except Exception as exc:
        db.execute('UPDATE voice_sends SET status=? WHERE message_id=?',('failed_before_send',mid));db.commit()
        print(json.dumps({'event':'voice_prepare_error','type':type(exc).__name__}),flush=True)
        return {'state':'failed_before_send'}
    try:
        db.execute('UPDATE voice_sends SET status=? WHERE message_id=?',('submitting',mid));db.commit()
        result=wx('messages','send',chat,'--voice',destination,
            '--idempotency-key','jingjing-voice-'+hashlib.sha256(mid.encode()).hexdigest(),'--wait','60')
        state=result.get('state','unknown')
        db.execute('UPDATE voice_sends SET status=?,job=? WHERE message_id=?',
            (state,result.get('id'),mid));db.commit()
        print(json.dumps({'event':'voice_reply','chat':chat,'state':state}),flush=True)
        return result
    except Exception as exc:
        db.execute('UPDATE voice_sends SET status=? WHERE message_id=?',('unknown',mid));db.commit()
        print(json.dumps({'event':'voice_send_uncertain','type':type(exc).__name__}),flush=True)
        return {'state':'unknown'}
    finally:
        if target: target.unlink(missing_ok=True)
        # Keep the daemon's submitted source intact for pending native jobs.


if __name__=='__main__':
    if len(sys.argv)!=3 or sys.argv[1]!='--synthesize': raise SystemExit(2)
    body=json.load(sys.stdin)
    print(json.dumps({'seconds':synthesize(body['text'],body['config'],Path(sys.argv[2]))}))
