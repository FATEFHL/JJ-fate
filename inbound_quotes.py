"""Resolve a WeChat quote by exact original ID in the same chat only."""
import json
import time

from identity import self_account_id

SELF_ID = self_account_id()

def is_quote(msg):
    return msg.get('type')==49 and msg.get('appMessageType')==57

def preview_quote(msg,people):
    if not is_quote(msg):
        return None
    q=msg.get('quote') or {}
    author=people.get(q.get('senderId'),{})
    own=q.get('senderId')==SELF_ID or q.get('direction')=='outgoing'
    label='鲸鲸（先前消息）' if own else (author.get('addressAs') or author.get('nickname') or '原消息发送者（未确认称呼）')
    return {'kind':'quoted_message','author':label,'authorIsAssistant':own,
        'contentType':{1:'text',3:'image'}.get(q.get('type'),'unsupported'),
        'text':str(q.get('embeddedText') or '')[:6000],
        'originalStatus':'embedded' if q.get('embeddedText') else 'unavailable',
        'imageStatus':'not_requested' if q.get('type')!=3 else 'unavailable'}

def quote_routing_text(text,msg,people):
    context=preview_quote(msg,people)
    if not context:
        return text
    return json.dumps({'currentMessage':text,'quotedMessageForContextOnly':context},ensure_ascii=False)

def exact_original(wx,msg,max_pages=8,timeout=20):
    q=msg.get('quote') or {}
    server=q.get('serverId')
    chat=msg.get('threadId')
    if not server or not chat:
        return None
    cursor=None
    seen=set()
    deadline=time.monotonic()+timeout
    for _ in range(max_pages):
        if time.monotonic()>=deadline:
            return None
        args=['messages','list',chat,'--limit','100']
        if cursor:
            args+=['--cursor',cursor]
        page=wx(*args)
        for item in page.get('items',[]):
            if str(item.get('serverId'))!=str(server):
                continue
            if item.get('threadId')!=chat or item.get('id')==msg.get('id'):
                continue
            if q.get('senderId') and item.get('senderId')!=q['senderId']:
                continue
            if q.get('type') and item.get('type')!=q['type']:
                continue
            return item
        cursor=page.get('nextCursor')
        if not cursor or cursor in seen:
            break
        seen.add(cursor)
    return None

def resolve_quote(wx,msg,people):
    context=preview_quote(msg,people)
    if context is None:
        return None,None
    q=msg.get('quote') or {}
    if context['contentType']=='text' and context['text']:
        return context,None
    if context['contentType'] not in ('text','image'):
        return context,None
    try:
        original=exact_original(wx,msg)
    except Exception as exc:
        context['lookupError']=type(exc).__name__
        original=None
    if original is None:
        return context,None
    context['originalStatus']='resolved'
    if original.get('body') and not context['text']:
        context['text']=str(original['body'])[:6000]
    if original.get('type')==3:
        context['imageStatus']='located'
        return context,original
    return context,None
