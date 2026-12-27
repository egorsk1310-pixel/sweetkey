#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <conio.h>
#include <io.h>
#else
#include <sys/select.h>
#include <sys/wait.h>
#include <termios.h>
#include <unistd.h>
#endif
#include <math.h>
#include <time.h>

static void sk_fail(const char *message) {
    fflush(stdout);
    fprintf(stderr, "SweetKey: %s\n", message);
    exit(1);
}
/* Память строк пока не освобождается: это задача этапа с /memory */
static char *sk_new(size_t size) {
    char *p = malloc(size);
    if (!p) sk_fail("out of memory");
    return p;
}
static const char *sk_copy(const char *s) {
    return strcpy(sk_new(strlen(s) + 1), s);
}
static const char *sk_concat(const char *a, const char *b) {
    char *p = sk_new(strlen(a) + strlen(b) + 1);
    strcpy(p, a);
    return strcat(p, b);
}
static const char *sk_str_int(int64_t v) {
    char b[32];
    snprintf(b, sizeof b, "%lld", (long long)v);
    return sk_copy(b);
}
static const char *sk_str_uint(uint64_t v) {
    char b[32];
    snprintf(b, sizeof b, "%llu", (unsigned long long)v);
    return sk_copy(b);
}
static const char *sk_str_float(double v) {
    char b[64];
    snprintf(b, sizeof b, "%g", v);
    return sk_copy(b);
}
static int64_t sk_nonzero(int64_t v) {
    if (v == 0) sk_fail("division by zero");
    return v;
}
static void sk_fail_at(const char *message, int line) {
    fflush(stdout);
    fprintf(stderr, "SweetKey: строка %d: %s\n", line, message);
    exit(1);
}
static void *sk_ref(void *p, int line) {
    if (!p) sk_fail_at("обращение к none", line);
    return p;
}

/* ---------- Списки ---------- */
typedef struct {
    char *data;
    int64_t len, cap;
    size_t size;
} SkList;

static SkList *sk_list_new(size_t size) {
    SkList *l = (SkList *)sk_new(sizeof *l);
    l->data = NULL;
    l->len = l->cap = 0;
    l->size = size;
    return l;
}
static void sk_push(SkList *l, const void *item) {
    if (l->len == l->cap) {
        l->cap = l->cap ? l->cap * 2 : 8;
        l->data = realloc(l->data, l->cap * l->size);
        if (!l->data) sk_fail("out of memory");
    }
    memcpy(l->data + l->len * l->size, item, l->size);
    l->len++;
}
static int64_t sk_check(int64_t i, int64_t len, int line) {
    if (i < 0) i += len;
    if (i < 0 || i >= len) sk_fail_at("индекс вне границ", line);
    return i;
}
static void *sk_at(SkList *l, int64_t i, int line) {
    i = sk_check(i, l->len, line);
    return l->data + i * l->size;
}
static void *sk_pop(SkList *l, int line) {
    if (!l->len) sk_fail_at("pop из пустого списка", line);
    l->len--;
    return l->data + l->len * l->size;
}
static void sk_bounds(int64_t *a, int64_t *b, int64_t len) {
    if (*a < 0) *a += len;
    if (*b < 0) *b += len;
    if (*a < 0) *a = 0;
    if (*a > len) *a = len;
    if (*b > len) *b = len;
    if (*b < *a) *b = *a;
}
static SkList *sk_list_slice(SkList *l, int64_t a, int64_t b) {
    SkList *out = sk_list_new(l->size);
    sk_bounds(&a, &b, l->len);
    for (; a < b; a++) sk_push(out, l->data + a * l->size);
    return out;
}

/* ---------- Строки: UTF-8, индексы считаются в символах ---------- */
typedef struct {
    const char *s;
    int64_t bytes, chars, last_i, last_off;
} SkInfo;

