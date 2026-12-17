#include <unitree/idl/go2/LowState_.hpp>
#include <unitree/idl/go2/SportModeState_.hpp>
#include <unitree/robot/channel/channel_subscriber.hpp>
#include <unitree/robot/go2/sport/sport_client.hpp>

#include <chrono>
#include <array>
#include <cerrno>
#include <cmath>
#include <cstring>
#include <cstdint>
#include <csignal>
#include <type_traits>
#include <iostream>
#include <memory>
#include <mutex>
#include <fcntl.h>
#include <poll.h>
#include <sstream>
#include <string>
#include <unistd.h>

using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
using unitree_go::msg::dds_::LowState_;
using unitree_go::msg::dds_::SportModeState_;
using unitree::robot::ChannelSubscriber;
using unitree::robot::go2::SportClient;

volatile std::sig_atomic_t interrupted = 0;

void request_shutdown(int) {
    interrupted = 1;
}

struct Velocity {
    float x = 0;
    float y = 0;
    float yaw = 0;
    bool active() const { return x != 0 || y != 0 || yaw != 0; }
};

int protocol_fd = -1;
std::string protocol_pending;
bool protocol_ok = true;

bool acrobatic_name(const std::string& name) {
    return name == "FrontFlip" || name == "BackFlip" || name == "LeftFlip"
        || name == "FrontPounce" || name == "HandStand";
}

bool flush_protocol() {
    while (!protocol_pending.empty()) {
        const ssize_t wrote = ::write(protocol_fd, protocol_pending.data(), protocol_pending.size());
        if (wrote < 0) {
            if (errno == EINTR) continue;
            if (errno == EAGAIN || errno == EWOULDBLOCK) return false;
            protocol_ok = false;
            return false;
        }
        protocol_pending.erase(0, static_cast<size_t>(wrote));
    }
    return true;
}

void protocol_write(const std::string& line) {
    if (!protocol_ok) return;
    // Keep acknowledgements if the reader falls behind. Drop extra telemetry instead of tearing a line.
    if (protocol_pending.size() > 65536 && (line.rfind("S2 S ", 0) == 0 || line.rfind("S2 L ", 0) == 0)) return;
    protocol_pending.append(line);
    protocol_pending.push_back('\n');
    flush_protocol();
}

int go2_action(SportClient& client, const std::string& name, std::istringstream& args,
               uint64_t id, bool& needs_stop, bool& airborne) {
    airborne = false;
    using Command = int32_t (SportClient::*)();
    using Toggle = int32_t (SportClient::*)(bool);
    struct Action { const char* name; Command call; bool moves; };
    struct Flag { const char* name; Toggle call; bool moves; };
    const Action actions[] = {
        {"StandDown", &SportClient::StandDown, true}, {"Sit", &SportClient::Sit, true},
        {"BalanceStand", &SportClient::BalanceStand, true}, {"RecoveryStand", &SportClient::RecoveryStand, true},
        {"RiseSit", &SportClient::RiseSit, true}, {"Stretch", &SportClient::Stretch, true},
        {"Scrape", &SportClient::Scrape, true}, {"Hello", &SportClient::Hello, true},
        {"Content", &SportClient::Content, true}, {"Heart", &SportClient::Heart, true},
        {"Dance1", &SportClient::Dance1, true}, {"Dance2", &SportClient::Dance2, true},
        {"FrontJump", &SportClient::FrontJump, true}, {"FrontPounce", &SportClient::FrontPounce, true},
        {"FrontFlip", &SportClient::FrontFlip, true}, {"BackFlip", &SportClient::BackFlip, true},
        {"LeftFlip", &SportClient::LeftFlip, true}, {"FreeWalk", &SportClient::FreeWalk, false},
        {"SwitchAvoidMode", &SportClient::SwitchAvoidMode, false},
    };
    const Flag flags[] = {
        {"Pose", &SportClient::Pose, false}, {"ClassicWalk", &SportClient::ClassicWalk, false},
        {"FreeBound", &SportClient::FreeBound, false}, {"FreeAvoid", &SportClient::FreeAvoid, false},
        {"AutoRecoverSet", &SportClient::AutoRecoverSet, false}, {"FreeJump", &SportClient::FreeJump, false},
        {"WalkUpright", &SportClient::WalkUpright, true}, {"HandStand", &SportClient::HandStand, true},
        {"CrossStep", &SportClient::CrossStep, true}, {"SwitchJoystick", &SportClient::SwitchJoystick, false},
    };
    std::string extra;
    for (const auto& action : actions) {
        if (name == action.name && !(args >> extra)) {
            needs_stop = action.moves;
            airborne = name == "FrontFlip" || name == "BackFlip" || name == "LeftFlip"
                || name == "FrontPounce" || name == "FrontJump";
            return (client.*action.call)();
        }
    }
    for (const auto& flag : flags) {
        if (name == flag.name) {
            int enabled;
            if (!(args >> enabled) || (enabled != 0 && enabled != 1) || args >> extra) return -1;
            needs_stop = flag.moves;
            airborne = name == "HandStand" && enabled != 0;
            return (client.*flag.call)(enabled != 0);
        }
    }
    if (name == "Euler") {
        std::array<float, 3> angle;
        if (!(args >> angle[0] >> angle[1] >> angle[2]) || args >> extra) return -1;
        for (auto value : angle) if (!std::isfinite(value) || std::abs(value) > 0.3f) return -1;
        needs_stop = true;
        return client.Euler(angle[0], angle[1], angle[2]);
    }
    if (name == "SpeedLevel") {
        int level;
        if (!(args >> level) || level < -1 || level > 1 || args >> extra) return -1;
        return client.SpeedLevel(level);
    }
    if (name == "AutoRecoverGet" && !(args >> extra)) {
        bool enabled = false;
        const int code = client.AutoRecoverGet(enabled);
        if (code == 0) {
            std::ostringstream value;
            value << "S2 VALUE " << id << " auto_recover " << static_cast<int>(enabled);
            protocol_write(value.str());
        }
        return code;
    }
    return -1;
}

