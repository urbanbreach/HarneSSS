#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <sched.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

// Minimal Linux UAPI definitions kept local so this file also builds against
// a musl sysroot that ships no kernel headers.
struct sock_filter {
    uint16_t code;
    uint8_t jt;
    uint8_t jf;
    uint32_t k;
};

struct sock_fprog {
    unsigned short len;
    struct sock_filter *filter;
};

struct seccomp_data {
    int nr;
    uint32_t arch;
    uint64_t instruction_pointer;
    uint64_t args[6];
};

#ifndef BPF_LD
#define BPF_LD 0x00
#endif
#ifndef BPF_W
#define BPF_W 0x00
#endif
#ifndef BPF_ABS
#define BPF_ABS 0x20
#endif
#ifndef BPF_JMP
#define BPF_JMP 0x05
#endif
#ifndef BPF_JEQ
#define BPF_JEQ 0x10
#endif
#ifndef BPF_JSET
#define BPF_JSET 0x40
#endif
#ifndef BPF_K
#define BPF_K 0x00
#endif
#ifndef BPF_RET
#define BPF_RET 0x06
#endif
#ifndef BPF_STMT
#define BPF_STMT(code, k) { (uint16_t)(code), 0, 0, (uint32_t)(k) }
#endif
#ifndef BPF_JUMP
#define BPF_JUMP(code, k, jt, jf) { (uint16_t)(code), (uint8_t)(jt), (uint8_t)(jf), (uint32_t)(k) }
#endif

// Linux x86-64 kernel fence: Landlock filesystem policy, seccomp network and
// attack-surface policy, and an optional unprivileged user+mount namespace for
// read-only/hidden bind mounts. Spec: first byte 'w' (work) or 's' (strict),
// followed by NUL-terminated "letter + path" entries:
//   l  list a directory (READ_DIR only)
//   r  read/execute a path hierarchy
//   w  read/execute and write/remove/create beneath a directory
//   s  allow connecting to pathname UNIX sockets beneath a directory (ABI >= 9)
//   p  read-only bind mount of a path onto itself
//   q  bind mount of a path onto itself
//   h  hide a directory with tmpfs or a non-directory with /dev/null
//   o  offline: block AF_INET/AF_INET6 sockets (empty path)
//   n  no sockets: block every socket domain except AF_NETLINK (empty path)
// Any parse, syscall, ruleset, seccomp, or exec failure fails closed (126 exec,
// 0 probe); optional missing paths are skipped because skipping only tightens
// the resulting policy.

#ifndef O_PATH
#define O_PATH 010000000
#endif
#ifndef O_CLOEXEC
#define O_CLOEXEC 02000000
#endif
#ifndef O_NOFOLLOW
#define O_NOFOLLOW 0400000
#endif

#ifndef SECCOMP_RET_KILL_PROCESS
#define SECCOMP_RET_KILL_PROCESS 0x80000000U
#endif
#ifndef SECCOMP_RET_ALLOW
#define SECCOMP_RET_ALLOW 0x7fff0000U
#endif
#ifndef SECCOMP_RET_ERRNO
#define SECCOMP_RET_ERRNO 0x00050000U
#endif
#ifndef SECCOMP_RET_DATA
#define SECCOMP_RET_DATA 0x0000ffffU
#endif
#ifndef SECCOMP_SET_MODE_FILTER
#define SECCOMP_SET_MODE_FILTER 1
#endif
#ifndef SECCOMP_GET_ACTION_AVAIL
#define SECCOMP_GET_ACTION_AVAIL 2
#endif
#ifndef SECCOMP_MODE_FILTER
#define SECCOMP_MODE_FILTER 2
#endif
#ifndef PR_SET_NO_NEW_PRIVS
#define PR_SET_NO_NEW_PRIVS 38
#endif
#ifndef PR_SET_SECCOMP
#define PR_SET_SECCOMP 22
#endif
#ifndef PR_GET_SECCOMP
#define PR_GET_SECCOMP 21
#endif
#ifdef __NR_seccomp
#define FENCE_SYS_SECCOMP __NR_seccomp
#else
#define FENCE_SYS_SECCOMP 317
#endif
#ifdef __NR_socket
#define FENCE_SYS_SOCKET __NR_socket
#else
#define FENCE_SYS_SOCKET 41
#endif
#ifdef __NR_io_uring_setup
#define FENCE_SYS_IO_URING_SETUP __NR_io_uring_setup
#else
#define FENCE_SYS_IO_URING_SETUP 425
#endif
#ifdef __NR_capset
#define FENCE_SYS_CAPSET __NR_capset
#else
#define FENCE_SYS_CAPSET 126
#endif
#ifndef AUDIT_ARCH_X86_64
#define AUDIT_ARCH_X86_64 0xC000003Eu
#endif

