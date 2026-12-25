# 松果汪导盲（PineaGuide）· CAM 工作区

基于 **松果CAM（MaixCAM2）** 与 **OpenBMB MiniCPM-o 5 / CPM Harness** 的胸挂式实时导盲助手，为 MiniCPM 火种计划 S2 · 智能硬件赛道作品。

> 小小提示：本仓库根目录是整个 `CAM` 工作区的完整快照，应用本体的介绍、模型/硬件说明、部署步骤与试用方法请直接看 **[pinea_guide/README.md](pinea_guide/README.md)**。

## 仓库内容

| 路径 | 说明 |
|---|---|
| [`pinea_guide/`](pinea_guide/) | 应用源码、7 套「松果汪」表情素材、一键部署与 UI 预览工具 |
| [`pineacam-docs/`](pineacam-docs/) | 松果CAM 开发文档快照（来自 [TheNight-Watch/pineacam-docs](https://github.com/TheNight-Watch/pineacam-docs)，提交 `5b67be6`） |
| [`tools/get-log.ps1`](tools/get-log.ps1) | 一键拉取板端报错日志的 PowerShell 脚本 |
| [`logs/`](logs/) | 2026-12-18 板端故障排查日志（面壁更新 `ModuleNotFoundError`、O5 Harness 自动重启） |

## 作品速览

- **硬件**：松果CAM（MaixCAM2）——8MP 摄像头、2.4 英寸 640×480 触摸屏、双麦、扬声器、Wi-Fi、蓝牙。
- **模型**：MiniCPM-o 5 实时全模态模型（`minicpm-o5-realtime`），由板上 CPM Harness 以 `--headless` 模式连接 MAP 平台。
- **模型 → 行动闭环**：4 个自定义 HTTP 工具驱动卡通导盲 UI、红绿灯挂件、出行日志以及 SOS 紧急联系卡/家属通知。
- **蓝牙与音量盲操**：设置页支持大字音量调节、蓝牙耳机一键配对连接与底层 `libbtpcm` A2DP 零卡顿音频路由。
- **板端双视角原生录屏**：内置「启动自动录屏」与手动录屏开关，零反光同步录制 640×480 原生屏幕、512×384 独立摄像头大画面以及双轨平衡混音（你的声音 + AI 语音），退出自动保存并支持网页或 [pull_recordings.ps1](pinea_guide/tools/pull_recordings.ps1) 一键导出。
- **零额外外设成本**：摄像头 + 屏幕 + 麦克风 + 扬声器均由板载设备完成。

## 快速开始

1. 确保松果CAM 已联网、在 MAP 平台完成设备绑定，且面壁套件已 OTA 到含 O5 Harness 的版本（`1.1.12+`）。
2. 在 Windows 电脑上执行一键部署：

   ```powershell
   powershell -ExecutionPolicy Bypass -File pinea_guide\tools\deploy.ps1
   ```

3. 在板子首页点击 **「松果汪导盲」** 图标启动；按侧面 `Func` 键或点击屏幕右上角「退出」返回首页。
4. 浏览器打开 `http://<板子IP>:8765/` 查看实时工具调用日志并配置紧急联系人与 Webhook。

更详细的玩法、语音指令示例与架构说明见 [`pinea_guide/README.md`](pinea_guide/README.md)。

## 隐私与密钥

- 仓库**不包含任何 API Key**：模型认证复用板端已绑定的设备凭证；Webhook 留空，可通过板端网页或环境变量 `PINEA_SOS_WEBHOOK` 配置。
- `user_settings.json`、`trip_logs.jsonl`、`o5_guide_config.json`、`o5_guide.log` 属于运行期数据，已加入 `.gitignore`，不要提交。
- `logs/` 中的历史诊断日志含板端 `device_id` 等设备信息；如果仓库转为公开或对外提交，请先确认是否需要脱敏。
