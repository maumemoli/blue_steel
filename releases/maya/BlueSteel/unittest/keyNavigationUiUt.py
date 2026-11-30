"""Headless tests for the Previous/Next Keyframe navigation helper.

Run: python releases/maya/BlueSteel/unittest/keyNavigationUiUt.py

``timeNav.step_key_time`` decides which face-control keyframe the Primaries
footer buttons jump to, including the wrap-around at the first and the last
key. The module is pure Python, so it is loaded by path and tested without
Maya, Qt or the editor package.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

TIME_NAV_PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts/blue_steel/ui/editor/timeNav.py"
)

_SPEC = importlib.util.spec_from_file_location("_key_navigation_timeNav", TIME_NAV_PATH)
timeNav = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(timeNav)

step_key_time = timeNav.step_key_time


class StepKeyTimeTests(unittest.TestCase):
    KEYS = [1.0, 12.0, 24.0]

    def test_empty_sequence_returns_none(self):
        self.assertIsNone(step_key_time([], 5.0))
        self.assertIsNone(step_key_time([], 5.0, -1))

    def test_next_from_between_keys(self):
        self.assertEqual(step_key_time(self.KEYS, 5.0), 12.0)

    def test_previous_from_between_keys(self):
        self.assertEqual(step_key_time(self.KEYS, 5.0, -1), 1.0)

    def test_next_from_exactly_on_a_key_skips_it(self):
        self.assertEqual(step_key_time(self.KEYS, 12.0), 24.0)

    def test_previous_from_exactly_on_a_key_skips_it(self):
        self.assertEqual(step_key_time(self.KEYS, 12.0, -1), 1.0)

    def test_next_after_last_key_wraps_to_first(self):
        self.assertEqual(step_key_time(self.KEYS, 24.0), 1.0)
        self.assertEqual(step_key_time(self.KEYS, 99.0), 1.0)

    def test_previous_before_first_key_wraps_to_last(self):
        self.assertEqual(step_key_time(self.KEYS, 1.0, -1), 24.0)
        self.assertEqual(step_key_time(self.KEYS, -4.0, -1), 24.0)

    def test_single_key_always_resolves_to_that_key(self):
        self.assertEqual(step_key_time([7.0], 3.0), 7.0)
        self.assertEqual(step_key_time([7.0], 7.0, -1), 7.0)

    def test_unsorted_and_duplicated_input(self):
        keys = [24.0, 1.0, 12.0, 12.0]
        self.assertEqual(step_key_time(keys, 5.0), 12.0)
        self.assertEqual(step_key_time(keys, 20.0, -1), 12.0)

    def test_fractional_frames(self):
        keys = [1.5, 10.25, 20.0]
        self.assertEqual(step_key_time(keys, 2.0), 10.25)
        self.assertEqual(step_key_time(keys, 10.25), 20.0)
        self.assertEqual(step_key_time(keys, 10.25, -1), 1.5)

    def test_sub_frame_tolerance_treats_current_key_as_on_the_key(self):
        # A frame stored as 12.0000001 must still behave like "on key 12".
        keys = [1.0, 12.0, 24.0]
        self.assertEqual(step_key_time(keys, 12.0000001), 24.0)
        self.assertEqual(step_key_time(keys, 11.9999999, -1), 1.0)

    def test_direction_default_is_forward(self):
        self.assertEqual(step_key_time(self.KEYS, 5.0), step_key_time(self.KEYS, 5.0, 1))

    def test_large_direction_values_keep_their_sign(self):
        self.assertEqual(step_key_time(self.KEYS, 5.0, 7), 12.0)
        self.assertEqual(step_key_time(self.KEYS, 5.0, -7), 1.0)


if __name__ == "__main__":
    unittest.main()
