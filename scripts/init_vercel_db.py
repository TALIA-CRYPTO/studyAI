"""Create the schema on a confirmed empty Turso libSQL database only."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services.cloud_config import hosted, validate
from app.database import get_db, init_db
from app.services.release import verify_runtime_lock, ROOT


def initialize():
    if not hosted():
        raise ValueError("Explicit hosted mode required")
    validate()
    verify_runtime_lock()
    verify_runtime_lock(ROOT/"requirements-vercel.lock.txt")
    with get_db() as conn:
        if conn.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%' LIMIT 1").fetchone():
            raise ValueError("Refusing to initialize a nonempty database")
    init_db()


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirmed-empty",action="store_true",required=True,
                        help="I have selected a dedicated empty Turso database, never an existing student database")
    parser.parse_args()
    try:
        initialize()
    except Exception:
        print("Initialization refused or failed. Verify the dedicated empty database and configuration.",file=sys.stderr)
        sys.exit(1)
    print("Dedicated empty database schema initialized.")
