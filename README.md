# JJ-fate

一个跑在自己服务器上的微信个人助理。它会读消息、看图片、听语音、查资料，
然后像熟人一样回你话 —— 不是客服机器人，而是一个有固定性格的对话对象。

代码通过微信协议客户端直接收发消息，不依赖网页版接口，也不需要一直开着手机。

## 它能做什么

- **文字对话**：理解上下文，按人设回复，句数可调
- **看图片**：真的下载并识别画面后才描述，认不出来会直说，不编造
- **看表情包**：把表情包当成对方的情绪表达来接话，而不是当成一张待描述的图片
- **听语音**：本地转写后按内容回应，听不清会请你确认
- **语音回复**：用 Edge TTS 或自建 TTS 把回复念出来
- **引用消息**：理解被引用的那条消息，结合上下文回答
- **群聊**：只在被 @、被点名或话题明显指向它时说话，带冷却避免刷屏
- **联网查资料**：需要事实性信息时先查再答，避免凭空编造
- **发图与画画**：从素材库挑表情，或在明确要求时生成新图
- **配置面板**：浏览器里改人设、关系、白名单、模型和语音，保存即生效

## 架构

```
wechat_autoreply.py        主循环：收消息、分发、发送
├── latency_runtime.py     事件队列、并发 worker、延迟埋点
├── model_pipeline.py      模型调用与多路由降级
├── inbound_images.py      入站图片下载、校验、缓存
├── inbound_stickers.py    入站表情包识别
├── inbound_quotes.py      引用消息解析
├── inbound_tools.py       语音转写、历史检索
├── image_context.py       图片上下文回溯
├── image_intent.py        图片意图判断
├── creative_generation.py 对话图像创作
├── image_backend.py       图像后端适配
├── sticker_generation.py  表情图生成与入库
├── sticker_cache.py       表情缓存
├── media_reply.py         素材库检索与发送
├── voice_reply.py         语音合成
├── expression_policy.py   回复风格与装饰
├── reply_format.py        回复格式化
├── conversation_flow.py   群聊决策与身份校验
├── relationship_learning.py 称呼学习
├── outgoing_mentions.py   群聊 @ 解析
├── research_runtime.py    检索调度
├── research_worker.py     检索执行
├── asset_search.py        素材全文检索
├── config_store.py        配置原子写入
├── media_prune.py         媒体缓存清理
├── paths.py               配置路径的唯一来源
└── config-panel/          Web 配置面板
```

## 目录

```
config/               人设、对话策略、人物关系（面板编辑的就是这三个）
media-library/        素材库与参考图
config-panel/         配置面板（HTML/JS/CSS + Python 后端）
deploy/systemd/       三个用户级服务单元
tests/                离线回归与面板测试
tools/                运维与探测脚本
```

## 快速开始

### 1. 准备微信协议客户端

