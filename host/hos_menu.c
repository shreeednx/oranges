/* The settings menu's model: its tabs and rows, what is selected, and what each input does (F1 opens it, a gamepad's
   Home or Select + Start too). Modelled on Longshot's Insert menu (gpu/vk/vk_menu.cpp there), much smaller: two tabs, Graphics and Controls.
   hos_window.c hands it the keys, gamepad buttons and mouse while it is open (and the game gets no input); the Vulkan
   back end draws it at each present from a snapshot (hos_menu_view; host/vk/vk_menu.cpp) and hands back where things
   are (hos_menu_hits) for the mouse. HOS_CONTROL's MENU lines drive it too (a headless run's checks).
   Every change is saved at once (hos_options.c). A binding waits for its input (6 s, Esc cancels); an input that is
   another control's is moved only once the player says yes.
   Keyboard: arrows choose and change, Enter / Space select, Delete clears a binding, R resets a row, Q / E or Tab
   switch tabs, Esc / Backspace close. Gamepad: the D-pad or the left stick, the buttons bound to A (select), B (close),
   X (clear) and Y (reset), the shoulders switch tabs. Mouse: point and click, right click closes, the wheel scrolls.
   The Controller row (while a gamepad is connected) chooses which one is the Switch's controller: hos_window.c gives
   the list (hos_menu_pads) and reads the choice (hos_menu_controller). */
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "hos_menu.h"
#include "hos_options.h"

void hos_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
int64_t hos_now_ns(void);

/* SDL scancodes the menu answers to */
enum { K_E = 8, K_Q = 20, K_R = 21, K_RETURN = 40, K_ESCAPE = 41, K_BACKSPACE = 42, K_TAB = 43, K_SPACE = 44,
       K_F1 = 58, K_F11 = 68, K_DELETE = 76, K_RIGHT = 79, K_LEFT = 80, K_DOWN = 81, K_UP = 82, K_KP_ENTER = 88 };
/* gamepad inputs (SDL_GamepadButton) */
enum { P_SOUTH, P_EAST, P_WEST, P_NORTH, P_GUIDE = 5, P_LSHOULDER = 9, P_RSHOULDER, P_DUP, P_DDOWN, P_DLEFT, P_DRIGHT };

#define CAPTURE_NS 6000000000LL
#define MESSAGE_NS 4000000000LL

