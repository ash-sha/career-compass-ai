# Archived SSC prototype

This directory preserves the previous FastAPI backend, dependency list and environment template for reference. [README.original.md](README.original.md) records the previous setup and architecture. The active project direction lives in the [root README](../../README.md).

## Optional local demo

Run from the repository root using the existing virtual environment. In a fresh environment, install the archived requirements only if running this demo.

```sh
PYTHONPATH=archive/legacy-prototype SSC_DATA_DIR="$PWD/data" .venv/bin/python -c '
from pathlib import Path
import uvicorn
from backend import main

# Resolve old catalogue paths from the project root after moving the package.
main.PROJECT_ROOT = Path.cwd()
uvicorn.run(main.app, host="127.0.0.1", port=8000)
'
```

Serve the frontend separately using the command in the root README. The demo uses the local SSC CSVs and Chroma index. Chat additionally requires Ollama with the configured models. The archived matcher needs a reviewed JSON catalogue, which was absent in the audited checkout. The historical queue builder writes a draft output and is outside the read-only demo procedure.
