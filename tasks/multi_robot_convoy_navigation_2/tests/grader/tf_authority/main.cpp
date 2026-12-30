#include <array>
#include <chrono>
#include <csignal>
#include <fstream>
#include <iomanip>
#include <map>
#include <memory>
#include <set>
#include <sstream>
#include <string>
#include <vector>
#include <geometry_msgs/msg/pose_with_covariance_stamped.hpp>
#include <rclcpp/rclcpp.hpp>
#include <rmw/rmw.h>
#include <rosgraph_msgs/msg/clock.hpp>
#include <tf2_msgs/msg/tf_message.hpp>

std::string quoted(const std::string &value) {
  std::ostringstream result;
  result << '"';
  for (unsigned char character : value) {
    if (character == '"' || character == '\\') result << '\\' << character;
    else if (character < 32) result << "\\u" << std::hex << std::setw(4) << std::setfill('0') << int(character);
    else result << character;
  }
  result << '"';
  return result.str();
}

template <typename Sequence> std::string gid_string(const Sequence &sequence) {
  std::ostringstream result;
  for (auto byte : sequence) result << std::hex << std::setw(2) << std::setfill('0') << int(byte);
  return result.str();
}

std::string frame(std::string value) {
  const auto start = value.find_first_not_of('/');
  return start == std::string::npos ? "" : value.substr(start);
}

struct Edge {
  std::string topic, robot, gid;
  double first, last;
  size_t count;
};

class AuthorityMonitor : public rclcpp::Node {
public:
  explicit AuthorityMonitor(const std::string &output) : Node("evaluator_tf_authority"), stream_(output) {
    if (!stream_) throw std::runtime_error("Cannot open TF authority output");
    clock_subscription_ = create_subscription<rosgraph_msgs::msg::Clock>("/clock", rclcpp::QoS(10).best_effort(),
      [this](rosgraph_msgs::msg::Clock::ConstSharedPtr message) {
        clock_ = message->clock.sec + 1e-9 * message->clock.nanosec;
      });
    subscribe("/tf", rclcpp::QoS(1000).best_effort());
    subscribe("/tf_static", rclcpp::QoS(1000).reliable().transient_local());
    subscribe("/tf_static", rclcpp::QoS(1000).best_effort().transient_local());
    subscribe("/tf_static", rclcpp::QoS(1000).best_effort());
    for (const auto &robot : robots_) {
      const auto topic = "/" + robot + "/amcl_pose";
      poses_.push_back(create_subscription<Pose>(topic, rclcpp::QoS(100).best_effort(),
        [this, robot, topic](Pose::ConstSharedPtr, const rclcpp::MessageInfo &info) {
          observe(topic, robot, gid_string(info.get_rmw_message_info().publisher_gid.data));
        }));
    }
    timer_ = create_wall_timer(std::chrono::milliseconds(250), [this]() { discover(); });
    stream_ << "{\"kind\":\"ready\",\"rmw\":" << quoted(rmw_get_implementation_identifier()) << "}\n";
    stream_.flush();
  }

  void finish() {
    for (const auto &entry : edges_) {
      const auto &edge = entry.second;
      stream_ << std::setprecision(12) << "{\"kind\":\"edge\",\"topic\":" << quoted(edge.topic)
              << ",\"robot\":" << quoted(edge.robot) << ",\"gid\":" << quoted(edge.gid)
              << ",\"first\":" << edge.first << ",\"last\":" << edge.last << ",\"count\":" << edge.count << "}\n";
    }
    stream_ << "{\"kind\":\"complete\"}\n";
    stream_.flush();
    if (!stream_) throw std::runtime_error("Cannot write TF authority output");
  }

private:
  void subscribe(const std::string &topic, const rclcpp::QoS &qos) {
    subscriptions_.push_back(create_subscription<tf2_msgs::msg::TFMessage>(topic, qos,
      [this, topic](tf2_msgs::msg::TFMessage::ConstSharedPtr message, const rclcpp::MessageInfo &info) {
        const auto gid = gid_string(info.get_rmw_message_info().publisher_gid.data);
        for (const auto &transform : message->transforms) {
          if (frame(transform.header.frame_id) != "map") continue;
          for (const auto &robot : robots_) {
            if (frame(transform.child_frame_id) != robot + "/odom") continue;
            observe(topic, robot, gid);
          }
        }
      }));
  }

  void observe(const std::string &topic, const std::string &robot, const std::string &gid) {
    const auto key = topic + ":" + robot + ":" + gid;
    auto [entry, inserted] = edges_.emplace(key, Edge{topic, robot, gid, clock_, clock_, 0});
    entry->second.last = clock_;
    ++entry->second.count;
    if (inserted) {
      writers_.insert(gid);
      discover();
    }
  }

  void discover() {
    std::vector<std::string> topics = {"/tf", "/tf_static"};
    for (const auto &robot : robots_) topics.push_back("/" + robot + "/amcl_pose");
    for (const auto &topic : topics) {
      for (const auto &endpoint : get_publishers_info_by_topic(topic)) {
        const auto gid = gid_string(endpoint.endpoint_gid());
        if ((topic == "/tf" || topic == "/tf_static") && !writers_.count(gid)) continue;
        std::string node = endpoint.node_namespace();
        if (!node.empty() && node.back() == '/') node.pop_back();
        node += "/" + endpoint.node_name();
        const auto key = topic + ":" + gid + ":" + node;
        if (!endpoints_.insert(key).second) continue;
        stream_ << "{\"kind\":\"endpoint\",\"topic\":" << quoted(topic) << ",\"gid\":" << quoted(gid)
                << ",\"node\":" << quoted(node) << "}\n";
      }
    }
    stream_.flush();
  }

  const std::array<std::string, 4> robots_ = {"tb3_0", "tb3_1", "tb3_2", "tb3_3"};
  double clock_ = 0;
  std::ofstream stream_;
  std::map<std::string, Edge> edges_;
  std::set<std::string> endpoints_, writers_;
  using Pose = geometry_msgs::msg::PoseWithCovarianceStamped;
  std::vector<rclcpp::Subscription<Pose>::SharedPtr> poses_;
  std::vector<rclcpp::Subscription<tf2_msgs::msg::TFMessage>::SharedPtr> subscriptions_;
  rclcpp::Subscription<rosgraph_msgs::msg::Clock>::SharedPtr clock_subscription_;
  rclcpp::TimerBase::SharedPtr timer_;
};

volatile std::sig_atomic_t stop_requested = 0;

void request_stop(int) {
  stop_requested = 1;
}

int main(int argc, char **argv) {
  if (argc != 2) return 2;
  rclcpp::init(argc, argv, rclcpp::InitOptions(), rclcpp::SignalHandlerOptions::None);
  std::signal(SIGINT, request_stop);
  std::signal(SIGTERM, request_stop);
  auto node = std::make_shared<AuthorityMonitor>(argv[1]);
  rclcpp::executors::SingleThreadedExecutor executor;
  executor.add_node(node);
  while (!stop_requested && rclcpp::ok()) executor.spin_once(std::chrono::milliseconds(100));
  node->finish();
  executor.remove_node(node);
  node.reset();
  rclcpp::shutdown();
  return 0;
}
