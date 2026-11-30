"""Real-Maya cue regression tests; run mayapy -m unittest faceCtrlKeyActivityUt.

Uses a disposable control, not the user's scene. No QWidget is constructed.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
try:
    from PySide6 import QtCore, QtWidgets
except ImportError:
    from PySide2 import QtCore, QtWidgets
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def setUpModule() -> None:
    global cmds, Tracker, layout
    from maya import cmds
    if not hasattr(cmds, 'about'):
        import maya.standalone
        maya.standalone.initialize(name='python')
    from blue_steel.api.trackers import ControllerTracker
    from blue_steel.ui.editor import controllerLayoutWindow
    Tracker = ControllerTracker
    layout = controllerLayoutWindow


def dispatch() -> None:
    """Dispatch one throttled update without sleeping or polling."""
    loop = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(40, loop.quit)
    loop.exec() if hasattr(loop, 'exec') else loop.exec_()


class KeyActivityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.old_time = cmds.currentTime(q=True)
        self.old_auto = cmds.autoKeyframe(q=True, state=True)
        cmds.autoKeyframe(state=False)
        self.ctrl = cmds.createNode('transform', name='cueRegression_CTRL#')
        for name in ('a', 'b', 'plain'):
            cmds.addAttr(self.ctrl, ln=name, at='double', k=True)
        for name in ('a', 'b'):
            cmds.setKeyframe(self.ctrl, at=name, t=1, v=0.25)
            cmds.setKeyframe(self.ctrl, at=name, t=10, v=0.75)
        cmds.currentTime(1)
        self.tracker = Tracker(self.ctrl, track_keys=True)
        self.states = []
        self.tracker.keyStateChanged.connect(self.states.append)
        self.tracker.start()
        self.tracker._key_poll_timer.stop()  # Prove writes work without polling.
        self.states.clear()

    def tearDown(self) -> None:
        self.tracker.kill()
        curves = cmds.listConnections(self.ctrl, s=True, d=False, type='animCurve') or []
        cmds.delete([self.ctrl] + curves)
        cmds.currentTime(self.old_time)
        cmds.autoKeyframe(state=self.old_auto)

    def test_pose_at_key_changes_to_light_red_and_restores(self) -> None:
        for name in ('a', 'b', 'plain'):
            cmds.setAttr(self.ctrl + '.' + name, 0.8)
        dispatch()
        self.assertEqual(self.states, [{'a': 'animated', 'b': 'animated'}])
        cmds.setAttr(self.ctrl + '.a', 0.25)
        dispatch()
        self.assertEqual(self.states[-1], {'a': 'keyed', 'b': 'animated'})

    def test_drag_checks_dirty_channel_only_without_signature_scan(self) -> None:
        with patch.object(self.tracker, '_node_key_signature', side_effect=AssertionError('scan')):
            with patch.object(self.tracker, '_emit_key_states', wraps=self.tracker._emit_key_states) as emit:
                for i in range(50):
                    cmds.setAttr(self.ctrl + '.a', 0.5 + i / 1000)
                dispatch()
                self.assertEqual(emit.call_count, 1)
                self.assertEqual(emit.call_args.args[0], {'a'})
        self.assertEqual(self.states[-1]['a'], 'animated')

    def test_unchanged_cue_does_not_repaint_on_each_mouse_move(self) -> None:
        cmds.setAttr(self.ctrl + '.a', 0.5)
        dispatch()
        self.states.clear()
        cmds.setAttr(self.ctrl + '.a', 0.6)
        dispatch()
        self.assertEqual(self.states, [])

    def test_value_tolerance(self) -> None:
        cmds.setAttr(self.ctrl + '.a', 0.25 + 1e-8)
        dispatch()
        self.assertEqual(self.states, [])

    def test_numeric_attribute_signal_has_actual_value(self) -> None:
        events = []
        self.tracker.attributeChanged.connect(lambda name, value: events.append((name, value)))
        cmds.setAttr(self.ctrl + '.a', 0.5)
        self.assertIn(('a', 0.5), events)

    def test_stop_cancels_pending_update_and_restart_recovers(self) -> None:
        cmds.setAttr(self.ctrl + '.a', 0.8)
        self.tracker.stop()
        dispatch()
        self.assertEqual(self.states, [])
        self.tracker.start()
        self.assertEqual(self.states[-1]['a'], 'animated')

    def test_deferred_consumer_does_not_read_plug_inside_callback(self) -> None:
        other = Tracker(self.ctrl, read_values=False)
        events = []
        try:
            other.attributeChanged.connect(lambda name, value: events.append((name, value)))
            other.start()
            with patch.object(other, '_get_plug_value', side_effect=AssertionError('synchronous read')):
                cmds.setAttr(self.ctrl + '.a', 0.8)
            self.assertEqual(events, [('a', None)])
        finally:
            other.kill()

    def test_attribute_only_tracker_does_not_schedule_key_work(self) -> None:
        other = Tracker(self.ctrl)
        try:
            other.start()
            cmds.setAttr(self.ctrl + '.a', 0.8)
            self.assertFalse(other._key_activity_timer.isActive())
        finally:
            other.kill()

    def test_scrub_off_key_and_back(self) -> None:
        cmds.currentTime(5)
        dispatch()
        self.assertEqual(self.states[-1]['a'], 'animated')
        cmds.currentTime(10)
        dispatch()
        self.assertEqual(self.states[-1]['a'], 'keyed')

    def test_poll_detects_key_value_edit_with_same_key_times(self) -> None:
        before = self.tracker._cached_key_signature
        cmds.keyframe(self.ctrl, at='a', e=True, t=(1, 1), vc=0.9)
        self.assertNotEqual(before, self.tracker._node_key_signature())
        self.tracker._poll_key_cache()
        self.assertEqual(self.tracker._key_values_by_attribute['a'][1], 0.9)

    def test_poll_detects_equal_opposite_key_moves(self) -> None:
        before = self.tracker._cached_key_signature
        cmds.keyframe(self.ctrl, at='a', e=True, t=(1, 1), tc=2)
        cmds.keyframe(self.ctrl, at='a', e=True, t=(10, 10), tc=9)
        self.assertNotEqual(before, self.tracker._node_key_signature())
        self.tracker._poll_key_cache()
        self.assertEqual(self.tracker._key_times_by_attribute['a'], {2, 9})

    def test_explicit_key_refresh_restores_red_after_pose(self) -> None:
        cmds.setAttr(self.ctrl + '.a', 0.8)
        dispatch()
        cmds.setKeyframe(self.ctrl, at='a')
        self.tracker.refresh_key_states()
        self.assertEqual(self.states[-1]['a'], 'keyed')

    def test_nonkeyable_animated_channel_is_in_signature(self) -> None:
        cmds.setAttr(self.ctrl + '.a', keyable=False)
        before = self.tracker._node_key_signature()
        cmds.keyframe(self.ctrl, at='a', e=True, t=(1, 1), vc=0.9)
        self.assertNotEqual(before, self.tracker._node_key_signature())


class LayoutBatchTests(unittest.TestCase):
    def test_callback_burst_schedules_one_timer(self) -> None:
        timer = QtCore.QTimer()
        timer.setSingleShot(True)
        timer.setInterval(16)
        calls = []
        timer.timeout.connect(lambda: calls.append(1))
        host = SimpleNamespace(isVisible=lambda: True, _value_refresh_timer=timer)
        for _ in range(100):
            layout.ControllerLayoutWindow._on_external_attr_changed(host)
        dispatch()
        self.assertEqual(calls, [1])

    def test_shared_bindings_read_once_and_unchanged_widgets_not_updated(self) -> None:
        class Slider:
            def __init__(self) -> None:
                self.primary_attr = 'a'
                self.two_way = False
                self.value = 0.25
                self.set_value = Mock()
            def is_interacting(self) -> bool:
                return False
        sliders = [Slider() for _ in range(50)]
        host = SimpleNamespace(canvas=SimpleNamespace(controllers=lambda: sliders),
                               _get_attr_value=Mock(return_value=0.25))
        with patch.object(layout, 'SliderControllerWidget', Slider):
            layout.ControllerLayoutWindow._refresh_controller_values_from_attrs(host)
        host._get_attr_value.assert_called_once_with('a')
        for slider in sliders:
            slider.set_value.assert_not_called()

    def test_geometry_drag_does_not_rebuild_callbacks_or_settings(self) -> None:
        host = SimpleNamespace(_edit_mode=True,
                               _rebuild_attr_script_jobs=Mock(),
                               _refresh_settings_panel_from_selected=Mock())
        layout.ControllerLayoutWindow._on_canvas_changed(host)
        host._rebuild_attr_script_jobs.assert_not_called()
        host._refresh_settings_panel_from_selected.assert_not_called()

    def test_value_drag_does_not_refresh_hidden_settings(self) -> None:
        class Slider:
            value = 0.4
        slider = Slider()
        host = SimpleNamespace(_edit_mode=False, _suspend_attr_push=False,
            canvas=SimpleNamespace(last_changed_controller=lambda: slider,
                                   selected_controllers=lambda: [slider]),
            _apply_controller_to_attrs=Mock(), _refresh_settings_panel_from_selected=Mock())
        with patch.object(layout, 'SliderControllerWidget', Slider):
            layout.ControllerLayoutWindow._on_canvas_changed(host)
        host._apply_controller_to_attrs.assert_called_once_with(slider)
        host._refresh_settings_panel_from_selected.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