/* ---- the settings ------------------------------------------------------------------------------------------------- */
enum { TAB_GRAPHICS, TAB_CONTROLS, NTABS };
static const char *const tab_names[NTABS] = {"Graphics", "Controls"};
static const char *const mode_names[] = {"Docked (1920x1080)", "Handheld (1280x720)"};
static const char *const filter_names[] = {"Smooth", "Sharp", "Sharp, whole steps", "FSR 1"};
static const struct {
    int tab;
    const char *key, *label, *help;
    int lo, hi, step, def;
    const char *off;            /* (the text for lo, when it is "Off") */
    const char *unit;           /* ("%", or NULL: Off / On) */
    const char *const *names;   /* (else a name for each value from lo) */
    const char *env;            /* (an environment variable that sets it for the run, unsaved) */
} settings_def[HOS_SET_N] = {
    [HOS_SET_CONSOLE_MODE] = {TAB_GRAPHICS, "console_mode", "Console mode",
                              "What the game is told the Switch is: docked, where it renders at 1920x1080, or handheld, "
                              "at 1280x720 (lighter on the GPU). The game is told at once, as when the console leaves "
                              "or enters its dock.", 0, 1, 1, 0, NULL, NULL, mode_names, "HOS_HANDHELD"},
    [HOS_SET_FULLSCREEN] = {TAB_GRAPHICS, "fullscreen", "Full screen",
                            "The window fills the screen (F11 too).", 0, 1, 1, 0, NULL, NULL, NULL, NULL},
    [HOS_SET_VSYNC] = {TAB_GRAPHICS, "vsync", "V-Sync",
                       "On: each picture waits for the display's refresh (no tearing, a frame more of latency). Off: "
                       "it is shown as soon as it is ready. The game paces itself at 30 fps either way.", 0, 1, 1, 0,
                       NULL, NULL, NULL, "HOS_VSYNC"},
    [HOS_SET_FILTER] = {TAB_GRAPHICS, "scaling_filter", "Scaling",
                        "How the picture is scaled to the window. Smooth: filtered. Sharp: the nearest pixel. Sharp, "
                        "whole steps: the nearest pixel, at the largest whole multiple that fits (a border around it). "
                        "FSR 1: AMD's edge-aware upscaler and sharpener, for a window larger than the picture (else "
                        "as Smooth).", 0, 3, 1, 0, NULL, NULL, filter_names, NULL},
    [HOS_SET_SHARPNESS] = {TAB_GRAPHICS, "fsr_sharpness", "Sharpness",
                           "How much FSR 1 sharpens the upscaled picture (its RCAS pass). Off: not at all.", 0, 100,
                           10, 80, "Off", "%", NULL, NULL},
    [HOS_SET_SHOW_FPS] = {TAB_GRAPHICS, "show_fps", "Show FPS",
                          "On: the frames shown per second, in the picture's top left corner (the game runs at 30).",
                          0, 1, 1, 0, NULL, NULL, NULL, "HOS_SHOW_FPS"},
    [HOS_SET_DEAD_ZONE] = {TAB_CONTROLS, "stick_dead_zone", "Stick dead zone",
                           "How far a gamepad's stick moves before the game sees it. Raise it if the player walks by "
                           "itself; lower it for finer steps.", 0, 30, 5, 10, NULL, "%", NULL, NULL},
    [HOS_SET_VIBRATION] = {TAB_CONTROLS, "vibration", "Vibration",
                           "How strongly the gamepad rumbles when the game asks it to. Off: never.", 0, 100, 25, 100,
                           "Off", "%", NULL, NULL},
    [HOS_SET_MOUSE_TOUCH] = {TAB_CONTROLS, "mouse_touch", "Mouse as touch screen",
                             "On: the mouse's left button is a finger on the touch screen, where the game reads touch. "
                             "The mouse is also the console's USB mouse, either way.", 0, 1, 1, 1, NULL, NULL, NULL,
                             NULL},
};
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static int settings[HOS_SET_N];
static int settings_loaded;

static void settings_load(void) {
    if (settings_loaded) return;
    settings_loaded = 1;
    for (int i = 0; i < HOS_SET_N; i++) {
        int v = hos_option_int(settings_def[i].key, settings_def[i].def);
        const char *e = settings_def[i].env ? getenv(settings_def[i].env) : NULL;
        if (e && *e) v = atoi(e);
        if (v < settings_def[i].lo) v = settings_def[i].lo;
        if (v > settings_def[i].hi) v = settings_def[i].hi;
        __atomic_store_n(&settings[i], v, __ATOMIC_RELAXED);
    }
}
int hos_setting(int id) {
    if (id < 0 || id >= HOS_SET_N) return 0;
    if (!__atomic_load_n(&settings_loaded, __ATOMIC_ACQUIRE)) hos_menu_load();
    return __atomic_load_n(&settings[id], __ATOMIC_RELAXED);
}
static void rows_changed(void);
static void setting_put(int id, int v) {
    if (v < settings_def[id].lo) v = settings_def[id].lo;
    if (v > settings_def[id].hi) v = settings_def[id].hi;
    const int was = settings[id];
    __atomic_store_n(&settings[id], v, __ATOMIC_RELAXED);
    if (id == HOS_SET_FILTER && (was == HOS_FILTER_FSR) != (v == HOS_FILTER_FSR)) rows_changed();   /* (Sharpness) */
    if (v == settings_def[id].def) {
        hos_option_unset(settings_def[id].key);
    } else {
        char s[16];
        snprintf(s, sizeof s, "%d", v);
        hos_option_set(settings_def[id].key, s);
    }
}
void hos_setting_set(int id, int v) {
    if (id < 0 || id >= HOS_SET_N) return;
    if (!__atomic_load_n(&settings_loaded, __ATOMIC_ACQUIRE)) hos_menu_load();
    pthread_mutex_lock(&lock);
    setting_put(id, v);
    pthread_mutex_unlock(&lock);
}
static void setting_text(int id, char *out, size_t size) {
    const int v = settings[id];
    if (settings_def[id].names) snprintf(out, size, "%s", settings_def[id].names[v - settings_def[id].lo]);
    else if (settings_def[id].off && v == settings_def[id].lo) snprintf(out, size, "%s", settings_def[id].off);
    else if (!settings_def[id].unit) snprintf(out, size, "%s", v ? "On" : "Off");
    else snprintf(out, size, "%d%s", v, settings_def[id].unit);
}

