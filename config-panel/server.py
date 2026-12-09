"""LAN-only configuration UI. Reads are inert; a single explicit save commits drafts."""
import base64
from contextlib import contextmanager
import fcntl
import hashlib
import hmac
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import ipaddress
import json
import os
from pathlib import Path
import sys as _sys
# The panel is started from config-panel/, but shares modules with the bot root.
_sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from identity import self_account_id
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit, unquote, parse_qs
from PIL import Image
from scope_catalog import catalog as scope_catalog
from wechat_account import AccountManager, AccountError
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import breezeblue_client as breeze
from config_store import write_lock

ROOT = Path(os.environ.get('JINGJING_ROOT', Path(__file__).resolve().parent.parent))
WECHAT = AccountManager(ROOT)
WEB = Path(__file__).resolve().parent
FILES = {'persona':'config/persona.md', 'relationships':'config/relationships.json',
         'policy':'config/policy.json', 'scope':'autoreply-config.json',
         'models':'model-routing.json', 'generation':'image-generation.json',
         'voice':'voice-config.json', 'catalog':'media-library/catalog.json'}
LOCK = threading.RLock()
SESSIONS = {}
ATTEMPTS = {}
AUTH = ROOT/'.panel-auth.json'
# Plaintext of the generated password, kept only until the first login.
INITIAL_PASSWORD = ROOT/'.panel-initial-password'
# 公网隧道入口：cloudflared 会把 Host 重写回局域网地址，但浏览器的 Origin 仍是公网域名。
PUBLIC_ORIGINS = tuple(o.strip() for o in os.environ.get(
    'PANEL_PUBLIC_ORIGINS', '').split(',') if o.strip())

# Listen address and the Host values accepted by the panel. Defaults stay on the
# loopback interface; set PANEL_HOST/PANEL_PORT for LAN access and add the extra
# host:port values to PANEL_ALLOWED_HOSTS (comma separated).
PANEL_HOST = os.environ.get('PANEL_HOST', '127.0.0.1')
PANEL_PORT = int(os.environ.get('PANEL_PORT', '6180'))
# Client networks allowed to reach the panel. Defaults to loopback plus the
# RFC1918 private ranges; override with PANEL_ALLOW_NETS (comma separated CIDRs).
DEFAULT_ALLOW_NETS = '127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16'
ALLOW_NETS = [ipaddress.ip_network(n.strip()) for n in
              os.environ.get('PANEL_ALLOW_NETS', DEFAULT_ALLOW_NETS).split(',') if n.strip()]

ALLOWED_HOSTS = {
    f'{PANEL_HOST}:{PANEL_PORT}',
    f'127.0.0.1:{PANEL_PORT}',
    f'localhost:{PANEL_PORT}',
} | {h.strip() for h in os.environ.get('PANEL_ALLOWED_HOSTS', '').split(',') if h.strip()}
KEYFILES = {'default':'.magpie-api-key', 'chat':'.panel-chat-key',
            'vision':'.panel-vision-key', 'fallback':'.panel-fallback-key',
            'generation':'.panel-generation-key', 'generationBackup':'.panel-generation-backup-key', 'breezeblue':breeze.KEYFILE}


def atomic(path, data):
    temp = path.with_name(path.name+'.panel-tmp')
    with temp.open('wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    temp.chmod(0o600)
    temp.replace(path)


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+'\n').encode()


def read_config():
    return {key: (ROOT/name).read_text(encoding='utf-8-sig') if key=='persona'
            else json.loads((ROOT/name).read_text(encoding='utf-8-sig')) for key,name in FILES.items()}


def revision():
    digest = hashlib.sha256()
    for name in list(FILES.values())+list(KEYFILES.values()):
        path = ROOT/name
        digest.update(name.encode())
        digest.update(path.read_bytes() if path.exists() else b'')
    return digest.hexdigest()


def service(*args):
    return subprocess.run(['systemctl','--user',*args,'jingjing-autoreply.service'],
                          capture_output=True, text=True, timeout=660)


def status():
    result = service('is-active')
    return result.stdout.strip() or 'unknown'


