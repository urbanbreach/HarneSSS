#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

// Test-only interposer: after the first close of HARNESS_SWAP_TARGET, rename
// HARNESS_SWAP_REPLACEMENT over it. A correct update keeps the first snapshot;
// an implementation that reopens the manifest installs the replacement.
static int (*real_open)(const char *, int, ...);
static int (*real_openat)(int, const char *, int, ...);
static int (*real_close)(int);
static int initialized;
static int watched_fd = -1;
static int swapped;
static const char *target;
static const char *replacement;

static void initialize(void) {
    if (initialized) {
        return;
    }
    initialized = 1;
    real_open = dlsym(RTLD_NEXT, "open");
    real_openat = dlsym(RTLD_NEXT, "openat");
    real_close = dlsym(RTLD_NEXT, "close");
    target = getenv("HARNESS_SWAP_TARGET");
    replacement = getenv("HARNESS_SWAP_REPLACEMENT");
    if (!real_open || !real_openat || !real_close) {
        static const char message[] = "extension swap interposer: dlsym failed\n";
        (void)write(STDERR_FILENO, message, sizeof(message) - 1);
        _exit(90);
    }
}

static mode_t read_mode(int flags, va_list args) {
    if ((flags & O_CREAT) != 0) {
        return (mode_t)va_arg(args, int);
    }
    return 0;
}

static void remember(int fd, const char *path) {
    if (fd >= 0 && !swapped && watched_fd < 0 && target && strcmp(path, target) == 0) {
        watched_fd = fd;
    }
}

int open(const char *path, int flags, ...) {
    initialize();
    va_list args;
    va_start(args, flags);
    mode_t mode = read_mode(flags, args);
    va_end(args);
    int fd = real_open(path, flags, mode);
    remember(fd, path);
    return fd;
}

int openat(int directory, const char *path, int flags, ...) {
    initialize();
    va_list args;
    va_start(args, flags);
    mode_t mode = read_mode(flags, args);
    va_end(args);
    int fd = real_openat(directory, path, flags, mode);
    remember(fd, path);
    return fd;
}

int close(int fd) {
    initialize();
    int result = real_close(fd);
    if (fd == watched_fd && !swapped) {
        watched_fd = -1;
        swapped = 1;
        if (!target || !replacement || rename(replacement, target) != 0) {
            perror("extension swap interposer: rename");
            _exit(91);
        }
    }
    return result;
}