#define LL_SYS_CREATE_RULESET 444
#define LL_SYS_ADD_RULE 445
#define LL_SYS_RESTRICT_SELF 446
#define LL_CREATE_RULESET_VERSION 1U
#define LL_RULE_PATH_BENEATH 1U

#define LL_FS_EXECUTE (1ULL << 0)
#define LL_FS_WRITE_FILE (1ULL << 1)
#define LL_FS_READ_FILE (1ULL << 2)
#define LL_FS_READ_DIR (1ULL << 3)
#define LL_FS_REMOVE_DIR (1ULL << 4)
#define LL_FS_REMOVE_FILE (1ULL << 5)
#define LL_FS_MAKE_CHAR (1ULL << 6)
#define LL_FS_MAKE_DIR (1ULL << 7)
#define LL_FS_MAKE_REG (1ULL << 8)
#define LL_FS_MAKE_SOCK (1ULL << 9)
#define LL_FS_MAKE_FIFO (1ULL << 10)
#define LL_FS_MAKE_BLOCK (1ULL << 11)
#define LL_FS_MAKE_SYM (1ULL << 12)
#define LL_FS_REFER (1ULL << 13)
#define LL_FS_TRUNCATE (1ULL << 14)
#define LL_FS_IOCTL_DEV (1ULL << 15)
#define LL_FS_RESOLVE_UNIX (1ULL << 16)

#define LL_SCOPE_ABSTRACT_UNIX_SOCKET (1ULL << 0)
#define LL_SCOPE_SIGNAL (1ULL << 1)

#define LL_DIR_ONLY_RIGHTS (LL_FS_READ_DIR | LL_FS_REMOVE_DIR | LL_FS_REMOVE_FILE | \
    LL_FS_MAKE_CHAR | LL_FS_MAKE_DIR | LL_FS_MAKE_REG | LL_FS_MAKE_SOCK | \
    LL_FS_MAKE_FIFO | LL_FS_MAKE_BLOCK | LL_FS_MAKE_SYM | LL_FS_REFER)

#define FENCE_MAX_RULES 65536U
#define FENCE_MAX_SPEC_BYTES (64U * 1024U * 1024U)
#define FENCE_MAX_ARGV_BYTES (16U * 1024U * 1024U)

struct ll_ruleset_attr {
    uint64_t handled_access_fs;
    uint64_t handled_access_net;
    uint64_t scoped;
};

struct ll_path_beneath_attr {
    uint64_t allowed_access;
    int32_t parent_fd;
} __attribute__((packed));

extern char **environ;

typedef struct {
    char kind;
    const char *path;
} FenceRule;

typedef struct {
    char mode;
    FenceRule *rules;
    size_t count;
    int offline;
    int no_sockets;
    char *buf;
} FenceSpec;

typedef struct {
    char *buf;
    char **argv;
} FenceArgv;

struct ll_access_rule {
    const char *path;
    uint64_t access;
};

static void free_spec(FenceSpec *spec) {
    free(spec->rules);
    free(spec->buf);
    memset(spec, 0, sizeof(*spec));
}

static void free_argv(FenceArgv *argv) {
    free(argv->argv);
    free(argv->buf);
    memset(argv, 0, sizeof(*argv));
}