/* ---- the rows ------------------------------------------------------------------------------------------------------ */
typedef struct { int kind, id; } Row;   /* (id: a setting, an action, or a control) */
enum { ACT_RESET_ALL };
static Row rows[HOS_MENU_ROWS];
static int nrows;
static int npads, pad_in_use = -1;
static struct { char name[64], key[40]; } pads[HOS_MENU_PADS];
static char controller_key[40], controller_name[64];
static int controller_gen;
static int tab;
static void build_rows(void) {   /* (the tab's) */
    nrows = 0;
    if (npads && tab == TAB_CONTROLS) rows[nrows++] = (Row){HOS_ROW_CONTROLLER, 0};
    for (int i = 0; i < HOS_SET_N; i++)
        if (settings_def[i].tab == tab && (i != HOS_SET_SHARPNESS || settings[HOS_SET_FILTER] == HOS_FILTER_FSR))
            rows[nrows++] = (Row){HOS_ROW_SETTING, i};
    if (tab != TAB_CONTROLS) return;
    rows[nrows++] = (Row){HOS_ROW_ACTION, ACT_RESET_ALL};
    rows[nrows++] = (Row){HOS_ROW_HEADING, 0};
    for (int c = 0; c < HOS_CTL_N; c++) rows[nrows++] = (Row){HOS_ROW_BINDING, c};
}

/* ---- the state (under lock) ------------------------------------------------------------------------------------------ */
static int open_;   /* (read without the lock: hos_menu_is_open) */
static int opened;  /* (ever: until then the selection is the first row, whatever rows come) */
static int sel, col, pad_last;
/* the rows again, when one comes or goes (Sharpness with the FSR 1 filter): the same row stays selected */
static void rows_changed(void) {
    if (!nrows) return;
    const Row was = sel >= 0 && sel < nrows ? rows[sel] : (Row){HOS_ROW_SETTING, 0};
    build_rows();
    sel = 0;
    for (int i = 0; i < nrows; i++)
        if (rows[i].kind == was.kind && rows[i].id == was.id) sel = i;
}
static int mode = HOS_MENU_NORMAL;
static int64_t capture_end;
enum { Q_CONFLICT, Q_RESET_ALL };
static struct { int what, ctl, slot, input, other_ctl, other_slot, yes; } q;
static char message[160];
static int64_t message_end;
static HosMenuHit hits[256];
static int nhits;
static float mouse_x = -1, mouse_y = -1;

