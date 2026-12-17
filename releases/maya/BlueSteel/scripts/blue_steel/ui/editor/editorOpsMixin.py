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

from typing import Optional, Sequence
import os

from maya import cmds

from ...api.editor import BlueSteelEditor, ShapeImportCancelled, WeightsTransferMethod
from ...api.mayaUtils import undoable
from ...converters.simplex.ui.dialog import show_simplex_converter_dialog
from ...converters.simplex import commands as simplex_commands
from ...mmtools import ui
from .importSplitDataDialog import (
    NEUTRAL_OBJ_FILENAME,
    ImportSplitDataDialog,
    transfer_method_label,
)
from .mainWindowMixin import MainWindowMixin
from .shapesRomDialog import ShapesRomDialog
from .controllerLayoutWindow import ControllerLayoutWindow
from .hudTransformGizmo import HudTransformGizmo
from ...api import hudManager
from .qt import (
    is_valid_qt_object,
    QAction,
    QDialog,
    QGuiApplication,
    QHBoxLayout,
    QInputDialog,
    QMenuBar,
    QMessageBox,
    QPushButton,
    QSize,
    QSizePolicy,
    QWidget,
    Qt,
    exec_dialog,
    get_maya_main_window,
)


def _maya_file_dialog(
    caption: str,
    file_mode: int,
    file_filter: str = "",
    ok_caption: str = "Select",
) -> Optional[str]:
    """Show Maya's native file dialog and return the selected path.

    Parameters:
        caption (str): The dialog window title.
        file_mode (int): The Maya ``fileDialog2`` mode (0 save, 1 open,
            3 directory).
        file_filter (str): Optional file type filter, for example
            ``"Alembic Files (*.abc)"``.
        ok_caption (str): Label for the dialog's accept button.

    Returns:
        Optional[str]: The selected path, or ``None`` when the dialog is
            cancelled.
    """
    kwargs = {
        "caption": caption,
        "fileMode": file_mode,
        "dialogStyle": 2,
        "okCaption": ok_caption,
    }
    if file_filter:
        kwargs["fileFilter"] = file_filter
    result = cmds.fileDialog2(**kwargs)
    if not result:
        return None
    return result[0]


def _maya_open_file_dialog(
    caption: str,
    file_filter: str,
    ok_caption: str = "Import",
) -> Optional[str]:
    """Show Maya's open-file dialog and return the selected path.

    Parameters:
        caption (str): The dialog window title.
        file_filter (str): File type filter entries separated by ``;;``.
        ok_caption (str): Label for the dialog's accept button.

    Returns:
        Optional[str]: The selected path, or ``None`` when cancelled.
    """
    return _maya_file_dialog(
        caption, 1, file_filter=file_filter, ok_caption=ok_caption)


def _maya_save_file_dialog(
    caption: str,
    file_filter: str,
    ok_caption: str = "Export",
) -> Optional[str]:
    """Show Maya's save-file dialog and return the chosen path.

    Parameters:
        caption (str): The dialog window title.
        file_filter (str): File type filter entries separated by ``;;``.
        ok_caption (str): Label for the dialog's accept button.

    Returns:
        Optional[str]: The chosen path, or ``None`` when cancelled.
    """
    return _maya_file_dialog(
        caption, 0, file_filter=file_filter, ok_caption=ok_caption)


def _maya_directory_dialog(
    caption: str,
    ok_caption: str = "Select",
) -> Optional[str]:
    """Show Maya's directory dialog and return the chosen directory.

    Parameters:
        caption (str): The dialog window title.
        ok_caption (str): Label for the dialog's accept button.

    Returns:
        Optional[str]: The chosen directory, or ``None`` when cancelled.
    """
    return _maya_file_dialog(caption, 3, ok_caption=ok_caption)