static int parse_spec(const uint8_t *spec, size_t len, FenceSpec *out) {
    memset(out, 0, sizeof(*out));
    if (spec == NULL || len == 0 || len > FENCE_MAX_SPEC_BYTES) {
        return -1;
    }
    if (spec[0] != (uint8_t)'w' && spec[0] != (uint8_t)'s') {
        return -1;
    }
    size_t rules_count = 0;
    size_t i = 1;
    while (i < len) {
        char kind = (char)spec[i++];
        if (kind == '\0') {
            return -1;
        }
        size_t path_start = i;
        while (i < len && spec[i] != 0) {
            i++;
        }
        if (i >= len) {
            return -1; // every entry must be NUL-terminated
        }
        size_t path_len = i - path_start;
        i++; // NUL
        switch (kind) {
        case 'l':
        case 'r':
        case 'w':
        case 's':
        case 'p':
        case 'q':
        case 'h':
            if (path_len == 0 || spec[path_start] != (uint8_t)'/') {
                return -1;
            }
            if (rules_count >= FENCE_MAX_RULES) {
                return -1;
            }
            rules_count++;
            break;
        case 'o':
        case 'n':
            if (path_len != 0) {
                return -1;
            }
            break;
        default:
            return -1;
        }
    }

    char *buf = (char *)malloc(len + 1U);
    if (buf == NULL) {
        return -1;
    }
    memcpy(buf, spec, len);
    buf[len] = '\0';
    FenceRule *rules = NULL;
    if (rules_count > 0) {
        rules = (FenceRule *)malloc(rules_count * sizeof(*rules));
        if (rules == NULL) {
            free(buf);
            return -1;
        }
    }

    size_t ri = 0;
    i = 1;
    while (i < len) {
        char kind = buf[i++];
        const char *path = buf + i;
        while (buf[i] != '\0') {
            i++;
        }
        i++;
        if (kind == 'o') {
            out->offline = 1;
        } else if (kind == 'n') {
            out->no_sockets = 1;
        } else {
            rules[ri].kind = kind;
            rules[ri].path = path;
            ri++;
        }
    }
    out->mode = (char)spec[0];
    out->rules = rules;
    out->count = ri;
    out->buf = buf;
    return 0;
}

static long landlock_abi(void) {
    long version = syscall(LL_SYS_CREATE_RULESET, NULL, (size_t)0, LL_CREATE_RULESET_VERSION);
    if (version < 1) {
        return 0;
    }
    return version;
}

static uint64_t landlock_handled_fs(long abi) {
    uint64_t mask = LL_FS_EXECUTE | LL_FS_WRITE_FILE | LL_FS_READ_FILE |
        LL_FS_READ_DIR | LL_FS_REMOVE_DIR | LL_FS_REMOVE_FILE |
        LL_FS_MAKE_CHAR | LL_FS_MAKE_DIR | LL_FS_MAKE_REG |
        LL_FS_MAKE_SOCK | LL_FS_MAKE_FIFO | LL_FS_MAKE_BLOCK |
        LL_FS_MAKE_SYM;
    if (abi >= 2) {
        mask |= LL_FS_REFER;
    }
    if (abi >= 3) {
        mask |= LL_FS_TRUNCATE;
    }
    if (abi >= 9) {
        mask |= LL_FS_RESOLVE_UNIX;
    }
    // IOCTL_DEV (ABI 5) is deliberately left unhandled; device access remains
    // gated by the filesystem rules and DAC without breaking terminal ioctls.
    return mask;
}

static uint64_t rule_access(char kind, long abi) {
    switch (kind) {
    case 'l':
        return LL_FS_READ_DIR;
    case 'r':
        return LL_FS_READ_FILE | LL_FS_READ_DIR | LL_FS_EXECUTE;
    case 'w': {
        uint64_t access = LL_FS_READ_FILE | LL_FS_READ_DIR | LL_FS_EXECUTE |
            LL_FS_WRITE_FILE | LL_FS_REMOVE_DIR | LL_FS_REMOVE_FILE |
            LL_FS_MAKE_DIR | LL_FS_MAKE_REG | LL_FS_MAKE_SOCK |
            LL_FS_MAKE_FIFO | LL_FS_MAKE_SYM;
        if (abi >= 2) {
            access |= LL_FS_REFER;
        }
        if (abi >= 3) {
            access |= LL_FS_TRUNCATE;
        }
        return access;
    }
    case 's':
        if (abi >= 9) {
            return LL_FS_RESOLVE_UNIX;
        }
        return 0;
    default:
        return 0;
    }
}

static int cmp_access_rule(const void *a, const void *b) {
    const struct ll_access_rule *left = (const struct ll_access_rule *)a;
    const struct ll_access_rule *right = (const struct ll_access_rule *)b;
    return strcmp(left->path, right->path);
}

