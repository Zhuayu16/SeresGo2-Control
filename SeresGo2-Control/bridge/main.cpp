#include <unitree/idl/go2/LowState_.hpp>
#include <unitree/idl/go2/SportModeState_.hpp>
#include <unitree/robot/channel/channel_subscriber.hpp>
#include <unitree/robot/go2/sport/sport_client.hpp>

#include <chrono>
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
};

void output(const std::ostringstream& packet) {
    // SDK diagnostic output can share stdout. Only the prefixed lines are protocol data.
    std::cout << packet.str() << '\n' << std::flush;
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
    const int flags = fcntl(STDOUT_FILENO, F_GETFL);
    if (flags == -1 || fcntl(STDOUT_FILENO, F_SETFL, flags | O_NONBLOCK) == -1) return 1;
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
        std::cout << "S2 HELLO 1 " << (client ? "control" : "readonly") << std::endl;
        uint64_t sport_sequence = 0, low_sequence = 0;
        Clock::time_point last_heartbeat = Clock::now(), next_publish{}, next_move{};
        float move_speed = 0;
        bool stop_pending = false;
        bool stand_pending = false;
        std::string input;
        // If Windows closes the pipe, continue to the StopMove on exit instead of dying on SIGPIPE.
        auto stop_motion = [&]() {
            move_speed = 0;
            stand_pending = false;
            const int code = client->StopMove();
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
            } else if (client && !stop_pending && Clock::now() - last_heartbeat < 700ms
                       && sport_topic.healthy() && low_topic.healthy()) {
                if (verb == "STAND" && !(command >> extra)) {
                    if (move_speed != 0) {
                        // Stop the current gait and wait for the measured standing pose.
                        code = stop_motion();
                    } else {
                        code = client->StandUp();
                        stand_pending = code == 0;
                    }
                } else if (verb == "MOVE" && command >> speed && !(command >> extra)
                           && std::isfinite(speed) && speed >= 0.01f && speed <= 0.5f) {
                    stand_pending = false;
                    code = client->Move(speed, 0, 0);
                    move_speed = code == 0 ? speed : 0;
                    stop_pending = code != 0;
                    next_move = Clock::now() + 100ms;
                }
            }
            std::cout << "S2 ACK " << id << ' ' << code << std::endl;
        };
        while (!interrupted && std::cout.good()) {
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
            if (client && (move_speed != 0 || stop_pending || stand_pending) && now >= next_move) {
                next_move = now + 100ms;
                if (stop_pending || now - last_heartbeat > 700ms || !sport_topic.healthy() || !low_topic.healthy()) {
                    stop_motion();
                    // Discard buffered commands by closing the session on automatic stopping.
                    break;
                }
                if (move_speed != 0 && client->Move(move_speed, 0, 0) != 0) {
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
                }
            }
        }
        if (client && (move_speed != 0 || stop_pending || stand_pending)) {
            for (int attempt = 0; attempt < 3 && stop_motion() != 0; ++attempt) {}
        }
    } catch (const std::exception& error) {
        std::cerr << error.what() << std::endl;
        return 1;
    }
}