/* Строки не меняются и не освобождаются, поэтому их длины можно запоминать */
static SkInfo *sk_info(const char *s) {
    static SkInfo cache[64], temporary;
    size_t head = 0;
    while (head < 64 && s[head]) head++;
    SkInfo *c = head < 64 ? &temporary : &cache[((uintptr_t)s >> 3) % 64];
    if (head < 64 || c->s != s) {
        int64_t bytes = 0, chars = 0;
        for (; s[bytes]; bytes++)
            if ((s[bytes] & 0xC0) != 0x80) chars++;
        c->s = s;
        c->bytes = bytes;
        c->chars = chars;
        c->last_i = c->last_off = 0;
    }
    return c;
}
static int64_t sk_len(const char *s) {
    return sk_info(s)->chars;
}
static int64_t sk_offset(const char *s, int64_t i) {
    SkInfo *c = sk_info(s);
    if (c->bytes == c->chars) return i;
    int64_t k = c->last_i, off = c->last_off;
    if (i < k / 2) k = off = 0;
    while (k < i) {
        off++;
        while ((s[off] & 0xC0) == 0x80) off++;
        k++;
    }
    while (k > i) {
        off--;
        while ((s[off] & 0xC0) == 0x80) off--;
        k--;
    }
    c->last_i = k;
    c->last_off = off;
    return off;
}
static const char *sk_str_slice(const char *s, int64_t a, int64_t b) {
    sk_bounds(&a, &b, sk_len(s));
    int64_t x = sk_offset(s, a), y = sk_offset(s, b);
    char *out = sk_new(y - x + 1);
    memcpy(out, s + x, y - x);
    out[y - x] = 0;
    return out;
}
static const char *sk_char_at(const char *s, int64_t i, int line) {
    static char ascii[128][2];
    i = sk_check(i, sk_len(s), line);
    unsigned char first = s[sk_offset(s, i)];
    if (first < 128) {
        ascii[first][0] = first;
        return ascii[first];
    }
    return sk_str_slice(s, i, i + 1);
}
static int64_t sk_ord(const char *s, int line) {
    if (sk_len(s) != 1) sk_fail_at("ord() принимает один символ", line);
    const unsigned char *u = (const unsigned char *)s;
    if (u[0] < 0x80) return u[0];
    int more = u[0] >= 0xF0 ? 3 : u[0] >= 0xE0 ? 2 : 1;
    int64_t code = u[0] & (0x3F >> more);
    for (int i = 1; i <= more; i++) code = (code << 6) | (u[i] & 0x3F);
    return code;
}
static const char *sk_chr(int64_t n, int line) {
    if (n <= 0 || n > 0x10FFFF) sk_fail_at("chr(): неверный код", line);
    char *p = sk_new(5);
    int more = n < 0x80 ? 0 : n < 0x800 ? 1 : n < 0x10000 ? 2 : 3;
    static const int lead[] = {0, 0xC0, 0xE0, 0xF0};
    p[0] = (char)(lead[more] | (n >> (6 * more)));
    for (int i = 1; i <= more; i++)
        p[i] = (char)(0x80 | ((n >> (6 * (more - i))) & 0x3F));
    p[more + 1] = 0;
    return p;
}
static const char *sk_join(const char *sep, SkList *l) {
    const char **items = (const char **)l->data;
    size_t total = 1, step = strlen(sep);
    for (int64_t i = 0; i < l->len; i++)
        total += strlen(items[i]) + (i ? step : 0);
    char *out = sk_new(total), *end = out;
    for (int64_t i = 0; i < l->len; i++) {
        if (i) { memcpy(end, sep, step); end += step; }
        size_t n = strlen(items[i]);
        memcpy(end, items[i], n);
        end += n;
    }
    *end = 0;
    return out;
}

/* ---------- Файлы и система ---------- */
static int sk_argc;
static char **sk_argv;

