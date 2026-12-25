/* The browser's way into liblzma: unpack and pack the camera's application in the
 * manufacturer's form of LZMA (1 MB dictionary, known size, no end marker). */

#include <stdlib.h>
#include <lzma.h>

#define EXPORT(name) __attribute__((export_name(#name))) name

enum { DICTIONARY = 0x100000 };

void *EXPORT(room)(size_t size) { return malloc(size); }

/* LZMA with its 13-byte header. Returns the unpacked size, or 0. */
size_t EXPORT(unpack)(const uint8_t *in, size_t size, uint8_t *out, size_t limit)
{
    lzma_stream stream = LZMA_STREAM_INIT;
    lzma_ret result;
    if (lzma_alone_decoder(&stream, UINT64_MAX) != LZMA_OK)
        return 0;
    stream.next_in = in;
    stream.avail_in = size;
    stream.next_out = out;
    stream.avail_out = limit;
    result = lzma_code(&stream, LZMA_FINISH);
    limit = stream.total_out;
    lzma_end(&stream);
    return result == LZMA_STREAM_END ? limit : 0;
}

/* Without the header. Returns the packed size, or 0. */
size_t EXPORT(pack)(const uint8_t *in, size_t size, uint8_t *out, size_t limit)
{
    lzma_options_lzma options;
    lzma_filter filters[] = {{LZMA_FILTER_LZMA1EXT, &options}, {LZMA_VLI_UNKNOWN, NULL}};
    size_t used = 0;
    if (lzma_lzma_preset(&options, 9 | LZMA_PRESET_EXTREME))
        return 0;
    options.dict_size = DICTIONARY;
    options.ext_flags = 0;
    lzma_set_ext_size(options, size);
    if (lzma_raw_buffer_encode(filters, NULL, in, size, out, &used, limit) != LZMA_OK)
        return 0;
    return used;
}
