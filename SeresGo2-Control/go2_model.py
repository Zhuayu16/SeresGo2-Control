"""URDF transforms and kinematic gait previews for the simulated Go2."""

import math
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np

from motion_control import NO_TRANSLATION

APP_DIR = Path(__file__).resolve().parent
URDF_PATH = (APP_DIR if getattr(sys, "frozen", False) else APP_DIR.parent) / "go2_description.urdf"
MESH_PATH = APP_DIR / "assets" / "go2" / "meshes.npz"
LEGS = ("FL", "FR", "RL", "RR")


def vector(node, attribute, default):
    text = default if node is None else node.get(attribute, default)
    values = np.array([float(value) for value in text.split()])
    if values.shape != (3,) or not np.isfinite(values).all():
        raise ValueError(f"URDF {attribute} 需要三个有限数值")
    return values


def rotation(axis, angle):
    x, y, z = axis
    c, s = math.cos(angle), math.sin(angle)
    d = 1 - c
    return np.array([
        [c + x*x*d, x*y*d - z*s, x*z*d + y*s],
        [y*x*d + z*s, c + y*y*d, y*z*d - x*s],
        [z*x*d - y*s, z*y*d + x*s, c + z*z*d],
    ])


def rpy_rotation(angles):
    roll, pitch, yaw = angles
    return rotation((0, 0, 1), yaw) @ rotation((0, 1, 0), pitch) @ rotation((1, 0, 0), roll)


def origin(node):
    placement = node.find("origin")
    matrix = np.eye(4)
    if placement is not None:
        matrix[:3, :3] = rpy_rotation(vector(placement, "rpy", "0 0 0"))
        matrix[:3, 3] = vector(placement, "xyz", "0 0 0")
    return matrix


@dataclass(frozen=True)
class Joint:
    name: str
    parent: str
    child: str
    origin: np.ndarray
    axis: np.ndarray | None
    lower: float = 0.0
    upper: float = 0.0


@dataclass(frozen=True)
class Visual:
    link: str
    mesh: str
    placement: np.ndarray
    points: np.ndarray
    faces: np.ndarray
    colors: np.ndarray


class Go2Model:
    def __init__(self, root, joints, visuals):
        self.root = root
        self.joints = joints
        self.visuals = visuals
        by_name = {joint.name: joint for joint in joints}
        self.leg_lengths = {
            leg: tuple(np.linalg.norm(by_name[f"{leg}_{name}_joint"].origin[:3, 3])
                       for name in ("calf", "foot"))
            for leg in LEGS
        }

    def joint_angles(self, mode, gait, speed, time, lift):
        """Generate diagonal foot trajectories and solve the sagittal leg angles."""
        cadence = {"fast": 2.45, "turn": 1.65, "in_place": 1.8, "static_walk": 1.1,
                   "trot": 2.7, "economic": 1.25}.get(gait, 1.45)
        cadence += min(max(speed, 0), 2) * 0.35
        height = {"idle": 0.165, "crouch": 0.125, "balance": 0.29, "damp": 0.125}.get(mode, 0.30)
        if mode == "jump":
            height = 0.225 + min(lift, 0.15) * 0.6
        angles = {}
        for leg, (upper, lower) in self.leg_lengths.items():
            leg_height = (0.29 if leg.startswith("F") else 0.17) if mode == "sit" else height
            x, z, hip = 0.0, -leg_height, 0.0
            if mode == "walk":
                offset = 0 if leg in ("FL", "RR") else 0.5
                if gait == "static_walk":
                    offset = LEGS.index(leg) / 4
                phase = (time * cadence + offset) % 1
                span = min(speed / (4 * cadence), 0.105)
                if gait in NO_TRANSLATION or gait in ("left", "right"):
                    span = 0.0
                    if gait != "in_place":
                        hip = (0.09 if gait in ("left", "yaw_left") else -0.09) * math.sin(2 * math.pi * phase)
                elif gait == "reverse":
                    span = -span
                elif gait == "turn":
                    span *= 0.65 if leg.endswith("L") else 1.15
                    hip = 0.035 * math.sin(2 * math.pi * phase)
                if phase < 0.58:
                    x = span * (1 - 2 * phase / 0.58)
                else:
                    swing = (phase - 0.58) / 0.42
                    x = -span * math.cos(math.pi * swing)
                    z += (0.073 if gait == "fast" else 0.053) * math.sin(math.pi * swing)**2
            cosine = (x*x + z*z - upper*upper - lower*lower) / (2 * upper * lower)
            knee = -math.acos(max(-1, min(1, cosine)))
            thigh = math.atan2(-x, -z) - math.atan2(lower * math.sin(knee), upper + lower * math.cos(knee))
            angles.update({f"{leg}_hip_joint": hip, f"{leg}_thigh_joint": thigh, f"{leg}_calf_joint": knee})
        return angles

    def pose(self, state, elapsed=0):
        if state is None:
            mode, gait, speed, time, lift, rpy = "idle", "straight", 0, 0, 0, (0, 0, 0)
        else:
            mode, gait, speed = state.mode, state.gait, state.speed
            time = state.received_at + elapsed
            lift = max(0, state.position[2]) if mode == "jump" else 0
            rpy = np.deg2rad(state.attitude)
        angles = self.joint_angles(mode, gait, speed, time, lift)
        if state is not None and state.telemetry is not None:
            angles = {sample.joint: sample.angle for sample in state.motors if sample.angle is not None}
        base = np.eye(4)
        base[:3, :3] = rpy_rotation(rpy)
        frames = {self.root: base}
        for joint in self.joints:
            frame = frames[joint.parent] @ joint.origin
            if joint.axis is not None:
                angle = max(joint.lower, min(joint.upper, angles.get(joint.name, 0)))
                frame[:3, :3] = frame[:3, :3] @ rotation(joint.axis, angle)
            frames[joint.child] = frame
        floor = min(frames[f"{leg}_foot"][2, 3] for leg in LEGS) - 0.022
        for frame in frames.values():
            frame[2, 3] += lift - floor
        return frames


