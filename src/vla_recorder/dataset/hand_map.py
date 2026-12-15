"""Outbound command conversion only. Never apply to sensor feedback."""

import numpy as np


class SG100HardwareMap:
    gain = np.array([1.0, 1.0, 1.0, -1.0, 1.0, 1.0, -1.0, 1.0, -1.0, 1.0, 1.0])
    offset_rad = np.zeros(11)
