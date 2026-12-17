## What's new in v1.7.5

### Animation cues

- **Value-sensitive key cues** - primaries show red only at a key whose saved value still matches the live control value (`1e-6` relative/absolute tolerance). Setting a different pose with Auto Key off changes the cue to light red; restoring the saved value restores red. Between keys, animated channels remain light red. All four primary-bearing views use the same tracker state.
- **Batched control callbacks** - `ControllerTracker(track_keys=True)` caches key times and values. Attribute writes schedule a non-restarting 16 ms dirty-channel update, not a whole-rig signature query or rebuild. State emissions are deduplicated, removing redundant repaint requests during dragging. Fixed numeric plug reads that previously returned `None` due to invalid Maya API constants. The two UI consumers use `read_values=False` to avoid evaluating plugs inside callbacks; they read only in their deferred refresh.
- **Reliable external key edits** - the fallback poll compares curve names, ordered times and values instead of a count/time sum, detecting value-only key edits and balanced key moves. Polling remains 250 ms (500 ms above 200 curves), paused during playback. Connections trigger cache refreshes; the editor's own S/key-menu actions retain immediate refreshes because edits to existing curves may not produce a control callback. Regression tests cover pose changes, saved-value restoration, batching, missed key edits, and Controller Layout drag paths.
- **Face-control tracker** - `MainWindow` now owns a `face_ctrl_tracker`, set up from `set_current_editor`, re-armed when a retained dock is shown again, disposed with the other trackers, and used to repaint the cue after the window's own key/connection operations.

### Controller Layout Optimization

- **Layout overhaul** - replaces per-bound-attribute jobs with a single `ControllerTracker` (attribute-only) + `timeChanged` job, implementing 16ms coalesced refreshes. Shared attribute reads are cached per pass, and unchanged widgets are skipped during refresh. No hidden settings primary-list scans or callback rebuilds occur during edit-mode geometry drags. Polling is restarted automatically on window reopen.

### Primaries footer navigation

- **Previous Keyframe / Select Controller / Zero All / Next Keyframe** - the bottom of the Primaries panel now carries an icon-only row (tooltips **Previous Keyframe**, **Select Controller**, **Zero All**, **Next Keyframe**; `editorUiMixin._create_footer_button`, 26px high and stretching with the panel width — the four buttons share the available width equally) above the `Items: N` label, and **Select Controller** plus **Zero All** moved there out of the tools panel's *Editor* section (they keep calling `select_face_ctrl` and `zero_all`). Previous/Next step the timeline to the neighbouring key of the whole face control: `BlueSteelEditor.face_ctrl_key_times()` returns the union of the control's key times in one `keyframe` query, and the new pure helper `ui/editor/timeNav.step_key_time()` picks the target and wraps around (last key → first key and back). The frame change fires Maya's `timeChanged`, so the keyframe cue follows the jump. No keys, a single key, a missing control or no selected system report a status warning instead of moving. Covered headlessly by `unittest/keyNavigationUiUt.py`.

### Primary channel actions

- **Add Key / Remove Key / Remove All Keys / Break Connections** - the Primaries tree context menu, the Shapes and Active Shapes menus (enabled only when primaries are selected) and both Sliders Drop Box menus (`views.add_primary_key_actions`, wired through `set_key_actions_callback`) now key the selected primary channels, cut the key at the current frame, cut every key of the channels, or break only incoming connections to the face-control channels - mirroring the channel box. Outgoing connections to the main blendshape and rig network are preserved. They call the new undoable `BlueSteelEditor.key_shapes()`, `remove_shape_keys(current_frame_only=...)` and `break_shape_connections()`, which filter the selection with `face_ctrl_channels()` so mixed selections never fail, and report the affected channel count in the status bar while refreshing the cue immediately.

### Shape range of motion

- **Create Shapes ROM** - the tools panel's *Shapes Preview* section gains a **Create Shapes ROM** button (between *Unlock All Shapes* and *Toggle HUD*) that keys a range of motion for a chosen subset of the current system's shapes. The dialog follows *Propagate to Active Shapes*: every shape is listed under its `Level N` row with a checkbox (level rows check/uncheck their children and show a partial state), a search bar filters the list with the same token/term rules as the Primaries and Shapes panels, and the `All`, `None` and `Exclude Inbetweens` buttons act on the checkboxes (`Exclude Inbetweens` unchecks only the inbetween and combo inbetween rows). **Start Frame** (default 0, negative frames allowed), **Frame Spacing** (minimum 1, default 10) and **Pose Hold** (minimum 1, default 1) feed the new undoable `BlueSteelEditor.create_shapes_rom()`, which breaks the existing face-control channels before keying one neutral pose plus one pose per checked shape and setting the playback range to the created keys; the Shapes panel is reloaded afterwards. Covered headlessly by `unittest/shapesRomDialogUiUt.py`.

### Editor shortcuts