static int build_ruleset(const FenceSpec *spec, long abi, int *out_fd) {
    *out_fd = -1;
    if (spec->count > 0) {
        struct ll_access_rule *rules = (struct ll_access_rule *)malloc(spec->count * sizeof(*rules));
        if (rules == NULL) {
            return -1;
        }
        size_t n = 0;
        for (size_t i = 0; i < spec->count; i++) {
            uint64_t access = rule_access(spec->rules[i].kind, abi);
            if (access == 0) {
                continue;
            }
            rules[n].path = spec->rules[i].path;
            rules[n].access = access;
            n++;
        }
        if (n > 1) {
            qsort(rules, n, sizeof(*rules), cmp_access_rule);
        }

        struct ll_ruleset_attr attr;
        memset(&attr, 0, sizeof(attr));
        attr.handled_access_fs = landlock_handled_fs(abi);
        attr.handled_access_net = 0;
        if (abi >= 6) {
            attr.scoped = LL_SCOPE_ABSTRACT_UNIX_SOCKET | LL_SCOPE_SIGNAL;
        }
        size_t attr_size = 8;
        if (abi >= 6) {
            attr_size = 24;
        } else if (abi >= 4) {
            attr_size = 16;
        }
        long ruleset = syscall(LL_SYS_CREATE_RULESET, &attr, attr_size, 0);
        if (ruleset < 0) {
            free(rules);
            return -1;
        }
        int ruleset_fd = (int)ruleset;
        for (size_t i = 0; i < n;) {
            size_t j = i + 1;
            uint64_t access = rules[i].access;
            while (j < n && strcmp(rules[i].path, rules[j].path) == 0) {
                access |= rules[j].access;
                j++;
            }
            int path_fd = open(rules[i].path, O_PATH | O_CLOEXEC | O_NOFOLLOW);
            if (path_fd >= 0) {
                struct stat st;
                if (fstat(path_fd, &st) != 0) {
                    close(path_fd);
                    i = j;
                    continue;
                }
                if (!S_ISLNK(st.st_mode)) {
                    if (!S_ISDIR(st.st_mode)) {
                        access &= ~LL_DIR_ONLY_RIGHTS;
                        if (!S_ISREG(st.st_mode)) {
                            access &= ~LL_FS_TRUNCATE;
                            access &= ~LL_FS_EXECUTE;
                        }
                    }
                    if (access != 0) {
                        struct ll_path_beneath_attr rule;
                        memset(&rule, 0, sizeof(rule));
                        rule.allowed_access = access;
                        rule.parent_fd = path_fd;
                        if (syscall(LL_SYS_ADD_RULE, ruleset_fd, LL_RULE_PATH_BENEATH, &rule, 0) != 0) {
                            // A rejected optional path rule only tightens the
                            // policy; only ENOMEM is a critical failure.
                            if (errno == ENOMEM) {
                                close(path_fd);
                                close(ruleset_fd);
                                free(rules);
                                return -1;
                            }
                        }
                    }
                }
                close(path_fd);
            }
            i = j;
        }
        free(rules);
        *out_fd = ruleset_fd;
        return 0;
    }

    struct ll_ruleset_attr attr;
    memset(&attr, 0, sizeof(attr));
    attr.handled_access_fs = landlock_handled_fs(abi);
    attr.handled_access_net = 0;
    if (abi >= 6) {
        attr.scoped = LL_SCOPE_ABSTRACT_UNIX_SOCKET | LL_SCOPE_SIGNAL;
    }
    size_t attr_size = 8;
    if (abi >= 6) {
        attr_size = 24;
    } else if (abi >= 4) {
        attr_size = 16;
    }
    long ruleset = syscall(LL_SYS_CREATE_RULESET, &attr, attr_size, 0);
    if (ruleset < 0) {
        return -1;
    }
    *out_fd = (int)ruleset;
    return 0;
}

static int write_proc_text(const char *path, const char *text) {
    int fd = open(path, O_WRONLY | O_CLOEXEC);
    if (fd < 0) {
        return -1;
    }
    size_t len = strlen(text);
    size_t off = 0;
    while (off < len) {
        ssize_t written = write(fd, text + off, len - off);
        if (written < 0) {
            if (errno == EINTR) {
                continue;
            }
            close(fd);
            return -1;
        }
        off += (size_t)written;
    }
    if (close(fd) != 0) {
        return -1;
    }
    return 0;
}

