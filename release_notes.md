## What's new in v1.7.6

Full diff of `v1.7.4` → `v1.7.6` (65 files, +13949 / -1290).

### Shapes HUD

- **It now lives in the viewport and shows up in playblasts** - the Shapes HUD is drawn by Blue Steel itself instead of Maya's fixed heads-up display blocks, so it captures in playblasts and renders crisply. If the Blue Steel plugin cannot be loaded, the old native HUD is used as a fallback.
- **Resize the frame and change the text size independently** - drag the corner handles to make the HUD area wider or taller without changing the font, and scroll the mouse wheel over it to make the text bigger or smaller without moving or resizing the frame. The four values (position, size, font) are remembered together and come back on commit, cancel or reset.
- **Shapes that matter most stay on top** - weights are shown from highest to lowest value, so the shapes actually driving the character are the ones you see; the overflow `...` only ever drops the weakest ones. A weight of zero stays hidden, and combination shapes stay hidden unless you ask to list them.
- **Cleaner two-column readout** - each row is a name on the left and its value on the right, with no trailing `:` separator. Long names are shortened so the value still fits, and when the list runs out of room the last visible entry is a plain `...`.
- **It gets out of the way of your other HUDs** - HUDs sitting behind the Shapes HUD are hidden while it is on and restored exactly as they were when it is turned off (even if Maya crashes in between). The HUD also keeps showing when you hide scene locators or use Isolate Select, and it never touches the isolated geometry or selection you set up.
- **New Transform HUD button** - sits below **Toggle HUD** and opens a translucent overlay right over the active viewport: drag to move, pull the corners to resize, nudge and use the wheel to scale the font, then **Enter** to commit or **Esc** to cancel.
- **Turn the HUD off before saving** - saving a scene while the Shapes HUD is on still records a dependency on the HUD plugin; for now switch the HUD off first.

### Shape range of motion

- **Create Shapes ROM** - the *Shapes Preview* section of the tools panel has a new **Create Shapes ROM** button. It builds a range-of-motion pass for the shapes you choose: a dialog lists every shape grouped by level with checkboxes (level rows check/uncheck their children and show a partial state), a search bar narrows the list, and **All**, **None** and **Exclude Inbetweens** make quick selections. Set the **Start Frame**, **Frame Spacing** and **Pose Hold**, and Blue Steel wipes the existing face-control animation, keys one neutral pose plus one pose per checked shape, and sets your playback range to the new keys. The Shapes panel refreshes afterwards, and the dialog refuses to run until at least one shape is ticked.
- **New keys use predictable tangents** - keyed channels now respect the tangent settings from the preferences instead of inheriting whatever happened to be on the curve, and the editor's Add Key action uses linear tangents.

### Animation cues and Primaries navigation

- **See at a glance which channels are keyed** - in the primaries views, a solid red cue at a key means the current value still matches the saved key; a lighter red means the channel is animated but you have since changed its value away from the key (restore the value and it turns solid red again). Animated channels stay light red between keys.
- **Smooth while you scrub and drag** - changing values or dragging controls no longer triggers a full refresh of the rig; only the channels you touched update, so the cues follow your edits without the UI hitching.
- **Key edits made outside the editor are picked up** - edits to key values (not just adding or moving keys) are now detected while the editor is open, and playback pauses the check so it never interferes.
- **Previous / Next keyframe at the bottom of the Primaries panel** - a new icon-only row holds **Previous Keyframe**, **Select Controller**, **Zero All** and **Next Keyframe**. Previous/Next jump the timeline to the neighbouring key of the whole face control and wrap around at the ends; **Select Controller** and **Zero All** moved there from the tools panel. If the control has no keys (or only one), or nothing is selected, the status bar tells you instead of moving.

### Controller Layout

- **Much lighter while editing** - dragging and scrubbing in the Controller Layout no longer scans the whole primaries list or rebuilds callbacks; values update together in short coalesced bursts, and untouched widgets are skipped.

### Primary channel actions

- **Channel-box actions on the Primaries panel** - right-clicking primaries (in the Primaries tree, the Shapes and Active Shapes lists, and both Sliders Drop Box menus) now offers **Add Key**, **Remove Key**, **Remove All Keys** and **Break Connections**. They key the selected channels, cut the key at the current frame, clear every key of those channels, or break only the incoming connections to the face-control channels - outgoing connections to the main blendshape and rig network are left alone. Mixed selections (folders, non-channel rows) are filtered safely, the status bar reports how many channels were affected, and the key cues refresh straight away.

### Editor shortcuts

- **Press S to key the whole face control** - with the Blue Steel window focused, **S** sets a key on every animatable channel of the active face control (all shape values) in one go, so a single undo removes it. Maya's own set-key hotkey is suppressed for that press so it does not double up. The shortcut stays out of the way: it does nothing while you hold modifiers, while the key repeats, when focus is in the Maya viewport or another window, or when you are typing in a search field, the inline rename box or a spin box.