- **S keys the face control** - while the Blue Steel window holds the keyboard focus, **S** now sets a keyframe on every keyable attribute of the active editor's `face_ctrl` (`<editor>_face_CTRL`), i.e. all the shape values at the current time. The whole set is keyed in one `setKeyframe` call, so a single undo removes it. The press is claimed by a new application event filter (`ui/editor/shortcutMixin.EditorShortcutMixin`, installed by `MainWindow`, which owns the `eventFilter` override) and is consumed, so Maya's own set-key hotkey does not key the selection at the same time. The shortcut is skipped when modifiers are held, on auto-repeat, when the focus is outside the window (docked or floating) and when the focus is in a text-entry widget, so typing **S** in a search field, the inline rename editor or a spin box still works. `BlueSteelEditor.key_face_ctrl()` and `BlueSteelEditor.get_face_ctrl_keyable_attributes()` expose the keying and the attribute query, and the controller-layout window now reuses the latter instead of duplicating the `listAttr` call. Covered by `unittest/shortcutKeysUiUt.py`.

### Work Shapes

- **Add Linked Work Shape / Convert To Work Shape context actions** - the Primaries list and the Shapes list (including Active Shapes) right-click menus gain **Add Linked Work Shape** and **Convert To Work Shape**, wired to `BlueSteelEditor.add_linked_work_shapes(shape_names)` and `BlueSteelEditor.convert_shapes_to_work_shapes(shape_names)`. Both build one work shape per selected shape in the new `<name>_multi` directory format, copy the source delta into it and connect it to the source shape's face-control driver; Convert additionally resets the source shape's delta. The shared `workShapesFeatureMixin._link_or_convert_shapes_to_work_shapes` handler stops/restarts the blendshape trackers, reloads the shapes and work-shapes trees afterwards so the new work shapes appear immediately, selects the first new work shape and reports the result in the status bar.
- **Per-row multiply-factor field** - every work-shape row now shows a right-aligned float field immediately left of the commit (Apply Selected) and edit-mode buttons. **Drag** the field horizontally to scrub the factor (`0.01` per pixel, clamped at `0.0`, no upper clamp) or **double-click** it to type a value in an inline `QLineEdit` (4 decimals while editing, `3` decimals painted, unbounded above). The value is cached on the new `WorkShapeRoles.MultiplyFactorRole`, filled on tree builds through `BlueSteelEditor.get_work_shape_multiply_factor` and committed through a new `workShapeMultiplyFactorChanged` delegate signal handled by `workShapesFeatureMixin._on_work_shape_multiply_factor_changed`, which stops/restarts the trackers, calls `BlueSteelEditor.set_work_shape_multiply_factor`, re-reads the stored factor and updates the row in place without rebuilding the tree. `set_work_shape_multiply_factor` now writes the weight's immediate parent directory (the `<name>_multi` directory that the getter reads) instead of climbing to the mute directory. Covered headlessly by `unittest/workShapesUiUt.py`.

## What's new in v1.7.4

Full diff of `v1.7.2` → `v1.7.4` (22 files, +3737 / -76).

### Sliders Drop Box

- **Drag onto a Work Shape to connect drivers** - dragging a slider row out of the box and releasing over a Work Shape now connects the selected sliders as that work shape's drivers (matching the Shapes/Primaries → Work Shapes drop) and keeps them in the box. The drag cursor becomes a copy cursor over a valid Work Shape; releasing anywhere else still removes the entries. Multi-selections connect together in one reload. `PrimaryDropTreeWidget` resolves the receiver through a window-supplied `driver_drop_resolver` and connects through `driver_drop_callback` (`_connect_work_shape_drivers`).

### Work Shapes

- **Per-row Apply Selected button** - every work-shape row now has an apply button right-aligned immediately left of the edit-mode button. It reuses `APPLY_SELECTED_ICON` (a `COMMIT_ICON` copy) with a desaturated `APPLY_SELECTED_DISABLED_ICON` variant for the disabled state, and paints matching button chrome (rounded rect, border, darker fill when unavailable). The button is greyed out and ignores clicks while the shape has no connected driver shapes (`WorkShapeRoles.DriverNamesRole` is empty). `SliderIconClickMixin` hit-tests it and emits the new `applySelectedWorkShapesRequested(list)` signal: clicking the button on a selected row applies every selected work shape, clicking it on an unselected row applies only that shape. `_on_apply_selected_work_shapes_requested` stops/restarts the blendshape trackers, calls the editor API, reloads the trees and reports status/errors. The delegate reserves a second trailing icon slot and clamps the driver disclosure against the leftmost trailing icon.
- **Apply API rework** - `apply_selected_work_shapes` is now `@undoable` and deletes only the work shapes that were actually applied. Each weight map is applied per vertex by broadcasting it as `(N, 1)` against the `(N, 3)` delta (matching `Blendshape.apply_weight_map_to_target`), fixing the `operands could not be broadcast together with shapes (N,3) (N,)` `ValueError`; the map length is validated against the delta vertex count and a descriptive error names the offending work shape.
- **Unmuted filtering** - `get_shapes_with_connected_work_shapes(unmuted_only=...)` can now return unmuted work shapes only, and `apply_active_work_shapes` uses that filter so muted work shapes are no longer applied.

### Editor utilities