static int setup_userns_maps(uid_t uid, gid_t gid) {
    char map[64];
    int n = snprintf(map, sizeof(map), "0 %lu 1\n", (unsigned long)uid);
    if (n <= 0 || (size_t)n >= sizeof(map)) {
        return -1;
    }
    if (write_proc_text("/proc/self/uid_map", map) != 0) {
        return -1;
    }
    // Writing "deny" before gid_map is required for unprivileged user namespaces.
    (void)write_proc_text("/proc/self/setgroups", "deny");
    n = snprintf(map, sizeof(map), "0 %lu 1\n", (unsigned long)gid);
    if (n <= 0 || (size_t)n >= sizeof(map)) {
        return -1;
    }
    if (write_proc_text("/proc/self/gid_map", map) != 0) {
        return -1;
    }
    if (setresgid(0, 0, 0) != 0) {
        return -1;
    }
    if (setresuid(0, 0, 0) != 0) {
        return -1;
    }
    return 0;
}

static int enter_mount_ns(void) {
    uid_t uid = geteuid();
    gid_t gid = getegid();
    int userns_created = 0;
    int entered = 0;
    // A combined unshare creates the mount namespace owned by the new user
    // namespace, which is what lets unprivileged callers create bind mounts.
    if (unshare(CLONE_NEWUSER | CLONE_NEWNS) == 0) {
        userns_created = 1;
        if (setup_userns_maps(uid, gid) == 0) {
            entered = 1;
        }
    } else if (unshare(CLONE_NEWUSER) == 0) {
        userns_created = 1;
        if (setup_userns_maps(uid, gid) == 0 && unshare(CLONE_NEWNS) == 0) {
            entered = 1;
        }
    }
    if (!userns_created) {
        return 0;
    }
    if (!entered) {
        // Already inside a new user namespace with namespace-root credentials;
        // continuing without mount setup/capability drop would be unsafe.
        return -1;
    }
    if (mount(NULL, "/", NULL, MS_SLAVE | MS_REC, NULL) != 0) {
        if (mount(NULL, "/", NULL, MS_PRIVATE | MS_REC, NULL) != 0) {
            // If the combined unshare left the mount namespace owned by the
            // parent user namespace, create a fresh one now that mappings exist.
            if (unshare(CLONE_NEWNS) != 0) {
                return -1;
            }
            if (mount(NULL, "/", NULL, MS_SLAVE | MS_REC, NULL) != 0) {
                if (mount(NULL, "/", NULL, MS_PRIVATE | MS_REC, NULL) != 0) {
                    return -1;
                }
            }
        }
    }
    return 1;
}

static void mount_readonly_bind(const char *path) {
    struct stat st;
    if (lstat(path, &st) != 0 || S_ISLNK(st.st_mode)) {
        return;
    }
    if (mount(path, path, NULL, MS_BIND, NULL) != 0) {
        return;
    }
    if (mount(NULL, path, NULL, MS_BIND | MS_REMOUNT | MS_RDONLY, NULL) != 0) {
        if (mount(NULL, path, NULL, MS_BIND | MS_REMOUNT | MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL) != 0) {
            (void)umount2(path, MNT_DETACH);
        }
    }
}

static void mount_bind_self(const char *path) {
    struct stat st;
    if (lstat(path, &st) != 0 || S_ISLNK(st.st_mode)) {
        return;
    }
    unsigned long flags = MS_BIND;
    if (S_ISDIR(st.st_mode)) {
        flags |= MS_REC;
    }
    (void)mount(path, path, NULL, flags, NULL);
}

static void hide_path(const char *path) {
    struct stat st;
    if (lstat(path, &st) != 0 || S_ISLNK(st.st_mode)) {
        return;
    }
    if (S_ISDIR(st.st_mode)) {
        if (mount("tmpfs", path, "tmpfs", MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC, "size=4k,mode=000") == 0) {
            return;
        }
        (void)mount("tmpfs", path, "tmpfs", MS_NOSUID | MS_NODEV | MS_NOEXEC, "size=4k,mode=000");
        return;
    }
    (void)mount("/dev/null", path, NULL, MS_BIND, NULL);
}

