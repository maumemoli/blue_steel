"""Headless tests for the Blue Steel single-key shortcut filter.

Run: python releases/maya/BlueSteel/unittest/shortcutKeysUiUt.py

``EditorShortcutMixin`` claims a registered key from an application event
filter, but only while the focus is inside the editor window and not inside a
text-entry widget. These tests load the production mixin in an isolated
package (Maya and the icon/API dependencies are stubbed, like
``workShapesUiUt``) and drive ``_handle_editor_shortcut_event`` with real Qt key
events, so the focus rules and the ``ShortcutOverride`` handling are covered
without Maya.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6 import QtCore, QtGui, QtWidgets
    MAYA_VERSION = 2025
except ImportError:
    from PySide2 import QtCore, QtGui, QtWidgets
    MAYA_VERSION = 2024

UI_PATH = Path(__file__).resolve().parents[1] / "scripts/blue_steel/ui/editor"
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def load_shortcut_modules():
    """Import the production shortcut modules without the Maya editor package."""
    root = "_shortcut_keys_ui_test"
    modules = {}
    for suffix in ("", ".ui", ".ui.editor"):
        module = types.ModuleType(root + suffix)
        module.__path__ = []
        modules[module.__name__] = module
    env = types.ModuleType(root + ".env")
    env.ENVIRONMENT = types.SimpleNamespace(
        VERSION="test",
        SEPARATOR="_",
        ICONS_PATH="",
        MAYA_VERSION=MAYA_VERSION,
        PYTHON_VERSION=3,
        DGA_NODES_SUPPORTED=False,
    )
    modules[env.__name__] = env
    maya = types.ModuleType("maya")
    maya.cmds = types.SimpleNamespace()
    maya.OpenMayaUI = types.ModuleType("maya.OpenMayaUI")
    modules.update({"maya": maya, "maya.OpenMayaUI": maya.OpenMayaUI})
    loaded = {}
    with patch.dict(sys.modules, modules):
        for name in ("qt", "mainWindowMixin", "shortcutMixin"):
            full_name = root + ".ui.editor." + name
            spec = importlib.util.spec_from_file_location(full_name, UI_PATH / (name + ".py"))
            module = importlib.util.module_from_spec(spec)
            sys.modules[full_name] = module
            spec.loader.exec_module(module)
            loaded[name] = module
    return loaded


MODULES = load_shortcut_modules()
Qt = MODULES["qt"].Qt
EditorShortcutMixin = MODULES["shortcutMixin"].EditorShortcutMixin
SHORTCUT_MODULE = MODULES["shortcutMixin"]

KEY_S = QtCore.Qt.Key_S
KEY_D = QtCore.Qt.Key_D


class FakeApplication:
    """Stand in for ``QApplication`` so focus and filter installs are testable.

    ``QApplication.focusWidget`` and the event filter registration cannot be
    monkeypatched on the PySide type, so the mixin module's ``QApplication``
    name is replaced by one instance of this class for the duration of a test.
    """

    def __init__(self):
        self.focus_widget = None
        self.installed = []
        self.removed = []

    def instance(self):
        return self

    def installEventFilter(self, watched):  # noqa: N802
        self.installed.append(watched)

    def removeEventFilter(self, watched):  # noqa: N802
        self.removed.append(watched)

    def focusWidget(self):  # noqa: N802
        return self.focus_widget

    def clear(self):
        self.focus_widget = None
        self.installed = []
        self.removed = []


class FakeMainWindow(EditorShortcutMixin, QtWidgets.QWidget):
    """Minimal window exposing the mixin under test and its status reporting."""

    def __init__(self):
        super().__init__()
        self.status_messages = []
        self.handler_calls = 0

    def _set_status(self, message, *, warning=False, error=False):
        self.status_messages.append({"message": message, "warning": warning, "error": error})

    def key_face_ctrl(self):
        self.handler_calls += 1


def make_event(event_type, key=KEY_S, modifiers=QtCore.Qt.NoModifier, autorep=False):
    """Build a key event of ``event_type`` for ``key``."""
    return QtGui.QKeyEvent(event_type, key, modifiers, "", autorep, 1)


class EditorShortcutMixinTests(unittest.TestCase):
    def setUp(self):
        self.application = FakeApplication()
        self._application_patch = patch.object(SHORTCUT_MODULE, "QApplication", self.application)
        self._application_patch.start()
        self.window = FakeMainWindow()
        self.window.set_shortcut_handler(KEY_S, self.window.key_face_ctrl)

    def tearDown(self):
        self._application_patch.stop()
        self.window.deleteLater()
        APP.processEvents()

    def press(self, widget=None, key=KEY_S, modifiers=QtCore.Qt.NoModifier, autorep=False):
        """Deliver a key press after focusing ``widget`` and return the result."""
        self.application.focus_widget = widget
        return self.window._handle_editor_shortcut_event(
            make_event(QtCore.QEvent.KeyPress, key, modifiers, autorep)
        )

    def test_press_inside_window_runs_handler_once(self):
        self.assertTrue(self.press(self.window))
        self.assertEqual(self.window.handler_calls, 1)

    def test_press_inside_child_widget_runs_handler(self):
        child = QtWidgets.QTreeWidget(self.window)
        self.assertTrue(self.press(child))
        self.assertEqual(self.window.handler_calls, 1)

    def test_shortcut_override_is_consumed_without_running_handler(self):
        self.application.focus_widget = self.window
        event = make_event(QtCore.QEvent.ShortcutOverride)
        self.assertTrue(self.window._handle_editor_shortcut_event(event))
        self.assertTrue(event.isAccepted())
        self.assertEqual(self.window.handler_calls, 0)

    def test_following_key_press_after_override_runs_handler_once(self):
        self.application.focus_widget = self.window
        override = make_event(QtCore.QEvent.ShortcutOverride)
        press = make_event(QtCore.QEvent.KeyPress)
        self.window._handle_editor_shortcut_event(override)
        self.assertTrue(self.window._handle_editor_shortcut_event(press))
        self.assertEqual(self.window.handler_calls, 1)

    def test_modified_press_is_ignored(self):
        self.assertFalse(self.press(self.window, modifiers=QtCore.Qt.ControlModifier))
        self.assertFalse(self.press(self.window, modifiers=QtCore.Qt.ShiftModifier))
        self.assertFalse(self.press(self.window, modifiers=QtCore.Qt.AltModifier))
        self.assertEqual(self.window.handler_calls, 0)

    def test_unregistered_key_is_ignored(self):
        self.assertFalse(self.press(self.window, key=KEY_D))
        self.assertEqual(self.window.handler_calls, 0)

    def test_auto_repeat_is_ignored(self):
        self.assertFalse(self.press(self.window, autorep=True))
        self.assertEqual(self.window.handler_calls, 0)

    def test_press_without_focus_is_ignored(self):
        self.assertFalse(self.press(None))
        self.assertEqual(self.window.handler_calls, 0)

    def test_press_outside_window_is_ignored(self):
        other_window = QtWidgets.QWidget()
        other_window.setWindowTitle("other")
        try:
            self.assertFalse(self.press(other_window))
        finally:
            other_window.deleteLater()
            APP.processEvents()
        self.assertEqual(self.window.handler_calls, 0)

    def test_press_in_line_edit_is_ignored(self):
        line_edit = QtWidgets.QLineEdit(self.window)
        self.assertFalse(self.press(line_edit))
        self.assertEqual(self.window.handler_calls, 0)

    def test_press_in_spin_box_is_ignored(self):
        spin_box = QtWidgets.QSpinBox(self.window)
        self.assertFalse(self.press(spin_box))
        self.assertEqual(self.window.handler_calls, 0)

    def test_handler_error_is_reported_and_consumed(self):
        def failing_handler():
            raise ValueError("boom")

        self.window.set_shortcut_handler(KEY_S, failing_handler)
        self.assertTrue(self.press(self.window))
        self.assertEqual(len(self.window.status_messages), 1)
        self.assertTrue(self.window.status_messages[0]["error"])
        self.assertIn("boom", self.window.status_messages[0]["message"])

    def test_filter_install_and_dispose_are_idempotent(self):
        self.window.install_shortcut_filter()
        self.window.install_shortcut_filter()
        self.assertEqual(self.application.installed, [self.window])
        self.window.dispose_shortcut_filter()
        self.window.dispose_shortcut_filter()
        self.assertEqual(self.application.removed, [self.window])

    def test_reinstalling_after_show_works(self):
        self.window.install_shortcut_filter()
        self.window.dispose_shortcut_filter()
        self.window.install_shortcut_filter()
        self.assertEqual(self.application.installed, [self.window, self.window])


if __name__ == "__main__":
    unittest.main()
