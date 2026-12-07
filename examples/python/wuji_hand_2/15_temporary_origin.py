#!/usr/bin/env python3
"""Purpose:
    Display and use temporary joint coordinates in the application.
Prerequisites:
    Install wuji-sdk and connect a Wuji Hand 2 with 20 online joints.
    Before using --send, keep the hand clear and verify Position mode,
    all joints in Ready state, and active finite device soft limits.
Usage:
    python 15_temporary_origin.py --joint 4
    python 15_temporary_origin.py --sn DEVICE_SN --joint 4 --send --target 0.1
    python 15_temporary_origin.py --address HOST:PORT --clear
    --mask selects joints using 20 comma-separated zero/one values.
    --target accepts one value for the selected joints or 20 values ordered
    by thumb, index, middle, ring, and pinky, four joints per finger.
Expected Behavior:
    The default prints feedback and limits relative to the captured position.
    With --send, the selected joints make a smooth move and are disabled on exit.
    For example, a 0.4 rad offset displays 0.6 rad as 0.2 rad and sends a
    temporary target of 0.1 rad as 0.5 rad. Unselected joints hold their position.
    Offsets are stored in this process only. --clear resets them to zero.
"""

import argparse
import math
import signal
import sys
import time

JOINT_COUNT = 20
F32_MAX = 3.4028234663852886e38
FINGERS = ("thumb", "index", "middle", "ring", "pinky")
_STOP_REQUESTED = False


def check_stop():
    if _STOP_REQUESTED:
        raise InterruptedError("operator stop requested")


def on_sigint(_signum, _frame):
    global _STOP_REQUESTED
    _STOP_REQUESTED = True


def values(items, label, length=JOINT_COUNT):
    """Require finite real f32 values before a publisher or enable call."""
    try:
        data = tuple(items)
        if len(data) != length or any(isinstance(v, (bool, str, bytes)) for v in data):
            raise ValueError()
        data = tuple(float(v) for v in data)
        if any(not math.isfinite(v) or abs(v) > F32_MAX for v in data):
            raise ValueError()
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("{} requires {} finite numbers".format(label, length)) from error
    return data


def selection(joints=None, mask=None):
    if joints is not None and mask is not None:
        raise ValueError("choose joints or a mask")
    if mask is not None:
        mask = tuple(mask)
        if len(mask) != JOINT_COUNT or any(type(v) not in (int, bool) or v not in (0, 1) for v in mask):
            raise ValueError("mask requires 20 zero/one entries")
        joints = [i for i, chosen in enumerate(mask) if chosen]
    if joints is None:
        joints = list(range(JOINT_COUNT))
    joints = tuple(joints)
    if not joints or any(type(i) is not int or not 0 <= i < JOINT_COUNT for i in joints) or len(set(joints)) != len(joints):
        raise ValueError("joint selection requires distinct indices from 0 through 19")
    return joints


class TemporaryOrigin:
    def __init__(self):
        self._offsets = (0.0,) * JOINT_COUNT

    @property
    def offsets(self):
        return self._offsets

    def capture(self, positions, joints=None, mask=None):
        positions = values(positions, "feedback")
        chosen = selection(joints, mask)
        self._offsets = tuple(q if i in chosen else 0.0 for i, q in enumerate(positions))

    def clear(self, joints=None, mask=None):
        chosen = selection(joints, mask)
        self._offsets = tuple(0.0 if i in chosen else z for i, z in enumerate(self._offsets))

    def to_temporary(self, positions):
        return values((q - z for q, z in zip(values(positions, "device position"), self._offsets)), "temporary position")

    def to_device(self, positions):
        return values((q + z for q, z in zip(values(positions, "temporary position"), self._offsets)), "device position")

    def temporary_limits(self, lower, upper):
        lower, upper = values(lower, "lower limits"), values(upper, "upper limits")
        if any(lo > hi for lo, hi in zip(lower, upper)):
            raise ValueError("lower limits must not exceed upper limits")
        return self.to_temporary(lower), self.to_temporary(upper)

    def commands(self, commands, lower, upper):
        lower, upper = values(lower, "lower limits"), values(upper, "upper limits")
        self.temporary_limits(lower, upper)
        commands = tuple(commands)
        if len(commands) != JOINT_COUNT:
            raise ValueError("commands require 20 entries")
        checked = [values(command, "position/velocity/effort", 3) for command in commands]
        positions = self.to_device([command[0] for command in checked])
        if any(q < lo or q > hi for q, lo, hi in zip(positions, lower, upper)):
            raise ValueError("converted target exceeds device position limits")
        return tuple((q, command[1], command[2]) for q, command in zip(positions, checked))


