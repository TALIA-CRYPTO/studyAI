import os
import asyncio
import sqlite3
import json
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from app.security import SecurityMiddleware
from app.monitoring import MonitoringMiddleware, metrics, enabled as monitoring_enabled, periodic_metrics
from app.routes.auth import router as auth_router
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from app.database import init_db, get_db
from app.services.cloud_config import hosted, validate
from app.services.document_processor import DocumentProcessor
from app.services.embeddings import EmbeddingService
from app.routes.documents import router as documents_router
from app.routes.search import router as search_router
from app.routes.questions import router as questions_router
from app.routes.stats import router as stats_router
from app.routes.reviews import router as reviews_router

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")


def seed_sample_data_if_empty():
    """Seeds the database with high-quality study materials if empty."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS count FROM documents")
        count = cursor.fetchone()["count"]
        if count > 0:
            return  # Already seeded or has user data

        samples = [
            {
                "title": "Operating Systems: Processes, Threads & Scheduling",
                "filename": "Operating_Systems_Notes.txt",
                "file_type": "txt",
                "category": "Computer Science",
                "tags": "OS, Process, Thread, Scheduling, Concurrency",
                "content": """# Operating Systems: Processes, Threads & Scheduling

## 1. What is a Process?
A process is an instance of a computer program in execution. It contains the program code (text section), current activity represented by the program counter and processor registers, a process stack containing temporary data (function parameters, return addresses, local variables), a data section containing global variables, and a heap for dynamically allocated memory.

## 2. Process vs. Thread
A process is an independent execution unit with its own dedicated memory address space. In contrast, a thread is a lightweight execution unit within a process. Multiple threads belonging to the same process share the same memory space, code section, data section, and operating system resources (such as open files and signals). However, each thread maintains its own program counter, register set, and stack.

Key Differences:
- Memory: Processes have independent memory address spaces; threads share the memory space of their parent process.
- Creation Overhead: Creating a new process requires allocating new address space and resources, which is heavy. Creating a thread is much faster and lightweight.
- Context Switching: Switching between processes involves memory mapping and TLB invalidation, making it slower. Thread switching within the same process is significantly faster.
- Fault Isolation: If one process crashes, other processes continue running unaffected. If a thread causes an unhandled memory exception, it may terminate the entire parent process.

## 3. Process States and Lifecycle
During its execution, a process moves through different states:
1. New: The process is being created.
2. Ready: The process is loaded in main memory and waiting to be assigned to a CPU core.
3. Running: Instructions are actively being executed on the CPU.
4. Waiting (Blocked): The process is waiting for some event or I/O operation to complete.
5. Terminated: The process has finished execution and its resources are released.

## 4. CPU Scheduling Algorithms
CPU scheduling is the process by which the operating system decides which ready process is allocated processor time.
Common scheduling algorithms include:
- First-Come, First-Served (FCFS): Non-preemptive scheduling where the process requesting the CPU first is allocated the CPU first. It suffers from the 'convoy effect', where short processes wait behind long CPU-bound processes.
- Shortest Job First (SJF): Allocates the CPU to the process with the smallest CPU burst time. It is provably optimal in minimizing average waiting time, but future burst times are hard to predict.
- Round Robin (RR): Preemptive scheduling designed for time-sharing systems. Each process is assigned a small fixed time slice called a time quantum (typically 10-100 milliseconds). If the process does not complete within its quantum, it is preempted and placed at the back of the ready queue.
- Priority Scheduling: Each process is assigned a priority integer. The CPU is allocated to the process with the highest priority. Starvation of low-priority processes can be prevented using aging (gradually increasing priority over time).
"""
            },
            {
                "title": "Python Object-Oriented Programming (OOP)",
                "filename": "Python_OOP_Guide.txt",
                "file_type": "txt",
                "category": "Programming",
                "tags": "Python, OOP, Polymorphism, Inheritance, Encapsulation",
                "content": """# Python Object-Oriented Programming (OOP)

## 1. Core Principles of OOP
Object-Oriented Programming is a programming paradigm based on the concept of 'objects', which can contain data (attributes) and code (methods). The four fundamental pillars of OOP are:
1. Encapsulation: Bundling data and methods that operate on that data within a single class, while restricting direct access to internal state from outside the object.
2. Abstraction: Hiding internal complexity and exposing only essential interfaces to the user.
3. Inheritance: Mechanism where a new class (subclass/child) derives attributes and behaviors from an existing class (base/parent), promoting code reuse.
4. Polymorphism: The ability of different classes to respond to the same method call in ways specific to their own data types.