void hos_menu_load(void) {
    pthread_mutex_lock(&lock);
    settings_load();
    if (!hos_option("controller", controller_key, sizeof controller_key)) controller_key[0] = 0;
    if (!hos_option("controller_name", controller_name, sizeof controller_name)) controller_name[0] = 0;
    if (!nrows) build_rows();
    pthread_mutex_unlock(&lock);
    hos_controls_load();
}
/* ---- the Controller row: Auto, then each connected gamepad (and the chosen one when it is not connected) ---------- */
static int controller_choice(void) {   /* (the row's position: 0 Auto, 1.. a pad, npads + 1 the chosen one away) */
    if (!controller_key[0]) return 0;
    for (int i = 0; i < npads; i++)
        if (!strcmp(pads[i].key, controller_key)) return i + 1;
    return npads + 1;
}
static void controller_step(int d) {
    const int away = controller_key[0] && controller_choice() == npads + 1, n = npads + 1 + away;
    const int c = ((controller_choice() + d) % n + n) % n;
    if (c == 0) {
        controller_key[0] = controller_name[0] = 0;
        hos_option_unset("controller");
        hos_option_unset("controller_name");
    } else if (c <= npads) {
        snprintf(controller_key, sizeof controller_key, "%s", pads[c - 1].key);
        snprintf(controller_name, sizeof controller_name, "%s", pads[c - 1].name);
        hos_option_set("controller", controller_key);
        hos_option_set("controller_name", controller_name);
    }   /* (else the chosen one that is away: kept as it is) */
    __atomic_add_fetch(&controller_gen, 1, __ATOMIC_RELEASE);
}
void hos_menu_pads(int n, const char names[][64], const char keys[][40], int in_use) {
    pthread_mutex_lock(&lock);
    const int had = npads;
    const Row was = nrows && sel >= 0 && sel < nrows ? rows[sel] : (Row){HOS_ROW_SETTING, 0};
    npads = n < 0 ? 0 : n > HOS_MENU_PADS ? HOS_MENU_PADS : n;
    for (int i = 0; i < npads; i++) {
        snprintf(pads[i].name, sizeof pads[i].name, "%s", names[i]);
        snprintf(pads[i].key, sizeof pads[i].key, "%s", keys[i]);
    }
    pad_in_use = in_use;
    if (!had != !npads && tab == TAB_CONTROLS) {   /* (the Controller row comes or goes: the same row stays selected) */
        build_rows();
        sel = 0;
        for (int i = 0; i < nrows && opened; i++)
            if (rows[i].kind == was.kind && rows[i].id == was.id) sel = i;
        if (rows[sel].kind == HOS_ROW_HEADING) sel = 0;
    }
    pthread_mutex_unlock(&lock);
}
int hos_menu_controller(char *key, size_t size) {
    pthread_mutex_lock(&lock);
    if (size) snprintf(key, size, "%s", controller_key);
    pthread_mutex_unlock(&lock);
    return __atomic_load_n(&controller_gen, __ATOMIC_ACQUIRE);
}

int hos_menu_is_open(void) { return __atomic_load_n(&open_, __ATOMIC_ACQUIRE); }
int hos_menu_capturing(void) {
    pthread_mutex_lock(&lock);
    if (mode == HOS_MENU_CAPTURE && hos_now_ns() > capture_end) mode = HOS_MENU_NORMAL;
    const int c = open_ && mode == HOS_MENU_CAPTURE;
    pthread_mutex_unlock(&lock);
    return c;
}

static void say(const char *fmt, const char *a, const char *b, const char *c) {
    snprintf(message, sizeof message, fmt, a, b, c);
    message_end = hos_now_ns() + MESSAGE_NS;
}

static int selectable(int r) { return r >= 0 && r < nrows && rows[r].kind != HOS_ROW_HEADING; }
static void move_sel(int d) {
    int r = sel;
    do r += d;
    while (r >= 0 && r < nrows && !selectable(r));
    if (selectable(r)) sel = r;
}

/* an input for the selected binding's cell, once it is no other control's (or the player said so) */
static void bind_now(int ctl, int slot, int input) {
    hos_bind(ctl, slot, input);
    capture_end = 0;
    mode = HOS_MENU_NORMAL;
}
static void captured(int pad, int input) {
    const int ctl = rows[sel].id, slot = col;
    int other, other_slot;
    if (hos_binding_owner(pad, input, ctl, &other, &other_slot)) {
        q.what = Q_CONFLICT, q.ctl = ctl, q.slot = slot, q.input = input, q.other_ctl = other;
        q.other_slot = other_slot, q.yes = 0;
        mode = HOS_MENU_CONFIRM;
        return;
    }
    bind_now(ctl, slot, input);
}
static void answer(int yes) {
    mode = HOS_MENU_NORMAL;
    if (!yes) return;
    if (q.what == Q_RESET_ALL) {
        hos_bindings_reset_all();
        say("%s%s%s", "Every binding is back to its default.", "", "");
        return;
    }
    char name[64], n[96];
    if (q.slot == HOS_BIND_KEYS) snprintf(n, sizeof n, "The gamepad's %s", hos_pad_name(q.input));
    else snprintf(n, sizeof n, "%s", hos_key_name(q.input, name, sizeof name));
    hos_bind(q.other_ctl, q.other_slot, q.slot == HOS_BIND_KEYS ? -1 : 0);
    hos_bind(q.ctl, q.slot, q.input);
    say("%s is now %s's (no longer %s's).", n, hos_control_name(q.ctl), hos_control_name(q.other_ctl));
}

