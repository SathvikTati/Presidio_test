"""Convenience launcher.

Lets you start the server with ``python main.py`` in addition to the canonical
``uvicorn app.main:app --reload``.
"""

from __future__ import annotations

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
    )

