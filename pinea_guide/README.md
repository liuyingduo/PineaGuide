# 🐾 松果汪 · 盲人智能导盲小助手 (PineaGuide)

基于 **松果CAM（MaixCAM2）** 与 **OpenBMB MiniCPM-o 5 / CPM Harness** 打造的胸挂式实时盲人出行辅助硬件应用。

挂在视障人士胸前时，摄像头持续识别前方人行道、占道车辆、施工围挡、低矮树枝、台阶落差与红绿灯变化，通过全双工语音即时播报行进指引与危险提醒，并随时回答「前面是什么」「能过马路吗」等提问；胸前 2.4 寸屏幕则化身一只超可爱的卡通小导盲犬 **「松果汪」**，用直观的卡通表情、绕行箭头、红绿灯挂件和一键大字紧急联系卡，向路人与家属传递清晰信号。

## 使用的模型与硬件

| 维度 | 说明 |
|---|---|
| 硬件平台 | 松果CAM（Sipeed MaixCAM2，AX630C + 8MP 摄像头 + 2.4" 640×480 触摸屏 + 双麦 + 扬声器 / 蓝牙耳机） |
| 核心模型 | **MiniCPM-o 5 (`minicpm-o5-realtime`)** —— 通过 MAP 平台实时全模态协议 v5 提供实时视觉理解、全双工语音对话、随时打断与 Function Call |
| 运行框架 | **CPM Harness (`o5-harness-rs --headless`)** + 自定义 HTTP 工具服务 (`127.0.0.1:8765`) + 独立卡通 UI 渲染引擎 |

## 当前运行架构

项目由系统 `launcher.service` 管理应用入口。设备开机进入系统桌面，用户从应用图标启动松果汪导盲，退出后回到桌面。主进程负责状态、触摸、工具服务、UI 和 O5 生命周期，O5 Harness 负责麦克风、回声处理、摄像头喂流和语音播放，蓝牙线程只负责 BlueZ 连接状态与 A2DP 路由。`pinea-guide.service` 保留为调试和自动化场景的手动启动单元，默认不启用，避免开机直接占用桌面。

音频链路只有一个播放拥有者。O5 的硬编码 ALSA 播放设备通过 `libbtpcm.so` 在底层改到 `pinea_bt`，蓝牙断开时清除路由并等待下一次 A2DP 就绪。`listen` 事件不会清理 helper 已接收的 PCM，只有 O5 自己退出或服务重启时才会结束播放进程。

故障恢复由 launcher 或手动 systemd 单元负责主进程生命周期，主进程只在 O5 子进程异常退出时做一次受控重建。摄像头、音频 helper 和 UI 不再各自执行模糊命令匹配或交叉重启。

## 模型如何驱动硬件行动（闭环设计）

模型不仅输出语音，还通过 CPM Harness 的 **Custom HTTP Tools (Function Call)** 实时控制设备屏幕、提示状态与家属通知：

1. `update_guide_state`：识别到占道车辆、台阶、围挡、树枝或路况畅通时，驱动屏幕即时切换卡通表情（开心巡航 / 安全帽注意 / 红牌 STOP 危险）、大号绕行方向箭头与底部字幕气泡，并写入结构化出行日志。
2. `set_traffic_light`：识别红绿灯变化或用户询问「能过马路吗」时，驱动屏幕卡通红绿灯挂件实时亮灯与停/行指引。
3. `trigger_sos`：用户语音求助（「联系家人」「打开紧急联系卡」）时，立刻全屏切换为大字高对比度**紧急联系卡**方便路人协助，并支持通过 Webhook（飞书 / 钉钉 / 企业微信）推送紧急提醒给家属。
4. `switch_nav_mode`：语音或触摸一键切换「巡航导盲 / 过马路模式 / 室内走廊」。

## 设置界面（声音 / 蓝牙耳机 / 录屏）

![声音设置界面](screenshots/settings_sound.png)

主界面右上角「**设置**」进入设置页，顶部三个大标签可切换「**声音**」「**蓝牙耳机**」与「**录屏**」：

