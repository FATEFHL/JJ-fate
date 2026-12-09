import fcntl
import hashlib
import json
import os
from pathlib import Path
import random
import signal
import sqlite3
import subprocess
import time
import paths
from identity import self_account_id
from latency_runtime import connect, command_for, run_listener, span, emit, require_client
from model_pipeline import ModelPipeline
from inbound_tools import transcribe_voice, history_requested, search_history, refers_to_voice, recent_voice_context
from reply_format import natural_text
from media_reply import maybe_send_asset
from expression_policy import is_image_request, load_policy
from image_context import refers_to_image, recent_image
from inbound_images import inbound_image
from inbound_stickers import STICKER_TYPE, is_sticker, inbound_sticker, unavailable_text as sticker_unavailable_text
from inbound_quotes import is_quote, preview_quote, quote_routing_text, resolve_quote
from image_intent import classify_image_request, resolve_creation_text, needs_creation_reference, bare_creation, pending_creation_subject
from creative_generation import send_creative_image
from voice_reply import voice_mode, send_voice_reply
from conversation_flow import classify_group
from relationship_learning import learn_introduction
from outgoing_mentions import mention_intent, prepare_mention_plan, automatic_mention_ids, mention_args
from research_runtime import resolve_research_plan, request_research, finalize_research

shutdown_requested = False

def request_shutdown(signum, frame):
    global shutdown_requested
    shutdown_requested = True

signal.signal(signal.SIGTERM, request_shutdown)
signal.signal(signal.SIGINT, request_shutdown)

ROOT = Path(__file__).resolve().parent
os.umask(0o077)
lock = open(ROOT / 'autoreply.lock', 'w')
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
db = connect(ROOT / 'autoreply.sqlite3')
db.executescript('''CREATE TABLE IF NOT EXISTS state(k TEXT PRIMARY KEY,v TEXT);
CREATE TABLE IF NOT EXISTS handled(id TEXT PRIMARY KEY,status TEXT);
CREATE TABLE IF NOT EXISTS history(chat TEXT,role TEXT,body TEXT);
CREATE TABLE IF NOT EXISTS cooldown(chat TEXT PRIMARY KEY,at REAL);
CREATE TABLE IF NOT EXISTS active_group_turn(chat TEXT PRIMARY KEY,sender TEXT,at REAL);
CREATE TABLE IF NOT EXISTS mention_turns(chat TEXT PRIMARY KEY,targets TEXT,body TEXT,at REAL);''')
pipe = ModelPipeline()
people = {x['id']: x for x in json.loads((ROOT / paths.RELATIONSHIPS).read_text(encoding='utf-8-sig'))['people']}
roster_cache = {}

def known_group_members(chat):
    cached = roster_cache.get(chat)
    if cached and time.time()-cached[0] < 300:
        return cached[1]
    try:
        wx('groups','members','refresh',chat)
        members, cursor = [], None
        while True:
            args = ['groups','members','list',chat]
            if cursor:
                args += ['--cursor',cursor]
            page = wx(*args)
            for item in page.get('items',[]):
                person = people.get(item['id'])
                if person:
                    members.append(dict(person, groupDisplayName=item.get('displayName')))
            cursor = page.get('nextCursor')
            if not cursor:
                break
        roster_cache[chat] = (time.time(),members)
        return members
    except Exception:
        return cached[1] if cached else []

def wx(*args):
    command = command_for(ROOT, args)
    with span('wechat_api', operation='.'.join(args[:2])):
        p = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=120)
    if p.returncode:
        raise RuntimeError('wx failed: ' + str(p.returncode))
    return json.loads(p.stdout)

def save_cursor(cursor):
    db.execute('INSERT OR REPLACE INTO state VALUES (?,?)', ('cursor', str(cursor)))
    db.commit()

def history(chat):
    rows = db.execute('SELECT role,body FROM history WHERE chat=? ORDER BY rowid DESC LIMIT 20', (chat,)).fetchall()
    return [{'role': r, 'content': b} for r,b in reversed(rows)]

def remember(chat, role, text):
    db.execute('INSERT INTO history VALUES (?,?,?)', (chat,role,text))
    db.execute('DELETE FROM history WHERE chat=? AND rowid NOT IN (SELECT rowid FROM history WHERE chat=? ORDER BY rowid DESC LIMIT 40)', (chat,chat))
    db.commit()