- **Update Base Mesh** - new **Utilities** menu entry that replaces the active editor's base mesh with the selected mesh through `BlueSteelEditor.update_base_mesh(new_base_mesh)`, wrapped in an undo chunk with status-bar feedback (its tooltip states the new mesh must match the vertex count and vertex order of the original). The API warns and returns when the vertex count differs, then blends the new mesh onto each intermediate object at weight 1 and bakes it in (temporarily unflagging and re-flagging the intermediate object), so shapes and vertex order stay intact; it raises when the target has no intermediate object.
- **Create Editor From Proxy Mesh** - new **Utilities** entry that bakes every shape pose of the active editor onto a duplicate of the selected proxy mesh and switches to the baked editor (`BlueSteelEditor.create_editor_from_proxy_mesh(proxy_mesh)`). The bake runs behind an interruptible progress bar per shape; a cancel or failure rolls back the partial editor, its Shape Editor folder and the duplicate. New `_resolve_selected_poly_mesh()` resolves the first polygon mesh transform in the selection (components and mesh shape nodes resolve to their transform).
- Both actions are declared on `MainWindow` and enabled/disabled together with the other editor tools.

### Split data

- **One-step split data import** - new `importSplitDataDialog.ImportSplitDataDialog` collects the folder, the weight transfer method (**None (Vertex ID)** by default, plus UVs, Closest Point, Closest Component and Ray Cast) and the payload (split groups / split maps) in a single modal dialog, replacing the chained directory dialog followed by a second checkbox dialog. Transfer methods that need `neutral.obj` are disabled while the chosen folder lacks it, `_import_split_data()` downgrades to vertex ID with a warning instead of failing mid-import, the **Import** button stays disabled until the folder exists and at least one payload type is checked, and the last used folder is remembered in `_last_split_data_import_path`.
- **`import_split_data(import_path, transfer_method=None, import_settings=True, import_weights=True)`** - `transfer_method=None` imports split map weights by vertex ID without requiring `neutral.obj`, while any `WeightsTransferMethod` imports `neutral.obj` and transfers through `import_and_transfer_split_maps_weights`; the progress message reports the method actually used. The former positional `(path, import_weights, import_settings)` call style keeps working.
- **`import_and_transfer_split_maps_weights`** - imports `neutral.obj` into a unique `bsSplitMapImport` namespace, builds a temporary editor on it, imports the split maps with `strict=True` (rejecting missing files, wrongly prefixed targets and weight arrays that do not match the imported vertex count), transfers the maps onto the current editor with `organize_target_directories=True`, then always removes the temporary Shape Editor folder, the namespace content and restores the previous selection.
- **Split data export writes `neutral.obj`** - `export_split_data` now also calls the new `export_neutral_mesh_as_obj()`, so a documented split data folder can round-trip through the source-mesh transfer methods. `import_neutral_mesh_from_obj()` is the matching importer helper.
- **Split map area names** - `import_split_maps_weights` strips the `"<split_map>_"` prefix to derive area names instead of splitting on the last underscore, so split maps whose names contain underscores import correctly. It also gained `strict` validation and clears existing split maps only after the file has been read (and validated in strict mode) instead of before.

### Blendshape API

