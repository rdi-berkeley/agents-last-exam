#define _GNU_SOURCE
#include <dlfcn.h>
#include <stddef.h>
#include <string.h>

typedef void *EglDevice;
typedef unsigned int EglBoolean;
typedef void (*EglProcedure)(void);
typedef EglProcedure (*GetProcedure)(const char *);
typedef EglBoolean (*QueryDevices)(int, EglDevice *, int *);
typedef const char *(*QueryDeviceString)(EglDevice, int);

static EglBoolean query_software_devices(int capacity, EglDevice *devices, int *count)
{
    GetProcedure original = (GetProcedure)dlsym(RTLD_NEXT, "eglGetProcAddress");
    if (!original || !count || capacity < 0 || (capacity > 0 && !devices))
        return 0;
    *count = 0;
    QueryDevices query = (QueryDevices)original("eglQueryDevicesEXT");
    QueryDeviceString describe = (QueryDeviceString)original("eglQueryDeviceStringEXT");
    EglDevice available[256];
    int total = 0;
    if (!query || !describe || !query(0, NULL, &total) || total < 0 || total > 256)
        return 0;
    if (!query(total, available, &total))
        return 0;
    int selected = 0;
    for (int index = 0; index < total; ++index) {
        const char *extensions = describe(available[index], 0x3055);
        if (extensions && strstr(extensions, "EGL_MESA_device_software")) {
            if (selected < capacity)
                devices[selected] = available[index];
            ++selected;
        }
    }
    *count = capacity == 0 ? selected : (selected < capacity ? selected : capacity);
    return 1;
}

EglProcedure eglGetProcAddress(const char *name)
{
    if (name && strcmp(name, "eglQueryDevicesEXT") == 0)
        return (EglProcedure)query_software_devices;
    GetProcedure original = (GetProcedure)dlsym(RTLD_NEXT, "eglGetProcAddress");
    return original ? original(name) : NULL;
}
