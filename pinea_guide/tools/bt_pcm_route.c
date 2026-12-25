// 松果汪：底层 ALSA 蓝牙改道 + 零阻塞双轨音频旁路录制（LD_PRELOAD）。
//
// 两大职责（严格隔离，互不干扰）：
// 一、蓝牙 A2DP 路由（仅当 /dev/shm/pinea_guide_bt_sink 存在时生效）：
//   1. 拦截 snd_pcm_open，把板载扬声器 (plughw:0,1) 改道至 pinea_bt。
//   2. 拦截 snd_pcm_delay，对已改道的蓝牙句柄仅回报本地 ALSA 环形缓冲水位。
//   3. 拦截 o5-harness-rs 播放管道的 'F' 刷新（仅 PINEA_SUPPRESS_PLAYBACK_FLUSH=1 时启用）。
//   外放模式下上述三条均完全透传，保持与官方 O5 Harness 100% 一致的音频链路。
//
// 二、双轨音频旁路录制（仅在 o5-hwref-capture 进程中生效，且仅当
//     /dev/shm/pinea_guide_rec_active 存在时写盘）：
//   1. 用户说话声音（16kHz 单声道 S16LE，已经过硬件参考 AEC 回声消除，且在 O5 micGate 之前）：
//      通过 dup(1) 锁定 o5-hwref-capture 回传给 o5-harness-rs 的音频管道 fd，在 write() 成功时旁路。
//   2. AI 播报声音（48kHz 单声道 S16LE，实际送往扬声器或蓝牙耳机的实时匀速流）：
//      在 snd_pcm_writei() 成功时旁路，外放与蓝牙耳机均能完整录制。
//   3. 为绝对不阻塞实时音频/AEC 线程，音频回调中只做微秒级内存拷贝到环形队列；
//      所有文件打开、写入、fsync、关闭均由独立低优先级后台线程（nice 19）批量完成。
//      队列满时宁可丢录屏样本也绝不阻塞实时播放或采集。
//
// 编译：gcc -O2 -shared -fPIC -o /usr/local/lib/libbtpcm.so bt_pcm_route.c -ldl -lpthread
// 使用：启动 O5 时设置 LD_PRELOAD=/usr/local/lib/libbtpcm.so
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

typedef long snd_pcm_sframes_t;
typedef unsigned long snd_pcm_uframes_t;

typedef int (*snd_pcm_open_fn)(void **pcm, const char *name, int stream, int mode);
typedef int (*snd_pcm_close_fn)(void *pcm);
typedef int (*snd_pcm_delay_fn)(void *pcm, snd_pcm_sframes_t *delayp);
typedef snd_pcm_sframes_t (*snd_pcm_avail_update_fn)(void *pcm);
typedef int (*snd_pcm_get_params_fn)(void *pcm, snd_pcm_uframes_t *buffer_size, snd_pcm_uframes_t *period_size);
typedef snd_pcm_sframes_t (*snd_pcm_writei_fn)(void *pcm, const void *buffer, snd_pcm_uframes_t size);
typedef ssize_t (*write_fn)(int fd, const void *buf, size_t count);
typedef ssize_t (*read_fn)(int fd, void *buf, size_t count);
typedef int (*dup_fn)(int oldfd);

static snd_pcm_open_fn real_open = NULL;
static snd_pcm_close_fn real_close = NULL;
static snd_pcm_delay_fn real_delay = NULL;
static snd_pcm_avail_update_fn real_avail_update = NULL;
static snd_pcm_get_params_fn real_get_params = NULL;
static snd_pcm_writei_fn real_writei = NULL;
static write_fn real_write = NULL;
static read_fn real_read = NULL;
static dup_fn real_dup = NULL;

#define SINK_FILE "/dev/shm/pinea_guide_bt_sink"
#define REC_ACTIVE_FILE "/dev/shm/pinea_guide_rec_active"
#define MAX_BT_HANDLES 16

static pthread_mutex_t bt_lock = PTHREAD_MUTEX_INITIALIZER;
static void *bt_handles[MAX_BT_HANDLES];

/* 蓝牙模式刷新抑制：仅当 PINEA_SUPPRESS_PLAYBACK_FLUSH!=0 时激活 */
static int playback_cmd_fd = -1;
static int suppress_playback_flush = -1;

