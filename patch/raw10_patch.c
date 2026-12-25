/* PS135 experiment: keep the RAW10 frame behind each still and save it after the
 * JPEG. Stock pulls three frames, for the thumbnail, the screennail and the JPEG, but
 * reads the JPEG before the later two are developed, so it shows the first. Keep that
 * one, and use it for all three: there are only two RAW10 blocks, and pulling more
 * frames while holding one could run out. With RAW switched off, every one of those
 * calls goes to the stock function instead.
 * Built and placed by raw10_patch.py, which supplies every
 * extern below from the stock application. */

typedef unsigned int u32;
typedef unsigned long long u64;

/* One of two descriptor slots in the stock callback's own stack frame. The stock
 * code only uses them for a two-sensor option that this camera does not have. */
struct kept {
    u32 frame[36];
    u64 mark;
    u32 path;              /* The driver refuses a release without the real one */
};

enum {
    RAW8 = 0x41080000,
    RAW10 = 0x410A0000,
    FRAME = 0x90,
    CHUNK = 0x80000,       /* Checked for a closing photo mode between chunks */
    LARGEST = 0x1000000,
    SPACE = 0x1200000,     /* Free space to save a RAW and the film copy of the JPEG */
    ROOM = 0x1800000,      /* The same before the JPEG is saved */
    READ = 0x01,
    CREATE = 0x22,
    PENDING = 0x10000,     /* Unused bit in the JPEG writer's event flag */
    SWITCH = 0xA1,         /* One of the camera's saved settings that stock never uses */
    OFF = 0x4F574152,      /* Anything else is on, as after a settings reset */
    TAP = 2,               /* M was tapped, in the button reader's answer */
    TAP_READS = 3,         /* Stock reports a tap this many times */
    DOUBLE_TAP = 25,       /* Reads to wait for a second tap, as stock does for Wi-Fi */
    KEY_MODE = 0x11060104, /* The event for a tap on M */
    TAPPED_TWICE = 0x110601FF, /* Not a stock value: the stock handler ignores it */
};
#define MARK 0x4B4550542D574152ull

extern volatile u32 jpegs_queued, jpegs_written, photo_running, writer_running, writer_flag;
extern const char jpeg_path[0x4F];
#ifdef WITH_SWITCH
extern volatile u32 originals; /* Files in Original_Film, counted after each photo */
extern const char number_format[]; /* "%04d.JPG", the end of stock's own name for those */
int format(char *out, u32 size, const char *how, ...);
#endif

int sensor_get(u32 sensor, u32 property, u32 *value);
int raw_pull(u32 path, u32 *frame, int wait);
int raw_release(u32 path, u32 *frame);
int develop_stop(u32 path);
int jpeg_status(void);
void delay_ms(u32 ms);
int flag_set(u32 flag, u32 bits);
int flag_clear(u32 flag, u32 bits);
u32 flag_check(u32 flag, u32 bits);
char *map(u32 type, u32 physical, u32 size);
int unmap(char *address, u32 size);
int flush(char *address, u32 size);
u64 card_free(u32 drive, u32 what);
u32 file_open(const char *path, u32 flags);
int file_write(u32 file, const void *data, u32 *size, u32 flag, void *callback);
int file_close(u32 file);
int file_delete(const char *path);
int make_dir(const char *path);

#ifdef WITH_SWITCH
/* Zero at power-on. Spare entries of the main screen's picture list. */
extern volatile struct {
    u32 was, wait, report;
} taps;
extern volatile unsigned short photo_state;
u32 setting(u32 index);
void change_setting(u32 index, u32 value);
void save_settings(void);
void draw_screen(u32 page);
u32 read_buttons(void);
u32 camera_mode(void);
u32 special_mode(void);
u32 buttons_locked(void);
u32 starting_up(void);
u32 wifi_busy(void);
void post_event(u32 event, u32 count, u32 value);
int card_check(u32 question, u32 *photos_left);
int stock_key_mode(void *window, u32 count, u32 *values);
#endif

/* First, so the serial debug commands that used this space do nothing. */
__attribute__((section(".text.0"), naked)) void debug_command(void)
{
    __asm__("mov r0, #0\n bx lr");
}

