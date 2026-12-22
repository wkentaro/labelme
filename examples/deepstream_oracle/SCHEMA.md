# DeepStream semantic-oracle schema

This document records the NVIDIA DeepStream import contract for a semantic
oracle. The authoritative sources are:

- `references/semantic-oracles.md` in the DeepStream import-vision-model skill
- `scripts/multitask/validation/validate_semantic_oracle.py`
- `references/multitask/validation.md`

An oracle is category-specific expected output for fixed real-media fixtures.
A model prediction, a rendered overlay, or an unreviewed annotation file is
annotation data. The DeepStream workflow accepts an oracle only after the
validator exits `0` and a later scorer compares runtime output with the
reviewed expected values.

## Document fields

Every oracle is one JSON object.

| Field | Required value |
|---|---|
| `schema_version` | integer `1` |
| `task` | one supported task name or alias listed below |
| `oracle_type` | `ground-truth` or `reviewed` |
| `provenance.source` | non-empty string |
| `provenance.reviewer` | non-empty string when `oracle_type` is `reviewed` |
| `provenance.reviewed_at` | timezone-bearing ISO-8601 timestamp when `oracle_type` is `reviewed` |
| `precision` | non-empty precision name used by the test plan, such as `fp16` |
| `acceptance` | object described below |
| `samples` | array with at least `acceptance.minimum_samples` entries |

`validate_semantic_oracle.py` rewrites a trailing `Z` in `reviewed_at` to
`+00:00` before parsing. A timestamp without a timezone fails validation.

### Task names

The validator accepts these aliases and stores the short name:

| Canonical routed name | Alias also accepted | Validator task |
|---|---|---|
| `object-detection` | `detection` | `detection` |
| `image-classification` | `classification` | `classification` |
| `semantic-segmentation` | `segmentation` | `segmentation` |
| `2d-pose` | `pose`, `keypoints` | `pose` |
| `monocular-depth` | `depth` | `depth` |

### Acceptance object

| Field | Rule |
|---|---|
| `metric` | exact metric for the task |
| `comparator` | exact comparator for the task |
| `threshold` | numeric value that stays at or stricter than the task floor |
| `minimum_samples` | explicit positive integer, never a boolean |

| Task | Metric | Comparator | Floor | Expected payload |
|---|---|---|---|---|
| detection | `map` | `gte` | `0.0` | `expected.boxes` present |
| classification | `top1_accuracy` | `gte` | `1.0` | `expected.class_id` present and non-empty |
| segmentation | `mean_iou` | `gte` | `0.99`, or `0.98` when `precision` is `int8` | `expected.mask` or `expected.mask_path` |
| pose | `pck_oks_agreement` | `gte` | `0.99` | `expected.keypoints` present and non-empty |
| depth | `aligned_rmse_fraction` in the validator; the prose contract names `direct_rmse_fraction` | `lte` | `0.01` | `expected.depth` or `expected.depth_path` |

A stricter model-owned threshold is allowed. A threshold that relaxes the
floor fails validation. Detection is the only task whose expected payload may
be an empty list: `expected.boxes` must be present, and `[]` is valid.

The prose detection contract also requires reviewed IoU, precision, and recall
evidence beside the mAP gate. The structural validator checks the metric name,
comparator, threshold floor, and sample count. The scorer records the observed
metric.

### Sample object

| Field | Rule |
|---|---|
| `fixture_id` | non-empty string, unique inside the document |
| `media.path` | non-empty path of the scored media |
| `media.frame_index` | optional frame identity |
| `media.roi_id` | optional ROI identity |
| `expected` | object containing the task payload |

`mask_path` and `depth_path` must be relative regular files beneath the oracle
document directory. Absolute paths, symlinks, and paths that escape that
directory fail validation.

## Detection oracle example

The validator does not name box keys. The LabelMe design in [DESIGN.md](DESIGN.md)
pins the box object used by this example.

```json
{
  "schema_version": 1,
  "task": "detection",
  "oracle_type": "reviewed",
  "provenance": {
    "source": "labelme reviewed fixture set",
    "reviewer": "reviewer@example.com",
    "reviewed_at": "2026-12-22T13:55:00-06:00"
  },
  "precision": "fp16",
  "acceptance": {
    "metric": "map",
    "comparator": "gte",
    "threshold": 0.5,
    "minimum_samples": 1
  },
  "samples": [
    {
      "fixture_id": "sample-720p-frame-000300",
      "media": {
        "path": "sample_720p.mp4",
        "frame_index": 300
      },
      "expected": {
        "boxes": [
          {
            "class_name": "car",
            "class_id": 2,
            "left": 412.0,
            "top": 288.0,
            "width": 96.0,
            "height": 64.0
          }
        ]
      }
    }
  ]
}
```

The `threshold` value above is an illustration of the field. The test plan
supplies the actual threshold before export. The converter copies that value
and leaves it unchanged.

## Other category payloads

Classification:

```json
{"expected": {"class_id": 3, "top_k": [3, 1, 7]}}
```

Segmentation:

```json
{"expected": {"mask_path": "street-frame-0001-mask.npy"}}
```

Pose:

```json
{"expected": {"keypoints": [[x, y, v], [x, y, v]]}}
```

Keypoint order matches the declared skeleton. Depth records units and the
valid render range in the test plan, and stores the array inline or at
`depth_path`.

## Validation command

```bash
python3 scripts/multitask/validation/validate_semantic_oracle.py \
  oracle.json --task detection
```

| Exit | Status | Meaning |
|---|---|---|
| `0` | `PASS` | The document satisfies the structural contract |
| `2` | `BLOCKED` | The document is missing or invalid |

The command prints JSON with `status`, `task`, `sample_count`, and `errors`.
A structural `PASS` authorizes scoring. It does not claim that a detector
matched the reviewed boxes.

## Status rules used by DeepStream import

| Situation | `semantic_status` | Import consequence |
|---|---|---|
| Oracle absent or invalid | `UNTESTED` or the run is `BLOCKED` | Production acquisition stops |
| Oracle valid and score meets the gate | `PASS` | Semantic certification may continue |
| Oracle valid and score misses the gate | `FAIL` | Keep the threshold and the evidence |
| Diagnostic run with media and no oracle | `UNTESTED` | Status report only |

Missing oracle data stays `BLOCKED` or `UNTESTED`. The workflow records that
gap and leaves the declared threshold in place.

## Libraries and programs in the DeepStream path

| Program or library | Role |
|---|---|
| LabelMe annotation JSON | Human-drawn class and geometry |
| `examples/utils.py` | Reference reader for LabelMe annotation files |
| `validate_semantic_oracle.py` | Structural oracle gate |
| `pycocotools` `COCOeval` with `iouType="bbox"` | Default detection mAP scorer named by this design |
| TorchMetrics `MeanAveragePrecision` | Allowed only when the sidecar names it and the protocol fields match |
| DeepStream `ds-kitti-dump.sh` | Writes detector predictions for later scoring |
| Gst-nvinfereval | Optional DeepStream evaluator when its loaded ground-truth format and AP definition are the declared protocol |

Detector dumps and KITTI prediction files are runtime output. The oracle
stores the reviewed expected boxes.