### Work Shapes

- **Add Linked Work Shape / Convert To Work Shape** - the right-click menus in the Primaries list and in the Shapes and Active Shapes lists now offer **Add Linked Work Shape** and **Convert To Work Shape**. Both create one work shape per selected shape, linked to the source shape's face-control driver; **Convert** also clears the source shape's own delta. The shapes and work-shapes lists refresh right away, the first new work shape is selected, and the result is reported in the status bar.
- **Multiply factor on every work-shape row** - each row has a right-aligned number field next to the apply and edit buttons. Drag it sideways to scrub the factor, or double-click to type an exact value. The value is remembered on the shape, the row updates in place when you change it, and applying selected work shapes respects the factor.
- **Old scenes migrate on their own** - work shapes now live in a per-shape folder layout; opening a scene in the new version converts the existing work shapes to the new layout automatically, and the mute and multiply settings keep working.
- **Driver averaging** - a work shape's driver lookup now distinguishes the main driver from the average driver; work-shape renaming, application and the Work Shapes tree behave consistently with it.

### Mirror weight maps

- **Mirror or flip weight maps from the Split Map Editor** - a new mirror button sits right after the paste buttons, and **Mirror Weight Map...** was added to the right-click menu on the split-map weight list. Both open a non-modal window where you choose the action (mirror or flip), the axis, the direction, the falloff, the mapping and an optional symmetry edge. **Flip** greys out direction and falloff because it always swaps both sides with a hard edge; the tolerance is only available for exact object-space matching and the edge controls only for the topological mapping. The dialog remembers your last options for the session without writing anything into the scene.
- **Three ways to find the mirrored counterpart** -
  - **Surface Sample** (new default) - mirrors the weights by sampling them at the mirrored positions on the mesh surface. It is smooth on meshes that are not exactly symmetric and fast on dense meshes.
  - **Object Space** - the original exact vertex pairing within a tolerance.
  - **Topological** - pairs vertices by mesh topology using a seam edge, which works on meshes that are only symmetric in topology. **Pick Selected Edge** takes an edge you already have selected, or puts Maya into edge selection mode for your next click and restores the previous selection mode afterwards.
- **Progress bar and safe cancel** - mirroring now reports progress in Maya's main progress bar. Cancelling leaves the blendShape exactly as it was (nothing is written until the mirrored values have been computed), and the editor reports that the weight was not changed.
- **Never disturbs sculpting or painting** - if a sculpt or paint tool is active, the mirror switches to the select tool first and restores your previous tool afterwards, even if the mirror is cancelled or fails.
- **No more "Internal C++ object already deleted" after switching editors** - cached tool windows (the mirror options dialog and the Controller Layout window) now survive editor switches and rebuild themselves if Maya has torn down their widgets.

### Splitting shapes

- **Split weight head instead of a chain of blendshapes** - splitting a shape now drives one dedicated split weight head rather than daisy-chaining blendshapes per split map. Linked split maps (for example side `{L, R}` and mouthSide `{L, R}`) only produce their matching areas, so no mirror-image split shape is created any more; their weight is the average of the matching areas, so equal maps keep their values and different maps meet in the middle, while the remaining split maps keep multiplying as before. Split weights still sum to 1 at every vertex.
- **Splitting only what needs splitting** - the split data is now built around which shapes are actually split: the primaries you split, together with their inbetweens, combos and combo inbetweens, are marked as split, and every other primary counts as NoSplit.
- **Split maps no longer rely on an old scene setting** - the unused `splitMapsOrder` attribute is removed from old scenes on load and ignored on import.
- **Drag preview in Split Groups** - dragging a split map inside a split group now shows exactly where it will land: a highlighted insertion line between maps, or a highlighted group header when appending to a collapsed or empty group. Invalid drops (unknown items, maps already in another group, or dropping a map on its own slot) show the forbidden cursor instead. Releasing outside the list still removes the map.

### MM Tools: Mirror Tools

- **Mirror Tools is now a normal Python tool window** - the old MEL `mirrorToolsUI` is replaced by a Python/PySide window under a new **Mirror Tools** section in the MM Tools panel, with rest-pose creation/update, Mirror, Flip, Symmetrize, axis and side controls. Existing scenes keep working because the rest poses still live in the hidden proxy-shape group, and every modifying action is a single undo.
- **No more weight paint flood** - the one-half mirror used to paint weights into a blendShape with the paint tool and smooth them repeatedly. It now computes the mirrored weight directly from the rest pose's bounding box: 0 on the kept side, 1 on the flipped side, with a smooth transition centred on the symmetry plane. The result is deterministic and does not depend on Maya's paint tool. The new **Seam Gradient %** control (default 10) sets how wide that transition band is.

