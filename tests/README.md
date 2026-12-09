# 测试

```
offline/    不联网、不发消息，模拟模型与微信调用
panel/      面板后端与前端，在临时目录和本机临时 HTTP 服务中运行
fixtures/   固定测试输入
```

统一入口（任意工作目录均可）：

```bash
python3 tests/run_offline.py
```

每个脚本也可以单独运行。当前 22 个脚本全部通过，依赖只有 `Pillow`；
面板的 2 个 JS 测试需要 `node`，没有时会自动跳过并给出提示。

不要用全目录通配的方式批量执行 `test*`，容易把需要真实外部调用的脚本一起跑起来。

说明：

- `offline/` 里的断言写入内存或临时目录，不会改动生产配置。
- 部分脚本会创建临时 `config/` 目录，这是测试自身的沙箱，与仓库里的配置无关。
- `fixtures/studying.jpg` 必须是 1024×1024：`image_backend.inspect_bytes` 会校验尺寸。
