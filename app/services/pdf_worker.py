"""Dedicated PDF extraction subprocess; never logs input or parsed contents."""
import json
import sys


def main():
    try:
        import resource
        # POSIX-only resource limits. Timeout is enforced by the parent on all OSes.
        resource.setrlimit(resource.RLIMIT_AS,(384*1024*1024,384*1024*1024))
        resource.setrlimit(resource.RLIMIT_CPU,(10,10))
        resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    except ImportError:
        pass
    from app.services.document_processor import DocumentProcessor
    try:
        content=sys.stdin.buffer.read(DocumentProcessor.MAX_FILE_SIZE+1)
        if len(content)>DocumentProcessor.MAX_FILE_SIZE:
            return 1
        result=DocumentProcessor.extract_from_pdf(content)
        sys.stdout.write(json.dumps(result,ensure_ascii=True))
        return 0
    except Exception:
        return 1


if __name__=="__main__":
    sys.exit(main())