def readable_contacts():
    """Read the daemon's current paginated catalog without changing config."""
    cursor = None
    seen_cursors = set()
    contacts = {}
    partial = False
    for _ in range(100):
        args = ['docker','compose','exec','-T','--interactive=false','wechat','wx',
            '--token-file','/run/secrets/wechat-api-token','--account','validation',
            '--json','contacts','list','--limit','100']
        if cursor:
            args += ['--cursor',cursor]
        result = subprocess.run(args,cwd=ROOT,capture_output=True,text=True,timeout=20)
        if result.returncode:
            raise ValueError('微信联系人读取失败，请稍后重试；也可以手动填写账号ID和昵称')
        page = json.loads(result.stdout)
        partial = partial or bool(page.get('coverage',{}).get('partial'))
        for item in page.get('items',[]):
            ident = item.get('id')
            category = (item.get('classification') or {}).get('category')
            if (not isinstance(ident,str) or not ident or ident.endswith('@chatroom')
                    or ident == self_account_id()
                    or category not in (None,'unknown','person','contact','friend','individual')):
                continue
            contacts[ident] = {'id':ident,'nickname':item.get('nickname') or item.get('displayName') or ident,
                'displayName':item.get('displayName') or item.get('nickname') or ident,
                'remark':item.get('remark') or ''}
        cursor = page.get('nextCursor')
        if not cursor:
            break
        if cursor in seen_cursors:
            raise ValueError('微信联系人分页异常，请稍后重试')
        seen_cursors.add(cursor)
    else:
        raise ValueError('可读联系人数量过多，请稍后重试')
    with LOCK:
        bound = {person['id'] for person in read_config()['relationships']['people']}
    available = [item for ident,item in contacts.items() if ident not in bound]
    available.sort(key=lambda item:(item['displayName'].casefold(),item['id']))
    return {'items':available,'readableCount':len(contacts),'partial':partial}


def assert_that(condition, message):
    if not condition:
        raise ValueError(message)


def safe_file(name):
    return isinstance(name,str) and bool(re.fullmatch(r'[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp|gif)',name))


def url_valid(value):
    parts = urlsplit(value)
    return parts.scheme in ('http','https') and parts.hostname and not parts.username and not parts.password and not parts.fragment and not parts.query


def check_shape(old, new, prefix='配置'):
    if isinstance(old, dict):
        assert_that(isinstance(new,dict), prefix+'必须是对象')
        for key,value in old.items():
            assert_that(key in new, prefix+'.'+key+'缺失')
            check_shape(value,new[key],prefix+'.'+key)
    elif isinstance(old,list):
        assert_that(isinstance(new,list),prefix+'必须是列表')
    elif old is not None:
        kind = bool if isinstance(old,bool) else (float if isinstance(old,(int,float)) else str)
        valid = (isinstance(new,(int,float)) and not isinstance(new,bool)) if kind==float else type(new)==kind
        assert_that(valid,prefix+'类型错误')