static void set_open(int o) {
    if (o == open_) return;
    if (o && !nrows) build_rows();
    if (o && !selectable(sel)) sel = 0;
    mode = HOS_MENU_NORMAL;
    opened |= o;
    __atomic_store_n(&open_, o, __ATOMIC_RELEASE);
    hos_log("menu: %s", o ? "open" : "closed");
}

static void set_tab(int t) {
    if (t == tab || t < 0 || t >= NTABS) return;
    tab = t, sel = col = 0;
    build_rows();
    if (!selectable(sel)) move_sel(1);
}

static void action_locked(int a) {
    if (a == HOS_MENU_TOGGLE) {
        set_open(!open_);
        return;
    }
    if (!open_) return;
    if (mode == HOS_MENU_CAPTURE) {   /* (waiting for an input: only Back cancels) */
        if (a == HOS_MENU_BACK) mode = HOS_MENU_NORMAL;
        return;
    }
    if (mode == HOS_MENU_CONFIRM) {
        if (a == HOS_MENU_LEFT || a == HOS_MENU_RIGHT || a == HOS_MENU_UP || a == HOS_MENU_DOWN) q.yes = !q.yes;
        else if (a == HOS_MENU_OK) answer(q.yes);
        else if (a == HOS_MENU_BACK) answer(0);
        return;
    }
    const Row *r = &rows[sel];
    switch (a) {
    case HOS_MENU_BACK: set_open(0); break;
    case HOS_MENU_UP: move_sel(-1); break;
    case HOS_MENU_DOWN: move_sel(1); break;
    case HOS_MENU_TAB_NEXT: set_tab((tab + 1) % NTABS); break;
    case HOS_MENU_TAB_PREV: set_tab((tab + NTABS - 1) % NTABS); break;
    case HOS_MENU_LEFT:
    case HOS_MENU_RIGHT: {
        const int d = a == HOS_MENU_RIGHT ? 1 : -1;
        if (r->kind == HOS_ROW_SETTING) setting_put(r->id, settings[r->id] + d * settings_def[r->id].step);
        else if (r->kind == HOS_ROW_CONTROLLER) controller_step(d);
        else if (r->kind == HOS_ROW_BINDING) col = col + d < 0 ? 0 : col + d > 2 ? 2 : col + d;
        break;
    }
    case HOS_MENU_OK:
        if (r->kind == HOS_ROW_CONTROLLER) {
            controller_step(1);
        } else if (r->kind == HOS_ROW_SETTING) {   /* (round from the top back to the bottom) */
            const int v = settings[r->id] + settings_def[r->id].step;
            setting_put(r->id, v > settings_def[r->id].hi ? settings_def[r->id].lo : v);
        } else if (r->kind == HOS_ROW_ACTION) {
            q.what = Q_RESET_ALL, q.yes = 0;
            mode = HOS_MENU_CONFIRM;
        } else if (r->kind == HOS_ROW_BINDING) {
            mode = HOS_MENU_CAPTURE;
            capture_end = hos_now_ns() + CAPTURE_NS;
        }
        break;
    case HOS_MENU_CLEAR:
        if (r->kind == HOS_ROW_BINDING) hos_bind(r->id, col, col == HOS_BIND_KEYS ? -1 : 0);
        break;
    case HOS_MENU_RESET:
        if (r->kind == HOS_ROW_BINDING) hos_binding_reset(r->id);
        else if (r->kind == HOS_ROW_SETTING) setting_put(r->id, settings_def[r->id].def);
        else if (r->kind == HOS_ROW_CONTROLLER) while (controller_choice() != 0) controller_step(1);
        break;
    }
}
void hos_menu_action(int a) {
    pthread_mutex_lock(&lock);
    if (!nrows) build_rows();
    action_locked(a);
    pthread_mutex_unlock(&lock);
}