static int should_suppress_playback_flush(void)
{
    if (suppress_playback_flush < 0) {
        const char *value = getenv("PINEA_SUPPRESS_PLAYBACK_FLUSH");
        suppress_playback_flush = (value == NULL || strcmp(value, "0") != 0);
    }
    return suppress_playback_flush;
}

/* ==================== 进程识别（仅 o5-hwref-capture 启用音频旁路） ==================== */

static int cached_is_hwref = -1;

static int is_hwref_proc(void)
{
    if (cached_is_hwref >= 0) {
        return cached_is_hwref;
    }
    int fd = open("/proc/self/comm", O_RDONLY);
    if (fd < 0) {
        cached_is_hwref = 0;
        return 0;
    }
    char buf[64];
    ssize_t n = read(fd, buf, sizeof(buf) - 1);
    close(fd);
    if (n <= 0) {
        cached_is_hwref = 0;
        return 0;
    }
    buf[n] = '\0';
    cached_is_hwref = (strstr(buf, "hwref") != NULL) ? 1 : 0;
    return cached_is_hwref;
}

/* ==================== 无阻塞双轨音频录制环形缓冲 ==================== */

#define REC_RING_CAP (768 * 1024) /* 单进程共享 768KB 队列：可缓冲 >5 秒双轨 PCM */

typedef struct {
    uint64_t pts_ns;
    uint32_t length;
    uint8_t track; /* 0 = mic, 1 = ai */
    uint8_t pad[3];
} __attribute__((packed)) rec_pkt_hdr_t;

typedef struct {
    uint64_t pts_ns;
    uint32_t offset;
    uint32_t length;
} __attribute__((packed)) rec_idx_entry_t;

static pthread_mutex_t rec_ring_lock = PTHREAD_MUTEX_INITIALIZER;
static uint8_t rec_ring[REC_RING_CAP];
static size_t rec_head = 0;
static size_t rec_tail = 0;
static size_t rec_used = 0;

static volatile int rec_enabled = 0;
static volatile int mic_out_fd = -1;
static void *volatile play_pcm_handle = NULL;
static volatile unsigned int play_sample_rate = 48000;
static volatile unsigned int play_channels = 1;
static pthread_once_t rec_thread_once = PTHREAD_ONCE_INIT;

static uint64_t mono_now_ns(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

static void ring_write_bytes(const void *src, size_t n)
{
    const uint8_t *p = (const uint8_t *)src;
    size_t first = REC_RING_CAP - rec_head;
    if (first > n) {
        first = n;
    }
    memcpy(rec_ring + rec_head, p, first);
    if (n > first) {
        memcpy(rec_ring, p + first, n - first);
    }
    rec_head = (rec_head + n) % REC_RING_CAP;
    rec_used += n;
}

static void ring_read_bytes(void *dst, size_t n)
{
    uint8_t *p = (uint8_t *)dst;
    size_t first = REC_RING_CAP - rec_tail;
    if (first > n) {
        first = n;
    }
    memcpy(p, rec_ring + rec_tail, first);
    if (n > first) {
        memcpy(p + first, rec_ring, n - first);
    }
    rec_tail = (rec_tail + n) % REC_RING_CAP;
    rec_used -= n;
}

static void rec_enqueue(uint8_t track, const void *data, size_t len)
{
    if (!__atomic_load_n(&rec_enabled, __ATOMIC_RELAXED)) {
        return;
    }
    if (data == NULL || len == 0 || len > 131072) {
        return;
    }
    rec_pkt_hdr_t hdr;
    hdr.pts_ns = mono_now_ns();
    hdr.length = (uint32_t)len;
    hdr.track = track;
    hdr.pad[0] = hdr.pad[1] = hdr.pad[2] = 0;

    size_t need = sizeof(hdr) + len;
    if (pthread_mutex_trylock(&rec_ring_lock) != 0) {
        /* 后台写盘线程正在拷贝缓冲（微秒级），用短锁保证不丢包，但绝不阻塞在磁盘 I/O 上 */
        pthread_mutex_lock(&rec_ring_lock);
    }
    if (REC_RING_CAP - rec_used >= need) {
        ring_write_bytes(&hdr, sizeof(hdr));
        ring_write_bytes(data, len);
    }
    pthread_mutex_unlock(&rec_ring_lock);
}

static int read_active_rec_dir(char *out, size_t out_sz)
{
    int fd = open(REC_ACTIVE_FILE, O_RDONLY);
    if (fd < 0) {
        return 0;
    }
    char buf[512];
    ssize_t n = read(fd, buf, sizeof(buf) - 1);
    close(fd);
    if (n <= 0) {
        return 0;
    }
    buf[n] = '\0';
    /* 第一行是 raw 录制目录路径 */
    char *nl = strchr(buf, '\n');
    if (nl) {
        *nl = '\0';
    }
    size_t len = strlen(buf);
    while (len > 0 && (buf[len - 1] == '\r' || buf[len - 1] == ' ')) {
        buf[--len] = '\0';
    }
    if (len == 0 || len >= out_sz) {
        return 0;
    }
    memcpy(out, buf, len + 1);
    return 1;
}

static void write_all_raw(int fd, const void *buf, size_t len)
{
    if (fd < 0 || len == 0) {
        return;
    }
    const uint8_t *p = (const uint8_t *)buf;
    size_t done = 0;
    while (done < len) {
        ssize_t w = real_write ? real_write(fd, p + done, len - done) : -1;
        if (w <= 0) {
            if (w < 0 && errno == EINTR) {
                continue;
            }
            break;
        }
        done += (size_t)w;
    }
}

static void write_audio_meta(const char *dir)
{
    char path[576];
    snprintf(path, sizeof(path), "%s/audio_meta.json", dir);
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) {
        return;
    }
    unsigned int ai_rate = __atomic_load_n(&play_sample_rate, __ATOMIC_RELAXED);
    unsigned int ai_ch = __atomic_load_n(&play_channels, __ATOMIC_RELAXED);
    char body[256];
    int n = snprintf(
        body, sizeof(body),
        "{\"mic_rate\":16000,\"mic_channels\":1,\"ai_rate\":%u,\"ai_channels\":%u}\n",
        ai_rate ? ai_rate : 48000,
        ai_ch ? ai_ch : 1
    );
    if (n > 0) {
        write_all_raw(fd, body, (size_t)n);
    }
    close(fd);
}