int move_gait(SportClient& client, const std::string& gait, float speed, Velocity& velocity) {
    Velocity target{speed, 0, 0};
    int code = 0;
    if (gait == "reverse") target.x = -speed;
    else if (gait == "left") target = {0, speed, 0};
    else if (gait == "right") target = {0, -speed, 0};
    else if (gait == "yaw_left") target = {0, 0, speed};
    else if (gait == "yaw_right") target = {0, 0, -speed};
    else if (gait == "turn") target.yaw = speed;
    else if (gait == "fast" || gait == "trot") code = client.TrotRun();
    else if (gait == "static_walk") code = client.StaticWalk();
    else if (gait == "economic") code = client.EconomicGait();
    else if (gait != "straight") return -1;
    if (code != 0) return code;
    code = client.Move(target.x, target.y, target.yaw);
    if (code == 0) velocity = target;
    return code;
}

// One slot per DDS topic keeps SSH traffic bounded, independent of the DDS rates.
template<class Message>
struct Topic {
    std::mutex mutex;
    Message data;
    Clock::time_point received{};
    uint64_t sequence = 0;

    void receive(const void* message) {
        std::lock_guard<std::mutex> lock(mutex);
        data = *static_cast<const Message*>(message);
        received = Clock::now();
        ++sequence;
    }

    bool latest(Message& copy, uint64_t& emitted) {
        std::lock_guard<std::mutex> lock(mutex);
        if (sequence == emitted || Clock::now() - received > 400ms) return false;
        emitted = sequence;
        copy = data;
        return true;
    }

    bool healthy() {
        std::lock_guard<std::mutex> lock(mutex);
        if constexpr (std::is_same_v<Message, SportModeState_>) {
            return sequence && Clock::now() - received < 400ms && data.error_code() == 0;
        }
        return sequence && Clock::now() - received < 400ms;
    }

    bool stationary(int mode = -1) {
        std::lock_guard<std::mutex> lock(mutex);
        return sequence && Clock::now() - received < 400ms
            && std::hypot(data.velocity()[0], data.velocity()[1]) <= 0.04
            && std::abs(data.yaw_speed()) <= 0.08 && data.gait_type() == 0
            && data.error_code() == 0 && (mode < 0 || data.mode() == mode);
    }
};

void output(const std::ostringstream& packet) {
    // Protocol bytes stay on the original stdout. SDK prints are moved to stderr.
    protocol_write(packet.str());
}

template<class Values>
void append(std::ostringstream& packet, const Values& values) {
    for (auto value : values) packet << ' ' << +value;
}

