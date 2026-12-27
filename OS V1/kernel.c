/* Библиотека SweetKey для ядра: без операционной системы и без libc
 * Совместима с shell_svg.swk (SweetKey OS Shell v0.5, Вариант А)
 */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

int main(int argc, char **argv);
static int sk_argc;
static char **sk_argv;

/* ============================================================
 * Порты ввода-вывода
 * ============================================================ */
#ifndef SK_TEST
static inline uint8_t sk_inb(uint16_t port) {
    uint8_t v;
    __asm__ volatile("inb %1, %0" : "=a"(v) : "Nd"(port));
    return v;
}
static inline void sk_out(uint16_t port, uint8_t v) {
    __asm__ volatile("outb %0, %1" : : "a"(v), "Nd"(port));
}
static inline uint16_t sk_inw(uint16_t port) {
    uint16_t v;
    __asm__ volatile("inw %1, %0" : "=a"(v) : "Nd"(port));
    return v;
}
static inline void sk_outw(uint16_t port, uint16_t v) {
    __asm__ volatile("outw %0, %1" : : "a"(v), "Nd"(port));
}
static inline uint32_t sk_inl(uint16_t port) {
    uint32_t v;
    __asm__ volatile("inl %1, %0" : "=a"(v) : "Nd"(port));
    return v;
}
static inline void sk_outl(uint16_t port, uint32_t v) {
    __asm__ volatile("outl %0, %1" : : "a"(v), "Nd"(port));
}
#else
uint8_t sk_inb(uint16_t port);
void sk_out(uint16_t port, uint8_t v);
static inline uint16_t sk_inw(uint16_t port) { return 0; }
static inline void sk_outw(uint16_t port, uint16_t v) {}
static inline uint32_t sk_inl(uint16_t port) { return 0; }
static inline void sk_outl(uint16_t port, uint32_t v) {}
#endif

/* ============================================================
 * Минимальная замена libc
 * ============================================================ */
void *memcpy(void *to, const void *from, size_t n) {
    char *d = to;
    const char *s = from;
    while (n--) *d++ = *s++;
    return to;
}
void *memmove(void *to, const void *from, size_t n) {
    char *d = to;
    const char *s = from;
    if (d < s) return memcpy(to, from, n);
    while (n--) d[n] = s[n];
    return to;
}
void *memset(void *to, int c, size_t n) {
    char *d = to;
    while (n--) *d++ = (char)c;
    return to;
}
size_t strlen(const char *s) {
    size_t n = 0;
    while (s[n]) n++;
    return n;
}
static int strcmp(const char *a, const char *b) {
    while (*a && *a == *b) a++, b++;
    return (unsigned char)*a - (unsigned char)*b;
}
static char *strcpy(char *to, const char *from) {
    memcpy(to, from, strlen(from) + 1);
    return to;
}
static char *strcat(char *to, const char *from) {
    strcpy(to + strlen(to), from);
    return to;
}
static char *strstr(const char *hay, const char *needle) {
    for (;; hay++) {
        size_t i = 0;
        while (needle[i] && hay[i] == needle[i]) i++;
        if (!needle[i]) return (char *)hay;
        if (!*hay) return NULL;
    }
}

/* Деление 64-битных чисел на 32-битном процессоре */
static uint64_t sk_divide(uint64_t a, uint64_t b, uint64_t *rest) {
    uint64_t q = 0, r = 0;
    for (int i = 63; i >= 0; i--) {
        r = (r << 1) | ((a >> i) & 1);
        if (r >= b) { r -= b; q |= (uint64_t)1 << i; }
    }
    if (rest) *rest = r;
    return q;
}
__attribute__((weak)) uint64_t __udivdi3(uint64_t a, uint64_t b) { return sk_divide(a, b, NULL); }
__attribute__((weak)) uint64_t __umoddi3(uint64_t a, uint64_t b) {
    uint64_t r;
    sk_divide(a, b, &r);
    return r;
}
__attribute__((weak)) int64_t __divdi3(int64_t a, int64_t b) {
    uint64_t q = sk_divide(a < 0 ? -(uint64_t)a : (uint64_t)a,
                           b < 0 ? -(uint64_t)b : (uint64_t)b, NULL);
    return (int64_t)((a < 0) != (b < 0) ? -q : q);
}
__attribute__((weak)) int64_t __moddi3(int64_t a, int64_t b) {
    uint64_t r;
    sk_divide(a < 0 ? -(uint64_t)a : (uint64_t)a,
              b < 0 ? -(uint64_t)b : (uint64_t)b, &r);
    return (int64_t)(a < 0 ? -r : r);
}

/* ============================================================
 * Экран: текстовый режим VGA, 80x25
 * ============================================================ */
