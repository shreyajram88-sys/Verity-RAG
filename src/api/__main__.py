"""Start the API and its worker:  .\\.venv\\Scripts\\python.exe -m src.api"""

import logging

import uvicorn

from src.api.app import create_app
from src.config import get_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
uvicorn.run(create_app(), host="127.0.0.1", port=get_settings().api_port)
