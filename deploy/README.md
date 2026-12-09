# 服务安装资料

`systemd/`保存三个实际服务定义及自动回复服务的drop-in快照。运行中的定义仍在`~/.config/systemd/user/`，本次没有更改安装位置或重启服务。

微信仍使用根目录`compose.yaml`、`.env`和`server.toml`。本地修复镜像的Dockerfile和二进制在`call-diagnostic/runtime-image/`。
