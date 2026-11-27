# Search Service

Usługa przechowuje kopię opublikowanych dokumentów (indeks) i odpowiada na zapytania wyszukiwania. Dokumenty pobiera z document-service przez API, odnajdując go w rejestrze Eureka. Konfigurację całego systemu opisuje [README w katalogu głównym](../README.md).

## Uruchomienie i testy

Wymagania: Python 3.12 lub nowszy. Polecenia wykonuje się w katalogu `search-service/`.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m uvicorn app.main:app --port 8102
```

Dokumentacja API: [Swagger UI](http://localhost:8102/docs). Baza: `DATABASE_URL`, domyślnie `sqlite:///./search.db`; tabelę tworzy `create_all` przy starcie. Broker: `RABBITMQ_URL`, domyślnie `amqp://guest:guest@127.0.0.1:5672/%2F`.

## API

| Metoda | Ścieżka | Znaczenie | Sukces | Błędy |
|---|---|---|---|---|
| GET | `/health` | status i nazwa usługi | 200 | brak |
| POST | `/index/documents/{id}` | pobiera dokument z document-service, dodaje go do indeksu albo odświeża kopię, a po zapisie publikuje zdarzenie `DocumentIndexed`; dokument nieopublikowany daje `409` i jest usuwany z indeksu; `503` także przy niedostępnym brokerze (wpis zostaje zapisany) | 200 | 404, 409, 422, 502, 503 |
| GET | `/index/documents/{id}` | wpis indeksu | 200 | 404, 422 |
| GET | `/search` | wyszukiwanie: `q` (od 1 do 200 znaków), `mode` (`keyword`), `k` (od 1 do 50, domyślnie 10) | 200 | 422 |

```text
POST /index/documents/2 -> 200
{"document_id": 2, "title": "Approximate nearest neighbour search with HNSW graphs", "content": "Hierarchical navigable small world graphs find close vectors much faster than an exact scan, at the cost of sometimes missing a few true nearest neighbours.", "tags": ["cs.DS", "cs.IR"], "indexed_at": "2026-11-03T18:12:05.412337Z"}

GET /search?q=vectors%20graphs -> 200
{"query": "vectors graphs", "mode": "keyword", "k": 10, "results": [{"document_id": 2, "title": "Approximate nearest neighbour search with HNSW graphs", "score": 1.0}]}
```

**Wyszukiwanie `keyword`.** Wynik dokumentu to udział słów zapytania, które występują w jego tytule lub treści (od 0 do 1); dokumenty bez żadnego słowa są pomijane, a przy równym wyniku decyduje mniejsze `id`. To prosty punkt odniesienia; tryby oparte na wektorach są planowane.
