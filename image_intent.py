"""Explicit image intent: character stickers versus conversation artwork."""
import re
import json


def bare_creation(text):
    return bool(re.fullmatch(r'(?:(?:直接|现在|马上|就|那就|再|请|帮我|给我)\s*)*(?:画|生成|绘制|创作)(?:一张|一个|张|个|一下|出来)?(?:图|图片|画)?[吧呀吗呢。！!？?～~\s]*', clean_command(text)))


def needs_creation_reference(text):
    return bool(re.search(r'这个基础|在.{0,12}基础|参考图|草图|(?:这|那|刚才|上面|前面|上一).{0,8}(?:图|画|照片)|照着|根据.{0,15}(?:图|画)', text))


def resolve_creation_text(text, prior, sender):
    if not bare_creation(text):
        return text
    for row in reversed(prior or []):
        if row.get('role') != 'user':
            continue
        try:
            item = json.loads(row['content'])
        except (ValueError, KeyError, TypeError):
            continue
        if item.get('senderId') != sender:
            continue
        previous = str(item.get('message', item.get('text', '')))[:1000]
        if classify_image_request(previous) == 'creation' and not bare_creation(previous):
            return previous + '\n补充要求：' + text
        break
    return text

def declines_image_request(text):
    return bool(re.search(r'(不要|别|不用|不想).{0,6}(图|表情|照片|自拍|插画|画像)|(?:不要|别|不用|不想)(?:再|帮我|给我|继续)?(?:画|绘制|生成|创作|制作)|只(?:用|发|要)?文字|纯文字回复',text))

# 称呼常被简写成单个“鲸”。只在它后面紧跟分隔符或绘图、发图类动词时剥离，
# 避免把“鲸鱼图片”这类以鲸字开头的普通说法误删首字。
_NAME_PREFIX=(r'@?(?:(?:鲸鲸)[\s，,：:!！]*'
    r'|鲸(?=[\s，,：:!！]|画|绘|生|帮|给|来|发|做|整|请|能|可|要|想)[\s，,：:!！]*)')


def clean_command(text):
    cleaned=text.strip()
    for _ in range(5):
        stripped=re.sub('^'+_NAME_PREFIX,'',cleaned)
        if stripped==cleaned:break
        cleaned=stripped
    return cleaned


def last_asked_subject(prior):
    """最近一条鲸鲸的回复是否在追问画什么主题。"""
    for row in reversed(list(prior or [])):
        if row.get('role')!='assistant':continue
        body=row.get('content')
        if not isinstance(body,str):return False
        return '想画什么内容' in body or ('主题' in body and '画' in body)
    return False


def pending_creation_subject(text,prior):
    """追问主题之后，用户只回一个主题词时也要真的进入绘图，不能只回一句空话。"""
    command=clean_command(text)
    command=re.sub(r'^(?:那就|就|还是|改成|换成|换)\s*','',command) or command
    if not command or len(command)>40:return None
    if classify_image_request(command) is not None:return None
    if re.search(r'[?？]|什么|怎么|为什么|如何|哪|吗|呢$|算了|不要|不用|别画|不画|先不|没画|画的',command):return None
    # “再试”“重来”这类是催prompt，不含主题，不能当成画的对象。
    if re.search(r'再试|再来|重试|重来|重新|继续|试试|好好画|认真画|换一张|换一个',command):return None
    if not re.search(r'[\u3400-\u9fffA-Za-z]',command):return None
    if not last_asked_subject(prior):return None
    return '画'+command

def classify_image_request(text):
    if not isinstance(text,str) or declines_image_request(text):return None
    command=clean_command(text)
    if re.match(r'^(?:生成图片|生成图像|生成照片|绘制图片|图像生成|画图|生图)(?:的)?(?:模型|接口|功能|软件|工具|技术|服务)',command):return None
    if re.search(r'(?:生成|绘制|创作|画图|生图).{0,12}(?:怎么收费|多少钱|什么价格|如何收费|怎么用|怎么接入|如何接入|原理是什么|有什么区别|怎么样)',command):return None
    if re.search(r'(?:如何|怎么|怎样).{0,12}(?:生成|绘制|画|创作)|(?:生成|绘制|创作).{0,16}(?:模型|接口|功能|软件|方法|教程).{0,6}(?:吗|哪些|是什么|怎么|如何|介绍|设置|配置|测试)',command):
        return None
    # Narrative quotations and capability questions are not generation commands.
    if re.match(r'^(?:比如|例如|他说|她说|他让|她让|我在|我刚|我昨天|你会|你能画吗|你可以画吗|[“"「『])',command):return None
    if bare_creation(command):return 'creation'
    if re.match(r'^(?:(?:你|可以|可不可以|能不能|能|请|帮我|我想|想让你)\s*)*(?:在|以|根据|参考|照着|按照).{0,30}(?:画|绘制|补全|完善|生成|重画|修改).{0,50}(?:图|画|素描|头像|一张|完整)',command):
        return 'creation'
    if re.search(r'表情(?:包|图)?|贴纸',command) and re.search(r'发|来|给|要|求|画|生成|制作|创作',command):
        return 'sticker'
    if command in ('表情包','表情图','贴纸'):return 'sticker'
    courtesy=r'(?:(?:直接|现在|马上|那就|请|麻烦|能不能|可以|能|帮我|给我|为我|帮忙|帮我们|给我们|帮爸爸|给爸爸|帮妈妈|给妈妈|希望你|想让你|我想让你|我想请你|我想要|我要|想要|你|再|先|试着)[\s，,]*)*'
    drawing=re.match(r'^'+courtesy+r'(生成|绘制|创作|制作|画)(.+)',command)
    if drawing:
        subject=drawing.group(2).strip(' ，,。！？!?')
        if subject and not re.match(r'^(?:面|质|风|笔|法|作|廊|师|家|画|像)',subject) and subject not in ('图','图片吗','图吗','吗'):
            return 'creation'
    # A simple request for Jingjing's existing portrait keeps its established path.
    if re.search(r'(你|自己|鲸鲸).{0,5}(照片|画像|插画)|自拍',command) and not re.search(r'合照|一起|海边|背景|换装|生成|绘制|创作',command):
        return 'sticker'
    if re.match(r'^'+courtesy+r'(?:我想要|想要|我要|发|来|给|要).{0,40}(?:照片|图像|图片|插画)',command):
        return 'creation'
    if re.search(r'(?:这|那|上|前).{0,6}(?:图|照片).{0,10}(?:什么|意思|内容|写|识别|看)|看看.{0,6}(?:图|照片)',command):
        return None
    if re.search(r'(发|来|给|要|求|看).{0,10}(图|立绘|插画|画像)|立绘|全身图',command):
        return 'sticker'
    return None
