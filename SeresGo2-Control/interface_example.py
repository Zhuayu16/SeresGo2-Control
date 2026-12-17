"""Developer examples for the existing motion and telemetry interfaces."""

from argparse import ArgumentParser
from dataclasses import asdict
from json import dumps
from time import monotonic, sleep

from motion_control import Runner, Scenario, SimulatedTransport, Step
from sdk_transport import SDKTransport, bridge_command


def run_demo():
    """Run a complete scenario through the in-process simulator."""
    runner = Runner(SimulatedTransport(feedback=True))
    case = Scenario("接口调用演示", (Step("stand", 0, 1), Step("walk", 0.20, 1)))
    now = monotonic()
    runner.tick(now)
    runner.start(case, now)
    deadline = now + 15
    while runner.active and monotonic() < deadline:
        runner.tick(monotonic())
        sleep(0.05)
    if runner.phase != "done":
        raise RuntimeError(runner.message)
    return {"phase": runner.phase, "completed": runner.completed, "events": runner.events}


def read_sdk_snapshot(host, path, interface, timeout=8.0):
    """Return the latest fresh Go2 motion and low-level data via a read-only bridge."""
    transport = SDKTransport(bridge_command(host, path, interface, control=False), control=False)
    deadline = monotonic() + timeout
    events = []
    try:
        while monotonic() < deadline and not transport.closed:
            now = monotonic()
            state = transport.poll(now)
            battery, motors = transport.low_snapshot(now)
            events.extend(transport.events())
            if state is not None and motors:
                return {
                    "motion": asdict(state),
                    "battery": battery,
                    "motors": [asdict(motor) for motor in motors],
                }
            sleep(0.05)
        events.extend(transport.events())
        details = " / ".join(detail for _, detail in events[-6:]) or "no bridge diagnostics"
        raise TimeoutError(f"Motion or low-level DDS feedback unavailable ({details})")
    finally:
        transport.close()


def main():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("simulate", help="run a test locally without hardware")
    read = commands.add_parser("read-sdk", help="read telemetry without requesting motion control")
    read.add_argument("--host", required=True, help="SSH destination, such as operator@192.168.123.100")
    read.add_argument("--path", required=True, help="absolute Linux path of the bridge binary")
    read.add_argument("--interface", required=True, help="Linux network interface connected to the robot")
    args = parser.parse_args()
    try:
        result = run_demo() if args.command == "simulate" else read_sdk_snapshot(args.host, args.path, args.interface)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
