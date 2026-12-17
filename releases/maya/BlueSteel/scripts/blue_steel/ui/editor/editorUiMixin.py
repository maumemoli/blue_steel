"""Blue Steel editor main window.

This module contains the :class:`MainWindow` dockable editor and the ``show``
entry point. Models, delegates, views, and standalone widgets have been moved
to the sibling modules in this package.

Example:
    >>> from blue_steel.ui.editor import mainWindow
    >>> win = mainWindow.show()
    >>> win.set_current_editor("characterA_blueSteel_container")
"""

from __future__ import annotations

from typing import Dict, List, Optional
import os

from maya import cmds

from ... import env
from ..common.frameLayout import FrameLayout
from ..common.icons import (
    ADD_ICON,
    COMMIT_ICON,
    DELETE_ICON,
    DOWN_ARROW_ICON,
    DUPLICATE_ICON,
    DUPLICATE_HEAD_MESH_ICON,
    EDIT_ICON,
    MMTOOLS_ICON,
    REFRESH_ICON,
    RENAME_ICON,
    MUTE_OFF_ICON,
    NEXT_KEY,
    PREV_KEY,
    SELECT_ICON,
    UP_ARROW_ICON,
    ZERO_VALUE_ICON,
    AUTO_POSE_ICON,
    ADD_AT_POSE_ICON,
    ANIM_ROM_ICON,
    LOCK_OFF_ICON,
    HEAT_MAP_ICON,
    HEAD_MESH_ICON,
    CONTROLLER_LAYOUT_ICON,
    COMPARE_MESH_ICON,
    HUD_ICON,
    HUD_TRANSFORM_ICON,
    MASK_ICON,
    FILTER_ACTIVE_VALUES_ICON,
    COPY_VERTICES_ICON,
    PASTE_VERTICES_ICON,
)
from .constants import (
    PRIMARY_TREE_FOLDER_ROLE,
    PRIMARY_TREE_NAME_ROLE,
    SHAPE_CUSTOM_COLORS,
    SPLITTER_HANDLE_WIDTH,
)
from .mainWindowMixin import MainWindowMixin
from .delegates import ActiveShapesItemDelegate, SliderItemDelegate, WorkShapeItemDelegate
from .qt import (
    QAbstractItemView,
    QActionGroup,
    QComboBox,
    QFrame,
    QGroupBox,
    QGuiApplication,
    QHBoxLayout,
    QIcon,
    QLabel,
    QLayout,
    QMenu,
    QPainter,
    QPalette,
    QPixmap,
    QPoint,
    QPolygon,
    QPushButton,
    QRect,
    QSize,
    QSizePolicy,
    QSplitter,
    Splitter,
    QStatusBar,
    QTabWidget,
    QTimer,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
    Qt,
    get_maya_main_window,
)
from .views import (
    ActiveShapesListView,
    PrimaryDropTreeWidget,
    PrimaryTreeWidget,
    ShapeTreeWidget,
    SliderListView,
    WorkShapesListView,
)
from .widgets import (
    InlineWorkshapeRenameEditor,
    TokenSearchBar,
)
from ...mmtools import meshTools