#ifdef _WIN32
/* Windows понимает русские имена только в UTF-16 */
static wchar_t *sk_wide(const char *s) {
    int n = MultiByteToWideChar(CP_UTF8, 0, s, -1, NULL, 0);
    wchar_t *w = (wchar_t *)sk_new(n * sizeof(wchar_t));
    MultiByteToWideChar(CP_UTF8, 0, s, -1, w, n);
    return w;
}
static const char *sk_utf8(const wchar_t *w) {
    int n = WideCharToMultiByte(CP_UTF8, 0, w, -1, NULL, 0, NULL, NULL);
    char *s = sk_new(n);
    WideCharToMultiByte(CP_UTF8, 0, w, -1, s, n, NULL, NULL);
    return s;
}
#endif
static FILE *sk_open(const char *path, const char *mode) {
#ifdef _WIN32
    return _wfopen(sk_wide(path), sk_wide(mode));
#else
    return fopen(path, mode);
#endif
}
static bool sk_exists(const char *path) {
    FILE *f = sk_open(path, "rb");
    if (f) fclose(f);
    return f != NULL;
}
static const char *sk_read(const char *path, int line) {
    FILE *f = sk_open(path, "rb");
    if (!f) sk_fail_at("не удалось открыть файл для чтения", line);
    size_t len = 0, cap = 4096, n;
    char *data = sk_new(cap);
    while ((n = fread(data + len, 1, cap - len - 1, f)) > 0) {
        len += n;
        if (len + 1 >= cap) {
            data = realloc(data, cap *= 2);
            if (!data) sk_fail("out of memory");
        }
    }
    if (ferror(f)) sk_fail_at("ошибка чтения файла", line);
    fclose(f);
    data[len] = 0;
    /* Убираем метку BOM и Windows-переводы строк */
    char *from = data, *to = data;
    if (len >= 3 && memcmp(data, "\xEF\xBB\xBF", 3) == 0) from += 3;
    for (; *from; from++)
        if (!(from[0] == '\r' && from[1] == '\n')) *to++ = *from;
    *to = 0;
    return data;
}
static void sk_write(const char *path, const char *text, int line) {
    FILE *f = sk_open(path, "wb");
    if (!f) sk_fail_at("не удалось открыть файл для записи", line);
    size_t len = strlen(text);
    bool ok = fwrite(text, 1, len, f) == len;
    if (fclose(f) != 0 || !ok) sk_fail_at("ошибка записи файла", line);
}
static SkList *sk_args(void) {
    SkList *list = sk_list_new(sizeof(const char *));
#ifdef _WIN32
    int count = 0;
    wchar_t **wide = CommandLineToArgvW(GetCommandLineW(), &count);
    for (int i = 1; wide && i < count; i++) {
        const char *arg = sk_utf8(wide[i]);
        sk_push(list, &arg);
    }
#else
    for (int i = 1; i < sk_argc; i++) {
        const char *arg = sk_argv[i];
        sk_push(list, &arg);
    }
#endif
    return list;
}
static int64_t sk_run(const char *command) {
    fflush(stdout);
#ifdef _WIN32
    return _wsystem(sk_wide(command));
#else
    int status = system(command);
    return status != -1 && WIFEXITED(status) ? WEXITSTATUS(status) : -1;
#endif
}

/* ---------- Математика ---------- */
static int64_t sk_abs(int64_t v) { return v < 0 ? -v : v; }
static int64_t sk_ipow(int64_t base, int64_t exp) {
    if (exp < 0) sk_fail("math.pow: negative exponent for int");
    int64_t result = 1;
    while (exp) {
        if (exp & 1) result *= base;
        base *= base;
        exp >>= 1;
    }
    return result;
}
static int64_t sk_isqrt(int64_t v) {
    if (v < 0) sk_fail("math.sqrt: negative number");
    int64_t r = (int64_t)sqrt((double)v);
    while (r > 0 && r > v / r) r--;
    while (r + 1 <= v / (r + 1)) r++;
    return r;
}
static int64_t sk_random(int64_t a, int64_t b) {
    static int seeded;
    if (!seeded) { srand((unsigned)time(NULL)); seeded = 1; }
    if (b < a) sk_fail("math.random: empty range");
    uint64_t r = 0;
    for (int i = 0; i < 5; i++) r = (r << 15) ^ (uint64_t)rand();
    return a + (int64_t)(r % ((uint64_t)(b - a) + 1));
}

/* ---------- VGA: имитация экрана в консоли ---------- */
static bool sk_screen(void) {
#ifdef _WIN32
    return _isatty(_fileno(stdout));
#else
    return isatty(1);
#endif
}
static void sk_vga_print(const char *s) { fputs(s, stdout); fflush(stdout); }
static void sk_vga_clear(void) { if (sk_screen()) sk_vga_print("\x1b[2J\x1b[H"); }
static void sk_vga_scroll(void) { if (sk_screen()) sk_vga_print("\x1b[S"); }
static void sk_vga_cursor(int64_t x, int64_t y) {
    if (sk_screen()) printf("\x1b[%d;%dH", (int)y + 1, (int)x + 1);
}
static void sk_vga_color(int64_t fg, int64_t bg) {
    static const int ansi[16] = {30, 34, 32, 36, 31, 35, 33, 37,
                                 90, 94, 92, 96, 91, 95, 93, 97};
    if (sk_screen()) printf("\x1b[%d;%dm", ansi[fg & 15], ansi[bg & 15] + 10);
}

