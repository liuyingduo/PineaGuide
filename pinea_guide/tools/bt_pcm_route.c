// 松果汪：把发往板载扬声器 (plughw:0,1) 的 ALSA 播放，改道到已连接的蓝牙耳机。
//
// 为什么需要这一层：
//   O5 Harness (o5-harness-rs) 直接通过 ALSA 库打开 plughw:0,1，设备名硬编码，
//   配置里没有"输出设备"选项。它并不是每次都走 aplay 二进制，所以在 aplay 上做
//   包装脚本不能覆盖全部播放路径。这里在 libasound 的 snd_pcm_open 上拦截，
//   任何方式(原生 ALSA / aplay / arecord)都会被覆盖。
//
// 工作机制：
//   由松果汪主进程在"蓝牙 A2DP 已连接"时写 /dev/shm/pinea_guide_bt_sink，
//   内容形如 bluealsa:SRV=org.bluealsa,DEV=AA:BB:...,PROFILE=a2dp；断开时删除。
//   本模块只在目标名是板载扬声器且该文件存在时才替换设备名；若蓝牙打开失败，
//   会立刻回退到原始设备名，保证不会把声音弄丢。
//
// 编译：gcc -O2 -shared -fPIC -o /usr/local/lib/libbtpcm.so bt_pcm_route.c -ldl
// 使用：启动 O5 时设置 LD_PRELOAD=/usr/local/lib/libbtpcm.so
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>

typedef int (*snd_pcm_open_fn)(void **pcm, const char *name, int stream, int mode);

static snd_pcm_open_fn real_open = NULL;

#define SINK_FILE "/dev/shm/pinea_guide_bt_sink"

static int is_onboard_speaker(const char *name)
{
    if (name == NULL) {
        return 0;
    }
    return strcmp(name, "plughw:0,1") == 0
        || strcmp(name, "hw:0,1") == 0
        || strcmp(name, "plughw:CARD=Audio,DEV=1") == 0;
}

/* 读取蓝牙目标设备名；没有则返回 0 */
static int read_bt_sink(char *buf, size_t buflen)
{
    FILE *fp = fopen(SINK_FILE, "r");
    if (fp == NULL) {
        return 0;
    }
    if (fgets(buf, (int)buflen, fp) == NULL) {
        fclose(fp);
        return 0;
    }
    fclose(fp);
    size_t n = strlen(buf);
    while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == '\r' || buf[n - 1] == ' ')) {
        buf[--n] = '\0';
    }
    return n > 0;
}

int snd_pcm_open(void **pcm, const char *name, int stream, int mode)
{
    if (real_open == NULL) {
        real_open = (snd_pcm_open_fn)dlsym(RTLD_NEXT, "snd_pcm_open");
        if (real_open == NULL) {
            return -38; /* -ENOSYS */
        }
    }

    if (is_onboard_speaker(name)) {
        char bt[256];
        if (read_bt_sink(bt, sizeof(bt))) {
            int ret = real_open(pcm, bt, stream, mode);
            if (ret == 0) {
                return 0;
            }
            /* 蓝牙不可用就回退板载，避免整条音频链断掉 */
            return real_open(pcm, name, stream, mode);
        }
    }

    return real_open(pcm, name, stream, mode);
}
