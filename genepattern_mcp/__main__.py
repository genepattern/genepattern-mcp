"""python -m genepattern_mcp serve|login ... (the same as the genepattern-mcp command)."""
import sys

from .cli import main

sys.exit(main())
