// Loaded in the sandbox only. Capture the exact endpoint as RCL creates it,
// while the configuring Nav2 instance is still on the calling thread's stack.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <execinfo.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>
#include <rcl/rcl.h>
#include <rmw/rmw.h>

namespace {
bool configuring_amcl() {
  void *frames[64];
  const int count = backtrace(frames, 64);
  for (int i = 0; i < count; ++i) {
    Dl_info caller{};
    if (!dladdr(frames[i], &caller) || !caller.dli_sname) continue;
    // Require a nav2_amcl::AmclNode member, not a template instantiated
    // in that DSO, a loader, a remapped name or a similarly named plugin.
    constexpr char member[] = "_ZN9nav2_amcl8AmclNode";
    if (std::strncmp(caller.dli_sname, member, sizeof(member) - 1)) continue;
    struct stat actual{}, installed{};
    if (stat(caller.dli_fname, &actual) == 0 &&
        stat("/opt/ros/humble/lib/libamcl_core.so", &installed) == 0 &&
        actual.st_dev == installed.st_dev && actual.st_ino == installed.st_ino) return true;
  }
  return false;
}

void observe(rcl_publisher_t *pub, const rcl_node_t *node) {
  const char *path = std::getenv("FLEET_PROBE_SOCKET");
  const char *topic = rcl_publisher_get_topic_name(pub);
  if (!path || !topic || (std::strcmp(topic, "/tf") && !std::strstr(topic, "/amcl_pose"))) return;
  if (!configuring_amcl()) return;
  rmw_gid_t gid{};
  if (rmw_get_gid_for_publisher(rcl_publisher_get_rmw_handle(pub), &gid) != RMW_RET_OK) return;
  char hex[2 * sizeof(gid.data) + 1];
  for (size_t i = 0; i < sizeof(gid.data); ++i)
    std::snprintf(hex + 2 * i, 3, "%02x", unsigned(gid.data[i]));
  char message[2048];
  const int size = std::snprintf(message, sizeof(message), "%p %s %s %s",
    static_cast<const void *>(node->impl), rcl_node_get_fully_qualified_name(node), topic, hex);
  sockaddr_un address{};
  address.sun_family = AF_UNIX;
  if (size <= 0 || size_t(size) >= sizeof(message) || std::strlen(path) >= sizeof(address.sun_path)) return;
  std::strcpy(address.sun_path, path);
  const int fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC, 0);
  if (fd < 0) return;
  sendto(fd, message, size, MSG_NOSIGNAL, reinterpret_cast<sockaddr *>(&address), sizeof(address));
  close(fd);
}
}  // namespace

extern "C" rcl_ret_t rcl_publisher_init(
  rcl_publisher_t *publisher, const rcl_node_t *node,
  const rosidl_message_type_support_t *type, const char *topic,
  const rcl_publisher_options_t *options) {
  static const auto init = reinterpret_cast<decltype(&rcl_publisher_init)>(
    dlsym(RTLD_NEXT, "rcl_publisher_init"));
  if (!init) return RCL_RET_ERROR;
  const auto status = init(publisher, node, type, topic, options);
  if (status == RCL_RET_OK) observe(publisher, node);
  return status;
}
