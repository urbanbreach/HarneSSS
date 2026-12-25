#define _GNU_SOURCE
/* Minimal posix_spawn runner: times child wall clock (CLOCK_MONOTONIC), captures
 * child stdout/stderr into temporary files so the caller can verify output
 * hashes on every measured run, and reports child rusage (wait4) as JSON on
 * stdout. Using posix_spawn (vfork) avoids inheriting the parent process's RSS
 * into the child's ru_maxrss.
 *
 * Usage: runner <program> [args...]   (env and cwd inherited)
 *
 * Capture files are created inside $HARNES_CAPTURE_DIR (fallback: $TMPDIR or
 * /tmp) with mkstemp; the variable is unset before spawning so the child
 * environment stays identical to a direct, non-runner invocation. The JSON
 * report fields are: wall_ns, maxrss_kb, cpu_us, exit_code, stdout_path,
 * stdout_bytes, stderr_path, stderr_bytes. On success the caller reads and
 * removes the capture files; on any runner error they are removed here.
 * Exit status: 0 = child ran and was measured, 2 = usage error,
 * 3 = runner internal error (details on stderr). */
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <time.h>
#include <unistd.h>
#include <sched.h>
#include <sys/wait.h>
#include <sys/resource.h>
#include <sys/stat.h>

extern char **environ;

/* Returns monotonic time in ns, or -1 on clock_gettime failure (errno set). */
static long long now_ns(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
        return -1;
    }
    return (long long)ts.tv_sec * 1000000000LL + ts.tv_nsec;
}

/* Creates a mkstemp capture file inside dir; returns fd >= 0 or -1 (message
 * on stderr). path receives the created file's path on success. */
static int make_capture(const char *dir, const char *tag,
                        char *path, size_t path_len) {
    int n = snprintf(path, path_len, "%s/harnes-runner-%s-XXXXXX", dir, tag);
    if (n < 0 || (size_t)n >= path_len) {
        fprintf(stderr, "runner: capture path too long (dir=%s)\n", dir);
        return -1;
    }
    int fd = mkstemp(path);
    if (fd < 0) {
        fprintf(stderr, "runner: mkstemp(%s) failed: %s\n", path, strerror(errno));
        return -1;
    }
    return fd;
}

