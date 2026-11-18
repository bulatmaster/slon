#define _GNU_SOURCE
#include <sys/mman.h>
#include <sys/syscall.h>
#include <sys/uio.h>
#include <sys/stat.h>
#include <unistd.h>
#include <stdio.h>
#include <stdlib.h>
#include <errno.h>
#include <string.h>
/* Narrow CAP_SYS_NICE helper: only advise a frozen process of the caller.
 * No signals, writes, arbitrary advice or root uid. pidfd pins identity. */
int main(int argc, char **argv) {
    char *end, path[80], line[4096]; struct stat st;
    if (argc != 2) return 2;
    long pid = strtol(argv[1], &end, 10);
    if (*end || pid < 2) return 2;
    int fd = syscall(SYS_pidfd_open, pid, 0);
    if (fd < 0) { perror("pidfd_open"); return 1; }
    snprintf(path, sizeof path, "/proc/%ld", pid);
    if (stat(path, &st) || st.st_uid != getuid()) return 3;
    snprintf(path, sizeof path, "/proc/%ld/cgroup", pid);
    FILE *f = fopen(path, "r"); if (!f) return 1;
    char cgpath[8192] = {0};
    while (fgets(line, sizeof line, f)) if (!strncmp(line, "0::", 3)) {
        line[strcspn(line, "\n")] = 0;
        snprintf(cgpath, sizeof cgpath, "/sys/fs/cgroup%s/cgroup.events", line+3);
    }
    fclose(f);
    if (!strstr(cgpath, "/agent-terminal-sleep-")) return 3;
    f = fopen(cgpath, "r"); if (!f) return 1;
    int frozen = 0;
    while (fgets(line, sizeof line, f)) if (!strcmp(line, "frozen 1\n")) frozen = 1;
    fclose(f); if (!frozen) return 3;
    snprintf(path, sizeof path, "/proc/%ld/maps", pid);
    f = fopen(path, "r"); if (!f) return 1;
    unsigned long start, finish; char perms[5]; long long advised = 0;
    while (fgets(line, sizeof line, f)) {
        if (sscanf(line, "%lx-%lx %4s", &start, &finish, perms) != 3 || perms[0] != 'r' || perms[3] != 'p') continue;
        struct iovec vec = {(void *)start, finish-start};
        ssize_t n = syscall(SYS_process_madvise, fd, &vec, 1, MADV_PAGEOUT, 0);
        if (n >= 0) advised += n;
        else if (errno == EPERM || errno == ENOSYS || errno == ESRCH) { perror("process_madvise"); fclose(f); close(fd); return 1; }
    }
    fclose(f); close(fd);
    printf("%lld\n", advised);
    return advised ? 0 : 1;
}
