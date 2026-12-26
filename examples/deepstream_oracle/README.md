# DeepStream semantic-oracle example

This example specifies how LabelMe annotation files become a reviewed
NVIDIA DeepStream detection oracle. The current pull request adds the
schema and the design specification. The converter named in the design is
the follow-on code change.

## Documents

- [SCHEMA.md](SCHEMA.md) records the DeepStream semantic-oracle contract
  enforced by `validate_semantic_oracle.py`.
- [DESIGN.md](DESIGN.md) specifies the LabelMe export path, review sidecar,
  box mapping, mAP gate, and DeepStream intake checks.
- [review-sidecar.schema.json](review-sidecar.schema.json) is the JSON Schema
  for the review record the converter must read.

## Why this example lives in LabelMe

LabelMe already stores one annotation file per image, draws `rectangle`
shapes, and converts those files with scripts under `examples/`, including
`examples/bbox_detection/labelme2voc.py`. A DeepStream oracle export follows
that same example-script pattern.

## Intended command after the converter lands

```bash
python examples/deepstream_oracle/labelme2deepstream_oracle.py \
  --annotations path/to/annotation_dir \
  --sidecar path/to/review-sidecar.json \
  --labels path/to/deepstream-labels.txt \
  --output path/to/oracle.json
```

The command writes `oracle.json` only after every design check passes. It
then runs the NVIDIA validator:

```bash
python3 validate_semantic_oracle.py path/to/oracle.json --task detection
```

Exit `0` means the oracle document is structurally valid. Semantic `PASS`
still requires a later DeepStream score against the reviewed boxes.