int main(int argc, char **argv) {
    char out_path[4096];
    char err_path[4096];
    const char *capdir;
    const char *pin_env;
    int pin_cpu = -1;
    long pin_value;
    char *pin_end = NULL;
    int out_fd = -1;
    int err_fd = -1;
    int fa_ready = 0;
    int attr_ready = 0;
    int rc = 3;
    int erc;
    posix_spawn_file_actions_t fa;
    posix_spawnattr_t attr;
    long long t0;
    long long t1;
    pid_t pid = -1;
    pid_t wrc;
    int sprc;
    int status = 0;
    struct rusage ru;
    struct stat st;
    long long out_bytes;
    long long err_bytes;
    long long cpu_us;
    int child_rc;

    if (argc < 2) {
        fprintf(stderr, "usage: runner <program> [args...]\n");
        return 2;
    }

    capdir = getenv("HARNES_CAPTURE_DIR");
    if (capdir == NULL || capdir[0] == '\0') {
        capdir = getenv("TMPDIR");
        if (capdir == NULL || capdir[0] == '\0') {
            capdir = "/tmp";
        }
    }
    pin_env = getenv("HARNES_CPU_PIN");
    if (pin_env != NULL && pin_env[0] != '\0') {
        errno = 0;
        pin_value = strtol(pin_env, &pin_end, 10);
        if (errno != 0 || pin_end == pin_env || *pin_end != '\0' ||
            pin_value < 0 || pin_value >= CPU_SETSIZE) {
            fprintf(stderr, "runner: invalid HARNES_CPU_PIN=%s\n", pin_env);
            return 3;
        }
        pin_cpu = (int)pin_value;
    }
    /* Keep the child environment identical to a direct (non-runner) run. */
    unsetenv("HARNES_CAPTURE_DIR");
    unsetenv("HARNES_CPU_PIN");
    if (pin_cpu >= 0) {
        cpu_set_t set;
        CPU_ZERO(&set);
        CPU_SET(pin_cpu, &set);
        if (sched_setaffinity(0, sizeof set, &set) != 0) {
            fprintf(stderr, "runner: sched_setaffinity(cpu %d) failed: %s\n",
                    pin_cpu, strerror(errno));
            return 3;
        }
    }

    out_fd = make_capture(capdir, "stdout", out_path, sizeof out_path);
    if (out_fd < 0) {
        goto fail;
    }
    err_fd = make_capture(capdir, "stderr", err_path, sizeof err_path);
    if (err_fd < 0) {
        goto fail;
    }

    erc = posix_spawn_file_actions_init(&fa);
    if (erc != 0) {
        fprintf(stderr, "runner: posix_spawn_file_actions_init failed: %s\n",
                strerror(erc));
        goto fail;
    }
    fa_ready = 1;
    erc = posix_spawnattr_init(&attr);
    if (erc != 0) {
        fprintf(stderr, "runner: posix_spawnattr_init failed: %s\n",
                strerror(erc));
        goto fail;
    }
    attr_ready = 1;
    erc = posix_spawn_file_actions_adddup2(&fa, out_fd, STDOUT_FILENO);
    if (erc != 0) {
        fprintf(stderr, "runner: posix_spawn_file_actions_adddup2(stdout) failed: %s\n",
                strerror(erc));
        goto fail;
    }
    erc = posix_spawn_file_actions_adddup2(&fa, err_fd, STDERR_FILENO);
    if (erc != 0) {
        fprintf(stderr, "runner: posix_spawn_file_actions_adddup2(stderr) failed: %s\n",
                strerror(erc));
        goto fail;
    }

    t0 = now_ns();
    if (t0 < 0) {
        fprintf(stderr, "runner: clock_gettime(CLOCK_MONOTONIC) failed: %s\n",
                strerror(errno));
        goto fail;
    }
    sprc = posix_spawn(&pid, argv[1], &fa, &attr, &argv[1], environ);
    if (sprc != 0) {
        fprintf(stderr, "runner: posix_spawn(%s) failed: %s\n", argv[1],
                strerror(sprc));
        goto fail;
    }

    memset(&ru, 0, sizeof ru);
    do {
        wrc = wait4(pid, &status, 0, &ru);
    } while (wrc < 0 && errno == EINTR);
    t1 = now_ns();
    if (t1 < 0) {
        fprintf(stderr, "runner: clock_gettime(CLOCK_MONOTONIC) failed: %s\n",
                strerror(errno));
        goto fail;
    }
    if (wrc < 0) {
        fprintf(stderr, "runner: wait4(%ld) failed: %s\n", (long)pid,
                strerror(errno));
        goto fail;
    }

    if (fstat(out_fd, &st) != 0) {
        fprintf(stderr, "runner: fstat(stdout capture) failed: %s\n",
                strerror(errno));
        goto fail;
    }
    out_bytes = (long long)st.st_size;
    if (fstat(err_fd, &st) != 0) {
        fprintf(stderr, "runner: fstat(stderr capture) failed: %s\n",
                strerror(errno));
        goto fail;
    }
    err_bytes = (long long)st.st_size;

    child_rc = WIFEXITED(status) ? WEXITSTATUS(status)
             : WIFSIGNALED(status) ? 128 + WTERMSIG(status) : -1;
    cpu_us = (long long)ru.ru_utime.tv_sec * 1000000LL + ru.ru_utime.tv_usec +
             (long long)ru.ru_stime.tv_sec * 1000000LL + ru.ru_stime.tv_usec;
    printf("{\"wall_ns\":%lld,\"maxrss_kb\":%ld,\"cpu_us\":%lld,\"exit_code\":%d,"
           "\"stdout_path\":\"%s\",\"stdout_bytes\":%lld,"
           "\"stderr_path\":\"%s\",\"stderr_bytes\":%lld}\n",
           t1 - t0, ru.ru_maxrss, cpu_us, child_rc,
           out_path, out_bytes, err_path, err_bytes);
    rc = 0;

fail:
    if (fa_ready) {
        posix_spawn_file_actions_destroy(&fa);
    }
    if (attr_ready) {
        posix_spawnattr_destroy(&attr);
    }
    if (out_fd >= 0) {
        close(out_fd);
    }
    if (err_fd >= 0) {
        close(err_fd);
    }
    if (rc != 0) {
        /* Runner error: leave no capture files behind. On success the caller
         * reads and removes them. */
        if (out_fd >= 0) {
            unlink(out_path);
        }
        if (err_fd >= 0) {
            unlink(err_path);
        }
    }
    return rc;
}
