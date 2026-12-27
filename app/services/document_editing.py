"""Optimistic owner-scoped edits; immutable citation identities for changed chunks."""
import os
import json
import uuid
from pathlib import Path
from fastapi import HTTPException
from app.database import get_db
from app.services.document_processor import DocumentProcessor
from app.services.embeddings import EmbeddingService
from app.services.text_relevance import sentences, looks_like_instruction


def enabled():
    return os.getenv("STUDYAI_DOCUMENT_EDITING")=="1"


def owned(conn,user_id,document_id):
    doc=conn.execute("SELECT * FROM documents WHERE id=? AND user_id=?",(document_id,user_id)).fetchone()
    if not doc:raise HTTPException(404,"Document unavailable")
    return dict(doc)


def chunks(conn,user_id,doc_id):
    return [dict(row) for row in conn.execute("""SELECT c.* FROM document_chunks c JOIN documents d ON d.id=c.document_id
        WHERE d.id=? AND d.user_id=? ORDER BY c.chunk_index,c.id""",(doc_id,user_id))]


def reconstruct(doc,rows):
    # Only recover notes whose exact stored boundaries and hash can be verified.
    if doc["file_type"]!="note" or not rows:return None
    text=rows[0]["content"]
    for row in rows[1:]:
        if len(text)<100 or text[-100:]!=row["content"][:100]:return None
        text+=row["content"][100:]
    if len(text)!=doc["char_count"] or DocumentProcessor.compute_hash(text)!=doc["content_hash"]:return None
    if [r["content"] for r in DocumentProcessor.chunk_document([{"page_number":1,"text":text}])]!=[r["content"] for r in rows]:return None
    return text


def view(conn,user_id,document_id):
    doc=owned(conn,user_id,document_id)
    text=reconstruct(doc,chunks(conn,user_id,document_id)) if doc["file_type"]=="note" else None
    return {k:doc[k] for k in ("id","title","category","tags","file_type","revision")} | {"content":text,"can_edit_content":text is not None}


def prepare_replacement(old,pages):
    new=DocumentProcessor.chunk_document(pages)
    if not new:raise HTTPException(400,"Document contains no text")
    prior={r["content"]:r["embedding"] for r in old}
    for chunk in new:
        embedding=prior.get(chunk["content"])
        chunk["embedding"]=embedding if embedding and EmbeddingService.decode_local_embedding(embedding) is not None else json.dumps(EmbeddingService.get_local_embedding(chunk["content"]))
    return new


def update_chunks(conn,document_id,old,new):
    # Keep chunk IDs only for byte-identical passages in the same location.
    by_location={(r["chunk_index"],r["page_number"],r["content"]):r["id"] for r in old}
    kept=set(); targets=[]
    for chunk in new:
        key=(chunk["chunk_index"],chunk["page_number"],chunk["content"])
        chunk_id=by_location.get(key)
        if chunk_id is not None:kept.add(chunk_id)
        else:
            chunk_id=conn.execute("""INSERT INTO document_chunks(document_id,chunk_index,page_number,content,char_count,embedding)
                VALUES(?,?,?,?,?,?)""",(document_id,chunk["chunk_index"],chunk["page_number"],chunk["content"],chunk["char_count"],chunk["embedding"])).lastrowid
        targets.append((chunk_id,{q for q in sentences(chunk["content"]) if not looks_like_instruction(q)}))
    obsolete=[r["id"] for r in old if r["id"] not in kept]
    # Reattach only exact surviving answers to their current source; changed
    # answers are removed by cascade, never silently rescheduled.
    for chunk_id in obsolete:
        for card in conn.execute("SELECT id,answer FROM review_cards WHERE chunk_id=?",(chunk_id,)).fetchall():
            target=next((cid for cid,quotes in targets if card["answer"] in quotes),None)
            if target is not None:
                conn.execute("UPDATE review_cards SET chunk_id=? WHERE id=?",(target,card["id"]))
        conn.execute("DELETE FROM document_chunks WHERE id=? AND document_id=?",(chunk_id,document_id))