class EditorOpsMixin(MainWindowMixin):
    def _show_controller_layout_window(self) -> None:
        """Open (or raise) the controller layout window for the active editor.

        Creates the window on first use, binds the current editor, and brings
        it to the front.

        Returns:
            None
        """
        if not is_valid_qt_object(self._controller_layout_window):
            # A wrapper that outlived its C++ object can never be shown again.
            self._controller_layout_window = None
        if self._controller_layout_window is None:
            maya_parent = get_maya_main_window() or self
            window = ControllerLayoutWindow(
                self._editor_for_controller_layout,
                lambda msg: self._set_status(msg),
                maya_parent,
            )
            window.destroyed.connect(
                lambda *_args, destroyed=window: self._clear_controller_layout_window_ref(destroyed)
            )
            self._controller_layout_window = window
        self._controller_layout_window.set_current_editor(self.current_editor)
        self._controller_layout_window.show()
        self._controller_layout_window.raise_()
        self._controller_layout_window.activateWindow()


    def _editor_for_controller_layout(self) -> Optional[BlueSteelEditor]:
        """Return the active editor for the controller layout window.

        Returns:
            Optional[BlueSteelEditor]: The current editor, or ``None``.
        """
        return self.current_editor


    def _clear_controller_layout_window_ref(self, window: Optional[QWidget] = None) -> None:
        """Clear the cached controller layout window reference.

        Parameters:
            window (Optional[QWidget]): The destroyed window. When given, the
                reference is only cleared if it still points at that instance,
                so a late ``destroyed`` signal cannot drop the reference of a
                window that was created afterwards.

        Returns:
            None
        """
        if window is not None and self._controller_layout_window is not window:
            return
        self._controller_layout_window = None


    @undoable
    def commit_selected(self) -> None:
        """Commit the selected meshes to the active editor's shapes.

        Resolves polygon meshes from the current scene selection and calls
        ``commit_shapes``, reporting how many meshes were committed.

        Returns:
            None

        Example:
            >>> win.commit_selected()
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        selected = cmds.ls(selection=True, flatten=True)
        if not selected:
            self._set_status("No items selected in the scene.", warning=True)
            return

        selected_components = cmds.filterExpand(selected, selectionMask=(31, 32, 34)) or None
        if selected_components:
            selected_transfom = selected_components[0].split(".")[0]
            if cmds.nodeType(selected_transfom) == "mesh":
                selected_transfom = cmds.listRelatives(selected_transfom, parent=True, fullPath=True)[0] or []
            
            selected_meshes = [selected_transfom] or []
            
        else:
            # we need to check if the selected transforms have shape nodes under them, otherwise we might end up committing the transform instead of the shape
            selected_meshes = []
            for transform in selected:
                shapes = cmds.listRelatives(transform, shapes=True, fullPath=True) or []
                for shape in shapes:
                    if cmds.nodeType(shape) == "mesh":
                        selected_meshes.append(transform)
                        break
        if not selected_meshes:
            self._set_status("No polygon meshes found in selection.", warning=True)
            return

        failed_shapes = []
        try:
            if self.blendshape_tracker is not None:
                self.blendshape_tracker.stop()
            failed_shapes = self.current_editor.commit_shapes(selected_meshes)
        except Exception as exc:
            self._set_status(f"Error committing shapes: {exc}", error=True)
            return
        finally:
            if self.blendshape_tracker is not None:
                self.blendshape_tracker.start()
            self._reload_shapes_from_editor()
            if selected_components:
                cmds.select(selected_components, replace=True)

        committed_count = len(selected_meshes) - len(failed_shapes)
        meshes_label = "poly mesh" if len(selected_meshes) == 1 else "poly meshes"
        self._set_status(f"Committed {committed_count} {meshes_label} to '{self.current_editor.name}'.")


    def on_add_empty_at_current_pose(self) -> None:
        """Add the current pose of as an empty shape.

        Creates the shape from the active editor, then selects it in the
        Shapes tree.

        Returns:
            None

        Example:
            >>> win.add_empty_at_current_pose()
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return
        
        try:
            if self.blendshape_tracker is not None:
                self.blendshape_tracker.stop()
            committed_shape_name = self.current_editor.add_empty_at_current_pose()
        except Exception as exc:
            self._set_status(f"Error adding shape at current pose: {exc}", error=True)
            return
        finally:
            if self.blendshape_tracker is not None:
                self.blendshape_tracker.start()
            self._reload_shapes_from_editor()

        if committed_shape_name:
            self._set_shape_pose_by_name(committed_shape_name)
            selected = self._select_shape_in_shapes_tree(committed_shape_name, ensure_visible=True)
            if selected:
                self._set_status(f"Added shape '{committed_shape_name}' at current pose, and selected it in Shapes.")
            else:
                self._set_status(
                    f"Added shape '{committed_shape_name}' at current pose, but could not select it in Shapes.",
                    warning=True,
                )
        else:
            self._set_status("Added shape at current pose, but no active values found to determine the name.", warning=True)


    def _on_add_empty_primary_clicked(self) -> None:
        """Prompt for a name and add a new primary shape to the active editor.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        shape_name, ok = QInputDialog.getText(
            self,
            "Add Primary",
            "Enter primary shape name:",
        )
        shape_name = (shape_name or "").strip()
        if not ok or not shape_name:
            self._set_status("Add primary cancelled.")
            return

        try:
            self._stop_active_blendshape_trackers()
            self.current_editor.add_empty_primary_shape(shape_name)
        except Exception as exc:
            self._set_status(f"Error adding primary shape: {exc}", error=True)
            return
        finally:
            self._start_active_blendshape_trackers()

        self._reload_shapes_from_editor()
        added_item = self._primary_tree_items.get(shape_name)
        if added_item is not None:
            self.primaries_view.clearSelection()
            added_item.setSelected(True)
            self.primaries_view.setCurrentItem(added_item)
            self.primaries_view.scrollToItem(added_item)
        self._set_status(f"Added primary shape '{shape_name}'.")


    def remove_selected_shapes(self, shape_names: Optional[Sequence[str]] = None) -> None:
        """Remove shapes from the active editor.

        Parameters:
            shape_names (Optional[Sequence[str]]): Names to remove; defaults
                to the current Shapes-tree selection.

        Returns:
            None

        Example:
            >>> win.remove_selected_shapes(["Smile"])
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        shape_names = list(shape_names) if shape_names else self._selected_shape_names_from_shapes_view()
        if not shape_names:
            self._set_status("No shapes selected.", warning=True)
            return

        try:
            if self.blendshape_tracker is not None:
                self.blendshape_tracker.stop()
            removed_shapes = self.current_editor.remove_shapes(shape_names)
        except Exception as exc:
            self._set_status(f"Error removing shapes: {exc}", error=True)
            return
        finally:
            if self.blendshape_tracker is not None:
                self.blendshape_tracker.start()

        self._reload_shapes_from_editor()
        self._set_status(f"Removed {len(removed_shapes)} shape(s) from '{self.current_editor.name}'.")


    def remove_shapes_from_focused_view(self) -> None:
        """Remove selected shapes from whichever view currently has focus.

        Returns:
            None

        Example:
            >>> win.remove_shapes_from_focused_view()
        """
        if self.primaries_view.hasFocus():
            self.remove_selected_primaries()
            return
        if self.shapes_view.hasFocus():
            self.remove_selected_shapes()
            return
        self._set_status("Focus the Primaries or Shapes list before removing shapes.", warning=True)


    def remove_selected_primaries(self) -> None:
        """Remove the selected primary shapes and their dependents.

        Returns:
            None

        Example:
            >>> win.remove_selected_primaries()
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        primary_names = self._selected_primary_tree_names()
        if not primary_names:
            self._set_status("No primaries selected.", warning=True)
            return

        try:
            self._stop_active_blendshape_trackers()
            removed_shapes = self.current_editor.remove_shapes(primary_names)
        except Exception as exc:
            self._set_status(f"Error removing primaries: {exc}", error=True)
            return
        finally:
            self._start_active_blendshape_trackers()

        self._reload_shapes_from_editor()
        self._set_status(
            f"Removed {len(primary_names)} primary shape(s) and "
            f"{len(removed_shapes) - len(primary_names)} dependent shape(s) from '{self.current_editor.name}'."
        )


    def toggle_mute_selected_shapes(self) -> None:
        """Toggle the mute state of the selected shapes.

        Returns:
            None

        Example:
            >>> win.toggle_mute_selected_shapes()
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        shape_names = self._selected_shape_names_from_shapes_view()
        if not shape_names:
            self._set_status("No shapes selected.", warning=True)
            return

        try:
            for shape_name in shape_names:
                shape = self.current_editor.get_shape(shape_name)
                if shape is not None:
                    self.current_editor.set_shape_mute_state(shape, not bool(getattr(shape, "muted", False)))
        except Exception as exc:
            self._set_status(f"Error toggling mute state: {exc}", error=True)
            return

        self._reload_shapes_from_editor()
        self._set_status(f"Toggled mute for {len(shape_names)} shape(s).")


    def unmute_all_shapes(self) -> None:
        """Unmute every shape in the active editor.

        Returns:
            None

        Example:
            >>> win.unmute_all_shapes()
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return
        try:
            self.current_editor.unmute_all_shapes()
        except Exception as exc:
            self._set_status(f"Error unmuting all shapes: {exc}", error=True)
            return
        self._reload_shapes_from_editor()
        self._set_status(f"All shapes in '{self.current_editor.name}' are unmuted.")


    def unlock_all_shapes(self) -> None:
        """Unlock every shape in the active editor.

        Returns:
            None

        Example:
            >>> win.unlock_all_shapes()
        """
        print("Unlocking all shapes...")
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return
        if getattr(self.current_editor, "locked_shapes", None) is None:
            self.current_editor.locked_shapes = set()

        self.current_editor.unlock_all_shapes()
        self._shape_model.refresh_locked_states_from_editor()
        self._set_status(f"All shapes in '{self.current_editor.name}' are unlocked.")


    def select_face_ctrl(self) -> None:
        """Select the active editor's face controller in the scene.

        Returns:
            None

        Example:
            >>> win.select_face_ctrl()
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return
        cmds.select(self.current_editor.face_ctrl, replace=True)
        self._set_status(f"Selected controller '{self.current_editor.face_ctrl}'.")


    def select_base_mesh(self) -> None:
        """Select the active editor's base mesh in the scene.

        Returns:
            None

        Example:
            >>> win.select_base_mesh()
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return
        try:
            self.current_editor.select_base_mesh()
        except Exception as exc:
            self._set_status(f"Failed selecting the base mesh: {exc}", error=True)
            return
        self._set_status(f"Selected base mesh '{self.current_editor.base_mesh}'.")


    def zero_all(self) -> None:
        """Zero out all shape values in the active editor.

        Refreshes the shape model and primary tree sliders afterwards.

        Returns:
            None

        Example:
            >>> win.zero_all()
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return
        try:
            if self.blendshape_tracker is not None:
                self.blendshape_tracker.stop()
            self.current_editor.zero_out()
            changed_rows = self._shape_model.refresh_values_from_editor()
            for changed_name, changed_value, is_primary in changed_rows:
                if is_primary:
                    self._sync_primary_tree_slider(changed_name, changed_value)
            self._resort_value_sorted_lists_if_needed()
        except Exception as exc:
            self._set_status(f"Error zeroing out shapes: {exc}", error=True)
            return
        finally:
            if self.blendshape_tracker is not None:
                self.blendshape_tracker.start()
        self._set_status(f"All shapes in '{self.current_editor.name}' have been zeroed.")


    def rename_selected_mesh(self) -> None:
        """Rename the selected mesh to the active editor's current pose name.

        Returns:
            None

        Example:
            >>> win.rename_selected_mesh()
        """
        selection = cmds.ls(selection=True)
        if not selection:
            self._set_status("No items selected in the scene.", warning=True)
            return
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return
        if selection[0] == self.current_editor.base_mesh:
            self._set_status("Cannot rename the base mesh.", warning=True)
            return
        pose_name = self.current_editor.get_active_state_name()
        if not pose_name:
            self._set_status("No active pose found.", warning=True)
            return
        new_name = cmds.rename(selection[0], pose_name)
        self._set_status(f"Renamed mesh to '{new_name}'.")


    def extract_selected(self, selected_shapes) -> None:
        """Extract the selected shapes into a mesh at the current pose.

        Parameters:
            selected_shapes: The shape names to extract.

        Returns:
            None

        Example:
            >>> win.extract_selected(["Smile"])
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        try:
            extracted = self.current_editor.extract_shapes_to_mesh(selected_shapes)
        except Exception as exc:
            self._set_status(f"Error extracting shape: {exc}", error=True)
            return
        self._reload_shapes_from_editor()
        self._set_status(f"Extracted shape '{extracted}' from current pose.")


    def duplicate_at_value(self) -> None:
        """Duplicate the base mesh at the current pose.

        Returns:
            None

        Example:
            >>> win.duplicate_at_value()
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return
        try:
            extracted = self.current_editor.duplicate_base_mesh_at_current_pose()
        except Exception as exc:
            self._set_status(f"Error duplicating to new pose: {exc}", error=True)
            return
        self._set_status(f"Duplicated current pose to '{extracted}'.")


    def duplicate_neutral(self) -> None:
        """Duplicate the base mesh in its neutral (undeformed) state.

        Returns:
            None

        Example:
            >>> win.duplicate_neutral()
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return
        try:
            duplicated = self.current_editor.duplicate_base_mesh_neutral_state(mesh_name="neutral")
        except Exception as exc:
            self._set_status(f"Error duplicating neutral base mesh: {exc}", error=True)
            return
        short_name = cmds.ls(duplicated, long=False)[0]
        self._set_status(f"Duplicated neutral base mesh as '{short_name}'.")


    def launch_mmtools(self) -> None:
        """Toggle the mmTools window open or closed.

        Returns:
            None

        Example:
            >>> win.launch_mmtools()
        """
        workspace_control = "MMToolsWorkspaceControl"
        if (
            cmds.workspaceControl(workspace_control, query=True, exists=True)
            and cmds.workspaceControl(workspace_control, query=True, visible=True)
        ):
            cmds.workspaceControl(workspace_control, edit=True, close=True)
            cmds.deleteUI(workspace_control, control=True)
            ui.WINDOW = None
            return
        ui.show()


    def _on_toggle_hud_clicked(self) -> None:
        """Toggle the HUD display for the active editor.

        Holding Alt while clicking toggles the list-combo variant.

        Returns:
            None
        """
        modifiers = QGuiApplication.keyboardModifiers()
        alt_pressed = bool(modifiers & Qt.AltModifier)
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return
        self._close_hud_transform_gizmo()
        try:
            self.current_editor.toggle_hud_display(state=not self.current_editor.hud_on, list_combos= not alt_pressed)
        except Exception as exc:
            self._update_transform_hud_button()
            self._set_status(f"Error toggling HUD: {exc}", error=True)
            return
        self._update_transform_hud_button()
        hidden = hudManager.hidden_huds()
        extra = f" Temporarily hidden Maya HUDs: {', '.join(hidden)}." if hidden else ""
        self._set_status(f"Toggled HUD for '{self.current_editor.blendshape.name}'.{extra}")


    def _update_transform_hud_button(self) -> None:
        """Enable the Transform HUD button only when the movable (plugin) HUD is on.

        Returns:
            None
        """
        button = getattr(self, "transform_hud_button", None)
        if button is None:
            return
        editor = self.current_editor
        enabled = bool(editor is not None and getattr(editor, "hud_on", False)
                       and getattr(editor, "hud_uses_plugin", False))
        gizmo = getattr(self, "_hud_transform_gizmo", None)
        button.blockSignals(True)
        button.setChecked(is_valid_qt_object(gizmo))
        button.blockSignals(False)
        button.setEnabled(enabled)


    def _on_transform_hud_clicked(self, checked: bool = False) -> None:
        """Start or commit the interactive HUD transform.

        Returns:
            None
        """
        gizmo = getattr(self, "_hud_transform_gizmo", None)
        if is_valid_qt_object(gizmo):
            gizmo.commit(reason="Transform HUD button")
            return
        if self.current_editor is None or not self.current_editor.hud_on:
            self._set_status("Turn the HUD on before transforming it.", warning=True)
            self._update_transform_hud_button()
            return
        gizmo = HudTransformGizmo.start(get_maya_main_window())
        if gizmo is None:
            self._set_status("No viewport or movable HUD available to transform.", warning=True)
            self._update_transform_hud_button()
            return
        # Keep a Python reference: PySide deletes C++ objects behind local-only wrappers.
        self._hud_transform_gizmo = gizmo
        gizmo.finished.connect(self._on_hud_transform_finished)
        self._update_transform_hud_button()
        self._set_status("HUD: drag to move, corners resize the area, wheel changes the font; Enter to commit, Esc to cancel.")


    def _on_hud_transform_finished(self, committed: bool) -> None:
        self._hud_transform_gizmo = None
        self._update_transform_hud_button()
        hidden = hudManager.hidden_huds()
        extra = f" Temporarily hidden Maya HUDs: {', '.join(hidden)}." if hidden else ""
        if committed:
            self._set_status(f"HUD position, area and font size saved.{extra}")
        else:
            self._set_status("HUD transform cancelled.")


    def _close_hud_transform_gizmo(self, reason: str = "editor closed, switched or HUD toggled") -> None:
        """Cancel any open HUD transform session.

        Parameters:
            reason (str): Logged reason for ending the session.

        Returns:
            None
        """
        gizmo = getattr(self, "_hud_transform_gizmo", None)
        self._hud_transform_gizmo = None
        if is_valid_qt_object(gizmo):
            gizmo.cancel(reason=reason)


    def compare_shapes_debug(self) -> None:
        """Run the debug shape comparison and report the result.

        Returns:
            None

        Example:
            >>> win.compare_shapes_debug()
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return
        unmatched_shapes, max_diff, max_diff_shape = self.current_editor.compare_shapes_debug()
        if unmatched_shapes:
            self._set_status(
                f"Found {len(unmatched_shapes)} unmatched shape(s). Max difference: {max_diff:.6f} on shape '{max_diff_shape}'.",
                warning=True,
            )
        else:
            self._set_status("All shapes match successfully.")


    def _create_menu_bar(self) -> None:
        """Create the top menu bar migrated from the legacy editor window.

        Builds the File/Import/Export/Utilities/Converters/Help menus plus the
        dock toggle and close buttons.

        Returns:
            None
        """
        menu_widget = QWidget(self)
        menu_layout = QHBoxLayout(menu_widget)
        menu_layout.setContentsMargins(0, 0, 2, 0)
        menu_layout.setSpacing(2)
        menu_bar = QMenuBar(menu_widget)
        menu_bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.menu_bar = menu_bar
        menu_layout.addWidget(menu_bar, 1)
        button_size = 20
        self.collapse_toggle_button = QPushButton(menu_widget)
        self.collapse_toggle_button.setFixedSize(button_size, button_size)
        self.collapse_toggle_button.setIconSize(QSize(14, 14))
        self.collapse_toggle_button.setStyleSheet(
            "QPushButton { border: 1px solid palette(mid); border-radius: 5px; padding: 0px; }"
        )
        self.collapse_toggle_button.setToolTip("Collapse Blue Steel")
        menu_layout.addWidget(self.collapse_toggle_button, 0, Qt.AlignVCenter)
        self.dock_toggle_button = QPushButton(menu_widget)
        self.dock_toggle_button.setFixedSize(button_size, button_size)
        self.dock_toggle_button.setIconSize(QSize(14, 14))
        self.dock_toggle_button.setStyleSheet(
            "QPushButton { border: 1px solid palette(mid); border-radius: 5px; padding: 0px; }"
        )
        menu_layout.addWidget(self.dock_toggle_button, 0, Qt.AlignVCenter)
        self.dock_close_button = QPushButton("X", menu_widget)
        self.dock_close_button.setFixedSize(button_size, button_size)
        self.dock_close_button.setToolTip("Close Blue Steel")
        self.dock_close_button.setStyleSheet(
            "QPushButton { border: 1px solid palette(mid); border-radius: 5px; padding: 0px; font-weight: bold; }"
        )
        menu_layout.addWidget(self.dock_close_button, 0, Qt.AlignVCenter)
        self._refresh_dock_button_state()
        self.setMenuWidget(menu_widget)

        file_menu = menu_bar.addMenu("File")
        new_action = QAction("New", self)
        new_action.setShortcut("Ctrl+N")
        new_action.triggered.connect(self._create_new_editor)
        file_menu.addAction(new_action)
        file_menu.addSeparator()

        exit_action = QAction("Exit", self)
        exit_action.setShortcut("Ctrl+Q")
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        import_menu = file_menu.addMenu("Import")
        import_objs_action = QAction("Import Objs", self)
        import_objs_action.triggered.connect(self._import_objs)
        import_menu.addAction(import_objs_action)
        import_blendshape_node_menu = import_menu.addMenu("Import From BlendShape Node")
        import_blendshape_node_action = QAction("Relative Shapes", self)
        import_blendshape_node_action.triggered.connect(lambda _checked=False: self._import_shapes_from_blendshape_node(absolute_delta=False))
        import_blendshape_node_menu.addAction(import_blendshape_node_action)
        import_absolute_blendshape_node_action = QAction("Absolute Shapes", self)
        import_absolute_blendshape_node_action.triggered.connect(lambda _checked=False: self._import_shapes_from_blendshape_node(absolute_delta=True))
        import_blendshape_node_menu.addAction(import_absolute_blendshape_node_action)


        import_alembic_menu = import_menu.addMenu("Import From Alembic")
        import_alembic_action = QAction("Relative Shapes", self)
        import_alembic_action.triggered.connect(lambda _checked=False: self._import_shapes_from_alembic(absolute_delta=False))
        import_alembic_menu.addAction(import_alembic_action)
        import_absolute_alembic_action = QAction("Absolute Shapes", self)
        import_absolute_alembic_action.triggered.connect(lambda _checked=False: self._import_shapes_from_alembic(absolute_delta=True))
        import_alembic_menu.addAction(import_absolute_alembic_action)

        import_split_data_action = QAction("Import Split Data", self)
        import_split_data_action.triggered.connect(self._import_split_data)
        import_menu.addAction(import_split_data_action)

        export_menu = file_menu.addMenu("Export")
        export_objs_action = QAction("Export Objs", self)
        export_objs_action.triggered.connect(self._export_objs)
        export_menu.addAction(export_objs_action)
        export_blendshape_node_menu = export_menu.addMenu("Export Shapes To BlendShape Node")
        export_blendshape_node_action = QAction("Relative Shapes", self)
        export_blendshape_node_action.triggered.connect(lambda _checked=False: self._export_shapes_as_blendshape_node(absolute_delta=False))
        export_blendshape_node_menu.addAction(export_blendshape_node_action)
        export_absolute_blendshape_node_action = QAction("Absolute Shapes", self)
        export_absolute_blendshape_node_action.triggered.connect(lambda _checked=False: self._export_shapes_as_blendshape_node(absolute_delta=True))
        export_blendshape_node_menu.addAction(export_absolute_blendshape_node_action)

        export_alembic_menu = export_menu.addMenu("Export Shapes To Alembic")
        export_shapes_to_alembic_action = QAction("Relative Shapes", self)
        export_shapes_to_alembic_action.triggered.connect(lambda _checked=False: self._export_shapes_to_alembic(absolute_delta=False))
        export_alembic_menu.addAction(export_shapes_to_alembic_action)
        export_absolute_shapes_to_alembic_action = QAction("Absolute Shapes", self)
        export_absolute_shapes_to_alembic_action.triggered.connect(lambda _checked=False: self._export_shapes_to_alembic(absolute_delta=True))
        export_alembic_menu.addAction(export_absolute_shapes_to_alembic_action)

        export_split_data_action = QAction("Export Split Data", self)
        export_split_data_action.triggered.connect(self._export_split_data)
        export_menu.addAction(export_split_data_action)


        self.blendshape_node_io_actions = [
            import_blendshape_node_action,
            import_absolute_blendshape_node_action,
            export_blendshape_node_action,
            export_absolute_blendshape_node_action,
        ]



        utilities_menu = menu_bar.addMenu("Utilities")
        self.rename_editor_action = QAction("Rename Editor", self)
        self.rename_editor_action.setToolTip("Rename the current Blue Steel Editor system.")
        self.rename_editor_action.triggered.connect(self._rename_current_editor)
        self.rename_editor_action.setEnabled(self.current_editor is not None)
        utilities_menu.addAction(self.rename_editor_action)

        recover_editor_action = QAction("Recover Deleted Editors", self)
        recover_editor_action.setToolTip("Not available yet in the Model/View editor.")
        recover_editor_action.setEnabled(False)
        utilities_menu.addAction(recover_editor_action)

        collapsed = True
        if cmds.nodeEditor("nodeEditorPanel1NodeEditorEd", exists=True):
            collapsed = bool(cmds.nodeEditor("nodeEditorPanel1NodeEditorEd", q=True, useAssets=True))
        self.explode_container_action = QAction("", self)
        self._toggle_exploded_container_action_state(collapsed)
        self.explode_container_action.triggered.connect(self._toggle_node_editor_container_view)
        self.explode_container_action.setEnabled(self.current_editor is not None)
        utilities_menu.addAction(self.explode_container_action)

        self.fix_invisible_blendshapes_action = QAction("Fix Invisible Blendshapes in the Shape Editor", self)
        self.fix_invisible_blendshapes_action.setToolTip(
            "Fix mid-layer blendshape directory indices that can hide targets in Maya Shape Editor."
        )
        self.fix_invisible_blendshapes_action.triggered.connect(self._on_fix_invisible_blendshapes_requested)
        self.fix_invisible_blendshapes_action.setEnabled(self.current_editor is not None)
        utilities_menu.addAction(self.fix_invisible_blendshapes_action)

        self.update_base_mesh_action = QAction("Update Base Mesh", self)
        self.update_base_mesh_action.setToolTip(
            "Update the base mesh with the selection. The new base mesh should have the same vertex count and vertex order of the original one."
        )
        self.update_base_mesh_action.triggered.connect(self._on_update_base_mesh_requested)
        self.update_base_mesh_action.setEnabled(self.current_editor is not None)
        utilities_menu.addAction(self.update_base_mesh_action)

        self.create_editor_from_proxy_mesh_action = QAction("Create Editor From Proxy Mesh", self)
        self.create_editor_from_proxy_mesh_action.setToolTip(
            "Bake a new editor on the selected proxy mesh. The proxy mesh should be deformed by the current editor."
        )
        self.create_editor_from_proxy_mesh_action.triggered.connect(self._on_create_editor_from_proxy_mesh_requested)
        self.create_editor_from_proxy_mesh_action.setEnabled(self.current_editor is not None)
        utilities_menu.addAction(self.create_editor_from_proxy_mesh_action)

        conversion_cleanup_menu = menu_bar.addMenu("Converters/Clean-Up")
        simplex_menu = conversion_cleanup_menu.addMenu("Simplex Facial System")
        self.convert_simplex_action = QAction("Convert Simplex", self)
        self.convert_simplex_action.setToolTip("Convert a Simplex facial system into Blue Steel.")
        self.convert_simplex_action.triggered.connect(self._on_simplex_converter_requested)
        self.convert_simplex_action.setEnabled(self.current_editor is not None)
        simplex_menu.addAction(self.convert_simplex_action)
        self.connect_simplex_controllers_action = QAction("Connect Simplex Controller", self)
        self.connect_simplex_controllers_action.setToolTip("Connect the selected Simplex controller to the Blue Steel controller.")
        self.connect_simplex_controllers_action.triggered.connect(self._on_connect_simplex_controller_requested)
        self.connect_simplex_controllers_action.setEnabled(self.current_editor is not None)
        simplex_menu.addAction(self.connect_simplex_controllers_action)
        conversion_cleanup_menu.addSeparator()
        self.prepare_for_publishing_action = QAction("Prepare For Publishing", self)
        self.prepare_for_publishing_action.setToolTip("Prepare the current editor for publishing and remove editor access.")
        self.prepare_for_publishing_action.triggered.connect(self._on_prepare_for_publishing_requested)
        self.prepare_for_publishing_action.setEnabled(self.current_editor is not None)
        conversion_cleanup_menu .addAction(self.prepare_for_publishing_action)

        help_menu = menu_bar.addMenu("Help")
        about_action = QAction("About", self)
        about_action.triggered.connect(self.show_about)
        help_menu.addAction(about_action)

        # Size the menu-bar row from the menu bar's natural height so the File
        # menu and the dock/close buttons scale with the display DPI instead of
        # being clipped by a hardcoded height.
        button_size = max(20, menu_bar.sizeHint().height())
        icon_size = max(14, int(button_size * 0.6))
        self.dock_toggle_button.setFixedSize(button_size, button_size)
        self.dock_toggle_button.setIconSize(QSize(icon_size, icon_size))
        self.collapse_toggle_button.setFixedSize(button_size, button_size)
        self.collapse_toggle_button.setIconSize(QSize(icon_size, icon_size))
        self.dock_close_button.setFixedSize(button_size, button_size)


    def _create_new_editor(self) -> None:
        """Prompt for a name and create a new Blue Steel editor from the selection.

        Returns:
            None
        """
        selection = cmds.ls(selection=True) or []
        if not selection:
            self._set_status("No mesh selected to create a new system.", error=True)
            return

        name, ok = QInputDialog.getText(self, "New Editor", "Enter a name space for the new editor:")
        name = (name or "").strip()
        if not ok or not name:
            self._set_status("Editor creation cancelled.")
            return

        try:
            new_editor = BlueSteelEditor.create_new(editor_name=name, mesh_name=selection[0]).name
        except Exception as exc:
            self._set_status(f"Error creating editor: {exc}", error=True)
            return

        if hasattr(self.scene_editor_tracker, "register_scene_editor_nodes"):
            self.scene_editor_tracker.register_scene_editor_nodes()
        self.set_current_editor(new_editor)
        self._set_status(f"Created new system with root: {selection[0]}")


    def _import_objs(self) -> None:
        """Import OBJ shapes from a directory into the active editor.

        The directory is chosen with Maya's native file dialog.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        directory = _maya_directory_dialog("Select Import Directory")
        if not directory:
            self._set_status("Import cancelled.")
            return

        self._clear_trackers_for_scene_operation()
        try:
            self.current_editor.import_objs(directory)
        except Exception as exc:
            self._set_status(f"Error importing shapes: {exc}", error=True)
            return
        finally:
            self._restart_trackers_after_scene_operation()

        self._reload_shapes_from_editor()
        self._reload_editor_menu()
        self._set_status(f"Imported all OBJs from '{directory}' as shapes.")


    def _import_shapes_from_blendshape_node(self, absolute_delta: bool = False) -> None:
        """Import shapes from a saved blendshape node file.

        The file is chosen with Maya's native file dialog.

        Parameters:
            absolute_delta (bool): Whether to import absolute rather than
                relative deltas.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        delta_label = "Absolute" if absolute_delta else "Relative"
        import_path = _maya_open_file_dialog(
            f"Import {delta_label} Shapes From BlendShape Node",
            "Maya Files (*.ma *.mb);;Maya ASCII (*.ma);;Maya Binary (*.mb)",
        )
        if not import_path:
            self._set_status("Import cancelled.")
            return

        delta_label = "absolute" if absolute_delta else "relative"
        self._clear_trackers_for_scene_operation()
        try:
            imported_count = self.current_editor.import_shapes_from_blendshape_node(
                import_path, absolute_delta=absolute_delta)
        except ShapeImportCancelled as exc:
            self._set_status(str(exc), warning=True)
        except Exception as exc:
            self._set_status(
                f"Error importing {delta_label} shapes from blendshape node: {exc}",
                error=True)
        else:
            self._set_status(
                f"Imported {imported_count} shape(s) from '{import_path}' as {delta_label} deltas.")
        finally:
            self._restart_trackers_after_scene_operation()
            self._reload_shapes_from_editor()
            self._reload_editor_menu()


    def _import_shapes_from_alembic(self, absolute_delta: bool = False) -> None:
        """Import shapes from a saved Alembic file.

        The file is chosen with Maya's native file dialog.

        Parameters:
            absolute_delta (bool): Whether to import absolute rather than
                relative deltas.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        delta_label = "Absolute" if absolute_delta else "Relative"
        import_path = _maya_open_file_dialog(
            f"Import {delta_label} Shapes From Alembic",
            "Alembic Files (*.abc)",
        )
        if not import_path:
            self._set_status("Import cancelled.")
            return

        delta_label = "absolute" if absolute_delta else "relative"
        self._clear_trackers_for_scene_operation()
        try:
            imported_count = self.current_editor.import_shapes_from_alembic(
                import_path, absolute_delta=absolute_delta)
        except ShapeImportCancelled as exc:
            self._set_status(str(exc), warning=True)
        except Exception as exc:
            self._set_status(
                f"Error importing {delta_label} shapes from Alembic file: {exc}",
                error=True)
        else:
            self._set_status(
                f"Imported {imported_count} shape(s) from '{import_path}' as {delta_label} deltas.")
        finally:
            self._restart_trackers_after_scene_operation()
            self._reload_shapes_from_editor()
            self._reload_editor_menu()


    def _import_split_data(self) -> None:
        """Import split groups and/or split maps from a directory.

        The folder, the weight transfer method, and the split data to import
        are collected in :class:`ImportSplitDataDialog` instead of a bare
        directory dialog. The transfer method defaults to ``None`` (vertex ID)
        and the neutral.obj-based methods are only selectable when the folder
        contains ``neutral.obj``.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        import_dialog = ImportSplitDataDialog(
            self,
            initial_path=self._last_split_data_import_path,
            directory_picker=_maya_directory_dialog,
        )
        if exec_dialog(import_dialog) != QDialog.Accepted:
            self._set_status("Import cancelled.")
            return

        directory = import_dialog.import_path()
        transfer_method = import_dialog.transfer_method()
        import_settings = import_dialog.import_settings()
        import_weights = import_dialog.import_weights()
        if not import_settings and not import_weights:
            self._set_status("Select at least one split data type to import.", warning=True)
            return
        self._last_split_data_import_path = directory

        # The dialog disables these methods without neutral.obj, but a typed
        # or externally built call could still ask for one: fall back instead
        # of letting the transfer raise once the import is already running.
        if (import_weights and transfer_method is not None
                and not os.path.isfile(os.path.join(directory, NEUTRAL_OBJ_FILENAME))):
            transfer_method = None
            cmds.warning(
                f"{NEUTRAL_OBJ_FILENAME} not found in '{directory}'. "
                "Transferring split maps by vertex ID instead.")

        if import_settings and import_weights:
            import_label = "split groups and split maps"
        elif import_settings:
            import_label = "split groups"
        else:
            import_label = "split maps"
        if import_weights:
            import_label = (
                f"{import_label} (transfer method: "
                f"{transfer_method_label(transfer_method)})")

        self._clear_trackers_for_scene_operation()
        try:
            self.current_editor.import_split_data(
                import_path = directory,
                transfer_method = transfer_method,
                import_weights=import_weights,
                import_settings=import_settings,
            )
        except Exception as exc:
            self._set_status(f"Error importing split data: {exc}", error=True)
            return
        finally:
            self._restart_trackers_after_scene_operation()

        self._reload_shapes_from_editor()
        self._reload_editor_menu()
        self._split_map_normalization_cache.clear()
        self._set_status(f"Imported {import_label} from '{directory}'.")

            

    def _on_create_split_shapes_editor_requested(self) -> None:
        """Split the active editor's shapes into a new split-shapes editor.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return
        combine_editor_name = self.current_editor.name
        self._clear_trackers_for_scene_operation()
        try:
            split_editor_name = self.current_editor.create_split_shapes_editor()
        except ShapeImportCancelled as exc:
            self._set_status(str(exc), warning=True)
            return
        except Exception as exc:
            self._set_status(f"Error splitting shapes: {exc}", error=True)
            return
        finally:
            self._restart_trackers_after_scene_operation()

        self._reload_shapes_from_editor()
        self._set_status(f"Created new split editor '{split_editor_name}' from '{self.current_editor.name}'.")
        self.set_current_editor(split_editor_name)
        delete_reply = QMessageBox.question(
            self,
            "Delete Combined Editor?",
            "Do you want to delete the original editor after splitting shapes?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if delete_reply == QMessageBox.Yes:
            cmds.delete(combine_editor_name)
            # we need to refresh the editor drop down menu.
            self._reload_editor_menu()


    def _export_split_data(self) -> None:
        """Export split data from the active editor to a directory.

        The directory is chosen with Maya's native file dialog.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        directory = _maya_directory_dialog("Select Export Split Data Directory")
        if not directory:
            self._set_status("Export cancelled.")
            return

        self._clear_trackers_for_scene_operation()
        try:
            self.current_editor.export_split_data(directory)
        except Exception as exc:
            self._set_status(f"Error exporting split data: {exc}", error=True)
            return
        finally:
            self._restart_trackers_after_scene_operation()

        self._set_status(f"Exported split data to '{directory}'.")


    def _export_objs(self) -> None:
        """Export every shape in the active editor as OBJ files.

        The directory is chosen with Maya's native file dialog.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        directory = _maya_directory_dialog("Select Export Directory")
        if not directory:
            self._set_status("Export cancelled.")
            return

        self._clear_trackers_for_scene_operation()
        try:
            self.current_editor.export_all_objs(directory)
        except Exception as exc:
            self._set_status(f"Error exporting shapes: {exc}", error=True)
            return
        finally:
            self._restart_trackers_after_scene_operation()

        self._reload_shapes_from_editor()
        self._set_status(f"Exported all shapes as OBJs to '{directory}'.")


    def _export_shapes_as_blendshape_node(self, absolute_delta: bool = False) -> None:
        """Export the active editor's shapes as a blendshape node file.

        The destination is chosen with Maya's native file dialog.

        Parameters:
            absolute_delta (bool): Whether to export absolute rather than
                relative deltas.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        delta_label = "Absolute" if absolute_delta else "Relative"
        export_path = _maya_save_file_dialog(
            f"Export {delta_label} Shapes To BlendShape Node",
            "Maya Binary (*.mb);;Maya ASCII (*.ma);;Maya Files (*.ma *.mb)",
        )
        if not export_path:
            self._set_status("Export cancelled.")
            return
        if os.path.splitext(export_path)[1].lower() not in (".ma", ".mb"):
            export_path += ".mb"

        self._clear_trackers_for_scene_operation()
        try:
            self.current_editor.export_shapes_as_blendshape_node(export_path, absolute_delta=absolute_delta)
        except Exception as exc:
            self._set_status(f"Error exporting shapes as blendshape node: {exc}", error=True)
            return
        finally:
            self._restart_trackers_after_scene_operation()

        delta_label = "absolute" if absolute_delta else "relative"
        self._set_status(f"Exported {delta_label} shapes as a blendshape node to '{export_path}'.")

    def _export_shapes_to_alembic(self, absolute_delta: bool = False) -> None:
        """Export the active editor's shapes to an Alembic file.

        The destination is chosen with Maya's native file dialog.

        Parameters:
            absolute_delta (bool): Whether to export absolute rather than
                relative deltas.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        delta_label = "Absolute" if absolute_delta else "Relative"
        export_path = _maya_save_file_dialog(
            f"Export {delta_label} Shapes To Alembic",
            "Alembic Files (*.abc)",
        )
        if not export_path:
            self._set_status("Export cancelled.")
            return
        if os.path.splitext(export_path)[1].lower() != ".abc":
            export_path += ".abc"

        self._clear_trackers_for_scene_operation()
        try:
            self.current_editor.export_shapes_as_alembic(export_path, absolute_delta=absolute_delta)
        except Exception as exc:
            self._set_status(f"Error exporting shapes to Alembic: {exc}", error=True)
            return
        finally:
            self._restart_trackers_after_scene_operation()

        delta_label = "absolute" if absolute_delta else "relative"
        self._set_status(f"Exported {delta_label} shapes to an Alembic file at '{export_path}'.")

    def _rename_current_editor(self) -> None:
        """Prompt for a new name and rename the active editor.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        current_name = self.current_editor.name
        new_name, ok = QInputDialog.getText(
            self,
            "Rename Editor",
            "Enter a name space for the editor:",
            text=current_name,
        )
        new_name = (new_name or "").strip()
        if not ok or not new_name:
            self._set_status("Editor renaming cancelled.")
            return

        try:
            renamed = BlueSteelEditor.rename_editor(current_name, new_name)
        except Exception as exc:
            self._set_status(f"Error renaming editor: {exc}", error=True)
            return

        self.set_current_editor(renamed)
        self._set_status(f"Renamed editor '{current_name}' to '{renamed}'.")


    def _on_fix_invisible_blendshapes_requested(self) -> None:
        """Fix Shape Editor visibility issues from misplaced mid-layer directories.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        try:
            self.current_editor.fix_mid_layer_blendshapes_indices_position()
        except Exception as exc:
            self._set_status(f"Error fixing invisible blendshapes: {exc}", error=True)
            return

        self._set_status("Fixed invisible blendshapes in the Shape Editor.")


    @undoable
    def _on_update_base_mesh_requested(self) -> None:
        """Update the active editor's base mesh from the selected mesh.

        The selected mesh must have the same vertex count and vertex order as
        the current base mesh, otherwise the update is rejected.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        mesh = self._resolve_selected_poly_mesh()
        if mesh is None:
            return

        try:
            self.current_editor.update_base_mesh(mesh)
        except Exception as exc:
            self._set_status(f"Error updating base mesh: {exc}", error=True)
            return

        self._set_status(f"Updated base mesh with '{mesh}'.")


    def _on_create_editor_from_proxy_mesh_requested(self) -> None:
        """Bake a new editor from the selected proxy mesh.

        The proxy mesh is expected to be driven by the active editor, so every
        shape pose of the current editor is baked onto a duplicate of it.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        proxy_mesh = self._resolve_selected_poly_mesh()
        if proxy_mesh is None:
            return

        self._clear_trackers_for_scene_operation()
        new_editor_name = None
        try:
            new_editor_name = self.current_editor.create_editor_from_proxy_mesh(proxy_mesh)
        except ShapeImportCancelled as exc:
            self._set_status(str(exc), warning=True)
        except Exception as exc:
            self._set_status(f"Error creating editor from proxy mesh: {exc}", error=True)
        finally:
            self._restart_trackers_after_scene_operation()

        if new_editor_name:
            self.set_current_editor(new_editor_name)
            self._set_status(f"Created editor '{new_editor_name}' baked from '{proxy_mesh}'.")


    def _on_create_shapes_rom_requested(self) -> None:
        """Key a range of motion for a user-selected subset of shapes.

        Opens the level-grouped shape checklist, then breaks the face control
        animation and keys one neutral pose plus one pose per checked shape,
        using the start frame, frame spacing and pose hold of the dialog.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("No system selected.", warning=True)
            return

        shapes = self.current_editor.get_all_shapes().sort_for_display()
        if not shapes:
            self._set_status("No shapes available to create a ROM.", warning=True)
            return

        dialog = ShapesRomDialog(shapes, parent=self)
        if not exec_dialog(dialog):
            self._set_status("ROM creation cancelled.")
            return

        selected_shapes = dialog.selected_shape_names()
        if not selected_shapes:
            self._set_status("Check at least one shape to create the ROM.", warning=True)
            return
        shapes_list = [shape for shape in self.current_editor.get_all_shapes() if shape in selected_shapes]
        start_frame = dialog.start_frame()
        frame_length = dialog.frame_length()
        pose_length = dialog.pose_length()

        frames_created = []
        try:
            self._stop_active_blendshape_trackers()
            frames_created = self.current_editor.create_shapes_rom(
                shapes_list,
                start_frame=start_frame,
                frame_length=frame_length,
                pose_length=pose_length,
            )
        except Exception as exc:
            self._set_status(f"Error creating the shapes ROM: {exc}", error=True)
            return
        finally:
            self._start_active_blendshape_trackers()

        self._reload_shapes_from_editor()
        frames_created = list(frames_created or [])
        if not frames_created:
            self._set_status("The shapes ROM keyed no frames.", warning=True)
            return
        self._set_status(
            f"Created a ROM for {len(selected_shapes)} shape(s) from frame "
            f"{frames_created[0]} to {frames_created[-1]} "
            f"(spacing {frame_length}, hold {pose_length})."
        )


    def _resolve_selected_poly_mesh(self) -> Optional[str]:
        """Resolve the first polygon mesh transform in the current selection.

        Components are resolved to their parent transform, and transforms are
        only accepted when they own a polygon mesh shape node.

        Returns:
            Optional[str]: The proxy mesh transform, or ``None`` when the
                selection contains no polygon mesh.
        """
        selected = cmds.ls(selection=True, flatten=True) or []
        if not selected:
            self._set_status("No items selected in the scene.", warning=True)
            return None

        selected_components = cmds.filterExpand(selected, selectionMask=(31, 32, 34)) or None
        if selected_components:
            transform = selected_components[0].split(".")[0]
            if cmds.nodeType(transform) == "mesh":
                parents = cmds.listRelatives(transform, parent=True, fullPath=True) or []
                transform = parents[0] if parents else None
            if transform:
                return transform

        for transform in selected:
            if cmds.nodeType(transform) == "mesh":
                parents = cmds.listRelatives(transform, parent=True, fullPath=True) or []
                transform = parents[0] if parents else None
                if transform:
                    return transform
                continue
            shapes = cmds.listRelatives(transform, shapes=True, fullPath=True) or []
            for shape in shapes:
                if cmds.nodeType(shape) == "mesh":
                    return transform

        self._set_status("No polygon meshes found in selection.", warning=True)
        return None


    def _toggle_exploded_container_action_state(self, collapsed: bool) -> None:
        """Update the container explosion action text and tooltip.

        Parameters:
            collapsed (bool): Whether containers are currently collapsed.

        Returns:
            None
        """
        if self.explode_container_action is None:
            return
        if collapsed:
            self.explode_container_action.setText("Break Containers in Node Editor")
            self.explode_container_action.setToolTip("Expose nodes inside container assets in Node Editor.")
        else:
            self.explode_container_action.setText("Collapse Containers in Node Editor")
            self.explode_container_action.setToolTip("Hide internal container nodes in Node Editor.")


    def _toggle_node_editor_container_view(self) -> None:
        """Toggle container asset explosion in the Node Editor panel.

        Returns:
            None
        """
        if not cmds.nodeEditor("nodeEditorPanel1NodeEditorEd", exists=True):
            self._set_status("Node Editor panel not found.", warning=True)
            return

        collapsed = bool(cmds.nodeEditor("nodeEditorPanel1NodeEditorEd", q=True, useAssets=True))
        cmds.nodeEditor("nodeEditorPanel1NodeEditorEd", e=True, useAssets=not collapsed)
        self._toggle_exploded_container_action_state(not collapsed)


    def _on_connect_simplex_controller_requested(self) -> None:
        """Connect the selected Simplex controller to the editor's controller.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("Please select a Blue Steel Editor before connecting Simplex controllers.",
                             warning=True)
            return

        selection = cmds.ls(selection=True, flatten=True) or []
        if not selection:
            self._set_status("No controller selected. Please select a Simplex controller to connect.", 
                    warning=True)
            return
        controller = selection[0]
        if cmds.nodeType(controller) != "transform":
            self._set_status("Selected object is not a transform node. Please select a Simplex controller transform.", 
                    warning=True)
            return
        if simplex_commands.get_simplex_node_from_controller(controller) is None:
            self._set_status("Selected controller is not part of a Simplex facial system. Please select a valid Simplex controller.", 
                    warning=True)
            return
        simplex_commands.connect_blue_steel_ctrl_to_simplex_ctrl(
            blue_steel_ctrl=self.current_editor.face_ctrl,
            simplex_ctrl=controller,)


    def _on_simplex_converter_requested(self) -> None:
        """Convert a Simplex facial system into the active editor.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("Please select a Blue Steel Editor before converting Simplex systems.",
                              warning=True)
            return

        self._clear_trackers_for_scene_operation()
        try:
            selection = show_simplex_converter_dialog() or {}
            if not selection:
                self._set_status("Simplex conversion cancelled.")
                return

            simplex_commands.add_simplex_shapes_to_editor(
                editor=self.current_editor,
                simplex_node=selection.get("simplex_node"),
                mesh=selection.get("mesh"),
                merge_sides=selection.get("merge_sides"),
                level_range=selection.get("level_range"),
            )
        except Exception as exc:
            self._set_status(f"Error during Simplex conversion: {exc}", error=True)
            return
        finally:
            self._restart_trackers_after_scene_operation()

        self._reload_shapes_from_editor()
        self._reload_editor_menu()
        self._set_status("Simplex conversion completed.")


    def _on_prepare_for_publishing_requested(self) -> None:
        """Prepare the active editor for publishing after confirmation.

        Returns:
            None
        """
        if self.current_editor is None:
            self._set_status("Please select a Blue Steel Editor before preparing for publishing.", warning=True)
            return

        reply = QMessageBox.question(
            self,
            "Prepare For Publishing",
            "This action will prepare the system for publishing and you will no longer have access to the editor controls for this system.\n\nDo you want to continue?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            self._set_status("Prepare for publishing cancelled.")
            return
        try:
            self.current_editor.prepare_for_publishing()
        except Exception as exc:
            self._set_status(f"Error preparing for publishing: {exc}", error=True)
            return


    def show_about(self) -> None:
        """Show the About dialog for Blue Steel.

        Returns:
            None

        Example:
            >>> win.show_about()
        """
        QMessageBox.about(
            self, "About",
            "Blues Steel\n\n"
            "A really, really, ridiculously good-looking\n blendshape manager for Maya\n by Maurizio Memoli\n\n"
            f"Version: {self.version}\n"
        )