int raw10_format(u32 sensor, u32 property, u32 *value)
{
    int result = sensor_get(sensor, property, value);
    if (*value == RAW8)
        *value = RAW10;
    return result;
}

#ifdef WITH_SWITCH
/* Which of the two pictures to draw on the main screen: 0 is the RAW icon, 1 is
 * empty. */
int raw_off(void)
{
    return setting(SWITCH) == OFF;
}

/* On the photo screen, ready for a button. The first two are what stock asks before
 * it looks for a double tap on Wi-Fi, the rest what the button handlers ask. In the
 * exposure menu the state differs, so M stays as quick as ever there. */
static int photo_screen(void)
{
    return camera_mode() == 2 && !special_mode() && (photo_state & ~0x200u) == 0x20 &&
           !buttons_locked() && !starting_up() && !wifi_busy();
}

/* Instead of the button reader, called every 20 ms or so. Changing the mode restarts
 * photo mode, which takes too long to see a second tap after it. So hold a tap on M
 * back until no second one can follow, then report it as stock would. */
u32 buttons_hook(void)
{
    u32 keys = read_buttons(), tap = keys & TAP, first = tap && !taps.was;
    taps.was = tap;
    if (first && taps.wait) {
        taps.wait = 0;
        if (photo_screen())
            post_event(KEY_MODE, 1, TAPPED_TWICE);
        else
            taps.report = TAP_READS;
    } else if (first && photo_screen()) {
        taps.wait = DOUBLE_TAP;
    } else if (first || (taps.wait && !--taps.wait)) {
        taps.report = TAP_READS;
    }
    if (!taps.report)
        return keys & ~TAP;
    taps.report--;
    return keys | TAP;
}

/* Instead of asking whether the card is full, when the shutter is pressed. 1 makes the
 * stock code show CARD FULL and take nothing. */
int card_full_hook(u32 question, u32 *photos_left)
{
    if (!raw_off() && card_free('A', 2) < ROOM)
        return 1;
    return card_check(question, photos_left);
}

/* Instead of the stock handler for M. Runs where stock saves its settings too. */
int key_mode_hook(void *window, u32 count, u32 *values)
{
    if (count != 1 || *values != TAPPED_TWICE)
        return stock_key_mode(window, count, values);
    change_setting(SWITCH, raw_off() ? 0 : OFF);
    save_settings();
    draw_screen(0);
    return 1;
}
#else
static int raw_off(void)
{
    return 0;
}
#endif

__attribute__((used)) static void drop(struct kept *kept)
{
    if (kept->mark != MARK)
        return;
    kept->mark = 0;
    raw_release(kept->path, kept->frame);
    flag_clear(writer_flag, PENDING);
}

/* Instead of releasing the first frame. */
__attribute__((used)) static int keep(u32 path, u32 *frame, struct kept *kept)
{
    drop(kept);
    if (raw_off())
        return raw_release(path, frame);
    for (int i = 0; i < FRAME / 4; i++)
        kept->frame[i] = frame[i];
    kept->path = path;
    kept->mark = MARK;
    flag_set(writer_flag, PENDING);
    return 0;
}

/* Instead of pulling the later frames: about as long as stock waits for each. Its
 * descriptor buffer still holds the first frame, so that one is developed again. */
__attribute__((used)) static int again(u32 path, u32 *frame, int wait,
                                      const struct kept *kept, u32 ms)
{
    if (kept->mark != MARK)
        return raw_pull(path, frame, wait);
    delay_ms(ms);
    return 0;
}

/* Instead of releasing the later frames. */
__attribute__((used)) static int release(u32 path, u32 *frame, const struct kept *kept)
{
    return kept->mark == MARK ? 0 : raw_release(path, frame);
}

static int put(u32 file, const char *data, u32 size)
{
    u32 done = size;
    return photo_running && !file_write(file, data, &done, 0, 0) && done == size;
}

/* A:\DCIM\...\NAME.JPG becomes A:\RAW\NAME.RAW. Returns where the last letter is. The
 * roll's own copy, in ._FILM, is numbered from 1 on each roll. Stock then numbers the
 * lasting copy in Original_Film by the files there, so give the RAW that number. Only the
 * JPEG writer task counts them, after making that copy and before it writes another JPEG. */
