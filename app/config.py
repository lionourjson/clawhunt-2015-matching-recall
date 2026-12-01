"""Application configuration is supplied exclusively through environment variables."""
import os


APP_ENV = os.getenv("APP_ENV", "dev")
DATABASE_URL = os.getenv("APP_DATABASE_URL", "")
DATABASE_ADMIN_URL = os.getenv("APP_DATABASE_ADMIN_URL", "")
HOST = os.getenv("APP_HOST", "127.0.0.1")
PORT = int(os.getenv("APP_PORT", "8000"))

if not DATABASE_URL:
    raise RuntimeError("APP_DATABASE_URL must be set")