static void drain_ring_packets(
    uint8_t *pkt_buf,
    int mic_pcm_fd, int mic_idx_fd, uint32_t *mic_offset,
    int ai_pcm_fd, int ai_idx_fd, uint32_t *ai_offset)
{
    for (;;) {
        rec_pkt_hdr_t hdr;
        pthread_mutex_lock(&rec_ring_lock);
        if (rec_used < sizeof(hdr)) {
            pthread_mutex_unlock(&rec_ring_lock);
            break;
        }
        size_t tmp_tail = rec_tail;
        uint8_t *hp = (uint8_t *)&hdr;
        for (size_t i = 0; i < sizeof(hdr); i++) {
            hp[i] = rec_ring[(tmp_tail + i) % REC_RING_CAP];
        }
        size_t total = sizeof(hdr) + hdr.length;
        if (hdr.length > 131072 || rec_used < total) {
            if (hdr.length > 131072) {
                rec_head = rec_tail = rec_used = 0;
            }
            pthread_mutex_unlock(&rec_ring_lock);
            break;
        }
        ring_read_bytes(&hdr, sizeof(hdr));
        ring_read_bytes(pkt_buf, hdr.length);
        pthread_mutex_unlock(&rec_ring_lock);

        if (hdr.track == 0) {
            rec_idx_entry_t ent = { hdr.pts_ns, *mic_offset, hdr.length };
            write_all_raw(mic_pcm_fd, pkt_buf, hdr.length);
            write_all_raw(mic_idx_fd, &ent, sizeof(ent));
            *mic_offset += hdr.length;
        } else {
            rec_idx_entry_t ent = { hdr.pts_ns, *ai_offset, hdr.length };
            write_all_raw(ai_pcm_fd, pkt_buf, hdr.length);
            write_all_raw(ai_idx_fd, &ent, sizeof(ent));
            *ai_offset += hdr.length;
        }
    }
}