def validate(data, old, uploads, key_replacements=None):
    assert_that(set(data)==set(FILES),'配置分区不完整')
    check_shape(old,data)
    assert_that(1 <= len(data['persona'].strip()) <= 100000,'人设不能为空或超过10万字符')
    p,scope,models,cat = data['policy'],data['scope'],data['models'],data['catalog']
    for value,label in [(scope['randomProbability'],'群随机参与概率'),
        (p['expression_policy']['kaomoji_probability'],'颜文字概率'),
        (p['expression_policy']['emoji_probability'],'Emoji概率'),
        (p['sticker_policy']['proactive_probability'],'主动配图概率')]:
        assert_that(type(value) in (int,float) and 0<=value<=1,label+'应在0到1之间')
    assert_that(p['expression_policy']['kaomoji_probability']+p['expression_policy']['emoji_probability']<=1,'颜文字与Emoji概率之和不能超过100%')
    vp=p.get('voice_policy',{})
    assert_that(isinstance(vp,dict),'语音策略必须是对象')
    for key in ('enabled','reply_on_voice_request','reply_on_speak_request','reply_on_sing_request','respect_text_only','fallback_to_text','send_text_alongside'):
        assert_that(type(vp.get(key,False))==bool,'语音策略开关无效：'+key)
    assert_that(type(vp.get('proactive_probability',0.1)) in (int,float) and 0<=vp.get('proactive_probability',0.1)<=1,'主动语音概率应在0到1之间')
    assert_that(type(vp.get('max_characters',250))==int and 50<=vp.get('max_characters',250)<=600,'语音正文上限应为50到600字')
    for value,label in [(scope['randomCooldownSeconds'],'群冷却'),(cat['chatCooldownSeconds'],'聊天配图冷却'),(cat['globalCooldownSeconds'],'全局配图冷却')]:
        assert_that(type(value)==int and 0<=value<=86400,label+'应为0到86400秒的整数')
    assert_that(type(p['expression_policy']['max_decorations_per_message'])==int and 0<=p['expression_policy']['max_decorations_per_message']<=5,'每条装饰上限应为0到5')
    assert_that(isinstance(p['names'],list) and p['names'] and all(isinstance(x,str) and x.strip() for x in p['names']),'唤醒名称不能为空')
    sentences=p['directMessages']['usualReplySentences']
    assert_that(len(sentences)==2 and all(type(x)==int and 1<=x<=10 for x in sentences) and sentences[0]<=sentences[1],'回复句数范围应为1到10')
    for key in ('privateIds','groupIds'):
        ids=scope[key]
        assert_that(len(ids)==len(set(ids)) and all(isinstance(x,str) and x.strip() and len(x)<=150 for x in ids),'聊天范围ID重复或无效')
        assert_that(all(x.endswith('@chatroom')==(key=='groupIds') for x in ids),'群和私聊ID类型不匹配')
    persons=data['relationships']['people']
    assert_that(all(isinstance(x,dict) and isinstance(x.get('id'),str) and x['id'].strip() and all(isinstance(x.get(k),str) for k in ('nickname','relationship','addressAs')) for x in persons),'关系条目缺少ID、昵称、关系或称呼')
    assert_that(len({x['id'] for x in persons})==len(persons),'关系账号ID不能重复')
    assert_that(models.get('apiKeyFile')==old['models']['apiKeyFile'] and models.get('apiKeyEnv')==old['models']['apiKeyEnv'],'凭据文件位置不能修改')
    assert_that(url_valid(models['baseUrl']),'模型接口必须是无内嵌密钥的HTTP/HTTPS地址')
    assert_that(type(models['timeoutSeconds'])==int and 5<=models['timeoutSeconds']<=300,'模型超时应为5到300秒')
    for name in ('chatModel','visionModel','fallbackVisionModel'):
        assert_that(isinstance(models[name],str) and models[name].strip(),'模型名称不能为空')
    for role,route in models.get('routes',{}).items():
        assert_that(role in ('chat','vision','fallback') and isinstance(route,dict),'模型分组无效')
        assert_that(not route.get('baseUrl') or url_valid(route['baseUrl']),'分组接口地址无效')
        assert_that(not route.get('apiKeyFile') or route['apiKeyFile']==KEYFILES[role],'模型密钥路径无效')
    gen=data['generation']
    assert_that(type(gen.get('enabled'))==bool,'自动生图开关无效')
    assert_that(not gen.get('baseUrl') or url_valid(gen['baseUrl']),'生图接口地址无效')
    assert_that(not gen.get('apiKeyFile') or gen['apiKeyFile']==KEYFILES['generation'],'生图密钥路径无效')
    backup=gen.get('backupRoute',{})
    if backup:
        assert_that(isinstance(backup,dict),'备用生图配置无效')
        assert_that(type(backup.get('enabled'))==bool and type(backup.get('supportsReference'))==bool,'备用生图开关无效')
        assert_that(url_valid(backup.get('baseUrl','')),'备用生图接口无效')
        assert_that(isinstance(backup.get('model'),str) and 1<=len(backup['model'].strip())<=200,'备用生图模型无效')
        assert_that(backup.get('apiKeyFile')==KEYFILES['generationBackup'],'备用生图密钥路径无效')
    if gen.get('enabled') or 'promptTemplate' in gen:
        assert_that(isinstance(gen.get('model'),str) and bool(gen['model'].strip()),'生图模型不能为空')
        assert_that(isinstance(gen.get('promptTemplate'),str) and 100<=len(gen['promptTemplate'])<=10000 and all(x in gen['promptTemplate'] for x in ('{title}','{scene}')),'通用模板必须包含{title}与{scene}两个替换项')
        assert_that(gen.get('referenceFiles')==['media-library/hug.png'],'通用表情模板使用固定抱抱参考图')
        if gen.get('enabled'):
            assert_that(any(isinstance(x,dict) and x.get('file')=='hug.png' for x in cat['items']) and (ROOT/'media-library/hug.png').is_file(),'自动生图启用时请保留素材库中的抱抱参考图')
        assert_that(type(gen.get('dailyLimit'))==int and 1<=gen['dailyLimit']<=200,'每日生图上限应为1到200张')
        assert_that(type(gen.get('minimumIntervalSeconds'))==int and 0<=gen['minimumIntervalSeconds']<=3600,'生图间隔应为0到3600秒')
        assert_that(type(gen.get('timeoutSeconds'))==int and 15<=gen['timeoutSeconds']<=180,'生图超时应为15到180秒')
        assert_that(type(gen.get('proactiveGenerationEnabled',False))==bool,'主动表情生成开关无效')
        gen['onlyExplicitRequests']=not gen.get('proactiveGenerationEnabled',False)
    creative=gen.get('creativeImages')
    if creative is not None:
        assert_that(isinstance(creative,dict),'对话图像创作配置必须是对象')
        assert_that(type(creative.get('enabled'))==bool,'对话图像创作开关无效')
        assert_that(isinstance(creative.get('model'),str) and 1<=len(creative['model'].strip())<=200,'创作图像模型名称无效')
        assert_that(creative.get('storageDirectory')=='creative-images','创作图像固定保存在creative-images目录')
        assert_that(isinstance(creative.get('promptTemplate'),str) and 50<=len(creative['promptTemplate'])<=10000 and '{request}' in creative['promptTemplate'],'创作提示词必须包含{request}')
        assert_that(type(creative.get('dailyLimit'))==int and 1<=creative['dailyLimit']<=200,'每日创作图像上限应为1到200张')
        assert_that(type(creative.get('minimumIntervalSeconds'))==int and 0<=creative['minimumIntervalSeconds']<=3600,'创作图像间隔应为0到3600秒')
        assert_that(type(creative.get('timeoutSeconds'))==int and 15<=creative['timeoutSeconds']<=180,'创作图像超时应为15到180秒')
    voice=data['voice']
    assert_that(voice['provider'] in ('edge-tts','breezeblue'),'语音服务只能为edge-tts或breezeblue')
    assert_that(bool(re.fullmatch(r'[a-zA-Z0-9-]{3,100}',voice['voice'])),'语音名称无效')
    for key,unit,limit in [('rate','%',100),('volume','%',100),('pitch','Hz',100)]:
        assert_that(bool(re.fullmatch(r'[+-]\d{1,3}'+unit,voice[key])) and abs(int(voice[key][:-len(unit)]))<=limit,'语音'+key+'格式或范围无效')
    bb=voice.get('breezeblue',{})
    assert_that(isinstance(bb,dict),'BreezeBlue配置必须是对象')
    if bb or voice['provider']=='breezeblue':
        assert_that(bb.get('baseUrl','').rstrip('/')==breeze.BASE_URL,'BreezeBlue请使用官方API地址')
        assert_that(isinstance(bb.get('modelId'),str) and bool(re.fullmatch(r'[A-Za-z0-9._-]{1,120}',bb['modelId'])),'BreezeBlue模型名称无效')
        assert_that(isinstance(bb.get('voiceId'),str) and (not bb['voiceId'] or bool(re.fullmatch(r'voc_[A-Za-z0-9_-]{1,120}',bb['voiceId']))),'BreezeBlue Voice ID格式无效')
        assert_that(isinstance(bb.get('languageCode'),str) and (not bb['languageCode'] or bool(re.fullmatch(r'[a-z]{2}',bb['languageCode']))),'BreezeBlue语言应为两位小写代码或留空')
        assert_that(isinstance(bb.get('instructions'),str) and len(bb['instructions'])<=1000,'BreezeBlue演绎指令不能超过1000字符')
        assert_that(type(bb.get('guidanceScale')) in (int,float) and 1<=bb['guidanceScale']<=10,'BreezeBlue指令强度应为1到10')
        assert_that(type(bb.get('timeoutSeconds'))==int and 5<=bb['timeoutSeconds']<=35,'BreezeBlue超时应为5到35秒')
        assert_that(type(bb.get('fallbackToEdge'))==bool,'BreezeBlue备用小艺开关无效')
    if voice['provider']=='breezeblue':
        assert_that(bool(bb.get('voiceId')),'切换BreezeBlue前请先选择或填写音色Voice ID')
        assert_that((ROOT/breeze.KEYFILE).is_file() or 'breezeblue' in (key_replacements or {}),'切换BreezeBlue前请先保存API Key')
    seen=set()
    assert_that(len(cat['items'])<=1000,'素材最多1000项')
    for item in cat['items']:
        assert_that(isinstance(item,dict) and re.fullmatch(r'[A-Za-z0-9_-]{1,80}',item.get('id','')),'素材ID只能包含字母、数字、下划线和短横线')
        assert_that(item['id'] not in seen,'素材ID重复')
        seen.add(item['id'])
        assert_that(safe_file(item.get('file')),'素材文件名无效')
        assert_that(isinstance(item.get('description'),str) and isinstance(item.get('tags'),list) and all(isinstance(x,str) and 0<len(x)<=100 for x in item['tags']),'素材描述或触发词无效')
        assert_that(type(item.get('enabled',True))==bool,'素材启用项无效')
        assert_that(item['file'] in uploads or (ROOT/'media-library'/item['file']).is_file(),'素材文件不存在：'+item['file'])
    # Keep legacy duplicate fields in agreement with the authoritative controls.
    p['groups']['randomParticipationProbability']=scope['randomProbability']
    p['groups']['randomParticipationCooldownSeconds']=scope['randomCooldownSeconds']
    models['automaticWechatRepliesEnabled']=scope['enabled']
    cat['automaticProbability']=p['sticker_policy']['proactive_probability']


