"""A small stand-in for cloud object storage (S3, MinIO, Azure Blob).

Each object is written as a file under a zone folder. Next to it we keep a
manifest with a SHA-256 checksum and a record count, which is what the central
ingestion service checks before it trusts a file. In the cloud the manifest
would be object metadata and the checksum would be the Content-MD5 or
x-amz-checksum header.
"""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def put_object(zone_dir: Path, key: str, data: bytes, records: int, extra: dict | None = None) -> Path:
    """Write an object and its manifest. Returns the object path."""
    path = zone_dir / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    manifest = {
        "key": key,
        "bytes": len(data),
        "records": records,
        "sha256": sha256_bytes(data),
        "written_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if extra:
        manifest.update(extra)
    path.with_name(path.name + ".manifest.json").write_text(json.dumps(manifest, indent=2))
    return path


def list_objects(zone_dir: Path, prefix: str = "") -> list[Path]:
    base = zone_dir / prefix
    if not base.exists():
        return []
    return sorted(p for p in base.rglob("*") if p.is_file() and not p.name.endswith(".manifest.json"))


def read_manifest(obj_path: Path) -> dict:
    return json.loads(obj_path.with_name(obj_path.name + ".manifest.json").read_text())


def verify_object(obj_path: Path) -> tuple[bool, str]:
    """Check that an object matches its manifest. Returns (ok, reason)."""
    mpath = obj_path.with_name(obj_path.name + ".manifest.json")
    if not mpath.exists():
        return False, "manifest missing"
    manifest = json.loads(mpath.read_text())
    actual = sha256_bytes(obj_path.read_bytes())
    if actual != manifest["sha256"]:
        return False, "checksum mismatch"
    return True, "ok"
