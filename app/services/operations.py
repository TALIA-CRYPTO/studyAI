"""Offline operator utilities. Stop all app processes before backup or restore."""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import urlsplit

DB_NAME = "studyai.db"
MANIFEST = "manifest.json"


def readonly(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError("Database missing or unsafe")
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=3)


def verify_database(path):
    with closing(readonly(Path(path))) as conn:
        if conn.execute("PRAGMA integrity_check").fetchone() != ("ok",) or conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Database integrity verification failed")


def storage_status(data_dir):
    usage=shutil.disk_usage(data_dir)
    return {"free_bytes":usage.free,"total_bytes":usage.total}


def preflight(data_dir):
    origin = os.getenv("STUDYAI_ORIGIN", "")
    try:
        parsed = urlsplit(origin)
        valid = (parsed.scheme == "https" and bool(parsed.hostname) and not parsed.username
                 and not parsed.password and not parsed.path and not parsed.query and not parsed.fragment
                 and parsed.port != 0 and not any(c.isspace() for c in origin))
    except ValueError:
        valid = False
    if not valid or os.getenv("STUDYAI_INSECURE_HTTP") == "1":
        raise ValueError("Production requires an exact HTTPS origin and secure cookies")
    if os.getenv("WEB_CONCURRENCY", "1") != "1":
        raise ValueError("Production currently requires one worker")
    data_dir = Path(data_dir)
    if not data_dir.is_dir() or data_dir.is_symlink():
        raise ValueError("Private data directory required")
    if os.name=="posix" and stat.S_IMODE(data_dir.stat().st_mode)&0o077:
        raise ValueError("Data directory must not be accessible by group or others")
    status=storage_status(data_dir)
    if status["free_bytes"] < 64*1024*1024:
        raise ValueError("Insufficient free storage")
    return status


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source,"sha256").hexdigest()


@contextmanager
def new_directory(path):
    # Never replace an existing directory or follow a destination symlink.
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        raise ValueError("Destination must not exist") from None
    try:
        yield
    except BaseException:
        shutil.rmtree(path)
        raise


def copy_private(source, dest):
    if not source.is_file() or source.is_symlink():
        raise ValueError("Missing or unsafe original")
    with source.open("rb") as input_file, os.fdopen(os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"wb") as output:
        shutil.copyfileobj(input_file,output)


def references(db):
    with closing(readonly(db)) as conn:
        return [row[0] for row in conn.execute("SELECT DISTINCT file_path FROM documents WHERE file_path IS NOT NULL AND file_path<>''")]


def backup(source, destination):
    source,destination=Path(source).absolute(),Path(destination).absolute()
    if source.resolve() in destination.resolve().parents:
        raise ValueError("Backup must be outside source")
    uploads=source/"uploads"
    if uploads.is_symlink():
        raise ValueError("Unsafe upload directory")
    verify_database(source/DB_NAME)
    with new_directory(destination):
        target=destination/DB_NAME
        with closing(readonly(source/DB_NAME)) as src, closing(sqlite3.connect(target)) as dst:
            os.chmod(target,0o600)
            src.backup(dst)
        verify_database(target)
        (destination/"uploads").mkdir(mode=0o700)
        files={DB_NAME:digest(target)}
        for value in references(target):
            path=Path(value)
            if path.parent.resolve()!=uploads.resolve() or path.is_symlink() or path.name in ("",".",".."):
                raise ValueError("Original outside upload directory")
            name="uploads/"+path.name
            if name not in files:
                copy_private(path,destination/name)
                files[name]=digest(destination/name)
        with os.fdopen(os.open(destination/MANIFEST,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w") as f:
            json.dump({"version":1,"files":files},f)


def restore(source,destination):
    source,destination=Path(source).absolute(),Path(destination).absolute()
    if source.is_symlink() or (source/"uploads").is_symlink() or (source/MANIFEST).is_symlink():
        raise ValueError("Unsafe backup")
    if source.resolve() in destination.resolve().parents:
        raise ValueError("Restore must be outside backup")
    with (source/MANIFEST).open() as manifest:
        data=json.load(manifest)
    files=data.get("files",{})
    if data.get("version")!=1 or not isinstance(files,dict) or DB_NAME not in files:
        raise ValueError("Invalid backup manifest")
    for name,expected in files.items():
        path=Path(name)
        if name!=DB_NAME and (len(path.parts)!=2 or path.parts[0]!="uploads" or path.parts[1] in (".","..")):
            raise ValueError("Invalid backup entry")
        file=source/name
        if not file.is_file() or file.is_symlink() or digest(file)!=expected:
            raise ValueError("Backup checksum verification failed")
    verify_database(source/DB_NAME)
    paths=references(source/DB_NAME)
    if any("uploads/"+Path(value).name not in files for value in paths):
        raise ValueError("Incomplete backup")
    with new_directory(destination):
        (destination/"uploads").mkdir(mode=0o700)
        for name in files:
            copy_private(source/name,destination/name)
            if digest(destination/name)!=files[name]:
                raise ValueError("Backup changed during restore")
        with closing(sqlite3.connect(destination/DB_NAME)) as conn, conn:
            for value in paths:
                conn.execute("UPDATE documents SET file_path=? WHERE file_path=?",(str(destination/"uploads"/Path(value).name),value))
            # Do not restore authenticated browser sessions from an older snapshot.
            conn.execute("DELETE FROM sessions")
        verify_database(destination/DB_NAME)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["backup","restore","check","preflight"])
    parser.add_argument("source",type=Path)
    parser.add_argument("destination",type=Path,nargs="?")
    args=parser.parse_args()
    try:
        if args.action in ("backup","restore"):
            if args.destination is None: parser.error("destination required")
            (backup if args.action=="backup" else restore)(args.source,args.destination)
        elif args.action=="check":
            verify_database(args.source/DB_NAME)
            print(json.dumps(storage_status(args.source)))
        else: print(json.dumps(preflight(args.source)))
    except (ValueError,OSError,sqlite3.Error):
        parser.exit(1,"Operation failed; check configuration, integrity and permissions.\n")
    print("Operation completed.")


if __name__=="__main__":
    main()