/* ---------- Клавиатура ---------- */
static char sk_keys[512];
#ifndef _WIN32
static struct termios sk_saved;
static void sk_restore(void) { tcsetattr(0, TCSANOW, &sk_saved); }
#endif
static void sk_kb_init(void) {
#ifndef _WIN32
    static int ready;
    if (!ready && isatty(0)) {
        tcgetattr(0, &sk_saved);
        struct termios raw = sk_saved;
        raw.c_lflag &= ~(ICANON | ECHO);
        tcsetattr(0, TCSANOW, &raw);
        atexit(sk_restore);
        ready = 1;
    }
#endif
}
static void sk_add_key(const char *key) {
    if (strlen(sk_keys) + strlen(key) < sizeof sk_keys) strcat(sk_keys, key);
}
static void sk_kb_poll(bool block) {
    sk_kb_init();
#ifdef _WIN32
    if (_isatty(_fileno(stdin))) {
        while (_kbhit() || (block && !sk_keys[0])) {
            wint_t c = _getwch();
            if (c == 3) exit(0);                          /* Ctrl+C */
            if (c == 0 || c == 0xE0) { _getwch(); continue; } /* стрелки */
            if (c == L'\r') c = L'\n';
            wchar_t wide[2] = {(wchar_t)c, 0};
            sk_add_key(sk_utf8(wide));
        }
        return;
    }
#else
    if (isatty(0)) {
        fd_set set;
        struct timeval zero = {0, 0};
        FD_ZERO(&set);
        FD_SET(0, &set);
        if (select(1, &set, NULL, NULL, (block && !sk_keys[0]) ? NULL : &zero) > 0) {
            char buf[64];
            int n = (int)read(0, buf, sizeof buf - 1);
            if (n > 0) { buf[n] = 0; sk_add_key(buf); }
        }
        return;
    }
#endif
    /* Ввод из файла или канала: по одному символу, в конце выходим */
    if (sk_keys[0]) return;
    char key[8] = {0};
    int c = getchar(), n = 0;
    if (c == EOF) exit(0);
    key[n++] = (char)c;
    int more = c >= 0xF0 ? 3 : c >= 0xE0 ? 2 : c >= 0xC0 ? 1 : 0;
    while (more--) key[n++] = (char)getchar();
    sk_add_key(key);
}
static const char *sk_kb_take(void) {
    if (!sk_keys[0]) return "";
    int n = 1;
    while ((sk_keys[n] & 0xC0) == 0x80) n++;
    char *key = sk_new(n + 1);
    memcpy(key, sk_keys, n);
    key[n] = 0;
    memmove(sk_keys, sk_keys + n, strlen(sk_keys + n) + 1);
    return key;
}
static const char *sk_kb_read(void) { sk_kb_poll(false); return sk_kb_take(); }
static const char *sk_kb_wait(void) { sk_kb_poll(true); return sk_kb_take(); }
static const char *sk_kb_buffer(void) { sk_kb_poll(false); return sk_copy(sk_keys); }
static void sk_kb_flush(void) { sk_keys[0] = 0; }
static bool sk_kb_pressed(const char *name) {
    static const char *names[][2] = {{"Esc", "\x1b"}, {"Enter", "\n"},
        {"Space", " "}, {"Tab", "\t"}, {"Backspace", "\b"}};
    for (int i = 0; i < 5; i++)
        if (strcmp(name, names[i][0]) == 0) name = names[i][1];
    sk_kb_poll(false);
    return strstr(sk_keys, name) != NULL;
}
static void sk_hlt(void) {
    fflush(stdout);
#ifdef _WIN32
    Sleep(10);
#else
    usleep(10000);
#endif
}

