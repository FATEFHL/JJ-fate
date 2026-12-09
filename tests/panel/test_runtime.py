"""Verify independent model routes without making upstream requests."""

from pathlib import Path as _LayoutPath
import sys as _layout_sys
PROJECT_ROOT = _LayoutPath(__file__).resolve().parents[2]
_layout_sys.path.insert(0, str(PROJECT_ROOT))
_layout_sys.path.insert(0, str(PROJECT_ROOT / "config-panel"))

import base64
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

root=PROJECT_ROOT
sys.path.insert(0,str(root))
spec=importlib.util.spec_from_file_location('pipeline_staged',PROJECT_ROOT/'model_pipeline.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
class Response:
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def read(self):return json.dumps({'choices':[{'message':{'content':'识图成功'},'finish_reason':'stop'}]}).encode()
with tempfile.TemporaryDirectory() as directory:
    folder=Path(directory)
    (folder/'default-key').write_text('dummy-default')
    (folder/'vision-key').write_text('dummy-vision')
    (folder/'fallback-key').write_text('dummy-fallback')
    (folder/'image.png').write_bytes(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='))
    module.ROOT=folder
    pipe=module.ModelPipeline.__new__(module.ModelPipeline)
    pipe.config={'baseUrl':'http://default.invalid/v1','apiKeyEnv':'TEST_UNUSED_JJ','apiKeyFile':'default-key','timeoutSeconds':10,
      'chatModel':'same-model','visionModel':'same-model','fallbackVisionModel':'same-model',
      'routes':{'vision':{'baseUrl':'http://vision.invalid/v1','apiKeyFile':'vision-key'},'fallback':{'baseUrl':'http://fallback.invalid/v1','apiKeyFile':'fallback-key'}}}
    calls=[]
    def open_request(request,**kwargs):
        calls.append((request.full_url,request.get_header('Authorization')))
        if request.full_url.startswith('http://vision'):raise TimeoutError('injected')
        return Response()
    with patch.object(module.urllib.request,'urlopen',open_request):
        assert pipe.call('same-model',[])=='识图成功'
        result=pipe.analyze_image(folder/'image.png')
    assert result['status']=='fallback'
    assert calls==[('http://default.invalid/v1/chat/completions','Bearer dummy-default'),('http://vision.invalid/v1/chat/completions','Bearer dummy-vision'),('http://fallback.invalid/v1/chat/completions','Bearer dummy-fallback')]
print('PASS: same model name independently routes text/primary/fallback to correct endpoints and credentials; primary failure reaches fallback; no upstream calls')