### Editor UI and fixes

- **Duplicate Neutral button** - a new button directly below **Extract At Pose** duplicates the neutral mesh at rest, with the same error handling and status messages as Extract At Pose.
- **Select base mesh from the System row** - the System selector in the editor controls now has a small head icon next to it: click it to select the active system's base mesh, with a tooltip naming the mesh.
- **New primaries are sorted alphabetically** - adding a primary by hand, through a commit or through a batch commit now inserts it in alphabetical position among its siblings instead of dropping it at the bottom. Folders stay where they are and your existing custom ordering is never reshuffled.
- **Lost channel keyability is repaired automatically** - opening the Blue Steel Editor now restores keyability on face-control shape channels that had lost it, and the editor creates new float attributes as keyable from the start.
- **Adding, removing and renaming shapes is more reliable** - adding a primary creates the face-control attribute before the blendshape target and rolls it back if the target fails; committing/renaming a target always ends up with the intended weight name and cleans up a half-created target with a clear message; removing shapes is faster and no longer trips over already-missing attributes; grouped children are no longer appended twice.
- **Break Connections right-click fix** - the context-menu break-connections action now does what it says.
- **The Primaries search filter sticks** - typing a filter in the Primaries panel no longer gets cleared when the list is rebuilt (extracting shapes, deleting shapes, switching editors); the filter stays applied.

### Build

- **Groundwork for compiled plugins** - a CMake-based setup and a no-op test plug-in now verify that the Maya devkit, compiler and runtime libraries are wired up correctly for a `blueSteel.mll`. Verified by loading and unloading in Maya 2026; no user-visible change yet.

### Docs & tests

- Documentation updated: `docs/ui-structure.md`, `docs/api-editor-structure.md`, the new `docs/shapes_hud_validation.md` (HUD columns, elision, weight ordering and label format), `releases/WIKI.md` and `releases/MMTOOLS_WIKI.md` (Mirror Tools and weight-map transfer).
- New automated tests cover the HUD layout and ordering, the ROM dialog, key navigation, key cues, the S shortcut, face-control key activity, mirrored weight maps, mirror tools helpers, topological symmetry, tree ordering and the mirror dialog lifetime; the work-shapes UI tests were extended. Removed obsolete tests for the old editor collapse and the retired split map system.

<details>
<summary>Full commit list (v1.7.4 → v1.7.6)</summary>

- 0ed573a fix(editor): preserve primaries search filter across list rebuilds
- 2b24b6c feat(editor): add Duplicate Neutral button to lateral toolbar
- d50cc8e Added new icons. Version up
- 57d518b feat(workshapes): add multiply-factor field and link/convert context actions
- d82ada9 fix(editor): harden primary shape add/remove and weight renaming
- f6415cf fix(attrs): create float attributes keyable and repair lost keyability
- 098e532 chore(icons): add head mesh icon SVG source
- be1d2b5 fix(editor): keep face ctrl attributes and harden target creation
- b482643 feat(editor): add base mesh select button to system row
- 3c9d772 refactor(editor): move Create Shapes ROM from the Utilities menu to the tools panel
- a431dbe feat(editor): add Utilities > Create Shapes ROM action and dialog
- 2f513b0 feat(editor): add shape ROM generation and tangent-aware keying
- 6224359 fixed bug on break connections context menu action
- fa4a3c1 Implement keyframe visual cues and keyboard navigation in the editor
- 267fc56 feat(editor): key every face_ctrl channel with S while Blue Steel has focus
- 3b56c3f Shapes HUD: colon-free labels built from (name, value) pairs
- a73a9de feat(hud): improve label/value alignment by splitting into separate columns
- f53e36b feat(hud): order the shapes HUD weights by value, highest first
- 8acb6a6 feat(build): add a CMake Maya plug-in scaffold with a toolchain smoke test
- 12a9484 feat(hud): draw the shapes HUD in Viewport 2.0 with a resizable area
- fcd364f feat(editor): preview the split group map insertion point while dragging
- 626a48e fix(editor): keep the mirror options dialog widgets alive across editor switches
- aa2fa0b feat(split): rewrite the split pipeline around SplitData and a split weight head
- ad5513f feat(blendshape): sample mirrored weight maps on the surface and protect the paint context
- 92d2eb4 feat(blendshape): mirror weight maps on a topological pairing and from the Split Map Editor
- fa619c4 chore: bump version to 1.7.5
- 797936a chore: ignore the local agent permission config
- 241d427 feat(mmtools): port MM Tools mirror tools to Python and PySide
- c9e44ba Integrated alphabetical sorting of new primaries for the UI as well.
- 33bcbee added function to reorder face control's attributes alphabetically

</details>