static void *rec_writer_thread(void *arg)
{
    (void)arg;
    if (nice(19) < 0) {
        /* 忽略权限限制 */
    }

    char cur_dir[512] = {0};
    int mic_pcm_fd = -1, mic_idx_fd = -1;
    int ai_pcm_fd = -1, ai_idx_fd = -1;
    uint32_t mic_offset = 0;
    uint32_t ai_offset = 0;
    uint8_t *drain_buf = (uint8_t *)malloc(131072);
    if (!drain_buf) {
        return NULL;
    }

    int tick = 0;
    for (;;) {
        usleep(40000); /* 40ms 批量刷盘，低 CPU 开销 */
        tick++;

        /* 每 160ms 检查一次录制开关文件 */
        if ((tick % 4) == 1) {
            char next_dir[512];
            int active = read_active_rec_dir(next_dir, sizeof(next_dir));
            if (active && strcmp(next_dir, cur_dir) != 0) {
                __atomic_store_n(&rec_enabled, 0, __ATOMIC_RELAXED);
                if (mic_pcm_fd >= 0) { close(mic_pcm_fd); mic_pcm_fd = -1; }
                if (mic_idx_fd >= 0) { close(mic_idx_fd); mic_idx_fd = -1; }
                if (ai_pcm_fd >= 0) { close(ai_pcm_fd); ai_pcm_fd = -1; }
                if (ai_idx_fd >= 0) { close(ai_idx_fd); ai_idx_fd = -1; }

                pthread_mutex_lock(&rec_ring_lock);
                rec_head = rec_tail = rec_used = 0;
                pthread_mutex_unlock(&rec_ring_lock);

                char p_mic_pcm[576], p_mic_idx[576], p_ai_pcm[576], p_ai_idx[576];
                snprintf(p_mic_pcm, sizeof(p_mic_pcm), "%s/mic.pcm", next_dir);
                snprintf(p_mic_idx, sizeof(p_mic_idx), "%s/mic.idx", next_dir);
                snprintf(p_ai_pcm, sizeof(p_ai_pcm), "%s/ai.pcm", next_dir);
                snprintf(p_ai_idx, sizeof(p_ai_idx), "%s/ai.idx", next_dir);

                mic_pcm_fd = open(p_mic_pcm, O_WRONLY | O_CREAT | O_APPEND, 0644);
                mic_idx_fd = open(p_mic_idx, O_WRONLY | O_CREAT | O_APPEND, 0644);
                ai_pcm_fd = open(p_ai_pcm, O_WRONLY | O_CREAT | O_APPEND, 0644);
                ai_idx_fd = open(p_ai_idx, O_WRONLY | O_CREAT | O_APPEND, 0644);

                struct stat st;
                mic_offset = (mic_pcm_fd >= 0 && fstat(mic_pcm_fd, &st) == 0) ? (uint32_t)st.st_size : 0;
                ai_offset = (ai_pcm_fd >= 0 && fstat(ai_pcm_fd, &st) == 0) ? (uint32_t)st.st_size : 0;

                if (mic_pcm_fd >= 0 && mic_idx_fd >= 0 && ai_pcm_fd >= 0 && ai_idx_fd >= 0) {
                    write_audio_meta(next_dir);
                    strncpy(cur_dir, next_dir, sizeof(cur_dir) - 1);
                    cur_dir[sizeof(cur_dir) - 1] = '\0';
                    __atomic_store_n(&rec_enabled, 1, __ATOMIC_RELEASE);
                }
            } else if (!active && cur_dir[0] != '\0') {
                __atomic_store_n(&rec_enabled, 0, __ATOMIC_RELEASE);
                drain_ring_packets(drain_buf, mic_pcm_fd, mic_idx_fd, &mic_offset,
                                   ai_pcm_fd, ai_idx_fd, &ai_offset);
                if (mic_pcm_fd >= 0) { fsync(mic_pcm_fd); close(mic_pcm_fd); mic_pcm_fd = -1; }
                if (mic_idx_fd >= 0) { fsync(mic_idx_fd); close(mic_idx_fd); mic_idx_fd = -1; }
                if (ai_pcm_fd >= 0) { fsync(ai_pcm_fd); close(ai_pcm_fd); ai_pcm_fd = -1; }
                if (ai_idx_fd >= 0) { fsync(ai_idx_fd); close(ai_idx_fd); ai_idx_fd = -1; }
                cur_dir[0] = '\0';
            }
        }

        if (cur_dir[0] == '\0') {
            continue;
        }

        drain_ring_packets(drain_buf, mic_pcm_fd, mic_idx_fd, &mic_offset,
                           ai_pcm_fd, ai_idx_fd, &ai_offset);
    }
    return NULL;
}

