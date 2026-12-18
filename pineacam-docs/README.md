# 松果CAM（PineaCam）开发文档

**这份文档是写给 AI 读的。** 把下面这句话发给你的 AI 编程助手（Claude Code、Codex、Cursor 等），再告诉它你想做什么：

```text
阅读 https://github.com/TheNight-Watch/pineacam-docs ，帮我在松果CAM 上开发。板子地址 root@<板子IP>。
```

---

松果CAM 是 OpenBMB 推出的 AI 硬件开发套件：**板端智能体 + 实时流式多模态**。

| | |
|---|---|
| 模型 | 通过 MAP 平台 API 调用 OpenBMB 多模态模型，不在板上部署 |
| CPM Harness | 板上运行的智能体（首页 O5 Harness），扫码绑定即可使用；前台 MiniCPM-o 5 实时看听说，后台模型执行工具；用 HTTP / MCP 自定义工具接入你的代码和外设 |
| 硬件 | Sipeed MaixCAM2：AX630C、摄像头、2.4 寸触摸屏、双麦、扬声器、Wi-Fi 6、PMOD 20 IO；Ubuntu 22.04 + MaixPy 4.12.6 |

| 文档 | 内容 |
|---|---|
| [docs/01-上手.md](docs/01-上手.md) | 联网、绑定、连电脑、升级 |
| [docs/02-模型API.md](docs/02-模型API.md) | 鉴权、模型 ID、调用要点 |
| [docs/03-CPM-Harness.md](docs/03-CPM-Harness.md) | 配置、自定义工具、记忆；备用 PicoClaw |
| [docs/04-板端开发.md](docs/04-板端开发.md) | 写自己的应用要知道的板端约定 |

外部资料：[MAP 平台文档](https://platform.modelbest.cn/console/docs/) · [MaixPy 文档](https://wiki.sipeed.com/maixpy/doc/zh/README_MaixCAM2.html) · [MaixCAM2 硬件](https://wiki.sipeed.com/hardware/zh/maixcam/maixcam2.html) · [OpenBMB 模型文档](https://openbmb.cn/docs/)

## 提交作品

演示视频（真机录制）+ 代码仓库（README 写清用了哪些模型和硬件、怎么运行，不含任何 Key）。赛制与提交入口以主办方通知为准。