void hos_menu_key(int sc, int shift, int repeat) {
    pthread_mutex_lock(&lock);
    pad_last = 0;
    if (open_ && mode == HOS_MENU_CAPTURE) {
        if (!repeat) {
            if (sc == K_ESCAPE) mode = HOS_MENU_NORMAL;
            else if (sc == K_F1 || sc == K_F11) say("%s is the menu's (F11: full screen).", sc == K_F1 ? "F1" : "F11", "", "");
            else if (col < HOS_BIND_KEYS) captured(0, sc);
        }
        pthread_mutex_unlock(&lock);
        return;
    }
    int a = -1;
    switch (sc) {
    case K_UP: a = HOS_MENU_UP; break;
    case K_DOWN: a = HOS_MENU_DOWN; break;
    case K_LEFT: a = HOS_MENU_LEFT; break;
    case K_RIGHT: a = HOS_MENU_RIGHT; break;
    case K_RETURN: case K_KP_ENTER: case K_SPACE: a = repeat ? -1 : HOS_MENU_OK; break;
    case K_ESCAPE: case K_BACKSPACE: a = repeat ? -1 : HOS_MENU_BACK; break;
    case K_DELETE: a = HOS_MENU_CLEAR; break;
    case K_R: a = repeat ? -1 : HOS_MENU_RESET; break;
    case K_Q: a = HOS_MENU_TAB_PREV; break;
    case K_E: a = HOS_MENU_TAB_NEXT; break;
    case K_TAB: a = shift ? HOS_MENU_TAB_PREV : HOS_MENU_TAB_NEXT; break;
    }
    if (a >= 0) action_locked(a);
    pthread_mutex_unlock(&lock);
}

void hos_menu_pad(int input, int repeat) {
    pthread_mutex_lock(&lock);
    pad_last = 1;
    if (open_ && mode == HOS_MENU_CAPTURE) {
        if (!repeat && col == HOS_BIND_KEYS && input != P_GUIDE) captured(1, input);
        pthread_mutex_unlock(&lock);
        return;
    }
    /* (A, B, X and Y: the buttons the Switch's are bound to, as the game answers to them; the bottom and the right
       button when those are not face buttons) */
    int ok = hos_control_pad(HOS_CTL_A), back = hos_control_pad(HOS_CTL_B);
    if (ok < P_SOUTH || ok > P_NORTH) ok = P_EAST;
    if (back < P_SOUTH || back > P_NORTH || back == ok) back = ok == P_SOUTH ? P_EAST : P_SOUTH;
    const int clear = hos_control_pad(HOS_CTL_X), reset = hos_control_pad(HOS_CTL_Y);
    int a = -1;
    if (input == P_DUP) a = HOS_MENU_UP;
    else if (input == P_DDOWN) a = HOS_MENU_DOWN;
    else if (input == P_DLEFT) a = HOS_MENU_LEFT;
    else if (input == P_DRIGHT) a = HOS_MENU_RIGHT;
    else if (repeat) a = -1;
    else if (input == ok) a = HOS_MENU_OK;
    else if (input == back) a = HOS_MENU_BACK;
    else if (input == clear) a = HOS_MENU_CLEAR;
    else if (input == reset) a = HOS_MENU_RESET;
    else if (input == P_LSHOULDER) a = HOS_MENU_TAB_PREV;
    else if (input == P_RSHOULDER) a = HOS_MENU_TAB_NEXT;
    if (a >= 0) action_locked(a);
    pthread_mutex_unlock(&lock);
}

void hos_menu_device(int pad) { __atomic_store_n(&pad_last, pad, __ATOMIC_RELAXED); }

void hos_menu_hits(const HosMenuHit *h, int n) {
    pthread_mutex_lock(&lock);
    nhits = n < (int)(sizeof hits / sizeof *hits) ? n : (int)(sizeof hits / sizeof *hits);
    memcpy(hits, h, (size_t)nhits * sizeof *hits);
    pthread_mutex_unlock(&lock);
}

static const HosMenuHit *hit_at(float x, float y) {
    for (int i = nhits - 1; i >= 0; i--)   /* (the last drawn is on top: a question over the rows) */
        if (x >= hits[i].x0 && x < hits[i].x1 && y >= hits[i].y0 && y < hits[i].y1) return &hits[i];
    return NULL;
}

