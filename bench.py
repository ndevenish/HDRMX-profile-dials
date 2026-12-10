#!/usr/bin/env python3
"""Entry point: python3 bench.py ...  (or ./bench)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hdrbench.cli import main  # noqa: E402

sys.exit(main())