- **声音**：大字显示当前音量（0% 时显示「静音」）与卡通音量条，「**－ 小声**」「**＋ 大声**」每次调节 10%（0%～100%），持久化保存至 `user_settings.json`；
- **蓝牙耳机**：手动扫描并一键配对/连接经典蓝牙音频耳机，A2DP 就绪后通过 `libbtpcm.so` 自动路由语音；
- **录屏**：支持开启「**启动松果汪时自动录屏**」（每次进入导盲连线就绪后自动开录、退出自动保存至板端 `/root/pinea_recordings/`），也支持随时手动启停。单次录屏同步保存零反光 640×480 屏幕录像（`screen_with_audio.mp4`）、512×384 独立摄像头大画面（`camera_with_audio.mp4`）以及双轨平衡混音（`audio_mix.wav`），可通过板端网页 `http://<板子IP>:8765/` 直接下载，或用 `tools/pull_recordings.ps1` 与 `tools/mux_local.py` 批量导出与电脑端 H.264 合成；
- 「**完成，返回导盲**」返回主界面。

调试时也可直接调用本地接口：`POST http://<板子IP>:8765/tool/volume?source=web`，JSON 为 `{"volume": 40}`。

> 外放回声明显时建议使用较低音量（默认 30）或改用耳机；O5 官方配置也建议在回声明显时调低 `audio.outputVolume`。

### 蓝牙耳机页

![蓝牙耳机设备列表](screenshots/settings_bluetooth_devices.png)

- 进入「蓝牙耳机」页不自动扫描，需点「**扫描设备**」主动搜索（扫描约 4 秒自动停止）；静止/已配对/音频类候选优先，最多显示 4 个。
- 让耳机进入配对模式后，点列表里的设备名称即可自动配对、信任并连接（后台用 BlueZ `bluetoothctl --agent NoInputNoOutput`，适用于常见的无密码 Just Works 耳机，不阻塞界面）。
- 连接成功的设备整行变绿，状态栏显示「已连接：设备名」；点「**断开连接**」可断开。运行日志在 `bluetooth.log`（已 gitignore）。
- 扫描中/连接中状态胶囊会脉冲，页面其余操作会暂时忽略，完成后自动恢复。

> ⚠️ 蓝牙页面的“已连接”只代表 BlueZ 的经典蓝牙链路已建立。只有 `bluealsa-aplay -L` 出现 `PROFILE=a2dp` 时，O5 才会把声音路由到耳机。A2DP 协商失败时应用会停止蓝牙播放并触发重建，不会静默回退到板载扬声器。

> 🐞 **板载蓝牙会整机重启的已知问题**：松果CAM 的 WiFi+蓝牙组合芯片（AICWF，驱动 `aic_btsdio`）在内核 4.19 下存在 BLE 后台扫描的 use-after-free（`bg_scan_update → __hci_update_background_scan → kfree`，内核 `Kernel panic - not syncing: Fatal exception`）；`bluetoothd` 启动即报 `reset Adv Monitors: Unknown Command (0x01)`。反复 `bluetoothctl scan on`（尤其纯电池 `Discharging` 供电时）会高频触发它，导致几分钟内整机掉电重启。**规避办法**：把 `/etc/bluetooth/main.conf` 里 `ControllerMode` 设为 `bredr`（关闭 BLE，重启 `bluetooth.service`）。经典蓝牙耳机（A2DP/HFP）走 BR/EDR 不需要 BLE，配对/连接不受影响；若以后需要 BLE（如手机 App 直连），改回 `dual` 即可（原始配置已备份为 `main.conf.bak.*`）。

### 摄像头起不来的两个坑（已修复，含排查过程）

症状：`open ax_isp fail: No such file or directory` / `RuntimeError: vi init failed`，或分辨率一超过 320×240 就在 `VI::add_channel` 段错误。

**坑 1：开机加载 `ax_vpp.ko` 偶发失败，ISP 驱动级联挂掉**

```
insmod: ERROR: could not insert module /soc/ko/ax_vpp.ko: Invalid module format
insmod: ERROR: could not insert module /soc/ko/ax_gdc.ko: Unknown symbol in module
insmod: ERROR: could not insert module /soc/ko/ax_proton.ko: Unknown symbol in module   ← ISP/VIN 核心
```

