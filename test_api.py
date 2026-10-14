import httpx

# Test search
r = httpx.get('http://127.0.0.1:8000/api/search?q=process+scheduling&mode=hybrid&top_k=3')
d = r.json()
print(f"Search Results: {d['total_results']}")
for x in d['results']:
    print(f"  - {x['document_title']} (Score: {x['score']})")

# Test question
r2 = httpx.post('http://127.0.0.1:8000/api/questions', json={"question": "What is polymorphism?"})
d2 = r2.json()
print(f"\nQuestion: {d2['question']}")
print(f"Model: {d2['model_used']}")
print(f"Confidence: {d2['confidence']}")
print(f"Sources: {len(d2['sources'])}")
print(f"Answer (first 200 chars): {d2['answer'][:200]}")