def read_limits(hand):
    lower, upper, enabled = [], [], []
    for index in range(JOINT_COUNT):
        path = "{}.S{}".format(FINGERS[index // 4], index % 4 + 1)
        lower.append(hand.get(path + ".soft_pos_min"))
        upper.append(hand.get(path + ".soft_pos_max"))
        enabled.append(hand.get(path + ".soft_limit_enabled"))
    return values(lower, "lower limits"), values(upper, "upper limits"), enabled


def read_positions(hand):
    from wuji_sdk import WujiHand2

    subscriber = hand.joint_states().subscribe()
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            check_stop()
            frame = subscriber.recv()
            if frame is not None:
                positions = [None] * JOINT_COUNT
                for joint in frame.joints:
                    index = WujiHand2.nid_to_joint_index(joint.nid)
                    if positions[index] is not None:
                        raise RuntimeError("duplicate joint in joint_states")
                    if joint.position is None or not math.isfinite(joint.position):
                        raise RuntimeError("invalid joint position")
                    positions[index] = joint.position
                if all(position is not None for position in positions):
                    return positions
            time.sleep(0.01)
    finally:
        subscriber.close()
    raise TimeoutError("waiting for positions from all 20 joints")


def wait_enabled(hand, chosen, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        check_stop()
        if all(hand.joint(i).status_word().get().ext_state == 2 for i in chosen):
            return
        time.sleep(0.01)
    raise RuntimeError("selected joints did not become Enabled")


def ramp_frames(positions, targets, steps):
    frames = []
    for step in range(1, steps + 1):
        ratio = 0.5 * (1.0 - math.cos(math.pi * step / steps))
        frames.append(tuple(q + (target - q) * ratio for q, target in zip(positions, targets)))
    return frames


def send_sweep(frames, publisher, sdk, *, interval):
    for index, frame in enumerate(frames):
        check_stop()
        publisher.send([sdk.JointCommand(q, 0.0, 0.0) for q in frame])
        if index + 1 < len(frames):
            time.sleep(interval)


def run(hand, chosen, target=None, send=False, clear=False):
    import wuji_sdk

    chosen = selection(chosen)
    if target is not None:
        target = values(target, "target", len(target))
        if len(target) not in (1, JOINT_COUNT):
            raise ValueError("target requires one or 20 values")
    if send and target is None:
        raise ValueError("--send requires an explicit --target")
    check_stop()
    positions = values(read_positions(hand), "feedback")
    check_stop()
    model = TemporaryOrigin()
    model.capture(positions, joints=chosen)
    if clear:
        model.clear()
    lower, upper, enabled = read_limits(hand)
    print("Temporary positions (rad):", model.to_temporary(positions))
    print("Temporary position limits (rad):", model.temporary_limits(lower, upper))
    if not send:
        return model
    if not all(type(flag) is int and flag == 1 for flag in enabled):
        raise ValueError("sending requires active device soft limits for all 20 joints")
    temporary = list(model.to_temporary(positions))
    for i in chosen:
        temporary[i] = target[0] if len(target) == 1 else target[i]
    commands = model.commands([(q, 0.0, 0.0) for q in temporary], lower, upper)
    model.commands([(q, 0.0, 0.0) for q in model.to_temporary(positions)], lower, upper)
    if hand.control_mode().get() != wuji_sdk.ControlMode.Position:
        raise ValueError("sending requires the hand to be configured in Position mode")
    if any(hand.joint(i).status_word().get().ext_state != 1 for i in range(JOINT_COUNT)):
        raise ValueError("all joints must be Ready before running this example")
    # Bound the target slew without shifting or changing the device velocity.
    steps = max(1, math.ceil(math.pi * max(abs(c[0] - q) for c, q in zip(commands, positions)) / (2 * 0.2 * 0.02)))
    frames = ramp_frames(positions, [c[0] for c in commands], steps)
    for frame in frames:
        values(frame, "ramp position")
        if any(q < lo or q > hi for q, lo, hi in zip(frame, lower, upper)):
            raise ValueError("ramp exceeds device position limits")
    mask = [int(i in chosen) for i in range(JOINT_COUNT)]
    publisher, attempted_enable = None, False
    try:
        check_stop()
        publisher = hand.joint_command().publish()
        check_stop()
        publisher.send([wuji_sdk.JointCommand(q, 0.0, 0.0) for q in positions])
        check_stop()
        attempted_enable = True
        hand.enable(mask)
        wait_enabled(hand, chosen)
        send_sweep(frames, publisher, wuji_sdk, interval=0.02)
    finally:
        try:
            if attempted_enable:
                try:
                    hand.disable(mask)
                except Exception:
                    hand.emergency_stop()
                    raise
        finally:
            if publisher is not None:
                publisher.close()
    return model


def main(argv=None):
    global _STOP_REQUESTED
    parser = argparse.ArgumentParser(description=__doc__)
    connection = parser.add_mutually_exclusive_group()
    connection.add_argument("--address")
    connection.add_argument("--sn")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--joint", type=int)
    group.add_argument("--mask")
    parser.add_argument("--target")
    parser.add_argument("--send", action="store_true")
    parser.add_argument("--clear", action="store_true")
    args = parser.parse_args(argv)
    if any(value is not None and not value.strip() for value in (args.address, args.sn)):
        parser.error("--sn and --address require a nonempty value")
    try:
        mask = [int(v) for v in args.mask.split(",")] if args.mask is not None else None
        chosen = selection([args.joint] if args.joint is not None else None, mask)
        target = [float(v) for v in args.target.split(",")] if args.target is not None else None
        if target is not None:
            target = values(target, "target", len(target))
            if len(target) not in (1, JOINT_COUNT):
                raise ValueError("target requires one or 20 values")
        if args.send and target is None:
            raise ValueError("--send requires an explicit --target")
    except ValueError as error:
        if argv is None:
            parser.error(str(error))
        raise
    import wuji_sdk

    _STOP_REQUESTED = False
    manager = wuji_sdk.SdkManager.instance()
    hand = None
    try:
        if args.address:
            hand = manager.connect(address=args.address, device_name="temporary_origin")
        elif args.sn:
            hand = manager.connect(sn=args.sn, device_name="temporary_origin")
        else:
            hand = manager.auto_connect(device_name="temporary_origin")
        if not isinstance(hand, wuji_sdk.WujiHand2):
            raise RuntimeError("expected a Wuji Hand 2")
        run(hand, chosen, target, args.send, args.clear)
        return 0
    finally:
        if hand is not None:
            manager.disconnect("temporary_origin")


if __name__ == "__main__":
    signal.signal(signal.SIGINT, on_sigint)
    try:
        raise SystemExit(main())
    except (KeyboardInterrupt, InterruptedError):
        print("Stopped", file=sys.stderr)
        raise SystemExit(0)
    except Exception as error:
        print("error: {}".format(error), file=sys.stderr)
        raise SystemExit(1)
