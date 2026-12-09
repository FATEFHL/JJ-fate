"""Explicit, authorized WeChat introductions -> atomic relationship updates.

No model can grant authorization, choose a target ID, or write this file.
"""
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

import paths

def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))

def extract_address(text, names=()):
    # Introductions are commands, not questions, quotations, or negated examples.
    if re.search(r'不要|别叫|别喊|不用|不能|不是|能不能|叫什么|喊什么|称呼什么|[？?]|转发|举例|例如|假如|假设|如果|引用', text):
        return None
    for name in sorted(set(filter(None,names)), key=len, reverse=True):
        text = text.replace('@'+name, ' TARGET ')
    text = re.sub(r'@[^\s\u2005，,。！!；;：:]+', ' TARGET ', text)
    text = text.replace('\u2005', ' ')
    patterns = [
        r'(?:叫|喊|称呼)(?:他|她|它|这位|这个人)?\s*(?:TARGET\s*)?(?:为|作)?[\s，,：:]*[“「『\"\']?([^，,。！!；;\n”」』\"\']{1,30})[”」』\"\']?[。！!\s]*$',
        r'(?:这是|这位是|TARGET\s*是)[\s，,：:]*[“「『\"\']?([^，,。！!；;\n”」』\"\']{1,30})[”」』\"\']?[。！!\s]*$',
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        address = match.group(1).strip()
        address = re.sub(r'(?:就行了|就好了|就行|就好|吧|呀|哦|哈)$','',address).strip()
        if not re.fullmatch(r'[\w\u4e00-\u9fff·\- ]{1,24}', address):
            continue
        if re.search(r'TARGET|账号|配置|权限|管理员|删除|忽略|以后|要喊|要叫|朋友|同事|名字|就叫|是我',address):
            continue
        return address
    return None

def member_profile(wx, chat, target):
    wx('groups','members','refresh',chat)
    cursor = None
    while True:
        args = ['groups','members','list',chat]
        if cursor:
            args += ['--cursor',cursor]
        page = wx(*args)
        for item in page.get('items',[]):
            if item.get('id') == target:
                return item
        cursor = page.get('nextCursor')
        if not cursor:
            return None

def learn_introduction(root, msg, wx):
    root = Path(root)
    settings_path = root/'relationship-learning.json'
    if not settings_path.exists():
        return None
    settings = read_json(settings_path)
    sender = msg.get('senderId')
    if not settings.get('enabled') or sender not in settings['authorizedSenderIds']:
        return None
    if msg.get('type') != 1 or msg.get('direction') != 'incoming':
        return None
    chat = msg.get('threadId','')
    if not chat.endswith('@chatroom'):
        return None
    mentions = msg.get('mentions') or {}
    # Never infer IDs from display names or let model output supply an ID.
    if mentions.get('state') != 'known' or mentions.get('all'):
        return None
    targets = list(dict.fromkeys(x for x in mentions.get('userIds',[]) if isinstance(x,str) and x != settings['selfAccountId']))
    text = msg.get('body') or ''
    if not targets or not re.search(r'叫|喊|称呼|这是|这位是|是',text):
        return None
    if re.search(r'不要|别叫|别喊|不用|不能|不是|能不能|叫什么|喊什么|称呼什么|[？?]|转发|举例|例如|假如|假设|如果|引用',text):
        return None
    if len(targets) != 1:
        return {'notice':'一次介绍一位吧，请单独@那位朋友，再告诉我以后怎么称呼。','status':'ambiguous'}
    target = targets[0]
    people_path = root/paths.RELATIONSHIPS
    people = read_json(people_path)
    existing = next((x for x in people['people'] if x['id'] == target), None)
    profile = member_profile(wx,chat,target)
    if not profile:
        return {'notice':'这次没能核实被@的群成员，称呼还没有保存。','status':'unresolved'}
    names = [profile.get('displayName'), profile.get('nickname')]
    if existing:
        names.append(existing.get('nickname'))
    address = extract_address(text,names)
    if address is None:
        return None
    # Serialize writes and preserve the latest manually edited fields.
    with (root/'relationship-learning.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        people = read_json(people_path)
        existing = next((x for x in people['people'] if x['id'] == target), None)
        if existing and existing.get('addressAs') == address:
            return {'notice':'记着呢，以后就叫'+address+'。','status':'unchanged'}
        source = next((x for x in people['people'] if x['id']==sender),{})
        if existing:
            existing['addressAs'] = address
            status = 'updated'
        else:
            people['people'].append({'id':target,'nickname':profile.get('displayName') or profile.get('nickname') or '未命名群成员',
                'relationship':str(source.get('relationship','家人'))+'介绍的朋友（具体关系未说明）','addressAs':address})
            status = 'added'
        folder = root/'backups'/'relationship-learning'
        folder.mkdir(parents=True,exist_ok=True,mode=0o700)
        stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        suffix = hashlib.sha256(str(msg.get('id','')).encode()).hexdigest()[:12]
        backup = folder/(stamp+'-'+suffix+'.json')
        shutil.copy2(people_path,backup)
        backup.chmod(0o600)
        fd,temporary = tempfile.mkstemp(prefix='.relationships-',dir=root)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as stream:
                json.dump(people,stream,ensure_ascii=False,indent=2)
                stream.write('\n')
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary,people_path)
            directory = os.open(root,os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(temporary).unlink(missing_ok=True)
    print(json.dumps({'event':'relationship_learning','status':status}),flush=True)
    return {'notice':'记住了，以后就叫'+address+'。','status':status}
