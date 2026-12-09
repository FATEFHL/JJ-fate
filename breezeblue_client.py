"""Small BreezeBlue HTTP adapter. No secret values or upstream bodies in errors."""
import json
from pathlib import Path
import re
import urllib.error
import urllib.parse
import urllib.request

BASE_URL='https://api.breeze.blue/v1'
KEYFILE='.panel-breezeblue-key'
DEFAULT_CONFIG=dict(baseUrl=BASE_URL,modelId='breeze-tts-2',voiceId='',languageCode='zh',
    instructions='',guidanceScale=1.0,timeoutSeconds=35,fallbackToEdge=True)


class BreezeError(RuntimeError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def request(root, config, path, payload=None, query=None, audio=False):
    if config.get('baseUrl',BASE_URL).rstrip('/')!=BASE_URL:
        raise BreezeError('BreezeBlue接口地址无效')
    file=Path(root)/KEYFILE
    if not file.is_file() or not (key:=file.read_text().strip()):
        raise BreezeError('请先在控制台填写BreezeBlue API Key并确定保存')
    url=BASE_URL+'/'+path.lstrip('/')
    if query:
        url+='?'+urllib.parse.urlencode({k:v for k,v in query.items() if v not in (None,'')})
    body=json.dumps(payload,ensure_ascii=False).encode() if payload is not None else None
    req=urllib.request.Request(url,data=body,headers={'xi-api-key':key,
        'Content-Type':'application/json','Accept':'audio/mpeg' if audio else 'application/json',
        'User-Agent':'JingjingPanel/1.0'})
    try:
        opener=urllib.request.build_opener(NoRedirect())
        with opener.open(req,timeout=config.get('timeoutSeconds',35)) as response:
            if response.status!=200:
                raise BreezeError('BreezeBlue没有返回完整结果')
            mime=response.headers.get('Content-Type','').split(';')[0].lower()
            raw=response.read(2*1024*1024+1)
            if len(raw)>2*1024*1024:
                raise BreezeError('BreezeBlue返回内容过大')
            if audio:
                if not raw or mime not in ('audio/mpeg','audio/mp3','application/octet-stream'):
                    raise BreezeError('BreezeBlue未返回有效MP3音频')
                return raw
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        if exc.code==403:
            try:
                problem=json.loads(exc.read(4096))
                if problem.get('error_code')==1010:
                    raise BreezeError('BreezeBlue上游网关拒绝了客户端标识（HTTP 403 / 1010），请检查客户端请求设置') from None
            except (ValueError,AttributeError):
                pass
        message={401:'API Key无效或已过期',403:'请求被拒绝，请检查Key权限或上游访问限制',404:'模型或音色不存在',
            422:'模型、语言或音色参数不兼容',429:'额度不足或请求受限，请检查账号额度',
            503:'服务暂时不可用',504:'语音生成超时'}.get(exc.code,'接口请求失败')
        raise BreezeError('BreezeBlue：'+message+'（HTTP '+str(exc.code)+'）') from None
    except (urllib.error.URLError,TimeoutError):
        raise BreezeError('BreezeBlue连接失败或超时，请稍后重试') from None
    except (ValueError,UnicodeError):
        raise BreezeError('BreezeBlue返回的数据格式无效') from None


def catalog(root, config, search='', voice_type='all', page_token=''):
    query={'language_code':config.get('languageCode') or None,'voice_type':voice_type,
           'search':search,'page_size':50,'next_page_token':page_token}
    models=request(root,config,'models')
    voices=request(root,config,'voices',query=query)
    if not isinstance(models,list) or not isinstance(voices,dict) or not isinstance(voices.get('voices'),list):
        raise BreezeError('BreezeBlue目录格式与预期不符')
    return {'models':[{'id':m['model_id'],'name':m.get('name') or m['model_id'],
        'languages':[l.get('language_id') for l in m.get('languages',[])]} for m in models if isinstance(m.get('model_id'),str)],
        'voices':[{'id':v['voice_id'],'name':v.get('name') or v['voice_id'],
            'language':v.get('language_code'),'type':v.get('voice_type')} for v in voices['voices'] if isinstance(v.get('voice_id'),str)],
        'nextPageToken':voices.get('next_page_token') or '', 'hasMore':bool(voices.get('has_more'))}


def synthesize(root, config, text, destination):
    voice=config.get('voiceId','')
    if not re.fullmatch(r'voc_[A-Za-z0-9_-]{1,120}',voice):
        raise BreezeError('请先选择并保存BreezeBlue音色Voice ID')
    body={'text':text,'model_id':config.get('modelId','breeze-tts-2'),
          'voice_settings':{'guidance_scale':config.get('guidanceScale',1.0)}}
    if config.get('languageCode'):
        body['language_code']=config['languageCode']
    if config.get('instructions'):
        body['instructions']=config['instructions']
    raw=request(root,config,'text-to-speech/'+voice,payload=body,query={'output_format':'mp3'},audio=True)
    Path(destination).write_bytes(raw)