#define SK_VGA ((volatile uint16_t *)0xB8000)
static int sk_col, sk_row;
static uint8_t sk_attr = 0x07;

static void sk_move_cursor(void) {
    uint16_t at = (uint16_t)(sk_row * 80 + sk_col);
    sk_out(0x3D4, 0x0F);
    sk_out(0x3D5, at & 255);
    sk_out(0x3D4, 0x0E);
    sk_out(0x3D5, at >> 8);
}
static void sk_blank(int from, int to) {
    for (int i = from; i < to; i++) SK_VGA[i] = (uint16_t)(sk_attr << 8 | ' ');
}
static void sk_vga_scroll(void) {
    for (int i = 0; i < 80 * 24; i++) SK_VGA[i] = SK_VGA[i + 80];
    sk_blank(80 * 24, 80 * 25);
}
static void sk_putc(char c) {
    unsigned char u = (unsigned char)c;
    if (c == '\n') {
        sk_col = 0;
        sk_row++;
    } else if (c == '\t') {
        sk_col = (sk_col + 8) & ~7;
    } else if (c == '\b') {
        if (sk_col > 0) sk_col--;
        else if (sk_row > 0) { sk_row--; sk_col = 79; }
        SK_VGA[sk_row * 80 + sk_col] = (uint16_t)(sk_attr << 8 | ' ');
    } else if ((u & 0xC0) != 0x80) {
        SK_VGA[sk_row * 80 + sk_col] = (uint16_t)(sk_attr << 8 | (u < 128 ? u : '?'));
        sk_col++;
    }
    if (sk_col >= 80) { sk_col = 0; sk_row++; }
    while (sk_row >= 25) { sk_vga_scroll(); sk_row--; }
}
static void sk_vga_print(const char *s) {
    while (*s) sk_putc(*s++);
    sk_move_cursor();
}
static int puts(const char *s) {
    sk_vga_print(s);
    sk_vga_print("\n");
    return 0;
}
static void sk_vga_clear(void) {
    sk_blank(0, 80 * 25);
    sk_col = sk_row = 0;
    sk_move_cursor();
}
static void sk_vga_cursor(int64_t x, int64_t y) {
    sk_col = x < 0 ? 0 : x > 79 ? 79 : (int)x;
    sk_row = y < 0 ? 0 : y > 24 ? 24 : (int)y;
    sk_move_cursor();
}
static void sk_vga_color(int64_t fg, int64_t bg) {
    sk_attr = (uint8_t)((bg & 15) << 4 | (fg & 15));
}

/* ============================================================
 * Ошибки и остановка
 * ============================================================ */
static void exit(int code) {
    (void)code;
#ifdef SK_TEST
    void sk_test_exit(void);
    sk_test_exit();
#endif
    for (;;) __asm__ volatile("cli; hlt");
}
static void sk_fail(const char *message) {
    sk_attr = 0x4F;
    sk_vga_print("\nSweetKey PANIC: ");
    sk_vga_print(message);
    exit(1);
}

/* ============================================================
 * Куча
 * ============================================================ */
typedef struct SkHeader { size_t size; struct SkHeader *next; } SkHeader;
static uint8_t sk_heap[8 * 1024 * 1024] __attribute__((aligned(16)));
static size_t sk_top;
static SkHeader *sk_free_list;
static int64_t sk_used;

static void *sk_kmalloc(size_t size) {
    size = (size + 15) & ~(size_t)15;
    for (SkHeader **p = &sk_free_list; *p; p = &(*p)->next)
        if ((*p)->size >= size) {
            SkHeader *h = *p;
            *p = h->next;
            sk_used += h->size;
            return (uint8_t *)h + 16;
        }
    if (size > sizeof sk_heap - 16 || sk_top > sizeof sk_heap - 16 - size) return NULL;
    SkHeader *h = (SkHeader *)(sk_heap + sk_top);
    sk_top += 16 + size;
    h->size = size;
    sk_used += size;
    return (uint8_t *)h + 16;
}
static void sk_kfree(void *p) {
    SkHeader *h = (SkHeader *)((uint8_t *)p - 16);
    sk_used -= h->size;
    h->next = sk_free_list;
    sk_free_list = h;
}
static void *realloc(void *old, size_t size) {
    void *p = sk_kmalloc(size);
    if (p && old) {
        size_t had = ((SkHeader *)((uint8_t *)old - 16))->size;
        memcpy(p, old, had < size ? had : size);
        sk_kfree(old);
    }
    return p;
}
static char *sk_new(size_t size) {
    char *p = sk_kmalloc(size);
    if (!p) sk_fail("out of memory");
    return p;
}
static const char *sk_copy(const char *s) { return strcpy(sk_new(strlen(s) + 1), s); }
static const char *sk_concat(const char *a, const char *b) {
    char *p = sk_new(strlen(a) + strlen(b) + 1);
    strcpy(p, a);
    return strcat(p, b);
}