`ax_proton` 加载失败就没有 `/dev/ax_proton`，摄像头彻底打不开。驱动由 `/etc/rc.local` → `/soc/scripts/auto_load_all_drv.sh` 加载，模块文件本身没坏（`modinfo` 的 vermagic 与内核 4.19.125 一致，事后手工 `insmod` 能成功），属于开机瞬间读文件/供电不稳导致的偶发失败。
修复：[`tools/fix_ax_drivers.sh`](tools/fix_ax_drivers.sh) + 开机服务 `axdrv-retry.service`，在 rc.local 之后按 `ax_vpp → ax_gdc → ax_proton → ax_mipi_switch → ax_avs` 顺序补齐并重试，日志写到 `/var/log/axdrv_retry.log`。该服务独立挂在 `multi-user.target`，不依赖 `launcher.service`，避免 systemd 排序环。

AX 驱动模块和内核镜像是厂商提供的已编译二进制，仓库没有对应源码和匹配的内核构建环境，因此不能在板端直接修补 `ax_*.ko`。当前修复覆盖了可控部分，包括模块加载时序、运行库版本、摄像头进程退出顺序和重启后的句柄释放。若仍出现 `kill_fasync` 或 AX 内核 panic，需要厂商提供匹配固件或驱动源码后才能从驱动本体修复。

**坑 2：运行时库链接指向旧库，导致高分辨率必崩**

`/maixapp/maixcam_lib.version` 记录运行时是 **1.2.5**，但 `/usr/lib/libmaixcam_lib.so` 却被指到了旧库 `libmaixcam_lib_bak.so`（2026-11-21）。旧库在当前内核下只有 320×240 能开，其它分辨率（连 160×120）全部在 `maix::middleware::maixcam2::VI::add_channel` SIGSEGV（gdb 栈定位；官方自带 `feeder_camera.py` 同样崩，与松果汪代码无关）。切到 `libmaixcam_lib.so.1.2.5` 后 512×384 / 640×480 立刻正常。

> ⚠️ 关键坑：`libmaixcam_lib_bak.so` 与 `libmaixcam_lib.so.1.2.5` 的 **SONAME 相同**，只要 `_bak` 还在 `/usr/lib`，任何 `ldconfig`（装包、开机都会跑）都会把符号链接改回 `_bak`——这也是最初误判"换库无效"的原因。必须把 `_bak` 移出 ld 搜索路径。

修复：[`tools/fix_camera_runtime.sh`](tools/fix_camera_runtime.sh)，把旧库移到 `/root/maix_lib_backup/`，链接指向 `libmaixcam_lib.so.1.2.5` 后 `ldconfig`，并做一次 512×384 出帧自检。

摄像头分辨率保持出厂的 **512×384@15**（送 O5）+ 640×480 预览；传感器为 OS04D10（原生 2560×1440@30）。

## 主动导盲

主动风险判断统一由 O5 realtime 会话完成。它直接读取摄像头流，调用 `update_guide_state`、`set_traffic_light`、`trigger_sos` 和 `switch_nav_mode`，并通过自己的音频通道播报。项目不再启动第二套视觉模型、VoxCPM TTS 或独立 `aplay` 播放器，避免两个模型和两个音频队列互相抢占。

这样做会减少一条低频补充提醒链路，但能保证摄像头、网络会话、语音播放和屏幕状态由同一个会话协调。需要扩展主动提醒时，应优先增加 O5 工具或服务端能力，保持单一音频拥有者。
## 部署与运行

1. 确保松果CAM 已联网、在 MAP 平台扫码绑定，且套件已 OTA 至含 `o5-harness-rs` 的版本（`1.1.12+`）。
2. 将本项目部署至板端 `/maixapp/apps/pinea_guide/`。部署脚本会安装驱动补加载服务，启用系统桌面，并保持 `pinea-guide.service` 默认停用：
   ```bash
   powershell -ExecutionPolicy Bypass -File pinea_guide/tools/deploy.ps1
   ```
3. 设备启动后进入系统桌面。点击「松果汪导盲」图标启动应用，退出按钮会返回桌面。需要手动调试服务时可以执行：
   ```bash
   systemctl start pinea-guide.service
   ```
   按实体 `Func` 键或点击屏幕右上角「退出」会停止当前运行实例。