static char *raw_name(char *out)
{
    char *to = out;
    int film = 0;
    for (const char *from = jpeg_path; from < jpeg_path + 0x4F && *from; from++) {
        if (*from == '\\') {
            film = *out == '.';
            to = out;
        } else {
            *to++ = *from;
        }
    }
    to -= 4;
    if (to <= out || *to != '.')
        return 0;
#ifdef WITH_SWITCH
    if (film && to - out > 4)
        format(to - 4, 9, number_format, originals + 1);
#else
    (void)film;
#endif
    to[1] = 'R';
    to[2] = 'A';
    to[3] = 'W';
    to[4] = 0;
    return to + 3;
}

static void store(const struct kept *kept, const u32 *picture)
{
    char path[0x60];
    u32 size = kept->frame[18] * kept->frame[5]; /* Stride, height */
    if (size - 1 >= LARGEST)
        return;

    /* The JPEG goes first. Without a good one there is no RAW either. */
    for (int i = 0; jpegs_written != jpegs_queued; i++) {
        if (i == 500 || !photo_running)
            return;
        delay_ms(10);
    }
    if (jpeg_status() || card_free('A', 2) < SPACE)
        return;

    ((volatile u32 *)path)[0] = 'A' | ':' << 8 | '\\' << 16 | 'R' << 24;
    ((volatile u32 *)path)[1] = 'A' | 'W' << 8;
    make_dir(path);
    path[6] = '\\';
    char *last = raw_name(path + 7);
    if (!last)
        return;

    /* Never replace an older RAW: .RAW, then .RA1 to .RA9. */
    u32 file;
    for (char next = '1'; (file = file_open(path, READ)); next++) {
        file_close(file);
        if (next > '9')
            return;
        *last = next;
    }

    char *data = map(0, kept->frame[22], size);
    if (!data)
        return;
    flush(data, size);
    file = file_open(path, CREATE);
    if (file) {
        int good = 1;
        for (u32 at = 0; good && at < size; at += CHUNK)
            good = put(file, data + at, size - at < CHUNK ? size - at : CHUNK);
        /* Both descriptors, so the times of the RAW and the JPEG can be compared. */
        good = good && put(file, (const char *)kept->frame, FRAME) &&
               put(file, (const char *)picture, FRAME);
        if (file_close(file) || !good)
            file_delete(path);
    }
    unmap(data, size);
}

__attribute__((used)) static int save(u32 path, struct kept *kept, const u32 *picture)
{
    if (kept->mark == MARK)
        store(kept, picture);
    drop(kept);
    return develop_stop(path);
}

/* Runs in the JPEG writer task. "JPEG saved" unlocks the camera's buttons and starts
 * its archive copy, so hold it until the RAW is done. A shutter press in between
 * would be refused and leave the buttons locked. Another queued JPEG goes first. */
void saved_hook(u32 event, void *status, u32 unused, void (*tell)(u32, void *))
{
    for (int i = 0; i < 1500 && writer_running && jpegs_written == jpegs_queued &&
                    flag_check(writer_flag, PENDING); i++)
        delay_ms(10);
    tell(event, status);
}

/* The hooks find the stock callback's frame through its frame pointer. */
#define SLOT "#0x14c"

__attribute__((naked)) void keep_hook(void)
{
    __asm__("sub r2, r11, " SLOT "\n b keep");
}

__attribute__((naked)) void screennail_hook(void)
{
    __asm__("sub r3, r11, " SLOT "\n mov ip, #100\n b again_hook");
}

__attribute__((naked)) void main_hook(void)
{
    __asm__("sub r3, r11, " SLOT "\n mov ip, #33\n b again_hook");
}

__attribute__((naked, used)) static void again_hook(void)
{
    __asm__("push {ip, lr}\n bl again\n pop {ip, pc}");
}

__attribute__((naked)) void release_hook(void)
{
    __asm__("sub r2, r11, " SLOT "\n b release");
}

__attribute__((naked)) void save_hook(void)
{
    __asm__("sub r1, r11, " SLOT "\n ldr r2, [r11, #-0x478]\n b save");
}

/* Every way out of the callback ends here, including failed encodes. */
__attribute__((naked)) void leave_hook(void)
{
    __asm__("sub r0, r11, " SLOT "\n bl drop\n"
            "sub sp, r11, #0x28\n b leave_rest");
}
