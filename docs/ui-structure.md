# Blue Steel Editor UI — Structure Reference

This document describes the structure of the editor UI so a human (or a fresh
AI session) can understand where things live and intervene without re-reading
every source file.

Scope: the `blue_steel/ui/editor` package. The supporting `blue_steel/api`
layer is referenced by name only (see the dependency note in §1).

## Summary

- [§1 Architecture at a glance](#1-architecture-at-a-glance)
- [§2 Package map](#2-package-map)
- [§3 Module reference](#3-module-reference)
- [§4 Cross-cutting patterns](#4-cross-cutting-patterns)
- [§5 Quick "where to look" index](#5-quick-where-to-look-index)
- [§6 View inheritance and layout map](#6-view-inheritance-and-layout-map)

Key source files:

- [`views.py`](../releases/maya/BlueSteel/scripts/blue_steel/ui/editor/views.py) — views, drag & drop, keyboard nav
- [`delegates.py`](../releases/maya/BlueSteel/scripts/blue_steel/ui/editor/delegates.py) — row painting + slider drags
- [`models.py`](../releases/maya/BlueSteel/scripts/blue_steel/ui/editor/models.py) — Qt models/proxies
- [`editorUiMixin.py`](../releases/maya/BlueSteel/scripts/blue_steel/ui/editor/editorUiMixin.py) — window layout + signal wiring
- [`shapesFeatureMixin.py`](../releases/maya/BlueSteel/scripts/blue_steel/ui/editor/shapesFeatureMixin.py) — primaries/shapes/drop-box behavior
- [`mainWindow.py`](../releases/maya/BlueSteel/scripts/blue_steel/ui/editor/mainWindow.py) — `MainWindow` entry point

---

## 1. Architecture at a glance

The editor is a **dockable Qt window** (`MainWindow`) built from a set of
**feature mixins** over the classic Qt **Model/View** pattern:

```
MainWindow
├── MayaQWidgetDockableMixin        (Maya docking)
├── QMainWindow                     (Qt)
├── EditorUiMixin                   (builds the whole UI, wires signals)
├── SplitSettingsUiMixin            (Split tab UI + split settings logic)
├── EditorSessionMixin              (scene/tracker lifecycle, editor selection)
├── ShapesFeatureMixin              (shapes tree + primaries tree behavior)
├── WorkShapesFeatureMixin          (work-shapes panel behavior)
├── EditorOpsMixin                  (menu actions: add/remove/import/export…)
└── MainWindowMixin                 (cooperative super().__init__ terminator)
```

- **Models** (`models.py`) hold the shape data and expose Qt roles.
- **Views** (`views.py`) render lists/trees and handle mouse/drag/keyboard.
- **Delegates** (`delegates.py`) paint individual rows and own the slider
  drag math.
- **Widgets** (`widgets.py`) are standalone reusable Qt widgets (search bars,
  split trees, inline rename editor).
- **Controller layout** (`controllerLayoutWindow.py`) is a separate pop-up
  window for designing custom controller layouts.
- **Mixins** (`mainWindow.py` + `*Mixin.py`) are the controller layer: they
  translate UI events into calls on the `blue_steel.api` domain layer.

The **Sliders Drop Box** is a flat, drop-enabled `PrimaryTreeWidget` variant
(`PrimaryDropTreeWidget`). It reuses the primaries-tree slider interaction
(`SliderDragViewMixin` + `SliderItemDelegate`) and keeps
`PrimarySubsetProxyModel` only as the ordered backing name set that controls
which flat rows are visible and in what order. Rows can be dragged to
rearrange them (released inside) or removed (released outside).

### Data flow

```
user interaction
   → view (mouse/keyboard/drag)  [views.py]
   → delegate (hit-testing, drag math, signals)  [delegates.py]
   → model (roles/data)  [models.py]
   → mixin handler (_on_* / _handle_*)  [*Mixin.py]
   → blue_steel.api.editor.BlueSteelEditor  [api/editor.py]
   → Maya scene graph
```

The reverse direction (scene → UI) is driven by **trackers**
(`api/trackers.py`), which emit Qt signals on Maya attribute/plugin changes;
the mixins subscribe to those and refresh models/views.

### Dependency on `blue_steel.api` (by name only)

The UI imports these domain classes/functions and treats them as a black box:

| Symbol | Where it comes from | Role |
|---|---|---|
| `BlueSteelEditor` | `api/editor.py` | The domain object for one editor system (shapes, splits, weights, persistence). |
| `SplitSession` | `api/editor.py` | Helper for the split-shapes workflow. |
| `TreeViewOrderingManager` | `api/treeViewOrderingManager.py` | Ordered group/leaf tree persisted in a container attribute; drives both the Primaries panel (`faceCtrlSorting`) and the Work Shapes panel (`workShapeSorting`). |
| `BlueSteelEditorsTracker` | `api/trackers.py` | Tracks editor containers in the scene (add/remove/rename). |
| `BlendShapeNodeTracker` | `api/trackers.py` | Tracks one blendshape node's weights/targets. |
| `ControllerTracker` | `api/trackers.py` | Tracks a controller attribute group; with `track_keys=True` it also emits the key state of every animated channel (`keyStateChanged`) on frame changes, key/connection edits and any attribute write. Red means a key exists now AND its saved value matches the live value (`1e-6` relative/absolute tolerance). Dirty-channel checks are throttled to 16 ms; periodic polling compares curve names, ordered times and values. |
| `Container` | `api/container.py` | Maya container wrapper. |
| misc. util functions | `api/attrUtils.py`, `api/mayaUtils.py`, `api/shapeEditorUtils.py`, `api/logger.py`, `api/constants.py` | Low-level helpers (attributes, mesh points, undo, logging). |

---

## 2. Package map

All files live in `blue_steel/ui/editor/`.

| File | Purpose |
|---|---|
| `__init__.py` | Public entry: re-exports `MainWindow`, `show`, `get_maya_main_window`. |
| `constants.py` | Colors, MIME types, Qt role ids, type-group ordering. |
| `qt.py` | PySide2/PySide6 shim + small Qt helpers + cursor-safe `Splitter`. |
| `timeNav.py` | Pure previous/next keyframe time resolution (`step_key_time`) for the Primaries footer. |
| `models.py` | Qt item models and filter/sort proxy models; `PrimarySubsetProxyModel` is the drop-box name set. |
| `delegates.py` | Row painting + slider drag handling (`SliderItemDelegate`). |
| `views.py` | List/tree views, drag & drop, keyboard nav, icon hit-testing. |
| `widgets.py` | Reusable widgets (search bar, split trees, inline rename). |
| `controllerLayoutWindow.py` | Controller-layout designer window. |
| `mainWindow.py` | `MainWindow` class + `show()` entry point. |
| `mainWindowMixin.py` | Cooperative init base + shared decorators/utilities. |
| `shortcutMixin.py` | Single-key shortcut registry + application event-filter rules. |
| `editorUiMixin.py` | Builds the main window UI and connects signals. |
| `editorSessionMixin.py` | Trackers, editor selection, scene lifecycle. |
| `shapesFeatureMixin.py` | Shapes/primaries tree behavior and filters. |
| `splitSettingsUiMixin.py` | Split tab UI and split maps/groups/weights logic. |
| `workShapesFeatureMixin.py` | Work-shapes panel behavior. |
| `editorOpsMixin.py` | Menu-bar actions and import/export operations. |
| `importSplitDataDialog.py` | Split data import dialog (path, transfer method, payload). |
| `mirrorWeightsDialog.py` | Non-modal Split Map Editor mirror options dialog (action, axis, direction, falloff, mapping, tolerance, symmetry edge). |

---

## 3. Module reference

### `__init__.py`

Re-exports from `mainWindow.py`:

- `MainWindow` — the editor window class.
- `show()` — create/focus the singleton window.
- `get_maya_main_window()` — Maya's main window widget (re-exported from `qt.py`).

`__all__ = ["MainWindow", "show", "get_maya_main_window"]`.

---

### `constants.py`

**Constants**
- `SHAPE_CUSTOM_COLORS` — `dict[str, hex]` for the color filter row.
- `DROP_INDICATOR_COLOR` — accent hex shared by the self-painted drag/drop insertion indicators (`SplitGroupsTree`, `ReorderableTreeWidgetMixin`).
- `SHAPE_NAMES_MIME_TYPE`, `PRIMARY_TREE_MIME_TYPE`, `PRIMARY_ORDER_MIME_TYPE`, `SPLIT_MAP_MIME_TYPE` — drag & drop MIME types.
- `PRIMARY_TREE_NAME_ROLE`, `PRIMARY_TREE_FOLDER_ROLE`, `PRIMARY_TREE_SORT_VALUE_ROLE` — Qt user roles for the primaries tree.
- `TYPE_GROUP_ORDER` — ordering for shape-type groups in the Shapes tree.

**Functions**
- `shape_type_group_name(shape_type)` — maps a logical type (`PrimaryShape`, `InbetweenShape`, …) to a display group name.

---

### `qt.py`

PySide2/PySide6 import shim: it re-exports every Qt class the editor uses
(`QMainWindow`, `QListView`, `QTreeWidget`, `QPainter`, `Qt`, `Signal`, …),
choosing the correct binding at import time. Also defines a few helpers.

**Classes**
- `OptionRect` — lightweight stand-in for `QStyleOptionViewItem`; carries only `rect` and `fontMetrics`.
  - `__init__(rect=None, font_metrics=None)`
- `SplitterHandle(QSplitterHandle)` — splitter handle that resets the mouse cursor.
  - `enterEvent(event)` — clear/set cursor.
  - `leaveEvent(event)` — restore cursor.
- `Splitter(QSplitter)` — splitter using `SplitterHandle`.
  - `createHandle()` — returns a `SplitterHandle`.

**Functions**
- `get_maya_main_window()` — wrap and return Maya's main window as a `QWidget` (or `None`).
- `exec_menu(menu, global_pos)` — show a context `QMenu` at a global position.
- `exec_dialog(dialog)` — run a `QDialog` modally.
- `start_drag(drag, action)` — run a `QDrag`.
- `make_shape_name_mime(shape_names, mime_type)` — build `QMimeData` for a list of shape names.
- `color_swatch_icon(color_hex, size=14)` — build a small color-swatch `QIcon`.
- `shape_custom_color_to_qcolor(value)` — convert a hex string/None to `QColor`/None.

---

### `models.py`

Qt models. Roles used throughout are `Qt.UserRole + N` constants (see
`ShapeItemsModel` below).

**Functions**
- `normalized_search_terms(terms)` — normalize a search input into lowercase whitespace-separated tokens.

**Classes**

- `ShapeItemsModel(QAbstractListModel)` — the single source model of all shape rows (primaries, inbetweens, combos). Signal: `primaryValueCommitted(str, float)`.
  - Roles: `NameRole`, `TypeRole`, `ValueRole`, `MutedRole`, `LevelRole`, `PrimariesRole`, `EditableRole`, `IsHeaderRole`, `HeaderLevelRole`, `HeaderCollapsedRole`, `UpstreamRelatedRole`, `DownstreamRelatedRole`, `LockedRole`, `LockIconVisibleRole`, `ColorRole`.
  - `__init__(parent=None)`
  - `set_editor(editor)` — attach a `BlueSteelEditor`.
  - `rowCount(parent)` — row count.
  - `roleNames()` — role-name map.
  - `data(index, role)` — read a role value.
  - `setData(index, value, role)` — write a role value (handles rename).
  - `flags(index)` — item flags (editable, selectable…).
  - `rebuild_from_editor(editor)` — rebuild rows from the editor.
  - `set_related_shape_names(upstream, downstream)` — store related-shape names for the current selection.
  - `get_name(source_row)` — shape name for a row.
  - `set_shape_value_from_tracker(shape_name, value)` — update a value from a tracker callback.
  - `set_shape_muted_state_local(shape_name, muted)` — set muted locally.
  - `set_shape_locked_state_local(shape_name, locked)` — set locked locally.
  - `set_shape_color_local(shape_name, color)` — set custom color locally.
  - `refresh_locked_states_from_editor()` — re-read lock states from the editor.
  - `get_shape_value(shape_name)` — read current value.
  - `set_shape_value_by_name(shape_name, value)` — set value and emit change.
  - `refresh_values_from_editor()` — re-read all values; returns changed pairs.

- `PrimaryShapesProxyModel(QSortFilterProxyModel)` — filter/sort view of primary shapes.
  - `__init__(parent=None)`
  - `set_search_terms(terms)` / `set_search_text(text)` — search filter.
  - `filterAcceptsRow(source_row, source_parent)` — row filter predicate.

- `ShapesFilterProxyModel(QSortFilterProxyModel)` — the main shapes filter/sort: builds the grouped tree (headers, levels), applies search, color, active-only, and value-sort logic.
  - `__init__(parent=None)`
  - `setSourceModel(model)` — attach source and wire change handlers.
  - `_invalidate_level_count_cache(*args)` / `_on_source_data_changed(...)` — internal cache/data-change handling.
  - `_is_value_sort_mode()` — whether value sorting is active.
  - `is_with_value_shape(model, index)` — whether a row is a shape with a value.
  - `_with_value_header_source_index(model)` — header index for "with value" rows.
  - `_has_visible_with_value_shapes(model)` — whether such rows are visible.
  - `sort(column, order)` — custom sort.
  - `set_search_terms(terms)` / `set_search_text(text)`
  - `set_selected_primaries(primary_names)` — restrict to a primary subset.
  - `set_visible_names(shape_names)` — restrict to explicit names.
  - `set_active_only(active_only)` — active-only filter.
  - `set_color_filter(color_hexes, include_no_color=False)` — color filter.
  - `color_filter_active()` — whether a color filter is set.
  - `toggle_level_collapsed(level)` — collapse/expand a type level.
  - `set_all_levels_collapsed(collapsed)` — collapse/expand every level group at once (the pinned "With Value" header is skipped and stays expanded).
  - `_shape_row_matches_filters(model, index)` — filter predicate.
  - `_count_visible_shapes_for_level(model, level)` — count helper.
  - `filterAcceptsRow(source_row, source_parent)` — filter predicate.
  - `data(index, role)` — overrides header/group rendering.
  - `lessThan(left, right)` — sort comparator.

- `PrimarySubsetProxyModel(QSortFilterProxyModel)` — backing ordered selected-name set for the flat Sliders Drop Box tree. No longer set as a view model; `PrimaryDropTreeWidget` queries `selected_names()` and shows/hides flat rows accordingly. Names keep insertion order unless rearranged, so `selected_names()` is the drop-box display order (not alphabetical).
  - `__init__(parent=None)`
  - `clear_selected_names()` / `add_selected_names(names)` / `remove_selected_names(names)`
  - `selected_names()` — ordered list of selected names.
  - `reorder_selected_names(names, target, position)` — move a dragged block before/after `target` (or append for empty/`"root"`), keeping the block's relative order; returns whether the order changed.
  - `filterAcceptsRow(...)` / `lessThan(...)`

- `WorkShapeRoles` — Qt role ids shared by Work Shapes tree items and `WorkShapeItemDelegate` (`InEditModeRole`, `ConnectedRole`, `DriverConnectedRole`, `DriverNamesRole`, `MultiplyFactorRole`). `WorkShapeItemsModel` has been retired: the Work Shapes panel is now an item-based `QTreeWidget` (see `WorkShapesListView`).

---

### `delegates.py`

Row painting and slider-drag logic.

**Classes**

- `_DragEventFilter(QObject)` — application-wide event filter active during a slider drag; forwards mouse moves/releases to the delegate so dragging continues even when the cursor leaves the view.
  - `__init__(delegate)`
  - `eventFilter(watched, event)` — route events to `delegate.external_drag_*`.

- `SliderItemDelegate(QStyledItemDelegate)` — paints a shape row (name, value bar, mute/lock/connected-mesh/work-edit icons) and owns the value drag interaction.
  - Signals: `valueDragStarted()`, `valueDragEnded()`, `valueDragDelta(float)`, `valueDragSelectionContext(bool)`, `muteToggleRequested(str, bool)`, `lockToggleRequested(str, bool)`, `connectedMeshRequested(str)`, `workEditModeToggleRequested(str, bool)`, `applySelectedWorkShapesRequested(list)`.
  - `_is_primary_tree_view()` — detect which view kind this delegate serves.
  - `_slider_value_edit_enabled()` — whether the hosting view opted into slider double-click value editing (`_enable_slider_value_edit`); always `False` for read-only views (`_sliders_read_only`).
  - `_allows_value_editor_without_view_opt_in()` — override hook for delegates with their own numeric field.
  - `value_rect_for(index, option)` — slider/value rectangle used by the views for double-click hit-testing.
  - `sizeHint(option, index)`
  - `__init__(parent=None)`
  - `_open_drag_undo_chunk()` / `_close_drag_undo_chunk()` — wrap a drag in one undo chunk.
  - `set_name_column_width(width)` / `value_column_width()` / `_value_text_width(option)`
  - `_area_rects(option, index)` — layout rectangles (name/value/icon areas).
  - `_tree_row_indent(index)` — per-level indent; the primaries and Work Shapes trees use `PRIMARY_TREE_INDENT` (16px) while the shapes tree uses `TREE_INDENT` (6px).
  - `folder_disclosure_rect(option, index)` — the delegate-painted group chevron rectangle (null for leaves/views that keep the native branch). Shared by the header painter and view hit-testing.
  - `_connected_mesh_icon_rect(option, index)` / `_mute_icon_rect(...)` / `_edit_mode_icon_rect(...)` / `_lock_icon_rect(...)` — icon hit rectangles.
  - `_is_lock_icon_visible(index)` / `_shows_mute_icon(index)` / `_is_work_edit_mode_icon_visible(index)` / `_panel_reserved_icon_slots()` / `_reserved_icon_slots(index)` — visibility helpers.
  - `_apply_selected_icon_rect(option, index)` / `_is_apply_selected_icon_visible(index)` / `_is_apply_selected_icon_enabled(index)` — the per-row **Apply Selected** button (`APPLY_SELECTED_ICON`, desaturated `APPLY_SELECTED_DISABLED_ICON` when disabled); it is only enabled when the row has connected driver shapes, and the Work Shapes delegate reserves two trailing icon slots (`_trailing_icon_slots`) so the driver disclosure never overlaps it.
  - `_draw_icon_pixmap(painter, icon_rect, icon)`
  - `_key_state(index)` — asks the hosting view's `key_state_provider` for the row's `"keyed"`/`"animated"` state (no model role, so a frame change is one `viewport().update()` instead of a `dataChanged` for every row).
  - `paint(painter, option, index)` — main paint routine. After the value track it draws the keyframe cue bar (`KEY_CUE_WIDTH` wide) at the row's left slot: light red (`KEY_CUE_ANIMATED_COLOR`) for an animated channel without a key on the current frame, red (`KEY_CUE_KEYED_COLOR`) when the frame is on a key; a shape-type indicator shifts the cue right so a combo row shows both.
  - `createEditor(parent, option, index)` / `setEditorData(...)` / `setModelData(...)` / `updateEditorGeometry(...)` — inline editing. `createEditor` only builds an editor when the row is editable and the view opted in (or the delegate allows editing without the opt-in).
  - `editorEvent(event, model, option, index)` — handle icon clicks within rows; a double-click on the value rect of an opted-in view enters "value set mode" and other double-clicks fall through so the view pose/rename handlers still run.
  - `_set_drag_value_from_pos(model, x_pos)` — map a pointer x to a value.
  - `_resolve_drag_targets(index)` — decide which shapes move together (linked/selection).
  - `_start_drag(model, index, event_pos, value_rect)` — begin a drag.
  - `_end_drag(model, x_pos)` — finish a drag.
  - `_install_drag_event_filter()` / `_remove_drag_event_filter()` — manage `_DragEventFilter`.
  - `viewport_x_from_global(global_pos)` — global → viewport x.
  - `is_drag_active()`
  - `external_drag_move(x_pos)` / `external_drag_end(x_pos)` / `external_drag_start(model, index, event_pos, item_rect)` — the "external drag" API used by the views.
  - `editorEvent(event, model, option, index)` — handle icon clicks within rows.

- `WorkShapeItemDelegate(SliderItemDelegate)` — Work Shapes rows: keeps one model index per work shape with a collapsible driver section.
  - Signals: `workShapeMultiplyFactorChanged(str, float)` — emitted when the row's multiply-factor field is scrubbed or typed and committed.
  - `_trailing_icon_slots(index)` returns `2` so the edit-mode and **Apply Selected** buttons both fit; `disclosure_rect(...)` is clamped against the leftmost trailing icon at narrow widths.
  - `_parent_option(option, index)` / `parent_rect(option, index)` — map a child driver band back to the parent row option; `driver_at_pos(...)` / `sizeHint(...)` / `_area_rects(...)` account for the painted driver rows.
  - `multiply_factor_rect(option, index)` — the right-aligned multiply-factor float field (`MULTIPLY_FIELD_WIDTH` × `MULTIPLY_FIELD_HEIGHT`) immediately left of the trailing commit/edit icons in the parent band; null on folders. `_area_rects` shrinks the name rect so it never overlaps. `_multiply_factor_value(index)` reads the cached `MultiplyFactorRole` (default `1.0`, clamped non-negative).
  - `_paint_multiply_factor_field(painter, option, index)` — paints the field chrome and the `f"{factor:.3f}"` text (3 decimals, unbounded above).
  - `external_drag_start(...)` / `external_drag_move(...)` / `external_drag_end(...)` / `is_drag_active()` — pressing inside the field starts a factor scrub (`MULTIPLY_DRAG_UNITS_PER_PIXEL` units per pixel, clamped at `0.0`) instead of the slider drag; `_commit_factor_value(index, factor)` writes `MultiplyFactorRole` and emits `workShapeMultiplyFactorChanged` without touching `ValueRole`.
  - `begin_multiply_factor_edit(index)` + `createEditor` / `setEditorData` / `setModelData` / `updateEditorGeometry` — double-clicking the field opens an inline right-aligned `QLineEdit` (`QDoubleValidator(0.0, 1e9, 4)`, tagged via the `_blue_steel_edit_field` property) positioned in `multiply_factor_rect` and committing through the same signal; non-negative clamp, no upper clamp.

- `SplitMapWeightSliderDelegate(SliderItemDelegate)` — variant for split-map weight rows.
  - `sizeHint(...)`, `_row_rects(...)`, `_area_rects(...)`, `paint(...)`, `editorEvent(...)`, `updateEditorGeometry(...)`, `_shows_mute_icon(...)`, `_panel_reserved_icon_slots()`.
  - Overrides `_allows_value_editor_without_view_opt_in()` so its dedicated numeric field keeps editing even though `SplitMapWeightsList` does not opt into slider editing.

---

### `views.py`

Views and drag/keyboard behavior.

**Functions**
- `_is_slider_delegate(delegate)` — duck-type check for the slider-drag API (reload-safe, avoids `isinstance`).
- `add_primary_key_actions(menu, callback)` — appends **Add Key**, **Remove Key**, **Remove All Keys** and **Break Connections** to a context menu and returns the action→id map; used by the Sliders Drop Box views (`PrimaryDropListView.set_key_actions_callback` / `PrimaryDropTreeWidget.set_key_actions_callback`).

**Classes**

- `SliderDragViewMixin` — shared mouse handling for slider-style views. Cooperates with `SliderItemDelegate.external_drag_*`.
  - `_slider_delegate()` — return the delegate (handles list vs tree column delegates).
  - `_sliders_read_only` — class default `False`; set `True` on a view to make its sliders display-only (no value scrubbing). Icon clicks and name selection/drag still work.
  - `_resolve_icon_click(event_pos)` — map a click to an icon action (default `None`).
  - `_emit_icon_click(payload)` — emit the resolved icon action.
  - `mousePressEvent(event)` / `mouseMoveEvent(event)` / `mouseReleaseEvent(event)` / `mouseDoubleClickEvent(event)` — icon clicks + delegate drag forwarding. `mousePressEvent` skips `external_drag_start` when `_sliders_read_only` is set. `mouseDoubleClickEvent` also enters "value set mode" (opens the numeric editor via `view.edit(index)`) when a view that sets `_enable_slider_value_edit` receives a double-click inside the slider value rect, consuming the event so pose/rename handlers do not fire.

Views that participate in slider double-click value editing set `_enable_slider_value_edit = True` and `setEditTriggers(NoEditTriggers)`: `PrimaryTreeWidget` (and its `PrimaryDropTreeWidget` subclass / Sliders Drop Box), `ShapeTreeWidget`, `WorkShapesListView`, and `SplitPrimaryAssignmentsView`.

The Active Shapes panel (`active_shapes_view`) sets `_sliders_read_only = True`: its sliders display values and follow scene updates but cannot be scrubbed or value-edited. `_enable_slider_value_edit` is not set there, and a read-only view also forces the delegate's `_slider_value_edit_enabled()` to `False`.

- `PrimaryDropTreeWidget(PrimaryTreeWidget)` — flat, drop-enabled primaries tree used by the Sliders Drop Box. `_flat_mode = True`; inherits slider drag and keyboard navigation from `PrimaryTreeWidget`/`SliderDragViewMixin`. Its custom drag gesture doubles as an in-view reorder: releasing inside the box emits `primaryMoveRequested(names, target, position)` (the inherited signal), drawing the shared `ReorderableTreeWidgetMixin` insertion indicator while dragging. Releasing over a Work Shape connects the dragged sliders as that work shape's drivers (the sliders stay in the box and the cursor becomes a copy cursor); releasing anywhere else still requests removal. The window supplies the receiver lookup and connection handler through `set_driver_drop_resolver` / `set_driver_drop_callback`.
  - `__init__(drop_callback, remove_callback=None, parent=None)`
  - `_selected_shape_names()`
  - `set_driver_drop_resolver(resolver)` / `set_driver_drop_callback(callback)` — wire the Work Shapes receiver lookup and the driver-connection handler.
  - `_driver_drop_receiver(global_pos)` / `_set_driver_hover(over_driver)` — resolve a Work Shape receiver under the pointer and swap the drag cursor.
  - `_in_view_drop_target(global_pos)` — `(target_name, position)` for a pointer inside the view (`"root"` over empty space).
  - `_move_removal_drag(global_pos)` / `_cancel_removal_drag()` / `_finish_removal_drag(global_pos)` — reorder when released inside, connect drivers when released over a Work Shape, remove when released outside, and clear the indicator on cancel.
  - `_show_context_menu(pos)`
  - `_shape_names_from_mime(mime_data)`
  - `_can_accept_drop(mime_data)`
  - `dragEnterEvent(event)` / `dragMoveEvent(event)` / `dropEvent(event)`

- *(Legacy)* `PrimaryDropListView(SliderDragViewMixin, QListView)` — superseded by `PrimaryDropTreeWidget`; remains in `views.py` but is no longer referenced by the UI.

- `SplitMapWeightsList(SliderDragViewMixin, QListWidget)` — weight list for split maps (delegate-driven drag only).

- `SliderIconClickMixin` — icon hit-testing shared by slider-style list and tree views. Resolves connected-mesh / mute / lock / work edit-mode clicks.
  - `_resolve_mute_icon_click(event_pos)` / `_resolve_connected_mesh_icon_click(event_pos)` / `_resolve_lock_icon_click(event_pos)` / `_resolve_work_edit_mode_icon_click(event_pos)` / `_resolve_apply_selected_work_shapes_icon_click(event_pos)` / `_resolve_icon_click(event_pos)` — the apply-selected hit test resolves every selected work-shape row when the clicked row is selected, otherwise only the clicked row, and returns `(delegate.applySelectedWorkShapesRequested, shape_names)`.

- `ReorderableTreeWidgetMixin` — internal drag-reorder/group behavior shared by orderable trees (`PrimaryTreeWidget`, `WorkShapesListView`). Subclasses emit their own move/group signals.
  - `_init_internal_reorder()` / `_selected_order_names()` / `startDrag(supportedActions)`
  - `_internal_drop_target(pos)` / `_emit_move_requested(names, target, position)` / `_emit_group_requested()`
  - `dragEnterEvent` / `dragMoveEvent` / `dragLeaveEvent` / `dropEvent` / `paintEvent` / `_handle_group_shortcut(event)`

- `SliderListView(SliderIconClickMixin, SliderDragViewMixin, QListView)` — generic slider-style list view.
  - `__init__(parent=None)`
  - `_selected_draggable_shape_names()`
  - `startDrag(supportedActions)` — begin a name drag.

- `ActiveShapesListView(SliderListView)` — the read-only Active Shapes list.
  - Signal: `allGroupsToggleRequested(bool)` — emitted with the target *expanded* state when Alt+left-clicking a group header.
  - `mousePressEvent` / `mouseReleaseEvent` handle **Alt+left-click** on any group (Level) header: the emitted state mirrors the clicked header (collapsed header -> expand all), and the press/release pair is consumed so Qt does not also emit `clicked` (which the window turns into a single-level toggle). Plain clicks are unchanged.

- `WorkShapesListView(ReorderableTreeWidgetMixin, SliderIconClickMixin, SliderDragViewMixin, QTreeWidget)` — item-based Work Shapes tree.
  - Signals: `driverPoseRequested(str)`, `driverRemovalRequested(str, str)`, `workShapeMoveRequested(object, str, str)`, `groupRequested()`, `renameGroupRequested(object)`, `ungroupRequested()`.
  - `__init__(...)`
  - `_shape_names_from_mime(mime_data)` / `_receiver_name_at_pos(pos)` / `driver_drop_receiver_at(global_pos)` — the last maps a global pointer to the leaf receiver under it (groups, headers and driver rows return `None`), used by the Sliders Drop Box drag.
  - `dragEnterEvent` / `dragMoveEvent` / `dropEvent` — internal reorder first, then external shape-name drops (driver connections).
  - `_show_context_menu(pos)` — leaf actions plus Group / Rename Group / Ungroup.
  - `__init__(...)` hides the native Qt branch indicator and sets the folder icon size, so the delegate-painted chevron is the only disclosure control and nested rows indent by `PRIMARY_TREE_INDENT` like the Primaries tree.
  - Driver/folder painted-child helpers: `_work_shape_hit` (also returns `"folder_disclosure"` so a single left-click on the custom group triangle toggles it), `drivers_expanded`, `_toggle_drivers`, `_set_all_drivers_expanded`, `_sync_driver_expansion`.
  - `_begin_multiply_factor_edit(pos)` — routes a double-click inside a work-shape's multiply-factor field to the delegate's inline factor editor (consumed before the driver/pose/rename handlers).
  - `mousePressEvent` / `mouseDoubleClickEvent` consume the `"folder_disclosure"` part; `mouseDoubleClickEvent` does not fall through to Qt's default toggle.

- `ShapeTreeWidget(SliderDragViewMixin, QTreeWidget)` — the Shapes tree.
  - Signals: `toggleUpstreamFilterRequested()`, `pageNavigationPoseRequested(str)`.
  - `_resolve_icon_click(event_pos)`
  - `_selected_draggable_shape_names()`
  - `_next_selectable_item(start_item, direction)` / `_move_to_next_selectable_item(direction)`
  - `_set_all_groups_expanded(expanded)` — applies one expansion state to every `IsHeaderRole` group row (both level headers and nested type groups).
  - `mousePressEvent` / `mouseReleaseEvent` handle **Alt+left-click** on any group row: the clicked group's current expansion picks the target state and `_set_all_groups_expanded` applies it to every group; the press/release pair is consumed so Qt does not also emit `itemClicked` (which the window turns into a single-group toggle). A plain left-click is unchanged.
  - `startDrag(supportedActions)` / `keyPressEvent(event)`

- `PrimaryTreeWidget(SliderDragViewMixin, QTreeWidget)` — the Primaries tree.
  - Signals: `pageNavigationPoseRequested(str)`, `primaryMoveRequested(object, str, str)`, `groupRequested()`.
  - `_resolve_icon_click(event_pos)`, `_selected_draggable_shape_names()`, `_selected_order_names()`, `_next_selectable_item(...)`, `_move_to_next_selectable_item(...)`, `_set_all_groups_expanded(expanded)`, `startDrag(...)`, `_item_name(item)`, `keyPressEvent(...)`.
  - `mousePressEvent` / `mouseReleaseEvent` handle **Alt+left-click** on any group row: the clicked group's current expansion picks the target state and `_set_all_groups_expanded` applies it to every group; the press/release pair is consumed so Qt does not also emit `itemClicked` (which the window turns into a single-group toggle). A plain left-click is unchanged.
  - Internal drag & drop reorders/reparents primaries and groups (groups are draggable and drop targets) and emits `primaryMoveRequested(names, target, position)`; `Ctrl+G` emits `groupRequested()`. The drop zone is resolved from the cursor position within the row: a group's middle band nests, its top/bottom edges reorder as siblings, and empty viewport space targets the root (`position == "root"`). A self-drawn indicator (line for reorder, filled rect for nesting) is painted in `paintEvent`. The owning window persists the change and rebuilds. External drops are ignored (`_enable_internal_reorder` toggles this off in `PrimaryDropTreeWidget`).

- `PrimaryTreeItem(QTreeWidgetItem)` — primaries tree item with custom ordering.
  - `__lt__(other)` — sort by name/folder/value.

- `SplitPrimaryAssignmentsView(SliderDragViewMixin, QTreeWidget)` — split primary → group assignment tree.
  - Signal: `assignmentChanged(str, object)`.
  - `__init__(parent=None)`
  - `_update_group_icon(item)`
  - `set_source_model(source_model)` / `primary_names()`
  - `set_assignments(group_names, assignments)`
  - `sync_source_data(top_left, bottom_right, roles)`
  - `set_search_terms(terms)` / `set_search_text(text)`
  - `startDrag(supported_actions)`
  - `_set_all_groups_expanded(expanded)` — applies one expansion state to every top-level group row.
  - `_drop_group_name(pos)`
  - `dragEnterEvent` / `dragMoveEvent` / `dropEvent` / `mousePressEvent`
  - Alt+left-clicking a group row expands/collapses every group; a plain click still toggles only the clicked group.
  - Double-clicking a child primary's name sets that shape to its pose (handled by `_on_split_primaries_item_double_clicked`); double-clicking the slider bar opens the numeric value editor.

---

### `widgets.py`

Standalone reusable widgets.

**Classes**

- `TokenSearchBar(QWidget)` — search box that tokenizes text and shows removable chips. Signal: `searchChanged(object)`.
  - `__init__(placeholder="", parent=None)`
  - `setPlaceholderText(text)` / `text()` / `terms()` / `setText(text)` / `clear()`
  - `_commit_editor_text()` / `_remove_token(token, emit=True)` / `_emit_search_changed(*args)`

- `SplitMapsTree(QTreeWidget)` — list of split maps. Signal: `currentMapChanged(str)`.
  - `__init__(parent=None)`
  - `set_maps(maps)` — populate.
  - `map_name(item=None)` / `map_items()` / `find_map(map_name)`
  - `_on_current_item_changed(current, previous)`
  - `startDrag(supported_actions)`

- `SplitMapStatusDelegate(QStyledItemDelegate)` — paints a status column for split maps.
  - `paint(painter, option, index)`

- `SplitGroupsTree(QTreeWidget)` — tree of split groups → maps. Signals: `mapSelected(str)`, `mapsChanged(dict)`, `mapDraggedOut(str, str)`, `groupSelected(str)`.
  - `__init__(parent=None)` — the built-in Qt drop indicator is disabled (`setDropIndicatorShown(False)`) because drag & drop is fully custom; `paintEvent` previews the drop instead.
  - `set_groups(split_groups, selected_group="")`
  - `selected_group_name()` / `select_group(group_name)`
  - `_group_name(item)` / `_map_names(group_item)` / `groups()`
  - `_on_current_item_changed(current, previous)`
  - `_event_position(event)` / `_dragged_map_name(event)` (staticmethods)
  - `_drop_target_at(pos)` — resolves `(group_item, insert_index)`; a map row's top/bottom half inserts before/after it, a group header appends at the end of that group. Shared by the preview and `dropEvent`, so the painted line always matches the drop.
  - `_is_valid_drop(event, group_item, insert_index)` — rejects unknown payloads, a map already in another group, and no-op internal moves (dropping a map back onto its own slot).
  - `_set_drop_target(target)` / `_clear_drop_indicator()` / `_insertion_line_rect(group_item, insert_index)` — indicator state and its geometry.
  - `dragEnterEvent` / `dragMoveEvent` / `dragLeaveEvent` / `dropEvent` / `startDrag`
  - `paintEvent(event)` — draws the preview: a 3 px accent line (with a small end cap) at the resolved insertion boundary, or a highlighted group row when the map is appended to a collapsed/empty group whose children are not visible.

- `InlineWorkshapeRenameEditor(QLineEdit)` — inline rename field. Signals: `submitted()`, `canceled()`.
  - `keyPressEvent(event)` / `focusOutEvent(event)`

---

### `controllerLayoutWindow.py`

A separate pop-up window for designing custom controller layouts (sliders/quads
on a canvas, bound to Maya attributes).

**Classes**

- `DraggablePaletteButton(QPushButton)` — palette button that starts a drag to add a controller.
  - `__init__(label, controller_type, parent=None)` / `mouseMoveEvent(event)`

- `DraggableAttributeList(QListWidget)` — list of attributes that can be dragged onto controller zones.
  - `__init__(parent=None)` / `mousePressEvent` / `mouseMoveEvent` / `mouseReleaseEvent`

- `AttributePopupButton(QPushButton)` — button that opens an attribute picker popup. Signal: `currentTextChanged(str)`.
  - `__init__`, `set_options(items)`, `currentText()`, `setCurrentText(text)`, `_refresh_button_text()`, `_show_popup()`

- `CanvasControllerWidget(QFrame)` — base class for a controller drawn on the canvas. Signals: `selected(object, bool)`, `changed()`, `zoneSelected(str)`.
  - `__init__(canvas, controller_type, parent=None)`
  - `is_interacting()` / `set_selected(state)` / `set_edit_mode(state)`
  - `to_dict()` / `load_dict(data)`
  - `_corner_rect(corner)` / `_resolve_handle(pos)` / `_clamp_to_canvas(rect)`
  - `_paint_overlay(painter)` / `_drop_zone_rects()` / `_drop_zone_title(zone)` / `_zone_attribute(zone)` / `_set_zone_attribute(zone, attr_name)` / `_drop_zone_label_vertical(zone)` / `_drop_zone_for_pos(pos)` / `_paint_drop_zones(painter)`
  - `_label_text()` / `_draw_fitted_text(...)` / `_format_attr_display(...)` / `_paint_label(...)`
  - `_interaction_press(pos)` / `_interaction_move(pos)` / `_interaction_release(pos)`
  - `mousePressEvent` / `keyPressEvent` / `mouseMoveEvent` / `mouseReleaseEvent` / `dragEnterEvent` / `dragMoveEvent` / `dragLeaveEvent` / `dropEvent`

- `SliderControllerWidget(CanvasControllerWidget)` — a slider controller.
  - `__init__(canvas, orientation, parent=None)`
  - `to_dict()` / `load_dict(data)` / `set_value(value, emit=True)`
  - `_label_text()` / `_interaction_press` / `_interaction_move` / `_interaction_release`
  - `_drop_zone_rects()` / `_drop_zone_title(zone)` / `_drop_zone_label_vertical(zone)` / `_zone_attribute(zone)` / `_set_zone_attribute(...)`
  - `paintEvent(event)`

- `QuadControllerWidget(CanvasControllerWidget)` — a 2-axis quad controller.
  - `__init__(canvas, parent=None)` / `to_dict()` / `load_dict(data)` / `set_xy(x, y, emit=True)`
  - `_label_text()` / `_interaction_press` / `_interaction_move`
  - `_drop_zone_rects()` / `_drop_zone_title(zone)` / `_drop_zone_label_vertical(zone)` / `_zone_attribute(zone)` / `_set_zone_attribute(...)`
  - `paintEvent(event)`

- `ControllerCanvas(QWidget)` — the canvas that hosts and manipulates controllers. Signals: `controllerSelected(object)`, `controllerChanged()`, `zoneAttributeSelected(str)`.
  - `__init__(parent=None)`
  - `set_snap_enabled(state)` / `snap_rect(rect)`
  - `set_edit_mode(state)`
  - `selected_controller()` / `selected_controllers()` / `last_changed_controller()` / `controllers()`
  - `frame_all_controllers(padding=20)` / `clear_controllers()` / `remove_selected_controllers()`
  - `_set_selected(controller, additive=False)`
  - `_store_edit_start_geometries(initiator)` / `_apply_edit_move_delta(initiator, delta)`
  - `_store_interaction_snapshots()` / `_propagate_interaction_delta(initiator)`
  - `_on_controller_selected(...)` / `_on_controller_changed()` / `_on_zone_selected(attr_name)`
  - `add_controller(controller_type, pos=None)`
  - `serialize()` / `deserialize(items)`
  - `dragEnterEvent` / `dragMoveEvent` / `dropEvent` / `mousePressEvent` / `keyPressEvent` / `paintEvent`

- `ControllerLayoutWindow(QWidget)` — the designer window that ties palette, canvas, and settings together.
  - `__init__(...)` — builds the whole window.
  - `_set_status(text)` / `_current_editor()` / `set_current_editor(editor)`
  - `_controller_attr_names()` / `_populate_combo_with_attrs(...)` / `_populate_attr_combos()` / `_populate_primary_attr_list(attrs)` / `_filter_primary_attr_list(text)` / `_select_primary_attr_in_list(attr_name)`
  - `_on_zone_attribute_selected(attr_name)` / `_on_edit_toggled(checked)`
  - `_on_controller_selected(controller)` / `_refresh_settings_panel_from_selected()`
  - `_on_slider_ui_changed(value)` / `_on_quad_ui_changed(value)`
  - `_plug_for_attr(attr_name)` / `_set_attr_value(attr_name, value)` / `_get_attr_value(attr_name)`
  - `_apply_controller_to_attrs(controller)` / `_refresh_controller_values_from_attrs()` / `_bound_attr_names()`
  - `_kill_script_jobs()` / `_on_external_attr_changed()` / `_rebuild_attr_script_jobs()` — one attribute-only `ControllerTracker` per window plus one time-change job (when available), replacing per-binding jobs. Both queue a non-restarting 16 ms value-refresh timer. A bounded 250 ms poll covers missed evaluation events. Each pass caches shared binding reads and skips unchanged/interacting widgets; drag moves no longer rebuild callbacks or scan the hidden settings list.
  - `_serialized_layout()` / `_persist_layout_to_container()` / `_load_layout_from_editor()`
  - `_save_layout_to_file()` / `_load_layout_from_file()`
  - `_on_cancel_edit()` / `_on_canvas_changed()` / `_frame_all_controllers_on_open()`
  - `showEvent(event)` / `hideEvent(event)` / `closeEvent(event)` — stop tracking/timers when hidden or closed, and restore them on reopen.

---

### `mainWindow.py`

The main editor window and entry point.

**Classes**
- `MainWindow(MayaQWidgetDockableMixin, QMainWindow, EditorUiMixin, EditorShortcutMixin, SplitSettingsUiMixin, EditorSessionMixin, ShapesFeatureMixin, WorkShapesFeatureMixin, EditorOpsMixin)` — the dockable editor.
  - `__init__(parent=None, version=None)` — calls `super().__init__(parent)` then initializes all editor state, models, proxies, and builds the UI.
  - `eventFilter(watched, event)` — application-level filter that claims the registered single-key shortcuts (see `shortcutMixin.py`). Declared on `MainWindow` itself because Qt's base classes precede the feature mixins in the MRO, so a mixin-only `eventFilter` would be shadowed.
  - `_setup_shortcuts()` — registers **S** → `_key_current_editor_face_ctrl` and installs the shortcut filter.
  - `show(*args, **kwargs)` — show the window, re-install the shortcut filter (a retained dock reuses the widget after a shutdown removed it) and sync the dock toggle button.
  - `_set_status(message, *, warning=False, error=False)` — set the status bar text/color.

**Functions**
- `show() -> MainWindow` — return the existing singleton window or create it (parented to Maya's main window). This is the entry point used by `blue_steel.show()`.

---

### `timeNav.py`

Pure timeline navigation used by the Primaries footer. No Qt or Maya imports, so it is unit tested headlessly (`unittest/keyNavigationUiUt.py`).

**Functions**
- `step_key_time(key_times, current_time, direction=1)` — the neighbouring key time: forward takes the first key strictly after the current frame (the smallest key when past the last one), backward the last key strictly before it (the largest key when before the first), so navigation wraps at both ends. Returns `None` for an empty sequence; a single key resolves to itself so the caller can report that nothing moved. Sorting/de-duplication happen inside, and a `TIME_TOLERANCE` of `1e-6` keeps sub-frame keys stable.
- `TIME_TOLERANCE` — the frame comparison tolerance.

---

### `mainWindowMixin.py`

Shared base and utilities for all feature mixins.

**Classes**
- `MainWindowMixin` — cooperative `super().__init__` terminator (see §4).
  - `__init__(*args, **kwargs)` — swallows leftover constructor args and calls `super().__init__()`.

**Functions**
- `requires_editor(func)` — decorator: if `self.current_editor` is None, show a warning status and return `None` instead of running the handler.
- `pause_active_trackers(func)` — decorator: wrap a mutation with `_stop_active_blendshape_trackers()` / `_start_active_blendshape_trackers()`.
- `target_shape_names(shape_name, selected_names)` — resolve the ordered name list a multi-select handler should act on.

---

### `shortcutMixin.py`

`EditorShortcutMixin(MainWindowMixin)` — claims single-key shortcuts while the
editor window holds the focus. The window installs itself as an *application*
event filter, so the key is seen before Maya's own hotkeys and before the focus
widget's type-ahead/search handling.

**Classes**
- `EditorShortcutMixin(MainWindowMixin)`.
  - `set_shortcut_handler(key, handler)` / `clear_shortcut_handlers()` — per-instance Qt key code → callback registry (created lazily in the instance `__dict__`, because the mixins never get to run `__init__`).
  - `install_shortcut_filter()` / `dispose_shortcut_filter()` — idempotent application filter registration; `show()` re-installs it after a close disposed it.
  - `_handle_editor_shortcut_event(event)` — the decision: only `KeyPress`/`ShortcutOverride` for a registered key, no Ctrl/Alt/Shift/Meta, no auto-repeat, focus inside this window, focus not a text-entry widget. `ShortcutOverride` is accepted without running the handler (keeps Maya's key), the handler runs once on the following `KeyPress`, and its exceptions are reported through `_set_status(..., error=True)`.
  - `_focus_is_in_editor(widget)` — `widget is self or self.isAncestorOf(widget)`: docked and floating content count, Maya's viewport and unrelated top-level windows do not.
  - `_is_text_entry_widget(widget)` — line edits (including the internal line edit of an editable combo box), spin boxes and multi-line editors keep every printable key.

**Constants**
- `BLOCKING_MODIFIERS`, `TEXT_ENTRY_CLASSES`, `TEXT_ENTRY_CLASS_NAMES` — the modifier mask and widget checks used by the rules above.

---

### `editorUiMixin.py`

`EditorUiMixin(MainWindowMixin)` — builds and lays out the main window UI and wires up signals.

- `_allow_horizontal_collapse(widget)` — let a widget shrink horizontally.
- `_compact_layout(layout, *, margin=0)` — tighten a layout's margins/spacing.
- `_prepare_toolbar_button(button, *, height=24)` — style a toolbar button.
- `_create_work_tool_button(label, icon)` — create a work-shapes tool button.
- `_set_dock_button_state(docked)` — update the dock/undock button.
- `_dock_to_maya_panel()` — dock the window into a Maya panel.
- `_toggle_docking()` — toggle docked state.
- `_build_ui()` — build the entire window (tabs, panels, toolbars, splitters). Creates `PrimaryDropTreeWidget` for the Sliders Drop Box and installs `SliderItemDelegate` via `setItemDelegateForColumn(0, ...)`. The Primaries footer holds an icon-only row (**Previous Keyframe** / **Select Controller** / **Zero All** / **Next Keyframe**, via `_create_footer_button`) above the `Items: N` label; the four buttons share the available width equally (stretch factor 1 each) and grow/shrink with the panel, while their height stays at 26px. Select Controller and Zero All no longer live in the tools panel's *Editor* section.
- `showEvent(event)` — first-show hook.
- `_schedule_initial_splitter_layout()` / `_apply_initial_splitter_layout()` — set initial splitter sizes.
- `_apply_primaries_branch_icons()` — apply folder/branch icons.
- `_is_primary_tree_folder_item(item)` / `_update_primary_tree_folder_icon(item)`
- `_on_primaries_item_expanded(item)` / `_on_primaries_item_collapsed(item)` / `_on_primaries_item_clicked(item, column)` / `_on_primaries_item_double_clicked(item, column)`
- `_show_primaries_context_menu(pos)` — leaf menus carry **Add Key**, **Remove Key**, **Remove All Keys** and **Break Connections** between *Split Selected Primaries* and *Delete*, wired to the `_on_primary_*` handlers.
- `_on_add_inbetween_requested(primary_name)`
- `_begin_inline_primary_rename(item)` / `_cancel_inline_primary_rename()` / `_commit_inline_primary_rename()`
- `_build_tools_panel(parent_layout)`
- `_create_tool_button(label, icon=None, *, track_enabled=True)`
- `_create_footer_button(label, icon, tooltip)` — icon-only button for a panel footer row: constant 26px height, horizontal `QSizePolicy.Expanding` with a 24px floor, so the row stretches with the panel width; registered in `tool_buttons` (so it follows the editor enabled state) but never in `_tools_panel_buttons` (so the tools-panel compact mode cannot resize or blank it).
- `_connect_ui_signals()` — wire all widget signals to handlers. Connects `primary_drop_view.model().dataChanged` to `_on_primary_drop_tree_data_changed`, ends by calling `_install_key_state_providers()`, and connects the Primaries footer (`previous_key_button`, `next_key_button`, `select_editor_button`).
- `_install_key_state_providers()` — point the primary-bearing views (`primaries_view`, `primary_drop_view`, `shapes_view`, `active_shapes_view`) at `_key_state_for`, the delegate's `key_state_provider` hook for the keyframe cue.
- `_on_main_splitter_moved(...)` / `_on_editor_splitter_moved(...)` / `resizeEvent(event)`
- `_update_shapes_header_compact_mode()` / `_set_splitter_first_pane_size(splitter, target_width)`
- `_on_split_groups_splitter_moved(...)` / `_set_split_group_buttons_compact_mode(compact)`
- `_on_split_maps_splitter_moved(...)` / `_set_split_map_buttons_compact_mode(compact)`
- `_on_split_map_weights_splitter_moved(...)` / `_set_split_map_weight_buttons_compact_mode(compact)`
- `_on_third_column_splitter_moved(...)`
- `_on_main_tab_changed(index)` / `_is_split_tab_active()`
- `_sync_split_map_edit_mesh_visibility(visible)`
- `_update_third_column_section_minimums()`
- `_force_tools_panel_startup_compact_mode()` / `_sync_tools_panel_compact_mode_from_splitter()` / `_set_tools_panel_compact_mode(compact, *, force=False)` / `_update_tools_button_panel()`
- `_set_split_settings_enabled(enabled)`

---

### `editorSessionMixin.py`

`EditorSessionMixin(MainWindowMixin)` — tracker lifecycle, editor selection, scene events.

- `_clear_trackers_for_scene_operation()` / `_restart_trackers_after_scene_operation()`
- `_setup_scene_editor_tracker()` — create the editor-list tracker.
- `_dispose_tracker(tracker)` (static) / `_clear_scene_editor_tracker()`
- `_setup_blendshape_tracker()` / `_setup_split_map_edit_blendshape_tracker()` / `_clear_split_map_edit_blendshape_tracker()` / `_clear_blendshape_tracker()`
- `_setup_split_attr_grp_tracker()` / `_clear_split_attr_grp_tracker()`
- `_schedule_split_attr_grp_value_refresh(attr, value)` / `_schedule_split_attr_grp_full_refresh(*args)` / `_schedule_split_attr_grp_refresh(*, full)`
- `_reload_split_settings_from_tracker()`
- `_on_split_attr_grp_deleted(node_name)`
- `_reload_editor_menu()` — repopulate the editor combo.
- `_select_first_available_editor()`
- `_on_editor_selected(name)`
- `_on_scene_reset()` / `_on_scene_opened()` / `_on_editor_added(name)` / `_on_editor_removed(name)` / `_on_editor_renamed(new_name, old_name)` / `_on_scene_frame_changed(frame)`
- `_reload_shapes_from_editor()`
- `_update_window_title()`
- `set_current_editor(name)` — switch the active editor (rebuilds UI/models/trackers).
- `refresh_ui()` — refresh everything for the current editor.
- `_key_current_editor_face_ctrl()` — **S** shortcut handler: keys every keyable channel of the active editor's `face_ctrl` at the current time through `BlueSteelEditor.key_face_ctrl()` and reports the channel count in the status bar. A missing editor, face control or keyable channel set produces a warning instead of an error.
- `_on_previous_keyframe_clicked()` / `_on_next_keyframe_clicked()` / `_step_face_ctrl_keyframe(direction)` — Primaries footer navigation: the key times of the whole face control (`BlueSteelEditor.face_ctrl_key_times()`), resolved by `timeNav.step_key_time` with wrap-around, then `cmds.currentTime(...)`; the frame change makes the keyframe cue follow. No keys, a single key, a missing control or no editor produce warnings.
- `_setup_face_ctrl_tracker()` / `_clear_face_ctrl_tracker()` — own the `ControllerTracker(face_ctrl, track_keys=True)` that feeds the keyframe cue; set up from `set_current_editor`, re-armed by `_rearm_trackers_if_needed`, disposed by `_dispose_trackers`.
- `_refresh_face_ctrl_key_states()` — immediate cache rebuild for the window's own key edits (S and key menus). Edits on existing curves need not produce a control-attribute callback; external edits also have the periodic polling fallback.
- `_on_face_ctrl_key_states_changed(states)` / `_on_face_ctrl_deleted(node_name)` — store or clear the state map and repaint the cue views. The tracker batches attribute writes, compares live/saved values, and emits only when states change. No independent attribute/connection repaint hooks are needed.
- `_key_state_for(shape_name)` — the `key_state_provider` installed on the primary-bearing views; returns `"keyed"`, `"animated"` or `""`.
- `_on_primary_add_key(names)` / `_on_primary_remove_key(names)` / `_on_primary_remove_all_keys(names)` / `_on_primary_break_connections(names)` — context-menu actions routed through `_run_primary_channel_action(action, names)`, which filters the selection against the face control, calls the editor API and refreshes the cue (`_refresh_face_ctrl_key_states()`).
- `closeEvent(event)` — cleanup trackers on close.

---

### `shapesFeatureMixin.py`

`ShapesFeatureMixin(MainWindowMixin)` — Shapes tree + Primaries tree behavior and filters.

- `_selected_shape_names_from_shapes_view()` / `_selected_shape_names_from_active_shapes_view()`
- `_select_shape_in_shapes_tree(shape_name, *, ensure_visible=True)`
- `_on_value_drag_state_changed(active)` / `_resort_value_sorted_lists_if_needed()`
- `_apply_shapes_name_sort()`
- `_first_selected_shape_name()`
- `_clear_related_shapes_cache()` / `_get_cached_related_shape_names(shape_name, *, upstream)`
- `_set_directional_shapes_filter_state(...)` / `_set_active_shapes_filter_state(checked)` / `_set_shapes_value_filter_button_state(checked)`
- `_filter_shapes_active(checked)` / `_refresh_active_shapes_filter()` / `_filter_shapes_downstream(checked)` / `_filter_shapes_upstream(checked)`
- `_on_color_filter_swatch_toggled(...)` / `_clear_color_filter_actions()` / `_clear_shapes_filters(keep_selection=False, rebuild_ui=True)`
- `_on_primaries_search_changed(terms)` / `_on_shapes_search_changed(terms)` / `_on_active_shapes_search_changed(terms)`
- `_on_shape_model_data_changed(...)`
- `_on_shapes_item_clicked(item, column)` / `_on_shapes_selection_changed()` / `_on_shapes_toggle_upstream_filter_requested()` / `_on_shapes_double_clicked(item, column)`
- `_show_shapes_context_menu(pos)` — the Shapes / Active Shapes menus also list **Add Key**, **Remove Key**, **Remove All Keys** and **Break Connections**, enabled only when the selection contains primaries (`_selected_primary_names(shape_names)`).
- `_set_shapes_custom_color(shape_names, color_hex)` / `_apply_shape_color_to_views(...)` / `_clear_shapes_custom_color(shape_names)`
- `_on_shapes_item_expanded(item)` / `_on_shapes_item_collapsed(item)` / `_update_shapes_tree_group_icon(item)` / `_on_shapes_tree_data_changed(...)`
- `_on_active_shapes_item_clicked(proxy_index)` / `_on_active_shapes_selection_changed(...)` / `_on_active_shapes_double_clicked(proxy_index)`
- `_select_shape_and_primaries(shape_name, *, focus_shape=False)`
- `_set_shape_pose_from_proxy_index(proxy_model, proxy_index)` / `_set_shape_pose_by_name(shape_name)`
- `_compute_tree_max_name_width(tree)` / `_compute_filtered_max_name_width(view, model)` / `_update_delegate_name_columns()`
- `_rebuild_shapes_tree()` / `_sync_shapes_tree_items_from_source_rows(...)`
- `_selected_primary_tree_names()` / `_selected_split_primary_names()`
- `_rebuild_primary_drop_tree()` / `_apply_primary_drop_tree_filter()` / `_reorder_primary_drop_tree_items(visible_order)` — build, filter and order the flat Sliders Drop Box tree. Visible rows are laid out in `_primary_subset_proxy.selected_names()` order (hidden rows after), so a reorder survives rebuilds.
- `_on_primary_drop_list_dropped(names)` / `_on_primary_drop_remove_requested(names)` / `_on_primary_drop_move_requested(names, target, position)` / `_fill_primary_drop_list_from_active()`
- `_selected_names_from_list_view(view, model)` / `_selected_active_shape_names()` / `_selected_primary_drop_shape_names()`
- `_on_display_heat_map_toggled(checked)` / `_is_heat_map_switch_active()` / `_set_heat_map_target_for_editor(...)` / `_clear_heat_map_target_for_editor()` / `_update_heat_map_target_from_shapes_selection()` / `_update_heat_map_target_from_active_shapes_selection()` / `_update_heat_map_target_from_work_shapes_selection()`
- `_refresh_primary_folder_sort_values()` / `_sort_primaries_tree()` / `_iter_primary_tree_leaves()` / `_get_primary_tree_value(shape_name)`
- `_on_primary_tree_slider_changed(shape_name, value)` / `_on_primaries_tree_data_changed(...)` / `_sync_primary_tree_slider(shape_name, value)` / `_sync_primary_drop_tree_slider(shape_name, value)` / `_on_primary_drop_tree_data_changed(...)` / `_apply_primaries_tree_filter(terms)`
- `_rebuild_primaries_tree()` / `_primary_sorting_store()` / `_save_primary_sorting_store(store)` / `_collapsed_primary_folder_names()` / `_build_primary_tree(...)` — build the Primaries tree from `TreeViewOrderingManager` (reconciled against the rig's primaries).
- `_on_primaries_move_requested(names, target, position)` / `_group_selected_primaries()` / `_ungroup_selected_primaries()` / `_rename_primary_folder(item)` / `_selected_primary_folder_name()` / `_select_primary_folder(name)` — persist user ordering/grouping.
- `_on_primaries_selection_changed(...)` / `_on_exclusive_filter_toggled(checked)` / `_apply_primary_selection_shapes_filter(selected_names)`
- `_on_primary_value_committed(shape_name, value)` / `_on_shape_value_changed(shape_id, shape_name, value)` / `_on_shape_structure_changed(...)`
- `_on_shapes_mute_toggle_requested(shape_name, state)` / `_on_active_shapes_mute_toggle_requested(...)` / `_on_primary_drop_mute_toggle_requested(...)` / `_apply_shape_mute_toggle(...)`
- `_on_shapes_lock_toggle_requested(...)` / `_on_active_shapes_lock_toggle_requested(...)` / `_on_primary_drop_lock_toggle_requested(...)` / `_apply_shape_lock_toggle(...)`
- `_on_shape_renamed(...)` / `_on_blendshape_deleted(blendshape_name)` / `_update_info_labels()`

---

### `splitSettingsUiMixin.py`

`SplitSettingsUiMixin(MainWindowMixin)` — Split tab UI and split maps/groups/weights logic.

- `_build_split_settings_tab(parent_widget)` — build the Split tab.
- `_reload_split_settings_from_editor()`
- `_refresh_split_primary_assignments()` / `_refresh_split_groups()` / `_refresh_split_maps()` / `_refresh_split_map_weights(split_map_name=None)` / `_sync_split_map_weight_slider_values()`
- `_on_split_map_weight_value_changed(...)`
- `_selected_split_group_name()` / `_selected_split_map_name()` / `_current_edit_split_map_name()` / `_selected_split_map_weight_area()`
- `_on_split_map_weight_selection_changed(current, previous)` / `_update_split_map_weight_operation_buttons()`
- `_on_split_primary_search_changed(terms)` / `_on_split_primaries_tree_data_changed(...)`
- `_on_primary_split_group_changed(group_name, primary_names)`
- `_on_split_primaries_item_double_clicked(item, column)` — set a double-clicked child primary to its pose.
- `_show_split_primaries_context_menu(pos)`
- `_split_selected_shapes(primary_names)`
- `_on_split_group_map_selected(split_map_name)` / `_on_split_group_selection_changed(group_name)` / `_on_split_map_selection_changed(split_map_name)`
- `_check_split_maps_normalization(split_map_name=None)`
- `_show_split_maps_context_menu(pos)` / `_show_split_map_weights_context_menu(pos)`
- `_run_split_weight_map_operation(method_name, status_verb, weight_name="")` / `_split_map_weight_name()`
- `_on_mirror_split_weight_map_clicked()` / `_ensure_mirror_weights_dialog()` / `_on_mirror_weights_accepted()` / `_close_mirror_weights_dialog()` / `_clear_mirror_weights_dialog_ref()` — the **Mirror Weight Map** button and context-menu entry of the split-map weight operations row; the button sits after the paste buttons, uses `MIRROR_WEIGHTS_ICON`, follows the edit-mode + weight-selection enable rule, and keeps a single non-modal `MirrorWeightsDialog` alive while remembering its last accepted `state()`.
- `_on_normalize_split_map_weights_requested()`
- `_on_create_split_group_clicked()` / `_on_remove_split_group_clicked()` / `_on_rename_split_group_clicked()`
- `_on_split_group_maps_changed(split_groups)` / `_on_split_group_map_dragged_out(group_name, map_name)`
- `_on_add_split_map_clicked()` / `_on_rename_split_map_clicked()` / `_on_remove_split_map_clicked()`
- `_on_edit_split_map_clicked()` / `_on_normalize_edit_split_map_weights_clicked()` / `_on_apply_edit_split_map_clicked()` / `_on_cancel_edit_split_map_clicked()`
- `_on_add_split_map_weight_clicked()` / `_on_rename_split_map_weight_clicked()` / `_on_paint_split_map_weight_mask_clicked()` / `_on_remove_split_map_weight_clicked()`
- `_on_split_map_edit_weight_value_changed(...)` / `_on_split_map_edit_structure_changed(...)` / `_on_split_map_edit_blendshape_deleted(...)`

---

### `workShapesFeatureMixin.py`

`WorkShapesFeatureMixin(MainWindowMixin)` — Work-shapes panel behavior.

- `_selected_work_shape_names()` / `_first_selected_work_shape_name()` / `_select_work_shape(shape_name)`
- `_on_work_shapes_selection_changed(...)` / `_update_work_shape_button_panel()`
- `_stop_active_blendshape_trackers()` / `_start_active_blendshape_trackers()`
- `_reload_work_shapes_from_editor()` — rebuild the tree and refresh dependent UI.
- Tree/persistence: `_rebuild_work_shapes_tree()` / `_build_work_shapes_tree(...)` / `_work_shape_sorting_store()` / `_save_work_shape_sorting_store(store)` / `_collapsed_work_shape_folder_names()`.
- Search: `_on_work_shapes_search_changed(terms)` / `_apply_work_shapes_tree_filter(terms)` / `_apply_active_work_shapes_search_filter()`.
- Item accessors: `_work_shape_item(name)` / `_work_shape_value(name)` / `_work_shape_edit_name()` / `_set_work_shape_edit_name(name)` / `_has_connected_driver_shapes()`.
- Group/order handlers: `_on_work_shapes_move_requested(names, target, position)` / `_group_selected_work_shapes()` / `_rename_work_shape_folder(item)` / `_ungroup_selected_work_shapes()` (Ctrl+G emits `groupRequested`).
- `_on_add_work_shape_clicked()` / `_on_remove_work_shapes_clicked()` / `_on_paint_work_shape_clicked()` / `_on_apply_work_shapes_clicked()`
- `_on_work_shape_edit_mode_toggle_requested(shape_name, state)` / `_on_toggle_work_shape_edit_mode(shape_name=None)`
- `_on_apply_selected_work_shapes_requested(shape_names)` — the per-row **Apply Selected** handler: stops the blendshape trackers, calls `BlueSteelEditor.apply_selected_work_shapes(shape_names)`, restarts the trackers, reloads the trees and reports status/errors.
- `_on_work_shape_multiply_factor_changed(shape_name, factor)` / `_set_work_shape_multiply_factor_local(shape_name, factor)` / `_work_shape_multiply_factor_from_editor(editor, shape_name)` — the multiply-factor field handler: stops the trackers, calls `BlueSteelEditor.set_work_shape_multiply_factor(name, max(0.0, factor))`, restarts the trackers, re-reads the factor through `get_work_shape_multiply_factor` and updates the row's `WorkShapeRoles.MultiplyFactorRole` in place (no tree rebuild, so a scrub drag keeps its index); errors report status and reload the tree. The tree builder stores the factor on each leaf.
- `_on_work_shapes_double_clicked(item, column)`
- `_on_work_shape_drop_received(work_shape_name, source_shape_name)` / `_on_work_shape_break_link_requested(work_shape_name)`
- `_has_copied_work_weight_map_values()`
- `_on_work_shape_duplicate_requested(...)` / `_on_work_shape_extract_requested(...)` / `_on_work_shape_connected_mesh_requested(...)`
- `_on_work_shape_copy_weights_requested(...)` / `_on_work_shape_paste_weights_requested(...)` / `_on_work_shape_paste_inverted_weights_requested(...)` / `_on_work_shape_add_copied_weights_requested(...)` / `_on_work_shape_subtract_copied_weights_requested(...)` / `_on_work_shapes_normalize_weights_requested(...)` / `_on_work_shape_clear_weights_requested(...)`
- `_begin_inline_workshape_rename(item)` / `_cancel_inline_workshape_rename()` / `_commit_inline_workshape_rename()`
- `_capture_linked_drag_state()` / `_on_linked_drag_started()` / `_on_linked_drag_selection_context(can_propagate)` / `_on_linked_drag_ended()` / `_on_linked_drag_delta(delta_value)`
- `_on_work_shape_value_committed(shape_name, value)` / `_on_work_shape_value_changed(shape_id, shape_name, value)` / `_on_work_shape_structure_changed(...)` / `_on_work_sculpt_target_changed(target_id, shape_name)`
- `_on_work_shapes_mute_toggle_requested(shape_name, state)` / `_on_work_blendshape_target_connection_changed(target_id, connected)` / `_on_work_blendshape_driver_connection_changed(target_id, connected)` / `_on_work_blendshape_deleted(blendshape_name)`

---

### `editorOpsMixin.py`

`EditorOpsMixin(MainWindowMixin)` — menu-bar actions and import/export/utility operations.

- `_show_controller_layout_window()` / `_editor_for_controller_layout()` / `_clear_controller_layout_window_ref()`
- `commit_selected()` / `add_selected_at_current_pose()` / `_on_add_primary_clicked()`
- `remove_selected_shapes(shape_names=None)` / `remove_shapes_from_focused_view()` / `remove_selected_primaries()`
- `toggle_mute_selected_shapes()` / `unmute_all_shapes()` / `unlock_all_shapes()`
- `select_face_ctrl()` / `zero_all()` / `rename_selected_mesh()`
- `extract_selected(selected_shapes)` / `duplicate_at_value()`
- `launch_mmtools()` / `_on_toggle_hud_clicked()` / `compare_shapes_debug()`
- `_create_menu_bar()` — build the menu bar and wire actions.
- `_create_new_editor()` / `_import_objs()` / `_import_shapes_from_blendshape_node(absolute_delta=False)` / `_import_split_data()` — the latter opens `importSplitDataDialog.ImportSplitDataDialog` for the folder, transfer method, and payload, and remembers the last folder in `_last_split_data_import_path`.
- `_on_create_split_shapes_editor_requested()` / `_export_split_data()` / `_export_objs()` / `_export_shapes_as_blendshape_node(absolute_delta=False)`
- `_rename_current_editor()` / `_on_fix_invisible_blendshapes_requested()` / `_on_create_editor_from_proxy_mesh_requested()` / `_resolve_selected_poly_mesh()` — the latter two bake an editor from the selected proxy mesh via `BlueSteelEditor.create_editor_from_proxy_mesh()`.
- `_toggle_exploded_container_action_state(collapsed)` / `_toggle_node_editor_container_view()`
- `_on_connect_simplex_controller_requested()` / `_on_simplex_converter_requested()` / `_on_prepare_for_publishing_requested()`
- `show_about()`

---

### `mirrorWeightsDialog.py`

Non-modal tool window (`Qt.Tool`) that collects the options of a split weight
map mirror and hands them to
`BlueSteelEditor.mirror_edit_split_weight_map_values()`. It is kept as one
instance by `SplitSettingsUiMixin` and only collects settings; the mixin runs
the mirror when the dialog is accepted.

**Module-level API**

- `MIRROR_ACTION_ITEMS` / `MIRROR_AXIS_ITEMS` / `MIRROR_DIRECTION_ITEMS` /
`MIRROR_MAPPING_ITEMS` — ordered `(enum member, label)` tuples for the combos.
- `DEFAULT_MIRROR_SETTINGS` — Mirror / X / Left → Right / 20 % falloff /
`DEFAULT_MIRROR_TOLERANCE` / object-space mapping / no edge.
- `_set_combo_value(combo, value)` / `_fill_combo(combo, items)` — combo
helpers that select by item data.

**Classes**

- `MirrorWeightsDialog(QDialog)`
  - `__init__(parent=None, settings=None)`
  - `state()` — raw dialog options, including the falloff percentage even for
flip (used to remember them between openings).
  - `settings()` — editor API keyword arguments (`action`, `mirror_axis`,
`mirror_direction`, `mirror_blend_falloff` as a `0..1` fraction, `tolerance`,
`mapping`, `symmetry_edge`); the falloff is forced to `0.0` for flip.
  - `set_settings(settings)` / `set_target_shape(shape_name)` /
`target_shape()`
  - `selected_edge()` / `pick_edge_from_selection()` — the picked edge (a
`"mesh.e[12]"` component) and a non-raising reader of the current Maya edge
selection.
  - `_build_ui()` / `_refresh_state()` / `_set_row_enabled(field, label,
enabled)` / `_hint_text(topological, flip)`
  - `_on_pick_edge_clicked()` / `_on_clear_edge_clicked()` /
`_on_mapping_changed(_index)`
  - `_arm_edge_selection()` / `_remember_selection_mode()` /
`_restore_selection_mode()` / `closeEvent(event)`

**Behaviour**

- Being a tool window the dialog does not block Maya, so an edge can be
selected in the viewport and picked with **Pick Selected Edge**; leaving the
edge empty makes the editor API fall back to the selected edge.
- The mirror itself reports through Maya's main progress bar
(`mayaUtils.main_progress_bar`, `MirrorCancelled`); cancelling it leaves the
weight map untouched and the mixin shows "Mirror cancelled: '<weight>' was not
changed." (`mirror_edit_split_weight_map_values` returns `None`).
- A sculpt/paint context (`sculptMeshCacheContext`, `artAttrBlendShapeContext`,
`artAttrCtx`) is parked by `mayaUtils.non_sculpting_context()` around the mirror
(select tool first, previous context restored afterwards), so the paint tool never
sits between the weight reader and the weight writer.
- **Pick Selected Edge** grabs an edge that is already selected; when the
selection holds no edge it switches Maya to component/edge selection mode
(`_arm_edge_selection`) and the hint asks for a second press. The previous
selection mode and component mask are restored after a successful pick and
from `closeEvent`.
- Greying: **Direction** and **Falloff** are disabled for the flip action
(flip swaps both sides with a hard edge), the tolerance only applies to the
exact object-space pairing (**Surface Sample** and **Topological Symmetry**
disable it) and the edge row only to the topological one. The row labels are
greyed out with their fields.
- Mapping entries: **Surface Sample (interpolated, fast)** (default) mirrors by
sampling the surface with `blendshape_transfer_tools.sample_mirrored_weight_maps`
through `mode="surface"`, **Object Space (Exact Vertex Pairing)** is the
`compute_geometric_symmetry_map` path with `tolerance`, and **Topological
Symmetry** uses the symmetry edge.
- Leaving the topological mapping clears the picked symmetry edge, because it
belongs to the topology of one mesh; `_previous_mapping` tracks the change.
- The falloff is shown as a percentage (`0`–`100`, one decimal) and converted
back to the `0..1` fraction the API expects.

---

### `importSplitDataDialog.py`

Modal dialog used by `EditorOpsMixin._import_split_data()` to collect every
split data import setting in one panel instead of chaining a directory dialog
with a second checkbox dialog.

**Module-level API**

- `NEUTRAL_OBJ_FILENAME = "neutral.obj"` — neutral mesh the source-mesh
transfer methods are built from.
- `TRANSFER_METHOD_ITEMS` — ordered `(WeightsTransferMethod | None, label)`
tuples for the combo box; `None` ("None (Vertex ID)") is the default entry.
- `transfer_method_label(transfer_method)` — label of a transfer method,
falling back to the vertex-ID entry.
- `_maya_directory_picker(caption)` — default folder picker (`fileDialog2`,
mode 3), replaceable through `directory_picker`.

**Classes**

- `ImportSplitDataDialog(QDialog)`
  - `__init__(parent=None, initial_path="", directory_picker=None)`
  - `import_path()` — expanded folder typed/browsed into the field.
  - `transfer_method()` — selected `WeightsTransferMethod`, or `None` for
vertex ID.
  - `import_settings()` / `import_weights()` — Split Groups / Split Maps
checkboxes.
  - `_build_ui()` / `_browse_for_path()` / `_on_path_changed(_text)`
  - `_refresh_state()` — re-checks `neutral.obj`, the method items, and the
Import button.
  - `_update_transfer_method_items()` — keeps `None` selectable, disables the
`neutral.obj` methods and resets to vertex ID when that file is missing.
  - `_is_selection_valid()` — folder exists and at least one payload type is
ticked.

**Behaviour**

- The Import button stays disabled until the folder exists and at least one of
Split Groups / Split Maps is checked.
- Without `neutral.obj` the dialog shows a hint label and only "None (Vertex
ID)" can be selected; `_import_split_data()` still downgrades to vertex ID as
a safety net for manually typed paths.

---

## 4. Cross-cutting patterns

### Cooperative `super().__init__` / `MainWindowMixin`

`MainWindow` uses multiple inheritance (`MayaQWidgetDockableMixin`, `QMainWindow`,
and six feature mixins). Its `__init__` calls `super().__init__(parent)`, which
walks the whole MRO. `MainWindowMixin.__init__(*args, **kwargs)` sits at the end
of the chain, swallows any leftover constructor arguments, and calls
`super().__init__()` so the chain ends at `object.__init__()` instead of raising
`TypeError`. All six feature mixins inherit from it; none define their own
`__init__`.

### Decorators / helpers (`mainWindowMixin.py`)

- `@requires_editor` — guard handlers that need an active editor.
- `@pause_active_trackers` — pause tracker callbacks around mutations.
- `target_shape_names(...)` — resolve the list of names a multi-select handler acts on.

### Slider drag (delegate + view)

A slider drag is split between the view and the delegate:

- `views.py::SliderDragViewMixin` forwards mouse press/move/release to the
  delegate's `external_drag_start/move/end` API and checks `is_drag_active()`.
- `views.py::SliderDragViewMixin.mouseDoubleClickEvent` implements "value set
  mode": for views with `_enable_slider_value_edit`, a double-click inside the
  slider value rect calls `view.edit(index)` and consumes the event so the
  view's pose/rename double-click handlers do not also fire. `value_rect_for()`
  on the delegate provides the hit rectangle.
- `delegates.py::SliderItemDelegate` owns the drag math (`_start_drag`,
  `_end_drag`, `_set_drag_value_from_pos`, `_resolve_drag_targets`) and installs
  a global `_DragEventFilter` so dragging keeps working when the cursor leaves
  the view. It wraps each drag in one undo chunk.
- The view checks for the delegate API via duck typing (`_is_slider_delegate`)
  rather than `isinstance`, so package reloads don't break identity checks.

### Reload-safe duck typing

`views.py::_is_slider_delegate(delegate)` checks `hasattr(delegate,
"external_drag_start") and hasattr(delegate, "is_drag_active")` instead of
`isinstance(delegate, SliderItemDelegate)`. This survives `importlib.reload`,
which recreates class objects and would otherwise break `isinstance`.

### Qt event overrides & `OptionRect`

Qt event handlers are named `mousePressEvent`, `keyPressEvent`, etc., which trip
Python linters — they carry `# noqa: N802`. `OptionRect` (in `qt.py`) is a cheap
`QStyleOptionViewItem` stand-in used by delegate geometry helpers that only need
`rect` and `fontMetrics`.

### Ordering persistence (`api/treeViewOrderingManager.py`)

The Primaries panel's order and grouping are persisted on the editor container
in the `faceCtrlSorting` attribute (JSON). The Work Shapes panel uses the same
store against the `workShapeSorting` attribute. `TreeViewOrderingManager` owns the
nested tree (folders containing leaves), reconciles it against the rig's
actual names, and exposes all mutations:

- `TreeViewOrderingManager(attribute_name="faceCtrlSorting", sort_new_primaries=False)` — `load(editor)` / `save(editor)` call the editor's generic `read_sorting_attribute(name)` / `write_sorting_attribute(name, data)` accessors (with a legacy fallback for the primaries attribute). `to_dict()` / `from_dict(data)`. The Primaries panel enables `sort_new_primaries`, so newly added primaries are inserted alphabetically among their sibling leaves (folders keep their slots); the Work Shapes panel leaves it off and appends.
- `sync(primary_names, drop_empty_groups=True)` — prune removed leaves, drop empty groups, add new leaves at the root. New leaves are appended, or, with `sort_new_primaries`, inserted in case-insensitive alphabetical order among the root leaves. Existing order (including drag/drop customisation) is never re-sorted.
- `add_primary(name, parent=None)` / `remove(name)` / `rename(old, new)`
- `move(names, target, position)` — `before` / `after` / `inside` reorder and reparent.
- `move_to_root(names)` — move nodes (with their subtrees) to the end of the top level.
- `group(names, group_name=None)` / `ungroup(name)`
- Queries: `contains`, `is_group`, `parent_of`, `iter_primary_names`, `ordered_tree`.

`BlueSteelEditor` keeps both attributes current (primary add/remove/rename and
work-shape add/remove/rename), while the UI layer translates tree gestures into
store calls and persists them. Primaries and groups can be dragged to reorder
or nest; dropping onto a group places the dragged items inside it. Work shapes
behave the same way, and **Ctrl+G** groups the selected work shapes. The
Work Shapes tree also handles **Ctrl+Alt+A**, which applies masked weight maps
to the selected work shapes.

**S** keys every keyable channel of the active editor's `face_ctrl`
(`BlueSteelEditor.key_face_ctrl()`): one `setKeyframe` call for all the shape
values at the current time, so a single undo removes them. The press is claimed
from the application event filter (`shortcutMixin.py`) only while the focus is
inside the Blue Steel window and outside a text-entry widget, and it is
consumed, so Maya's own set-key hotkey does not also key the selection. Other
single-key and modified shortcuts (Ctrl+S, Shift+S, the viewport's S) are
untouched.

**Previous Keyframe / Next Keyframe** (Primaries footer) step the timeline to
the neighbouring key of the whole face control
(`BlueSteelEditor.face_ctrl_key_times()` → `timeNav.step_key_time`), wrapping
from the last key to the first and back. **Select Controller** and **Zero All**
moved from the tools panel into the same footer row (selecting the face control
via `editorOpsMixin.select_face_ctrl`, zeroing every shape via `zero_all`). The
four footer buttons are equal-stretch (`addWidget(button, 1)`), so they scale
with the Primaries panel width instead of keeping a fixed width.

**Animated primary channels** show red (`KEY_CUE_KEYED_COLOR`) only when a key
exists at the current frame and the live value matches its cached saved value
within `1e-6` relative/absolute tolerance. Between keys, or after changing a pose
without keying it, the bar is light red (`KEY_CUE_ANIMATED_COLOR`). Channels
without animation have no cue. Restoring the saved value restores red.

`ControllerTracker(track_keys=True)` caches key times AND values. Both UI
consumers pass `read_values=False`, so callbacks report names without reading
plugs or forcing DG evaluation (legacy consumers keep the default value signal).
Its node attribute callback accumulates dirty channels; a non-restarting 16 ms timer
checks only those channels against the cache, without a rig-wide query. Only
changed state maps emit `keyStateChanged`, so repeated slider moves that remain
light red cause no extra cue repaint. The delegate reads the shared state via
`key_state_provider`; shape values continue using the blendshape value tracker.

Connection callbacks rebuild key data. A periodic poll (250 ms, 500 ms above
200 curves, paused in playback) compares curve names, ordered key times and
values, catching value-only edits and equal-and-opposite time moves missed by
the former count/time-sum fingerprint. Key edits on existing curves need not
produce a control callback, so the window retains `refresh_key_states()` for
its own S/menu key operations. External graph-editor/script edits use the poll.
The same primaries expose
**Add Key**, **Remove Key**,
**Remove All Keys** and **Break Connections** in the Primaries tree, the Shapes /
Active Shapes menus and the Sliders Drop Box menus
(`BlueSteelEditor.key_shapes()` / `remove_shape_keys()` /
`break_shape_connections()`). **Break Connections** disconnects only inputs to
selected face-control channels, preserving their outputs to the main blendshape
and rig network. Channels with no incoming connections are left unchanged.

---

### Signal summary (important ones)

| Signal | Owner | Purpose |
|---|---|---|
| `primaryValueCommitted(str, float)` | `ShapeItemsModel` | A primary value was committed. |
| `workShapeMoveRequested(object, str, str)` / `groupRequested()` / `renameGroupRequested(object)` / `ungroupRequested()` | `WorkShapesListView` | Work Shapes tree reorder/reparent, Ctrl+G group, rename, and ungroup requests. |
| `valueDragStarted/Ended/Delta(float)/SelectionContext(bool)` | `SliderItemDelegate` | Slider drag lifecycle. |
| `muteToggleRequested(str, bool)` / `lockToggleRequested(str, bool)` | `SliderItemDelegate` | Icon click → mute/lock. |
| `connectedMeshRequested(str)` | `SliderItemDelegate` | Connected-mesh icon clicked. |
| `workEditModeToggleRequested(str, bool)` | `SliderItemDelegate` | Work-edit icon clicked. |
| `searchChanged(object)` | `TokenSearchBar` | Search text/tokens changed. |
| `currentMapChanged(str)` | `SplitMapsTree` | Selected split map changed. |
| `mapSelected/mapsChanged/mapDraggedOut/groupSelected` | `SplitGroupsTree` | Split group tree interactions. |
| `primaryMoveRequested(object, str, str)` / `groupRequested()` | `PrimaryTreeWidget` | Primaries tree reorder/reparent and Ctrl+G group requests. |
| `assignmentChanged(str, object)` | `SplitPrimaryAssignmentsView` | Primary→group assignment changed. |
| `submitted()` / `canceled()` | `InlineWorkshapeRenameEditor` | Inline rename committed/canceled. |

---

## 5. Quick "where to look" index

| Task | Files / methods |
|---|---|
| Open/focus the editor | `mainWindow.py::show()`, `blue_steel/__init__.py` |
| Build the window layout | `editorUiMixin.py::_build_ui`, `_connect_ui_signals` |
| Add/remove/rename/commit shapes | `editorOpsMixin.py`, `api/editor.py` |
| Slider drag (value scrub) | `delegates.py::SliderItemDelegate` (`external_drag_*`, `_start_drag`, `_end_drag`), `views.py::SliderDragViewMixin` |
| Icon clicks (mute/lock/connected/edit) | `delegates.py` icon-rect helpers + signals, `views.py::_resolve_icon_click` |
| Search / filter / color / active-only | `widgets.py::TokenSearchBar`, `models.py::ShapesFilterProxyModel`, `shapesFeatureMixin.py` |
| Primaries tree | `views.py::PrimaryTreeWidget`, `shapesFeatureMixin.py::_rebuild_primaries_tree`, `api/treeViewOrderingManager.py` |
| Sliders Drop Box | `views.py::PrimaryDropTreeWidget`, `shapesFeatureMixin.py::_rebuild_primary_drop_tree` / `_apply_primary_drop_tree_filter` |
| Work shapes | `views.py::WorkShapesListView` (item-based tree), `workShapesFeatureMixin.py`, `api/treeViewOrderingManager.py` |
| Split maps/groups/weights | `splitSettingsUiMixin.py`, `widgets.py::SplitMapsTree/SplitGroupsTree` |
| Mirror a split weight map | `splitSettingsUiMixin.py::_on_mirror_split_weight_map_clicked`, `mirrorWeightsDialog.py`, `api/editor.py::mirror_edit_split_weight_map_values` |
| Controller layout designer | `controllerLayoutWindow.py` |
| Scene/editor lifecycle & trackers | `editorSessionMixin.py`, `api/trackers.py` |
| Status bar / window title | `mainWindow.py::_set_status`, `editorSessionMixin.py::_update_window_title` |

---

## 6. View inheritance and layout map

### 6.1 Slider/tree view inheritance

```
SliderDragViewMixin  (views.py)
├── SliderListView(SliderIconClickMixin, SliderDragViewMixin, QListView)
│   └── ActiveShapesListView(SliderListView)
├── ShapeTreeWidget(SliderDragViewMixin, QTreeWidget)
├── ReorderableTreeWidgetMixin  (views.py)
│   └── PrimaryTreeWidget(ReorderableTreeWidgetMixin, SliderDragViewMixin, QTreeWidget)
│       └── PrimaryDropTreeWidget(PrimaryTreeWidget)   # flat, drop-enabled
├── WorkShapesListView(ReorderableTreeWidgetMixin, SliderIconClickMixin, SliderDragViewMixin, QTreeWidget)
├── SplitPrimaryAssignmentsView(SliderDragViewMixin, QTreeWidget)
└── SplitMapWeightsList(SliderDragViewMixin, QListWidget)

PrimaryTreeItem(QTreeWidgetItem)   # used by PrimaryTreeWidget and PrimaryDropTreeWidget
```

### 6.2 Delegate and model inheritance

```
QStyledItemDelegate
├── SliderItemDelegate
│   └── SplitMapWeightSliderDelegate
└── SplitMapStatusDelegate

QAbstractListModel
└── ShapeItemsModel

QSortFilterProxyModel
├── PrimaryShapesProxyModel
├── ShapesFilterProxyModel
└── PrimarySubsetProxyModel   # drop-box backing name set
```

### 6.3 MainWindow layout

```
MainWindow (central widget)
└── root_layout
    ├── controls_layout: Refresh | New | System combo | Heat Map
    └── workspace_splitter (horizontal)
        ├── tools panel
        └── main_tabs (QTabWidget)
            ├── Editor tab
            │   └── editor splitter (horizontal)
            │       ├── Primaries panel
            │       │   ├── primaries_search (TokenSearchBar)
            │       │   ├── filter toolbar
            │       │   └── primaries_view (PrimaryTreeWidget)
            │       ├── Shapes panel
            │       │   ├── shapes_search (TokenSearchBar)
            │       │   ├── header buttons + color filters
            │       │   └── shapes_view (ShapeTreeWidget)
            │       └── third-column panel
            │           └── third-column splitter (vertical)
            │               ├── "Sliders Drop Box"
            │               │   ├── Get Active button
            │               │   └── primary_drop_view (PrimaryDropTreeWidget)
            │               ├── "Work Shapes"
            │               │   ├── work_shapes_search (TokenSearchBar)
            │               │   └── work_shapes_view (WorkShapesListView)
            │               └── "Active Shapes"
            │                   ├── active_shapes_search (TokenSearchBar)
            │                   └── active_shapes_view (ActiveShapesListView)
            └── Split Settings tab
                └── split settings splitter (horizontal)
                    ├── "Primary Split Group Assignments"
                    │   ├── split_primary_search (TokenSearchBar)
                    │   └── split_primaries_tree (SplitPrimaryAssignmentsView)
                    └── right column
                        ├── split groups / split maps splitter (horizontal)
                        │   ├── "Split Groups"
                        │   │   ├── controls
                        │   │   └── split_groups_tree (SplitGroupsTree)
                        │   └── "Split Maps"
                        │       ├── controls
                        │       └── split_maps_list (SplitMapsTree)
                        └── "Split Map Editor"
                            └── split map weights splitter (horizontal)
                                ├── weight controls
                                └── split_map_weights_list (SplitMapWeightsList)
```

### 6.4 View → delegate → model/backing → layout

| View class | Delegate | Model / backing store | Layout location |
|---|---|---|---|
| `PrimaryTreeWidget` (`primaries_view`) | `SliderItemDelegate` | `QTreeWidget` internal model built from `TreeViewOrderingManager` (reconciled with `BlueSteelEditor.get_primary_shapes()`) | Editor tab → Primaries panel |
| `ShapeTreeWidget` (`shapes_view`) | `SliderItemDelegate` | `QTreeWidget` internal model built from `_shapes_proxy` rows | Editor tab → Shapes panel |
| `PrimaryDropTreeWidget` (`primary_drop_view`) | `SliderItemDelegate` | `QTreeWidget` internal model; visibility and order driven by `_primary_subset_proxy.selected_names()` | Editor tab → Sliders Drop Box (third column) |
| `WorkShapesListView` (`work_shapes_view`) | `WorkShapeItemDelegate` | `QTreeWidget` internal model built from `TreeViewOrderingManager` (reconciled with the work-blendshape weights) | Editor tab → Work Shapes (third column) |
| `ActiveShapesListView` (`active_shapes_view`) | `ActiveShapesItemDelegate` | `_active_shapes_proxy` (`ShapesFilterProxyModel`) | Editor tab → Active Shapes (third column); read-only sliders (`_sliders_read_only = True`) |
| `SplitPrimaryAssignmentsView` (`split_primaries_tree`) | `SliderItemDelegate` | `QTreeWidget` internal model built from `_shape_model` + group assignments | Split Settings tab → Primary Split Group Assignments |
| `SplitGroupsTree` (`split_groups_tree`) | default `QTreeWidget` delegate | `QTreeWidget` items | Split Settings tab → Split Groups |
| `SplitMapsTree` (`split_maps_list`) | `SplitMapStatusDelegate` | `QTreeWidget` items | Split Settings tab → Split Maps browser |
| `SplitMapWeightsList` (`split_map_weights_list`) | `SplitMapWeightSliderDelegate` | `QListWidget` items | Split Settings tab → Split Map Editor |

Slider double-click value editing ("value set mode") is enabled only on views that set `_enable_slider_value_edit = True`: `PrimaryTreeWidget`, `PrimaryDropTreeWidget`, `ShapeTreeWidget` (primary rows only), `WorkShapesListView`, and `SplitPrimaryAssignmentsView`. These views also use `NoEditTriggers` so the only path that opens the inline numeric editor is the slider-area double-click handled by `SliderDragViewMixin.mouseDoubleClickEvent`. Name-area double-clicks keep their existing action: pose for `PrimaryTreeWidget`/`ShapeTreeWidget`, rename for `WorkShapesListView`, and pose for child primary rows of `SplitPrimaryAssignmentsView` (`_on_split_primaries_item_double_clicked`). Driver rows in `WorkShapesListView` are painted children of the work-shape leaf, so their double-click sets the driver pose and their drag-out removes that driver connection.
