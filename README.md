<div align="center">

<img src="docs/images/banner.png" alt="松果汪导盲 PineaGuide Banner" width="100%" />

<br />
<br />

# 🐾 松果汪导盲 · PineaGuide

**挂在胸前的实时全模态 AI 小导盲犬 —— 看见 · 理解 · 行动 · 守护**

[![Model](https://img.shields.io/badge/Model-MiniCPM--o%205%20Realtime-2ea44f?style=for-the-badge)](https://openbmb.cn/)
[![Hardware](https://img.shields.io/badge/Hardware-松果CAM%20(MaixCAM2)-f59e0b?style=for-the-badge)](https://wiki.sipeed.com/hardware/zh/maixcam/maixcam2.html)
[![Protocol](https://img.shields.io/badge/CPM%20Harness-Custom%20HTTP%20Tools-3b82f6?style=for-the-badge)](pinea_guide/o5_bridge.py)
[![Cost](https://img.shields.io/badge/Extra%20Hardware-Zero%20%E9%9B%B6%E5%A4%96%E8%AE%BE-10b981?style=for-the-badge)](#-核心亮点)
[![Audio](https://img.shields.io/badge/Audio-Bluetooth%20A2DP%20%2B%20AEC-8b5cf6?style=for-the-badge)](#-工程级硬核调优)

<p>
  <a href="#-实机外场效果展示">🎬 外场实测</a> •
  <a href="#-核心亮点">✨ 核心亮点</a> •
  <a href="#%EF%B8%8F-系统架构与行动闭环">🏗️ 系统架构</a> •
  <a href="#-快速部署与使用">🚀 快速上手</a> •
  <a href="#-板端双视角原生录屏">🎥 原生录屏</a> •
  <a href="#-工程级硬核调优">🔧 工程调优</a>
</p>

</div>

---

> [!IMPORTANT]
> **MiniCPM 火种计划 S2 · 智能硬件赛道参赛作品**  
> 基于 **松果CAM（MaixCAM2）** 与 **OpenBMB MiniCPM-o 5（`minicpm-o5-realtime`）** 打造，**零额外外设成本**，开机一键化身随行全模态导盲助手。

---

## 🎬 实机外场效果展示

以下均为 **松果CAM 真机实拍** 与 **板端双视角原生录屏**（左侧 8MP 佩戴者第一视角 + 右侧 640×480 零反光原生卡通屏，毫秒级同步）：

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/images/demo_hardware.jpg" alt="真机硬件亮相" width="100%" />
      <br />
      <b>① 一颗松果CAM · 零额外外设一体成型</b>
      <br />
      <sub>8MP 广角摄像头 + 2.4" 触摸屏 + 双麦 + 扬声器/蓝牙，胸挂即用</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/images/demo_stairs.jpg" alt="门槛黄黑警示条与下台阶预警" width="100%" />
      <br />
      <b>② 出门门槛预警 · 识别黄黑警示条与台阶</b>
      <br />
      <sub>模型主动提醒脚下门槛落差，屏幕零反光同步切换黄色安全帽预警</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/images/demo_trash.jpg" alt="精准投递垃圾全模态细节" width="100%" />
      <br />
      <b>③ 全模态细节高光 · 逐步确认垃圾精准入桶</b>
      <br />
      <sub>定位垃圾桶 → 看见手提袋提醒「还没放好」 → 投入瞬间确认「已在桶里」</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/images/demo_crosswalk.jpg" alt="夜间十字路口过马路红绿灯" width="100%" />
      <br />
      <b>④ 夜间十字路口实战 · 红绿灯挂件实时联动</b>
      <br />
      <sub>弱光车流精准判别绿灯/红灯，同步驱动右侧红绿灯挂件与红牌 STOP 喊停</sub>
    </td>
  </tr>
</table>

<div align="center">
  <img src="docs/images/demo_arch_sos.jpg" alt="SOS 紧急联系卡、蓝牙盲操与 7 套松果汪表情" width="100%" />
  <br />
  <b>⑤ 完整安全闭环：大字 SOS 紧急联系卡 × 蓝牙耳机盲操 × 4 大自定义 HTTP Tools × 7 套松果汪表情</b>
</div>

---

## ✨ 核心亮点

| 维度 | 亮点说明 |
| :--- | :--- |
| 👀 **全流程实时视觉感知** | 实测覆盖**室内推门识别灭火器 → 进出电梯预警消防箱 → 门槛黄黑警示条与下台阶 → 精准扔垃圾入桶确认 → 跑道黄线弯道 → 草地与迎面行人绕行 → 夜间占道电动车与破损路面 → 十字路口斑马线、隔离桩与红绿灯**完整出行链路。 |
| 🗣️ **全双工自然语音交互** | 接入 `minicpm-o5-realtime` 实时全模态模型，支持随时自然中文开口提问与打断，先说结论再说方向，同时在发现风险变化时**主动开口预警**。 |
| ⚡ **模型 → 硬件行动闭环** | 通过 CPM Harness 的 **4 个自定义 HTTP Tools**，让模型不只是「说」，而是直接驱动胸前 2.4 寸屏幕实时切换 7 套暖心卡通表情、大号绕行箭头、红绿灯挂件与 SOS 求助界面。 |
| 🆘 **SOS 大字联系卡 + 家属推送** | 语音说「需要帮助」「联系家人」或轻触底部 SOS 按钮，立刻全屏展示高对比度大字联系卡方便路人施援，并支持 **飞书 / 钉钉 / 企业微信 Webhook** 秒级推送家属提醒。 |
| 🎧 **大字盲操音量 + 蓝牙耳机** | 设置页专为视障与单手盲操设计超大按钮，支持音量调节、经典蓝牙耳机一键扫描配对，以及自研 `libbtpcm` 底层 A2DP 零卡顿音频路由（实测 `xruns=0, slips=0`）。 |
| 🎥 **板端双视角原生录屏** | 解决手机拍屏反光模糊痛点！开启「启动自动录屏」后自动同步录制**零反光 640×480 屏幕 + 512×384 独立摄像头大画面 + 你和 AI 的双轨混音**，退出自动保存 MP4。 |

---

## 🏗️ 系统架构与行动闭环

```mermaid
flowchart LR
    subgraph HW["松果CAM (MaixCAM2 · 零额外外设)"]
        CAM["8MP 摄像头\n512×384 @ 8fps"]
        MIC["双麦采集 + 硬件参考 AEC\n16kHz / axfixed"]
        DISP["2.4 寸 640×480 触摸屏\n独立低优先级 Pillow 渲染"]
        SPK["扬声器 / 蓝牙耳机 A2DP\nlibbtpcm 零卡顿路由"]
        REC["板端双视角原生录屏\n屏幕 + 摄像头 + 双轨声音"]
    end

    subgraph CORE["CPM Harness + 本地工具中枢"]
        O5["o5-harness-rs (--headless)\nMAP 实时全模态 v5 协议"]
        SRV["本地 HTTP Tool Server\n127.0.0.1:8765"]
        STORE["StateStore 全局状态\n& trip_logs.jsonl"]
    end

    CLOUD(("OpenBMB\nMiniCPM-o 5\nRealtime"))
    FAMILY["家属手机\n飞书 / 钉钉 / 企微"]

    CAM --> O5
    MIC --> O5
    O5 <-->|"音视频流 + Function Call"| CLOUD
    O5 -->|"实时语音播报"| SPK
    O5 -->|"update_guide_state / set_traffic_light\ntrigger_sos / switch_nav_mode"| SRV
    SRV --> STORE
    SRV -->|"SOS Webhook"| FAMILY
    STORE --> DISP
    CAM -.-> REC
    DISP -.-> REC
    MIC -.-> REC
    SPK -.-> REC
```

### 4 个自定义 HTTP 工具一览

| 工具名 | 端点 | 触发场景与硬件动作 |
| :--- | :--- | :--- |
| `update_guide_state` | `POST /tool/guide_state` | 发现障碍、台阶、电动车、破损路面或恢复畅通时，实时更新安全等级、7 套松果汪表情、大号绕行箭头与字幕气泡 |
| `set_traffic_light` | `POST /tool/traffic_light` | 识别路口信号灯或用户询问能否过马路时，实时点亮右侧卡通红绿灯挂件（红灯停 / 黄灯等 / 绿灯行） |
| `trigger_sos` | `POST /tool/sos` | 用户求助或迷路时，立刻全屏切至大字高对比紧急联系卡并调用 Webhook 通知家属 |
| `switch_nav_mode` | `POST /tool/mode` | 语音或触摸一键切换「巡航导盲 / 过马路模式 / 室内走廊」三种场景模式 |

---

## 🚀 快速部署与使用

### 1. 环境准备
- 硬件：**松果CAM（MaixCAM2）**，已联网并在 MAP 平台完成扫码绑定，面壁套件 OTA 至含 O5 Harness 的版本（`1.1.12+`）。
- 电脑：Windows（PowerShell）或 Linux/macOS，可 SSH 访问板子（默认 `root@192.168.0.123`）。

### 2. 一键部署到板端

```powershell
# 克隆仓库
git clone https://github.com/liuyingduo/PineaGuide.git
cd PineaGuide

# 一键部署应用、编译 libbtpcm.so、安装驱动守护服务并刷新板子桌面图标
powershell -ExecutionPolicy Bypass -File pinea_guide\tools\deploy.ps1 -Board root@<你的板子IP>
```

### 3. 启动与交互
1. 在松果CAM 桌面点击 **「🐾 松果汪导盲」** 图标启动，数秒即进入「实时导盲在线」。
2. 直接自然开口提问，例如：
   - *「前面是什么？可以直行吗？」*
   - *「电梯门关好了吗？」* / *「我想扔垃圾，垃圾桶在哪里？」*
   - *「前面是绿灯还是红灯，能过马路吗？」*
   - *「我需要帮助，打开紧急联系卡」*
3. 点击右上角 **「设置」** 可切换 **声音 / 蓝牙耳机 / 录屏** 三个大字盲操页；按右上角 **「退出」** 或机身侧面 `Func` 键安全退出并返回桌面。
4. 同局域网浏览器访问 `http://<板子IP>:8765/` 可打开 **Web 监控与配置面板**（查看实时出行日志、配置紧急联系人与家属 Webhook、管理与下载板端录屏）。

---

## 🎥 板端双视角原生录屏

在设置页切换至 **「录屏」** 标签，打开 **「启动松果汪时自动录屏」**：
- **自动开录、退出即存**：每次进入松果汪连线就绪后自动开始录屏（主屏显示红色 `● REC` 徽章），退出时自动保存至板端 `/root/pinea_recordings/rec_日期_时间/`。
- **单次输出 3 份同步素材**（四轨共享内核 `CLOCK_MONOTONIC` 纳秒时钟）：
  - `screen_with_audio.mp4`：640×480 像素级零反光屏幕 + 双轨平衡混音
  - `camera_with_audio.mp4`：512×384 独立第一视角摄像头大画面 + 同一份混音
  - `audio_mix.wav`：48 kHz 自动平衡混音音轨（外放与蓝牙耳机均完整录制）
- **一键导出与电脑端 H.264 高速合成**：
  ```powershell
  # 一键拉取板端全部录像至本地 recordings/
  powershell -ExecutionPolicy Bypass -File pinea_guide\tools\pull_recordings.ps1 -Board root@<板子IP>

  # 可选：在电脑端使用多核 libx264 合成未完成的 raw/ 原始录像
  python pinea_guide\tools\mux_local.py recordings
  ```

---

## 🔧 工程级硬核调优

> [!TIP]
> 在双核 Cortex-A53（447 MiB 内存）的嵌入式板端稳定运行「实时视觉 + 全双工语音 + 蓝牙音频 + 动画 UI + 同步录屏」踩平了大量底层坑，详细技术排查与原理均已沉淀在 [`pinea_guide/README.md`](pinea_guide/README.md) 中：

<details>
<summary><b>点击展开查看核心底层优化清单（蓝牙零卡顿 / AEC 抗打断 / 渲染防崩 / 相机驱动自愈）</b></summary>

1. **蓝牙 A2DP 零卡顿音频路由（`tools/bt_pcm_route.c`）**：
   - 通过 `LD_PRELOAD` 编译 `/usr/local/lib/libbtpcm.so` 拦截 `snd_pcm_open`，将硬编码的 `plughw:0,1` 无缝改道至 BlueALSA A2DP（`pinea_bt`）；
   - 修正 `snd_pcm_delay` 对蓝牙无线延迟的误报，将 `alsa_fill` 从 `1430ms` 压回 `40~50ms`、`slips` 从 `69次/秒` 降至 `0`、`xruns=0`；
   - 在 `o5-hwref-capture` 接收端 `read(0)` 实现精确二进制协议帧状态机，防止 `reason=listen` 提前清空队列导致吞尾音；
   - 同步通过无锁环形缓冲 + `nice 19` 后台写盘线程旁路采集 16 kHz 人声与 48 kHz AI 播报流，绝不阻塞实时音频线程。
2. **外放 AEC 防自我打断调优（`o5_bridge.py`）**：
   - 外放时自动将 codec 模拟增益从满档 `54` 下调至 `36` 消除削顶，关闭 `nearAgc` 并开启播报期 `micGateWhilePlaying`，实测 `axfixed` AEC 消除量达 **15~25 dB**。
3. **Pillow 渲染子进程隔离（`ui_worker.py` + `ui_renderer.py`）**：
   - 将 Pillow 隔离到绑核 CPU1、最低优先级（`nice 19`）的单线程子进程，结合静态图层缓存与 FreeType 文字位图缓存，单帧渲染压至 ~5ms，绝不与 CPU0 上的 O5 实时音频争抢资源。
4. **AX630C 摄像头驱动与桌面恢复加固（`fix_ax_drivers.sh` / `fix_camera_runtime.sh` / `main.py`）**：
   - 解决开机 `ax_vpp`/`ax_proton` 偶发加载失败及运行库版本错链问题；脱离 `launcher_daemon` cgroup 并在退出时双路兜底恢复系统桌面。

</details>

---

## 📁 仓库目录结构

```text
PineaGuide/
├── README.md                        # 项目主说明文档（当前文件）
├── docs/images/                     # README Hero 封面与外场实测展示图
├── pinea_guide/                     # 松果汪导盲板端完整应用源码
│   ├── main.py                      # 主入口（生命周期、触摸交互、录屏调度）
│   ├── o5_bridge.py                 # O5 Harness 无屏管理、配置生成与日志同步桥
│   ├── tool_server.py               # 本地 HTTP Custom Tools 服务 & Web 控制台 (:8765)
│   ├── guide_camera_feeder.py       # 摄像头喂流 + 画中画共享内存 + 独立大画面录制
│   ├── ui_renderer.py               # 640×480 矢量卡通界面渲染引擎（声音/蓝牙/录屏/SOS）
│   ├── ui_worker.py / ui_client.py  # 单线程隔离渲染子进程与主进程通信
│   ├── bluetooth_manager.py         # BlueZ 经典蓝牙扫描、配对与 A2DP 状态监控
│   ├── recorder.py                  # 板端双视角录屏会话管理与精确时间轴离线合成器
│   ├── state.py / config.py         # 线程安全全局状态、配置与出行日志管理
│   ├── assets/                      # 7 套「松果汪」卡通表情素材
│   ├── screenshots/                 # 设置页与主界面真实渲染截图
│   └── tools/                       # bt_pcm_route.c / deploy.ps1 / pull_recordings.ps1 / mux_local.py 等
├── pineacam-docs/                   # 松果CAM 开发文档快照
└── tools/get-log.ps1                # 一键拉取板端日志脚本
```

---

## 🔒 隐私与开源合规说明

- 仓库**不包含任何 API Key、设备凭证或真实个人隐私信息**：模型鉴权完全复用松果CAM 在 MAP 平台扫码绑定的板端凭证；家属通知 Webhook 默认留空，可通过网页控制台或环境变量 `PINEA_SOS_WEBHOOK` 自行配置。
- 所有运行期个人配置、出行日志、录屏原片与本地合成视频均已加入 `.gitignore`，不会误提交至仓库。

---

<div align="center">

**🐾 希望用全模态 AI 做视障朋友的眼睛，让科技更有温度 ✨**

如果这个项目对你有启发，欢迎点一颗 ⭐ **Star** 支持！

</div>
