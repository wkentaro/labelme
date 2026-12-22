# Design: LabelMe export for the DeepStream detection workflow

## Decision

LabelMe is the export host for this DeepStream oracle path.

The six candidates were CVAT, Label Studio, FiftyOne, VIA, LabelMe, and
X-AnyLabeling. The selection rule is the shortest open-source patch that can
emit a reviewed detection oracle for DeepStream import.

| Candidate | Repository measured on 2026-12-22 | Why it is a longer patch |
|---|---|---|
| CVAT | `cvat-ai/cvat`, about 406 MB, MIT | Review stages already exist, and the server, job, and export surface is large |
| Label Studio | `HumanSignal/label-studio`, about 2.9 GB, Apache-2.0 | Community export omits reviewer identity; review APIs sit in paid editions |
| FiftyOne | `voxel51/fiftyone`, about 2.4 GB, Apache-2.0 | Dataset platform with its own label store and evaluation stack |
| VIA | `ox-vgg/via`, about 48 MB, BSD-2-Clause | GitHub repository is a mirror of GitLab, and VIA stores no reviewer record |
| X-AnyLabeling | `CVHub520/X-AnyLabeling`, about 253 MB, GPL-3.0 | LabelMe-derived desktop app plus a large model bundle |
| LabelMe | `wkentaro/labelme`, about 74 MB, GPL-3.0 | One annotation file per image, rectangle shapes, and example converters already in-tree |

LabelMe already converts annotation files with example scripts. The DeepStream
patch adds one example converter, one review sidecar, and tests. The GUI,
annotation-file format, and packaged application stay unchanged.

## Scope of the code patch

The patch adds these files and no others:

| Path | Purpose |
|---|---|
| `examples/deepstream_oracle/labelme2deepstream_oracle.py` | Convert reviewed LabelMe rectangles into one detection oracle |
| `examples/deepstream_oracle/review-sidecar.schema.json` | Already specified by this design |
| `tests/examples/test_labelme2deepstream_oracle.py` | Fixture-driven converter tests |
| `examples/deepstream_oracle/fixtures/` | One accepted sample, one rejected sample, and the expected oracle |

The converter is a standard-library Python script plus the LabelMe annotation
reader pattern in `examples/utils.py`. It invokes the NVIDIA validator as a
subprocess when `--validator` is supplied. It does not import DeepStream,
TensorRT, or Qt.

## DeepStream workflow

The import workflow consumes the oracle at intake, before model download,
engine build, or pipeline run.

1. A person extracts the scored frames from the real media named by the test
   plan. For the default detector path that media is `sample_720p.mp4`.
2. The person draws `rectangle` shapes in LabelMe and saves one annotation
   file per frame.
3. A reviewer inspects every scored frame and writes the review sidecar.
4. The converter reads the annotation files, the sidecar, and the DeepStream
   `labels.txt`, then writes `oracle.json`.
5. `validate_semantic_oracle.py oracle.json --task detection` must exit `0`.
6. DeepStream import records the oracle path, oracle SHA-256, and validator
   result in the case evidence.
7. After the detector runs, the scorer compares DeepStream boxes with
   `expected.boxes` and records mAP, IoU matches, precision, and recall.
8. `semantic_status` becomes `PASS` only when the observed mAP is greater than
   or equal to `acceptance.threshold` and every selected sample was scored.

A missing sidecar, a missing reviewer, or a failed validator leaves the import
`BLOCKED` before acquisition.

## Inputs

### Annotation directory

`--annotations` is a directory of LabelMe annotation files. Each scored frame
has exactly one file named by `samples[].labelme_json` in the sidecar.

Each accepted shape used by the converter has:

- `shape_type` equal to `rectangle`
- `label` equal to one class name in `--labels`
- `points` equal to two `[x, y]` corners in pixel coordinates of that image

LabelMe stores the two corners in click order. The converter normalizes them:

```text
left   = min(x0, x1)
top    = min(y0, y1)
right  = max(x0, x1)
bottom = max(y0, y1)
width  = right - left
height = bottom - top
```