void hos_menu_mouse(float x, float y, int left, int right, float wheel) {
    pthread_mutex_lock(&lock);
    if (!open_) {
        pthread_mutex_unlock(&lock);
        return;
    }
    const int moved = x != mouse_x || y != mouse_y;
    mouse_x = x, mouse_y = y;
    if (moved || left || right || wheel) pad_last = 0;
    const HosMenuHit *h = hit_at(x, y);
    if (mode == HOS_MENU_CAPTURE) {   /* (a click anywhere: never mind) */
        if (left || right) mode = HOS_MENU_NORMAL;
    } else if (mode == HOS_MENU_CONFIRM) {
        if (h && h->row == -2 && moved) q.yes = h->col == 1;
        if (left && h && h->row == -2) answer(h->col == 1);
        else if (right) answer(0);
    } else {
        if (h && h->row >= 0 && selectable(h->row) && (moved || left)) {
            sel = h->row;
            if (rows[sel].kind == HOS_ROW_BINDING && h->col >= 0) col = h->col;
        }
        if (left && h && h->row == -1) set_tab(h->col);
        if (left && h && h->row >= 0 && selectable(h->row)) {
            const Row *r = &rows[sel];
            if ((r->kind == HOS_ROW_SETTING || r->kind == HOS_ROW_CONTROLLER) && h->col >= 0)   /* (the value's left half lowers it, its right half raises it) */
                action_locked(x < (h->x0 + h->x1) / 2 ? HOS_MENU_LEFT : HOS_MENU_RIGHT);
            else if (r->kind != HOS_ROW_BINDING || h->col >= 0)
                action_locked(HOS_MENU_OK);
        }
        if (right) action_locked(HOS_MENU_BACK);
        for (int i = 0; i < (int)(wheel > 0 ? wheel : -wheel) && i < 10; i++) move_sel(wheel > 0 ? -1 : 1);
    }
    pthread_mutex_unlock(&lock);
}

/* ---- the snapshot to draw ------------------------------------------------------------------------------------------ */
static void binding_cells(int ctl, HosBinding b, char cell[3][40]) {
    (void)ctl;
    hos_key_name(b.key[0], cell[0], 40);
    hos_key_name(b.key[1], cell[1], 40);
    snprintf(cell[2], 40, "%s", hos_pad_name(b.pad));
}