## 2. Polymorphism in Python
Polymorphism literally means 'many forms'. In Python, polymorphism allows different object types to be treated through a uniform interface.

Two main forms of polymorphism exist in Python:
- Method Overriding: A subclass provides its own specific implementation of a method that is already defined in its parent class.
- Duck Typing: Python uses dynamic typing following the philosophy: 'If it walks like a duck and quacks like a duck, it is a duck.' As long as an object implements the required method, Python can invoke it without requiring inheritance from an explicit abstract class.

Example in Python:
```python
class Dog:
    def speak(self):
        return "Woof!"

class Cat:
    def speak(self):
        return "Meow!"

def animal_sound(animal):
    print(animal.speak())  # Polymorphic call
```

## 3. Special Dunder Methods
Python classes utilize double-underscore (dunder) methods to define custom object behaviors:
- `__init__(self, ...)`: Constructor method invoked upon object instantiation.
- `__repr__(self)`: Unambiguous string representation of the object, intended for developers and debugging.
- `__str__(self)`: User-friendly string representation of the object used by `print()`.
- `__len__(self)`: Allows objects to support the `len()` function.
"""
            },
            {
                "title": "Database Systems: Normalization & ACID Properties",
                "filename": "Database_Systems.txt",
                "file_type": "txt",
                "category": "Database Systems",
                "tags": "Databases, Normalization, SQL, ACID, 1NF, 2NF, 3NF",
                "content": """# Database Systems: Normalization & ACID Properties

## 1. What is Database Normalization?
Database normalization is the systematic process of organizing data in a relational database to minimize data redundancy and eliminate undesirable update, insertion, and deletion anomalies. Normalization divides large tables into smaller, well-structured tables and uses relationships (foreign keys) to connect them.

## 2. Normal Forms (1NF, 2NF, 3NF, BCNF)
- First Normal Form (1NF): Each column must contain atomic (indivisible) values, and each record must be uniquely identifiable by a primary key. No repeating groups or arrays.
- Second Normal Form (2NF): Must be in 1NF and all non-key attributes must be fully functionally dependent on the entire primary key (eliminates partial key dependencies in composite keys).
- Third Normal Form (3NF): Must be in 2NF and have no transitive dependencies (non-key columns must not depend on other non-key columns). In simple terms: 'Every non-key attribute must provide a fact about the key, the whole key, and nothing but the key.'
- Boyce-Codd Normal Form (BCNF): A stricter version of 3NF where for every functional dependency X -> Y, X must be a super key.

