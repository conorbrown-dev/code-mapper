"""Run Code Mapper straight from a copy of this repo, with nothing installed:

    python path/to/code-mapper --app 5000
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from code_mapper.cli import main  # noqa: E402

sys.exit(main())
