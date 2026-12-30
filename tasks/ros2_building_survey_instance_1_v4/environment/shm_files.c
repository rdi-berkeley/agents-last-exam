#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

typedef int (*ShmOpen)(const char *, int, mode_t);
typedef int (*ShmUnlink)(const char *);

static const char *segment_name(const char *name)
{
    if (name[0] == '/')
        ++name;
    return strncmp(name, "fastrtps_", 9) == 0 ? name : NULL;
}

static int backing_directory(const char *directory, const char *name)
{
    if (directory[0] != '/' || strchr(name, '/')) {
        errno = EINVAL;
        return -1;
    }
    return open(directory, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
}

int shm_open(const char *name, int flags, mode_t mode)
{
    const char *directory = getenv("SURVEY_DDS_SHM_DIR");
    const char *segment = segment_name(name);
    if (!directory || !segment) {
        ShmOpen original = (ShmOpen)dlsym(RTLD_NEXT, "shm_open");
        if (original)
            return original(name, flags, mode);
        errno = ENOSYS;
        return -1;
    }
    int directory_fd = backing_directory(directory, segment);
    if (directory_fd < 0)
        return -1;
    int descriptor = openat(directory_fd, segment, flags | O_CLOEXEC | O_NOFOLLOW, mode);
    int saved_errno = errno;
    close(directory_fd);
    errno = saved_errno;
    return descriptor;
}

int shm_unlink(const char *name)
{
    const char *directory = getenv("SURVEY_DDS_SHM_DIR");
    const char *segment = segment_name(name);
    if (!directory || !segment) {
        ShmUnlink original = (ShmUnlink)dlsym(RTLD_NEXT, "shm_unlink");
        if (original)
            return original(name);
        errno = ENOSYS;
        return -1;
    }
    int directory_fd = backing_directory(directory, segment);
    if (directory_fd < 0)
        return -1;
    int result = unlinkat(directory_fd, segment, 0);
    int saved_errno = errno;
    close(directory_fd);
    errno = saved_errno;
    return result;
}
