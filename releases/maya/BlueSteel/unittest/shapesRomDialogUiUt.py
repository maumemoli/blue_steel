"""Headless tests for the Create Shapes ROM dialog.

Run: python releases/maya/BlueSteel/unittest/shapesRomDialogUiUt.py

The dialog is loaded from the production module inside an isolated package
where Maya and the surrounding Blue Steel editor package are stubbed, so the
level grouping, the checkbox buttons, the search filter and the numeric
parameters can be exercised without Maya (the pattern of
``workShapesUiUt`` and ``shortcutKeysUiUt``).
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


def load_dialog_modules():
    """Import the production dialog modules without the Maya editor package."""
    root = "_shapes_rom_ui_test"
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
    maya.OpenMayaUI = types.ModuleType("maya.OpenMayaUI")
    modules.update({"maya": maya, "maya.OpenMayaUI": maya.OpenMayaUI})
    loaded = {}
    with patch.dict(sys.modules, modules):
        for name in ("qt", "constants", "widgets", "shapesRomDialog"):
            full_name = root + ".ui.editor." + name
            spec = importlib.util.spec_from_file_location(full_name, UI_PATH / (name + ".py"))
            module = importlib.util.module_from_spec(spec)
            sys.modules[full_name] = module
            spec.loader.exec_module(module)
            loaded[name] = module
    return loaded


DIALOG_MODULE = load_dialog_modules()["shapesRomDialog"]
ShapesRomDialog = DIALOG_MODULE.ShapesRomDialog
Qt = QtCore.Qt


class FakeShape:
    """Minimal stand-in for ``blue_steel.logic.shape.Shape``."""

    def __init__(self, name: str, level: int, shape_type: str) -> None:
        self.name = name
        self.level = level
        self.type = shape_type

    def __str__(self) -> str:
        return self.name


def make_shapes():
    """Return the display-sorted shape list used by every test.

    Order mirrors ``ShapeList.sort_for_display``: primaries with their
    inbetweens first, then the combo shapes with their combo inbetweens.
    """
    return [
        FakeShape("jawOpen", 1, "PrimaryShape"),
        FakeShape("jawOpen50", 1, "InbetweenShape"),
        FakeShape("lipCornerPuller", 1, "PrimaryShape"),
        FakeShape("jawOpen_lipCornerPuller", 2, "ComboShape"),
        FakeShape("jawOpen50_lipCornerPuller50", 2, "ComboInbetweenShape"),
    ]


class ShapesRomDialogTest(unittest.TestCase):
    """Behavior of the checklist, the buttons, the search and the parameters."""

    def setUp(self) -> None:
        self.dialog = ShapesRomDialog(make_shapes())

    def tearDown(self) -> None:
        self.dialog.close()
        self.dialog.deleteLater()

    def check_state(self, shape_name: str):
        return self.dialog.shape_items()[shape_name].checkState(0)

    # checklist -----------------------------------------------------
    def test_shapes_are_grouped_by_level_and_all_checked(self):
        levels = self.dialog.level_items()
        self.assertEqual([1, 2], sorted(levels))
        self.assertEqual("Level 1 (3)", levels[1].text(0))
        self.assertEqual("Level 2 (2)", levels[2].text(0))
        self.assertEqual(
            ["jawOpen", "jawOpen50", "lipCornerPuller",
             "jawOpen_lipCornerPuller", "jawOpen50_lipCornerPuller50"],
            self.dialog.shape_names(),
        )
        self.assertEqual(self.dialog.shape_names(), self.dialog.selected_shape_names())
        for level_item in levels.values():
            self.assertEqual(Qt.Checked, level_item.checkState(0))
            self.assertTrue(level_item.isExpanded())

    def test_level_check_state_drives_children(self):
        levels = self.dialog.level_items()
        levels[1].setCheckState(0, Qt.Unchecked)
        for name in ("jawOpen", "jawOpen50", "lipCornerPuller"):
            self.assertEqual(Qt.Unchecked, self.check_state(name))
        self.assertEqual(Qt.Checked, self.check_state("jawOpen_lipCornerPuller"))

        levels[1].setCheckState(0, Qt.Checked)
        for name in ("jawOpen", "jawOpen50", "lipCornerPuller"):
            self.assertEqual(Qt.Checked, self.check_state(name))

    def test_partially_checked_level_is_reported(self):
        self.dialog.shape_items()["jawOpen50"].setCheckState(0, Qt.Unchecked)
        self.assertEqual(Qt.PartiallyChecked, self.dialog.level_items()[1].checkState(0))
        self.assertNotIn("jawOpen50", self.dialog.selected_shape_names())

    # buttons -------------------------------------------------------
    def test_none_and_all_buttons_toggle_every_checkbox(self):
        self.dialog.deselect_all_button.click()
        self.assertEqual([], self.dialog.selected_shape_names())
        for level_item in self.dialog.level_items().values():
            self.assertEqual(Qt.Unchecked, level_item.checkState(0))

        self.dialog.select_all_button.click()
        self.assertEqual(self.dialog.shape_names(), self.dialog.selected_shape_names())
        for level_item in self.dialog.level_items().values():
            self.assertEqual(Qt.Checked, level_item.checkState(0))

    def test_exclude_inbetweens_unchecks_only_inbetweens(self):
        self.dialog.exclude_inbetweens_button.click()
        self.assertEqual(Qt.Unchecked, self.check_state("jawOpen50"))
        self.assertEqual(Qt.Unchecked, self.check_state("jawOpen50_lipCornerPuller50"))
        self.assertEqual(Qt.Checked, self.check_state("jawOpen"))
        self.assertEqual(Qt.Checked, self.check_state("lipCornerPuller"))
        self.assertEqual(Qt.Checked, self.check_state("jawOpen_lipCornerPuller"))
        self.assertEqual(
            ["jawOpen", "lipCornerPuller", "jawOpen_lipCornerPuller"],
            self.dialog.selected_shape_names(),
        )

    def test_set_checked_shapes_selects_only_the_given_names(self):
        self.dialog.set_checked_shapes(["jawOpen50", "jawOpen_lipCornerPuller"])
        self.assertEqual(
            ["jawOpen50", "jawOpen_lipCornerPuller"],
            self.dialog.selected_shape_names(),
        )

    # search --------------------------------------------------------
    def test_search_hides_rows_and_empty_levels(self):
        self.dialog.shapes_search.setText("lip")
        self.assertEqual(
            ["lipCornerPuller", "jawOpen_lipCornerPuller", "jawOpen50_lipCornerPuller50"],
            self.dialog.visible_shape_names(),
        )
        self.assertFalse(self.dialog.level_items()[1].isHidden())
        self.assertFalse(self.dialog.level_items()[2].isHidden())

        self.dialog.shapes_search.setText("nope")
        self.assertEqual([], self.dialog.visible_shape_names())
        self.assertTrue(self.dialog.level_items()[1].isHidden())
        self.assertTrue(self.dialog.level_items()[2].isHidden())

        self.dialog.shapes_search.clear()
        self.assertEqual(self.dialog.shape_names(), self.dialog.visible_shape_names())
        self.assertFalse(self.dialog.level_items()[1].isHidden())
        self.assertFalse(self.dialog.level_items()[2].isHidden())

    def test_search_uses_any_of_the_committed_terms(self):
        self.dialog.shapes_search.searchChanged.emit(["jawOpen50"])
        self.assertEqual(
            ["jawOpen50", "jawOpen50_lipCornerPuller50"],
            self.dialog.visible_shape_names(),
        )

    # parameters ----------------------------------------------------
    def test_parameter_defaults(self):
        self.assertEqual(0, self.dialog.start_frame())
        self.assertEqual(10, self.dialog.frame_length())
        self.assertEqual(1, self.dialog.pose_length())

    def test_start_frame_accepts_zero_and_negative_frames(self):
        for frame in (0, -12, 240):
            self.dialog.start_frame_spin.setValue(frame)
            self.assertEqual(frame, self.dialog.start_frame())

    def test_spacing_and_hold_never_go_below_one(self):
        for spin in (self.dialog.frame_length_spin, self.dialog.pose_length_spin):
            self.assertEqual(1, spin.minimum())
            spin.setValue(0)
            self.assertEqual(1, spin.value())
        self.assertEqual(1, self.dialog.frame_length())
        self.assertEqual(1, self.dialog.pose_length())

    # accept gate ---------------------------------------------------
    def test_create_is_blocked_without_a_checked_shape(self):
        self.dialog.deselect_all_button.click()
        self.dialog.create_button.click()
        self.assertNotEqual(QtWidgets.QDialog.Accepted, self.dialog.result())
        # ``isHidden`` instead of ``isVisible``: the dialog is never shown, so
        # its children are not visible even when the label is not hidden.
        self.assertFalse(self.dialog.warning_label.isHidden())

        self.dialog.select_all_button.click()
        self.assertTrue(self.dialog.warning_label.isHidden())
        self.dialog.create_button.click()
        self.assertEqual(QtWidgets.QDialog.Accepted, self.dialog.result())


if __name__ == "__main__":
    unittest.main(verbosity=2)
