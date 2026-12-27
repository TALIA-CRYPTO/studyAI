"""Compare exact scoped ranking at synthetic corpus sizes without production data."""
import asyncio,os,sqlite3,time,statistics,tracemalloc,json,sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from app.services.search import SearchService

@contextmanager
def fixture(size):
    conn=sqlite3.connect(':memory:');conn.row_factory=sqlite3.Row
    try:
        conn.executescript("""CREATE TABLE documents(id INTEGER PRIMARY KEY,user_id INTEGER,title TEXT,category TEXT,tags TEXT);
        CREATE TABLE document_chunks(id INTEGER PRIMARY KEY,document_id INTEGER,chunk_index INTEGER,page_number INTEGER,content TEXT,embedding TEXT);
        CREATE INDEX owner ON documents(user_id,id);CREATE INDEX chunks ON document_chunks(document_id);
        INSERT INTO documents VALUES(1,1,'Study corpus','Science',''),(2,1,'Other corpus','Other',''),(3,2,'Foreign','Science','');""")
        conn.executemany("INSERT INTO document_chunks VALUES(?,?,?,?,?,?)",((i+1,1 if i%2 else 2,i,1,f'Synthetic record {i}: orbital period is measured in days. Angular frequency relates to the period. '+'Archive material. '*25,'x'*1000) for i in range(size)))
        conn.execute("INSERT INTO document_chunks VALUES(?,?,?,?,?,?)",(size+1,3,0,1,'Synthetic orbital period and angular frequency private source',''))
        yield conn
    finally:conn.close()

def run():
    results=[]
    with patch.dict(os.environ,{'STUDYAI_SEMANTIC_RETRIEVAL':'1','STUDYAI_MULTI_DOCUMENT':'1'}):
        for size in (100,1000,5000):
            with fixture(size) as conn:
                runs={}
                outputs={}
                for name,flag in [('scan','0'),('bounded','1')]:
                    with patch.dict(os.environ,{'STUDYAI_BOUNDED_RETRIEVAL':flag}):
                        def search():return asyncio.run(SearchService.search_chunks(conn,'Give orbital period and angular frequency.',1,top_k=4))
                        times=[]
                        for _ in range(3):
                            start=time.perf_counter();outputs[name]=search();times.append((time.perf_counter()-start)*1000)
                        tracemalloc.start()
                        search()
                        _,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
                        runs[name]={'median_ms':round(statistics.median(times),3),'python_peak_bytes':peak}
                results.append({'owned_chunks':size,'identical_rankings':outputs['scan']==outputs['bounded'],**runs})
    return results

if __name__=='__main__':
    Path(sys.argv[1]).write_text(json.dumps(run(),indent=2)+'\n')