/* ============================================================
 * Числа
 * ============================================================ */
static const char *sk_str_uint(uint64_t v) {
    char b[24], *p = b + 23;
    *p = 0;
    do { *--p = (char)('0' + v % 10); v /= 10; } while (v);
    return sk_copy(p);
}
static const char *sk_str_int(int64_t v) {
    return v < 0 ? sk_concat("-", sk_str_uint(-(uint64_t)v)) : sk_str_uint(v);
}
static int64_t sk_nonzero(int64_t v) {
    if (v == 0) sk_fail("division by zero");
    return v;
}
static int64_t sk_to_int(const char *s) {
    bool minus = *s == '-';
    if (minus) s++;
    uint64_t v = 0;
    if (!*s) sk_fail("int(): this is not a number");
    for (; *s; s++) {
        if (*s < '0' || *s > '9') sk_fail("int(): this is not a number");
        v = v * 10 + (uint64_t)(*s - '0');
    }
    return (int64_t)(minus ? -v : v);
}
static const char *sk_english(const char *message) {
    static const char *table[][2] = {
        {"индекс вне границ", "index out of range"},
        {"pop из пустого списка", "pop from an empty list"},
        {"ord() принимает один символ", "ord() needs one character"},
        {"chr(): неверный код", "chr(): bad code"}};
    for (int i = 0; i < 4; i++)
        if (strcmp(message, table[i][0]) == 0) return table[i][1];
    return message;
}
static void sk_fail_at(const char *message, int line) {
    message = sk_english(message);
    sk_attr = 0x4F;
    sk_vga_print("\nline ");
    sk_vga_print(sk_str_int(line));
    sk_fail(message);
}
static void *sk_ref(void *p, int line) {
    if (!p) sk_fail_at("none reference", line);
    return p;
}

/*@SHARED@*/

/* ============================================================
 * Математика (без libm)
 * ============================================================ */
static int64_t sk_abs(int64_t v) { return v < 0 ? -v : v; }
static int64_t sk_ipow(int64_t base, int64_t exp) {
    if (exp < 0) sk_fail("math.pow: negative exponent");
    int64_t result = 1;
    for (; exp; exp >>= 1, base *= base)
        if (exp & 1) result *= base;
    return result;
}
static int64_t sk_isqrt(int64_t v) {
    if (v < 0) sk_fail("math.sqrt: negative number");
    uint64_t r = 0, bit = (uint64_t)1 << 62, rest = v;
    while (bit > rest) bit >>= 2;
    for (; bit; bit >>= 2) {
        if (rest >= r + bit) { rest -= r + bit; r = (r >> 1) + bit; }
        else r >>= 1;
    }
    return (int64_t)r;
}
static int64_t sk_random(int64_t a, int64_t b) {
    static uint64_t state;
    if (b < a) sk_fail("math.random: empty range");
    if (!state) __asm__ volatile("rdtsc" : "=A"(state));
    state ^= state << 13;
    state ^= state >> 7;
    state ^= state << 17;
    return a + (int64_t)(state % ((uint64_t)(b - a) + 1));
}
static int64_t sk_max(int64_t a, int64_t b) { return a > b ? a : b; }
static int64_t sk_min(int64_t a, int64_t b) { return a < b ? a : b; }

/* ============================================================
 * Клавиатура PS/2, опросом
 * ============================================================ */
