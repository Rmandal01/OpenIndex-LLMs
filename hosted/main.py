"""The gateway's entry point on Vercel. `page/` is a copy of apps/frontend/dist, made when deploying."""

import os
from pathlib import Path

from cloud import VercelCloud
from gateway import create_app

app = create_app(os.environ, VercelCloud(os.environ.get("INDEX_SANDBOX", "index")), Path(__file__).parent / "page")