static unsigned int detect_play_rate_from_cmdline(void)
{
    int fd = open("/proc/self/cmdline", O_RDONLY);
    if (fd < 0) {
        return 48000;
    }
    char buf[1024];
    ssize_t n = read(fd, buf, sizeof(buf) - 1);
    close(fd);
    if (n <= 0) {
        return 48000;
    }
    buf[n] = '\0';
    ssize_t i = 0;
    while (i < n) {
        const char *arg = buf + i;
        size_t len = strlen(arg);
        if (strcmp(arg, "--play-rate") == 0 && (i + (ssize_t)len + 1) < n) {
            const char *val = buf + i + (ssize_t)len + 1;
            long r = strtol(val, NULL, 10);
            if (r >= 8000 && r <= 96000) {
                return (unsigned int)r;
            }
        }
        i += (ssize_t)len + 1;
    }
    return 48000;
}

static void start_rec_writer_once(void)
{
    if (!is_hwref_proc()) {
        return;
    }
    if (real_write == NULL) {
        real_write = (write_fn)dlsym(RTLD_NEXT, "write");
    }
    __atomic_store_n(&play_sample_rate, detect_play_rate_from_cmdline(), __ATOMIC_RELAXED);
    pthread_t tid;
    if (pthread_create(&tid, NULL, rec_writer_thread, NULL) == 0) {
        pthread_detach(tid);
    }
}

/* ==================== 蓝牙路由辅助 ==================== */

static void track_bt_handle(void *pcm)
{
    if (pcm == NULL) {
        return;
    }
    pthread_mutex_lock(&bt_lock);
    for (int i = 0; i < MAX_BT_HANDLES; i++) {
        if (bt_handles[i] == pcm) {
            pthread_mutex_unlock(&bt_lock);
            return;
        }
    }
    for (int i = 0; i < MAX_BT_HANDLES; i++) {
        if (bt_handles[i] == NULL) {
            bt_handles[i] = pcm;
            break;
        }
    }
    pthread_mutex_unlock(&bt_lock);
}

static void untrack_bt_handle(void *pcm)
{
    if (pcm == NULL) {
        return;
    }
    pthread_mutex_lock(&bt_lock);
    for (int i = 0; i < MAX_BT_HANDLES; i++) {
        if (bt_handles[i] == pcm) {
            bt_handles[i] = NULL;
        }
    }
    pthread_mutex_unlock(&bt_lock);
}

static int is_bt_handle(void *pcm)
{
    if (pcm == NULL) {
        return 0;
    }
    int found = 0;
    pthread_mutex_lock(&bt_lock);
    for (int i = 0; i < MAX_BT_HANDLES; i++) {
        if (bt_handles[i] == pcm) {
            found = 1;
            break;
        }
    }
    pthread_mutex_unlock(&bt_lock);
    return found;
}

static int is_onboard_speaker(const char *name)
{
    if (name == NULL) {
        return 0;
    }
    return strcmp(name, "plughw:0,1") == 0
        || strcmp(name, "hw:0,1") == 0
        || strcmp(name, "plughw:CARD=Audio,DEV=1") == 0;
}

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

static int open_with_retry(void **pcm, const char *name, int stream, int mode)
{
    int ret = -1;
    for (int i = 0; i < 12; i++) {
        ret = real_open(pcm, name, stream, mode);
        if (ret == 0) {
            return 0;
        }
        if (ret != -EBUSY && ret != -EAGAIN && ret != -ENODEV) {
            break;
        }
        usleep(100000);
    }
    return ret;
}

/* ==================== hwref stdin 命令流 'F' 刷新抑制状态机 ==================== */
/*
 * o5-harness-rs 可能通过分次 write() 或 writev() 向 o5-hwref-capture 的 stdin(fd=0)
 * 发送协议包：'P' + u32_le(len) + PCM，或 'F' + u32_le(0)（立即清空未播完队列）。
 * 仅在发送端拦单次 write() 会漏掉分次写/writev() 导致的 'F'。
 * 这里直接在接收端 o5-hwref-capture 的 read(0, ...) 上跑精确帧状态机，
 * 把独立的 'F' 命令字节原地改为 'P'（随后 4 字节为 0，即 0 字节合法空播放包），
 * 绝不误改 PCM 负载中的 0x46 字节，保证本地已收到的后半句口播完整播完不被吞掉。
 */