def decode_uploads(items):
    assert_that(isinstance(items,list) and len(items)<=30,'单次最多上传30张图片')
    result={}
    for item in items:
        name=item.get('file')
        assert_that(safe_file(name) and name.startswith('upload-'),'上传文件名无效')
        raw=base64.b64decode(item['base64'],validate=True)
        assert_that(0<len(raw)<=8*1024*1024,'单张图片不得超过8MB')
        with Image.open(io.BytesIO(raw)) as image:
            assert_that(image.width*image.height<=25000000,'图片像素过大')
            expected={'.jpg':'JPEG','.jpeg':'JPEG','.png':'PNG','.webp':'WEBP','.gif':'GIF'}[Path(name).suffix]
            assert_that(image.format==expected,'图片格式与后缀不匹配')
            image.verify()
        result[name]=raw
    return result


@contextmanager
def generation_idle():
    # Acquire before the config lock: a running generator needs that lock to publish.
    with (ROOT/'.image-generation.lock').open('a') as stream:
        try:
            fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('正在生成图片，请等待本次出图完成后再保存；当前草稿尚未写入') from None
        try:
            yield
        finally:
            fcntl.flock(stream,fcntl.LOCK_UN)

def commit(payload):
    with LOCK,generation_idle(),write_lock(ROOT):
        assert_that(payload.get('revision')==revision(),'配置已被其他页面或程序修改，请先重新加载后再编辑')
        old=read_config()
        data=payload['config']
        uploads=decode_uploads(payload.get('uploads',[]))
        assert_that(all(x in {a['file'] for a in data['catalog']['items']} for x in uploads),'上传图片必须加入素材列表')
        replacements=payload.get('keys',{})
        assert_that(set(replacements)<=set(KEYFILES),'密钥分组无效')
        for role,key in replacements.items():
            assert_that(isinstance(key,str) and 0<len(key)<=4096 and '\n' not in key and '\r' not in key,'密钥格式无效')
            if role in ('chat','vision','fallback'):
                data['models'].setdefault('routes',{}).setdefault(role,{})['apiKeyFile']=KEYFILES[role]
            elif role=='generation':
                data['generation']['apiKeyFile']=KEYFILES[role]
            elif role=='generationBackup':
                data['generation'].setdefault('backupRoute',{})['apiKeyFile']=KEYFILES[role]
        validate(data,old,uploads,replacements)
        changes={ROOT/name:(data[key].encode() if key=='persona' else json_bytes(data[key])) for key,name in FILES.items()}
        changes.update({ROOT/'media-library'/name:raw for name,raw in uploads.items()})
        changes.update({ROOT/KEYFILES[role]:value.encode() for role,value in replacements.items()})
        changes={path:raw for path,raw in changes.items() if not path.exists() or path.read_bytes()!=raw}
        old_files={x['file'] for x in old['catalog']['items']}
        new_files={x['file'] for x in data['catalog']['items']}
        removals=[ROOT/'media-library'/name for name in old_files-new_files if safe_file(name)]
        if not changes and not removals:
            return {'ok':True,'changed':False,'message':'配置没有变化，无需重载'}
        backup=ROOT/'backups'/('panel-'+time.strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(3))
        backup.mkdir(mode=0o700,parents=True)
        snapshots={path:path.read_bytes() if path.exists() else None for path in set(changes)|set(removals)}
        for path,raw in snapshots.items():
            if raw is not None:
                dest=backup/path.relative_to(ROOT)
                dest.parent.mkdir(parents=True,exist_ok=True)
                atomic(dest,raw)
        running=status()=='active'
        if running:
            assert_that(service('stop').returncode==0,'暂停机器人失败，未写入配置')
        try:
            with sqlite3.connect(ROOT/'autoreply.sqlite3') as src, sqlite3.connect(backup/'autoreply.sqlite3') as dst:
                src.backup(dst)
            for path,raw in changes.items(): atomic(path,raw)
            for path in removals: path.unlink(missing_ok=True)
            if running:
                assert_that(service('start').returncode==0,'重载机器人失败')
                time.sleep(1)
                assert_that(status()=='active','机器人未能启动')
        except Exception:
            if running: service('stop')
            for path,raw in snapshots.items():
                if raw is None: path.unlink(missing_ok=True)
                else: atomic(path,raw)
            if running: service('start')
            raise
        return {'ok':True,'changed':True,'message':'配置已保存'+('，机器人已重载' if running else '；机器人保持原停止状态'), 'backup':backup.name}


