"""Sync static/ assets to public/static/ so Vercel CDN serves /static/* automatically."""

from pathlib import Path
import shutil

BASE_DIR = Path(__file__).resolve().parent.parent
SRC_STATIC = BASE_DIR / "static"
PUBLIC_STATIC = BASE_DIR / "public" / "static"


def sync_static_to_public() -> int:
    """Mirror every file under static/ to public/static/, removing stale extras."""
    if not SRC_STATIC.is_dir():
        raise FileNotFoundError(f"Source static directory not found: {SRC_STATIC}")

    if PUBLIC_STATIC.exists():
        shutil.rmtree(PUBLIC_STATIC)
    PUBLIC_STATIC.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SRC_STATIC, PUBLIC_STATIC)
    return sum(1 for p in PUBLIC_STATIC.rglob("*") if p.is_file())


if __name__ == "__main__":
    count = sync_static_to_public()
    print(f"Synced {count} static file(s) from static/ to public/static/.")