/* ---------- Память: имитация поверх обычной кучи ---------- */
typedef struct SkBlock { struct SkBlock *next; uint64_t size; } SkBlock;
static SkBlock *sk_blocks;
static int64_t sk_used;
static int64_t sk_mem_available(void) { return 16777216 - sk_used; }
static uint64_t sk_mem_alloc(int64_t size, int line) {
    if (size <= 0) sk_fail_at("memory.alloc: неверный размер", line);
    SkBlock *b = calloc(1, sizeof *b + (size_t)size);
    if (!b) sk_fail_at("память закончилась", line);
    b->size = (uint64_t)size;
    b->next = sk_blocks;
    sk_blocks = b;
    sk_used += size;
    return (uint64_t)(uintptr_t)(b + 1);
}
static void sk_mem_free(uint64_t address, int line) {
    for (SkBlock **p = &sk_blocks; *p; p = &(*p)->next)
        if ((uint64_t)(uintptr_t)(*p + 1) == address) {
            SkBlock *b = *p;
            *p = b->next;
            sk_used -= (int64_t)b->size;
            free(b);
            return;
        }
    sk_fail_at("memory.free: этот адрес не выделялся", line);
}
static volatile uint8_t *sk_address(uint64_t address, int line) {
    for (SkBlock *b = sk_blocks; b; b = b->next) {
        uint64_t start = (uint64_t)(uintptr_t)(b + 1);
        if (address >= start && address - start < b->size)
            return (volatile uint8_t *)(uintptr_t)address;
    }
    sk_fail_at("адрес вне выделенной памяти (физические адреса доступны только в ядре)", line);
    return NULL;
}

/* ---------- Порты: имитация, COM1 (0x3F8) выводится на экран ---------- */
static uint32_t sk_ports[65536];
static void sk_out(uint16_t port, uint32_t value) {
    if (port == 0x3F8) { putchar((int)(value & 255)); fflush(stdout); }
    sk_ports[port] = value;
}
static uint8_t sk_inb(uint16_t port) { return (uint8_t)sk_ports[port]; }
static uint16_t sk_inw(uint16_t port) { return (uint16_t)sk_ports[port]; }
static uint32_t sk_inl(uint16_t port) { return sk_ports[port]; }
static void sk_outw(uint16_t port, uint16_t value) { sk_out(port, value); }
static void sk_outl(uint16_t port, uint32_t value) { sk_out(port, value); }

/* ---------- Документы: text.open и text.redaction ---------- */
typedef struct {
    const char *path;
    SkList *lines;
} SkDoc;