class _ColorFilterRow(QWidget):
    """Container for the color filter swatch row.

    Hides its label when the row is narrower than the label plus the swatches,
    which is exactly when the label would otherwise be squeezed or overlapped.
    """

    def __init__(self, label: QLabel, full_width: int, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._label = label
        self._full_width = full_width
        self.setMinimumWidth(0)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        show_label = self.width() >= self._full_width
        if show_label != self._label.isVisible():
            self._label.setVisible(show_label)


class EditorUiMixin(MainWindowMixin):
    def _allow_horizontal_collapse(self, widget: QWidget) -> None:
        widget.setMinimumWidth(0)
        widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)


    def _compact_layout(self, layout: QLayout, *, margin: int = 0) -> None:
        layout.setContentsMargins(margin, margin, margin, margin)
        layout.setSpacing(self.COMPACT_SPACING)


    def _prepare_toolbar_button(self, button: QPushButton, *, height: int = 24) -> None:
        button.setStyleSheet("padding: 0px;")
        button.setFixedHeight(height)


    def _create_footer_button(self, label: str, icon: Optional[QIcon], tooltip: str) -> QPushButton:
        """Create an icon-only button for a panel footer row.

        The button is registered in ``tool_buttons`` so
        :meth:`_update_tools_button_panel` enables it with the active editor, but
        it is deliberately kept out of ``_tools_panel_buttons``: the tools-panel
        compact mode must not clear its icon size or resize it.

        Parameters:
            label (str): Accessible label, also used as the plain tooltip when
                ``tooltip`` is empty.
            icon (Optional[QIcon]): The button icon.
            tooltip (str): The tooltip text.

        Returns:
            QPushButton: An icon-only button that stretches horizontally with the
                panel and keeps a constant 26px height.
        """
        button = QPushButton()
        button.setToolTip(tooltip or label)
        if icon is not None and not icon.isNull():
            button.setIcon(icon)
            button.setIconSize(self._tools_panel_expanded_icon_size)
        # The footer row shares the panel width between its buttons, so the width
        # is left to the layout (with a small floor for very narrow panels) while
        # the height stays fixed.
        button.setMinimumWidth(24)
        button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._prepare_toolbar_button(button, height=26)
        self.tool_buttons.append(button)
        return button

    def _create_work_tool_button(self, label: str, icon: QIcon) -> QPushButton:
        button = QPushButton()
        button.setIcon(icon)
        button.setToolTip(label)
        button.setFixedSize(26, 26)
        button.setIconSize(self._tools_panel_expanded_icon_size)
        return button


    def _is_workspace_floating(self) -> Optional[bool]:
        """Return whether the Blue Steel workspace control is floating.

        Returns:
            Optional[bool]: ``True`` when the control is floating, ``False``
            when it is docked, or ``None`` when the control does not exist.

        Example:
            >>> win._is_workspace_floating()
            True
        """
        if not cmds.workspaceControl(self.WORKSPACE_CONTROL_NAME, query=True, exists=True):
            return None
        return bool(
            cmds.workspaceControl(
                self.WORKSPACE_CONTROL_NAME,
                query=True,
                floating=True,
            )
        )


    def _workspace_widget_chain(self) -> List[QWidget]:
        """Return the editor's ancestors up to, but never including, MayaWindow.

        Keep the wrappers alive for the whole operation. Maya places workspace
        controls inside a stack, a tab widget and one or more splitters; the
        workspace control itself is not the geometry-owning pane.
        """
        chain = []
        widget = self
        maya_window = get_maya_main_window()
        while widget is not None and widget != maya_window:
            chain.append(widget)
            if widget.isWindow():
                break
            widget = widget.parentWidget()
        return chain


    def _floating_shell_window(self) -> Optional[QWidget]:
        """Return the floating shell, never the main Maya window."""
        if self._is_workspace_floating() is False:
            return None
        chain = self._workspace_widget_chain()
        return chain[-1] if chain and chain[-1].isWindow() else None


    def _dock_splitter_pane(self):
        """Find the direct child of the nearest horizontal docking splitter."""
        chain = self._workspace_widget_chain()
        for child, parent in zip(chain, chain[1:]):
            if (isinstance(parent, QSplitter)
                    and parent.orientation() == Qt.Horizontal
                    and parent.count() > 1):
                return parent, child
        return None


    def _activate_workspace_layouts(self) -> None:
        """Propagate new size hints before resizing the shell or dock splitter.

        Without this bottom-up relayout the shell retains the expanded minimum
        size and clamps (or reverses) the collapse resize.
        """
        for widget in self._workspace_widget_chain():
            layout = widget.layout()
            if layout is not None:
                layout.invalidate()
                layout.activate()
            widget.updateGeometry()


    @staticmethod
    def _dock_resize_neighbors(splitter: QSplitter, pane: QWidget) -> List[int]:
        """Prefer Maya's viewport for space released by collapsing the editor.

        Maya's standard horizontal layout contains Toolbox, Blue Steel,
        Outliner, MainPane and the attribute/channel editors. Giving space to
        the nearest sibling on the left stretches the Toolbox. MainPane is
        Maya's viewport workspace control, possibly inside a nested splitter.
        If it is absent, prefer the right-hand panes so the strip stays left.
        """
        index = splitter.indexOf(pane)
        neighbors = [i for i in range(splitter.count()) if i != index]
        viewport_indices = []
        for i in neighbors:
            widget = splitter.widget(i)
            if (widget.objectName() == "MainPane"
                    or widget.findChild(QWidget, "MainPane") is not None):
                viewport_indices.append(i)
        return sorted(
            neighbors,
            key=lambda i: (i not in viewport_indices, i < index, abs(i - index)),
        )


    def _resize_dock_pane(self, splitter: QSplitter, pane: QWidget, width: int) -> None:
        """Transfer width to/from the viewport rather than stretching Toolbox."""
        index = splitter.indexOf(pane)
        if index < 0:
            return
        sizes = splitter.sizes()
        remaining = sizes[index] - width
        sizes[index] = width
        neighbors = self._dock_resize_neighbors(splitter, pane)
        for i in neighbors:
            change = max(-sizes[i], remaining)
            sizes[i] += change
            remaining -= change
            if remaining == 0:
                break
        splitter.setSizes(sizes)


    def _resize_collapse_container(self) -> None:
        """Resize the actual Maya container after changing content visibility.

        Used immediately and by an owned single-shot timer. The timer reads the
        current state, so a quick expand/re-collapse cannot run a stale resize
        or release constraints belonging to a newer collapse.
        """
        self._activate_workspace_layouts()
        docked = self._is_workspace_floating() is False
        if self._collapsed and docked != self._collapsed_layout_docked:
            self._apply_collapsed_layout(docked)
            return
        if docked:
            dock = self._dock_splitter_pane()
            if dock is None:
                return
            splitter, pane = dock
            if self._collapsed:
                width = max(self.width(), pane.minimumSizeHint().width())
                self._resize_dock_pane(splitter, pane, width)
                return
            if self._pre_collapse_splitter_state is not None:
                saved_splitter, saved_panes, saved_sizes = self._pre_collapse_splitter_state
                panes = [splitter.widget(i) for i in range(splitter.count())]
                if splitter == saved_splitter and panes == saved_panes:
                    # Also restore the neighboring panes exactly. If Maya was
                    # resized meanwhile, give the extra space to a neighbor.
                    sizes = list(saved_sizes)
                    neighbor = self._dock_resize_neighbors(splitter, pane)[0]
                    sizes[neighbor] = max(
                        0, sizes[neighbor] + sum(splitter.sizes()) - sum(sizes)
                    )
                    splitter.setSizes(sizes)
                    return
            if self._pre_collapse_size is not None:
                # Reparenting can replace the splitter. Do not apply a stale
                # snapshot to unrelated panes; restore only our content width.
                chrome = max(0, pane.width() - self.width())
                self._resize_dock_pane(splitter, pane, self._pre_collapse_size.width() + chrome)
        else:
            shell = self._floating_shell_window()
            if shell is None:
                return
            if self._collapsed:
                shell.resize(shell.width(), max(1, shell.minimumSizeHint().height()))
            elif self._pre_collapse_window_size is not None:
                shell.resize(self._pre_collapse_window_size)
            elif self._pre_collapse_size is not None:
                chrome = shell.size() - self.size()
                shell.resize(self._pre_collapse_size + chrome)


    def _set_collapse_button_state(self, collapsed: bool, docked: bool) -> None:
        """Update the collapse toggle icon and tooltip.

        The icon is a single bar while the window is expanded (horizontal at
        the top when floating, vertical at the right when docked) and a square
        while it is collapsed, so the button always advertises the next action.

        Args:
            collapsed (bool): Whether the window is currently collapsed.
            docked (bool): Whether the workspace control is currently docked.

        Returns:
            None
        """
        if self.collapse_toggle_button is None:
            return
        pixmap = QPixmap(14, 14)
        pixmap.fill(Qt.transparent)
        color = self.collapse_toggle_button.palette().color(QPalette.ButtonText)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if collapsed:
            # Expand affordance: an outlined square standing for the window.
            painter.setPen(color)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(QRect(3, 3, 8, 8))
        else:
            # Collapse affordance: the bar the window collapses down to.
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            if docked:
                # Docked windows collapse horizontally, leaving a vertical bar
                # aligned to the right edge.
                painter.drawRect(QRect(10, 2, 2, 10))
            else:
                # Floating windows collapse vertically, leaving a horizontal
                # bar aligned to the top edge.
                painter.drawRect(QRect(2, 2, 10, 2))
        painter.end()
        self.collapse_toggle_button.setIcon(QIcon(pixmap))
        self.collapse_toggle_button.setToolTip(
            "Expand Blue Steel" if collapsed else "Collapse Blue Steel"
        )


    def _set_dock_button_state(self, docked: bool) -> None:
        """Update the dock toggle icon and the mirrored close-button visibility.

        Args:
            docked (bool): Whether the workspace control is currently docked.

        Returns:
            None
        """
        pixmap = QPixmap(14, 14)
        pixmap.fill(Qt.transparent)
        points = (
            [QPoint(11, 7), QPoint(3, 2), QPoint(3, 12)]
            if docked
            else [QPoint(3, 7), QPoint(11, 2), QPoint(11, 12)]
        )
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self.dock_toggle_button.palette().color(QPalette.ButtonText))
        painter.drawPolygon(QPolygon(points))
        painter.end()
        self.dock_toggle_button.setIcon(QIcon(pixmap))
        self.dock_toggle_button.setToolTip("Undock Blue Steel" if docked else "Dock Blue Steel")
        self.dock_close_button.setVisible(docked and not self._collapsed)
        # Keep the collapse icon oriented for the current dock state.
        self._set_collapse_button_state(self._collapsed, docked)


    def _refresh_dock_button_state(self) -> None:
        """Sync the dock toggle button with the actual workspaceControl state."""
        self._set_dock_button_state(docked=self._is_workspace_floating() is False)


    def _apply_collapsed_layout(self, docked: bool) -> None:
        """Hide content and collapse the geometry-owning shell or splitter pane."""
        if self.collapse_toggle_button is None or self.centralWidget() is None:
            return
        self._collapsed_layout_docked = docked
        self.centralWidget().hide()
        self.status_bar.hide()
        if self.menu_bar is not None:
            self.menu_bar.setVisible(not docked and self._collapsed_menu_bar_visible)
        self.dock_toggle_button.setVisible(not docked)
        self.dock_close_button.hide()

        # Maya's "fixed" size properties use its stored workspace dimensions
        # in minimumSizeHint(), not the embedded widget's new fixed size.
        # They therefore pin the EXPANDED size. Leave Maya sizing free and
        # constrain only our widget; explicitly resize the outer container.
        if self._is_workspace_floating() is not None:
            cmds.workspaceControl(
                self.WORKSPACE_CONTROL_NAME, edit=True,
                widthProperty="free", heightProperty="free",
                minimumWidth=0, minimumHeight=0,
            )
        minimum, maximum = self._pre_collapse_constraints
        self.setMinimumSize(minimum)
        self.setMaximumSize(maximum)
        if docked:
            self.setFixedWidth(self.collapse_toggle_button.width() + 4)
        else:
            self.setFixedHeight(self.menuWidget().sizeHint().height())
        self._set_collapse_button_state(True, docked)
        self._resize_collapse_container()
        self._collapse_layout_timer.start(0)


    def _set_collapsed(self, collapsed: bool) -> None:
        """Toggle content visibility, saving and restoring the outer geometry."""
        if self.collapse_toggle_button is None or collapsed == self._collapsed:
            return
        docked = self._is_workspace_floating() is False
        if collapsed:
            self._pre_collapse_size = self.size()
            self._pre_collapse_constraints = (self.minimumSize(), self.maximumSize())
            shell = self._floating_shell_window()
            self._pre_collapse_window_size = shell.size() if shell is not None else None
            self._pre_collapse_splitter_state = None
            dock = self._dock_splitter_pane() if docked else None
            if dock is not None:
                splitter, _pane = dock
                self._pre_collapse_splitter_state = (
                    splitter,
                    [splitter.widget(i) for i in range(splitter.count())],
                    splitter.sizes(),
                )
            if self.menu_bar is not None:
                self._collapsed_menu_bar_visible = not self.menu_bar.isHidden()
            self._collapsed_content_visible = not self.centralWidget().isHidden()
            self._collapsed_status_visible = not self.status_bar.isHidden()
            self._collapsed = True
            self._apply_collapsed_layout(docked)
            return

        self._collapsed = False
        minimum, maximum = self._pre_collapse_constraints
        self.setMinimumSize(minimum)
        self.setMaximumSize(maximum)
        if self.menu_bar is not None:
            self.menu_bar.setVisible(self._collapsed_menu_bar_visible)
        self.dock_toggle_button.show()
        self.centralWidget().setVisible(self._collapsed_content_visible)
        self.status_bar.setVisible(self._collapsed_status_visible)
        self._set_dock_button_state(docked=docked)
        self._resize_collapse_container()
        self._collapse_layout_timer.start(0)


    def _toggle_collapsed(self) -> None:
        """Toggle the collapsed state of the window.

        Returns:
            None
        """
        self._set_collapsed(not self._collapsed)


    def _dock_to_maya_panel(self) -> bool:
        if not cmds.workspaceControl(self.DOCK_TARGET_CONTROL, query=True, exists=True):
            return False
        cmds.workspaceControl(
            self.WORKSPACE_CONTROL_NAME,
            edit=True,
            floating=False,
        )
        cmds.workspaceControl(
            self.WORKSPACE_CONTROL_NAME,
            edit=True,
            dockToControl=(self.DOCK_TARGET_CONTROL, "left"),
        )
        cmds.workspaceControl(
            self.WORKSPACE_CONTROL_NAME,
            edit=True,
            restore=True,
            visible=True,
        )
        self.raise_()
        self.activateWindow()
        self._set_dock_button_state(docked=True)
        return True


    def _toggle_docking(self) -> None:
        if not cmds.workspaceControl(self.WORKSPACE_CONTROL_NAME, query=True, exists=True):
            return
        is_floating = cmds.workspaceControl(
            self.WORKSPACE_CONTROL_NAME,
            query=True,
            floating=True,
        )
        if is_floating:
            self._dock_to_maya_panel()
            if self._collapsed:
                self._apply_collapsed_layout(docked=True)
            return
        cmds.workspaceControl(self.WORKSPACE_CONTROL_NAME, edit=True, floating=True)
        self._set_dock_button_state(docked=False)
        if self._collapsed:
            self._apply_collapsed_layout(docked=False)


    def _build_ui(self) -> None:
        self._create_menu_bar()

        central = QWidget(self)
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        self._compact_layout(root_layout, margin=self.COMPACT_MARGIN)

        controls_layout = QHBoxLayout()
        self._compact_layout(controls_layout)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.setIcon(REFRESH_ICON)
        self._prepare_toolbar_button(self.refresh_button)
        self.create_system_button = QPushButton("New")
        self.create_system_button.setIcon(ADD_ICON)
        self._prepare_toolbar_button(self.create_system_button)
        self.editor_combo = QComboBox()
        self.editor_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.editor_combo.setFixedHeight(22)
        self.editor_combo.setStyleSheet(
            """
            QComboBox {
                background: transparent;
                border: none;
                color: palette(text);
                padding: 0px;
            }
            QComboBox::drop-down {
                border: none;
                width: 16px;
            }
            QComboBox QAbstractItemView {
                background: palette(base);
                color: palette(text);
                selection-background-color: palette(highlight);
                selection-color: palette(highlighted-text);
                outline: none;
            }
            """
        )
        self.system_group_frame = QFrame()
        self.system_group_frame.setFrameShape(QFrame.NoFrame)
        self.system_group_frame.setFixedHeight(24)
        self.system_group_frame.setStyleSheet(
            "QFrame { background: palette(button); border: none; }"
        )
        system_group_layout = QHBoxLayout(self.system_group_frame)
        system_group_layout.setContentsMargins(4, 0, 2, 0)
        system_group_layout.setSpacing(2)
        self.system_group_label = QLabel("System:")
        self.system_group_label.setStyleSheet("QLabel { border: none; background: transparent; }")
        system_group_layout.addWidget(self.system_group_label)
        system_group_layout.addWidget(self.editor_combo)
        self.select_base_mesh_button = QPushButton()
        self.select_base_mesh_button.setIcon(HEAD_MESH_ICON)
        self.select_base_mesh_button.setIconSize(QSize(16, 16))
        self._prepare_toolbar_button(self.select_base_mesh_button)
        self.select_base_mesh_button.setFixedWidth(28)
        self.select_base_mesh_button.setToolTip("select: -")
        controls_layout.addWidget(self.refresh_button)
        controls_layout.addWidget(self.create_system_button)
        controls_layout.addWidget(self.select_base_mesh_button)
        controls_layout.addWidget(self.system_group_frame)
        controls_layout.addStretch()
        self.heat_map_switch = QPushButton("Display Heat Map")
        self.heat_map_switch.setIcon(HEAT_MAP_ICON)
        self.heat_map_switch.setCheckable(True)
        self.heat_map_switch.setChecked(False)
        #self.heat_map_switch.adjustSize()
        self.heat_map_switch.setFixedHeight(24)
        self.heat_map_switch.setFixedWidth(self.heat_map_switch.sizeHint().width() + 2)
        self.heat_map_switch.setToolTip("Toggle heat map visualization for selected shape targets")
        self.heat_map_switch.setVisible(bool(env.ENVIRONMENT.DGA_NODES_SUPPORTED))
        self.heat_map_switch.setEnabled(bool(env.ENVIRONMENT.DGA_NODES_SUPPORTED))
        self.heat_map_switch.setStyleSheet(
            """
            QPushButton:checked {
                background-color: #4ba66d;
                border: 1px solid #3f8a5b;
                color: #ffffff;
            }
            QPushButton:!checked {
                background-color: #5a5a5a;
                border: 1px solid #2f2f2f;
            }
            """
        )
        controls_layout.addWidget(self.heat_map_switch)
        root_layout.addLayout(controls_layout)

        workspace_splitter = Splitter(Qt.Horizontal)
        workspace_splitter.setChildrenCollapsible(True)
        workspace_splitter.setHandleWidth(SPLITTER_HANDLE_WIDTH)
        self._allow_horizontal_collapse(workspace_splitter)
        self._main_splitter = workspace_splitter
        root_layout.addWidget(workspace_splitter, 1)
        self._build_tools_panel(workspace_splitter)

        self.main_tabs = QTabWidget(workspace_splitter)
        self._allow_horizontal_collapse(self.main_tabs)
        workspace_splitter.addWidget(self.main_tabs)
        workspace_splitter.setStretchFactor(0, 0)
        workspace_splitter.setStretchFactor(1, 1)
        workspace_splitter.setSizes([self._tools_panel_compact_width, 1220])

        editor_tab = QWidget(self)
        editor_tab_layout = QVBoxLayout(editor_tab)
        editor_tab_layout.setContentsMargins(0, 0, 0, 0)
        editor_tab_layout.setSpacing(0)
        self.main_tabs.addTab(editor_tab, "Editor")

        split_settings_tab = QWidget(self)
        self._build_split_settings_tab(split_settings_tab)
        self.main_tabs.addTab(split_settings_tab, "Split Settings")

        splitter = Splitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(True)
        splitter.setHandleWidth(SPLITTER_HANDLE_WIDTH)
        self._allow_horizontal_collapse(splitter)
        self._editor_splitter = splitter
        editor_tab_layout.addWidget(splitter, 1)

        primaries_panel = QWidget()
        self._allow_horizontal_collapse(primaries_panel)
        primaries_layout = QVBoxLayout(primaries_panel)
        self._compact_layout(primaries_layout, margin=self.COMPACT_MARGIN)
        primaries_header_layout = QHBoxLayout()
        self._compact_layout(primaries_header_layout)
        primaries_header_layout.addWidget(QLabel("Primaries"))
        primaries_header_layout.addStretch(1)
        primaries_layout.addLayout(primaries_header_layout)
        self.primaries_search = TokenSearchBar("Filter primaries...")
        primaries_layout.addWidget(self.primaries_search)
        primaries_filter_toolbar = QHBoxLayout()
        self._compact_layout(primaries_filter_toolbar)
        self.primary_filter_button = QPushButton("Filtering: Standard")
        self._prepare_toolbar_button(self.primary_filter_button)
        self.primary_filter_button.setToolTip("Choose how selected primaries filter the Shapes list")
        primary_filter_menu = QMenu(self.primary_filter_button)
        primary_filter_menu.addSection("Filtering")
        self.primary_filter_action_group = QActionGroup(primary_filter_menu)
        self.primary_filter_action_group.setExclusive(True)
        self.standard_filter_action = primary_filter_menu.addAction("Standard (Match Any Primary)")
        self.standard_filter_action.setCheckable(True)
        self.standard_filter_action.setChecked(True)
        self.standard_filter_action.setToolTip(
            "Show shapes that share any selected primary"
        )
        self.exclusive_filter_action = primary_filter_menu.addAction("Exclusive (Exact Relationship)")
        self.exclusive_filter_action.setCheckable(True)
        self.exclusive_filter_action.setToolTip(
            "Show the exact related-shape result for the selected primaries"
        )
        self.primary_filter_action_group.addAction(self.standard_filter_action)
        self.primary_filter_action_group.addAction(self.exclusive_filter_action)
        self.primary_filter_button.setMenu(primary_filter_menu)
        primaries_filter_toolbar.addWidget(self.primary_filter_button)
        primaries_filter_toolbar.addStretch(1)
        primaries_layout.addLayout(primaries_filter_toolbar)
        self.primaries_view = PrimaryTreeWidget()
        self._allow_horizontal_collapse(self.primaries_view)
        self.primaries_view._sort_by_value = False
        self.primaries_view.setColumnCount(1)
        self.primaries_view.setHeaderHidden(True)
        self.primaries_view.setIndentation(0)
        self.primaries_view.setRootIsDecorated(False)
        self._apply_primaries_branch_icons()
        self.primaries_view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.primaries_view.setDragEnabled(True)
        self.primaries_view.setAcceptDrops(True)
        self.primaries_view.setDragDropMode(QAbstractItemView.DragDrop)
        self.primaries_view.setDropIndicatorShown(True)
        self.primaries_view.setDefaultDropAction(Qt.MoveAction)
        self.primaries_view.setToolTip(
            "Drag the value area to adjust; click names to select; drag names or groups onto "
            "the middle of a group to nest, its top/bottom edge to reorder, or empty space to "
            "move to the top level; Ctrl+G groups the selected primaries; "
            "Alt+left-click a group to expand or collapse all groups"
        )
        self.primaries_view.setContextMenuPolicy(Qt.CustomContextMenu)
        self._primaries_delegate = SliderItemDelegate(self.primaries_view)
        self.primaries_view.setItemDelegateForColumn(0, self._primaries_delegate)

        primaries_layout.addWidget(self.primaries_view, 1)
        primaries_nav_layout = QHBoxLayout()
        self._compact_layout(primaries_nav_layout)
        self.previous_key_button = self._create_footer_button(
            "Previous Keyframe", PREV_KEY, "Previous Keyframe"
        )
        self.select_editor_button = self._create_footer_button(
            "Select Controller", SELECT_ICON, "Select Controller"
        )
        self.zero_all_button = self._create_footer_button(
            "Zero All", ZERO_VALUE_ICON, "Set all the control values to zero."
        )
        self.next_key_button = self._create_footer_button(
            "Next Keyframe", NEXT_KEY, "Next Keyframe"
        )
        primaries_nav_layout.addWidget(self.previous_key_button, 1)
        primaries_nav_layout.addWidget(self.select_editor_button, 1)
        primaries_nav_layout.addWidget(self.zero_all_button, 1)
        primaries_nav_layout.addWidget(self.next_key_button, 1)
        primaries_footer_layout = QVBoxLayout()
        primaries_footer_layout.setContentsMargins(0, 0, 0, 0)
        primaries_footer_layout.setSpacing(0)
        primaries_footer_layout.addLayout(primaries_nav_layout)
        self.primaries_info = QLabel("Items: 0")
        primaries_footer_layout.addWidget(self.primaries_info)
        primaries_layout.addLayout(primaries_footer_layout)

        shapes_panel = QWidget()
        self._allow_horizontal_collapse(shapes_panel)
        shapes_layout = QVBoxLayout(shapes_panel)
        self._compact_layout(shapes_layout, margin=self.COMPACT_MARGIN)
        shapes_layout.addWidget(QLabel("Shapes"))
        self.shapes_search = TokenSearchBar("Filter shapes...")
        shapes_layout.addWidget(self.shapes_search)
        self.shapes_view = ShapeTreeWidget()
        self._allow_horizontal_collapse(self.shapes_view)
        self.shapes_view.setColumnCount(1)
        self.shapes_view.setHeaderHidden(True)
        self.shapes_view.setIndentation(0)
        self.shapes_view.setRootIsDecorated(False)
        self.shapes_view.setStyleSheet(
            """
            QTreeView::branch {
                image: none;
                border-image: none;
                width: 0px;
                height: 0px;
            }
            QTreeView::item {
                padding-top: 1px;
                padding-bottom: 1px;
            }
            """
        )
        self.shapes_view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.shapes_view.setDragEnabled(True)
        self.shapes_view.setDragDropMode(QAbstractItemView.DragOnly)
        self.shapes_view.setContextMenuPolicy(Qt.CustomContextMenu)
        self._shapes_delegate = SliderItemDelegate(self.shapes_view)
        self.shapes_view.setItemDelegateForColumn(0, self._shapes_delegate)
        self.shapes_view.setToolTip(
            "Click a group to expand or collapse it; "
            "Alt+left-click a group to expand or collapse all groups"
        )

        shapes_header_layout = QHBoxLayout()
        shapes_header_layout.setContentsMargins(0, 0, 0, 0)
        shapes_header_layout.setSpacing(0)
        self.shapes_auto_pose_button = QPushButton("Auto Pose")
        self._prepare_toolbar_button(self.shapes_auto_pose_button)
        self.shapes_auto_pose_button.setIcon(AUTO_POSE_ICON)
        self.shapes_auto_pose_button.setIconSize(QSize(16, 16))
        self.shapes_auto_pose_button.setToolTip("When enabled, selecting a shape sets it to its pose")
        self.shapes_auto_pose_button.setCheckable(True)
        self.shapes_auto_pose_button.setChecked(False)
        shapes_header_layout.addWidget(self.shapes_auto_pose_button, 1)

        self.shapes_list_active_button = QPushButton("List Active")
        self._prepare_toolbar_button(self.shapes_list_active_button)
        self.shapes_list_active_button.setIcon(FILTER_ACTIVE_VALUES_ICON)
        self.shapes_list_active_button.setIconSize(QSize(16, 16))
        self.shapes_list_active_button.setToolTip("List only shapes with an active value")
        self.shapes_list_active_button.setCheckable(True)
        self.shapes_list_active_button.setChecked(False)
        shapes_header_layout.addWidget(self.shapes_list_active_button, 1)

        self.shapes_downstream_button = QPushButton("Downstream")
        self._prepare_toolbar_button(self.shapes_downstream_button)
        self.shapes_downstream_button.setIcon(DOWN_ARROW_ICON)
        self.shapes_downstream_button.setIconSize(QSize(16, 16))
        self.shapes_downstream_button.setToolTip("List Downstream Connections")
        self.shapes_downstream_button.setCheckable(True)
        self.shapes_downstream_button.setChecked(False)
        shapes_header_layout.addWidget(self.shapes_downstream_button, 1)

        self.shapes_upstream_button = QPushButton("Upstream")
        self._prepare_toolbar_button(self.shapes_upstream_button)
        self.shapes_upstream_button.setIcon(UP_ARROW_ICON)
        self.shapes_upstream_button.setIconSize(QSize(16, 16))
        self.shapes_upstream_button.setToolTip("List Upstream Connections")
        self.shapes_upstream_button.setCheckable(True)
        self.shapes_upstream_button.setChecked(False)
        shapes_header_layout.addWidget(self.shapes_upstream_button, 1)

        self._shapes_header_buttons = [
            self.shapes_auto_pose_button,
            self.shapes_list_active_button,
            self.shapes_downstream_button,
            self.shapes_upstream_button,
        ]
        self._shapes_header_button_labels = {
            button: button.text() for button in self._shapes_header_buttons
        }
        self._shapes_header_full_width = sum(button.sizeHint().width() for button in self._shapes_header_buttons)
        shapes_layout.addLayout(shapes_header_layout)

        # Color filter swatch row: six colors + a "no color" swatch, all toggleable.
        # Non-interactive label styled like the swatch buttons.
        self._color_filter_label = QLabel("FILTER BY COLOR:")
        self._color_filter_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._color_filter_label.setFocusPolicy(Qt.NoFocus)
        self._color_filter_label.setStyleSheet(
            "QLabel { border: 1px solid #222; border-radius: 2px; padding: 0 6px; }"
        )
        label_width = self._color_filter_label.fontMetrics().horizontalAdvance("FILTER BY COLOR:") + 16
        self._color_filter_label.setMinimumWidth(0)
        self._color_filter_label.setMaximumWidth(label_width)
        self._color_filter_label.setFixedHeight(18)

        # Wrap the row in a widget so it reacts to its own resize (window
        # resizes and splitter drags both resize this widget, unlike the window).
        swatch_count = len(SHAPE_CUSTOM_COLORS) + 1  # colored swatches + "no color"
        swatch_row_width = swatch_count * (18 + 4)  # swatch width + spacing
        color_filter_row_widget = _ColorFilterRow(
            self._color_filter_label,
            full_width=label_width + swatch_row_width,
        )
        color_filter_row = QHBoxLayout(color_filter_row_widget)
        color_filter_row.setContentsMargins(0, 0, 0, 0)
        color_filter_row.setSpacing(4)
        color_filter_row.addWidget(self._color_filter_label, 0)
        self._color_filter_swatch_buttons: List[QPushButton] = []
        self._color_filter_swatch_colors: Dict[QPushButton, Optional[str]] = {}
        for color_name, color_hex in SHAPE_CUSTOM_COLORS.items():
            swatch = QPushButton()
            swatch.setCheckable(True)
            swatch.setChecked(False)
            swatch.setFixedSize(18, 18)
            swatch.setToolTip(
                f"Show only shapes colored {color_name}.\n"
                "Toggle on to filter; toggle off to clear.\n"
                "Multiple colors can be combined."
            )
            swatch.setStyleSheet(
                f"QPushButton {{ background-color: {color_hex}; border: 1px solid #222; border-radius: 2px; }}"
                f"QPushButton:checked {{ border: 2px solid #ffffff; }}"
            )
            swatch.toggled.connect(self._on_color_filter_swatch_toggled)
            self._color_filter_swatch_buttons.append(swatch)
            self._color_filter_swatch_colors[swatch] = color_hex
            color_filter_row.addWidget(swatch, 0)
        # No Color swatch (shows an empty/transparent box).
        self._no_color_swatch = QPushButton()
        self._no_color_swatch.setCheckable(True)
        self._no_color_swatch.setChecked(False)
        self._no_color_swatch.setFixedSize(18, 18)
        self._no_color_swatch.setToolTip(
            "Show only shapes with no custom color assigned.\n"
            "Toggle on to filter; toggle off to clear.\n"
            "Can be combined with color filters."
        )
        # Match the default text color from the application palette.
        default_text_color = QGuiApplication.palette().color(QPalette.WindowText).name()
        self._no_color_swatch.setStyleSheet(
            f"QPushButton {{ background-color: {default_text_color}; border: 1px solid #222; border-radius: 2px; }}"
            "QPushButton:checked { border: 2px solid #4ba66d; }"
        )
        self._no_color_swatch.toggled.connect(self._on_color_filter_swatch_toggled)
        self._color_filter_swatch_buttons.append(self._no_color_swatch)
        self._color_filter_swatch_colors[self._no_color_swatch] = None
        color_filter_row.addWidget(self._no_color_swatch, 0)
        color_filter_row.addStretch(1)
        shapes_layout.addWidget(color_filter_row_widget)

        shapes_layout.addWidget(self.shapes_view, 1)
        shapes_footer_layout = QVBoxLayout()
        shapes_footer_layout.setContentsMargins(0, 0, 0, 0)
        shapes_footer_layout.setSpacing(0)
        self.shapes_info = QLabel("Items: 0")
        shapes_footer_layout.addWidget(self.shapes_info)
        shapes_layout.addLayout(shapes_footer_layout)

        third_column_panel = QWidget()
        self._allow_horizontal_collapse(third_column_panel)
        third_column_layout = QVBoxLayout(third_column_panel)
        third_column_layout.setContentsMargins(0, 0, 0, 0)
        third_column_layout.setSpacing(self.COMPACT_SPACING)
        third_column_splitter = Splitter(Qt.Vertical)
        third_column_splitter.setChildrenCollapsible(True)
        third_column_splitter.setHandleWidth(SPLITTER_HANDLE_WIDTH)
        third_column_layout.addWidget(third_column_splitter, 1)

        primary_drop_section = QGroupBox("Sliders Drop Box")
        primary_drop_layout = QVBoxLayout(primary_drop_section)
        self._compact_layout(primary_drop_layout, margin=self.COMPACT_MARGIN)
        primary_drop_toolbar = QHBoxLayout()
        self._compact_layout(primary_drop_toolbar)
        self.primary_drop_get_active_button = QPushButton("Get Active")
        self.primary_drop_get_active_button.setIcon(REFRESH_ICON)
        self.primary_drop_get_active_button.setToolTip(
            "Replace the Sliders Drop Box with the currently active primaries"
        )
        self._prepare_toolbar_button(self.primary_drop_get_active_button)
        primary_drop_toolbar.addWidget(self.primary_drop_get_active_button)
        self.primary_drop_add_active_button = QPushButton("Add Active")
        self.primary_drop_add_active_button.setIcon(ADD_ICON)
        self.primary_drop_add_active_button.setToolTip(
            "Add the currently active primaries to the Sliders Drop Box without clearing it"
        )
        self._prepare_toolbar_button(self.primary_drop_add_active_button)
        primary_drop_toolbar.addWidget(self.primary_drop_add_active_button)
        primary_drop_toolbar.addStretch(1)
        primary_drop_layout.addLayout(primary_drop_toolbar)
        self.primary_drop_view = PrimaryDropTreeWidget(
            self._on_primary_drop_list_dropped,
            self._on_primary_drop_remove_requested,
        )
        self._allow_horizontal_collapse(self.primary_drop_view)
        self.primary_drop_view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.primary_drop_view.setToolTip(
            "<b>Sliders Drop Box:</b><br>"
            "<b>Drag</b> a row within the box to reorder it.<br>"
            "<b>Drag onto a Work Shape</b> and release to connect the selected "
            "sliders as its drivers (they stay in the box).<br>"
            "<b>Drag outside</b> the box and release to remove the selected entries."
        )
        self._primary_drop_delegate = SliderItemDelegate(self.primary_drop_view)
        self.primary_drop_view.setItemDelegateForColumn(0, self._primary_drop_delegate)
        primary_drop_layout.addWidget(self.primary_drop_view, 1)

        work_shapes_section = QGroupBox("Work Shapes")
        work_shapes_layout = QVBoxLayout(work_shapes_section)
        self._compact_layout(work_shapes_layout, margin=self.COMPACT_MARGIN)
        work_toolbar = QHBoxLayout()
        self._compact_layout(work_toolbar)
        #work_toolbar.addWidget(QLabel("Tools"))
        self.work_add_button = self._create_work_tool_button("Add", ADD_ICON)
        self.work_add_button.setToolTip("Add a new work blendshape target")
        work_toolbar.addWidget(self.work_add_button)
        self.work_remove_button = self._create_work_tool_button("Remove", DELETE_ICON)
        self.work_remove_button.setToolTip("Remove selected work blendshape targets")
        work_toolbar.addWidget(self.work_remove_button)
        self.work_paint_button = self._create_work_tool_button("Paint Weights", MASK_ICON)
        self.work_paint_button.setToolTip("Paint selected work blendshape target")
        work_toolbar.addWidget(self.work_paint_button)
        self.apply_work_shapes_button = self._create_work_tool_button("Apply All", COMMIT_ICON)
        self.apply_work_shapes_button.setToolTip("Apply changes to all linked work blendshape targets")
        work_toolbar.addWidget(self.apply_work_shapes_button)
        work_toolbar.addStretch(1)
        self.auto_edit_work_shape_button = self._create_work_tool_button("Auto Edit", EDIT_ICON)
        self.auto_edit_work_shape_button.setToolTip("Set automatically the selected work shape in Edit mode")
        self.auto_edit_work_shape_button.setCheckable(True)
        self.auto_edit_work_shape_button.setChecked(False)
        self.auto_edit_work_shape_button.setStyleSheet(
            """
            QPushButton {
                background-color: #525252;
                border: 1px solid #232323;
                border-radius: 3px;
            }
            QPushButton:checked {
                background-color: #c64141;
                border: 1px solid #232323;
            }
            """
        )
        work_toolbar.addWidget(self.auto_edit_work_shape_button)
        work_shapes_layout.addLayout(work_toolbar)
        self.work_shapes_search = TokenSearchBar("Filter work shapes...")
        work_shapes_layout.addWidget(self.work_shapes_search)
        self.work_shapes_view = WorkShapesListView(
            self._on_work_shape_drop_received,
            self._on_work_shape_duplicate_requested,
            self._on_work_shape_extract_requested,
            self._on_work_shape_break_link_requested,
            self._on_work_shape_copy_weights_requested,
            self._on_work_shape_paste_weights_requested,
            self._on_work_shape_paste_inverted_weights_requested,
            self._on_work_shape_add_copied_weights_requested,
            self._on_work_shape_subtract_copied_weights_requested,
            self._on_work_shapes_normalize_weights_requested,
            self._on_work_shape_clear_weights_requested,
            self._has_copied_work_weight_map_values,
            lambda: self.current_editor is not None and self.current_editor.skin_cluster is None,
            propagate_to_active_shapes_callback=self._on_work_shape_propagate_to_active_shapes_requested,
            apply_weights_callback=self._on_work_shape_apply_weights_requested,
            extract_axis_motion_callback=self._on_work_shape_extract_axis_motion_requested,
            combine_callback=self._on_work_shapes_combine_requested,
        )
        self._allow_horizontal_collapse(self.work_shapes_view)
        self.work_shapes_view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self._work_shapes_delegate = WorkShapeItemDelegate(self.work_shapes_view)
        self.work_shapes_view.setItemDelegate(self._work_shapes_delegate)
        work_shapes_layout.addWidget(self.work_shapes_view, 1)
        # Dragging a Sliders Drop Box row over a Work Shape connects it as a
        # driver instead of removing it from the box.
        self.primary_drop_view.set_driver_drop_resolver(self._resolve_primary_drop_driver_target)
        self.primary_drop_view.set_driver_drop_callback(self._connect_work_shape_drivers)
        self.primary_drop_view.set_key_actions_callback(self._run_primary_channel_action)

        active_shapes_section = QGroupBox("Active Shapes")
        active_shapes_layout = QVBoxLayout(active_shapes_section)
        self._compact_layout(active_shapes_layout, margin=self.COMPACT_MARGIN)
        self.active_shapes_search = TokenSearchBar("Filter active shapes...")
        active_shapes_layout.addWidget(self.active_shapes_search)
        self.active_shapes_view = ActiveShapesListView()
        # Active Shapes is a display/monitor panel: sliders are read-only so
        # values cannot be scrubbed or edited here. Name drag-and-drop and the
        # mute/lock icons still work.
        self.active_shapes_view._sliders_read_only = True
        self._allow_horizontal_collapse(self.active_shapes_view)
        self.active_shapes_view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.active_shapes_view.setDragEnabled(True)
        self.active_shapes_view.setDragDropMode(QAbstractItemView.DragOnly)
        self.active_shapes_view.setModel(self._active_shapes_proxy)
        self.active_shapes_view.setContextMenuPolicy(Qt.CustomContextMenu)
        self._active_shapes_delegate = ActiveShapesItemDelegate(self.active_shapes_view)
        self.active_shapes_view.setItemDelegate(self._active_shapes_delegate)
        self.active_shapes_view.setToolTip(
            "Click a group to collapse or expand it; "
            "Alt+left-click a group to collapse or expand all groups"
        )
        active_shapes_layout.addWidget(self.active_shapes_view, 1)
        active_shapes_footer_layout = QVBoxLayout()
        active_shapes_footer_layout.setContentsMargins(0, 0, 0, 0)
        active_shapes_footer_layout.setSpacing(0)
        self.active_shapes_info = QLabel("Items: 0")
        active_shapes_footer_layout.addWidget(self.active_shapes_info)
        active_shapes_layout.addLayout(active_shapes_footer_layout)

        third_column_splitter.addWidget(primary_drop_section)
        third_column_splitter.addWidget(work_shapes_section)
        third_column_splitter.addWidget(active_shapes_section)
        third_column_splitter.setStretchFactor(0, 1)
        third_column_splitter.setStretchFactor(1, 1)
        third_column_splitter.setStretchFactor(2, 1)
        third_column_splitter.setSizes([260, 260, 260])
        self._third_column_splitter = third_column_splitter
        self._third_column_sections = [primary_drop_section, work_shapes_section, active_shapes_section]

        splitter.addWidget(primaries_panel)
        splitter.addWidget(shapes_panel)
        splitter.addWidget(third_column_panel)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 2)
        QTimer.singleShot(0, self._update_shapes_header_compact_mode)

        self.status_bar = QStatusBar(self)
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("Ready")


    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._schedule_initial_splitter_layout()
        self._rearm_trackers_if_needed()


    def _schedule_initial_splitter_layout(self) -> None:
        if not self._initial_splitter_layout_applied:
            self._initial_splitter_layout_timer.start(50)


    def _apply_initial_splitter_layout(self) -> None:
        if (
            self._main_splitter is None
            or self._editor_splitter is None
            or self._third_column_splitter is None
        ):
            return
        if (
            self._main_splitter.width() <= 0
            or self._editor_splitter.width() <= 0
            or self._third_column_splitter.height() <= 0
        ):
            self._schedule_initial_splitter_layout()
            return

        self._initial_splitter_layout_applied = True
        if self._main_splitter is not None:
            self._main_splitter.setSizes([self._tools_panel_compact_width, 1220])
        if self._editor_splitter is not None:
            self._editor_splitter.setSizes([1, 1, 1])
        if self._third_column_splitter is not None:
            self._third_column_splitter.setSizes([500, 500, 500])
        self._force_tools_panel_startup_compact_mode()
        self._update_third_column_section_minimums()
        self._update_shapes_header_compact_mode()


    def _apply_primaries_branch_icons(self) -> None:
        """Use fixed-size item icons for folders; hide branch glyphs tied to indentation."""
        closed_icon = os.path.abspath(os.path.join(env.ENVIRONMENT.ICONS_PATH, "tree_chevron_right.svg")).replace("\\", "/")
        open_icon = os.path.abspath(os.path.join(env.ENVIRONMENT.ICONS_PATH, "tree_chevron_down.svg")).replace("\\", "/")
        if os.path.exists(closed_icon):
            self._primary_tree_folder_closed_icon = QIcon(closed_icon)
        if os.path.exists(open_icon):
            self._primary_tree_folder_open_icon = QIcon(open_icon)
        self.primaries_view.setIconSize(QSize(14, 14))
        self.primaries_view.setStyleSheet(
            """
            QTreeView::branch {
                image: none;
                border-image: none;
                width: 0px;
                height: 0px;
            }
            QTreeView::item {
                padding-top: 1px;
                padding-bottom: 1px;
            }
            """
        )


    def _is_primary_tree_folder_item(self, item: Optional[QTreeWidgetItem]) -> bool:
        if item is None:
            return False
        return bool(item.data(0, PRIMARY_TREE_FOLDER_ROLE))


    def _update_primary_tree_folder_icon(self, item: Optional[QTreeWidgetItem]) -> None:
        if not self._is_primary_tree_folder_item(item):
            return
        if item.isExpanded() and not self._primary_tree_folder_open_icon.isNull():
            item.setIcon(0, self._primary_tree_folder_open_icon)
        elif not self._primary_tree_folder_closed_icon.isNull():
            item.setIcon(0, self._primary_tree_folder_closed_icon)


    def _on_primaries_item_expanded(self, item: QTreeWidgetItem) -> None:
        self._update_primary_tree_folder_icon(item)


    def _on_primaries_item_collapsed(self, item: QTreeWidgetItem) -> None:
        self._update_primary_tree_folder_icon(item)


    def _on_primaries_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        """Toggle folder expansion on single click when branch glyphs are hidden."""
        if column != 0:
            return
        if not self._is_primary_tree_folder_item(item):
            return
        item.setExpanded(not item.isExpanded())


    def _on_primaries_item_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        """Set a double-clicked primary tree leaf to its defined pose."""
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return
        if item is None or column != 0:
            return
        primary_name = item.data(0, PRIMARY_TREE_NAME_ROLE)
        if not primary_name:
            return
        self._set_shape_pose_by_name(str(primary_name))


    def _show_primaries_context_menu(self, pos) -> None:
        if self.current_editor is None:
            return
        item = self.primaries_view.itemAt(pos)
        if item is None:
            return
        if not item.isSelected():
            self.primaries_view.clearSelection()
            item.setSelected(True)
            self.primaries_view.setCurrentItem(item)

        is_folder = self._is_primary_tree_folder_item(item)
        primary_name = item.data(0, PRIMARY_TREE_NAME_ROLE)
        if not is_folder and not primary_name:
            return

        menu = QMenu(self.primaries_view)
        if is_folder:
            rename_group_action = menu.addAction("Rename Group")
            ungroup_action = menu.addAction("Ungroup")
        else:
            rename_action = menu.addAction("Rename")
            group_action = menu.addAction("Group Selected")
            menu.addSeparator()
            split_selected_action = menu.addAction("Split Selected Primaries")
            menu.addSeparator()
            add_linked_work_shape_action = menu.addAction("Add Linked Work Shape")
            convert_to_work_shape_action = menu.addAction("Convert To Work Shape")
            menu.addSeparator()
            add_key_action = menu.addAction("Add Key")
            remove_key_action = menu.addAction("Remove Key")
            remove_all_keys_action = menu.addAction("Remove All Keys")
            break_connections_action = menu.addAction("Break Connections")
            menu.addSeparator()
            delete_action = menu.addAction("Delete")

        if hasattr(menu, "exec"):
            selected_action = menu.exec(self.primaries_view.viewport().mapToGlobal(pos))
        else:
            selected_action = menu.exec_(self.primaries_view.viewport().mapToGlobal(pos))

        if is_folder:
            if selected_action == rename_group_action:
                self._rename_primary_folder(item)
            elif selected_action == ungroup_action:
                self._ungroup_selected_primaries()
            return

        if selected_action == rename_action:
            self._begin_inline_primary_rename(item)
        elif selected_action == group_action:
            self._group_selected_primaries()
        elif selected_action == split_selected_action:
            self._split_selected_shapes(self._selected_primary_tree_names())
        elif selected_action == add_linked_work_shape_action:
            self._add_linked_work_shapes_for(self._selected_primary_tree_names())
        elif selected_action == convert_to_work_shape_action:
            self._convert_shapes_to_work_shapes_for(self._selected_primary_tree_names())
        elif selected_action == add_key_action:
            self._on_primary_add_key(self._selected_primary_tree_names())
        elif selected_action == remove_key_action:
            self._on_primary_remove_key(self._selected_primary_tree_names())
        elif selected_action == remove_all_keys_action:
            self._on_primary_remove_all_keys(self._selected_primary_tree_names())
        elif selected_action == break_connections_action:
            self._on_primary_break_connections(self._selected_primary_tree_names())
        elif selected_action == delete_action:
            self.remove_selected_primaries()


    def _begin_inline_primary_rename(self, item: QTreeWidgetItem) -> None:
        if self.current_editor is None or item is None:
            return
        shape_name = item.data(0, PRIMARY_TREE_NAME_ROLE)
        if not shape_name:
            return
        old_name = str(shape_name)

        if self._primary_rename_editor is not None:
            self._cancel_inline_primary_rename()

        name_index = self.primaries_view.indexFromItem(item, 0)
        item_rect = self.primaries_view.visualRect(name_index)
        if not item_rect.isValid():
            return

        editor = InlineWorkshapeRenameEditor(self.primaries_view.viewport())
        editor.setText(old_name)
        editor.setFrame(False)
        editor.setTextMargins(0, 0, 0, 0)
        editor.setStyleSheet("QLineEdit { border: 0px; padding: 0px; margin: 0px; background: black; color: white; }")
        editor.setGeometry(item_rect)
        editor.selectAll()
        editor.show()
        editor.setFocus(Qt.MouseFocusReason)

        self._primary_rename_editor = editor
        self._primary_rename_old_name = old_name
        editor.submitted.connect(self._commit_inline_primary_rename)
        editor.canceled.connect(self._cancel_inline_primary_rename)


    def _cancel_inline_primary_rename(self) -> None:
        editor = self._primary_rename_editor
        self._primary_rename_editor = None
        self._primary_rename_old_name = ""
        if editor is not None:
            editor.deleteLater()


    def _commit_inline_primary_rename(self) -> None:
        editor = self._primary_rename_editor
        old_name = self._primary_rename_old_name
        self._primary_rename_editor = None
        self._primary_rename_old_name = ""
        if editor is None:
            return

        new_name = (editor.text() or "").strip()
        editor.deleteLater()

        if self.current_editor is None or not old_name:
            return
        if not new_name or new_name == old_name:
            return

        try:
            self._stop_active_blendshape_trackers()
            self.current_editor.rename_primary_shape(old_name, new_name)
        except Exception as exc:
            self._set_status(f"Error renaming primary shape: {exc}", error=True)
            return
        finally:
            self._start_active_blendshape_trackers()

        self._reload_shapes_from_editor()
        renamed_item = self._primary_tree_items.get(new_name)
        if renamed_item is not None:
            self.primaries_view.clearSelection()
            renamed_item.setSelected(True)
            self.primaries_view.setCurrentItem(renamed_item)
            self.primaries_view.scrollToItem(renamed_item)
        self._set_status(f"Renamed primary shape '{old_name}' to '{new_name}'.")


    def _build_tools_panel(self, parent_layout) -> None:
        tools_group = QGroupBox()
        self._tools_group = tools_group
        tools_group.setContentsMargins(0, 0, 0, 0)
        tools_group.setMinimumWidth(self._tools_panel_compact_width)
        tools_group.setMaximumWidth(self._tools_panel_expanded_width)
        tools_group.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        parent_layout.addWidget(tools_group)

        self.tool_buttons = []
        self._tools_panel_buttons = []
        self._tools_panel_button_labels = {}
        self._tools_panel_sections = []
        self._tools_panel_section_labels = {}
        main_tools_layout = QVBoxLayout(tools_group)
        self._compact_layout(main_tools_layout, margin=self.COMPACT_MARGIN)
        main_tools_layout.setSizeConstraint(QLayout.SetMinimumSize)

        tooltip = "Open the MMTools panel."
        self.mmtools_button = self._create_tool_button("MMTools", MMTOOLS_ICON, tooltip, track_enabled=False)
        main_tools_layout.addWidget(self.mmtools_button)

        editor_frame_layout = FrameLayout("Editor")
        self._tools_panel_sections.append(editor_frame_layout)
        self._tools_panel_section_labels[editor_frame_layout] = "Editor"
        self.controller_layout_button = self._create_tool_button("Controller Layout", CONTROLLER_LAYOUT_ICON)

        tooltip = "Rename the selected object to match the current pose."
        self.rename_button = self._create_tool_button("Rename To Pose", RENAME_ICON, tooltip)
        tooltip = "Duplicate the base mesh and move to the side renaming it to the current pose."
        self.extract_at_pose_button = self._create_tool_button("Extract At Pose", DUPLICATE_ICON, tooltip)
        tooltip = "Duplicate the base mesh in its neutral (undeformed) state."
        self.duplicate_neutral_button = self._create_tool_button("Duplicate Neutral",
                                                                 DUPLICATE_HEAD_MESH_ICON,
                                                                 tooltip)
        editor_frame_layout.addWidget(self.controller_layout_button)
        editor_frame_layout.addWidget(self.rename_button)
        editor_frame_layout.addWidget(self.extract_at_pose_button)
        editor_frame_layout.addWidget(self.duplicate_neutral_button)

        edit_shapes_frame_layout = FrameLayout("Shapes Edit")
        self._tools_panel_sections.append(edit_shapes_frame_layout)
        self._tools_panel_section_labels[edit_shapes_frame_layout] = "Shapes Edit"
        tooltip = "Commit the selected meshes to the editor.<br>" \
        "Selected objects with invalid naming will be ignored."
        self.commit_shapes_button = self._create_tool_button("Commit Selected", COMMIT_ICON, tooltip)
        tooltip = "Delete the selected shapes from the focused Primaries or Shapes list"
        self.delete_shapes_button = self._create_tool_button("Delete Shapes",
                                                             DELETE_ICON,
                                                             tooltip)
        self.delete_shapes_button.setFocusPolicy(Qt.NoFocus)
        edit_shapes_frame_layout.addWidget(self.commit_shapes_button)
        edit_shapes_frame_layout.addWidget(self.delete_shapes_button)

        placeholder_shapes_frame_layout = FrameLayout("Placeholders Shapes")
        self._tools_panel_sections.append(placeholder_shapes_frame_layout)
        self._tools_panel_section_labels[placeholder_shapes_frame_layout] = "Placeholders Shapes"
        tooltip = "Create a new Primary with no deltas as a placeholder."
        self.add_primary_button = self._create_tool_button("Add Primary Placeholder", ADD_ICON, tooltip)
        tooltip = "Add a new shape placeholder at the current pose extrapolating the name from the active" \
        "values in the controller." \
        "<br>For example: (lipCornerPuller, 0.5) (jawOpen, 1.0) -> lipCornerPuller50_jawOpen"
        self.add_pose_placeholder_button = self._create_tool_button("Add Pose Placeholder",
                                                                    ADD_AT_POSE_ICON,
                                                                    tooltip)

        placeholder_shapes_frame_layout.addWidget(self.add_primary_button)
        placeholder_shapes_frame_layout.addWidget(self.add_pose_placeholder_button)

        preview_shapes_frame_layout = FrameLayout("Shapes Preview")
        self._tools_panel_sections.append(preview_shapes_frame_layout)
        self._tools_panel_section_labels[preview_shapes_frame_layout] = "Shapes Preview"
        self.unmute_all_shapes_button = self._create_tool_button("Unmute All Shapes", MUTE_OFF_ICON)
        preview_shapes_frame_layout.addWidget(self.unmute_all_shapes_button)
        self.unlock_all_shapes_button = self._create_tool_button("Unlock All Shapes", LOCK_OFF_ICON)
        preview_shapes_frame_layout.addWidget(self.unlock_all_shapes_button)
        tooltip = ("Key a range of motion: a neutral pose plus one pose per selected shape"
                   " of the current system.<br>Choose the shapes, the start frame, the frame"
                   " spacing and the pose hold in the dialog.")
        self.create_shapes_rom_button = self._create_tool_button("Create Shapes ROM",
                                                                 ANIM_ROM_ICON,
                                                                 tooltip)
        preview_shapes_frame_layout.addWidget(self.create_shapes_rom_button)
        self.toggle_hud_button = self._create_tool_button("Toggle HUD", HUD_ICON)
        preview_shapes_frame_layout.addWidget(self.toggle_hud_button)
        tooltip = ("Set the HUD area and font size independently."
                   "<br>Drag inside = move, drag a corner = resize area, mouse wheel = font size."
                   "<br>Shapes fill columns inside the frame; a final ... means more shapes do not fit."
                   "<br>Arrows = nudge, Enter = commit, Esc = cancel, right-click = reset."
                   "<br>The HUD is drawn by Viewport 2.0 and shows in playblasts."
                   " Show &gt; Blue Steel Shapes HUD controls its visibility;"
                   " it also works with Locators hidden and Isolate Select on.")
        self.transform_hud_button = self._create_tool_button("Transform HUD",
                                                             HUD_TRANSFORM_ICON,
                                                             tooltip,
                                                             track_enabled=False)
        self.transform_hud_button.setCheckable(True)
        self.transform_hud_button.setEnabled(False)
        preview_shapes_frame_layout.addWidget(self.transform_hud_button)

        debug_shapes_frame_layout = FrameLayout("Debug")
        self._tools_panel_sections.append(debug_shapes_frame_layout)
        self._tools_panel_section_labels[debug_shapes_frame_layout] = "Debug"
        self.compare_shapes_button = self._create_tool_button("Compare Shapes", COMPARE_MESH_ICON)
        self.compare_shapes_button.setToolTip("Compare the shapes in the editor with meshes in the scene with the same name.")
        debug_shapes_frame_layout.addWidget(self.compare_shapes_button)

        mesh_utilities_frame_layout = FrameLayout("Mesh Utilities")
        self._tools_panel_sections.append(mesh_utilities_frame_layout)
        self._tools_panel_section_labels[mesh_utilities_frame_layout] = "Mesh Utilities"
        tooltip = "Copy the vertex positions of the selected mesh to a clipboard."
        self.copy_vtx_positions_button = self._create_tool_button("Copy Vtx Positions",
                                                                   COPY_VERTICES_ICON,
                                                                   tooltip,
                                                                   track_enabled=False)
        tooltip = "Paste the copied vertex positions onto the selected mesh."
        self.paste_vtx_positions_button = self._create_tool_button("Paste Vtx Positions",
                                                                    PASTE_VERTICES_ICON,
                                                                    tooltip,
                                                                    track_enabled=False)
        mesh_utilities_frame_layout.addWidget(self.copy_vtx_positions_button)
        mesh_utilities_frame_layout.addWidget(self.paste_vtx_positions_button)

        main_tools_layout.addWidget(edit_shapes_frame_layout, 0)
        main_tools_layout.addWidget(placeholder_shapes_frame_layout, 0)
        main_tools_layout.addWidget(editor_frame_layout, 0)
        main_tools_layout.addWidget(preview_shapes_frame_layout, 0)
        main_tools_layout.addWidget(debug_shapes_frame_layout, 0)
        main_tools_layout.addWidget(mesh_utilities_frame_layout, 0)
        for section in self._tools_panel_sections:
            section.layout.setSpacing(0)
            section.content_layout.setContentsMargins(0, 1, 0, 1)
            section.content_layout.setSpacing(1)
        main_tools_layout.addStretch(1)
        self._set_tools_panel_compact_mode(True, force=True)
        tools_group.setMinimumWidth(0)
        main_tools_layout.activate()
        self._tools_panel_compact_width = tools_group.minimumSizeHint().width()
        tools_group.setMinimumWidth(self._tools_panel_compact_width)


    def _create_tool_button(self, label: str,
                            icon: Optional[QIcon] = None,
                            tooltip: Optional[str] = None,
                            *,
                            track_enabled: bool = True) -> QPushButton:
        button = QPushButton(label)
        button.setStyleSheet("text-align: left; padding-left: 2px;")
        if icon is not None:
            button.setIcon(icon)
            button.setIconSize(self._tools_panel_expanded_icon_size)
        if track_enabled:
            self.tool_buttons.append(button)
        self._tools_panel_buttons.append(button)
        self._tools_panel_button_labels[button] = label
        
        if tooltip is not None:
            tooltip_text = f"<b>{label}:</b><br>{tooltip}"
        else:
            tooltip_text = f"<b>{label}</b>"
        button.setToolTip(tooltip_text)
        return button


    def _connect_ui_signals(self) -> None:
        self.refresh_button.clicked.connect(self.refresh_ui)
        self.create_system_button.clicked.connect(self._create_new_editor)
        self.select_base_mesh_button.clicked.connect(self.select_base_mesh)
        self.dock_toggle_button.clicked.connect(self._toggle_docking)
        self.collapse_toggle_button.clicked.connect(self._toggle_collapsed)
        self.dock_close_button.clicked.connect(self.close)
        self.editor_combo.currentTextChanged.connect(self._on_editor_selected)
        if self.heat_map_switch is not None:
            self.heat_map_switch.toggled.connect(self._on_display_heat_map_toggled)
        if self.primaries_view.model() is not None:
            self.primaries_view.model().dataChanged.connect(self._on_primaries_tree_data_changed)
        if self.work_shapes_view.model() is not None:
            self.work_shapes_view.model().dataChanged.connect(self._on_work_shapes_tree_data_changed)
        if self.primary_drop_view.model() is not None:
            self.primary_drop_view.model().dataChanged.connect(self._on_primary_drop_tree_data_changed)
        self._primaries_delegate.valueDragStarted.connect(lambda: self._on_value_drag_state_changed(True))
        self._primaries_delegate.valueDragEnded.connect(lambda: self._on_value_drag_state_changed(False))
        if self._split_primary_slider_delegate is not None:
            self._split_primary_slider_delegate.valueDragStarted.connect(lambda: self._on_value_drag_state_changed(True))
            self._split_primary_slider_delegate.valueDragEnded.connect(lambda: self._on_value_drag_state_changed(False))
        self._shapes_delegate.muteToggleRequested.connect(self._on_shapes_mute_toggle_requested)
        self._shapes_delegate.lockToggleRequested.connect(self._on_shapes_lock_toggle_requested)
        self._active_shapes_delegate.muteToggleRequested.connect(self._on_active_shapes_mute_toggle_requested)
        self._active_shapes_delegate.lockToggleRequested.connect(self._on_active_shapes_lock_toggle_requested)
        self._primary_drop_delegate.muteToggleRequested.connect(self._on_primary_drop_mute_toggle_requested)
        self._primary_drop_delegate.lockToggleRequested.connect(self._on_primary_drop_lock_toggle_requested)
        self._work_shapes_delegate.muteToggleRequested.connect(self._on_work_shapes_mute_toggle_requested)
        self._work_shapes_delegate.connectedMeshRequested.connect(self._on_work_shape_connected_mesh_requested)
        self._work_shapes_delegate.workEditModeToggleRequested.connect(self._on_work_shape_edit_mode_toggle_requested)
        self._work_shapes_delegate.applySelectedWorkShapesRequested.connect(
            self._on_apply_selected_work_shapes_requested
        )
        self._work_shapes_delegate.workShapeMultiplyFactorChanged.connect(
            self._on_work_shape_multiply_factor_changed
        )
        self.primaries_search.searchChanged.connect(self._on_primaries_search_changed)
        self.shapes_search.searchChanged.connect(self._on_shapes_search_changed)
        self.active_shapes_search.searchChanged.connect(self._on_active_shapes_search_changed)
        self.work_shapes_search.searchChanged.connect(self._on_work_shapes_search_changed)
        self.shapes_list_active_button.toggled.connect(self._filter_shapes_active)
        self.shapes_downstream_button.toggled.connect(self._filter_shapes_downstream)
        self.shapes_upstream_button.toggled.connect(self._filter_shapes_upstream)
        self.primary_drop_get_active_button.clicked.connect(self._fill_primary_drop_list_from_active)
        self.primary_drop_add_active_button.clicked.connect(self._add_primary_drop_list_from_active)
        self.primary_drop_view.primaryMoveRequested.connect(self._on_primary_drop_move_requested)
        self.shapes_view.itemClicked.connect(self._on_shapes_item_clicked)
        self.shapes_view.itemSelectionChanged.connect(self._on_shapes_selection_changed)
        self.shapes_view.toggleUpstreamFilterRequested.connect(self._on_shapes_toggle_upstream_filter_requested)
        self.shapes_view.pageNavigationPoseRequested.connect(self._set_shape_pose_by_name)
        self.shapes_view.itemDoubleClicked.connect(self._on_shapes_double_clicked)
        self.shapes_view.itemExpanded.connect(self._on_shapes_item_expanded)
        self.shapes_view.itemCollapsed.connect(self._on_shapes_item_collapsed)
        self.shapes_view.customContextMenuRequested.connect(self._show_shapes_context_menu)
        if self.shapes_view.model() is not None:
            self.shapes_view.model().dataChanged.connect(self._on_shapes_tree_data_changed)
        self.active_shapes_view.customContextMenuRequested.connect(self._show_shapes_context_menu)
        self.active_shapes_view.clicked.connect(self._on_active_shapes_item_clicked)
        self.active_shapes_view.allGroupsToggleRequested.connect(
            self._on_active_shapes_all_groups_toggle_requested
        )
        self.active_shapes_view.doubleClicked.connect(self._on_active_shapes_double_clicked)
        self.work_shapes_view.itemDoubleClicked.connect(self._on_work_shapes_double_clicked)
        self.work_shapes_view.itemExpanded.connect(self._update_work_shape_folder_icon)
        self.work_shapes_view.itemCollapsed.connect(self._update_work_shape_folder_icon)
        self.work_shapes_view.driverPoseRequested.connect(self._on_work_shape_driver_pose_requested)
        self.work_shapes_view.driverRemovalRequested.connect(self._on_work_shape_driver_removal_requested)
        self.work_shapes_view.workShapeMoveRequested.connect(self._on_work_shapes_move_requested)
        self.work_shapes_view.groupRequested.connect(self._group_selected_work_shapes)
        self.work_shapes_view.renameGroupRequested.connect(self._rename_work_shape_folder)
        self.work_shapes_view.ungroupRequested.connect(self._ungroup_selected_work_shapes)
        if self.active_shapes_view.selectionModel() is not None:
            self.active_shapes_view.selectionModel().selectionChanged.connect(self._on_active_shapes_selection_changed)
        self.select_editor_button.clicked.connect(self.select_face_ctrl)
        self.previous_key_button.clicked.connect(self._on_previous_keyframe_clicked)
        self.next_key_button.clicked.connect(self._on_next_keyframe_clicked)
        self.controller_layout_button.clicked.connect(self._show_controller_layout_window)
        self.zero_all_button.clicked.connect(self.zero_all)
        self.rename_button.clicked.connect(self.rename_selected_mesh)
        self.extract_at_pose_button.clicked.connect(self.duplicate_at_value)
        self.duplicate_neutral_button.clicked.connect(self.duplicate_neutral)
        self.add_primary_button.clicked.connect(self._on_add_empty_primary_clicked)
        self.commit_shapes_button.clicked.connect(self.commit_selected)
        self.add_pose_placeholder_button.clicked.connect(self.on_add_empty_at_current_pose)
        self.delete_shapes_button.clicked.connect(self.remove_shapes_from_focused_view)
        self.unmute_all_shapes_button.clicked.connect(self.unmute_all_shapes)
        self.unlock_all_shapes_button.clicked.connect(self.unlock_all_shapes)
        self.create_shapes_rom_button.clicked.connect(self._on_create_shapes_rom_requested)
        self.compare_shapes_button.clicked.connect(self.compare_shapes_debug)
        self.mmtools_button.clicked.connect(self.launch_mmtools)
        self.copy_vtx_positions_button.clicked.connect(meshTools.copy_selected_mesh_vertex_position)
        self.paste_vtx_positions_button.clicked.connect(meshTools.paste_vertex_positions_to_selected_mesh)
        self.toggle_hud_button.clicked.connect(self._on_toggle_hud_clicked)
        self.transform_hud_button.clicked.connect(self._on_transform_hud_clicked)
        self._shape_model.primaryValueCommitted.connect(self._on_primary_value_committed)
        self._shape_model.modelReset.connect(self._update_info_labels)
        self._shape_model.dataChanged.connect(self._on_shape_model_data_changed)
        self._shape_model.modelReset.connect(self._update_delegate_name_columns)
        self._primary_drop_delegate.valueDragStarted.connect(self._on_linked_drag_started)
        self._primary_drop_delegate.valueDragEnded.connect(self._on_linked_drag_ended)
        self._work_shapes_delegate.valueDragStarted.connect(self._on_linked_drag_started)
        self._work_shapes_delegate.valueDragEnded.connect(self._on_linked_drag_ended)
        self._primary_drop_delegate.valueDragDelta.connect(self._on_linked_drag_delta)
        self._work_shapes_delegate.valueDragDelta.connect(self._on_linked_drag_delta)
        self._primary_drop_delegate.valueDragSelectionContext.connect(self._on_linked_drag_selection_context)
        self._work_shapes_delegate.valueDragSelectionContext.connect(self._on_linked_drag_selection_context)
        self.work_add_button.clicked.connect(self._on_add_work_shape_clicked)
        self.work_remove_button.clicked.connect(self._on_remove_work_shapes_clicked)
        self.work_paint_button.clicked.connect(self._on_paint_work_shape_clicked)
        self.apply_work_shapes_button.clicked.connect(self._on_apply_work_shapes_clicked)
        self.auto_edit_work_shape_button.toggled.connect(self._on_auto_edit_work_shape_toggled)
        self.work_shapes_view.currentItemChanged.connect(self._on_work_shapes_current_item_changed)
        if self.work_shapes_view.selectionModel() is not None:
            self.work_shapes_view.itemSelectionChanged.connect(self._on_work_shapes_selection_changed)

        self.primaries_view.itemSelectionChanged.connect(self._on_primaries_selection_changed)
        self.exclusive_filter_action.toggled.connect(self._on_exclusive_filter_toggled)
        self.primaries_view.itemExpanded.connect(self._on_primaries_item_expanded)
        self.primaries_view.itemCollapsed.connect(self._on_primaries_item_collapsed)
        self.primaries_view.itemClicked.connect(self._on_primaries_item_clicked)
        self.primaries_view.pageNavigationPoseRequested.connect(self._set_shape_pose_by_name)
        self.primaries_view.itemDoubleClicked.connect(self._on_primaries_item_double_clicked)
        self.primaries_view.customContextMenuRequested.connect(self._show_primaries_context_menu)
        self.primaries_view.primaryMoveRequested.connect(self._on_primaries_move_requested)
        self.primaries_view.groupRequested.connect(self._group_selected_primaries)
        if self.split_primary_search is not None:
            self.split_primary_search.searchChanged.connect(self._on_split_primary_search_changed)
        if self.split_primaries_tree is not None:
            self.split_primaries_tree.assignmentChanged.connect(self._on_primary_split_group_changed)
            self.split_primaries_tree.model().dataChanged.connect(self._on_split_primaries_tree_data_changed)
            self.split_primaries_tree.setContextMenuPolicy(Qt.CustomContextMenu)
            self.split_primaries_tree.customContextMenuRequested.connect(self._show_split_primaries_context_menu)
            self.split_primaries_tree.itemDoubleClicked.connect(self._on_split_primaries_item_double_clicked)
        if self.split_groups_tree is not None:
            self.split_groups_tree.mapSelected.connect(self._on_split_group_map_selected)
            self.split_groups_tree.mapsChanged.connect(self._on_split_group_maps_changed)
            self.split_groups_tree.mapDraggedOut.connect(self._on_split_group_map_dragged_out)
            self.split_groups_tree.groupSelected.connect(self._on_split_group_selection_changed)
        if self.split_maps_list is not None:
            self.split_maps_list.currentMapChanged.connect(self._on_split_map_selection_changed)
            self.split_maps_list.customContextMenuRequested.connect(self._show_split_maps_context_menu)
        if self.split_map_weights_list is not None:
            self.split_map_weights_list.customContextMenuRequested.connect(self._show_split_map_weights_context_menu)
            self.split_map_weights_list.currentItemChanged.connect(self._on_split_map_weight_selection_changed)
            self.split_map_weights_list.model().dataChanged.connect(self._on_split_map_weight_value_changed)
        if hasattr(self, "split_group_add_button"):
            self.create_split_editor_button.clicked.connect(self._on_create_split_shapes_editor_requested)
            self.split_group_add_button.clicked.connect(self._on_create_split_group_clicked)
            self.split_group_remove_button.clicked.connect(self._on_remove_split_group_clicked)
            self.split_group_rename_button.clicked.connect(self._on_rename_split_group_clicked)
            self.split_map_add_button.clicked.connect(self._on_add_split_map_clicked)
            self.split_map_rename_button.clicked.connect(self._on_rename_split_map_clicked)
            self.split_map_remove_button.clicked.connect(self._on_remove_split_map_clicked)
            self.split_map_check_normalization_button.clicked.connect(lambda: self._check_split_maps_normalization(split_map_name=None))
            self.split_map_edit_button.clicked.connect(self._on_edit_split_map_clicked)
            self.split_map_weight_add_button.clicked.connect(self._on_add_split_map_weight_clicked)
            self.split_map_weight_rename_button.clicked.connect(self._on_rename_split_map_weight_clicked)
            self.split_map_weight_remove_button.clicked.connect(self._on_remove_split_map_weight_clicked)
            self.split_map_paint_mask_button.clicked.connect(self._on_paint_split_map_weight_mask_clicked)
            self.split_map_weight_normalize_button.clicked.connect(self._on_normalize_edit_split_map_weights_clicked)
            self.split_map_weight_apply_button.clicked.connect(self._on_apply_edit_split_map_clicked)
            self.split_map_weight_cancel_button.clicked.connect(self._on_cancel_edit_split_map_clicked)

        self._apply_shapes_name_sort()
        self._sort_primaries_tree()
        self._update_tools_button_panel()
        self._update_work_shape_button_panel()
        if self._main_splitter is not None:
            self._main_splitter.splitterMoved.connect(self._on_main_splitter_moved)
        if self._editor_splitter is not None:
            self._editor_splitter.splitterMoved.connect(self._on_editor_splitter_moved)
        if self._third_column_splitter is not None:
            self._third_column_splitter.splitterMoved.connect(self._on_third_column_splitter_moved)
        if self._split_groups_splitter is not None:
            self._split_groups_splitter.splitterMoved.connect(self._on_split_groups_splitter_moved)
        if self._split_maps_lists_splitter is not None:
            self._split_maps_lists_splitter.splitterMoved.connect(self._on_split_maps_splitter_moved)
        if self._split_map_weights_splitter is not None:
            self._split_map_weights_splitter.splitterMoved.connect(self._on_split_map_weights_splitter_moved)
        if self.main_tabs is not None:
            self.main_tabs.currentChanged.connect(self._on_main_tab_changed)
        self._install_key_state_providers()


    def _install_key_state_providers(self) -> None:
        """Let the primary-bearing views paint the keyframe cue.

        The item delegate asks its view for a ``key_state_provider`` while
        painting, so pointing the views at the window keeps per-frame updates to
        a ``viewport().update()`` instead of a model-wide ``dataChanged``.

        Returns:
            None
        """
        for view in (
            self.primaries_view,
            self.primary_drop_view,
            self.shapes_view,
            self.active_shapes_view,
        ):
            if view is not None:
                view.key_state_provider = self._key_state_for


    def _on_main_splitter_moved(self, _pos: int, _index: int) -> None:
        self._sync_tools_panel_compact_mode_from_splitter()
        self._update_shapes_header_compact_mode()
        self._update_delegate_name_columns()


    def _on_editor_splitter_moved(self, _pos: int, _index: int) -> None:
        self._update_shapes_header_compact_mode()
        self._update_delegate_name_columns()


    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._schedule_initial_splitter_layout()
        self._update_shapes_header_compact_mode()


    def _update_shapes_header_compact_mode(self) -> None:
        if not self._shapes_header_buttons:
            return
        available_width = self.shapes_view.width()
        compact = available_width < self._shapes_header_full_width
        if compact == self._shapes_header_compact_mode:
            return
        self._shapes_header_compact_mode = compact
        for button in self._shapes_header_buttons:
            button.setText("" if compact else self._shapes_header_button_labels[button])


    def _set_splitter_first_pane_size(self, splitter: QSplitter, target_width: int) -> None:
        sizes = splitter.sizes()
        if len(sizes) < 2:
            return
        current_width = sizes[0]
        target_width = max(1, min(target_width, current_width + sizes[1] - 1))
        first_list_width = sizes[1] - (target_width - current_width)
        new_sizes = [target_width, first_list_width] + sizes[2:]
        was_blocked = splitter.blockSignals(True)
        try:
            splitter.setSizes(new_sizes)
        finally:
            splitter.blockSignals(was_blocked)


    def _on_split_groups_splitter_moved(self, pos: int, index: int) -> None:
        if self._split_groups_splitter is None or index != 1:
            return
        compact_width = 30
        expanded_width = self._split_group_buttons_expanded_width
        compact = pos < (compact_width + expanded_width) // 2
        self._set_split_group_buttons_compact_mode(compact)
        self._set_splitter_first_pane_size(
            self._split_groups_splitter,
            compact_width if compact else expanded_width,
        )


    def _set_split_group_buttons_compact_mode(self, compact: bool) -> None:
        if (
            self._split_groups_group_widget is None
            or self._split_group_controls_widget is None
            or not self._split_group_buttons
        ):
            return
        if compact == self._split_group_buttons_compact_mode:
            return
        self._split_group_buttons_compact_mode = compact
        for button in self._split_group_buttons:
            button.setText(
                "" if compact else self._split_group_button_labels[button]
            )
            button.setStyleSheet(
                "text-align: center; padding-left: 0px;"
                if compact
                else "text-align: left; padding-left: 2px;"
            )
            button.setIconSize(
                self._tools_panel_compact_icon_size
                if compact
                else self._tools_panel_expanded_icon_size
            )
            button.updateGeometry()


    def _on_split_maps_splitter_moved(self, pos: int, index: int) -> None:
        if self._split_maps_lists_splitter is None or index != 1:
            return
        compact_width = 30
        expanded_width = self._split_map_buttons_expanded_width
        compact = pos < (compact_width + expanded_width) // 2
        self._set_split_map_buttons_compact_mode(compact)
        self._set_splitter_first_pane_size(
            self._split_maps_lists_splitter,
            compact_width if compact else expanded_width,
        )


    def _set_split_map_buttons_compact_mode(self, compact: bool) -> None:
        if (
            self._split_maps_lists_splitter is None
            or self._split_map_controls_widget is None
            or not self._split_map_buttons
        ):
            return
        if compact == self._split_map_buttons_compact_mode:
            return
        self._split_map_buttons_compact_mode = compact
        for button in self._split_map_buttons:
            button.setText(
                "" if compact else self._split_map_button_labels[button]
            )
            button.setStyleSheet(
                "text-align: center; padding-left: 0px;"
                if compact
                else "text-align: left; padding-left: 2px;"
            )
            button.setIconSize(
                self._tools_panel_compact_icon_size
                if compact
                else self._tools_panel_expanded_icon_size
            )
            button.updateGeometry()


    def _on_split_map_weights_splitter_moved(self, _pos: int, index: int) -> None:
        if self._split_map_weights_splitter is None or index != 1:
            return
        sizes = self._split_map_weights_splitter.sizes()
        if len(sizes) < 2:
            return
        compact_width = 30
        expanded_width = self._split_map_weight_buttons_expanded_width
        compact = sizes[0] < (compact_width + expanded_width) // 2
        self._set_split_map_weight_buttons_compact_mode(compact)
        total_width = sum(sizes)
        target_width = compact_width if compact else expanded_width
        self._split_map_weights_splitter.setSizes([
            target_width,
            max(1, total_width - target_width),
        ])


    def _set_split_map_weight_buttons_compact_mode(self, compact: bool) -> None:
        if (
            self._split_map_weights_splitter is None
            or self._split_map_weight_controls_widget is None
            or not self._split_map_weight_buttons
        ):
            return
        if compact == self._split_map_weight_buttons_compact_mode:
            return
        self._split_map_weight_buttons_compact_mode = compact
        for button in self._split_map_weight_buttons:
            button.setText(
                "" if compact else self._split_map_weight_button_labels[button]
            )
            button.setStyleSheet(
                "text-align: center; padding-left: 0px;"
                if compact
                else "text-align: left; padding-left: 2px;"
            )
            button.setIconSize(
                self._tools_panel_compact_icon_size
                if compact
                else self._tools_panel_expanded_icon_size
            )
            button.updateGeometry()


    def _on_third_column_splitter_moved(self, _pos: int, _index: int) -> None:
        self._update_third_column_section_minimums()
        self._update_delegate_name_columns()


    def _on_main_tab_changed(self, index: int) -> None:
        if self.main_tabs is None:
            return
        # tab_name = self.main_tabs.tabText(index)
        is_split_tab = self._is_split_tab_active()
        self._sync_split_map_edit_mesh_visibility(is_split_tab)
        if is_split_tab:
            # we need to update the split primaries values
            self._refresh_split_primary_assignments()
            if self._split_settings_refresh_pending:
                self._reload_split_settings_from_editor()


    def _is_split_tab_active(self) -> bool:
        return bool(self.main_tabs is not None and self.main_tabs.currentIndex() == 1)


    def _sync_split_map_edit_mesh_visibility(self, visible: bool) -> None:
        if self.current_editor is None:
            return
        try:
            if self.current_editor.get_current_edit_split_map() is None:
                return
            self.current_editor.switch_visibility_to_split_map_edit_mesh(visible)
        except Exception as exc:
            self._set_status(f"Error switching split-map edit mesh visibility: {exc}", error=True)


    def _update_third_column_section_minimums(self) -> None:
        if self._third_column_splitter is None or not self._third_column_sections:
            return
        sizes = self._third_column_splitter.sizes()
        for section, size in zip(self._third_column_sections, sizes):
            section.setMinimumWidth(0)
            if size <= 0:
                section.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            else:
                section.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
            section.updateGeometry()


    def _force_tools_panel_startup_compact_mode(self) -> None:
        self._set_tools_panel_compact_mode(True, force=True)
        if self._main_splitter is not None:
            sizes = self._main_splitter.sizes()
            if sizes:
                total_width = sum(sizes)
                remainder_width = max(0, total_width - self._tools_panel_compact_width)
                remainder = sizes[1:] if len(sizes) > 1 else []
                remainder_total = sum(remainder)
                if remainder and remainder_total > 0:
                    new_remainder = [max(1, int(round(remainder_width * (size / remainder_total)))) for size in remainder]
                    delta = remainder_width - sum(new_remainder)
                    new_remainder[-1] = max(1, new_remainder[-1] + delta)
                else:
                    return
                was_blocked = self._main_splitter.blockSignals(True)
                try:
                    self._main_splitter.setSizes([self._tools_panel_compact_width] + new_remainder)
                finally:
                    self._main_splitter.blockSignals(was_blocked)
        self._set_tools_panel_compact_mode(True, force=True)


    def _sync_tools_panel_compact_mode_from_splitter(self) -> None:
        if self._main_splitter is None:
            return
        sizes = self._main_splitter.sizes()
        if not sizes:
            return
        self._set_tools_panel_compact_mode(sizes[0] <= self._tools_panel_compact_threshold)


    def _set_tools_panel_compact_mode(self, compact: bool, *, force: bool = False) -> None:
        if compact == self._tools_panel_compact_mode and not force:
            return
        self._tools_panel_compact_mode = compact

        if self._tools_group is not None:
            if compact:
                self._tools_group.setMinimumWidth(self._tools_panel_compact_width)
                self._tools_group.setMaximumWidth(self._tools_panel_expanded_width)
            else:
                self._tools_group.setMinimumWidth(self._tools_panel_compact_width)
                self._tools_group.setMaximumWidth(self._tools_panel_expanded_width)

        for button in self._tools_panel_buttons:
            label = self._tools_panel_button_labels.get(button, "")
            has_icon = not button.icon().isNull()
            button.setVisible(has_icon or not compact)
            if compact:
                button.setText("")
                button.setStyleSheet("text-align: center; padding-left: 0px;")
                button.setIconSize(self._tools_panel_compact_icon_size)
                button.setFixedHeight(26)
            else:
                button.setText(label)
                button.setStyleSheet("text-align: left; padding-left: 2px;")
                button.setIconSize(self._tools_panel_expanded_icon_size)
                button.setMinimumHeight(0)
                button.setMaximumHeight(16777215)

        for section in self._tools_panel_sections:
            title_button = getattr(section, "title", None)
            if title_button is None:
                continue
            label = self._tools_panel_section_labels.get(section, "")
            if compact:
                title_button.setText("")
                title_button.setToolButtonStyle(Qt.ToolButtonIconOnly)
                title_button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                section.layout.setContentsMargins(1, 1, 1, 1)
            else:
                title_button.setText(label)
                title_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
                title_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                section.layout.setContentsMargins(2, 2, 2, 2)


    def _update_select_base_mesh_tooltip(self) -> None:
        """Refresh the base mesh button tooltip with the active system's mesh name.

        Shows only the mesh name, stripped of its full DAG path.

        Returns:
            None

        Example:
            >>> win._update_select_base_mesh_tooltip()
        """
        button = getattr(self, "select_base_mesh_button", None)
        if button is None:
            return
        base_mesh = None
        try:
            base_mesh = self.current_editor.base_mesh if self.current_editor else None
        except Exception:
            base_mesh = None
        short_name = base_mesh.split("|")[-1] if base_mesh else "-"
        button.setToolTip(f"select: {short_name}")


    def _update_tools_button_panel(self) -> None:
        activate = self.current_editor is not None
        base_mesh_button = getattr(self, "select_base_mesh_button", None)
        if base_mesh_button is not None:
            base_mesh_button.setEnabled(activate)
        self._update_select_base_mesh_tooltip()
        for button in self.tool_buttons:
            button.setEnabled(activate)
        self._update_transform_hud_button()
        if self.rename_editor_action is not None:
            self.rename_editor_action.setEnabled(activate)
        if self.explode_container_action is not None:
            self.explode_container_action.setEnabled(activate)
        if self.fix_invisible_blendshapes_action is not None:
            self.fix_invisible_blendshapes_action.setEnabled(activate)
        if self.create_editor_from_proxy_mesh_action is not None:
            self.create_editor_from_proxy_mesh_action.setEnabled(activate)
        if self.update_base_mesh_action is not None:
            self.update_base_mesh_action.setEnabled(activate)
        if self.convert_simplex_action is not None:
            self.convert_simplex_action.setEnabled(activate)
        if self.connect_simplex_controllers_action is not None:
            self.connect_simplex_controllers_action.setEnabled(activate)
        if self.prepare_for_publishing_action is not None:
            self.prepare_for_publishing_action.setEnabled(activate)
        for action in self.blendshape_node_io_actions:
            action.setEnabled(activate)
        if self.main_tabs is not None:
            self.main_tabs.setTabEnabled(1, activate)


    def _set_split_settings_enabled(self, enabled: bool) -> None:
        for widget in [
            self.split_primary_search,
            self.split_primaries_tree,
            self.split_groups_tree,
            self.split_maps_list,
            self.split_map_weights_list,
            getattr(self, "split_group_add_button", None),
            getattr(self, "split_group_remove_button", None),
            getattr(self, "split_group_rename_button", None),
            getattr(self, "split_map_add_button", None),
            getattr(self, "split_map_rename_button", None),
            getattr(self, "split_map_remove_button", None),
            getattr(self, "split_map_check_normalization_button", None),
            getattr(self, "split_map_edit_button", None),
            getattr(self, "split_map_weight_add_button", None),
            getattr(self, "split_map_weight_rename_button", None),
            getattr(self, "split_map_weight_remove_button", None),
            getattr(self, "split_map_paint_mask_button", None),
            getattr(self, "split_map_weight_normalize_button", None),
            getattr(self, "split_map_weight_apply_button", None),
            getattr(self, "split_map_weight_cancel_button", None),
        ]:
            if widget is not None:
                widget.setEnabled(enabled)

