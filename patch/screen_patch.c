/* PS135 experiment: the photo screen's top row. The ISO a flash shot will use, only
 * while the flash is on, and the exposure setting, both in small characters.
 * Built and placed by screen_patch.py, which supplies every extern below. */

typedef unsigned int u32;

enum {
    EV = 5,
    FLASH_ISO = 0xE5,
    LEFT = 16,             /* Where the film name starts */
    RIGHT = 68,            /* A little before the RAW icon */
    WIDE = 'w',            /* Blank characters, 10 dots and 1 with the gap after them */
    HAIR = 'h',
    BATTERY = 0x80002000,  /* Stock draws the photo screen again for this event */
};

extern const char *const flash_labels[7], *const ev_labels[9];

u32 setting(u32 index);
u32 flash_on(void);        /* What stock asks when the shutter is pressed */
void post_event(u32 event, u32 count, ...);

/* First, so the serial debug commands that used this space do nothing. */
__attribute__((section(".text.0"), naked)) void debug_command(void)
{
    __asm__("mov r0, #0\n bx lr");
}

/* With the gap after it. */
static u32 width(char c)
{
    if (c == 'I' || c == ' ' || c == '.')
        return 2;
    if (c == '1' || c == 'T' || c == '+' || c == '-')
        return 4;
    return 5;
}

#ifdef WITH_MANUAL
static void apply(void);  /* In manual_patch.c, with its own top_row() */
#else
/* Instead of the exposure setting's text. Stock gives this 40 bytes. */
void top_row(char *out)
{
    const char *from;
    u32 x = LEFT, start = RIGHT + 1, iso = setting(FLASH_ISO), ev = setting(EV);
    if (iso < 7 && flash_on())
        for (from = flash_labels[iso]; *from; from++) {
            *out++ = *from;
            x += width(*from);
        }
    if (ev < 9 && *ev_labels[ev] != ' ') {  /* Stock's text for 0 is a space */
        for (from = ev_labels[ev]; *from; from++)
            start -= width(*from);
        for (; x + 10 <= start; x += 10)
            *out++ = WIDE;
        for (; x < start; x++)
            *out++ = HAIR;
        for (from = ev_labels[ev]; *from; from++)
            *out++ = *from;
    }
    *out = 0;
}
#endif

/* Instead of reporting that the flash switch moved. */
void flash_switch_hook(u32 event, u32 count, u32 first, u32 second)
{
    post_event(event, count, first, second);
#ifdef WITH_MANUAL
    apply();
#endif
    post_event(BATTERY, 0);
}