static void sk_doc_insert(SkDoc *d, int64_t at, const char *text) {
    for (;;) {
        const char *end = strchr(text, '\n');
        size_t n = end ? (size_t)(end - text) : strlen(text);
        char *line = sk_new(n + 1);
        memcpy(line, text, n);
        line[n] = 0;
        const char *item = line;
        sk_push(d->lines, &item);
        const char **items = (const char **)d->lines->data;
        for (int64_t i = d->lines->len - 1; i > at; i--) items[i] = items[i - 1];
        items[at++] = item;
        if (!end || !end[1]) return;
        text = end + 1;
    }
}
static void sk_doc_load(SkDoc *d, const char *text) {
    d->lines = sk_list_new(sizeof(const char *));
    if (*text) sk_doc_insert(d, 0, text);
}
static SkDoc *sk_doc(const char *path, bool must_exist, int line) {
    SkDoc *d = (SkDoc *)sk_new(sizeof *d);
    d->path = path;
    sk_doc_load(d, must_exist || sk_exists(path) ? sk_read(path, line) : "");
    return d;
}
static const char *sk_doc_text(SkDoc *d) {
    if (!d->lines->len) return "";
    return sk_concat(sk_join("\n", d->lines), "\n");
}
static void sk_doc_print(SkDoc *d, int64_t from, int64_t to) {
    for (int64_t i = from < 1 ? 1 : from; i <= to && i <= d->lines->len; i++)
        puts(((const char **)d->lines->data)[i - 1]);
}
static void sk_doc_add(SkDoc *d, const char *text, int64_t at) {
    if (at < 1 || at > d->lines->len + 1) at = d->lines->len + 1;
    sk_doc_insert(d, at - 1, text);
}
static void sk_doc_remove(SkDoc *d, int64_t from, int64_t to) {
    if (from < 1) from = 1;
    if (to > d->lines->len) to = d->lines->len;
    if (to < from) return;
    const char **items = (const char **)d->lines->data;
    memmove(items + from - 1, items + to, (d->lines->len - to) * sizeof *items);
    d->lines->len -= to - from + 1;
}
static void sk_doc_set(SkDoc *d, int64_t number, const char *text, int line) {
    if (number < 1 || number > d->lines->len)
        sk_fail_at("replace.line: нет такой строки", line);
    ((const char **)d->lines->data)[number - 1] = text;
}
static void sk_doc_replace(SkDoc *d, const char *old, const char *new_) {
    if (!*old) return;
    const char *text = sk_doc_text(d), *found, *out = "";
    while ((found = strstr(text, old))) {
        char *head = sk_new(found - text + 1);
        memcpy(head, text, found - text);
        head[found - text] = 0;
        out = sk_concat(sk_concat(out, head), new_);
        text = found + strlen(old);
    }
    sk_doc_load(d, sk_concat(out, text));
}
static void sk_doc_save(SkDoc *d, const char *path, int line) {
    sk_write(path, sk_doc_text(d), line);
}
static void sk_doc_delete(SkDoc *d, int line) {
#ifdef _WIN32
    if (_wremove(sk_wide(d->path))) sk_fail_at("не удалось удалить файл", line);
#else
    if (remove(d->path)) sk_fail_at("не удалось удалить файл", line);
#endif
}
static void sk_doc_rename(SkDoc *d, const char *path, int line) {
    if (sk_exists(path)) sk_fail_at("rename: такой файл уже есть", line);
#ifdef _WIN32
    if (_wrename(sk_wide(d->path), sk_wide(path)))
#else
    if (rename(d->path, path))
#endif
        sk_fail_at("не удалось переименовать файл", line);
    d->path = path;
}
static void sk_doc_ext(SkDoc *d, const char *ext, int line) {
    const char *dot = strrchr(d->path, '.'), *slash = strpbrk(d->path, "/\\");
    size_t n = dot && (!slash || dot > strrchr(d->path, *slash))
                   ? (size_t)(dot - d->path) : strlen(d->path);
    char *stem = sk_new(n + 1);
    memcpy(stem, d->path, n);
    stem[n] = 0;
    sk_doc_rename(d, sk_concat(stem, ext), line);
}
static int64_t sk_file_size(const char *path, int line) {
    FILE *f = sk_open(path, "rb");
    if (!f) sk_fail_at("нет такого файла", line);
    fseek(f, 0, SEEK_END);
    int64_t size = ftell(f);
    fclose(f);
    return size;
}
static void sk_create(const char *path, int line) {
    if (!sk_exists(path)) sk_write(path, "", line);
}

static void sk_setup(void) {
#ifdef _WIN32
    SetConsoleOutputCP(CP_UTF8);
    HANDLE out = GetStdHandle(STD_OUTPUT_HANDLE);
    DWORD mode;
    if (GetConsoleMode(out, &mode))
        SetConsoleMode(out, mode | 0x0004);   /* цвета и курсор */
#endif
}
static const char *sk_input(const char *prompt) {
    fputs(prompt, stdout);
    fflush(stdout);
#ifdef _WIN32
    /* Из консоли Windows русский текст надо читать как UTF-16 */
    HANDLE in = GetStdHandle(STD_INPUT_HANDLE);
    DWORD mode, count = 0;
    if (GetConsoleMode(in, &mode)) {
        static wchar_t wide[2048];
        if (!ReadConsoleW(in, wide, 2047, &count, NULL) || count == 0) exit(0);
        while (count && (wide[count - 1] == L'\n' || wide[count - 1] == L'\r'))
            count--;
        int size = WideCharToMultiByte(CP_UTF8, 0, wide, count, NULL, 0, NULL, NULL);
        char *text = sk_new(size + 1);
        WideCharToMultiByte(CP_UTF8, 0, wide, count, text, size, NULL, NULL);
        text[size] = 0;
        return text;
    }
#endif
    char line[4096];
    if (!fgets(line, sizeof line, stdin)) exit(0);
    line[strcspn(line, "\r\n")] = 0;
    return sk_copy(line);
}
static int64_t sk_to_int(const char *s) {
    char *end;
    long long v = strtoll(s, &end, 10);
    if (end == s || *end) sk_fail("int(): this is not a number");
    return v;
}
static double sk_to_float(const char *s) {
    char *end;
    double v = strtod(s, &end);
    if (end == s || *end) sk_fail("float(): this is not a number");
    return v;
}

