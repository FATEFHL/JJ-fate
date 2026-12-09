"""Local Chinese keyword + bigram FTS shortlist; no network or model calls."""
import hashlib
import json
from pathlib import Path
import re
import sqlite3

ROOT=Path(__file__).resolve().parent

def terms(text):
    text=text.lower()
    result=re.findall(r'[a-z0-9]+',text)
    for part in re.findall(r'[\u3400-\u9fff]+',text):
        result.extend(part[i:i+2] for i in range(len(part)-1))
    return sorted(set(result))

def intent(text):
    for phrase in ('鲸鲸','表情包','表情图','图片','相关','一张','发张','来张','给我','给你','发个','图像','素材'):
        text=text.replace(phrase,' ')
    return ' '.join(re.findall(r'[\w\u3400-\u9fff]+',text.lower()))[:120]

class AssetIndex:
    def __init__(self, path=None):
        self.db=sqlite3.connect(path or ROOT/'asset-search.sqlite3')
        self.db.executescript('''CREATE TABLE IF NOT EXISTS index_meta(k TEXT PRIMARY KEY,v TEXT);
        CREATE VIRTUAL TABLE IF NOT EXISTS asset_fts USING fts5(id UNINDEXED, tokens);
        CREATE TABLE IF NOT EXISTS missing_topics(topic TEXT PRIMARY KEY,requested_count INTEGER);''')

    def sync(self,catalog):
        signature=hashlib.sha256(json.dumps(catalog,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        old=self.db.execute('SELECT v FROM index_meta WHERE k=?',('catalog',)).fetchone()
        if old and old[0]==signature:
            return
        with self.db:
            self.db.execute('DELETE FROM asset_fts')
            for item in catalog['items']:
                content=' '.join(item.get('tags',[]))+' '+item['id']
                self.db.execute('INSERT INTO asset_fts VALUES (?,?)',(item['id'],' '.join(terms(content))))
            self.db.execute('INSERT OR REPLACE INTO index_meta VALUES (?,?)',('catalog',signature))

    def search(self,catalog,text,limit=5):
        self.sync(catalog)
        query=intent(text)
        # Self portraits reuse the established character illustration. Do not map
        # requests for other people, joint photos or new scenes to this asset.
        self_view = re.search(r'(你|自己|鲸鲸).{0,5}(照片|插画|画像)|自拍', text)
        if self_view and not re.search(r'合照|一起|和我|跟我|真人|真实|生日|泳装|穿|换|背景|在.{0,6}(海边|学校)', text):
            portrait = [x for x in catalog['items'] if x['id']=='portrait']
            if portrait:
                return {'exact':portrait,'candidates':portrait}

        matches=[]
        for item in catalog['items']:
            aliases=item.get('tags',[])
            strength=max((len(a) for a in aliases if len(a)>=2 and a.lower() in query),default=0)
            if strength:
                matches.append((strength,item))
        matches.sort(key=lambda pair:-pair[0])
        exact=[x for _,x in matches]
        found=list(exact)
        tokens=terms(query)
        if tokens:
            expression=' OR '.join('"'+t.replace('"','""')+'"' for t in tokens[:48])
            rows=self.db.execute('SELECT id FROM asset_fts WHERE asset_fts MATCH ? ORDER BY bm25(asset_fts) LIMIT ?', (expression,limit)).fetchall()
            byid={x['id']:x for x in catalog['items']}
            for (ident,) in rows:
                if ident in byid and ident not in {x['id'] for x in found}:
                    found.append(byid[ident])
        return {'exact':exact,'candidates':found[:limit]}

    def note_missing(self,text):
        topic=intent(text)
        if topic:
            with self.db:
                self.db.execute('INSERT INTO missing_topics VALUES (?,1) ON CONFLICT(topic) DO UPDATE SET requested_count=requested_count+1',(topic,))

_index=None
def get_index():
    global _index
    if _index is None:
        _index=AssetIndex()
    return _index