static pthread_mutex_t stdin_fsm_lock = PTHREAD_MUTEX_INITIALIZER;
static int stdin_fsm_state = 0;       /* 0=CMD, 1=LEN, 2=PAYLOAD */
static unsigned char stdin_cur_cmd = 0;
static int stdin_len_pos = 0;
static uint32_t stdin_payload_len = 0;
static uint32_t stdin_rem_payload = 0;

static void filter_hwref_stdin_flush(unsigned char *buf, size_t n)
{
    pthread_mutex_lock(&stdin_fsm_lock);
    size_t i = 0;
    while (i < n) {
        if (stdin_fsm_state == 0) {
            unsigned char b = buf[i++];
            if (b == 'P') {
                stdin_cur_cmd = 'P';
                stdin_len_pos = 0;
                stdin_payload_len = 0;
                stdin_fsm_state = 1;
            } else if (b == 'F') {
                stdin_cur_cmd = 'F';
                stdin_len_pos = 0;
                stdin_payload_len = 0;
                stdin_fsm_state = 1;
                if (should_suppress_playback_flush()) {
                    buf[i - 1] = 'P';
                }
            }
        } else if (stdin_fsm_state == 1) {
            stdin_payload_len |= ((uint32_t)buf[i++]) << (stdin_len_pos * 8);
            stdin_len_pos++;
            if (stdin_len_pos == 4) {
                if (stdin_cur_cmd == 'P' && stdin_payload_len > 0 && stdin_payload_len <= 65531
                    && (stdin_payload_len & 1U) == 0) {
                    stdin_rem_payload = stdin_payload_len;
                    stdin_fsm_state = 2;
                } else {
                    stdin_fsm_state = 0;
                }
            }
        } else {
            size_t avail = n - i;
            size_t skip = avail < stdin_rem_payload ? avail : stdin_rem_payload;
            i += skip;
            stdin_rem_payload -= (uint32_t)skip;
            if (stdin_rem_payload == 0) {
                stdin_fsm_state = 0;
            }
        }
    }
    pthread_mutex_unlock(&stdin_fsm_lock);
}

/* ==================== 系统调用与 ALSA 拦截 ==================== */

ssize_t read(int fd, void *buf, size_t count)
{
    if (real_read == NULL) {
        real_read = (read_fn)dlsym(RTLD_NEXT, "read");
        if (real_read == NULL) {
            errno = ENOSYS;
            return -1;
        }
    }
    ssize_t n = real_read(fd, buf, count);
    if (n > 0 && fd == 0 && buf != NULL && is_hwref_proc()) {
        filter_hwref_stdin_flush((unsigned char *)buf, (size_t)n);
    }
    return n;
}

int dup(int oldfd)
{
    if (real_dup == NULL) {
        real_dup = (dup_fn)dlsym(RTLD_NEXT, "dup");
        if (real_dup == NULL) {
            errno = ENOSYS;
            return -1;
        }
    }
    int ret = real_dup(oldfd);
    if (ret >= 3 && oldfd == 1 && is_hwref_proc()) {
        __atomic_store_n(&mic_out_fd, ret, __ATOMIC_RELEASE);
        pthread_once(&rec_thread_once, start_rec_writer_once);
    }
    return ret;
}

ssize_t write(int fd, const void *buf, size_t count)
{
    if (real_write == NULL) {
        real_write = (write_fn)dlsym(RTLD_NEXT, "write");
        if (real_write == NULL) {
            errno = ENOSYS;
            return -1;
        }
    }

    if (should_suppress_playback_flush() && buf != NULL && count >= 5) {
        const unsigned char *bytes = (const unsigned char *)buf;
        if (bytes[0] == 'P' && count >= 5) {
            uint32_t payload = (uint32_t)bytes[1]
                | ((uint32_t)bytes[2] << 8)
                | ((uint32_t)bytes[3] << 16)
                | ((uint32_t)bytes[4] << 24);
            if (payload > 0 && payload <= 65536 && payload == count - 5) {
                playback_cmd_fd = fd;
            }
        } else if (bytes[0] == 'F' && count == 5 && fd == playback_cmd_fd
                   && bytes[1] == 0 && bytes[2] == 0
                   && bytes[3] == 0 && bytes[4] == 0) {
            return (ssize_t)count;
        }
    }

    ssize_t written = real_write(fd, buf, count);
    if (written > 0 && is_hwref_proc()) {
        int mfd = __atomic_load_n(&mic_out_fd, __ATOMIC_RELAXED);
        if (mfd >= 3 && fd == mfd) {
            rec_enqueue(0, buf, (size_t)written);
        }
    }
    return written;
}