4. 同局域网电脑/手机浏览器访问 `http://<板子IP>:8765/`，可查看实时出行预警日志并配置紧急联系人姓名、电话与家属推送 Webhook（也可通过环境变量 `PINEA_SOS_WEBHOOK` 传入，仓库不含任何 Key 或真实隐私信息）。

### 让 O5 的语音走蓝牙耳机

O5 Harness 将播放设备固定为 `plughw:0,1`。项目通过 `/usr/local/lib/libbtpcm.so` 在 ALSA `snd_pcm_open` 层把播放请求改到 `/etc/asound.conf` 中的 `pinea_bt`，避免依赖 PATH 中的 `aplay` 包装脚本。

蓝牙管理器只有在 `bluealsa-aplay -L` 出现 A2DP PCM 后才写入 `/dev/shm/pinea_guide_bt_sink`。音频 helper 的播放管道由 `PINEA_SUPPRESS_PLAYBACK_FLUSH=1` 保持排空，O5 进入监听状态时不会提前丢掉尾音。
### 蓝牙耳机「连上后依然狂卡 / 每秒丢帧 69 次」的最终根因与修复（2026-12-20）

板端实测 `/tmp/helper_stderr.log` 与 BlueALSA D-Bus 后定位到真正卡顿原因：

1. **`alsa_fill=1400~1431ms` 触发 `o5-hwref-capture` 高频 `slip` 丢帧（+343 次 / 5 秒 ≈ 69 次/秒）**：
   - `bluez-alsa-override.conf` 残留 `--a2dp-force-mono`（48kHz 单声道 2B/帧），叠加 `bt_pcm_route.c` 把 BlueALSA FIFO 强行拉大到 64KB（单声道 683ms），魔改静音补帧会瞬间把 64KB 管道灌满静音；加上 BlueALSA 上报的蓝牙无线传输延迟 `Delay=3001`（300.1ms），导致 `snd_pcm_delay()` 报给 `o5-hwref-capture` 的 `alsa_fill` 飙升至 ~1430ms。
   - `o5-hwref-capture` 目标水位固定为 `target=30ms`（总缓冲 60ms），误判为严重积压，每秒丢弃近 69 帧，声音被切碎且伴随 1.38s `采集断裂`。
2. **`/etc/asound.conf` 硬编码冲突与旧 `/usr/local/bin/aplay` 拦截脚本残留**：
   - `bluetooth_manager.py` 硬编码了 `slave { rate 48000; channels 2 }`，与单声道或 44.1kHz 耳机冲突；`/usr/local/bin/aplay` 也会绕过 `pinea_bt` 的 `type plug`。
3. **摄像头喂流实际跑到 37.3 FPS**：`cam.set_fps()` 在板端未真正限速，持续通过管道拷贝 ~21MB/s 原始帧。

修复内容：
- **`tools/bt_pcm_route.c`**：移除 64KB `F_SETPIPE_SZ` 放大，改为在 `snd_pcm_delay()` 上对蓝牙句柄仅回报本地 ALSA 环形缓冲水位（`buffer_size - avail`），实测把 `o5-hwref-capture` 的 `alsa_fill` 从 `1430ms` 压回 `50ms`、`slips` 从 `69次/秒` 降到接近 `0`、`xruns=0`。
- **`o5_bridge.py`**：保留 `echoCancel=true`（`swref_axfixed`，30ms 快速起播且保留 `micDuckWhilePlaying`；实测改 `echoMode="off"` 走 `aplay` 会因为 500ms `start_threshold` 被提前 `[打断]` 而无声），解除把整个 O5 锁死在 CPU0 的亲和性限制，蓝牙下默认视频 `6 FPS`。
- **`tools/bluez-alsa-override.conf` & `bluetooth_manager.py` & `main.py`**：移除 `--a2dp-force-mono` 与 `asound.conf` 硬编码的 `rate/channels`；使用 `bt_audio_mac` 标记 A2DP 就绪；由 `pinea-guide.service` 统一管理运行生命周期。
- **`guide_camera_feeder.py`**：增加软件帧率节流，按目标 FPS（蓝牙 6 FPS / 外放 8 FPS）送帧。
