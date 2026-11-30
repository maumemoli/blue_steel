"""Headless tests for the primary keyframe cue drawn by the slider delegate.

Run: python releases/maya/BlueSteel/unittest/primaryKeyCueUiUt.py

The delegate asks its view for a ``key_state_provider`` and paints a
channel-box-like bar on the row: red when the current frame is on a key, light
red when the channel is animated without a key. These tests load the production
delegate in an isolated package (Maya, the editor API, and the icons are
stubbed) and probe the painted pixels, so the cue rules are covered without
Maya.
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

# Every icon the delegate module imports.
ICON_NAMES = (
    "APPLY_SELECTED_DISABLED_ICON",
    "APPLY_SELECTED_ICON",
    "CONNECTED_MESH_DISABLED_ICON",
    "CONNECTED_MESH_ENABLED_ICON",
    "EDIT_ICON",
    "LOCK_OFF_ICON",
    "LOCK_ON_ICON",
    "MUTE_OFF_ICON",
    "MUTE_ON_ICON",
)


def load_ui_modules():
    """Import the production UI modules without bootstrapping the editor package."""
    root = "_primary_key_cue_ui_test"
    modules = {}
    for suffix in ("", ".ui", ".ui.editor", ".ui.common", ".api"):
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
    api = types.ModuleType(root + ".api.editor")
    api.BlueSteelEditor = object
    modules[api.__name__] = api
    icons = types.ModuleType(root + ".ui.common.icons")
    for name in ICON_NAMES:
        setattr(icons, name, QtGui.QIcon())
    modules[icons.__name__] = icons
    maya = types.ModuleType("maya")
    maya.cmds = types.SimpleNamespace()
    maya.OpenMayaUI = types.ModuleType("maya.OpenMayaUI")
    modules.update({"maya": maya, "maya.cmds": maya.cmds, "maya.OpenMayaUI": maya.OpenMayaUI})
    loaded = {}
    with patch.dict(sys.modules, modules):
        for name in ("qt", "constants", "models", "delegates"):
            full_name = root + ".ui.editor." + name
            spec = importlib.util.spec_from_file_location(full_name, UI_PATH / (name + ".py"))
            module = importlib.util.module_from_spec(spec)
            sys.modules[full_name] = module
            spec.loader.exec_module(module)
            loaded[name] = module
    return loaded


UI = load_ui_modules()
Qt = UI["qt"].Qt
Constants = UI["constants"]
Shape = UI["models"].ShapeItemsModel
Delegate = UI["delegates"].SliderItemDelegate
ActiveDelegate = UI["delegates"].ActiveShapesItemDelegate


class KeyStateView(QtWidgets.QListView):
    """Slider view exposing the ``key_state_provider`` hook the delegate reads."""

    key_state_provider = None


class PrimaryKeyCueTests(unittest.TestCase):
    ROW_WIDTH = 320
    ROW_HEIGHT = 24

    def setUp(self):
        self.view = KeyStateView()
        self.model = QtGui.QStandardItemModel()
        item = QtGui.QStandardItem("jawOpen")
        item.setData("jawOpen", Shape.NameRole)
        item.setData("PrimaryShape", Shape.TypeRole)
        item.setData(0.5, Shape.ValueRole)
        item.setData(True, Shape.EditableRole)
        item.setData(False, Shape.IsHeaderRole)
        self.model.appendRow(item)
        self.index = self.model.index(0, 0)
        self.provider_calls = []

    def tearDown(self):
        self.view.deleteLater()
        APP.processEvents()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def option(self):
        option = QtWidgets.QStyleOptionViewItem()
        option.rect = QtCore.QRect(0, 0, self.ROW_WIDTH, self.ROW_HEIGHT)
        option.palette = self.view.palette()
        option.font = self.view.font()
        option.fontMetrics = self.view.fontMetrics()
        return option

    def render(self, delegate, option):
        pixmap = QtGui.QPixmap(self.ROW_WIDTH, self.ROW_HEIGHT)
        pixmap.fill(Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        delegate.paint(painter, option, self.index)
        painter.end()
        return pixmap.toImage()

    def rgb(self, image, point):
        color = QtGui.QColor(image.pixel(point.x(), point.y()))
        return color.red(), color.green(), color.blue()

    def cue_point(self, delegate, option):
        """Return a pixel inside the first cue slot of the row."""
        x = option.rect.left() + delegate._tree_row_indent(self.index) + 1 + 1
        return QtCore.QPoint(x, option.rect.center().y())

    def expected_rgb(self, color_hex):
        color = QtGui.QColor(color_hex)
        return color.red(), color.green(), color.blue()

    def install_state(self, state):
        """Point the view at ``state`` and record the names the delegate asks for."""
        self.view.key_state_provider = self._provider
        self._state = state

    def _provider(self, name):
        self.provider_calls.append(name)
        return self._state

    # ------------------------------------------------------------------
    # Tests
    # ------------------------------------------------------------------
    def test_animated_channel_paints_light_red_cue(self):
        self.install_state(Constants.KEY_STATE_ANIMATED)
        delegate = Delegate(self.view)
        option = self.option()
        image = self.render(delegate, option)
        self.assertEqual(self.rgb(image, self.cue_point(delegate, option)), self.expected_rgb(Constants.KEY_CUE_ANIMATED_COLOR))
        self.assertEqual(self.provider_calls, ["jawOpen"])

    def test_keyed_channel_paints_red_cue(self):
        self.install_state(Constants.KEY_STATE_KEYED)
        delegate = Delegate(self.view)
        option = self.option()
        image = self.render(delegate, option)
        self.assertEqual(self.rgb(image, self.cue_point(delegate, option)), self.expected_rgb(Constants.KEY_CUE_KEYED_COLOR))

    def test_unanimated_row_paints_no_cue(self):
        self.install_state("")
        delegate = Delegate(self.view)
        option = self.option()
        image = self.render(delegate, option)
        cue = self.rgb(image, self.cue_point(delegate, option))
        self.assertNotEqual(cue, self.expected_rgb(Constants.KEY_CUE_ANIMATED_COLOR))
        self.assertNotEqual(cue, self.expected_rgb(Constants.KEY_CUE_KEYED_COLOR))

    def test_view_without_provider_paints_no_cue_and_never_queries(self):
        self.view.key_state_provider = None
        delegate = Delegate(self.view)
        option = self.option()
        image = self.render(delegate, option)
        cue = self.rgb(image, self.cue_point(delegate, option))
        self.assertNotEqual(cue, self.expected_rgb(Constants.KEY_CUE_KEYED_COLOR))
        self.assertEqual(self.provider_calls, [])

    def test_header_rows_never_query_the_provider(self):
        header_index = QtGui.QStandardItem("Group")
        header_index.setData("Group", Shape.NameRole)
        header_index.setData(True, Shape.IsHeaderRole)
        header_index.setData("PrimaryFolder", Shape.TypeRole)
        self.model.appendRow(header_index)
        index = self.model.index(1, 0)
        self.install_state(Constants.KEY_STATE_KEYED)
        delegate = Delegate(self.view)
        option = self.option()
        pixmap = QtGui.QPixmap(self.ROW_WIDTH, self.ROW_HEIGHT)
        pixmap.fill(Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        delegate.paint(painter, option, index)
        painter.end()
        self.assertEqual(self.provider_calls, [])

    def test_provider_error_is_swallowed(self):
        def broken(_name):
            raise ValueError("boom")

        self.view.key_state_provider = broken
        delegate = Delegate(self.view)
        option = self.option()
        image = self.render(delegate, option)
        cue = self.rgb(image, self.cue_point(delegate, option))
        self.assertNotEqual(cue, self.expected_rgb(Constants.KEY_CUE_KEYED_COLOR))

    def test_combo_row_keeps_type_indicator_and_adds_cue(self):
        self.model.setData(self.index, "ComboShape", Shape.TypeRole)
        self.install_state(Constants.KEY_STATE_KEYED)
        delegate = Delegate(self.view)
        option = self.option()
        image = self.render(delegate, option)
        type_point = self.cue_point(delegate, option)
        cue_point = QtCore.QPoint(
            type_point.x() + delegate.KEY_CUE_WIDTH + delegate.KEY_CUE_GAP,
            type_point.y(),
        )
        self.assertEqual(self.rgb(image, type_point), (220, 190, 76))
        self.assertEqual(self.rgb(image, cue_point), self.expected_rgb(Constants.KEY_CUE_KEYED_COLOR))

    def test_active_shapes_delegate_still_draws_the_cue(self):
        self.install_state(Constants.KEY_STATE_ANIMATED)
        delegate = ActiveDelegate(self.view)
        option = self.option()
        image = self.render(delegate, option)
        self.assertEqual(self.rgb(image, self.cue_point(delegate, option)), self.expected_rgb(Constants.KEY_CUE_ANIMATED_COLOR))


if __name__ == "__main__":
    unittest.main()
