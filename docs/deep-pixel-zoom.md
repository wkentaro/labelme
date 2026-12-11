# Deep Zoomed-In Pixel Editing

`labelme` includes a set of zoom and canvas features for inspecting and annotating individual pixel variations with polygons and boxes.

## Features

### 1. 6400% Deep Zoom (64×)

- The zoom ceiling in `ZoomWidget` (`labelme/_widgets/_zoom_widget.py`) is raised from `1000%` (`10×`) to `6400%` (`64×`) via `MAX_ZOOM`.
- Zooming works with `Ctrl+Wheel` / `Cmd+Wheel`, `Ctrl++` / `Ctrl+-`, or by typing a percentage directly into the toolbar zoom box and pressing `Enter`.
- The dynamic minimum zoom floor for oversized images (`MainWindow._update_zoom_floor`) is unchanged.

### 2. Crisp Nearest-Neighbor Pixel Rendering

- At `100%` zoom (`scale >= 1.0`) and above, `Canvas._draw_pixmap_layer` (`labelme/_widgets/_canvas.py`) disables `SmoothPixmapTransform` so individual image pixels render as sharp, unblurred squares.
- Below `100%` zoom (`scale < 1.0`), smooth scaling remains active for clean downsampled previews.
- Vector antialiasing remains enabled for shape outlines and vertices at all zoom levels.

### 3. Automatic Pixel Grid (≥ 800%)

- Once zoomed to `800%` or higher (`PIXEL_GRID_MIN_SCALE = 8.0`), `Canvas._draw_pixel_grid_layer` automatically draws subtle 1-pixel grid lines along integer image-pixel boundaries.
- Grid lines are clipped strictly to `visibleRegion() & _dirty_rect` and drawn in a single batched `drawLines()` call so panning and repainting stay fast on large images.

### 4. Toggleable Snap to Pixel (Automatic at ≥ 800%)

- When enabled (`canvas.snap_to_pixel: true`, on by default), zooming to `800%` or higher automatically snaps:
  - New polygon and box vertices (`Canvas._start_new_shape`)
  - Active drawing previews (`Canvas._project_drawing_pos_into_image`)
  - Dragged vertices in edit mode (`Canvas._bounded_move_vertex`)
  - The canvas crosshair (`Canvas._draw_crosshair_layer`)
- Coordinates snap to integer pixel edges (`round(x), round(y)`), so a rectangle around pixel `(x, y)` spans `[x, x + 1] × [y, y + 1]` cleanly without sub-pixel drift.
- Below `800%`, snapping is inactive so standard annotation behavior is unchanged.
- Toggle on/off at any time via:
  - **View → Snap to Pixel**
  - **Settings → Drawing and canvas → Snap to pixel when zoomed in**
  - Config key: `canvas.snap_to_pixel` in `default_config.yaml` / `~/.labelmerc` (or CLI `--config '{canvas: {snap_to_pixel: false}}'`).

### 5. Live RGB Value Readout

- `MainWindow._update_status_stats` (`labelme/_app.py`) and `StatusStats` (`labelme/_widgets/_status.py`) display the pixel's `RGB r, g, b` value alongside its `(x, y)` coordinates in the bottom-right status bar whenever the pointer is within image bounds.
- When the pointer moves outside the image, the RGB suffix is omitted while coordinates remain visible.
- `StatusStats` reserves width for the full `x / y / RGB` readout so the status bar layout does not shift horizontally as values change.

## Usage & Verification

Run the local development build on any image or directory:

```bash
.venv/bin/python -m labelme tests/data/raw/2011_000003.jpg
```

Run the targeted tests covering these features:

```bash
.venv/bin/python -m pytest \
  tests/unit/widgets/_zoom_widget/value_test.py \
  tests/e2e/zoom_test.py \
  tests/e2e/status_bar_messages_test.py \
  tests/e2e/settings_test.py \
  tests/e2e/menu_conventions_test.py
```
