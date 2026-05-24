import os

import uvicorn

from app.config import get_settings


def main():
    s = get_settings()
    reload = os.getenv("RELOAD", "0") in ("1", "true", "True")
    uvicorn.run("app.main:app", host=s.host, port=s.port, reload=reload)


if __name__ == "__main__":
    main()