@lru_cache(maxsize=1)
def load_model():
    robot = ET.parse(URDF_PATH).getroot()
    joints_by_parent = {}
    child_links = set()
    for node in robot.findall("joint"):
        name = node.attrib["name"]
        parent_node, child_node = node.find("parent"), node.find("child")
        if parent_node is None or child_node is None:
            raise ValueError(f"关节缺少父连杆或子连杆 {name}")
        parent, child = parent_node.attrib["link"], child_node.attrib["link"]
        axis, low, high = None, 0, 0
        if node.attrib["type"] == "revolute":
            axis = vector(node.find("axis"), "xyz", "1 0 0")
            length = np.linalg.norm(axis)
            if length == 0:
                raise ValueError(f"关节轴长为零 {name}")
            axis /= length
            limit = node.find("limit")
            if limit is None:
                raise ValueError(f"关节缺少限位 {name}")
            low, high = float(limit.attrib["lower"]), float(limit.attrib["upper"])
            if not math.isfinite(low) or not math.isfinite(high) or low > high:
                raise ValueError(f"关节限位无效 {name}")
        elif node.attrib["type"] != "fixed":
            raise ValueError(f"不支持的关节类型 {node.attrib['type']}")
        joints_by_parent.setdefault(parent, []).append(Joint(name, parent, child, origin(node), axis, low, high))
        child_links.add(child)
    links = {link.attrib["name"]: link for link in robot.findall("link")}
    roots = links.keys() - child_links
    if len(roots) != 1:
        raise ValueError("URDF 需要一个根连杆")
    root = roots.pop()
    joints, visited = [], {root}
    pending = [root]
    while pending:
        for joint in joints_by_parent.get(pending.pop(), ()):
            if joint.child in visited:
                raise ValueError(f"URDF 连杆重复 {joint.child}")
            visited.add(joint.child)
            joints.append(joint)
            pending.append(joint.child)
    if visited != set(links):
        raise ValueError("URDF 连杆树未连通")

    visuals = []
    with np.load(MESH_PATH, allow_pickle=False) as meshes:
        for name, link in links.items():
            for visual in link.findall("visual"):
                mesh = visual.find("geometry/mesh")
                if mesh is None:
                    continue
                filename = mesh.attrib["filename"]
                if not filename.startswith("package://go2_description/dae/"):
                    raise ValueError(f"无法解析 Go2 网格 {filename}")
                stem = Path(filename).stem
                matrix = origin(visual)
                matrix[:3, :3] *= vector(mesh, "scale", "1 1 1")
                points = meshes[f"{stem}_points"] @ matrix[:3, :3].T + matrix[:3, 3]
                colors = np.clip(meshes[f"{stem}_colors"], 0, 1) ** (1 / 2.2)
                visuals.append(Visual(name, stem, matrix, points, meshes[f"{stem}_faces"], colors))
    if not visuals:
        raise ValueError("URDF 中没有可显示的 Go2 网格")
    return Go2Model(root, tuple(joints), tuple(visuals))
