"""Shared image transport; reference is optional and never implicit."""
import base64
import io
import json
from pathlib import Path
import urllib.request
import urllib.error
from PIL import Image

class ImageBackendError(RuntimeError):
    def __init__(self,status_code):
        self.status_code=status_code
        super().__init__('Image generation HTTP '+str(status_code))


def reference_data_uri(reference):
    with Image.open(reference) as image:
        if image.width * image.height > 25_000_000:
            raise ValueError('Reference image too large')
        output = io.BytesIO()
        image.convert('RGBA' if 'A' in image.getbands() or 'transparency' in image.info else 'RGB').save(output, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(output.getvalue()).decode()

def draw_image(root,cfg,prompt,reference=None):
    try:
        return _draw_image(root,cfg,prompt,reference)
    except ImageBackendError as exc:
        backup=cfg.get('backupRoute',{})
        if exc.status_code not in (429,500,502,503,504) or not backup.get('enabled'):
            raise
        if reference is not None and not backup.get('supportsReference',False):
            raise
        route=dict(cfg,**backup)
        return _draw_image(root,route,prompt,reference)

def _draw_image(root,cfg,prompt,reference=None):
    root=Path(root)
    routing=json.loads((root/'model-routing.json').read_text(encoding='utf-8-sig'))
    keyfile=cfg.get('apiKeyFile') or routing['apiKeyFile']
    if keyfile not in (routing['apiKeyFile'],'.panel-generation-key','.panel-generation-backup-key'):raise ValueError('Invalid key file')
    key=(root/keyfile).read_text().strip()
    body={'model':cfg['model'],'prompt':prompt,'n':1,'size':'1024x1024','response_format':'b64_json'}
    endpoint='/images/generations'
    if reference is not None:
        body['image']=reference_data_uri(reference)
        endpoint='/images/edits'
    request=urllib.request.Request((cfg.get('baseUrl') or routing['baseUrl']).rstrip('/')+endpoint,data=json.dumps(body).encode(),
        headers={'Authorization':'Bearer '+key,'Content-Type':'application/json','User-Agent':'JingjingImageGenerator/1.0'})
    try:
        with urllib.request.urlopen(request,timeout=cfg.get('timeoutSeconds',120)) as response:data=json.load(response)
    except urllib.error.HTTPError as exc:
        raise ImageBackendError(exc.code) from None
    item=data.get('data',[{}])[0]
    if not item.get('b64_json'):raise ValueError('No inline image returned')
    return base64.b64decode(item['b64_json'],validate=True),data.get('model') or cfg['model']

def inspect_bytes(raw):
    if not 100<len(raw)<=10*1024*1024:raise ValueError('Image size invalid')
    with Image.open(io.BytesIO(raw)) as image:
        fmt=image.format;dimensions=image.size;image.verify()
    if dimensions!=(1024,1024) or fmt not in ('PNG','JPEG','WEBP'):raise ValueError('Image dimensions/format invalid')
    return {'PNG':'.png','JPEG':'.jpg','WEBP':'.webp'}[fmt]