- **BlendShape weight map mirror with a topological pairing** - `mayaUtils.mirror_blendshape_weight_map` gained a `mapping` parameter (`MirrorMapping.GEOMETRIC` by default, `MirrorMapping.TOPOLOGICAL` to pair the vertices through `get_mesh_topological_symmetry_map`) plus `symmetry_edge` (edge id, `"mesh.e[12]"` component or vertex pair, falling back to the selected edge) so weight maps can be mirrored on meshes that are only symmetric in topology. The mirror axis stays required and the falloff of the topological mapping is read from the symmetrized positions of the pairs (`compute_symmetrized_mirror_coordinates`: each pair gets the mean of its two distances to the plane, signed per side), with unpaired vertices filtered out so they keep their values. `tolerance` only applies to the geometric pairing; `symmetry_edge` with the geometric mapping raises.
- **Split map weight map mirroring** - `BlueSteelEditor.mirror_split_weight_map_values(shape_name, ...)` and `BlueSteelEditor.mirror_edit_split_weight_map_values(shape_name, ...)` mirror or flip the weight map of a split shape on the split blendshape and on the split map edit blendshape. The base mesh of the blendshape is resolved automatically, so only `shape_name` is required; `action`, `mirror_axis`, `mirror_direction`, `mirror_blend_falloff`, `tolerance`, `mapping` and `symmetry_edge` are forwarded to `mayaUtils.mirror_blendshape_weight_map`.
- **Mirror Weight Map button** - the Split Map Editor gained a mirror button (`MIRROR_WEIGHTS_ICON`, `mirror_weights_icon.svg`) directly after the paste buttons, plus a **Mirror Weight Map...** context-menu entry on the split-map weight list. Both open the new non-modal `ui/editor/mirrorWeightsDialog.py` tool window, where the action (mirror/flip), axis, direction, falloff percentage, mapping (object space or topological), match tolerance and the topological symmetry edge are chosen. **Flip** greys out (and ignores) the direction and the falloff, because it always swaps both sides with a hard edge; the tolerance only applies to object-space mapping and the edge row only to topological. **Pick Selected Edge** grabs an already selected edge, otherwise it switches Maya into component/edge selection mode for the next press and restores the previous selection mode afterwards (also from `closeEvent`); leaving the topological mapping clears the picked edge so a stale edge from another mesh cannot fail the next run. The dialog follows the edit-mode + weight-selection enable rule of the other in-place operations, mirrors the split map edit blendshape through `mirror_edit_split_weight_map_values`, and remembers its last accepted options for the session via `state()` (the raw falloff percentage survives a flip, which is what gets sent as `0.0`) without writing anything into the scene.
- **Progress bar and cancel** - the heavy mirror work now reports through Maya's main progress bar: `mayaUtils.main_progress_bar(status, maximum, interruptable=True)` wraps `$gMainProgressBar` and yields an `update(status, step, progress, poll)` callback, `compute_geometric_symmetry_map` reports every vertex block and `compute_topological_symmetry_map` every breadth-first level through the new optional `progress(done, total)` parameter (they stay Maya-free), `get_mesh_topological_symmetry_map` opens its own bar unless a callback is passed, and `mirror_blendshape_weight_map` shows one bar for the whole operation (`show_progress=True` by default). The whole mirror runs inside `mayaUtils.non_sculpting_context()`: when the active context tool is one of `SCULPTING_CONTEXTS`
(`sculptMeshCacheContext`, `artAttrBlendShapeContext`, `artAttrCtx`, `artAttrContext`) the select tool is activated first and the
previous context is reinstated afterwards - also when the mirror is cancelled or fails - so painting/sculpting never interferes with
the weight write. Cancelling it raises `MirrorCancelled`: the maps are read and mirrored before the first write, so the blendShape is left untouched, the call returns `{}` with a warning, `mirror_edit_split_weight_map_values` returns `None`, and the Split Map Editor reports "Mirror cancelled: '<weight>' was not changed."
- **Surface sampling mirror (`MirrorMapping.SURFACE`)** - new mapping mode that mirrors a weight map by sampling it at the mirrored vertex positions instead of pairing vertex ids: `mmtools/blendshape_transfer_tools.sample_mirrored_weight_maps()` writes the source maps into a temporary skinCluster, mirrors the points of a second temporary duplicate and lets one `copySkinWeights(surfaceAssociation="closestPoint")` call sample all maps at once, then reads them back through `MFnSkinCluster` (`_assign_weight_maps_bulk` / `_read_skin_weight_maps_bulk`, replacing the per-vertex `setAttr` loops for this path). It is smooth on meshes that are not exactly symmetric and much faster on dense meshes; the values are interpolated across the triangle the reflected position lands on. `MirrorMapping.GEOMETRIC` (exact vertex pairing, `tolerance`) and `compute_geometric_symmetry_map` are unchanged, `mayaUtils.mirror_blendshape_weight_map` accepts the transfer as the optional `sampler` callable (`api.editor` injects it, so the editor methods default to `SURFACE`), and blending uses the new pure `mayaUtils.blend_mirrored_weight_map_values`. The mirror dialog lists **Surface Sample (interpolated, fast)** first and defaults to it, and greys out the tolerance unless the exact object-space pairing is selected.

### MMTOOLS

- **Transfer Weight Maps** - new **Blendshape Editor Tools** button that opens the `mmtools/ui/blendshape_transfer_ui.py` dialog, backed by `mmtools/blendshape_transfer_tools.py` (`transfer_blendshape_weight_maps`, `WeightsTransferMethod`).
- **How it transfers** - each blendShape target is represented by a joint named after its weight alias; the source weight maps are written to a temporary skinCluster and `copySkinWeights` transfers them to a matching destination skinCluster, which is then read back into the destination blendShape. All temporary work happens on history-free duplicates of both meshes, so existing skinClusters and deformers are never modified; temporary meshes, skinClusters, joints and namespaces are removed and the selection is restored afterwards.
- **Destination handling** - the source blendShape is auto-detected (or picked explicitly). The destination blendShape is either an existing node (matching targets are overwritten, missing ones added) or a new node with an optional custom name. Targets to transfer are listed with checkboxes (all checked by default, Ctrl/Shift selection toggles several at once).
- **Transfer methods** - the **Method** combo exposes UV, Closest Point, Closest Component and Ray Cast. Only UV uses the source/destination UV sets (their fields are disabled for the world-space methods, and the defaults are resolved on the original meshes before duplication); the temporary skinCluster envelope is disabled so transferred weights are not scaled.
- **Match Source Target Directories** - optional checkbox that recreates or reuses the nested source folder hierarchy in the destination blendShape and moves the transferred targets into them (root-level source targets move to the destination root). Only the needed folders are created; unrelated destination targets and folder settings are untouched.
- **Mirror Tools** - the MM Tools MEL `mirTools` tool family is now Python and PySide: `mmtools/mirror_tools.py` ports `createProxy`, `flip`, `symmetrize`, `sideToside`, `invertMergeMesh`, `transferShapeOnHalf`, `combineShapes`, `transferShape`, `getHalfMesh`, `findNextVert`, `getID` and `matchStr`, and `mmtools/ui/mirror_tools_ui.py` reproduces the `mirrorToolsUI` window (`MirrorToolsUI`, `show_window()`), opened from the new **Mirror Tools** panel section. Rest poses still live in the hidden `GRP_mirrorToolsProxyShapes` group as `<mesh>_mirrorProxy` duplicates, so existing scenes keep working, and all modifying actions are single undo chunks. Mirroring keeps the MEL dependency on the `meshRemap` command, which is loaded on demand from the `meshReorder` plugin with a clear error when unavailable. New runtime command slots: `MirrorTools`, `DefineMirrorRestPose`, `MirrorShape`, `FlipShape`, `SymmetrizeMesh`, `MirrorShapeSideToSide`.
- **Mirror gradient instead of paint mode** - the one-half transfer no longer floods weights with `artSetToolAndSelectAttr`/`artAttrCtx` and smooths them 15 times. `get_mirror_gradient()` reads the symmetrised rest pose's object-space points in one `MFnMesh` call and builds the per-vertex weight from the bounding box along the mirror axis: `0` on the kept side, `1` on the flipped side, and a smoothstep band centred on the symmetry plane. The map is written straight into `inputTarget[0].inputTargetGroup[i].targetWeights` (same path as `Blendshape.set_weight_map_values`), so mirroring is deterministic, needs no paint context, and no longer depends on the blendShape paint tool scripts (`artAttrBlendShapeContext`). The new **Seam Gradient %** control (`0`-`100`, default `10`, stored in `MirrorToolsState.gradient_band_percent` via `set_gradient_band_percent`) sets the band width as a percentage of the bbox along the axis; the pure `gradient_weights()` math is covered by `tests/test_mirror_tools_helpers.py`. **Flip** keeps its full-weight transfer.

