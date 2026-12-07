"""Dialog that collects the settings used to build a shape range of motion.

The checklist mirrors the "Propagate to Active Shapes" dialog: every shape of
the active editor is listed under its level, each row carries a checkbox, the
level rows check/uncheck their children and show a partial state, and a token
search bar filters the list the same way the Primaries and Shapes panels do.
The buttons under the list act on the checkboxes only, and the numeric fields
feed :meth:`blue_steel.api.editor.BlueSteelEditor.create_shapes_rom`.

Example:
    >>> from blue_steel.ui.editor.shapesRomDialog import ShapesRomDialog
    >>> dialog = ShapesRomDialog(editor.get_all_shapes().sort_for_display())
    >>> if dialog.exec():
    ...     print(dialog.selected_shape_names(), dialog.start_frame())
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence

from .qt import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
    QHeaderView,
    Qt,
)
from .widgets import TokenSearchBar

INBETWEEN_SHAPE_TYPES = ("InbetweenShape", "ComboInbetweenShape")
"""tuple[str, str]: Shape types the "Exclude Inbetweens" button unchecks."""

DEFAULT_START_FRAME = 0
"""int: First frame of the ROM when the dialog opens."""

DEFAULT_FRAME_LENGTH = 10
"""int: Distance between the neutral pose and the next shape pose."""

DEFAULT_POSE_LENGTH = 1
"""int: Frames each posed shape is held."""


class ShapesRomDialog(QDialog):
    """Collect the shapes and the timing of a shape range of motion.

    Attributes:
        shapes_search (TokenSearchBar): Search field filtering the checklist.
        shapes_tree (QTreeWidget): Level-grouped checkable shape list.
        start_frame_spin (QSpinBox): First frame of the ROM.
        frame_length_spin (QSpinBox): Frames between two poses.
        pose_length_spin (QSpinBox): Frames each pose is held.
        select_all_button (QPushButton): Checks every shape.
        deselect_all_button (QPushButton): Unchecks every shape.
        exclude_inbetweens_button (QPushButton): Unchecks the inbetweens.
        warning_label (QLabel): Accept-blocked message, hidden by default.
        create_button (QPushButton): Accept button of the button box.

    Example:
        >>> dialog = ShapesRomDialog(editor.get_all_shapes().sort_for_display())
        >>> dialog.start_frame(), dialog.frame_length(), dialog.pose_length()
        (0, 10, 1)
    """

    SHAPE_NAME_ROLE = Qt.UserRole
    """int: Item role holding the shape name of a leaf row."""

    SHAPE_TYPE_ROLE = Qt.UserRole + 1
    """int: Item role holding the ``Shape.type`` of a leaf row."""

    LEVEL_ROLE = Qt.UserRole + 2
    """int: Item role holding the level number of a level row."""

    def __init__(self, shapes: Optional[Sequence] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Create Shapes ROM")
        self.setMinimumWidth(420)
        self._shapes = [shape for shape in (shapes or []) if shape is not None]
        self._level_items: Dict[int, QTreeWidgetItem] = {}
        self._shape_items: Dict[str, QTreeWidgetItem] = {}
        self._search_terms: List[str] = []
        # Checkbox writes are mirrored through several widgets; the flag stops
        # the mirrored writes from re-entering the itemChanged handler.
        self._syncing = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self._parameters_form = QFormLayout()
        self.start_frame_spin = QSpinBox(self)
        self.start_frame_spin.setRange(-100000, 100000)
        self.start_frame_spin.setValue(DEFAULT_START_FRAME)
        self.start_frame_spin.setToolTip(
            "Frame the ROM starts on. Any integer works, negative frames included."
        )
        self._parameters_form.addRow("Start Frame", self.start_frame_spin)

        self.frame_length_spin = QSpinBox(self)
        self.frame_length_spin.setRange(1, 10000)
        self.frame_length_spin.setValue(DEFAULT_FRAME_LENGTH)
        self.frame_length_spin.setToolTip(
            "Frames between the neutral pose and the pose of each shape."
        )
        self._parameters_form.addRow("Frame Spacing", self.frame_length_spin)

        self.pose_length_spin = QSpinBox(self)
        self.pose_length_spin.setRange(1, 10000)
        self.pose_length_spin.setValue(DEFAULT_POSE_LENGTH)
        self.pose_length_spin.setToolTip(
            "Frames each pose is held. 1 keys the pose on a single frame."
        )
        self._parameters_form.addRow("Pose Hold", self.pose_length_spin)
        layout.addLayout(self._parameters_form)

        self.hint_label = QLabel(
            "The existing face control animation on every primary channel is "
            "broken before the ROM is keyed.",
            self,
        )
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        self.shapes_search = TokenSearchBar("Search shapes...", self)
        layout.addWidget(self.shapes_search)

        self.shapes_tree = QTreeWidget(self)
        self.shapes_tree.setColumnCount(1)
        self.shapes_tree.setHeaderLabels(["Shapes"])
        self.shapes_tree.setRootIsDecorated(True)
        self.shapes_tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.shapes_tree.setMinimumHeight(220)
        tree_header = self.shapes_tree.header()
        tree_header.setSectionResizeMode(0, QHeaderView.Stretch)
        tree_header.setStretchLastSection(True)
        layout.addWidget(self.shapes_tree, 1)
        self._build_shape_items()

        actions_layout = QHBoxLayout()
        actions_layout.setContentsMargins(0, 0, 0, 0)
        actions_layout.setSpacing(4)
        self.select_all_button = QPushButton("All", self)
        self.select_all_button.setToolTip("Check every shape in the list.")
        actions_layout.addWidget(self.select_all_button)
        self.deselect_all_button = QPushButton("None", self)
        self.deselect_all_button.setToolTip("Uncheck every shape in the list.")
        actions_layout.addWidget(self.deselect_all_button)
        self.exclude_inbetweens_button = QPushButton("Exclude Inbetweens", self)
        self.exclude_inbetweens_button.setToolTip(
            "Uncheck the inbetween and combo inbetween shapes."
        )
        actions_layout.addWidget(self.exclude_inbetweens_button)
        actions_layout.addStretch(1)
        layout.addLayout(actions_layout)

        self.warning_label = QLabel("", self)
        self.warning_label.setStyleSheet("color: #d9534f;")
        self.warning_label.setWordWrap(True)
        self.warning_label.setVisible(False)
        layout.addWidget(self.warning_label)

        self._button_box = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
            parent=self,
        )
        self.create_button = self._button_box.button(QDialogButtonBox.Ok)
        self.create_button.setText("Create Animation")
        self.create_button.setAutoDefault(False)
        self.cancel_button = self._button_box.button(QDialogButtonBox.Cancel)
        self.cancel_button.setText("Cancel")
        self.cancel_button.setAutoDefault(False)
        self._button_box.accepted.connect(self._accept_if_shapes_selected)
        self._button_box.rejected.connect(self.reject)
        layout.addWidget(self._button_box)

        self.select_all_button.clicked.connect(lambda _checked=False: self._set_all_checked(True))
        self.deselect_all_button.clicked.connect(lambda _checked=False: self._set_all_checked(False))
        self.exclude_inbetweens_button.clicked.connect(
            lambda _checked=False: self._exclude_inbetweens()
        )
        self.shapes_search.searchChanged.connect(self._on_search_changed)
        self.shapes_tree.itemChanged.connect(self._on_item_changed)

    # ------------------------------------------------------------------
    # checklist construction
    # ------------------------------------------------------------------
    def _build_shape_items(self) -> None:
        """Group the shapes by level and fill the checklist."""
        shapes_by_level: Dict[int, List] = {}
        for shape in self._shapes:
            level = int(getattr(shape, "level", 0) or 0)
            shapes_by_level.setdefault(level, []).append(shape)

        checkable_flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable
        for level in sorted(shapes_by_level):
            level_shapes = shapes_by_level[level]
            level_item = QTreeWidgetItem([f"Level {level} ({len(level_shapes)})"])
            level_item.setFlags(checkable_flags)
            level_item.setCheckState(0, Qt.Checked)
            level_item.setData(0, self.LEVEL_ROLE, level)
            level_font = level_item.font(0)
            level_font.setBold(True)
            level_item.setFont(0, level_font)
            self.shapes_tree.addTopLevelItem(level_item)
            for shape in level_shapes:
                shape_name = str(shape)
                shape_item = QTreeWidgetItem([shape_name])
                shape_item.setFlags(checkable_flags)
                shape_item.setCheckState(0, Qt.Checked)
                shape_item.setData(0, self.SHAPE_NAME_ROLE, shape_name)
                shape_item.setData(0, self.SHAPE_TYPE_ROLE, str(getattr(shape, "type", "")))
                level_item.addChild(shape_item)
                self._shape_items[shape_name] = shape_item
            level_item.setExpanded(True)
            self._level_items[level] = level_item

    # ------------------------------------------------------------------
    # checkbox handling
    # ------------------------------------------------------------------
    def _leaf_items(self) -> List[QTreeWidgetItem]:
        """Return the shape rows in list order."""
        items = []
        for level_item in self._level_items.values():
            for child_index in range(level_item.childCount()):
                items.append(level_item.child(child_index))
        return items

    def _selected_leaf_items(self) -> List[QTreeWidgetItem]:
        """Return the shape rows currently selected in the view."""
        return [item for item in self.shapes_tree.selectedItems() if item.childCount() == 0]

    def _refresh_level_states(self) -> None:
        """Mirror the children check states onto their level row."""
        for level_item in self._level_items.values():
            child_states = [
                level_item.child(index).checkState(0)
                for index in range(level_item.childCount())
            ]
            if not child_states:
                continue
            if all(state == Qt.Checked for state in child_states):
                level_item.setCheckState(0, Qt.Checked)
            elif all(state == Qt.Unchecked for state in child_states):
                level_item.setCheckState(0, Qt.Unchecked)
            else:
                level_item.setCheckState(0, Qt.PartiallyChecked)

    def _on_item_changed(self, item: QTreeWidgetItem, _column: int) -> None:
        """Apply a clicked check state to the level or to the sibling selection."""
        if self._syncing:
            return
        self._syncing = True
        try:
            state = item.checkState(0)
            if item.childCount() > 0:
                checked = state != Qt.Unchecked
                for index in range(item.childCount()):
                    item.child(index).setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
            elif item.isSelected():
                checked = state == Qt.Checked
                for other_item in self._selected_leaf_items():
                    if other_item is item:
                        continue
                    other_item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
            self._refresh_level_states()
        finally:
            self._syncing = False
        if self.selected_shape_names():
            self._clear_warning()

    def _set_all_checked(self, checked: bool) -> None:
        """Check or uncheck every shape row."""
        self._syncing = True
        try:
            for item in self._leaf_items():
                item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
            self._refresh_level_states()
        finally:
            self._syncing = False
        self._clear_warning()

    def _exclude_inbetweens(self) -> None:
        """Uncheck the inbetween and combo inbetween rows."""
        self._syncing = True
        try:
            for item in self._leaf_items():
                shape_type = str(item.data(0, self.SHAPE_TYPE_ROLE) or "")
                if shape_type in INBETWEEN_SHAPE_TYPES:
                    item.setCheckState(0, Qt.Unchecked)
            self._refresh_level_states()
        finally:
            self._syncing = False
        self._clear_warning()

    # ------------------------------------------------------------------
    # search
    # ------------------------------------------------------------------
    def _on_search_changed(self, terms) -> None:
        """Store the normalized search terms and re-filter the checklist."""
        self._search_terms = [
            str(term).strip().lower() for term in (terms or []) if str(term).strip()
        ]
        self._apply_search_filter()

    def _shape_matches(self, shape_item: QTreeWidgetItem) -> bool:
        """Return whether a shape row matches every active search term."""
        if not self._search_terms:
            return True
        name = str(shape_item.data(0, self.SHAPE_NAME_ROLE) or "").lower()
        return any(term in name for term in self._search_terms)

    def _apply_search_filter(self) -> None:
        """Hide the rows and the level groups that do not match the search."""
        has_terms = bool(self._search_terms)
        for level_item in self._level_items.values():
            visible_children = 0
            for index in range(level_item.childCount()):
                shape_item = level_item.child(index)
                matches = self._shape_matches(shape_item)
                shape_item.setHidden(not matches)
                if matches:
                    visible_children += 1
            level_item.setHidden(visible_children == 0)
            if has_terms and visible_children:
                level_item.setExpanded(True)

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def level_items(self) -> Dict[int, QTreeWidgetItem]:
        """Return the level rows keyed by level number."""
        return dict(self._level_items)

    def shape_items(self) -> Dict[str, QTreeWidgetItem]:
        """Return the shape rows keyed by shape name."""
        return dict(self._shape_items)

    def shape_names(self) -> List[str]:
        """Return every shape name in list order."""
        return [
            str(item.data(0, self.SHAPE_NAME_ROLE) or "")
            for item in self._leaf_items()
        ]

    def visible_shape_names(self) -> List[str]:
        """Return the shape names left visible by the current search."""
        return [
            str(item.data(0, self.SHAPE_NAME_ROLE) or "")
            for item in self._leaf_items()
            if not item.isHidden()
        ]

    def set_checked_shapes(self, shape_names: Sequence[str]) -> None:
        """Check the given shape names and uncheck every other shape."""
        wanted = {str(name) for name in (shape_names or [])}
        self._syncing = True
        try:
            for item in self._leaf_items():
                name = str(item.data(0, self.SHAPE_NAME_ROLE) or "")
                item.setCheckState(0, Qt.Checked if name in wanted else Qt.Unchecked)
            self._refresh_level_states()
        finally:
            self._syncing = False
        self._clear_warning()

    def selected_shape_names(self) -> List[str]:
        """Return the checked shape names in list order."""
        names = []
        for item in self._leaf_items():
            if item.checkState(0) != Qt.Checked:
                continue
            name = str(item.data(0, self.SHAPE_NAME_ROLE) or "")
            if name:
                names.append(name)
        return names

    def start_frame(self) -> int:
        """Return the requested first frame of the ROM."""
        self.start_frame_spin.interpretText()
        return int(self.start_frame_spin.value())

    def frame_length(self) -> int:
        """Return the requested distance between two poses."""
        self.frame_length_spin.interpretText()
        return int(self.frame_length_spin.value())

    def pose_length(self) -> int:
        """Return the requested number of frames each pose is held."""
        self.pose_length_spin.interpretText()
        return int(self.pose_length_spin.value())

    # ------------------------------------------------------------------
    # accept gate
    # ------------------------------------------------------------------
    def _show_warning(self, message: str) -> None:
        """Show the inline accept-blocked message."""
        self.warning_label.setText(message)
        self.warning_label.setVisible(True)

    def _clear_warning(self) -> None:
        """Hide the inline accept-blocked message."""
        self.warning_label.setText("")
        self.warning_label.setVisible(False)

    def _accept_if_shapes_selected(self) -> None:
        """Accept the dialog only when at least one shape is checked."""
        if not self.selected_shape_names():
            self._show_warning("Check at least one shape to create the ROM.")
            return
        self.accept()