def edit(user_id,document_id,payload):
    with get_db() as conn:
        conn.execute("BEGIN")
        doc=owned(conn,user_id,document_id)
        old=chunks(conn,user_id,document_id)
    if doc["revision"]!=payload.revision:raise HTTPException(409,"Document changed. Reload before editing.")
    fields=payload.model_dump(exclude_unset=True,exclude={"revision"})
    if any(value is None for value in fields.values()):raise HTTPException(422,"Null fields are not accepted")
    meta={key:fields.get(key,doc[key]) for key in ("title","category","tags")}
    meta["title"]=meta["title"].strip();meta["category"]=meta["category"].strip()
    if not meta["title"] or not meta["category"]:raise HTTPException(400,"Title and category cannot be blank")
    new=None
    text=None
    if "content" in fields:
        original=reconstruct(doc,old)
        if original is None:raise HTTPException(409,"Only verifiable text notes can be edited")
        text=DocumentProcessor.clean_text(fields["content"])
        if not text or not text.strip():raise HTTPException(400,"Note content cannot be empty")
        if text!=original:
            new=prepare_replacement(old,[{"page_number":1,"text":text}])
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current=owned(conn,user_id,document_id)
        if current["revision"]!=payload.revision:raise HTTPException(409,"Document changed. Reload before editing.")
        if new is None and all(doc[k]==v for k,v in meta.items()):
            return view(conn,user_id,document_id)
        if new is not None:
            digest=DocumentProcessor.compute_hash(text)
            if conn.execute("SELECT 1 FROM documents WHERE user_id=? AND content_hash=? AND id<>?",(user_id,digest,document_id)).fetchone():
                raise HTTPException(409,"Document already exists in your library")
            update_chunks(conn,document_id,old,new)
            conn.execute("UPDATE documents SET char_count=?,word_count=?,content_hash=? WHERE id=? AND user_id=?",
                         (len(text),len(text.split()),digest,document_id,user_id))
        conn.execute("UPDATE documents SET title=?,category=?,tags=?,revision=revision+1 WHERE id=? AND user_id=? AND revision=?",
                     (meta["title"],meta["category"],meta["tags"],document_id,user_id,payload.revision))
        return view(conn,user_id,document_id)

def replace_upload(user_id,document_id,revision,filename,ext,file_bytes,file_type,pages,text,uploads_dir):
    with get_db() as conn:
        conn.execute("BEGIN")
        doc=owned(conn,user_id,document_id)
        old=chunks(conn,user_id,document_id)
    if doc["revision"]!=revision or doc["file_type"]=="note":
        raise HTTPException(409,"Document unavailable for file replacement")
    new=prepare_replacement(old,pages)
    digest=DocumentProcessor.compute_hash(text)
    path=Path(uploads_dir)/f"{user_id}_{uuid.uuid4().hex}{ext}"
    created=False;committed=False
    try:
        try:
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            created=True
            with os.fdopen(fd,"wb") as f:
                f.write(file_bytes);f.flush();os.fsync(f.fileno())
        except OSError:
            raise HTTPException(500,"Failed to store replacement") from None
        with get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current=owned(conn,user_id,document_id)
            if current["revision"]!=revision:raise HTTPException(409,"Document changed. Reload before replacing.")
            if conn.execute("SELECT 1 FROM documents WHERE user_id=? AND content_hash=? AND id<>?",(user_id,digest,document_id)).fetchone():
                raise HTTPException(409,"Document already exists in your library")
            update_chunks(conn,document_id,old,new)
            conn.execute("""UPDATE documents SET filename=?,file_type=?,file_path=?,char_count=?,word_count=?,content_hash=?,revision=revision+1
                WHERE id=? AND user_id=? AND revision=?""",(filename,file_type,str(path),len(text),len(text.split()),digest,document_id,user_id,revision))
            previous=doc["file_path"]
            shared=bool(previous and conn.execute("SELECT 1 FROM documents WHERE file_path=?",(previous,)).fetchone())
            result=view(conn,user_id,document_id)
        committed=True
        # New file and index are committed first. Never follow symlinks or remove shared originals.
        result["original_cleanup_pending"]=False
        if previous and not shared:
            if Path(previous).resolve().parent==Path(uploads_dir).resolve() and not Path(previous).is_symlink():
                try:Path(previous).unlink()
                except FileNotFoundError:pass
                except OSError:result["original_cleanup_pending"]=True
            else:result["original_cleanup_pending"]=True
        return result
    finally:
        if created and not committed:
            try:path.unlink()
            except OSError:pass
