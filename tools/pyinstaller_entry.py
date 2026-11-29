from __future__ import annotations

import multiprocessing
import sys

if sys.platform == "win32":
    import onnxruntime  # noqa: F401

from labelme.__main__ import main


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()