`width` and `height` must both be greater than `0`. Coordinates stay in the
pixel space of the annotated image. The converter writes floating-point
numbers and does not round to integers.

Any shape whose `shape_type` is not `rectangle` fails the export. The error
names the annotation file and the shape index.

### Labels file

`--labels` is the DeepStream detector labels file. Line `N`, counting from
`0` after removing blank lines, is `class_id` `N`. The converter maps
`shape.label` to that `class_id` and copies the label string to `class_name`.

A label absent from the file fails the export. The converter does not apply
the VOC sentinels `__ignore__` and `_background_` unless those strings are
themselves DeepStream class names.

### Review sidecar

`--sidecar` is one JSON object that validates against
`review-sidecar.schema.json`. The sidecar is the review record. LabelMe
annotation files do not store reviewer identity or review time, so the
sidecar supplies those fields.

Required sidecar fields:

| Field | Rule |
|---|---|
| `schema_version` | `1` |
| `oracle_type` | `reviewed` for this workflow |
| `provenance.source` | non-empty string naming the labeling job and the media |
| `provenance.reviewer` | non-empty reviewer identity |
| `provenance.reviewed_at` | ISO-8601 timestamp with `Z` or a numeric offset |
| `precision` | precision declared by the DeepStream test plan |
| `acceptance.metric` | `map` |
| `acceptance.comparator` | `gte` |
| `acceptance.threshold` | number supplied by the test plan, at least `0.0` |
| `acceptance.minimum_samples` | positive integer |
| `acceptance.protocol.evaluator` | `pycocotools` |
| `acceptance.protocol.iou_type` | `bbox` |
| `acceptance.protocol.iou_thresholds` | `0.50:0.05:0.95` |
| `acceptance.protocol.max_detections` | `100` |
| `acceptance.protocol.class_match` | `class_id` |
| `labels_sha256` | lowercase hex SHA-256 of `--labels` |
| `samples` | one entry per scored frame |

Each sidecar sample contains:

| Field | Rule |
|---|---|
| `fixture_id` | unique non-empty string |
| `labelme_json` | basename of the annotation file inside `--annotations` |
| `annotation_sha256` | lowercase hex SHA-256 of that annotation file |
| `image_sha256` | lowercase hex SHA-256 of the annotated image |
| `media.path` | path written into the oracle, matching the media DeepStream scores |
| `media.frame_index` | zero-based decoded frame index |
| `media.width` | annotated image width in pixels |
| `media.height` | annotated image height in pixels |
| `review_decision` | `accepted` |

`review_decision` has one passing value: `accepted`. Any other value fails
the export. The converter does not infer acceptance from a saved annotation
file, an image flag, or an AI-assist shape.

The sidecar sample count must be at least `acceptance.minimum_samples`.
`fixture_id` values must be unique. `labelme_json` values must be unique.

### Frame identity

`media.frame_index` is zero-based and names the frame DeepStream decoded from
`media.path`. The person who extracts frames records that index in the
sidecar. The converter does not parse a frame index from the LabelMe file
name.

When the scored input is a still image, `media.path` is that image and
`media.frame_index` is omitted.

When the decoder requires a transcoded derivative, `media.path` names the
derivative DeepStream scores, and `provenance.source` names both file hashes.

## Output oracle

`--output` receives one detection oracle. The converter writes the file only
after every check in this design passes, then replaces the destination
atomically.

Copied fields:

- `schema_version`: `1`
- `task`: `detection`
- `oracle_type`, `provenance`, `precision`, and `acceptance` from the sidecar
- one `samples[]` entry per sidecar sample

Each output box is:

```json
{
  "class_name": "car",
  "class_id": 2,
  "left": 412.0,
  "top": 288.0,
  "width": 96.0,
  "height": 64.0
}
```

Box order follows the annotation-file shape order after non-rectangle shapes
have already failed the export. A reviewed frame with no rectangles writes
`"boxes": []`.