### Fixes

- **New primaries land in alphabetical order** - a primary added through the Primaries panel (**Add Primary Placeholder**), a commit, or a batch commit is now inserted alphabetically among its sibling rows instead of being parked at the bottom of the tree. `TreeViewOrderingManager` gained an opt-in `sort_new_primaries` flag (enabled for the `faceCtrlSorting` store, off for `workShapeSorting`), so `add_primary()` and the `sync()` fallback both place unknown names among the sibling leaves (folders keep their slots, case-insensitive, existing user order is never re-sorted). Covered by `tests/test_tree_view_ordering_manager.py`.
- `Blendshape.add_target_child` now records `-new_id` in the parent's `childIndices` (it previously stored `new_id`), so a child that is already grouped is not appended twice.

### Docs & tests

- `docs/ui-structure.md` documents the split data import dialog, the ordered drop-box model with the Work Shape driver drop, the per-row apply button, and the **Update Base Mesh** / **Create Editor From Proxy Mesh** operations; `docs/api-editor-structure.md` documents the new `import_split_data()` transfer-method semantics. `releases/MMTOOLS_WIKI.md` and `releases/WIKI.md` document the **Transfer Weight Maps** tool.
- New tests in `releases/maya/BlueSteel/unittest/primaryDropBoxUiUt.py` cover the driver drop (`test_release_over_driver_connects_and_keeps_entry`, `test_multi_select_driver_drop_connects_every_selected`, `test_release_outside_without_driver_target_still_removes`, `test_driver_hover_clears_when_reentering_box`, `test_resolver_only_without_callback_still_removes`), and `workShapesUiUt.py` adds `test_driver_drop_receiver_at_maps_global_and_ignores_non_leaves`.

<details>
<summary>Full commit list (v1.7.2 → v1.7.4)</summary>

- 96cc0b9 feat(mmtools): expose blendShape weight map transfer methods in UI
- 6545086 feat(editor): add Update Base Mesh and Create Editor From Proxy Mesh utilities
- f3580ab First draft on split map transfer
- 0997caf bump version to 1.7.4
- 5e24e84 feat(mmtools): add blendshape weight map transfer tool by UV
- 57f7d61 feat(work-shapes): add per-row Apply Selected button and harden apply API
- 13f435a feat(api): enhance work shape management in BlueSteelEditor
- 2c817d1 Workshapes now accept items from the sliders drop box as drivers

</details>

## What's new in v1.7.2

Full diff of `v1.7.1` → `v1.7.2` (13 files, +892 / -73).

### Work Shapes

- **Apply Weights shortcut** - the weight-map apply action is no longer nested under the **Weight Maps** submenu: it is a top-level context-menu entry with the **Ctrl+Alt+A** shortcut and a tooltip. `WorkShapesListView._weight_map_targets()` resolves the selected work-shape leaves (falling back to the current item) and ignores group and driver rows, so the shortcut works for multi-selections.
- **Weight-map application rework** - `apply_masked_weight_maps_to_work_shapes` now bakes each shape's masked deformation through a temporary filter blendshape (transfer the weight map, connect the target, duplicate the filtered mesh) and then clears the source weight maps, instead of applying the mask in place. Missing shapes are skipped with a warning rather than raising.
- **Weighted propagation** - **Propagate to Active Shapes** now scales each active shape's delta mask by its current blendshape weight. `get_shapes_delta_masks` takes a parallel `shapes_weights` list and `propagate_work_shape_to_active_shapes` takes `active_shapes_weights`, so a shape at partial value receives a proportionally smaller share. The source work shape's drivers are disconnected before propagating, and the operation is now `@undoable` and `@timed`.
- **Propagation dialog weights** - the active-shapes dialog is now a two-column tree (`Active Shapes` / `Weight`) with an editable `_EnterSafeDoubleSpinBox` per shape (0.000-1.000, default 1.000). Editing a weight updates the shape's checkbox and the level check state, and value edits are mirrored across the current multi-selection (Ctrl/Shift selection on the weight fields is supported); a weight of 0.000 unchecks and excludes the shape. Enter commits the typed value without closing the dialog, and the **Propagate** button is no longer the dialog default.
- **Extract / Combine carry weight maps** - `extract_axis_motion_from_work_shape` now copies the source weight map onto the extracted shape, and **Combine Work Shapes** applies the masked weight maps of every source plus the target before merging.

