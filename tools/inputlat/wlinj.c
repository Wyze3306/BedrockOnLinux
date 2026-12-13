/* wlinj — timestamped pointer injection through a wlroots compositor.
 *
 *   wlinj                  on $WAYLAND_DISPLAY (never the desktop's own)
 *
 * The motions enter the compositor through zwlr_virtual_pointer_v1, so they
 * reach an Xwayland client and a native Wayland client (winewayland) by the
 * same road, which inj.c's XTest cannot do. Commands on stdin, as in inj.c:
 *   m DX DY                relative motion
 *   a X Y                  absolute motion (in a 1280x720 extent)
 *   b BTN                  click (1 left, 3 right)
 *   t N PERIOD_MS DX       train: N motions alternating +DX/-DX, PERIOD_MS + random(0..17) apart
 *   s MS                   sleep
 * Every injected motion prints "I <t_ns> <dx> <dy>" (CLOCK_MONOTONIC, taken just
 * before the request is flushed to the compositor).
 */
#define _GNU_SOURCE
#include <linux/input-event-codes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <wayland-client.h>
#include "wlr-virtual-pointer-unstable-v1-client-protocol.h"

static uint64_t now_ns(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

static uint32_t now_ms(void) { return (uint32_t)(now_ns() / 1000000ull); }

static void sleep_ms(double ms)
{
    struct timespec ts = {(time_t)(ms / 1000), (long)((ms - 1000 * (long)(ms / 1000)) * 1e6)};
    nanosleep(&ts, NULL);
}

static struct wl_display *dpy;
static struct wl_seat *seat;
static struct zwlr_virtual_pointer_manager_v1 *mgr;
static struct zwlr_virtual_pointer_v1 *ptr;

static void reg_global(void *data, struct wl_registry *reg, uint32_t name, const char *iface, uint32_t ver)
{
    (void)data;
    if (!strcmp(iface, wl_seat_interface.name) && !seat)
        seat = wl_registry_bind(reg, name, &wl_seat_interface, 1);
    else if (!strcmp(iface, zwlr_virtual_pointer_manager_v1_interface.name))
        mgr = wl_registry_bind(reg, name, &zwlr_virtual_pointer_manager_v1_interface, ver < 2 ? ver : 2);
}

static void reg_remove(void *data, struct wl_registry *reg, uint32_t name) { (void)data; (void)reg; (void)name; }
static const struct wl_registry_listener reg_listener = {reg_global, reg_remove};

static void motion(int dx, int dy)
{
    uint64_t t = now_ns();
    zwlr_virtual_pointer_v1_motion(ptr, (uint32_t)(t / 1000000ull), wl_fixed_from_int(dx), wl_fixed_from_int(dy));
    zwlr_virtual_pointer_v1_frame(ptr);
    wl_display_flush(dpy);
    printf("I %llu %d %d\n", (unsigned long long)t, dx, dy);
    fflush(stdout);
}

static void absmotion(int x, int y)
{
    zwlr_virtual_pointer_v1_motion_absolute(ptr, now_ms(), (uint32_t)x, (uint32_t)y, 1280, 720);
    zwlr_virtual_pointer_v1_frame(ptr);
    wl_display_flush(dpy);
}

static void button(int b)
{
    uint32_t code = b == 3 ? BTN_RIGHT : BTN_LEFT;
    zwlr_virtual_pointer_v1_button(ptr, now_ms(), code, WL_POINTER_BUTTON_STATE_PRESSED);
    zwlr_virtual_pointer_v1_frame(ptr);
    wl_display_flush(dpy);
    sleep_ms(80);
    zwlr_virtual_pointer_v1_button(ptr, now_ms(), code, WL_POINTER_BUTTON_STATE_RELEASED);
    zwlr_virtual_pointer_v1_frame(ptr);
    wl_display_flush(dpy);
}

int main(void)
{
    const char *name = getenv("WAYLAND_DISPLAY");
    if (!name || !*name)
    {
        fprintf(stderr, "wlinj: set WAYLAND_DISPLAY to the bench compositor\n");
        return 2;
    }
    dpy = wl_display_connect(NULL);
    if (!dpy)
    {
        fprintf(stderr, "wlinj: cannot connect to %s\n", name);
        return 1;
    }
    struct wl_registry *reg = wl_display_get_registry(dpy);
    wl_registry_add_listener(reg, &reg_listener, NULL);
    wl_display_roundtrip(dpy);
    if (!mgr)
    {
        fprintf(stderr, "wlinj: no zwlr_virtual_pointer_manager_v1\n");
        return 1;
    }
    ptr = zwlr_virtual_pointer_manager_v1_create_virtual_pointer(mgr, seat);
    wl_display_roundtrip(dpy);
    srand((unsigned)now_ns());
    char line[256];
    while (fgets(line, sizeof(line), stdin))
    {
        int a = 0, b = 0, c = 0;
        double ms = 0;
        if (sscanf(line, "m %d %d", &a, &b) == 2)
            motion(a, b);
        else if (sscanf(line, "a %d %d", &a, &b) == 2)
            absmotion(a, b);
        else if (sscanf(line, "b %d", &a) == 1)
            button(a);
        else if (sscanf(line, "t %d %lf %d", &a, &ms, &c) == 3)
        {
            for (int i = 0; i < a; i++)
            {
                motion(i % 2 ? -c : c, 0);
                sleep_ms(ms + rand() % 18);
                wl_display_dispatch_pending(dpy);
            }
        }
        else if (sscanf(line, "s %lf", &ms) == 1)
            sleep_ms(ms);
        wl_display_flush(dpy);
    }
    wl_display_roundtrip(dpy);
    return 0;
}