static int drop_mount_caps(void) {
    // The command must never retain CAP_SYS_ADMIN from the user namespace,
    // otherwise it could undo the read-only/hide bind mounts protecting
    // .git/config, hooks, and host sockets.
    for (int cap = 0; cap <= 40; cap++) {
        if (prctl(PR_CAPBSET_DROP, cap, 0, 0, 0) != 0 && errno != EINVAL) {
            return -1;
        }
    }
    unsigned long secure = 0x01UL | 0x02UL | 0x04UL | 0x08UL;
    if (prctl(PR_SET_SECUREBITS, secure, 0, 0, 0) != 0) {
        return -1;
    }
    if (prctl(PR_CAP_AMBIENT, 4, 0, 0, 0) != 0 && errno != EINVAL) {
        return -1;
    }
    struct {
        uint32_t version;
        int pid;
    } hdr;
    struct {
        uint32_t effective;
        uint32_t permitted;
        uint32_t inheritable;
    } data[2];
    hdr.version = 0x20080522U;
    hdr.pid = 0;
    memset(data, 0, sizeof(data));
    // capset with zero effective/permitted/inheritable clears all capabilities.
    if (syscall(FENCE_SYS_CAPSET, &hdr, data) != 0) {
        return -1;
    }
    return 0;
}

static void apply_mounts(const FenceSpec *spec) {
    for (size_t i = 0; i < spec->count; i++) {
        switch (spec->rules[i].kind) {
        case 'p':
            mount_readonly_bind(spec->rules[i].path);
            break;
        case 'q':
            mount_bind_self(spec->rules[i].path);
            break;
        case 'h':
            hide_path(spec->rules[i].path);
            break;
        default:
            break;
        }
    }
}

static int seccomp_ready(void) {
    if (prctl(PR_GET_SECCOMP, 0, 0, 0, 0) < 0) {
        return 0;
    }
    uint32_t action = (uint32_t)SECCOMP_RET_ERRNO;
    long ret = syscall(FENCE_SYS_SECCOMP, SECCOMP_GET_ACTION_AVAIL, 0, &action);
    return ret == 0 ? 1 : 0;
}

static int install_seccomp(int offline, int no_sockets) {
    if (!offline && !no_sockets) {
        return 0;
    }
    struct sock_filter filter[16];
    size_t n = 0;
    uint32_t deny = (uint32_t)SECCOMP_RET_ERRNO | (uint32_t)(EPERM & SECCOMP_RET_DATA);
    filter[n++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_W | BPF_ABS,
        (uint32_t)offsetof(struct seccomp_data, arch));
    filter[n++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K,
        (uint32_t)AUDIT_ARCH_X86_64, 1, 0);
    filter[n++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K,
        (uint32_t)SECCOMP_RET_KILL_PROCESS);
    filter[n++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_W | BPF_ABS,
        (uint32_t)offsetof(struct seccomp_data, nr));
    // x32 syscalls carry bit 30 in the syscall number on x86-64.
    filter[n++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JSET | BPF_K,
        0x40000000U, 0, 1);
    filter[n++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, deny);
    filter[n++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K,
        (uint32_t)FENCE_SYS_IO_URING_SETUP, 0, 1);
    filter[n++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, deny);
    size_t socket_test = n;
    filter[n++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K,
        (uint32_t)FENCE_SYS_SOCKET, 0, 0);
    filter[n++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_W | BPF_ABS,
        (uint32_t)offsetof(struct seccomp_data, args[0]));
    size_t allow_idx = 0;
    size_t deny_idx = 0;
    if (no_sockets) {
        filter[n++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K,
            (uint32_t)AF_NETLINK, 0, 1);
        allow_idx = n;
        filter[n++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, (uint32_t)SECCOMP_RET_ALLOW);
        deny_idx = n;
        filter[n++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, deny);
    } else {
        size_t j1 = n;
        filter[n++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K,
            (uint32_t)AF_INET, 0, 0);
        size_t j2 = n;
        filter[n++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K,
            (uint32_t)AF_INET6, 0, 0);
        allow_idx = n;
        filter[n++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, (uint32_t)SECCOMP_RET_ALLOW);
        deny_idx = n;
        filter[n++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, deny);
        filter[j1].jt = (uint8_t)(deny_idx - (j1 + 1));
        filter[j1].jf = 0;
        filter[j2].jt = (uint8_t)(deny_idx - (j2 + 1));
        filter[j2].jf = (uint8_t)(allow_idx - (j2 + 1));
    }
    filter[socket_test].jt = 0;
    filter[socket_test].jf = (uint8_t)(allow_idx - (socket_test + 1));

    struct sock_fprog prog;
    prog.len = (unsigned short)n;
    prog.filter = filter;
    if (syscall(FENCE_SYS_SECCOMP, SECCOMP_SET_MODE_FILTER, 0, &prog) != 0) {
        if (errno == ENOSYS) {
            if (prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &prog) != 0) {
                return -1;
            }
        } else {
            return -1;
        }
    }
    return 0;
}

