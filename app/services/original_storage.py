"""Private immutable originals; database stores opaque object keys, never public URLs."""
import os
from pathlib import Path
import re
import uuid
from app.services.cloud_config import hosted

PREFIX = "blob:studyai/"


def valid_key(ref, user_id):
    return isinstance(ref, str) and re.fullmatch(
        rf"blob:studyai/{int(user_id)}_[0-9a-f]{{32}}\.(?:pdf|txt|md)", ref) is not None


def save(user_id, ext, data, uploads_dir):
    if ext not in (".pdf", ".txt", ".md"):
        raise OSError("Unsupported original type")
    name = f"{int(user_id)}_{uuid.uuid4().hex}{ext}"
    if hosted():
        from vercel.blob import sync
        try:
            stored=sync.put_blob("studyai/" + name, data, access="private", add_random_suffix=False,
                          allow_overwrite=False, content_type="application/octet-stream")
            if stored.pathname != "studyai/" + name:
                raise OSError("Unexpected object key")
        except Exception:
            raise OSError("Private object storage unavailable") from None
        return PREFIX + name
    path = Path(uploads_dir) / name
    created=False
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        created=True
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    except OSError:
        if created:
            try:path.unlink()
            except OSError:pass
        raise OSError("Original storage unavailable") from None
    return str(path)


def remove(ref, user_id, uploads_dir):
    """Only delete a caller-owned, generated reference after its DB commit."""
    if not ref:
        return True
    if hosted():
        if not valid_key(ref, user_id):
            return False
        from vercel.blob import sync
        try:
            sync.delete_blob(ref.removeprefix("blob:"))
            return True
        except Exception:
            return False
    path = Path(ref)
    if path.is_symlink() or path.resolve().parent != Path(uploads_dir).resolve():
        return False
    try:
        path.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def discard_uncommitted(ref, user_id, uploads_dir, *, rollback_confirmed=False):
    # A remote commit can succeed even when its acknowledgement is lost. Never
    # delete a remotely stored original in an ambiguous transaction failure.
    if not hosted() or rollback_confirmed:
        remove(ref, user_id, uploads_dir)
