# Search Service

Usługa przechowuje kopię opublikowanych dokumentów wraz z ich embeddingami (indeks) i odpowiada na zapytania wyszukiwania. Dokumenty pobiera z document-service przez API, odnajdując go w rejestrze Eureka. Konfigurację całego systemu opisuje [README w katalogu głównym](../README.md).

## Uruchomienie i testy

Wymagania: Python 3.12 lub nowszy i PostgreSQL z pgvector (`compose.yaml` w katalogu głównym). Polecenia wykonuje się w katalogu `search-service/`.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q
docker compose -f ../compose.yaml up -d postgres
.venv/bin/python -m uvicorn app.main:app --port 8102
```

Dokumentacja API: [Swagger UI](http://localhost:8102/docs), w Docker Compose przez bramkę pod `http://127.0.0.1:8080/swagger/search-service/docs` (zmienna `DOCS_PREFIX`). Baza: `DATABASE_URL`, domyślnie `postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/search`; przy starcie usługa tworzy rozszerzenie `vector`, tabelę i indeksy. Model: `EMBEDDING_MODEL`, domyślnie `sentence-transformers/all-MiniLM-L6-v2`, pobierany przy pierwszym starcie i ładowany raz na proces. Broker: `RABBITMQ_URL`, domyślnie `amqp://guest:guest@127.0.0.1:5672/%2F`.

## API

| Metoda | Ścieżka | Znaczenie | Sukces | Błędy |
|---|---|---|---|---|
| GET | `/health` | status i nazwa usługi | 200 | brak |
| POST | `/index/documents/{id}` | pobiera dokument z document-service, liczy embedding z tytułu i treści, dodaje dokument do indeksu albo odświeża kopię, a po zapisie publikuje zdarzenie `DocumentIndexed`; dokument nieopublikowany daje `409` i jest usuwany z indeksu; `503` także przy niedostępnym brokerze (wpis zostaje zapisany) | 200 | 404, 409, 422, 502, 503 |
| GET | `/index/documents/{id}` | wpis indeksu | 200 | 404, 422 |
| POST | `/index/sync` | dopasowuje indeks do opublikowanych dokumentów: dokłada najwyżej `batch` brakujących (od 1 do 2000, domyślnie 500) i usuwa niepublikowane; z `max_documents` zostawia tylko tyle opublikowanych dokumentów o najmniejszych `id` (podzbiór kolekcji do pomiarów skali); po zapisie publikuje `DocumentIndexed` dla każdego dodanego | 200 | 422, 502, 503 |
| GET | `/index/stats` | liczba wpisów, parametry indeksu HNSW (`m`, `ef_construction`) i rozmiary tabeli oraz indeksów HNSW i GIN w bajtach | 200 | brak |
| POST | `/index/hnsw` | buduje indeks HNSW od nowa z ciała `{"m": 16, "ef_construction": 64}` (`m` od 2 do 100, `ef_construction` od 4 do 1000 i co najmniej `2 * m`): usuwa indeks, przepisuje tabelę (`VACUUM FULL`, po usunięciu wielu wpisów tabela jest mniejsza) i mierzy sam `CREATE INDEX`; zwraca parametry, `build_ms`, liczbę wpisów i rozmiar indeksu | 200 | 422 |
| GET | `/search` | wyszukiwanie: `q` (od 1 do 200 znaków), `mode` (`hnsw` domyślnie, `exact`, `keyword`), `k` (od 1 do 50, domyślnie 10), `ef_search` (od 1 do 1000, tylko dla `hnsw`, nie mniejsze niż `k`) | 200 | 422 |

```text
POST /index/documents/2 -> 200
{"document_id": 2, "title": "Approximate nearest neighbour search with HNSW graphs", "content": "Hierarchical navigable small world graphs find close vectors much faster than an exact scan, at the cost of sometimes missing a few true nearest neighbours.", "tags": ["cs.DS", "cs.IR"], "indexed_at": "2026-11-29T17:20:41.902113Z"}

GET /search?q=vectors%20graphs&mode=keyword -> 200
{"query": "vectors graphs", "mode": "keyword", "k": 10, "ef_search": null, "results": [{"document_id": 2, "title": "Approximate nearest neighbour search with HNSW graphs", "score": 0.3}], "timings_ms": {"embedding": 0.0, "database": 0.705, "total": 1.16}}

GET /search?q=graphs&mode=exact&ef_search=40 -> 422
{"detail": "ef_search applies only to mode hnsw"}

POST /index/sync?batch=2 -> 200   (5 opublikowanych dokumentów, pusty indeks)
{"published": 5, "target": 5, "indexed": 2, "removed": 0, "remaining": 3, "entries": 2}
```