本项目通过 [agent-wechat](https://github.com/thisnick/agent-wechat) 的原生客户端收发消息。
先把它跑起来，确认 `wx status` 返回 `ready` 并能拿到 API token，然后把两样东西放到项目目录：

- `wx-native`：协议客户端二进制
- `.native-api-token`：客户端导出的 token，权限设 600

路径和连接参数都能用环境变量覆盖：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `WECHAT_BINARY` | `wx-native` | 客户端二进制，可写绝对路径 |
| `WECHAT_TOKEN_FILE` | `.native-api-token` | token 文件 |
| `WECHAT_SERVER` | `http://127.0.0.1:6174` | 客户端接口地址 |
| `WECHAT_ACCOUNT` | `validation` | 账号别名 |
| `WECHAT_CONTAINER` | `agent-wechat-validation-wechat-1` | 发媒体时用 `docker exec` 进入的容器 |

缺二进制或 token 时，机器人启动会直接说明缺什么，而不是抛堆栈。

### 2. 安装依赖

**需要 Python 3.12 或更高。** 依赖里 `numpy 2.5` 要求 3.12+、`filelock 4.2` 要求 3.11+，
用 3.10（Ubuntu 22.04 自带）会在解析阶段直接失败：

```bash
python3 -V                 # 先确认版本，低于 3.12 请另装
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt           # 核心：Pillow（图片处理，必须）
pip install -r requirements-inbound.txt   # 可选：语音转写
pip install -r requirements-voice.txt     # 可选：语音合成
```

只跑核心功能时，`requirements.txt` 一个就够。不启用语音就把
`config/policy.json` 里的 `voice_policy.enabled` 设为 `false`，
并跳过后两个文件。

### 3. 启动配置面板

```bash
python3 config-panel/server.py
```

默认只监听 `127.0.0.1:6180`。

**初始密码怎么拿。** 首次启动会生成随机密码，同时输出到两个地方：

```
管理密码已初始化：xxxxxxxxxxxx
密码同时写入 /path/to/JJ-fate/.panel-initial-password（首次登录后自动删除）。
Jingjing panel listening on 127.0.0.1:6180
```

| 场景 | 获取方式 |
|---|---|
| 前台直接运行 | 终端里直接就是那行「管理密码已初始化」 |
| 用 systemd 起服务 | `journalctl --user -u jingjing-config-panel \| grep 管理密码` |
| 事后才想起来 | `cat .panel-initial-password`（权限 600，首次登录成功即删除） |
| 想自己指定 | 启动前设 `PANEL_PASSWORD=你的密码`，跳过随机生成 |

登录后在「总览」页最下方可修改密码（需要输入当前密码，新密码至少 8 位）。
忘记密码时删掉 `.panel-auth.json` 重启，会重新生成一个并再次落到
`.panel-initial-password`。

要从局域网访问，把 `PANEL_HOST` 设成本机地址（不是 `0.0.0.0`），
该地址会自动加入允许的 Host 列表：

```bash
PANEL_HOST=192.168.1.10 python3 config-panel/server.py
```

| 变量 | 默认值 | 说明 |
|---|---|---|
| `PANEL_HOST` | `127.0.0.1` | 监听地址，设为本机局域网 IP 即可外网段访问 |
| `PANEL_PORT` | `6180` | 端口 |
| `PANEL_ALLOW_NETS` | `127/8,10/8,172.16/12,192.168/16` | 允许访问的客户端网段（CIDR） |
| `PANEL_PASSWORD` | 随机 | 首次初始化用的管理密码 |
| `PANEL_ALLOWED_HOSTS` | 空 | 额外允许的 `host:port` |

### 4. 在面板里填配置

仓库自带可直接运行的默认值，但下面这些必须换成你自己的：

| 面板页 | 需要填什么 |
|---|---|
| 模型接入 | 接口地址、对话模型、识图模型，以及对应的 API Key |
| 聊天范围 | 允许它回复的私聊与群聊（不填就谁都不回） |
| 人物关系 | 想让它认得的联系人 ID 与称呼 |
| 人设 | 说话风格。自带一份示例，按需要改 |
| 语音设置 | 用哪种 TTS。只发文字可跳过 |

密钥不会写进配置文件，而是存成仓库外的私有文件（权限 600），
配置文件里只记录文件名。

### 5. 启动机器人

```bash
mkdir -p ~/.config/systemd/user
cp deploy/systemd/*.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now jingjing-autoreply.service
```

## 配置从哪来

所有可改的东西都在 `config/` 和仓库根目录的 JSON 里，**全部由面板读写**：

```
config/persona.md           人设正文
config/policy.json          回复句数、群聊参与、表情与语音策略
config/relationships.json   人物关系与称呼
autoreply-config.json       私聊/群聊白名单与随机参与
model-routing.json          模型接口与路由
image-generation.json       图片生成与创作
voice-config.json           语音合成
media-library/catalog.json  素材库索引
```

`paths.py` 是这些路径的唯一来源，改目录只需改这一处。

## 测试

```bash
python3 tests/run_offline.py
```

离线套件不联网、不发真实消息、不需要凭据，覆盖消息分发、引用解析、
表情包识别、图片意图、群聊决策、配置校验等核心逻辑。

依赖只有两个：Python 侧的 `Pillow`，以及面板测试用的 Node 18+（提供 `node` 即可）。
没有 Node 时面板的 2 个 JS 测试会自动跳过并给出提示，Python 用例照常运行。

## 说明

- **不内置任何账号信息**：`config/relationships.json` 的 `people` 默认是空的。
- **不内置素材**：`media-library/` 里的两张 1024×1024 图是占位图，
  启用表情生成前请换成真实的角色参考图。
- **媒体缓存会自己清**：`media_prune.py` 默认删 7 天前的下载缓存，
  只删图片/语音/视频的本地副本，不动聊天记录。可配 cron 每日执行：

  ```
  20 4 * * * cd /path/to/JJ-fate && python3 media_prune.py --days 7
  ```

- **联网检索需要一个外部检索 CLI**：`research_worker.py` 调用 `RESEARCH_CLI`
  （默认 `agent-reach`，在 `~/.local/bin` 下查找，也可给绝对路径）。
  没有它时检索能力返回 `NO_RESEARCH_CLI`，其余功能不受影响。
- **聊天记录留在本地**：SQLite 数据库都在 `.gitignore` 里，不会被误提交。

## 许可

MIT
