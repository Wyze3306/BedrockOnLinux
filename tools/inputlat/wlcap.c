/* wlcap — log when a wlroots compositor's output picture moves.
 *
 *   wlcap OUT_LOG SECONDS [X Y W H]      on $WAYLAND_DISPLAY
 *
 * Each output frame is copied through zwlr_screencopy_v1 (a small region,
 * copy_with_damage, so one copy per repaint) and compared with the previous
 * one on the same 24x14 grid the Vulkan probe uses:
 *
 *   C <t_ns> <changed> <points> <arrival_ns>
 *
 * t_ns is the timestamp the compositor gives the frame (the output commit, in
 * wp_presentation's clock, CLOCK_MONOTONIC for wlroots), arrival_ns when the
 * copy reached this process. This replaces pwcap.py where the compositor is
 * cage rather than gamescope: there the composited frame is the shown one.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>
#include "wlr-screencopy-unstable-v1-client-protocol.h"

#define GX 24
#define GY 14

static uint64_t now_ns(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

static struct wl_shm *shm;
static struct wl_output *output;
static struct zwlr_screencopy_manager_v1 *mgr;

static struct
{
    uint32_t format, width, height, stride;
    int have_buffer, done, ready, failed;
    uint64_t ts;
} cur;

static struct wl_buffer *buffer;
static void *data;
static size_t data_size;
static uint32_t buf_w, buf_h, buf_stride, buf_format;

static void reg_global(void *d, struct wl_registry *reg, uint32_t name, const char *iface, uint32_t ver)
{
    (void)d;
    if (!strcmp(iface, wl_shm_interface.name))
        shm = wl_registry_bind(reg, name, &wl_shm_interface, 1);
    else if (!strcmp(iface, wl_output_interface.name) && !output)
        output = wl_registry_bind(reg, name, &wl_output_interface, 1);
    else if (!strcmp(iface, zwlr_screencopy_manager_v1_interface.name))
        mgr = wl_registry_bind(reg, name, &zwlr_screencopy_manager_v1_interface, ver < 3 ? ver : 3);
}

static void reg_remove(void *d, struct wl_registry *r, uint32_t n) { (void)d; (void)r; (void)n; }
static const struct wl_registry_listener reg_listener = {reg_global, reg_remove};

static void f_buffer(void *d, struct zwlr_screencopy_frame_v1 *f, uint32_t format, uint32_t w, uint32_t h, uint32_t stride)
{
    (void)d; (void)f;
    cur.format = format; cur.width = w; cur.height = h; cur.stride = stride; cur.have_buffer = 1;
}

static void f_flags(void *d, struct zwlr_screencopy_frame_v1 *f, uint32_t flags) { (void)d; (void)f; (void)flags; }

static void f_ready(void *d, struct zwlr_screencopy_frame_v1 *f, uint32_t hi, uint32_t lo, uint32_t nsec)
{
    (void)d; (void)f;
    cur.ts = (((uint64_t)hi << 32) | lo) * 1000000000ull + nsec;
    cur.ready = 1;
}

static void f_failed(void *d, struct zwlr_screencopy_frame_v1 *f) { (void)d; (void)f; cur.failed = 1; }

static void f_damage(void *d, struct zwlr_screencopy_frame_v1 *f, uint32_t x, uint32_t y, uint32_t w, uint32_t h)
{
    (void)d; (void)f; (void)x; (void)y; (void)w; (void)h;
}

static void f_dmabuf(void *d, struct zwlr_screencopy_frame_v1 *f, uint32_t fmt, uint32_t w, uint32_t h)
{
    (void)d; (void)f; (void)fmt; (void)w; (void)h;
}

static void f_buffer_done(void *d, struct zwlr_screencopy_frame_v1 *f) { (void)d; (void)f; cur.done = 1; }

static const struct zwlr_screencopy_frame_v1_listener frame_listener = {
    f_buffer, f_flags, f_ready, f_failed, f_damage, f_dmabuf, f_buffer_done,
};

static int make_buffer(void)
{
    if (buffer && buf_w == cur.width && buf_h == cur.height && buf_stride == cur.stride && buf_format == cur.format)
        return 0;
    if (buffer)
    {
        wl_buffer_destroy(buffer);
        munmap(data, data_size);
    }
    data_size = (size_t)cur.stride * cur.height;
    int fd = memfd_create("wlcap", MFD_CLOEXEC);
    if (fd < 0 || ftruncate(fd, (off_t)data_size) < 0)
        return -1;
    data = mmap(NULL, data_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (data == MAP_FAILED)
        return -1;
    struct wl_shm_pool *pool = wl_shm_create_pool(shm, fd, (int32_t)data_size);
    buffer = wl_shm_pool_create_buffer(pool, 0, (int32_t)cur.width, (int32_t)cur.height, (int32_t)cur.stride, cur.format);
    wl_shm_pool_destroy(pool);
    close(fd);
    buf_w = cur.width; buf_h = cur.height; buf_stride = cur.stride; buf_format = cur.format;
    return 0;
}

int main(int argc, char **argv)
{
    if (argc < 3)
    {
        fprintf(stderr, "usage: wlcap OUT_LOG SECONDS [X Y W H]\n");
        return 2;
    }
    int rx = 560, ry = 315, rw = 160, rh = 90;
    if (argc >= 7)
    {
        rx = atoi(argv[3]); ry = atoi(argv[4]); rw = atoi(argv[5]); rh = atoi(argv[6]);
    }
    double seconds = atof(argv[2]);
    FILE *log = fopen(argv[1], "w");
    if (!log)
        return 1;
    struct wl_display *dpy = wl_display_connect(NULL);
    if (!dpy)
    {
        fprintf(stderr, "wlcap: no compositor\n");
        return 1;
    }
    struct wl_registry *reg = wl_display_get_registry(dpy);
    wl_registry_add_listener(reg, &reg_listener, NULL);
    wl_display_roundtrip(dpy);
    if (!mgr || !shm || !output)
    {
        fprintf(stderr, "wlcap: missing screencopy/shm/output\n");
        return 1;
    }
    uint32_t prev[GX * GY];
    int have_prev = 0;
    uint64_t end = now_ns() + (uint64_t)(seconds * 1e9);
    unsigned long frames = 0, failures = 0;
    while (now_ns() < end)
    {
        memset(&cur, 0, sizeof(cur));
        struct zwlr_screencopy_frame_v1 *frame =
                zwlr_screencopy_manager_v1_capture_output_region(mgr, 0, output, rx, ry, rw, rh);
        zwlr_screencopy_frame_v1_add_listener(frame, &frame_listener, NULL);
        while (!cur.failed && !(cur.have_buffer && (cur.done || zwlr_screencopy_frame_v1_get_version(frame) < 3)))
            if (wl_display_dispatch(dpy) < 0)
                return 1;
        if (cur.failed || make_buffer() < 0)
        {
            zwlr_screencopy_frame_v1_destroy(frame);
            if (++failures > 100)
                return 1;
            continue;
        }
        zwlr_screencopy_frame_v1_copy_with_damage(frame, buffer);
        while (!cur.ready && !cur.failed)
            if (wl_display_dispatch(dpy) < 0)
                return 1;
        uint64_t arrival = now_ns();
        if (cur.ready)
        {
            uint32_t pts[GX * GY];
            int changed = 0;
            for (int j = 0; j < GY; j++)
                for (int i = 0; i < GX; i++)
                {
                    uint32_t x = (uint32_t)((i + 0.5) * cur.width / GX), y = (uint32_t)((j + 0.5) * cur.height / GY);
                    uint32_t p = *(uint32_t *)((char *)data + (size_t)y * cur.stride + (size_t)x * 4) & 0xffffffu;
                    pts[j * GX + i] = p;
                    if (have_prev)
                    {
                        uint32_t q = prev[j * GX + i];
                        int d0 = abs((int)(p & 0xff) - (int)(q & 0xff));
                        int d1 = abs((int)((p >> 8) & 0xff) - (int)((q >> 8) & 0xff));
                        int d2 = abs((int)((p >> 16) & 0xff) - (int)((q >> 16) & 0xff));
                        if (d0 > 24 || d1 > 24 || d2 > 24)
                            changed++;
                    }
                }
            fprintf(log, "C %llu %d %d %llu\n", (unsigned long long)cur.ts, have_prev ? changed : -1, GX * GY,
                    (unsigned long long)arrival);
            memcpy(prev, pts, sizeof(prev));
            have_prev = 1;
            frames++;
        }
        else
            failures++;
        zwlr_screencopy_frame_v1_destroy(frame);
    }
    fprintf(stderr, "wlcap: %lu frames, %lu failures\n", frames, failures);
    fclose(log);
    return 0;
}
