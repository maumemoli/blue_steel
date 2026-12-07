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

from typing import Optional

from maya import cmds

from ... import env
from ...api.editor import BlueSteelEditor
from ...api.trackers import BlueSteelEditorsTracker, BlendShapeNodeTracker, ControllerTracker
from .mainWindowMixin import MainWindowMixin
from .qt import (
    QTimer,
    Qt,
)
from .timeNav import step_key_time


class EditorSessionMixin(MainWindowMixin):
    def _clear_trackers_for_scene_operation(self) -> None:
        """Stop all live trackers before a scene-wide operation.

        Disposes the scene editor tracker and the blendshape tracker so their
        Maya attribute callbacks do not fire while the operation mutates the
        scene.

        Returns:
            None
        """
        self._clear_scene_editor_tracker()
        self._clear_blendshape_tracker()


    def _restart_trackers_after_scene_operation(self) -> None:
        """Restore the trackers stopped before a scene-wide operation.

        Rebuilds the scene editor tracker and, when an editor is selected, its
        blendshape tracker.

        Returns:
            None
        """
        self._setup_scene_editor_tracker()
        if self.current_editor is not None:
            self._setup_blendshape_tracker()


    def _setup_scene_editor_tracker(self) -> None:
        """Create and start the scene editor tracker.

        Connects scene reset/open and editor add/remove/rename/frame-changed
        signals to the matching handlers, replacing any previously installed
        tracker.

        Returns:
            None
        """
        self._clear_scene_editor_tracker()
        self.scene_editor_tracker = BlueSteelEditorsTracker()
        self.scene_editor_tracker.sceneReset.connect(self._on_scene_reset)
        self.scene_editor_tracker.sceneOpened.connect(self._on_scene_opened)
        self.scene_editor_tracker.editorAdded.connect(self._on_editor_added)
        self.scene_editor_tracker.editorRemoved.connect(self._on_editor_removed)
        self.scene_editor_tracker.editorRenamed.connect(self._on_editor_renamed)
        self.scene_editor_tracker.frameChanged.connect(self._on_scene_frame_changed, Qt.QueuedConnection)


    @staticmethod
    def _dispose_tracker(tracker) -> None:
        """Safely dispose a tracker by killing it and deleting it.

        Parameters:
            tracker: The tracker object to dispose; ``None`` is a no-op.

        Returns:
            None
        """
        if tracker is None:
            return
        try:
            tracker.kill()
        except Exception:
            # The underlying C++ object may already be gone, or a Maya
            # callback may have failed to unregister. Never let a single
            # tracker abort the disposal of the remaining trackers.
            pass
        try:
            tracker.deleteLater()
        except Exception:
            pass


    def _clear_scene_editor_tracker(self) -> None:
        """Dispose and clear the scene editor tracker reference.

        Returns:
            None
        """
        tracker = self.scene_editor_tracker
        self.scene_editor_tracker = None
        self._dispose_tracker(tracker)


    def _setup_blendshape_tracker(self) -> None:
        """Create and start the blendshape and work-blendshape trackers.

        Connects shape value/structure/rename/deletion signals for the active
        editor's blendshape and, when present, its work blendshape, plus the
        split-map edit blendshape tracker.

        Returns:
            None
        """
        self._clear_blendshape_tracker()
        if self.current_editor is None:
            return
        self.blendshape_tracker = BlendShapeNodeTracker(self.current_editor.blendshape.name)
        self.blendshape_tracker.shapeValueChanged.connect(self._on_shape_value_changed, Qt.QueuedConnection)
        self.blendshape_tracker.shapeAdded.connect(self._on_shape_structure_changed)
        self.blendshape_tracker.shapeRemoved.connect(self._on_shape_structure_changed)
        self.blendshape_tracker.shapeRenamed.connect(self._on_shape_renamed)
        self.blendshape_tracker.nodeDeleted.connect(self._on_blendshape_deleted)
        self.blendshape_tracker.start()

        if self.current_editor.work_blendshape is not None:
            self.work_blendshape_tracker = BlendShapeNodeTracker(self.current_editor.work_blendshape.name)
            self.work_blendshape_tracker.shapeValueChanged.connect(self._on_work_shape_value_changed, Qt.QueuedConnection)
            self.work_blendshape_tracker.shapeAdded.connect(self._on_work_shape_structure_changed)
            self.work_blendshape_tracker.shapeRemoved.connect(self._on_work_shape_structure_changed)
            self.work_blendshape_tracker.shapeRenamed.connect(self._on_work_shape_structure_changed)
            self.work_blendshape_tracker.shapeInputConnected.connect(self._on_work_blendshape_driver_connection_changed)
            self.work_blendshape_tracker.sculptTargetChanged.connect(self._on_work_sculpt_target_changed, Qt.QueuedConnection)
            self.work_blendshape_tracker.nodeDeleted.connect(self._on_work_blendshape_deleted)
            self.work_blendshape_tracker.target_connection_changed.connect(self._on_work_blendshape_target_connection_changed)
            self.work_blendshape_tracker.start()
        else:
            print("No work blendshape found for current editor, skipping work tracker setup.")
        self._setup_split_map_edit_blendshape_tracker()


    def _setup_split_map_edit_blendshape_tracker(self) -> None:
        """Create and start the split-map edit blendshape tracker.

        Resolves the split-map edit blendshape node name from the active
        editor and connects its shape signals. Clears the tracker when no
        valid node exists.

        Returns:
            None
        """
        node_name = None
        if self.current_editor is not None:
            node_name = self.current_editor.split_map_edit_blendshape
        if not node_name or not cmds.objExists(node_name):
            self._clear_split_map_edit_blendshape_tracker()
            return
        if (
            self.split_map_edit_blendshape_tracker is not None
            and self.split_map_edit_blendshape_tracker.node_name == node_name
        ):
            self.split_map_edit_blendshape_tracker.start()
            return

        self._clear_split_map_edit_blendshape_tracker()
        tracker = BlendShapeNodeTracker(node_name)
        tracker.shapeValueChanged.connect(self._on_split_map_edit_weight_value_changed, Qt.QueuedConnection)
        tracker.shapeAdded.connect(self._on_split_map_edit_structure_changed)
        tracker.shapeRemoved.connect(self._on_split_map_edit_structure_changed)
        tracker.shapeRenamed.connect(self._on_split_map_edit_structure_changed)
        tracker.nodeDeleted.connect(self._on_split_map_edit_blendshape_deleted)
        tracker.start()
        self.split_map_edit_blendshape_tracker = tracker


    def _clear_split_map_edit_blendshape_tracker(self) -> None:
        """Dispose and clear the split-map edit blendshape tracker reference.

        Returns:
            None
        """
        tracker = self.split_map_edit_blendshape_tracker
        self.split_map_edit_blendshape_tracker = None
        self._dispose_tracker(tracker)


    def _clear_blendshape_tracker(self) -> None:
        """Dispose and clear the blendshape and work-blendshape trackers.

        Returns:
            None
        """
        self._clear_split_map_edit_blendshape_tracker()
        # Clear every reference up front so an unexpected failure while
        # disposing one tracker can never leave the later ones (notably the
        # work-blendshape tracker) alive and still registered with Maya.
        blendshape_tracker = self.blendshape_tracker
        work_blendshape_tracker = self.work_blendshape_tracker
        self.blendshape_tracker = None
        self.work_blendshape_tracker = None
        self._dispose_tracker(blendshape_tracker)
        self._dispose_tracker(work_blendshape_tracker)


    def _setup_split_attr_grp_tracker(self) -> None:
        """Create and start the split attribute-group controller tracker.

        Connects attribute change/add/remove and node-deleted signals for the
        active editor's split attribute group.

        Returns:
            None
        """
        self._clear_split_attr_grp_tracker()
        if self.current_editor is None or not cmds.objExists(self.current_editor.split_attr_grp):
            return
        self.split_attr_grp_tracker = ControllerTracker(self.current_editor.split_attr_grp)
        self.split_attr_grp_tracker.attributeChanged.connect(self._schedule_split_attr_grp_value_refresh)
        self.split_attr_grp_tracker.attributeAdded.connect(self._schedule_split_attr_grp_full_refresh)
        self.split_attr_grp_tracker.attributeRemoved.connect(self._schedule_split_attr_grp_full_refresh)
        self.split_attr_grp_tracker.nodeDeleted.connect(self._on_split_attr_grp_deleted)
        self.split_attr_grp_tracker.start()


    def _clear_split_attr_grp_tracker(self) -> None:
        """Dispose and clear the split attribute-group tracker reference.

        Returns:
            None
        """
        self._split_attr_refresh_pending = False
        self._split_attr_full_refresh_pending = False
        tracker = self.split_attr_grp_tracker
        self.split_attr_grp_tracker = None
        self._dispose_tracker(tracker)


    def _setup_face_ctrl_tracker(self) -> None:
        """Create and start the face-control keyframe tracker.

        The tracker follows the animation of the active editor's face control
        and emits the key state of every animated channel whenever the timeline
        frame, a key or a connection changes, so the primaries can show a
        channel-box-like cue.

        Returns:
            None
        """
        self._clear_face_ctrl_tracker()
        if self.current_editor is None:
            return
        face_ctrl = self.current_editor.face_ctrl
        if not face_ctrl or not cmds.objExists(face_ctrl):
            return
        try:
            tracker = ControllerTracker(face_ctrl, track_keys=True, read_values=False)
        except ValueError:
            return
        tracker.keyStateChanged.connect(self._on_face_ctrl_key_states_changed)
        tracker.nodeDeleted.connect(self._on_face_ctrl_deleted)
        self.face_ctrl_tracker = tracker
        tracker.start()


    def _clear_face_ctrl_tracker(self) -> None:
        """Dispose the face-control keyframe tracker and clear its cue states.

        Returns:
            None
        """
        tracker = self.face_ctrl_tracker
        self.face_ctrl_tracker = None
        self._dispose_tracker(tracker)
        self._face_ctrl_key_states = {}
        self._refresh_key_cue_views()


    def _on_face_ctrl_key_states_changed(self, states: dict) -> None:
        """Store the new key states and repaint the rows that show them.

        Parameters:
            states (dict): Channel long name to ``"keyed"`` or ``"animated"``.

        Returns:
            None
        """
        self._face_ctrl_key_states = dict(states or {})
        self._refresh_key_cue_views()


    def _on_face_ctrl_deleted(self, _node_name: str) -> None:
        """Clear the key cue when the tracked face control disappears.

        Parameters:
            _node_name (str): Name of the deleted node (unused).

        Returns:
            None
        """
        self.face_ctrl_tracker = None
        self._face_ctrl_key_states = {}
        self._refresh_key_cue_views()


    def _key_state_for(self, shape_name: str) -> str:
        """Return the key cue state of a primary channel.

        Installed as the ``key_state_provider`` of the primary-bearing views and
        called by the item delegate while painting.

        Parameters:
            shape_name (str): The row's shape name.

        Returns:
            str: ``"keyed"``, ``"animated"`` or an empty string.
        """
        return self._face_ctrl_key_states.get(str(shape_name), "")


    def _refresh_key_cue_views(self) -> None:
        """Repaint every view that draws the primary key cue.

        Returns:
            None
        """
        for view_name in (
            "primaries_view",
            "primary_drop_view",
            "shapes_view",
            "active_shapes_view",
        ):
            view = getattr(self, view_name, None)
            if view is None:
                continue
            try:
                view.viewport().update()
            except Exception:  # noqa: BLE001 - the C++ widget may be gone
                continue


    def _schedule_split_attr_grp_value_refresh(self, attribute_name: str, _value) -> None:
        """Schedule a split settings refresh after a controller attribute changes.

        Performs a full refresh for non-enum attribute changes and a
        value-only refresh for enum changes.

        Parameters:
            attribute_name (str): The name of the changed attribute.
            _value: The new attribute value (unused).

        Returns:
            None
        """
        if self.current_editor is None:
            return
        try:
            attribute_type = cmds.getAttr(f"{self.current_editor.split_attr_grp}.{attribute_name}", type=True)
        except Exception:
            attribute_type = None
        self._schedule_split_attr_grp_refresh(full=attribute_type != "enum")


    def _schedule_split_attr_grp_full_refresh(self, *_args) -> None:
        """Schedule a full split settings refresh from an attribute change.

        Returns:
            None
        """
        self._schedule_split_attr_grp_refresh(full=True)


    def _schedule_split_attr_grp_refresh(self, *, full: bool) -> None:
        """Debounce and schedule the split settings refresh.

        Defers to a single-shot timer when the split tab is active; otherwise
        marks the refresh pending for the next time the tab becomes active.

        Parameters:
            full (bool): Whether a full reload is required.

        Returns:
            None
        """
        if not self._is_split_tab_active():
            self._split_settings_refresh_pending = True
            return
        self._split_attr_full_refresh_pending |= full
        if self._split_attr_refresh_pending:
            return
        self._split_attr_refresh_pending = True
        QTimer.singleShot(60, self._reload_split_settings_from_tracker)


    def _reload_split_settings_from_tracker(self) -> None:
        """Apply the scheduled split settings refresh from the tracker timer.

        Runs a full reload when requested, otherwise refreshes only the
        primary assignments.

        Returns:
            None
        """
        full_refresh = self._split_attr_full_refresh_pending
        self._split_attr_refresh_pending = False
        self._split_attr_full_refresh_pending = False
        if self.current_editor is not None:
            if full_refresh:
                self._reload_split_settings_from_editor()
            else:
                self._refresh_split_primary_assignments()


    def _on_split_attr_grp_deleted(self, _node_name: str) -> None:
        """Handle deletion of the split attribute-group node.

        Parameters:
            _node_name (str): The deleted node name (unused).

        Returns:
            None
        """
        self._clear_split_attr_grp_tracker()
        self._reload_split_settings_from_editor()


    def _reload_editor_menu(self) -> None:
        """Repopulate the editor selector combo with the current editor names.

        Preserves the currently selected editor when it still exists.

        Returns:
            None
        """
        current_name = self.current_editor.name if self.current_editor else self.EMPTY_SYSTEM_LABEL
        names = []
        if hasattr(self.scene_editor_tracker, "get_editor_names"):
            names = sorted(self.scene_editor_tracker.get_editor_names())

        self.editor_combo.blockSignals(True)
        self.editor_combo.clear()
        self.editor_combo.addItem(self.EMPTY_SYSTEM_LABEL)
        for name in names:
            self.editor_combo.addItem(name)

        idx = self.editor_combo.findText(current_name)
        self.editor_combo.setCurrentIndex(max(0, idx))
        self.editor_combo.blockSignals(False)


    def _select_first_available_editor(self) -> None:
        """Select the first available editor in the combo, or none when empty.

        Returns:
            None
        """
        if self.editor_combo.count() > 1:
            self.editor_combo.setCurrentIndex(1)
        else:
            self.set_current_editor(None)


    def _on_editor_selected(self, name: str) -> None:
        """Handle an editor selection from the combo box.

        Parameters:
            name (str): The selected editor name, or the empty placeholder.

        Returns:
            None
        """
        if not name or name == self.EMPTY_SYSTEM_LABEL:
            self.set_current_editor(None)
            return
        self.set_current_editor(name)


    def _on_scene_reset(self) -> None:
        """Handle a scene reset event by clearing the active editor.

        The reset is deferred to after Maya finishes tearing down the scene.

        Returns:
            None
        """
        def deferred():
            self.set_current_editor(None)
            self._reload_editor_menu()
            self._set_status("Scene reset.")

        cmds.evalDeferred(deferred)


    def _on_scene_opened(self) -> None:
        """Handle a scene opened event by reloading the editor menu.

        The reload is deferred to after Maya finishes loading the scene.

        Returns:
            None
        """
        def deferred():
            self._reload_editor_menu()
            self._select_first_available_editor()
            self._set_status("Scene opened.")

        cmds.evalDeferred(deferred)


    def _on_editor_added(self, _name: str) -> None:
        """Handle a newly added editor by reloading the editor menu.

        Parameters:
            _name (str): The added editor name (unused).

        Returns:
            None
        """
        self._reload_editor_menu()


    def _on_editor_removed(self, name: str) -> None:
        """Handle a removed editor.

        Clears the current editor when it is the one removed, then reloads the
        menu.

        Parameters:
            name (str): The removed editor name.

        Returns:
            None
        """
        if self.current_editor and self.current_editor.name == name:
            self.set_current_editor(None)
        self._reload_editor_menu()


    def _on_editor_renamed(self, new_name: str, old_name: str) -> None:
        """Handle a renamed editor.

        Switches to the new name when the active editor was renamed, otherwise
        reloads the menu.

        Parameters:
            new_name (str): The new editor name.
            old_name (str): The previous editor name.

        Returns:
            None
        """
        if self.current_editor and self.current_editor.name == old_name:
            self.set_current_editor(new_name)
        else:
            self._reload_editor_menu()


    def _on_scene_frame_changed(self, _frame: float) -> None:
        """Keep slider UIs in sync while keyed values change over time.

        Refreshes shape values from the editor and updates the primary tree
        sliders, skipping while a drag is active or the window is hidden.

        Parameters:
            _frame (float): The new frame number (unused).

        Returns:
            None
        """
        if self.current_editor is None or not self.isVisible():
            return
        if self._primaries_drag_active or self._linked_drag_active:
            return

        changed_rows = self._shape_model.refresh_values_from_editor()
        for changed_name, changed_value, is_primary in changed_rows:
            if is_primary:
                self._sync_primary_tree_slider(changed_name, changed_value)
        self._sync_work_shape_tree_values()
        self._resort_value_sorted_lists_if_needed()


    def _reload_shapes_from_editor(self) -> None:
        """Rebuild every shape-backed model and view from the active editor.

        Synchronizes the shape network, rebuilds the shape/work-shape models,
        the primary/shapes/primary-drop trees, split settings, delegate
        columns, info labels, and the work-shape button panel.

        Returns:
            None
        """
        self._clear_related_shapes_cache()
        if self.current_editor is None:
            self._shape_model.rebuild_from_editor(None)
            self._rebuild_work_shapes_tree()
            self._primary_subset_proxy.clear_selected_names()
            self._rebuild_primaries_tree()
            self._rebuild_shapes_tree()
            self._rebuild_primary_drop_tree()
            self._reload_split_settings_from_editor()
            self._update_delegate_name_columns()
            self._update_info_labels()
            self._update_work_shape_button_panel()
            return
        try:
            self.current_editor.sync_network()
            self._shape_model.rebuild_from_editor(self.current_editor)
            self._rebuild_work_shapes_tree()
            self._rebuild_primaries_tree()
            self._rebuild_shapes_tree()
            self._rebuild_primary_drop_tree()
            self._reload_split_settings_from_editor()
            self._update_delegate_name_columns()
            self._update_info_labels()
            self._update_work_shape_button_panel()
        except Exception as exc:
            self._set_status(f"Failed to reload shapes: {exc}", error=True)


    def _update_window_title(self) -> None:
        """Update the window title with the version and active editor name.

        Returns:
            None
        """
        editor_name = self.current_editor.name if self.current_editor is not None else ""
        package_name_items = [x.capitalize() for x in env.ENVIRONMENT.PACKAGE_NAME.split("_")]
        package_name = " ".join(package_name_items)
        title = f"{package_name} v.{self.version}"
        if editor_name:
            title = f"{title} - {editor_name}"
        self.setWindowTitle(title)


    def set_current_editor(self, name: Optional[str]) -> None:
        """Set the active editor by name.

        Loads the editor and rebuilds every dependent model and view. Passing
        an empty or invalid name clears the current editor.

        Parameters:
            name (Optional[str]): The editor node name to load, or ``None``.

        Returns:
            None

        Example:
            >>> win.set_current_editor("characterA_blueSteel_container")
        """
        self._clear_blendshape_tracker()
        self._clear_split_attr_grp_tracker()
        self._clear_face_ctrl_tracker()
        self._split_map_normalization_cache.clear()
        previous_editor = self.current_editor
        switching = previous_editor is None or previous_editor.container.name != name
        if switching:
            self._close_hud_transform_gizmo(reason="system switched")
        if (previous_editor is not None and getattr(previous_editor, "hud_on", False)
                and switching):
            # Switching systems: turn the HUD off so hidden Maya HUDs come back.
            try:
                previous_editor.toggle_hud_display(False)
            except Exception:
                pass

        if not name or not cmds.objExists(name):
            if self.heat_map_switch is not None:
                self.heat_map_switch.blockSignals(True)
                self.heat_map_switch.setChecked(False)
                self.heat_map_switch.blockSignals(False)
            self.current_editor = None
            self._update_window_title()
            self._shape_model.rebuild_from_editor(None)
            self._rebuild_primaries_tree()
            self._rebuild_shapes_tree()
            self._rebuild_primary_drop_tree()
            self._reload_split_settings_from_editor()
            self._update_delegate_name_columns()
            self._update_tools_button_panel()
            self._reload_editor_menu()
            if self._controller_layout_window is not None:
                self._controller_layout_window.set_current_editor(None)
            self._set_status("No system selected.", warning=True)
            return

        try:
            self.current_editor = BlueSteelEditor(name)
            if self.heat_map_switch is not None:
                self.heat_map_switch.setEnabled(bool(env.ENVIRONMENT.DGA_NODES_SUPPORTED))
                if env.ENVIRONMENT.DGA_NODES_SUPPORTED:
                    if self.current_editor.heat_map_display_state:
                        # we need to block signals here to prevent unwanted toggles since set_current_editor can be called during editor initialization when the heat map state is already active
                        self.heat_map_switch.blockSignals(True)
                        self.heat_map_switch.setChecked(True)
                        self.heat_map_switch.blockSignals(False)
                if self._is_heat_map_switch_active():
                    try:
                        self.current_editor.display_heat_maps(True)
                    except Exception:
                        pass
            self._update_window_title()
            self._reload_shapes_from_editor()
            self._setup_blendshape_tracker()
            self._setup_split_attr_grp_tracker()
            self._setup_face_ctrl_tracker()
            self._update_tools_button_panel()
            self._reload_editor_menu()
            if self._controller_layout_window is not None:
                self._controller_layout_window.set_current_editor(self.current_editor)
            self._set_status(f"Loaded system: {name}")
        except Exception as exc:
            self.current_editor = None
            self._update_window_title()
            self._shape_model.rebuild_from_editor(None)
            self._rebuild_primaries_tree()
            self._rebuild_shapes_tree()
            self._rebuild_primary_drop_tree()
            self._reload_split_settings_from_editor()
            self._update_delegate_name_columns()
            self._update_tools_button_panel()
            self._reload_editor_menu()
            if self._controller_layout_window is not None:
                self._controller_layout_window.set_current_editor(None)
            self._set_status(f"Failed loading system '{name}': {exc}", error=True)


    def refresh_ui(self) -> None:
        """Refresh the model and editor list while preserving the selection.

        Clears shape filters, reloads the editor menu, and re-selects the
        active editor when it still exists.

        Returns:
            None

        Example:
            >>> win.refresh_ui()
        """
        self._clear_shapes_filters(rebuild_ui=False)
        selected_name = self.current_editor.name if self.current_editor else None
        self._reload_editor_menu()
        if selected_name and cmds.objExists(selected_name):
            self.set_current_editor(selected_name)
        else:
            self.set_current_editor(None)
        self._set_status("Refreshed UI.")


    def _dispose_trackers(self) -> None:
        """Dispose every live tracker owned by this window.

        This is idempotent and only touches Python tracker attributes, so it
        is safe to call from ``closeEvent``, ``dockCloseEventTriggered`` and
        the ``destroyed`` signal handler even while the Qt object tree is
        being torn down.

        Returns:
            None
        """
        self._clear_blendshape_tracker()
        self._clear_split_attr_grp_tracker()
        self._clear_face_ctrl_tracker()
        self._clear_scene_editor_tracker()


    def _shutdown_window(self) -> None:
        """Perform the shared cleanup that must run whenever the UI closes.

        Turns off the HUD, disposes the controller layout window, and disposes
        every tracker. This is the body shared by :meth:`closeEvent` and
        :meth:`dockCloseEventTriggered`.

        It is idempotent so it is safe to run from multiple close paths
        (dock close, ``closeEvent`` and the ``destroyed`` signal).

        Returns:
            None
        """
        if self.current_editor is not None:
            self._close_hud_transform_gizmo(reason="Blue Steel window closed")
            self.current_editor.toggle_hud_display(False)
        if self._controller_layout_window is not None:
            self._controller_layout_window.close()
            self._controller_layout_window.deleteLater()
            self._controller_layout_window = None
        self._close_mirror_weights_dialog()
        self._dispose_trackers()
        self.dispose_shortcut_filter()


    def _key_current_editor_face_ctrl(self) -> None:
        """Key every keyable channel of the current editor's face control.

        Runs from the ``S`` shortcut while the Blue Steel window holds the
        focus. The whole set of channels is keyed at the current time through
        :meth:`BlueSteelEditor.key_face_ctrl`, so a single undo removes all of
        the keys added by one press. Missing editors, controls and keyable
        attributes are reported in the status bar instead of raising.

        Returns:
            None
        """
        editor = self.current_editor
        if editor is None:
            self._set_status("No system selected.", warning=True)
            return
        face_ctrl = editor.face_ctrl
        if not face_ctrl or not cmds.objExists(face_ctrl):
            self._set_status(f"'{editor.name}' has no face control to key.", warning=True)
            return
        try:
            keyed_attributes = editor.key_face_ctrl()
        except Exception as error:  # noqa: BLE001 - reported in the status bar
            self._set_status(f"Failed to key {face_ctrl}: {error}", error=True)
            return
        if not keyed_attributes:
            self._set_status(f"'{face_ctrl}' has no keyable attributes.", warning=True)
            return
        current_frame = int(cmds.currentTime(query=True))
        self._set_status(
            f"Keyed {len(keyed_attributes)} channels on {face_ctrl} at frame {current_frame}."
        )
        self._refresh_face_ctrl_key_states()


    def _on_primary_add_key(self, primary_names) -> None:
        """Key the selected primary channels at the current frame.

        Parameters:
            primary_names (Sequence[str]): The primary shape names to key.

        Returns:
            None
        """
        self._run_primary_channel_action("add_key", primary_names)


    def _on_primary_remove_key(self, primary_names) -> None:
        """Remove the current-frame key of the selected primary channels.

        Parameters:
            primary_names (Sequence[str]): The primary shape names to unkey.

        Returns:
            None
        """
        self._run_primary_channel_action("remove_key", primary_names)


    def _on_primary_remove_all_keys(self, primary_names) -> None:
        """Remove every key of the selected primary channels.

        Parameters:
            primary_names (Sequence[str]): The primary shape names to unkey.

        Returns:
            None
        """
        self._run_primary_channel_action("remove_all_keys", primary_names)


    def _on_primary_break_connections(self, primary_names) -> None:
        """Break only input connections to the selected face-control channels.

        Parameters:
            primary_names (Sequence[str]): The primary shape names to break.

        Returns:
            None
        """
        self._run_primary_channel_action("break_connections", primary_names)


    def _run_primary_channel_action(self, action: str, primary_names) -> None:
        """Run a key/connection action on the selected primary channels.

        Shared by the primaries tree, the shapes/active-shapes menus and the
        Sliders Drop Box. The channels are filtered against the face control
        first, so mixed selections never fail the whole operation, and the
        keyframe cue is refreshed immediately afterwards.

        Parameters:
            action (str): ``"add_key"``, ``"remove_key"``, ``"remove_all_keys"``
                or ``"break_connections"``.
            primary_names (Sequence[str]): The selected primary shape names.

        Returns:
            None
        """
        editor = self.current_editor
        if editor is None:
            self._set_status("No system selected.", warning=True)
            return
        channels = editor.face_ctrl_channels(primary_names)
        if not channels:
            self._set_status("No primary channels selected.", warning=True)
            return
        try:
            if action == "add_key":
                editor.key_shapes(shape_names=channels,
                                  input_tangent_space=env.ENVIRONMENT.DEFAULT_INPUT_TANGENT_SPACE,
                                  output_tangent_space=env.ENVIRONMENT.DEFAULT_OUTPUT_TANGENT_SPACE)
                current_frame = int(cmds.currentTime(query=True))
                message = f"Keyed {len(channels)} primary channel(s) at frame {current_frame}."
            elif action == "remove_key":
                editor.remove_shape_keys(channels, current_frame_only=True)
                current_frame = int(cmds.currentTime(query=True))
                message = f"Removed the key on frame {current_frame} from {len(channels)} primary channel(s)."
            elif action == "remove_all_keys":
                editor.remove_shape_keys(channels, current_frame_only=False)
                message = f"Removed every key of {len(channels)} primary channel(s)."
            elif action == "break_connections":
                broken = editor.break_shape_connections(channels)
                if not broken:
                    self._set_status(
                        "The selected primary channels had no input connections to break.",
                        warning=True,
                    )
                    return
                message = f"Broke input connections to {len(broken)} primary channel(s)."
            else:
                return
        except Exception as error:  # noqa: BLE001 - reported in the status bar
            self._set_status(f"Primary channel action failed: {error}", error=True)
            return
        self._refresh_face_ctrl_key_states()
        self._set_status(message)


    def _refresh_face_ctrl_key_states(self) -> None:
        """Recompute the keyframe cue right after the window changed keys.

        Edits to existing curves need not produce a control-attribute callback.
        Keep this immediate path for S and key menus; ordinary pose/slider
        writes use the tracker's dirty-channel batch. External key edits also
        have a periodic polling fallback.

        Returns:
            None
        """
        tracker = self.face_ctrl_tracker
        if tracker is None:
            return
        try:
            tracker.refresh_key_states()
        except Exception:  # noqa: BLE001 - the cue update must never raise
            pass


    def _on_previous_keyframe_clicked(self) -> None:
        """Jump to the previous keyframe of the face control.

        Returns:
            None
        """
        self._step_face_ctrl_keyframe(-1)


    def _on_next_keyframe_clicked(self) -> None:
        """Jump to the next keyframe of the face control.

        Returns:
            None
        """
        self._step_face_ctrl_keyframe(1)


    def _step_face_ctrl_keyframe(self, direction: int) -> None:
        """Move the timeline to the neighbouring face-control keyframe.

        The key times are the union of every channel of the control, and the
        navigation wraps around at the first/last key (see
        :func:`blue_steel.ui.editor.timeNav.step_key_time`). The frame change is
        emitted by Maya, so the keyframe cue follows the jump.

        Parameters:
            direction (int): ``1`` for the next keyframe, ``-1`` for the
                previous one.

        Returns:
            None
        """
        editor = self.current_editor
        if editor is None:
            self._set_status("No system selected.", warning=True)
            return
        face_ctrl = editor.face_ctrl
        if not face_ctrl or not cmds.objExists(face_ctrl):
            self._set_status(
                "The selected system has no face control to navigate.", warning=True
            )
            return
        key_times = editor.face_ctrl_key_times()
        if not key_times:
            self._set_status(f"'{face_ctrl}' has no keyframes.", warning=True)
            return
        current_frame = float(cmds.currentTime(query=True))
        target_frame = step_key_time(key_times, current_frame, direction)
        if target_frame is None:
            self._set_status(f"'{face_ctrl}' has no keyframes.", warning=True)
            return
        if abs(target_frame - current_frame) < 1e-6:
            self._set_status(
                f"'{face_ctrl}' has a single keyframe (frame {target_frame:g}).",
                warning=True,
            )
            return
        cmds.currentTime(target_frame, edit=True)
        self._set_status(f"Frame {target_frame:g}.")


    def _rearm_trackers_if_needed(self) -> None:
        """Recreate trackers when a retained window is shown again.

        Closing a dockable workspace control with ``retain=True`` only hides
        the widget; ``_shutdown_window`` disposes its trackers. When Maya
        restores that retained control the widget is shown again without
        going through ``__init__``, so re-arm the trackers when they are
        missing.

        Returns:
            None
        """
        if self.scene_editor_tracker is None:
            self._setup_scene_editor_tracker()
        if self.current_editor is None:
            return
        if self.blendshape_tracker is None:
            self._setup_blendshape_tracker()
        if self.split_attr_grp_tracker is None:
            self._setup_split_attr_grp_tracker()
        if self.face_ctrl_tracker is None:
            self._setup_face_ctrl_tracker()


    def _on_window_destroyed(self, *_args) -> None:
        """Dispose trackers when the underlying C++ window is destroyed.

        Returns:
            None
        """
        self._dispose_trackers()


    def closeEvent(self, event) -> None:  # noqa: N802
        """Handle the window close event.

        Turns off the HUD, closes the controller layout window, and disposes
        all trackers before delegating to the Qt base class.

        Parameters:
            event: The Qt close event.

        Returns:
            None
        """
        self._shutdown_window()
        super().closeEvent(event)


