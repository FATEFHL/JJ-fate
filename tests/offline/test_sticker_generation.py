"""Isolated generation/review/publication tests. No upstream calls or messages."""

from pathlib import Path as _LayoutPath
import sys as _layout_sys
PROJECT_ROOT = _LayoutPath(__file__).resolve().parents[2]
_layout_sys.path.insert(0, str(PROJECT_ROOT))

import json
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch
import sticker_generation as gen
import media_reply as media
from asset_search import AssetIndex

SOURCE=PROJECT_ROOT
raw=(SOURCE/'tests/fixtures/studying.jpg').read_bytes()
class Pipe:
    config={'chatModel':'chat','visionModel':'vision','fallbackVisionModel':'fallback'}
    approved=True
    def call(self,model,messages,**kwargs):
        if model=='chat':
            text=json.loads(messages[-1]['content'])['request']
            return json.dumps({'action':'generate','title':text,'scene':'单手托腮，神情专注，保留原角色服饰与鲸尾。','tags':[text,'思索','思考一下']},ensure_ascii=False)
        return json.dumps({'approved':self.approved,'identityConsistent':self.approved,'titleMatches':self.approved,'issues':[]})

with tempfile.TemporaryDirectory() as temp:
    root=Path(temp);(root/'media-library').mkdir()
    shutil.copy2(SOURCE/'media-library/hug.png',root/'media-library/hug.png')
    original={'enabled':True,'globalCooldownSeconds':0,'chatCooldownSeconds':0,'items':[{'id':'hug','file':'hug.png','description':'抱抱','tags':['抱抱']} ]}
    (root/'media-library/catalog.json').write_text(json.dumps(original))
    cfg={'enabled':True,'model':'antigravity/gemini-3.1-flash-image','referenceFiles':['media-library/hug.png'],
        'promptTemplate':gen.DEFAULT_TEMPLATE,'dailyLimit':20,'minimumIntervalSeconds':0,'timeoutSeconds':120,'onlyExplicitRequests':True}
    def savecfg(): (root/'image-generation.json').write_text(json.dumps(cfg))
    def library():return json.loads((root/'media-library/catalog.json').read_text())
    savecfg();pipe=Pipe();gen.ROOT=root
    # A catalog theme is independent of visible lettering.
    for mode,phrase in [('auto','素材主题名不必出现在画面中'),('none','禁止出现标题'),('captioned','需要配字')]:
        plan={'title':'学习中','scene':'伏案看书','textMode':mode}
        prompt=gen.render_prompt(cfg,plan)
        assert phrase in prompt and '顶部只写' not in prompt
        captured=[]
        def review_call(model,messages,**kwargs):
            captured.append(json.loads(messages[1]['content'][0]['text']))
            return json.dumps({'approved':True,'identityConsistent':True,'titleMatches':True,'issues':[]})
        with patch.object(pipe,'call',side_effect=review_call):
            assert gen.review_image(pipe,root/'media-library/hug.png',raw,'.jpg',plan)[1]
        assert captured[0]['textMode']==mode
        assert '不得因没有标题而拒绝' in captured[0]['task']
    assert gen.generate_and_store(pipe,'思考中','not-explicit',explicit=False)['state']=='generation_disabled'
    with patch.object(gen,'draw_image',return_value=(raw,'test-image-model')) as draw:
        result=gen.generate_and_store(pipe,'思考中','chat:one')
        assert result['state']=='ready' and result['asset']['source']=='generated'
        asset=result['asset'];assert (root/'media-library'/asset['file']).read_bytes()==raw
        assert '思考中' in asset['tags'] and len(library()['items'])==2
        prompt=gen.render_prompt(cfg,{'title':'思考中','scene':'单手托腮'})
        assert '{title}' not in prompt and '{scene}' not in prompt and '抱抱' in prompt and '思考中' in prompt
        assert gen.generate_and_store(pipe,'思考中','chat:one')['asset']['id']==asset['id']
        assert gen.generate_and_store(pipe,'思考中','chat:two')['asset']['id']==asset['id']
        assert draw.call_count==1
        index=AssetIndex(':memory:')
        assert any(x['id']==asset['id'] for x in index.search(library(),'发思考中表情')['exact'])
        pipe.approved=False
        assert gen.generate_and_store(pipe,'发呆中','chat:reject')['state']=='generation_rejected'
        assert len(library()['items'])==2
        assert gen.generate_and_store(pipe,'发呆中','chat:reject')['state']=='generation_already_attempted'
        cfg['dailyLimit']=2;savecfg();pipe.approved=True
        assert gen.generate_and_store(pipe,'伸懒腰','chat:limit')['state']=='generation_daily_limit'
        cfg['dailyLimit']=20;cfg['minimumIntervalSeconds']=3600;savecfg()
        assert gen.generate_and_store(pipe,'打哈欠','chat:cooldown')['state']=='generation_cooldown'
        cfg['minimumIntervalSeconds']=0;savecfg()
        before=len(library()['items'])
        def disable(*args):cfg['enabled']=False;savecfg();return raw,'test-image-model'
        with patch.object(gen,'draw_image',side_effect=disable):
            assert gen.generate_and_store(pipe,'犯困中','chat:changed')['state']=='generation_paused'
        assert len(library()['items'])==before
        assert gen.generate_and_store(pipe,'其它','chat:disabled')['state']=='generation_disabled'
        cfg['enabled']=True;savecfg()
        with patch.object(gen,'draw_image',return_value=(b'not-an-image','test')):
            assert gen.generate_and_store(pipe,'摸鱼中','chat:bad-image')['state']=='generation_failed'
        assert len(library()['items'])==before
        with patch.object(gen,'plan_theme',return_value={'reuse':original['items'][0]}):
            assert gen.generate_and_store(pipe,'抱抱','chat:reuse')['asset']['id']=='hug'
        calls=draw.call_count
        with patch.object(gen,'plan_theme',side_effect=ValueError('bad plan')):
            assert gen.generate_and_store(pipe,'思考','chat:bad-plan')['state']=='generation_failed'
        assert draw.call_count==calls
    import sqlite3
    media.ROOT=root;sent=[];database=sqlite3.connect(':memory:')
    def wx(*args):sent.append(args);return {'state':'accepted','phase':'completed','result':{'nativeReceipt':{'status':'server_accepted','serviceCode':0}}}
    policy={'sticker_policy':{'direct_send_on_request':True,'avoid_repeated_stickers':True}}
    with patch.object(media,'load_policy',return_value=policy),patch.object(media,'select_asset',return_value=None),patch.object(media,'generate_and_store',return_value={'state':'ready','asset':asset}) as generated,patch.object(media.subprocess,'run'):
        assert media.maybe_send_asset(database,wx,pipe,'chat','ordinary','今天真开心','开心就好') is None
        generated.assert_not_called()
        assert media.maybe_send_asset(database,wx,pipe,'chat','requested','画个思考表情','')['state']=='accepted'
        media.maybe_send_asset(database,wx,pipe,'chat','requested','画个思考表情','')
        assert generated.call_count==1 and len(sent)==1 and '--image' in sent[0]
    import random
    proactive_policy={'sticker_policy':{'direct_send_on_request':True,'avoid_repeated_stickers':True,'proactive_probability':1}}
    with patch.object(media,'load_policy',return_value=proactive_policy),patch.object(media,'select_asset',return_value=None),patch.object(media,'generation_config',return_value={'proactiveGenerationEnabled':True}),patch.object(media,'proactive_sticker_request',return_value='发一个激动的鲸鲸表情'),patch.object(media,'generate_and_store',return_value={'state':'ready','asset':asset}) as generated,patch.object(media.subprocess,'run'):
        assert media.maybe_send_asset(database,wx,pipe,'chat','proactive','今天终于成功啦','太棒啦')['state']=='accepted'
        assert generated.call_args.kwargs=={'explicit':False}
        generated.reset_mock()
        assert media.maybe_send_asset(database,wx,pipe,'chat','art','画一只大螃蟹','') is None
        assert media.maybe_send_asset(database,wx,pipe,'chat','opt-out','只用文字回复','好') is None
        generated.assert_not_called()
print('PASS: template slots, image validation, review gate, catalog/keyword publication, request/title reuse, failed-job no retry, daily cap/cooldown, mid-generation disable, bad-image rejection and no real API calls/sends')