def handle(event, config):
    data = event['data']
    if data.get('direction') != 'incoming':
        return
    chat, mid = data.get('threadId'), data.get('messageId')
    group = bool(chat and chat.endswith('@chatroom'))
    if chat not in config['groupIds' if group else 'privateIds'] or not mid:
        return
    if db.execute('SELECT 1 FROM handled WHERE id=?',(mid,)).fetchone():
        return
    msg = wx('messages','get',mid)
    sender = msg.get('senderId')
    if sender == self_account_id():
        return
    sticker = is_sticker(msg)
    text = msg.get('body') or ''
    # A bare sticker has no body text. `text` stays empty so text-intent routing
    # (drawing, mentions, history lookup) is untouched; group routing and the
    # model get an explicit marker instead. A sticker with a caption keeps it.
    bare_sticker = sticker and not text.strip()
    routing_text = '[对方发来一个微信表情包]' if bare_sticker else text
    relationship_notice = None
    try:
        learned = learn_introduction(ROOT,msg,wx)
        if learned:
            relationship_notice = learned['notice']
            people.clear()
            people.update({x['id']:x for x in json.loads((ROOT/paths.RELATIONSHIPS).read_text(encoding='utf-8-sig'))['people']})
            roster_cache.clear()
    except Exception as exc:
        # Never claim success if validation or persistence failed.
        print(json.dumps({'event':'relationship_learning_error','type':type(exc).__name__}),flush=True)
        relationship_notice = '这次称呼记录没有完成，请稍后再介绍一次。'
    voice_notice = None
    if msg.get('type') == 34:
        try:
            text = transcribe_voice(wx,chat,mid)
        except Exception as exc:
            print(json.dumps({'event':'voice_transcription_error','type':type(exc).__name__}),flush=True)
            voice_notice = '这条语音没能识别成功，可以重发清晰的语音或改发文字吗？'
            text = '[语音识别失败，不能猜测内容]'
    prior = history(chat)
    random_reply = False
    explicit = False
    if group:
        policy = load_policy()
        group_policy = policy.get('groups', {})
        mentioned = msg.get('mentions',{}).get('self')
        explicit = (group_policy.get('replyToExplicitMention',True) if mentioned else
            group_policy.get('evaluateNameReferences',True) and any(n in text for n in policy.get('names', ['鲸鲸'])))
        explicit = bool(relationship_notice) or explicit or (is_quote(msg) and bool((preview_quote(msg,people) or {}).get('authorIsAssistant')) and group_policy.get('replyToContextualFollowUp',True))
        if not explicit:
            last = db.execute('SELECT at FROM cooldown WHERE chat=?',(chat,)).fetchone()
            candidate = (not last or time.time()-last[0] >= config['randomCooldownSeconds']) and random.random() < config['randomProbability']
            active = db.execute('SELECT sender,at FROM active_group_turn WHERE chat=?',(chat,)).fetchone()
            with span('group_decision'):
                decision = classify_group(pipe,quote_routing_text(routing_text,msg,people),sender,prior,active,time.time(),group_policy.get('replyToContextualFollowUp',True))
            direct = decision == 'DIRECT' and group_policy.get('replyToDirectQuestion',True)
            followup = decision == 'FOLLOWUP' and group_policy.get('replyToContextualFollowUp',True)
            print(json.dumps({'event':'group_decision','decision':decision,'direct':bool(direct),'followup':bool(followup),'randomCandidate':bool(candidate)}),flush=True)
            if not (direct or followup):
                if decision != 'NATURAL' or not candidate:
                    remember(chat,'user',json.dumps({'senderId':sender,'text':text},ensure_ascii=False))
                    db.execute('INSERT OR IGNORE INTO handled VALUES (?,?)',(mid,'skipped')); db.commit()
                    return
                random_reply = True
    quoted_context, quoted_image = resolve_quote(wx,msg,people) if is_quote(msg) else (None,None)
    image = None
    planned_image_kind = None if relationship_notice or history_requested(text) else classify_image_request(text)
    creation_text = resolve_creation_text(text, prior, sender) if planned_image_kind == 'creation' else text
    if not planned_image_kind and not relationship_notice and not history_requested(text):
        # 上一轮追问过画什么，用户只补了主题词，也要真的进入绘图而不是空口回一句。
        pending_subject = pending_creation_subject(text, prior)
        if pending_subject:
            planned_image_kind, creation_text = 'creation', pending_subject
    creation_reference = planned_image_kind == 'creation' and (needs_creation_reference(creation_text) or bare_creation(creation_text))
    image_msg = quoted_image if quoted_context else (msg if msg.get('type') in (3, STICKER_TYPE) else None)
    if not quoted_context and msg.get('type') == 1 and (creation_reference or (refers_to_image(text) and not is_image_request(text))):
        try:
            page = wx('messages','list',chat,'--limit','40')
            image_msg = recent_image(msg, page.get('items', []), same_sender_only=True) if creation_reference else recent_image(msg, page.get('items', []))
        except Exception as exc:
            print(json.dumps({'event':'image_context_error','type':type(exc).__name__}),flush=True)
        if image_msg:
            print(json.dumps({'event':'image_context_resolved','chat':chat}),flush=True)
    if image_msg:
        try:
            image_mid = image_msg['id']
            image = (inbound_sticker if sticker else inbound_image)(ROOT, wx, chat, image_mid)
            if quoted_context:
                quoted_context['imageStatus']='retrieved'
        except Exception as exc:
            print(json.dumps({'event':'image_download_error','type':type(exc).__name__}),flush=True)
            if quoted_context:
                quoted_context['imageStatus']='download_failed'
            elif sticker:
                # Sticker sources are restricted upstream; never describe an unfetched picture.
                text += '\n' + sticker_unavailable_text()
            else:
                image = ROOT / 'missing-image.jpg'
    elif not quoted_context and msg.get('type') not in (1,34,STICKER_TYPE):
        text += '\n[收到暂未支持解析的消息类型，不能声称已读取附件或听懂语音，请自然说明。]'
    mention_plan = {'requested':False,'targets':[],'labels':[],'reply':None,'notice':None}
    if group and not relationship_notice and mention_intent(text):
        try:
            saved = db.execute('SELECT targets,body,at FROM mention_turns WHERE chat=?',(chat,)).fetchone()
            context = {'targets':json.loads(saved[0]),'body':saved[1],'at':saved[2]} if saved else None
            mention_plan = prepare_mention_plan(ROOT,wx,msg,prior,context)
        except Exception as exc:
            print(json.dumps({'event':'mention_resolution_error','type':type(exc).__name__}),flush=True)
            mention_plan = {'requested':True,'targets':[],'labels':[],'reply':None,'notice':'这次没能核实要@的群成员，请直接@对方后再试一次。'}
    known_members = known_group_members(chat) if group else []
    voice_policy = load_policy().get('voice_policy', {})
    # Speak the generated emotional response according to the existing voice policy.
    delivery = None if (relationship_notice or mention_plan['requested']) else voice_mode(text, voice_policy)
    identity = json.dumps({'currentSender':people.get(sender, {'id':sender,'relationship':'未配置，不能称爸爸妈妈等'}),
        'responseDelivery':delivery,
        'inputModality':('sticker' if sticker else 'voice_transcript' if msg.get('type')==34 else 'text'),
        'spontaneousGroupReply':random_reply,
        'chatKind':'group' if group else 'private',
        'knownGroupMembers':known_members,
        'outgoingMentionTargets':mention_plan['labels']},ensure_ascii=False)
    image_kind = None if relationship_notice or mention_plan['requested'] or history_requested(text) else planned_image_kind
    explicit_image = image_kind is not None
    evidence = None
    if refers_to_voice(text):
        try:
            evidence = recent_voice_context(wx,chat,mid,sender)
        except Exception:
            evidence = '本次语音回查失败，不能猜测内容。当前已支持语音识别。'
    if not voice_notice and history_requested(text):
        try:
            evidence = search_history(wx,chat,mid,text)
        except Exception as exc:
            print(json.dumps({'event':'history_retrieval_error','type':type(exc).__name__}),flush=True)
            evidence = '本次历史检索失败，不能声称已查到或编造过去的对话。'
    sticker_recognized = False
    if voice_notice:
        answer = voice_notice
        delivery = None
    elif relationship_notice:
        answer = relationship_notice
    elif mention_plan['notice'] or mention_plan['reply']:
        answer = mention_plan['notice'] or mention_plan['reply']
    elif explicit_image:
        # Persist the message intent before image submission, including failures.
        db.execute('INSERT INTO handled VALUES (?,?)',(mid,'image_pending')); db.commit()
        try:
            image_result = (send_creative_image(db,wx,pipe,chat,mid,creation_text,reference=image if creation_reference else None) if image_kind=='creation' else
                maybe_send_asset(db,wx,pipe,chat,mid,text,'')) or {}
            state = image_result.get('state','not_sent')
            receipt = (image_result.get('result') or {}).get('nativeReceipt') or {}
            if state == 'accepted' and not (image_result.get('phase') == 'completed' and
                    receipt.get('status') == 'server_accepted' and receipt.get('serviceCode') == 0):
                state = 'unconfirmed'
        except Exception as exc:
            state = 'error'
            print(json.dumps({'event':'image_reply_error','type':type(exc).__name__}),flush=True)
        # accepted is queue acceptance, not proof of delivery to the recipient.
        notices={
            'creative_reference_missing':'这次没能取得要参考的原图，请重新发一下图片，再告诉鲸鲸怎么修改。',
            'creative_subject_missing':'想画什么内容呀？可以告诉鲸鲸主题，或者发一张参考图。',
            'creative_disabled':'对话图像创作目前未启用，这次没有生成图片。',
            'creative_failed':'这次创作图片没能生成成功，暂时没发出图片。',
            'creative_rate_limited':'图片模型的额度或请求频率暂时受限，这次没能生成创作图像。',
            'creative_rejected':'这次创作图没有通过画面检查，暂时不发。',
            'creative_daily_limit':'今天的对话图像生成次数已经用完啦。',
            'creative_cooldown':'对话图像生成还在冷却中，这次没有生成新图。',
            'creative_busy':'目前有一张图片正在生成，这次暂时没有发出新图。',
            'creative_paused':'图像创作设置刚刚变更，这张图没有发出。',
            'creative_already_attempted':'这条创作请求已经处理过，未确认完成时不会重复生成或发送。',
            'not_found':'素材库里还没有这类表情，自动生图目前未启用。',
            'generation_failed':'这次新表情没能生成成功，暂时没发出图片。',
            'generation_rate_limited':'图片模型的额度或请求频率暂时受限，这次没能生成新表情。',
            'generation_rejected':'这张新表情这次没通过形象或文字检查，暂时不发。',
            'generation_daily_limit':'今天的自动生图次数已经用完啦，这次先不生成新图。',
            'generation_cooldown':'刚生成过一张新图，自动生图还在冷却中。',
            'generation_busy':'现在有一张新表情正在生成，这次暂时没有发出图片。',
            'generation_unsupported':'这次先换个单人鲸鲸表情主题吧，这类请求暂时不能按固定形象模板生成。',
            'generation_paused':'自动生图设置刚刚变更，这张图没有加入素材库或发出。',
            'generation_library_full':'素材库已经到达容量上限，这次没有加入或发出新图。',
            'generation_already_attempted':'这条请求已经尝试过，未确认完成时鲸鲸不会重复生成或发送。'}
        answer = '这张给你～' if state=='accepted' else notices.get(state,'这张图这次没能确认发出，鲸鲸就不说发好啦。')
    else:
        research = None
        plan = None if random_reply or image or evidence or quoted_context else resolve_research_plan(text, prior, sender, pipe)
        if plan:
            with span('platform_research', channel=plan['channel']):
                research = request_research(plan)
            # Links and detailed evidence must be delivered as text, not voice only.
            delivery = None
            identity_data = json.loads(identity)
            identity_data['responseDelivery'] = None
            identity = json.dumps(identity_data, ensure_ascii=False)
        with span('reply_generation_and_checks'):
            if research and not research.get('ok'):
                generated = {'reply': research.get('notice') or '这次资料查询没有完成，稍后再试一下吧。'}
            elif research:
                generated = pipe.reply(text, image, identity, prior, retrieved_context=evidence,
                                       research_context=research, **({'quoted_context':quoted_context} if quoted_context else {}))
            else:
                generated = pipe.reply(text, image, identity, prior, retrieved_context=evidence, **({'quoted_context':quoted_context} if quoted_context else {}))
        if generated.get('skip'):
            remember(chat,'user',json.dumps({'senderId':sender,'text':text},ensure_ascii=False))
            db.execute('INSERT OR IGNORE INTO handled VALUES (?,?)',(mid,'skipped')); db.commit()
            return
        sticker_recognized = bool(sticker and (generated.get('vision') or {}).get('status') in ('primary','fallback') and (generated.get('vision') or {}).get('analysis'))
        answer = natural_text(generated['reply'])
        if research and research.get('ok'):
            answer = finalize_research(answer, research)
    mention_ids = list(mention_plan['targets'])
    if mention_ids and ('这次没能生成回复' in answer or '这次没能正确整理好回复' in answer):
        answer = '想请你看看上面的问题。'
    if group and not relationship_notice and not explicit_image and not mention_plan['requested']:
        try:
            mention_ids = automatic_mention_ids(ROOT,wx,msg,answer,known_members)
        except Exception as exc:
            print(json.dumps({'event':'automatic_mention_error','type':type(exc).__name__}),flush=True)
    if mention_ids:
        # Real member mentions are a text-message capability.
        delivery = None
    # Persist intent before submission: never blindly resend an uncertain send after restart.
    db.execute('INSERT OR REPLACE INTO handled VALUES (?,?)',(mid,'submitting')); db.commit()
    key = 'jingjing-' + hashlib.sha256(mid.encode()).hexdigest()
    sent = None
    if delivery:
        sent = send_voice_reply(db,wx,chat,mid,answer,voice_policy)
        if sent.get('state') == 'failed_before_send':
            if voice_policy.get('fallback_to_text',True):
                if delivery != 'proactive':
                    answer = '这次语音没能生成成功，先用文字回复：' + answer
                sent = None
        elif sent.get('state') == 'accepted' and voice_policy.get('send_text_alongside',False):
            try:
                wx('messages','send',chat,'--text',answer,'--idempotency-key',key+'-voice-text')
            except Exception as exc:
                print(json.dumps({'event':'voice_companion_text_error','type':type(exc).__name__}),flush=True)
    if sent is None:
        sent = wx('messages','send',chat,'--text',answer,*mention_args(mention_ids),'--idempotency-key',key)
    status = sent.get('state','unknown')
    emit('reply_submitted', state=status)
    db.execute('UPDATE handled SET status=? WHERE id=?',(status,mid)); db.commit()
    remember(chat,'user',json.dumps({'senderId':sender,'sender':people.get(sender,{}).get('nickname',sender),'relationship':people.get(sender,{}).get('relationship'),'message':routing_text,**({'quotedMessage':quoted_context} if quoted_context else {})},ensure_ascii=False))
    remember(chat,'assistant',answer)
    if group and status == 'accepted' and mention_ids:
        db.execute('INSERT OR REPLACE INTO mention_turns VALUES (?,?,?,?)',(chat,json.dumps(mention_ids),answer,time.time())); db.commit()
        print(json.dumps({'event':'member_mentions','count':len(mention_ids),'state':status}),flush=True)
    if group and status == 'accepted':
        db.execute('INSERT OR REPLACE INTO active_group_turn VALUES (?,?,?)',(chat,sender,time.time())); db.commit()
    # Only recognized stickers may get a semantically matched image reply.
    # Keep the existing probability, cooldown and repeat-avoidance policy.
    sticker_asset_allowed = sticker_recognized and load_policy().get('sticker_policy', {}).get('semantic_matching', True)
    if status == 'accepted' and not explicit_image and not relationship_notice and not voice_notice and (not sticker or sticker_asset_allowed):
        try:
            image_result=maybe_send_asset(db,wx,pipe,chat,mid,text,answer)
            if image_result and image_result.get('state')=='not_found':
                notice='素材库里还没有这类表情，自动生图目前未启用。'
                result=wx('messages','send',chat,'--text',notice,'--idempotency-key',key+'-image-missing')
                if result.get('state')=='accepted':
                    remember(chat,'assistant',notice)
        except Exception as exc:
            print(json.dumps({'event':'image_reply_error','type':type(exc).__name__}),flush=True)
    if random_reply:
        db.execute('INSERT OR REPLACE INTO cooldown VALUES (?,?)',(chat,time.time())); db.commit()
    print(json.dumps({'event':'reply','chat':chat,'state':status},ensure_ascii=False),flush=True)

require_client(ROOT)

if not db.execute('SELECT 1 FROM state WHERE k=?',('cursor',)).fetchone():
    cursor = '0'
    while True:
        page = wx('events','list','--after',cursor,'--limit','100')
        items = page.get('items',[])
        if not items:
            break
        cursor = str(items[-1]['cursor'])
    save_cursor(cursor)
    print('Initialized cursor; historical messages will not be replied to.',flush=True)
def initialize_worker():
    global db, pipe, people, roster_cache
    db.close()
    db = connect(ROOT / 'autoreply.sqlite3')
    pipe = ModelPipeline()
    roster_cache = {}


def process_message(event, config):
    # Per-process state is refreshed between turns without sharing mutable dictionaries.
    updated = {x['id']:x for x in json.loads((ROOT/paths.RELATIONSHIPS).read_text(encoding='utf-8-sig'))['people']}
    if updated != people:
        roster_cache.clear()
    people.clear()
    people.update(updated)
    handle(event, config)


run_listener(ROOT, db, process_message, initialize_worker, lambda: shutdown_requested)
db.close()
