"""Superseded by the pipeline in the private ``skelf-ml`` repository (``scripts/ml/``).

This script used to build and fit the first version of the risk model. The
pipeline that replaced it is:

    python -m scripts.ml.sources
    python -m scripts.ml.dataset --stage positives
    python -m scripts.ml.dataset --stage negatives
    python -m scripts.ml.train

See the README in the private ``skelf-ml`` repository.
"""

from __future__ import annotations

import sys


def main() -> int:
    print(__doc__.strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