## 3. ACID Properties in Relational Transactions
Relational databases guarantee reliability through ACID properties:
- Atomicity: An entire transaction completes successfully, or all its changes are completely rolled back ('all-or-nothing').
- Consistency: A transaction transitions the database from one valid state to another, preserving all schema constraints, foreign keys, and unique rules.
- Isolation: Concurrent transactions execute independently without interfering with each other's intermediate state.
- Durability: Once a transaction commits, its modifications are permanently recorded in non-volatile storage, surviving system crashes.
"""
            }
        ]

        for s in samples:
            pages = DocumentProcessor.extract_from_text(s["content"])
            full_text = s["content"]
            content_hash = DocumentProcessor.compute_hash(full_text)
            char_count = len(full_text)
            word_count = len(full_text.split())
            chunks_data = DocumentProcessor.chunk_document(pages)

            cursor.execute(
                """
                INSERT INTO documents (title, filename, file_type, category, tags, file_path, char_count, word_count, content_hash)
                VALUES (?, ?, ?, ?, ?, '', ?, ?, ?)
                """,
                (s["title"], s["filename"], s["file_type"], s["category"], s["tags"], char_count, word_count, content_hash)
            )
            doc_id = cursor.lastrowid

            for chunk in chunks_data:
                vec = EmbeddingService.get_local_embedding(chunk["content"])
                cursor.execute(
                    """
                    INSERT INTO document_chunks (document_id, chunk_index, page_number, content, char_count, embedding)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (doc_id, chunk["chunk_index"], chunk["page_number"], chunk["content"], chunk["char_count"], json.dumps(vec))
                )

        # Also seed initial sample questions so history is populated
        initial_q = "What is the difference between process and thread?"
        initial_ans = (
            "### Answer based on **Operating Systems: Processes, Threads & Scheduling**\n\n"
            "According to your study material **[Operating Systems: Processes, Threads & Scheduling, Page 1]**, here is the core comparison:\n\n"
            "- **Memory Isolation:** A process has an independent, dedicated memory address space, whereas threads within the same process share that memory space.\n"
            "- **Overhead:** Creating processes requires allocating address space and OS resources (heavy). Creating threads is lightweight and much faster.\n"
            "- **Context Switching:** Switching between processes is slower because it requires memory mapping and TLB cache invalidation. Thread switching within the same process is substantially faster.\n"
            "- **Fault Tolerance:** If a process crashes, other processes remain unaffected. If an unhandled memory exception occurs in a thread, it can crash the entire parent process.\n\n"
            "---\n"
            "**Verified Sources:**\n"
            "- 📄 **Operating Systems: Processes, Threads & Scheduling** — Section: Chunk 1 (Page 1) — *Relevance: 95%*"
        )
        sources_sample = json.dumps([{
            "document_id": 1,
            "document_title": "Operating Systems: Processes, Threads & Scheduling",
            "chunk_id": 2,
            "chunk_index": 1,
            "page_number": 1,
            "score": 0.95,
            "snippet": "A process is an independent execution unit with its own dedicated memory address space. In contrast, a thread is a lightweight execution unit..."
        }])
        cursor.execute(
            """
            INSERT INTO questions (user_id, question, answer, sources, model_used)
            VALUES (1, ?, ?, ?, 'StudyAI Smart Engine')
            """,
            (initial_q, initial_ans, sources_sample)
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Optional strict production preflight before creating or migrating the database.
    if hosted():
        from app.services.release import verify_runtime_lock, ROOT
        validate()
        verify_runtime_lock()
        verify_runtime_lock(ROOT/"requirements-vercel.lock.txt")
        # Migrations are explicit operator actions, never executed concurrently
        # by serverless cold starts.
        with get_db() as conn:
            conn.execute("SELECT 1 FROM request_windows LIMIT 1").fetchone()
            conn.execute("SELECT revision FROM documents LIMIT 1").fetchone()
            conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
    elif os.getenv("STUDYAI_PRODUCTION_PREFLIGHT") == "1":
        from app.database import DATA_DIR
        from app.services.release import verify_runtime_lock, validate_storage
        verify_runtime_lock()
        validate_storage(DATA_DIR)
    if not hosted():init_db()
    # Sample seeding is disabled for multi-user operation.
    task=asyncio.create_task(periodic_metrics()) if monitoring_enabled() else None
    try:
        yield
    finally:
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            metrics.emit()


app = FastAPI(
    title="StudyAI API",
    description="AI-Powered Personal Knowledge & Study Assistant API",
    version="0.1.0",
    lifespan=lifespan
)

# Same-origin deployment; no wildcard CORS.
app.add_middleware(SecurityMiddleware)
app.add_middleware(MonitoringMiddleware)


@app.exception_handler(RequestValidationError)
async def safe_validation_error(request, exc):
    # Pydantic errors can contain input values including credentials.
    return JSONResponse({"detail":"Invalid request data"}, status_code=422)


@app.exception_handler(sqlite3.OperationalError)
async def safe_database_error(request, exc):
    code = getattr(exc, "sqlite_errorcode", 0)
    if code & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or str(exc) in ("database is locked", "database table is locked"):
        metrics.increment("sqlite_busy")
        return JSONResponse({"detail":"Storage is busy. Try again shortly."}, status_code=503, headers={"Retry-After":"1"})
    metrics.increment("sqlite_error")
    return JSONResponse({"detail":"Storage is temporarily unavailable."}, status_code=500)


# Register API routers
app.include_router(auth_router, prefix="/api")
app.include_router(documents_router, prefix="/api")
app.include_router(search_router, prefix="/api")
app.include_router(questions_router, prefix="/api")
app.include_router(stats_router, prefix="/api")
app.include_router(reviews_router, prefix="/api")


@app.get("/healthz", include_in_schema=False)
def health():
    # Readiness only. No version, database path, account count or document metadata.
    try:
        with get_db() as conn:
            conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
    except sqlite3.Error:
        return JSONResponse({"status":"unavailable"},status_code=503)
    return {"status":"ok"}


# Frontend static files and SPA route
if os.path.exists(FRONTEND_DIR):
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


@app.get("/")
async def serve_index():
    index_path = os.path.join(FRONTEND_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return {
        "message": "StudyAI API is running. Build or place frontend/index.html to view the dashboard.",
        "docs_url": "/docs"
    }