void hos_menu_view(HosMenuView *v) {
    memset(v, 0, sizeof *v);
    pthread_mutex_lock(&lock);
    if (!nrows) build_rows();
    const int64_t now = hos_now_ns();
    if (mode == HOS_MENU_CAPTURE && now > capture_end) mode = HOS_MENU_NORMAL;
    v->open = open_;
    v->ntabs = NTABS, v->tab = tab;
    for (int i = 0; i < NTABS; i++) v->tabs[i] = tab_names[i];
    v->nrows = nrows, v->sel = sel, v->col = col, v->mode = mode, v->pad = pad_last, v->confirm_yes = q.yes;
    for (int i = 0; i < nrows; i++) {
        HosMenuRow *o = &v->rows[i];
        const Row *r = &rows[i];
        o->kind = r->kind;
        switch (r->kind) {
        case HOS_ROW_SETTING:
            snprintf(o->label, sizeof o->label, "%s", settings_def[r->id].label);
            setting_text(r->id, o->value, sizeof o->value);
            o->changed = settings[r->id] != settings_def[r->id].def;
            break;
        case HOS_ROW_ACTION: snprintf(o->label, sizeof o->label, "Reset all controls"); break;
        case HOS_ROW_CONTROLLER: {
            snprintf(o->label, sizeof o->label, "Controller");
            const int c = controller_choice();
            if (c == 0 && pad_in_use >= 0 && pad_in_use < npads)
                snprintf(o->value, sizeof o->value, "Auto: %s", pads[pad_in_use].name);
            else if (c == 0) snprintf(o->value, sizeof o->value, "Auto");
            else if (c <= npads) snprintf(o->value, sizeof o->value, "%s", pads[c - 1].name);
            else snprintf(o->value, sizeof o->value, "%s (not connected)", controller_name[0] ? controller_name : "a gamepad");
            o->changed = c != 0;
            break;
        }
        case HOS_ROW_HEADING: snprintf(o->label, sizeof o->label, "Switch input"); break;
        case HOS_ROW_BINDING: {
            const HosBinding b = hos_binding(r->id), d = hos_binding_default(r->id);
            snprintf(o->label, sizeof o->label, "%s", hos_control_name(r->id));
            binding_cells(r->id, b, o->cell);
            o->changed = memcmp(&b, &d, sizeof b) != 0;
            break;
        }
        }
    }
    const Row *r = &rows[sel];
    if (r->kind == HOS_ROW_CONTROLLER) {
        snprintf(v->help, sizeof v->help, "Which connected gamepad is the Switch's controller. Auto: Steam Input's, when "
                 "Steam gives one, else the first connected. A gamepad chosen here is used whenever it is connected (Auto "
                 "meanwhile). Select + Start on any gamepad opens this menu.");
    } else if (r->kind == HOS_ROW_SETTING) {
        snprintf(v->help, sizeof v->help, "%s", settings_def[r->id].help);
    } else if (r->kind == HOS_ROW_ACTION) {
        snprintf(v->help, sizeof v->help, "Every binding back to its default (the keyboard and gamepad map oranges "
                 "starts with). The settings above stay as they are.");
    } else if (r->kind == HOS_ROW_BINDING) {
        char d[3][40];
        binding_cells(r->id, hos_binding_default(r->id), d);
        snprintf(v->help, sizeof v->help, "The keys and the gamepad input that press the Switch's %s. Default: %s%s%s, %s.",
                 hos_control_name(r->id), d[0][0] ? d[0] : "no key", d[1][0] ? " or " : "", d[1],
                 d[2][0] ? d[2] : "no gamepad input");
    }
    if (mode == HOS_MENU_CONFIRM && q.what == Q_RESET_ALL) {
        snprintf(v->question, sizeof v->question, "Put every binding back to its default?");
    } else if (mode == HOS_MENU_CONFIRM) {
        char name[64], n[96];
        if (q.slot == HOS_BIND_KEYS) snprintf(n, sizeof n, "The gamepad's %s", hos_pad_name(q.input));
        else snprintf(n, sizeof n, "%s", hos_key_name(q.input, name, sizeof name));
        snprintf(v->question, sizeof v->question, "%s is already bound to %s. Take it from %s and bind it to %s?", n,
                 hos_control_name(q.other_ctl), hos_control_name(q.other_ctl), hos_control_name(q.ctl));
    }
    if (now < message_end) snprintf(v->message, sizeof v->message, "%s", message);
    if (mode == HOS_MENU_CAPTURE)
        snprintf(v->prompts, sizeof v->prompts, col == HOS_BIND_KEYS ? "Press the gamepad button for %s.   Esc: cancel"
                                                                    : "Press the key for %s.   Esc: cancel",
                 hos_control_name(r->id));
    else if (mode == HOS_MENU_CONFIRM)
        snprintf(v->prompts, sizeof v->prompts, pad_last ? "D-pad: choose   A: answer   B: no" : "Left / Right: choose   Enter: answer   Esc: no");
    else if (pad_last)
        snprintf(v->prompts, sizeof v->prompts, "%s",
                 r->kind == HOS_ROW_BINDING ? "D-pad: choose   A: change   X: clear   Y: default   B: close"
                 : r->kind == HOS_ROW_SETTING || r->kind == HOS_ROW_CONTROLLER ? "D-pad: choose and change   Y: default   B: close"
                                              : "D-pad: choose   A: select   B: close");
    else
        snprintf(v->prompts, sizeof v->prompts, "%s",
                 r->kind == HOS_ROW_BINDING ? "Arrows: choose   Enter: change   Delete: clear   R: default   Esc: close"
                 : r->kind == HOS_ROW_SETTING || r->kind == HOS_ROW_CONTROLLER ? "Arrows: choose and change   R: default   Esc: close"
                                              : "Arrows: choose   Enter: select   Esc: close");
    pthread_mutex_unlock(&lock);
}