### Sliders Drop Box

- **Drag-to-reorder** - dragging a selected row and releasing inside the box now rearranges the entries (shared insertion indicator; multi-selections move as a block and keep their relative order; releasing over empty space appends). The order is kept on the backing `PrimarySubsetProxyModel`, whose `selected_names()` now returns insertion/reorder order instead of an alphabetical list, backed by a new `reorder_selected_names(names, target, position)` and a parallel membership set for O(1) filtering. Tree rebuilds and filtering reapply the stored order (hidden rows after the visible block) and restore the selection and current item, so the arrangement survives refreshes and system switches. Drag-outside removal is unchanged.
- A tooltip documents the **drag inside to reorder / drag outside to remove** gestures.

### Docs & tests

- `docs/ui-structure.md` and `releases/WIKI.md` document the ordered drop-box model, the new reorder handlers, and the **Ctrl+Alt+A** apply-weights shortcut.
- New `releases/maya/BlueSteel/unittest/primaryDropBoxUiUt.py` (355 lines) covers `PrimarySubsetProxyModel` ordering, drop-box reorder/rebuild/selection persistence, and the drag gesture (`test_drag_inside_emits_reorder_request`, `test_multi_select_drag_moves_every_selected_entry`, `test_reorder_preserves_selection`, ...).

### Fixes & MMTOOLS

- `duplicate_base_mesh_at_current_pose` always returns the extracted mesh name (uses `fullPath=True`, moves and renames the `_extracted_GRP` consistently), fixing callers such as propagation that previously could receive `None`.
- **SmartCluster** - `create` now applies the soft-selection weights unconditionally (the `weighted` gate was removed), `make_paint_cluster` no longer enters paint mode when soft selection is off, and a leftover print statement and unused shape lookup were removed.
- `Blendshape.transfer_weight_map` / `connect_weight_map` docstring and formatting cleanup (parameter names, line wrapping).

<details>
<summary>Full commit list (v1.7.1 → v1.7.2)</summary>

- a92c842 Removed print statement from create classmethod in smartCluster
- d3cb8ae Apply soft-selection weights unconditionally in SmartCluster
- 2673ef8 Weight work-shape propagation by active-shape weights
- df058fb Add drag-to-reorder to the Sliders Drop Box
- 8086a25 Fixed bug on duplicate_base_mesh_at_current_pose that was not always returning a string
- ad1c035 Add Ctrl+Alt+A shortcut for Apply Weights and rework weight-map propagation

</details>

## What's new in v1.7.1

Full diff of `v1.7.0` → `v1.7.1` (8 files, +455 / -57).

### Work Shapes

- **Search** - a **Filter work shapes...** token search bar above the tree hides work shapes that do not match the entered terms, keeping group folders visible whenever one of their children matches. The active search is re-applied after tree rebuilds (add/remove/reload).

### File dialogs

- **Maya-native file dialogs** - the File > Import/Export actions (BlendShape node and Alembic) and the OBJ / split-data directory pickers now use `cmds.fileDialog2` with `dialogStyle=2` instead of Qt's `QFileDialog`, so they match Maya's own file browser. Extension correction for `.ma`/`.mb`/`.abc` is unchanged. New helpers `_maya_file_dialog`, `_maya_open_file_dialog`, `_maya_save_file_dialog` and `_maya_directory_dialog` centralize the calls.

### Shape interchange (Alembic / BlendShape node)

- **Shared sequence metadata** - metadata writing was centralized in `_add_sequence_metadata_to_node`, now used by both the blendshape-node and Alembic exporters, so blendshape-node exports carry the same `shapesSequenceMetaData` (`totalShapes`, `shapesList`, `controlSorting`, `customShapeColorAttributes`, `currentUnitTime`, `exportType`, `editorVersion`).
- **Import restores layout metadata** - `import_blendshape_node` reads `controlSorting` and `customShapeColorAttributes` from the imported metadata, and `ingest_shapes_from_blendshape_node` gained `control_sorting` / `custom_shapes_colors` parameters to re-apply them, so imported shapes keep their ordering and custom colors.
- **More robust export/import** - `currentUnitTime` is written from `cmds.currentTime` instead of `currentUnit`, the export type (`absolute` / `relative`) and editor version are recorded, temporary-node deletion is guarded with `cmds.objExists`, and the `AbcExport` job string quotes the file path and normalizes backslashes to forward slashes so paths containing spaces survive parsing.

<details>
<summary>Full commit list (v1.7.0 → v1.7.1)</summary>

