import unittest
from dataclasses import replace

import numpy as np

from go2_model import LEGS, load_model
from motion_control import RobotState


class Go2ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = load_model()

    def test_meshes_and_joint_tree_match_go2(self):
        self.assertEqual(self.model.root, "base")
        self.assertEqual(sum(joint.axis is not None for joint in self.model.joints), 12)
        self.assertEqual(len(self.model.visuals), 17)
        pose = self.model.pose(None)
        self.assertTrue(all(visual.link in pose and len(visual.faces) > 0 for visual in self.model.visuals))

    def test_each_gait_changes_leg_pose_within_urdf_limits(self):
        state = RobotState(1, 0, "walk", "", 0.65, (0, 0, 0), (0, 0, 0), False)
        for gait in ("straight", "fast", "turn", "in_place"):
            with self.subTest(gait=gait):
                sample = replace(state, gait=gait, speed=0.0 if gait == "in_place" else state.speed)
                poses = [self.model.pose(sample, elapsed) for elapsed in np.arange(0, 0.8, 0.04)]
                for leg in LEGS:
                    feet = np.array([pose[f"{leg}_foot"][:3, 3] for pose in poses])
                    self.assertGreater(np.ptp(feet[:, 2]), 0.035)
                if gait == "in_place":
                    self.assertEqual(sample.position, (0, 0, 0))
                    np.testing.assert_allclose(poses[0]["base"][:2, 3], 0)
                for elapsed in np.arange(0, 0.8, 0.04):
                    angles = self.model.joint_angles("walk", gait, sample.speed, elapsed, 0)
                    for joint in self.model.joints:
                        if joint.axis is not None:
                            self.assertGreaterEqual(angles[joint.name], joint.lower)
                            self.assertLessEqual(angles[joint.name], joint.upper)

    def test_stand_idle_yaw_and_jump_follow_state(self):
        state = RobotState(1, 0, "stand", "", 0, (0, 0, 0), (0, 0, 0), True)
        upright = self.model.pose(state)
        idle = self.model.pose(replace(state, mode="idle"))
        turned = self.model.pose(replace(state, attitude=(0, 0, 90)))
        jump = self.model.pose(replace(state, mode="jump", position=(0, 0, 0.12), stopped=False))
        self.assertGreater(upright["base"][2, 3], idle["base"][2, 3])
        np.testing.assert_allclose(turned["base"][:3, 0], (0, 1, 0), atol=1e-9)
        self.assertGreater(min(jump[f"{leg}_foot"][2, 3] for leg in LEGS), 0.12)
