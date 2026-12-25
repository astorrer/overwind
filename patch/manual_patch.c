/* PS135 experiment: choose the ISO, the shutter time or both for shots without the
 * flash. The camera works out whichever is left on AUTO. Sits on top of screen_patch.c,
 * which it includes to replace the top row and the flash switch's report. Built and
 * placed by manual_patch.py, which supplies every extern below. */

#define WITH_MANUAL
#include "screen_patch.c"

enum {
    ISO, TIME, BOTH,       /* What can be chosen */
    EACH = 7,              /* Values for each, with AUTO, as many as the flash menu has */
    UI_ISO = 0xF,          /* {sensor, ISO}. Stock always sends 0 = automatic */
    METERED = 0xDD0 / 4,   /* 64 bits: the exposure the scene needs, microseconds * ISO */
    PHOTO_TIME = 1, PHOTO_ISO = 2,
    SHORTEST = 60, LONGEST = 16666,  /* The camera's own limits for photos */
    LOWEST = 100, HIGHEST = 6400,
    LONG = 25, HELD = 100, /* Reads of a held button, 20 ms each: ours, and stock's hold */
};

/* The ISOs, then the shutter times. "ISO 100", "1/30", each list starting with AUTO. */
extern const char *const manual_labels[BOTH * EACH];
extern const u32 manual_times[EACH];  /* Microseconds. The first is not used */
/* All zero at every start: both on AUTO, and the menu on the ISO. */
extern u32 chosen[BOTH], showing;
extern volatile unsigned short wifi_reads;  /* Since Wi-Fi went down. 0 when it is up */

void change_setting(u32 index, u32 value);
void set_exposure(u32 item, const u32 *values);
void stock_exposure(const u32 *state, u32 *live, u32 *photo);
u32 divide(u32 a, u32 b);
void set_menu(u32 flash);
u32 menu_is_flash(void);
void draw_menu(void);
void redraw(void);
void stay_open(void);
u32 stock_close(void *window, u32 count, const u32 *values);

/* Stock only works out the photo's exposure again when the scene changes. The setting it
 * always sends, sent again, makes it do so now. */
static void apply(void)
{
    u32 values[2] = {0, 0};
    set_exposure(UI_ISO, values);
}

static u32 within(u32 value, u32 low, u32 high)
{
    return value < low ? low : value > high ? high : value;
}

/* Instead of the step that turns what the scene needs into a shutter time and ISO, for
 * the live picture and for the photo. The live picture stays stock's. The flash has its
 * own ISO, and its AUTO looks at the photo's shutter time. */
void exposure_hook(const u32 *state, u32 *live, u32 *photo)
{
    u32 iso = 50 << chosen[ISO], time = manual_times[chosen[TIME]];
    u32 need = state[METERED + 1] ? 0xFFFFFFFF : state[METERED];
    stock_exposure(state, live, photo);
    if (!(chosen[ISO] | chosen[TIME]) || flash_on())
        return;
    if (!chosen[TIME])
        time = within(divide(need, iso), SHORTEST, LONGEST);
    else if (!chosen[ISO])
        iso = within(divide(need, time), LOWEST, HIGHEST);
    photo[PHOTO_TIME] = time;
    photo[PHOTO_ISO] = iso;
}

/* Instead of the exposure setting's text. Stock gives this 40 bytes. */
void top_row(char *out)
{
    const char *from, *left = 0, *right = 0;
    u32 x = LEFT, start = RIGHT + 1, iso = setting(FLASH_ISO), ev = setting(EV);
    if (ev < 9 && *ev_labels[ev] != ' ')  /* Stock's text for 0 is a space */
        right = ev_labels[ev];
    if (flash_on()) {
        if (iso < EACH)
            left = flash_labels[iso];
    } else {
        if (chosen[ISO])
            left = manual_labels[chosen[ISO]];
        if (chosen[TIME]) {
            from = manual_labels[EACH + chosen[TIME]];
            if (left) {  /* Nothing is left for the exposure setting to change */
                left += 4;  /* No room for the word ISO */
                right = from;
            } else {
                left = from;
            }
        }
    }
    if (left)
        for (from = left; *from; from++) {
            *out++ = *from;
            x += width(*from);
        }
    if (right) {
        for (from = right; *from; from++)
            start -= width(*from);
        for (; x + 10 <= start; x += 10)
            *out++ = WIDE;
        for (; x < start; x++)
            *out++ = HAIR;
        for (from = right; *from; from++)
            *out++ = *from;
    }
    *out = 0;
}

/* The flash menu asks for its setting through these, to show it, counted from
 * flash_labels, */
u32 menu_label(u32 index)
{
    if (flash_on())
        return setting(index);
    return ((u32)manual_labels - (u32)flash_labels) / 4 + EACH * showing + chosen[showing];
}

/* to read it, */
u32 menu_get(u32 index)
{
    return flash_on() ? setting(index) : chosen[showing];
}

/* and to change it. */
void menu_set(u32 index, u32 value)
{
    if (flash_on()) {
        change_setting(index, value);
        return;
    }
    chosen[showing] = value;
    apply();
}

/* A double tap on Wi-Fi opens the menu, on the ISO. */
void menu_opens(u32 flash)
{
    showing = ISO;
    set_menu(flash);
}

/* Twice a second while the menu is open, before stock counts towards closing it, 2 to 2.5
 * seconds after the last tap. A hold takes stock 2 seconds, so here the menu waits for it,
 * and it counts as one sooner. */
void tick_hook(void)
{
    if (wifi_reads && menu_is_flash() && !flash_on()) {
        stay_open();
        if (wifi_reads >= LONG)
            wifi_reads = HELD;
    }
    redraw();
}

/* Holding Wi-Fi goes on to the shutter time. After that it closes the menu, as in stock. */
u32 hold_hook(void *window, u32 count, const u32 *values)
{
    if (!menu_is_flash() || flash_on() || showing == TIME)
        return stock_close(window, count, values);
    showing = TIME;
    draw_menu();
    return 1;
}