- 4616e82 Add search filter to the Work Shapes panel
- e122c39 Use Maya-native file dialogs for OBJ, BlendShape, Alembic, and split-data selection
- e1e0c85 refactor: improve Alembic shape interchange metadata handling

</details>

## What's new in v1.7.0

Full diff of `v1.6.5` → `v1.7.0` (30 files, +6195 / -1317).

### Work Shapes

**The Work Shapes panel is now a hierarchical tree.** It moved from the flat `QListView`/`WorkShapeItemsModel` backing store to an item-based `QTreeWidget` (`WorkShapesListView`) using shared `WorkShapeRoles`. `WorkShapeItemsModel` was retired (`models.py` -329 lines). Grouping and ordering mirror the Primaries tree: identical 16 px-per-level indentation, native branch glyph hidden, chevrons painted by the delegate.

- **Grouping & ordering** - drag a shape onto the middle of a group to nest it, onto a group's top/bottom edge to reorder as a sibling, or onto empty space to move it to the top level. **Ctrl+G** (or context-menu **Group Selected**) groups the selection; folder rows expose **Rename Group** and **Ungroup**. Ordering/nesting is persisted on the container in the new `workShapeSorting` attribute via the shared `TreeViewOrderingManager`, and reconciled against the rig on load.
- **Extract Motion Axis** - new context submenu that splits a work shape's target delta into per-axis contributions: **X**, **Y**, **Z**, plus a **Positive** submenu (`X+`, `Y+`, `Z+`) and a **Negative** submenu (`X-`, `Y-`, `Z-`). The source shape keeps the remaining motion and each extraction creates a new work shape named `<shape>_extracted_<Axis>[Positive|Negative]`, inserted directly below its source (staying inside the same group). Driver connections are copied to the extracted shape (`extract_axis_motion_from_work_shape`).
- **Combine Work Shapes** - **Ctrl+J** (or context menu) sums the target deltas of the other selected work shapes into the active/current shape and deletes the sources (`combine_work_shapes`). The delegate paints an outline on the target so it's clear which shape receives the merge.
- **Apply Weights** - **Ctrl+Alt+A** (or the context action above **Clear Weights**) applies masked weight maps to every selected work shape (`apply_masked_weight_maps_to_work_shapes`).
- **Clear Weights now multi-shape** - `clear_work_weight_map_values` was renamed to `clear_work_weights_map_values(shape_names)` and accepts a list; Normalize, Apply and Clear all receive the full work-shape selection.
- **Auto Edit mode** - new checkable toolbar toggle (EDIT icon, distinct red checked state). It keeps the work blendshape sculpt target in sync with the highlighted work shape via `currentItemChanged`, so Edit mode no longer has to be re-entered for each shape (`auto_edit_work_shape_button`, `_auto_edit_work_shape`, `_activate_work_shape_edit_mode`).
- **Propagate to Active Shapes** - replaced the "minimum propagation level" behavior with a dialog listing active shapes grouped by level with checkboxes, so the exact targets can be chosen. Propagated shapes are automatically grouped into a `<work_shape>_Propagation` folder (`get_active_shapes` added to the API; `propagate_work_shape_to_active_shapes` now takes an `active_shapes` list).
- **Driver disclosure** - **Alt+right-click** a driver triangle expands/collapses all drivers of every work shape; a single left-click on a group's custom chevron toggles that group; nested rows indented like the Primaries tree.
- `extract_work_shape` now automatically connects the extracted shape's driver shapes.

### Primaries