static char sk_keys[64];
static void sk_kb_init(void) {}
static void sk_kb_poll(bool block) {
    static const char plain[] = "\0\x1b" "1234567890-=\b\t" "qwertyuiop[]\n\0"
                                "asdfghjkl;'`\0\\" "zxcvbnm,./\0*\0 ";
    static const char upper[] = "\0\x1b" "!@#$%^&*()_+\b\t" "QWERTYUIOP{}\n\0"
                                "ASDFGHJKL:\"~\0|" "ZXCVBNM<>?\0*\0 ";
    static bool shift, extended;
    do {
        while (sk_inb(0x64) & 1) {
            uint8_t code = sk_inb(0x60);
            if (code == 0xE0) { extended = true; continue; }
            bool skip = extended;
            extended = false;
            uint8_t key = code & 0x7F;
            if (key == 0x2A || key == 0x36) { shift = !(code & 0x80); continue; }
            if (skip || (code & 0x80) || key >= sizeof plain - 1) continue;
            char c = shift ? upper[key] : plain[key];
            size_t n = strlen(sk_keys);
            if (c && n + 1 < sizeof sk_keys) { sk_keys[n] = c; sk_keys[n + 1] = 0; }
        }
    } while (block && !sk_keys[0]);
}
static const char *sk_kb_take(void) {
    static char one[128][2];
    unsigned char c = (unsigned char)sk_keys[0];
    if (!c) return "";
    memmove(sk_keys, sk_keys + 1, strlen(sk_keys));
    one[c][0] = (char)c;
    return one[c];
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
static const char *sk_input(const char *prompt) {
    char line[256];
    size_t n = 0;
    sk_vga_print(prompt);
    for (;;) {
        const char *key = sk_kb_wait();
        if (*key == '\n') break;
        if (*key == '\b') {
            if (n) { n--; sk_vga_print(key); }
        } else if (*key >= ' ' && n + 1 < sizeof line) {
            line[n++] = *key;
            sk_vga_print(key);
        }
    }
    sk_vga_print("\n");
    line[n] = 0;
    return sk_copy(line);
}
static void sk_hlt(void) { __asm__ volatile("pause"); }

/* ============================================================
 * Память
 * ============================================================ */
static uint64_t sk_mem_alloc(int64_t size, int line) {
    void *p = size > 0 && size <= (int64_t)sizeof sk_heap ? sk_kmalloc((size_t)size) : NULL;
    if (!p) sk_fail_at("memory.alloc failed", line);
    memset(p, 0, (size_t)size);
    return (uint64_t)(uintptr_t)p;
}
static void sk_mem_free(uint64_t address, int line) {
    if (address < (uintptr_t)sk_heap + 16 || address >= (uintptr_t)sk_heap + sk_top)
        sk_fail_at("memory.free: bad address", line);
    sk_kfree((void *)(uintptr_t)address);
}
static uint64_t sk_mem_alloc_page(int line) {
    return sk_mem_alloc(4096, line);
}
static void sk_mem_free_page(uint64_t address, int line) {
    sk_mem_free(address, line);
}
static int64_t sk_mem_available(void) { return (int64_t)sizeof sk_heap - sk_used; }
static int64_t sk_mem_used(void) { return sk_used; }
static void sk_mem_map(uint64_t phys, uint64_t virt, int64_t flags) {
    (void)phys; (void)virt; (void)flags;
}
static void sk_mem_unmap(uint64_t virt) { (void)virt; }
static volatile uint8_t *sk_address(uint64_t address, int line) {
    (void)line;
    return (volatile uint8_t *)(uintptr_t)address;
}

/* ============================================================
 * Файлы: заглушки (в ядре нет ФС)
 * ============================================================ */
static bool sk_exists(const char *path) { (void)path; return false; }
static const char *sk_read(const char *path, int line) {
    (void)path;
    sk_fail_at("text.read: no filesystem in kernel", line);
    return "";
}
static void sk_write(const char *path, const char *text, int line) {
    (void)path; (void)text;
    sk_fail_at("text.write: no filesystem in kernel", line);
}
static void sk_create(const char *path, int line) {
    (void)path;
    sk_fail_at("text.create: no filesystem in kernel", line);
}
static int64_t sk_file_size(const char *path, int line) {
    (void)path;
    sk_fail_at("text.info: no filesystem in kernel", line);
    return 0;
}

/* ============================================================
 * Система: args, run, exit
 * ============================================================ */
/* SkList уже определён в @SHARED@ — не дублируем typedef */
static SkList *sk_args(void) {
    /* В ядре нет аргументов командной строки */
    return sk_list_new(sizeof(const char *));
}
static int64_t sk_run(const char *command) {
    (void)command;
    return -1;  /* нет процессов */
}
static void sk_sys_exit(int64_t code) {
    exit((int)code);
}

/* ============================================================
 * Ввод: обёртки для shell_svg.swk
 * ============================================================ */
static int64_t sk_input_int(const char *prompt) {
    return sk_to_int(sk_input(prompt));
}
static const char *sk_input_char(const char *prompt) {
    const char *s = sk_input(prompt);
    return s[0] ? sk_copy((char[]){s[0], 0}) : "";
}

/* ============================================================
 * Запуск и Multiboot
 * ============================================================ */
static void sk_setup(void) { sk_vga_clear(); }

void sk_kernel_start(void) {
    main(0, NULL);
    exit(0);
}
#ifndef SK_TEST
__asm__(".section .multiboot,\"a\"\n"
        ".align 4\n"
        ".long 0x1BADB002\n"
        ".long 0\n"
        ".long -0x1BADB002\n"
        ".section .text\n"
        ".global _start\n"
        "_start:\n"
        "  cli\n"
        "  mov $stack_top, %esp\n"
        "  cld\n"
        "  call sk_kernel_start\n"
        "1: hlt\n"
        "  jmp 1b\n"
        ".section .bss\n"
        ".align 16\n"
        ".skip 65536\n"
        "stack_top:\n"
        ".text\n");
#endif