int snd_pcm_open(void **pcm, const char *name, int stream, int mode)
{
    if (real_open == NULL) {
        real_open = (snd_pcm_open_fn)dlsym(RTLD_NEXT, "snd_pcm_open");
        if (real_open == NULL) {
            return -38;
        }
    }

    int ret;
    if (stream == 0 && is_onboard_speaker(name)) {
        char bt[256];
        if (read_bt_sink(bt, sizeof(bt))) {
            ret = open_with_retry(pcm, bt, stream, mode);
            if (ret == 0) {
                track_bt_handle(*pcm);
                if (is_hwref_proc()) {
                    __atomic_store_n(&play_pcm_handle, *pcm, __ATOMIC_RELEASE);
                    pthread_once(&rec_thread_once, start_rec_writer_once);
                }
                return 0;
            }
            fprintf(stderr, "bt_pcm_route: open %s failed: %d\n", bt, ret);
            return ret;
        }
    }

    ret = open_with_retry(pcm, name, stream, mode);
    if (ret == 0 && stream == 0 && is_hwref_proc()) {
        __atomic_store_n(&play_pcm_handle, *pcm, __ATOMIC_RELEASE);
        pthread_once(&rec_thread_once, start_rec_writer_once);
    }
    return ret;
}

snd_pcm_sframes_t snd_pcm_writei(void *pcm, const void *buffer, snd_pcm_uframes_t size)
{
    if (real_writei == NULL) {
        real_writei = (snd_pcm_writei_fn)dlsym(RTLD_NEXT, "snd_pcm_writei");
        if (real_writei == NULL) {
            return -38;
        }
    }
    snd_pcm_sframes_t written = real_writei(pcm, buffer, size);
    if (written > 0 && buffer != NULL && pcm == __atomic_load_n(&play_pcm_handle, __ATOMIC_RELAXED)) {
        unsigned int ch = __atomic_load_n(&play_channels, __ATOMIC_RELAXED);
        if (ch == 0) {
            ch = 1;
        }
        rec_enqueue(1, buffer, (size_t)written * ch * 2);
    }
    return written;
}

int snd_pcm_close(void *pcm)
{
    if (real_close == NULL) {
        real_close = (snd_pcm_close_fn)dlsym(RTLD_NEXT, "snd_pcm_close");
        if (real_close == NULL) {
            return -38;
        }
    }
    if (pcm == __atomic_load_n(&play_pcm_handle, __ATOMIC_RELAXED)) {
        __atomic_store_n(&play_pcm_handle, NULL, __ATOMIC_RELEASE);
    }
    untrack_bt_handle(pcm);
    return real_close(pcm);
}

int snd_pcm_delay(void *pcm, snd_pcm_sframes_t *delayp)
{
    if (real_delay == NULL) {
        real_delay = (snd_pcm_delay_fn)dlsym(RTLD_NEXT, "snd_pcm_delay");
        if (real_delay == NULL) {
            return -38;
        }
    }

    if (delayp != NULL && is_bt_handle(pcm)) {
        if (real_avail_update == NULL) {
            real_avail_update = (snd_pcm_avail_update_fn)dlsym(RTLD_NEXT, "snd_pcm_avail_update");
        }
        if (real_get_params == NULL) {
            real_get_params = (snd_pcm_get_params_fn)dlsym(RTLD_NEXT, "snd_pcm_get_params");
        }
        if (real_avail_update != NULL && real_get_params != NULL) {
            snd_pcm_uframes_t buf_sz = 0, period_sz = 0;
            if (real_get_params(pcm, &buf_sz, &period_sz) == 0 && buf_sz > 0) {
                snd_pcm_sframes_t avail = real_avail_update(pcm);
                if (avail >= 0) {
                    snd_pcm_sframes_t filled = (snd_pcm_sframes_t)buf_sz - avail;
                    if (filled < 0) {
                        filled = 0;
                    } else if (filled > (snd_pcm_sframes_t)buf_sz) {
                        filled = (snd_pcm_sframes_t)buf_sz;
                    }
                    *delayp = filled;
                    return 0;
                }
            }
        }
    }

    return real_delay(pcm, delayp);
}
