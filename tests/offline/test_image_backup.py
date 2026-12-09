"""Backup dispatch tests without external requests or WeChat sends."""

from pathlib import Path as _LayoutPath
import sys as _layout_sys
PROJECT_ROOT = _LayoutPath(__file__).resolve().parents[2]
_layout_sys.path.insert(0, str(PROJECT_ROOT))

from pathlib import Path
from unittest.mock import patch
import image_backend as backend

backup={'enabled':True,'name':'KKKKK','model':'gpt-image-2.5-1k',
        'baseUrl':'https://image.kuaipao.pro/v2','apiKeyFile':'.panel-generation-backup-key','supportsReference':True}
cfg={'model':'primary','backupRoute':backup}
root=Path('/unused');reference=Path('/reference.png')
with patch.object(backend,'_draw_image',return_value=(b'image','primary')) as call:
    assert backend.draw_image(root,cfg,'prompt')==(b'image','primary')
    assert call.call_count==1
for status in (429,500,502,503,504):
    with patch.object(backend,'_draw_image',side_effect=[backend.ImageBackendError(status),(b'image','backup')]) as call:
        assert backend.draw_image(root,cfg,'prompt',reference)==(b'image','backup')
        args=call.call_args_list[1].args
        assert args[1]['model']==backup['model'] and args[1]['apiKeyFile']==backup['apiKeyFile']
        assert args[2:] == ('prompt',reference)
for error in (backend.ImageBackendError(401),backend.ImageBackendError(400),TimeoutError()):
    with patch.object(backend,'_draw_image',side_effect=error) as call:
        try:backend.draw_image(root,cfg,'prompt')
        except type(error):pass
        else:raise AssertionError('Expected failure')
        assert call.call_count==1
for route in (dict(backup,enabled=False),dict(backup,supportsReference=False)):
    with patch.object(backend,'_draw_image',side_effect=backend.ImageBackendError(429)) as call:
        try:backend.draw_image(root,dict(cfg,backupRoute=route),'prompt',reference)
        except backend.ImageBackendError:pass
        else:raise AssertionError('Expected failure')
        assert call.call_count==1
with patch.object(backend,'_draw_image',side_effect=backend.ImageBackendError(503)) as call:
    try:backend.draw_image(root,cfg,'prompt')
    except backend.ImageBackendError:pass
    assert call.call_count==2
print('Image backup dispatch checks passed')