The converter copies `acceptance.protocol` into the oracle. The NVIDIA
validator ignores unknown acceptance keys and still checks `metric`,
`comparator`, `threshold`, and `minimum_samples`.

The converter also writes `oracle.json.sha256` beside the oracle, containing
the lowercase hex SHA-256 of the oracle bytes.

## Checks that fail the export

The converter exits `2` and writes no oracle when any check fails. It prints
every error.

1. Sidecar JSON is unreadable or fails `review-sidecar.schema.json`.
2. `oracle_type` is not `reviewed`.
3. `reviewed_at` has no timezone.
4. `acceptance.threshold` is below `0.0`.
5. `--labels` hash differs from `labels_sha256`.
6. A sidecar annotation file is missing, or its hash differs from
   `annotation_sha256`.
7. The annotated image hash differs from `image_sha256`.
8. Annotation `imageWidth` or `imageHeight` differs from the sidecar sample.
9. A shape is not a rectangle, has a label absent from `--labels`, or has
   non-positive width or height.
10. A box extends outside `[0, width]` by x or `[0, height]` by y. The
    converter clips nothing.
11. `fixture_id` values collide.
12. Sample count is below `minimum_samples`.
13. `--validator` is set and `validate_semantic_oracle.py` exits nonzero.

Checks 6 through 8 bind the reviewed geometry to the exact files the reviewer
accepted. A later edit of an annotation file requires a new review and a new
sidecar.

## Scoring contract

The converter does not compute mAP. Scoring happens after DeepStream writes
predictions.

The declared scorer is `pycocotools.cocoeval.COCOeval` with:

- `iouType` set to `bbox`
- IoU thresholds `0.50:0.05:0.95`
- at most `100` detections per sample
- category match on `class_id`
- prediction boxes converted to COCO `[x, y, width, height]` in the same
  pixel space as `expected.boxes`
- prediction score taken from DeepStream `detectionConfidence`

The scorer writes, for every `fixture_id`:

- observed `map`
- precision and recall at the test-plan score threshold
- each match IoU
- oracle SHA-256
- structured-output SHA-256
- `PASS` when observed `map >= acceptance.threshold`
- `FAIL` when the score is lower

`minimum_samples` counts scored frames. Every selected sample is included in
the mAP calculation. The gate uses the predeclared threshold.

DeepStream KITTI dumps are predictions. Their class names and
`left top width height` values are converted into the scorer input. They are
never copied into `expected.boxes`.

## Command line

```text
labelme2deepstream_oracle.py
  --annotations DIR
  --sidecar FILE
  --labels FILE
  --output FILE
  [--validator FILE]
```

| Exit | Meaning |
|---|---|
| `0` | Oracle written and, when `--validator` is set, structural validation passed |
| `2` | Input, review, geometry, or validator check failed |

## Tests required before the code patch is complete

The test file covers these cases with checked-in fixtures:

1. Two rectangle corners in reverse click order become one normalized box.
2. An accepted sidecar writes an oracle that
   `validate_semantic_oracle.py --task detection` accepts.
3. A missing `reviewer` fails.
4. A `reviewed_at` value without a timezone fails.
5. `review_decision` other than `accepted` fails.
6. A polygon shape fails.
7. An annotation hash mismatch fails.
8. A box outside the image fails.
9. An empty reviewed frame writes `"boxes": []`.
10. Sample count below `minimum_samples` fails.

The tests use temporary directories and do not launch the LabelMe GUI.

## Non-goals for this patch

- No change to the LabelMe GUI or annotation-file format.
- No classification, segmentation, pose, or depth export.
- No automatic acceptance of AI-assist shapes.
- No mAP computation inside the converter.
- No download of DeepStream models or media.

## Implementation order

1. Keep this design, the schema document, and the sidecar JSON Schema.
2. Add the converter and fixtures.
3. Add the tests listed above.
4. Run the LabelMe test suite.
5. Use the converter on reviewed frames from the scored media, validate the
   oracle, and only then resume DeepStream import.