void send_sport(const SportModeState_& sport) {
    std::ostringstream packet;
    packet << "S2 S " << +sport.mode() << ' ' << +sport.gait_type() << ' ' << sport.error_code()
           << ' ' << sport.body_height() << ' ' << sport.yaw_speed();
    append(packet, sport.position());
    append(packet, sport.velocity());
    append(packet, sport.imu_state().rpy());
    append(packet, sport.imu_state().gyroscope());
    append(packet, sport.imu_state().accelerometer());
    append(packet, sport.foot_force());
    output(packet);
}

void send_low(const LowState_& low) {
    std::ostringstream packet;
    packet << "S2 L " << +low.bms_state().soc() << ' ' << low.power_v() << ' ' << low.power_a();
    for (size_t index = 0; index < 12; ++index) {
        const auto& motor = low.motor_state()[index];
        packet << ' ' << +motor.temperature() << ' ' << motor.tau_est()
               << ' ' << motor.q() << ' ' << motor.dq() << ' ' << motor.lost();
    }
    output(packet);
}

int main(int argc, char** argv) {
    if (argc < 2 || argc > 3 || (argc == 3 && std::strcmp(argv[2], "--control") != 0)) {
        std::cerr << "Usage: seres_go2_bridge <DDS-network-interface> [--control]\n";
        return 2;
    }
    std::signal(SIGPIPE, SIG_IGN);
    std::signal(SIGINT, request_shutdown);
    std::signal(SIGTERM, request_shutdown);
    std::signal(SIGHUP, request_shutdown);
    protocol_fd = dup(STDOUT_FILENO);
    const int flags = protocol_fd < 0 ? -1 : fcntl(protocol_fd, F_GETFL);
    if (flags < 0 || fcntl(protocol_fd, F_SETFL, flags | O_NONBLOCK) < 0
        || dup2(STDERR_FILENO, STDOUT_FILENO) < 0) return 1;
    try {
        unitree::robot::ChannelFactory::Instance()->Init(0, argv[1]);
        Topic<SportModeState_> sport_topic;
        Topic<LowState_> low_topic;
        ChannelSubscriber<SportModeState_> sport("rt/sportmodestate");
        ChannelSubscriber<LowState_> low("rt/lowstate");
        sport.InitChannel([&](const void* message) { sport_topic.receive(message); }, 1);
        low.InitChannel([&](const void* message) { low_topic.receive(message); }, 1);
        std::unique_ptr<SportClient> client;
        if (argc == 3) {
            client = std::make_unique<SportClient>();
            client->SetTimeout(0.25f);
            client->Init();
        }
        protocol_write(std::string("S2 HELLO 1 ") + (client ? "control DAMP SPORT" : "readonly"));
        uint64_t sport_sequence = 0, low_sequence = 0;
        Clock::time_point last_heartbeat = Clock::now(), next_publish{}, next_move{};
        Velocity velocity;
        bool sport_pending = false;
        bool airborne = false;
        bool acrobatic_armed = false;
        int expected_pose = -1;
        bool stop_pending = false;
        bool stand_pending = false;
        constexpr int damp_mode = 7;
        constexpr auto velocity_lease = 700ms;
        constexpr auto airborne_lease = 3000ms;
        std::string input;
        // If Windows closes the pipe, continue to the StopMove on exit instead of dying on SIGPIPE.
        auto stop_motion = [&]() {
            velocity = {};
            stand_pending = false;
            sport_pending = false;
            airborne = false;
            expected_pose = -1;
            // A stationary robot in damping is already stopped. Preserve its damping mode.
            const int code = sport_topic.stationary(damp_mode) ? 0 : client->StopMove();
            stop_pending = code != 0;
            return code;
        };
        auto process = [&](const std::string& line) {
            if (line == "PING") {
                last_heartbeat = Clock::now();
                return;
            }
            std::istringstream command(line);
            std::string verb, extra;
            uint64_t id;
            if (!(command >> verb >> id)) return;
            int code = -1;
            float speed;
            if (client && verb == "STOP" && !(command >> extra)) {
                code = stop_motion();
            } else if (client && verb == "ARM") {
                int enabled;
                if (command >> enabled && (enabled == 0 || enabled == 1) && !(command >> extra)) {
                    acrobatic_armed = enabled == 1;
                    code = 0;
                }
            } else if (client && !stop_pending && Clock::now() - last_heartbeat < velocity_lease
                       && sport_topic.healthy() && low_topic.healthy()) {
                if (verb == "DAMP" && !(command >> extra)) {
                    if (!velocity.active() && !stand_pending && !sport_pending && sport_topic.stationary()) {
                        code = client->Damp();
                    }
                } else if (verb == "STAND" && !sport_pending && !(command >> extra)) {
                    if (velocity.active()) {
                        // Stop the current gait and wait for the measured standing pose.
                        code = stop_motion();
                    } else {
                        code = client->StandUp();
                        stand_pending = code == 0;
                    }
                } else if (verb == "SPORT" && !velocity.active() && !stand_pending && !sport_pending
                           && sport_topic.stationary()) {
                    std::string name;
                    if (command >> name) {
                        bool needs_stop = false;
                        bool requested_airborne = false;
                        if (acrobatic_name(name) && !acrobatic_armed) code = -1;
                        else code = go2_action(*client, name, command, id, needs_stop, requested_airborne);
                        sport_pending = needs_stop && code == 0;
                        airborne = requested_airborne && code == 0;
                        stop_pending = needs_stop && code != 0;
                        if (name == "StandDown") expected_pose = 5;
                        else if (name == "Sit") expected_pose = 10;
                        else if (name == "BalanceStand") expected_pose = 1;
                        else if (name == "RecoveryStand") expected_pose = 8;
                    }
                } else if (verb == "MOVE" || verb == "MOVE_GAIT") {
                    std::string gait = "straight";
                    if (verb == "MOVE_GAIT") command >> gait;
                    if (!sport_pending && command >> speed && !(command >> extra)
                        && std::isfinite(speed) && speed >= 0.01f && speed <= 0.5f) {
                        stand_pending = false;
                        code = move_gait(*client, gait, speed, velocity);
                        stop_pending = code != 0;
                        next_move = Clock::now() + 100ms;
                    }
                }
            }
            std::ostringstream ack;
            ack << "S2 ACK " << id << ' ' << code;
            protocol_write(ack.str());
        };
        while (!interrupted && protocol_ok) {
            flush_protocol();
            pollfd fd{STDIN_FILENO, POLLIN, 0};
            const int ready = poll(&fd, 1, 25);
            if (ready < 0) break;
            if (ready > 0) {
                char buffer[1024];
                const auto count = read(STDIN_FILENO, buffer, sizeof(buffer));
                if (count <= 0) break;
                for (ssize_t index = 0; index < count; ++index) {
                    if (buffer[index] == '\n') {
                        if (!input.empty() && input.back() == '\r') input.pop_back();
                        process(input);
                        input.clear();
                    } else {
                        input += buffer[index];
                        if (input.size() > 256) break;
                    }
                }
                if (input.size() > 256) break;
            }
            const auto now = Clock::now();
            if (client && (velocity.active() || stop_pending || stand_pending || sport_pending) && now >= next_move) {
                next_move = now + 100ms;
                const bool streams_ok = sport_topic.healthy() && low_topic.healthy();
                const auto silent = now - last_heartbeat;
                // Velocity keeps the short lease. A flip or handstand is left to finish through a brief dropout.
                const bool interrupt = stop_pending
                    || (airborne ? silent > airborne_lease
                                 : silent > velocity_lease || !streams_ok);
                if (interrupt && (velocity.active() || stop_pending || stand_pending || sport_pending)) {
                    stop_motion();
                    // Discard buffered commands by closing the session on automatic stopping.
                    break;
                }
                if (velocity.active() && client->Move(velocity.x, velocity.y, velocity.yaw) != 0) {
                    stop_motion();
                    break;
                }
            }
            if (now >= next_publish) {
                next_publish = now + 100ms;
                SportModeState_ sport_state;
                LowState_ low_state;
                if (low_topic.latest(low_state, low_sequence)) send_low(low_state);
                if (sport_topic.latest(sport_state, sport_sequence)) {
                    send_sport(sport_state);
                    auto mode = sport_state.mode();
                    if (stand_pending && (mode == 0 || mode == 1 || mode == 6)
                        && sport_state.gait_type() == 0 && sport_state.body_height() >= 0.22f) {
                        stand_pending = false;
                    }
                    if (sport_pending && expected_pose >= 0 && mode == expected_pose && sport_topic.stationary()) {
                        sport_pending = false;
                        expected_pose = -1;
                    }
                }
            }
        }
        if (client && (velocity.active() || stop_pending || stand_pending || sport_pending)) {
            for (int attempt = 0; attempt < 3 && stop_motion() != 0; ++attempt) {}
        }
    } catch (const std::exception& error) {
        std::cerr << error.what() << std::endl;
        return 1;
    }
}