static int probe_mount_ns(void) {
    pid_t pid = fork();
    if (pid < 0) {
        return 0;
    }
    if (pid == 0) {
        int state = enter_mount_ns();
        _exit(state == 1 ? 0 : 1);
    }
    int status = 0;
    while (waitpid(pid, &status, 0) < 0) {
        if (errno != EINTR) {
            return 0;
        }
    }
    return WIFEXITED(status) && WEXITSTATUS(status) == 0 ? 1 : 0;
}

static int build_argv(const uint8_t *data, size_t len, FenceArgv *out) {
    memset(out, 0, sizeof(*out));
    if (data == NULL || len == 0 || len > FENCE_MAX_ARGV_BYTES) {
        return -1;
    }
    if (data[0] == 0) {
        return -1;
    }
    size_t cap = 2;
    for (size_t i = 0; i < len; i++) {
        if (data[i] == 0) {
            cap++;
        }
    }
    char *buf = (char *)malloc(len + 1U);
    if (buf == NULL) {
        return -1;
    }
    memcpy(buf, data, len);
    buf[len] = '\0';
    char **argv = (char **)calloc(cap, sizeof(*argv));
    if (argv == NULL) {
        free(buf);
        return -1;
    }
    size_t argc = 0;
    size_t i = 0;
    while (i < len) {
        if (argc + 2 > cap) {
            free(argv);
            free(buf);
            return -1;
        }
        argv[argc++] = buf + i;
        while (i < len && buf[i] != '\0') {
            i++;
        }
        if (i < len) {
            i++;
        }
    }
    argv[argc] = NULL;
    if (argc == 0 || argv[0][0] == '\0') {
        free(argv);
        free(buf);
        return -1;
    }
    out->buf = buf;
    out->argv = argv;
    return 0;
}

int32_t harness_fence_probe(const uint8_t *spec, size_t len) {
    FenceSpec parsed;
    if (parse_spec(spec, len, &parsed) != 0) {
        return 0;
    }
    long abi = landlock_abi();
    long required = parsed.mode == 's' ? 3 : 2;
    if (abi < required || !seccomp_ready()) {
        free_spec(&parsed);
        return 0;
    }
    int ruleset_fd = -1;
    if (build_ruleset(&parsed, abi, &ruleset_fd) != 0) {
        free_spec(&parsed);
        return 0;
    }
    if (ruleset_fd >= 0) {
        close(ruleset_fd);
    }
    int mount_available = probe_mount_ns();
    free_spec(&parsed);
    return mount_available ? 2 : 1;
}

int32_t harness_fence_exec(const uint8_t *spec, size_t len, const uint8_t *argv_nul, size_t argv_len) {
    FenceSpec parsed;
    if (parse_spec(spec, len, &parsed) != 0) {
        return 126;
    }
    long abi = landlock_abi();
    long required = parsed.mode == 's' ? 3 : 2;
    if (abi < required) {
        free_spec(&parsed);
        return 126;
    }
    FenceArgv argv;
    if (build_argv(argv_nul, argv_len, &argv) != 0) {
        free_spec(&parsed);
        return 126;
    }
    int ruleset_fd = -1;
    if (build_ruleset(&parsed, abi, &ruleset_fd) != 0) {
        free_argv(&argv);
        free_spec(&parsed);
        return 126;
    }
    int mount_state = enter_mount_ns();
    if (mount_state < 0) {
        goto fail;
    }
    if (mount_state > 0) {
        apply_mounts(&parsed);
        if (drop_mount_caps() != 0) {
            goto fail;
        }
    }
    if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0) {
        goto fail;
    }
    if (syscall(LL_SYS_RESTRICT_SELF, ruleset_fd, 0, 0) != 0) {
        goto fail;
    }
    close(ruleset_fd);
    ruleset_fd = -1;
    if (parsed.offline || parsed.no_sockets) {
        if (install_seccomp(parsed.offline, parsed.no_sockets) != 0) {
            goto fail;
        }
    }
    execve(argv.argv[0], argv.argv, environ);
fail:
    if (ruleset_fd >= 0) {
        close(ruleset_fd);
    }
    free_argv(&argv);
    free_spec(&parsed);
    return 126;
}
