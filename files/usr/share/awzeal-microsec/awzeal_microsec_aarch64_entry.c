/*
 * awzeal_microsec_aarch64_entry.c — Zero-libc freestanding Linux aarch64 ELF entry
 *
 * Appended to the portable C99 core of awzeal_microsec.c (lines preceding
 * `#ifdef __wasm__`) during aarch64/arm64 awnix image builds so both x86_64
 * and aarch64 images ship a freestanding zero-libc static ELF binary from
 * the exact same canonical triage engine.
 *
 * Linux aarch64 syscall ABI (<asm-generic/unistd.h>):
 *   read          = 63
 *   write         = 64
 *   exit          = 93
 *   clock_gettime = 113
 *
 * Apache-2.0 — Aitherium / awnix
 */

struct timespec_raw {
    i64 tv_sec;
    i64 tv_nsec;
};

static i64 sys_read(int fd, void *buf, usize count) {
    register i64 x0 __asm__("x0") = (i64)fd;
    register i64 x1 __asm__("x1") = (i64)buf;
    register i64 x2 __asm__("x2") = (i64)count;
    register i64 x8 __asm__("x8") = 63;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x8) : "memory", "cc");
    return x0;
}

static i64 sys_write(int fd, const void *buf, usize count) {
    register i64 x0 __asm__("x0") = (i64)fd;
    register i64 x1 __asm__("x1") = (i64)buf;
    register i64 x2 __asm__("x2") = (i64)count;
    register i64 x8 __asm__("x8") = 64;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x8) : "memory", "cc");
    return x0;
}

static i64 sys_clock_gettime(int clk_id, struct timespec_raw *ts) {
    register i64 x0 __asm__("x0") = (i64)clk_id;
    register i64 x1 __asm__("x1") = (i64)ts;
    register i64 x8 __asm__("x8") = 113;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x1), "r"(x8) : "memory", "cc");
    return x0;
}

static __attribute__((noreturn)) void sys_exit(int code) {
    register i64 x0 __asm__("x0") = (i64)code;
    register i64 x8 __asm__("x8") = 93;
    __asm__ volatile("svc #0" : : "r"(x0), "r"(x8) : "memory");
    __builtin_unreachable();
}

static u64 now_us(void) {
    struct timespec_raw ts;
    ts.tv_sec = 0;
    ts.tv_nsec = 0;
    sys_clock_gettime(1 /* CLOCK_MONOTONIC */, &ts);
    return (u64)ts.tv_sec * 1000000ULL + (u64)(ts.tv_nsec / 1000LL);
}

#define ELF_IN_CAP  (256 * 1024)
#define ELF_OUT_CAP (4 * 1024)
static u8   g_elf_in[ELF_IN_CAP];
static char g_elf_out[ELF_OUT_CAP];

__attribute__((used, noinline, noreturn)) void elf_main(void) {
    u64 t0 = now_us();
    usize total = 0;
    while (total < ELF_IN_CAP) {
        i64 n = sys_read(0, g_elf_in + total, ELF_IN_CAP - total);
        if (n <= 0) break;
        total += (usize)n;
    }
    u64 t1 = now_us();
    u64 elapsed = (t1 >= t0) ? (t1 - t0) : 0;
    usize out_len = run_microsec_agent(g_elf_in, total, elapsed, g_elf_out, ELF_OUT_CAP);
    u64 t2 = now_us();
    if (t2 > t0 && out_len > 0 && elapsed == 0) {
        out_len = run_microsec_agent(g_elf_in, total, t2 - t0, g_elf_out, ELF_OUT_CAP);
    }
    usize written = 0;
    while (written < out_len) {
        i64 w = sys_write(1, g_elf_out + written, out_len - written);
        if (w <= 0) break;
        written += (usize)w;
    }
    sys_exit(0);
}

__asm__(
    ".text\n"
    ".global _start\n"
    ".type _start, %function\n"
    "_start:\n"
    "    mov x29, #0\n"
    "    mov x30, #0\n"
    "    bl elf_main\n"
    "    b .\n"
);
