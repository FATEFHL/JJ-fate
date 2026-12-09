"""Current-chat retrieval and bounded, local voice transcription."""
import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def history_requested(text):
    return bool(re.search(r'聊天记录|历史消息|历史记录|之前.{0,12}(说|聊|提|讲)|刚才.{0,8}(说|聊)|回顾|回忆.{0,8}(聊|说)|搜[索一下]*.{0,12}(消息|记录)', text))

def search_history(wx, chat, current_id, query):
    # The caller supplies the verified incoming thread; never accept a model/chat ID.
    items, cursor, seen = [], None, set()
    partial = False
    for _ in range(10):
        args = ['messages','list',chat,'--limit','100']
        if cursor:
            args += ['--cursor',cursor]
        page = wx(*args)
        items.extend(x for x in page.get('items',[]) if x.get('id') != current_id)
        cursor = page.get('nextCursor')
        if not cursor:
            break
        if cursor in seen:
            partial = True
            break
        seen.add(cursor)
    else:
        partial = bool(cursor)
    quoted = re.findall(r'[“「\"]([^”」\"]{1,40})[”」\"]',query)
    terms = quoted or re.findall(r'[A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2}', re.sub(r'聊天记录|历史消息|历史记录|之前|刚才|说过|聊过|查一下|搜索|帮我|鲸鲸|什么|我们|回顾',' ',query))
    def score(m):
        body = str(m.get('body') or '')
        return sum(t.casefold() in body.casefold() for t in terms)
    # Preserve API order for recent recall; prioritize lexical matches for topics.
    ranked = sorted(enumerate(items),key=lambda pair:(-score(pair[1]),pair[0]))
    selected = [m for _,m in ranked[:20]]
    records = [{'time':m.get('createdAt') or m.get('timestamp') or m.get('serverTimestamp'),
                'sender':m.get('senderId'),'direction':m.get('direction'),
                'text':str(m.get('body') or '[非文字消息]')[:700]} for m in selected]
    return json.dumps({'scope':'仅当前会话本机已保存消息，不是完整微信远程历史',
        'scanned':len(items),'bounded':partial,'records':records},ensure_ascii=False)[:18000]

def transcribe_voice(wx, chat, mid):
    cache = ROOT/'inbound-voice'
    cache.mkdir(mode=0o700,exist_ok=True)
    stem = hashlib.sha256((chat+'\0'+mid).encode()).hexdigest()
    result = cache/(stem+'.json')
    if result.exists():
        cached = json.loads(result.read_text())
        if cached.get('engine') == 'small-zh-v2':
            return cached['text']
    destination = '/var/lib/agent-wechat/inbound-'+stem+'.audio'
    audio = cache/(stem+'.audio')
    if not audio.exists():
        # Unique export name also permits retry after an interrupted host copy.
        import uuid
        destination = destination + '-' + uuid.uuid4().hex
        media = wx('messages','media',chat,mid,'--output',destination)
        if media.get('state') != 'available':
            raise ValueError('voice_unavailable')
        temporary_audio = audio.with_suffix('.download')
        subprocess.run(['docker','cp','agent-wechat-validation-wechat-1:'+destination,str(temporary_audio)],
                       check=True,capture_output=True,timeout=30)
        temporary_audio.replace(audio)
    if audio.stat().st_size > 10*1024*1024:
        raise ValueError('voice_too_large')
    worker = ROOT/'transcribe_worker.py'
    proc = subprocess.run([str(ROOT/'.inbound-venv/bin/python'),str(worker),str(audio)],
                          check=True,capture_output=True,text=True,timeout=180)
    text = json.loads(proc.stdout)['text'].strip()
    if not text or len(text)>4000:
        raise ValueError('voice_empty_or_too_long')
    temporary = result.with_suffix('.tmp')
    temporary.write_text(json.dumps({'text':text,'engine':'small-zh-v2'},ensure_ascii=False))
    temporary.replace(result)
    return text


def refers_to_voice(text):
    return bool(re.search(r'(上面|上一条|刚才|刚刚|之前|那条).{0,12}语音|语音.{0,12}(说了什么|说的什么|内容|转文字|转写)',text))

def recent_voice_context(wx, chat, current_id, sender):
    from datetime import datetime, timezone
    page=wx('messages','list',chat,'--limit','40')
    current=next((m for m in page.get('items',[]) if m.get('id')==current_id),None)
    if not current or not current.get('createdAt'):
        return '没有定位到本轮消息，不能确定所指的语音。'
    now=datetime.fromisoformat(current['createdAt'].replace('Z','+00:00'))
    candidates=[]
    for m in page.get('items',[]):
        if m.get('type')!=34 or m.get('direction')!='incoming' or m.get('senderId')!=sender:
            continue
        try:
            age=(now-datetime.fromisoformat(m['createdAt'].replace('Z','+00:00'))).total_seconds()
            if 0<=age<=600:candidates.append((age,m))
        except (ValueError,KeyError,TypeError):
            continue
    if not candidates:return '没有找到当前发言者最近10分钟内的上一条语音，不能猜内容。'
    msg=min(candidates,key=lambda x:x[0])[1]
    try:
        text=transcribe_voice(wx,chat,msg['id'])
        return '实际取回的上一条语音转写（自动识别可能有误，必要时请对方确认）：'+text
    except Exception:
        return '已定位上一条语音，但转写失败；请如实说明本条识别失败，不能声称完全不支持语音。'