class Handler(BaseHTTPRequestHandler):
    server_version='JingjingPanel/1.0'
    def log_message(self,*args): pass

    def respond(self,code,data,kind='application/json; charset=utf-8',headers=None):
        raw=json_bytes(data) if not isinstance(data,bytes) else data
        self.send_response(code)
        self.send_header('Content-Type',kind)
        self.send_header('Content-Length',str(len(raw)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        for key,value in (headers or {}).items(): self.send_header(key,value)
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass  # A browser may cancel an image request while changing sections.

    def allowed(self):
        addr=ipaddress.ip_address(self.client_address[0])
        return any(addr in net for net in ALLOW_NETS)

    def session(self):
        jar=cookies.SimpleCookie()
        try: jar.load(self.headers.get('Cookie',''))
        except cookies.CookieError: return None
        token=jar.get('jj_session')
        entry=SESSIONS.get(token.value) if token else None
        return entry if entry and entry['expires']>time.time() else None

    def body(self):
        length=int(self.headers.get('Content-Length','0'))
        assert_that(0<length<=40*1024*1024,'请求体为空或超过40MB')
        assert_that(self.headers.get('Content-Type','').split(';')[0]=='application/json','只支持JSON请求')
        return json.loads(self.rfile.read(length),parse_constant=lambda x: (_ for _ in ()).throw(ValueError('非法数值')))

    def do_GET(self):
        if not self.allowed(): return self.respond(403,{'error':'只允许局域网访问'})
        host=self.headers.get('Host','')
        if host not in ALLOWED_HOSTS:
            return self.respond(403,{'error':'访问地址无效'})
        path=urlsplit(self.path).path
        if path in ('/','/app.js','/style.css'):
            file=WEB/({'/':'index.html'}.get(path,path.lstrip('/')))
            return self.respond(200,file.read_bytes(),{'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8'}[file.suffix])
        session=self.session()
        if not session: return self.respond(401,{'error':'请先登录'})
        if path in ('/api/wechat/status', '/api/wechat/qr'):
            try:
                return self.respond(200, WECHAT.status() if path.endswith('/status') else WECHAT.qr())
            except (AccountError, OSError):
                return self.respond(503,{'error':'微信状态或二维码暂时读取失败，请稍后刷新。'})
        if path=='/api/config':
            with LOCK:
                return self.respond(200,{'config':read_config(),'revision':revision(),'csrf':session['csrf'],
                    'service':status(),'keyPresent':{role:(ROOT/file).is_file() for role,file in KEYFILES.items()},
                    'capabilities':{'voice':(ROOT/'voice-capabilities.json').is_file(),
                        'voiceRecognition':False,'singing':False,'automaticGeneration':False}})
        if path=='/api/scope-catalog':
            try:
                return self.respond(200,scope_catalog(ROOT))
            except (ValueError,OSError):
                return self.respond(503,{'error':'联系人与群聊暂时读取失败，请稍后重试'})
        if path=='/api/contacts':
            try:
                return self.respond(200,readable_contacts())
            except (ValueError,subprocess.TimeoutExpired):
                return self.respond(503,{'error':'微信联系人暂时读取失败，请重试或手动填写账号ID和昵称'})
        if path=='/api/breezeblue/catalog':
            try:
                query=parse_qs(urlsplit(self.path).query,max_num_fields=10)
                search=query.get('search',[''])[0]
                token=query.get('pageToken',[''])[0]
                kind=query.get('voiceType',['all'])[0]
                assert_that(len(search)<=200 and len(token)<=4096 and kind in ('all','default','personal'),'目录查询参数无效')
                with LOCK:
                    bb=dict(breeze.DEFAULT_CONFIG,**read_config()['voice'].get('breezeblue',{}))
                return self.respond(200,breeze.catalog(ROOT,bb,search,kind,token))
            except (ValueError,breeze.BreezeError) as exc:
                return self.respond(400,{'error':str(exc)[:300]})
        if path.startswith('/media/'):
            name=unquote(path[len('/media/'):])
            if not safe_file(name): return self.respond(404,{'error':'图片不存在'})
            with LOCK:
                if name not in {x['file'] for x in read_config()['catalog']['items']}:
                    return self.respond(404,{'error':'图片不存在'})
                file=ROOT/'media-library'/name
                if file.is_file(): return self.respond(200,file.read_bytes(),'image/'+('jpeg' if file.suffix in ('.jpg','.jpeg') else file.suffix[1:]))
        return self.respond(404,{'error':'不存在的地址'})

    def do_POST(self):
        if not self.allowed(): return self.respond(403,{'error':'只允许局域网访问'})
        host=self.headers.get('Host','')
        if host not in ALLOWED_HOSTS or self.headers.get('Origin') not in ('http://'+host,)+PUBLIC_ORIGINS:
            return self.respond(403,{'error':'请求来源无效'})
        try:
            path=urlsplit(self.path).path
            body=self.body()
            if path=='/api/login':
                ip=self.client_address[0]
                with LOCK:
                    attempts=[x for x in ATTEMPTS.get(ip,[]) if time.time()-x<300]
                    ATTEMPTS[ip]=attempts
                    if len(attempts)>=10: return self.respond(429,{'error':'登录尝试过多，请五分钟后重试'})
                    cfg=json.loads(AUTH.read_text())
                    password=body.get('password','')
                    assert_that(isinstance(password,str) and len(password)<=1024,'密码格式错误')
                    hashed=hashlib.scrypt(password.encode(),salt=bytes.fromhex(cfg['salt']),n=16384,r=8,p=1).hex()
                    if not hmac.compare_digest(hashed,cfg['hash']):
                        attempts.append(time.time())
                        return self.respond(401,{'error':'管理密码不正确'})
                    ATTEMPTS[ip]=[]
                    for token in list(SESSIONS):
                        if SESSIONS[token]['expires']<time.time(): del SESSIONS[token]
                    INITIAL_PASSWORD.unlink(missing_ok=True)
                    token=secrets.token_urlsafe(32)
                    SESSIONS[token]={'csrf':secrets.token_urlsafe(32),'expires':time.time()+43200}
                return self.respond(200,{'ok':True},headers={'Set-Cookie':'jj_session='+token+'; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200'})
            session=self.session()
            if not session: return self.respond(401,{'error':'登录已过期，请重新登录'})
            if not hmac.compare_digest(self.headers.get('X-CSRF-Token',''),session['csrf']):
                return self.respond(403,{'error':'保存凭证无效，请重新加载页面'})
            if path=='/api/wechat/action':
                try:
                    assert_that(isinstance(body,dict) and body.get('action') in ('login','qr-login','cancel','logout'),'不支持的账号操作')
                    return self.respond(200,WECHAT.action(body['action']))
                except AccountError as exc:
                    return self.respond(503,{'error':str(exc)})
            if path=='/api/scope-catalog/refresh':
                return self.respond(200,scope_catalog(ROOT,refresh=True))
            if path=='/api/save': return self.respond(200,commit(body))
            if path=='/api/password':
                current=body.get('current','')
                replacement=body.get('next','')
                assert_that(isinstance(current,str) and isinstance(replacement,str),'密码格式错误')
                assert_that(8<=len(replacement)<=1024,'新密码至少 8 位')
                cfg=json.loads(AUTH.read_text(encoding='utf-8'))
                verify=hashlib.scrypt(current.encode(),salt=bytes.fromhex(cfg['salt']),
                                      n=16384,r=8,p=1).hex()
                if not hmac.compare_digest(verify,cfg['hash']):
                    return self.respond(403,{'error':'当前密码不正确'})
                salt=secrets.token_bytes(16)
                hashed=hashlib.scrypt(replacement.encode(),salt=salt,n=16384,r=8,p=1).hex()
                with LOCK:
                    temp=AUTH.with_name(AUTH.name+'.tmp')
                    temp.write_text(json.dumps({'salt':salt.hex(),'hash':hashed}),encoding='utf-8')
                    temp.chmod(0o600)
                    temp.replace(AUTH)
                    INITIAL_PASSWORD.unlink(missing_ok=True)
                return self.respond(200,{'ok':True})
            if path=='/api/logout':
                session['expires']=0
                return self.respond(200,{'ok':True},headers={'Set-Cookie':'jj_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'})
            return self.respond(404,{'error':'不存在的操作'})
        except (ValueError,KeyError,TypeError) as exc:
            return self.respond(400,{'error':str(exc)[:300]})
        except Exception as exc:
            print('panel request failed:',type(exc).__name__,flush=True)
            return self.respond(500,{'error':'操作失败，配置已回滚或未写入。请检查服务日志。'})


def ensure_auth():
    """Create the admin password on first run.

    Uses PANEL_PASSWORD when set, otherwise generates a random one and prints it
    once so the operator can log in and change it.
    """
    if AUTH.is_file():
        return
    password = os.environ.get('PANEL_PASSWORD') or secrets.token_urlsafe(12)
    salt = secrets.token_bytes(16)
    hashed = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1).hex()
    temp = AUTH.with_name(AUTH.name + '.init')
    temp.write_text(json.dumps({'salt': salt.hex(), 'hash': hashed}), encoding='utf-8')
    temp.chmod(0o600)
    temp.replace(AUTH)
    hint = INITIAL_PASSWORD.with_name(INITIAL_PASSWORD.name + '.tmp')
    hint.write_text(password + '\n', encoding='utf-8')
    hint.chmod(0o600)
    hint.replace(INITIAL_PASSWORD)
    print(f'管理密码已初始化：{password}', flush=True)
    print(f'密码同时写入 {INITIAL_PASSWORD}（首次登录后自动删除）。', flush=True)
    print('登录后可在「总览」页修改密码。', flush=True)


if __name__=='__main__':
    os.umask(0o077)
    ensure_auth()
    print(f'Jingjing panel listening on {PANEL_HOST}:{PANEL_PORT}',flush=True)
    ThreadingHTTPServer((PANEL_HOST,PANEL_PORT),Handler).serve_forever()