- **Hierarchical ordering & grouping** - `PrimaryTreeWidget` gained internal drag-and-drop to reorder, nest (drop on a group's middle band) or move to root (drop on empty space), with a self-drawn drop indicator (line for reorder, filled rect for nesting). **Ctrl+G** groups the selection. The context menu adds **Group Selected**, **Rename Group**, **Ungroup** and **Split Selected Primaries**.
- Ordering/grouping persists on the container in the `faceCtrlSorting` attribute through the shared `TreeViewOrderingManager` (renamed from `FaceCtrlSortingStore`, moved to `api/treeViewOrderingManager.py`; persisted attribute names unchanged so existing scenes keep working). New editor accessors `read/write_sorting_attribute`.
- **Alt+left-click** a group header expands/collapses every group; a plain click still toggles only the clicked group.

### Active Shapes

- New `ActiveShapesItemDelegate` for the read-only monitor list (`ActiveShapesListView`): suppresses the slider track, fill and type indicator, and uses a fixed value width so resizing doesn't stretch the value column.
- **Alt+left-click** a level header expands/collapses every level at once via `ShapesFilterProxyModel.set_all_levels_collapsed()` (the pinned **With Value** header is skipped).

### Sliders Drop Box

- New **Add Active** button (ADD icon) next to **Get Active**: it merges the currently active primaries into the box instead of replacing its contents. **Get Active** now uses the refresh icon. Both have clear tooltips (`_add_primary_drop_list_from_active`, shared `_active_primary_names`).
- **Drag-out removal** - dragging a selected row outside the box and releasing removes the selected entries, with a closed-hand cursor while dragging and a trash-bin cursor once outside. Value-scrub and lock-icon areas are excluded so slider scrubbing and icon clicks still work.
- **Drag-to-reorder** - dragging a selected row within the box now rearranges the entries (a blue insertion line shows the drop target); multi-selections move together and keep their relative order. The order is stored on the backing `PrimarySubsetProxyModel`, so it survives refreshes and system switches for the session, and is restored when rows are rebuilt. Releasing over empty space moves the selection to the end.

### Shapes / Split views

- **Shapes tree** - Alt+left-click any group row expands/collapses all groups.
- **Split Primary Group Assignments** - Alt+left-click a top-level group expands/collapses all groups; plain clicks are unchanged.

### Editor window

- **Workspace collapse/expand** - a collapse toggle button was added to the editor menu bar. In docked mode the released space goes to Maya's viewport (not the toolbox) by resizing the dock splitter/neighbors; it saves and restores window size, constraints and splitter state, works for floating and docked layouts, and handles dock/undock reparenting while collapsed. The menu bar is hidden while docked and collapsed.

### Mesh utilities

- **Copy Vtx Positions** / **Paste Vtx Positions** buttons added to the side toolbar (new `copy_vertices_icon.svg` / `paste_vertices_icon.svg`), wired to the existing `meshTools.copy_selected_mesh_vertex_position` / `paste_vertex_positions_to_selected_mesh`.

### Shape interchange (Alembic)

- Export and import shape sequences as **Alembic (.abc)**, including metadata (total shapes, shape list, unit time, sorting) stored under the new `shapesSequenceMetaData` attribute; editor menu entries were added. This replaces the previous `.ma`/`.mb` blendshape export.
- New helpers: `export_shapes_as_alembic`, `import_shapes_from_alembic`, `ingest_shapes_from_blendshape_node`, `import_shapes_from_blendshape_node`, `_connect_mesh_to_blendshape`, plus `ShapeImportCancelled` for clean progress-bar cancellation.

### Performance & internals

- `@timed` decorator for timing functions and `disable_viewport_update` to suspend viewport refreshes during heavy operations (`mayaUtils.py`), plus `_preserve_node_connections` context manager for safe temporary disconnections.
- Split-commit-shape optimization; `SplitSession.commit_pose` gained an `invert_shape` flag to invert the split deformation before baking.
- Removed the obsolete `api/mayaToNumpy_ref.py`.
- Shared UI refactors: `SliderIconClickMixin`, `ReorderableTreeWidgetMixin`, `OutsideRemovalDragMixin`, and `build_trash_cursor()`.

### Docs & tests

- Docs updated: `docs/api-editor-structure.md`, `docs/ui-structure.md`, `releases/WIKI.md`.
- New/expanded tests: `activeShapesUiUt.py`, `primaryDropBoxUiUt.py`, `treeViewOrderingManagerUt.py`, `workShapeExtractionOrderingUt.py`, `workShapesUiUt.py`, `tests/maya/test_editor_collapse.py`.

<details>
<summary>Full commit list (v1.6.5 → v1.7.0)</summary>

- bb0384e Added copy, paste vertices buttons to the side toolbar
- 32cd6e8 Add Alt+left-click expand/collapse-all for Active Shapes and split groups
- 8dad427 Added alt click to collapse expand shapes tree view groups
- c4bdf65 Alt + left click on the primary groups will collapse/expand all the groups
- b51e8ba ui: implement specialized ActiveShapesItemDelegate for read-only monitor list
- eee1ab7 feat: implement workspace collapse/expand functionality for Blue Steel editor
- f024bfd Enable drag-out removal in Sliders Drop Box
- ddc9ff7 Add 'Add Active' action to Sliders Drop Box
- 5367f85 version up
- 7427dd4 Add Auto Edit mode for work shapes
- 0fd2c46 Changed naming on extracted motion work shapes
- e5ae2fa Implement 'Combine Work Shapes' feature
- 9193bcf Added combined work shapes function added function to place the extracted motion axis workshape under the parent shape
- 5bd75c6 Added extract motion to functions to the workshapes context menu
- b33db0b First draft of the extract axis motion function
- 2ec691f Add Apply Weights work-shape action and support multi-shape clear
- 7905f99 Created static method _connect_mesh_to_blendshape
- a6f2e22 Added timed wrapper to check speed of functions
- 777954a feat: add Alembic shape interchange and improve batch performance
- fc51ed4 First pass on optimization of the split commit shapes
- 992d30b Renamed _group_propagated_work_shape to a more generic name _group_work_shapes
- 314a265 refactor: improve work shape propagation and logging
- 32317d5 Removed mayaToNumpy_ref.py
- 05dcc39 refactor: rename FaceCtrlSortingStore to TreeViewOrderingManager
- 2b30513 feat: hierarchical grouping/ordering for work shapes
- e2f29ba feat: implement hierarchical ordering and grouping for primary shapes
- ea1ec56 added data string for control attributes ordering and groups with methods to add the data
- 3ce613c Implement Alt+right-click to expand/collapse all drivers in WorkShapesListView
- af89836 Refactor 'Propagate to Active Shapes' to allow specific shape selection via a dialog
- 4af7c25 Added get active shapes function to editor.py
- 0f1f48d changed version

</details>