**Indeks.** Tabela `index_entries` trzyma kopię tytułu, treści i tagów, czas indeksowania, embedding (`vector(384)`, model all-MiniLM-L6-v2, wektor znormalizowany) liczony z tekstu "tytuł. treść" oraz kolumnę `search_text` typu `tsvector`, którą PostgreSQL wylicza sam z tytułu i treści (słownik `english`: rdzenie słów, bez słów pomijanych). Embedding ma indeks HNSW z odległością kosinusową (`m` 16, `ef_construction` 64, wartości domyślne pgvector), a `search_text` indeks GIN.

**Tryby wyszukiwania.** Wszystkie trzy działają na tej samej tabeli i w tej samej bazie, więc porównanie jest uczciwe.

| Tryb | Jak działa | Wynik (`score`) |
|---|---|---|
| `hnsw` | zapytanie zamienione na wektor tym samym modelem; `ORDER BY embedding <=> wektor LIMIT k` z indeksem HNSW (przybliżone najbliższe sąsiedztwo); przed zapytaniem `enable_seqscan` wyłączone w transakcji, żeby planista użył indeksu także dla małej tabeli, i `hnsw.ef_search` (większe znajduje więcej prawdziwych sąsiadów, ale wolniej). Skan HNSW zwraca najwyżej `ef_search` wierszy, więc bez podanej wartości usługa ustawia 40 (wartość domyślna pgvector) albo `k`, gdy jest większe, a `ef_search` mniejsze niż `k` daje `422` | podobieństwo kosinusowe, od -1 do 1 |
| `exact` | ten sam wektor i to samo zapytanie SQL, ale z `enable_indexscan` wyłączonym w transakcji, więc PostgreSQL porównuje zapytanie z każdym wierszem (dokładne sąsiedztwo, punkt odniesienia dla `recall@10`) | podobieństwo kosinusowe |
| `keyword` | pełnotekstowe wyszukiwanie PostgreSQL, opis niżej; zapytanie nie jest zamieniane na wektor | `ts_rank_cd` |

Ustawienia są ustawiane przez `set_config(..., true)`, czyli tylko w transakcji danego zapytania. Odpowiedź podaje czasy w milisekundach mierzone w usłudze: `embedding` (zamiana zapytania na wektor, 0 dla `keyword`), `database` (ustawienia i zapytanie SQL) i `total` (cała obsługa żądania). Różnica między czasem zmierzonym przez klienta a `total` to narzut HTTP.

**Wyszukiwanie `keyword`.** Pełnotekstowe wyszukiwanie PostgreSQL: dokument musi zawierać co najmniej jedno słowo zapytania (słowa z `plainto_tsquery` połączone przez OR), a kolejność ustala `ts_rank_cd`, który premiuje więcej i bliżej położonych dopasowań; przy równym wyniku decyduje mniejsze `id`. Wymóg wszystkich słów naraz dawałby przy zapytaniach w języku naturalnym często pusty wynik. Zapytanie z samych słów pomijanych (np. "the and") daje pustą listę.

**Testy.** Testy API używają atrap: repozytorium indeksu w pamięci (`MemoryIndexRepository`) i modelu (`FakeEncoder`, który zamienia słowa na wektor), więc nie potrzebują PostgreSQL ani pobierania modelu. `tests/test_sync.py` sprawdza synchronizację: strony listy, partie, usuwanie niepublikowanych, `max_documents` i błędy zależności, a `tests/test_admin.py` walidację parametrów HNSW. SQL indeksu sprawdza `tests/test_postgres.py` na prawdziwym PostgreSQL z pgvector, gdy ustawiona jest `TEST_DATABASE_URL` (np. baza `search_test` z `compose.yaml`): indeksy HNSW i GIN, embedding i wyliczany `tsvector`, ranking i rdzenie słów w trybie `keyword`, najbliższe wektory w trybach `hnsw` i `exact`, plan zapytania (`hnsw` używa indeksu, `exact` czyta całą tabelę), zasięg ustawień tylko do transakcji, przebudowa HNSW z innymi parametrami i zmniejszenie tabeli po usunięciu wpisów, operacje na wielu wpisach i synchronizacja oraz publikacja zdarzenia dopiero po commicie, widocznym z innej sesji.
