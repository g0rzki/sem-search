# Document Service

Usługa przechowuje dokumenty i zarządza ich publikacją. Do wyszukiwania trafiają tylko dokumenty opublikowane.

## Uruchomienie i testy

Wymagania: Python 3.12 lub nowszy, PostgreSQL (z `compose.yaml` w katalogu głównym) oraz Redis 7, oba w Dockerze (na macOS np. przez colimę). Bez Redisa API działa, tylko bez cache. Polecenia wykonuje się w katalogu `document-service/`.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q
docker compose -f ../compose.yaml up -d postgres
docker run --name semsearch-redis -p 127.0.0.1:6379:6379 -d redis:7-alpine
.venv/bin/python -m uvicorn app.main:app --port 8101
```

Windows (PowerShell): `python -m venv .venv`, a potem te same polecenia z `.\.venv\Scripts\python.exe` zamiast `.venv/bin/python`.

Dokumentacja API: [Swagger UI](http://localhost:8101/docs). FastAPI definiuje aplikację (endpointy, modele, walidację), a Uvicorn uruchamia ją jako proces nasłuchujący na porcie 8101. Klientem HTTP jest `curl`, Swagger UI albo `TestClient` w testach, który działa bez Uvicorna. Port potwierdza komunikat Uvicorna, `curl -s http://localhost:8101/health` i `lsof -nP -iTCP:8101 -sTCP:LISTEN`.

| Zmienna | Domyślnie | Znaczenie |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/documents` | baza usługi (adres SQLAlchemy; działa też `sqlite:///./documents.db`) |
| `TEST_DATABASE_URL` | brak | baza dla testów; bez niej każdy test dostaje plik SQLite w katalogu tymczasowym |
| `REDIS_URL` | `redis://localhost:6379/0` | serwer Redis dla cache |
| `CACHE_PREFIX` | `semsearch:document-service` | początek kluczy w Redis |
| `CACHE_TTL_SECONDS` | `60` | czas życia wpisu w cache w sekundach |

Zmienne są czytane przy starcie aplikacji, więc po ich zmianie trzeba zatrzymać Uvicorna i uruchomić go ponownie (`--reload` tego nie robi). Przy starcie `Base.metadata.create_all` tworzy brakujące tabele; nie usuwa danych i nie zmienia istniejących kolumn. Dane PostgreSQL są w wolumenie Dockera `postgres_data`, a pliki SQLite w `.gitignore`. Usługa rejestruje się w Eurece jako `DOCUMENT-SERVICE` i odbiera zdarzenia z RabbitMQ (`RABBITMQ_URL`); konfigurację opisuje [README w katalogu głównym](../README.md). Testy nie potrzebują Redisa: każdy dostaje atrapę `MemoryRedis` i własną bazę SQLite w katalogu tymczasowym. Z `TEST_DATABASE_URL=postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/documents_test` te same testy działają na PostgreSQL (baza testowa jest czyszczona przed każdym testem), a dodatkowo uruchamiają się testy z `tests/test_postgres.py`: blokada wiersza przy równoczesnej zmianie statusu i tytuł, który po ujednoliceniu wielkości liter się wydłuża.

## 1. Problem i granice

Użytkownik chce znaleźć dokumenty pasujące znaczeniowo do zapytania, nawet gdy używają innych słów (np. "car" i "vehicle"). Zanim dokument da się wyszukać, autor musi go dodać i opublikować. Autorem może być też skrypt importu; konta użytkowników są poza zakresem. Użytkownik wyszukujący korzysta z search-service.

**Usługa odpowiada za:** przechowywanie dokumentów (tytuł, treść, tagi), walidację i unikalność tytułu, cykl życia dokumentu, listę z filtrem po statusie i stronicowaniem oraz zapis czasu zaindeksowania (`indexed_at`) ze zdarzeń search-service.

**Usługa nie odpowiada za:** embeddingi, indeksy i wyszukiwanie (search-service), konta i uwierzytelnianie, interfejs WWW.

| Pojęcie | Znaczenie | Kto zmienia |
|---|---|---|
| Dokument | tytuł, treść i tagi (np. kategoria arXiv `cs.IR`) | autor przez API usługi |
| Status | etap cyklu życia: `draft`, `published`, `archived` | autor przez zmianę statusu |
| Indeks wyszukiwania | opublikowane dokumenty jako wektory i indeks pełnotekstowy | tylko search-service |
| Zapytanie | tekst, tryb wyszukiwania i liczba wyników | użytkownik wyszukujący |

| Planowana usługa | Odpowiedzialność | Własne dane | Operacje | Potrzebne informacje od innej usługi |
|---|---|---|---|---|
| document-service (port 8101, ta usługa) | dokumenty i ich publikacja | dokumenty ze statusem | lista, szczegóły, dodanie, zmiana statusu | brak |
| search-service (port 8102) | indeksowanie i wyszukiwanie | indeks: kopia tekstu, embedding, indeks pełnotekstowy | synchronizacja indeksu, wyszukiwanie | lista opublikowanych dokumentów |

Podział wynika z odpowiedzialności, a nie z tabel: document-service decyduje, co jest opublikowane, a search-service, jak to przeszukać. Każda usługa zapisuje tylko własne dane. Dokument ma tu status i cykl życia, a w search-service jest tylko wpisem indeksu, więc to dwa osobne konteksty (bounded context).

**Wywołanie z search-service.** Search-service (nadawca) pobiera z document-service (odbiorca) opublikowane dokumenty strona po stronie: `GET /documents?status=published&limit=500&offset=0`, potem kolejne strony z `offset` zwiększonym o `limit`. Odpowiedź `200` to lista dokumentów, jak w sekcji 3. Gdy document-service nie odpowiada, synchronizacja kończy się błędem `503`, a wyszukiwanie działa dalej na istniejącym indeksie. Przy indeksowaniu pojedynczego dokumentu search-service pobiera `GET /documents/{id}`. Kontrakt opisuje [README w katalogu głównym](../README.md).

## 2. Model i reguła biznesowa

| Pole | Typ | Zasady | Kto nadaje |
|---|---|---|---|
| `id` | liczba | kolejne liczby od 1 | serwer |
| `title` | tekst | wymagany, od 1 do 200 znaków, unikalny bez rozróżniania wielkości liter | klient |
| `content` | tekst | wymagany, od 1 do 5000 znaków | klient |
| `tags` | lista tekstów | opcjonalna, najwyżej 10 tagów po 50 znaków | klient |
| `status` | `draft`, `published`, `archived` | nowy dokument ma `draft` | serwer, zmiana przez `PATCH /documents/{id}/status` |
| `indexed_at` | data i czas UTC albo `null` | czas ostatniego zaindeksowania w search-service | serwer, ze zdarzenia `DocumentIndexed` |

Spacje na początku i końcu tekstu są usuwane. Przy tworzeniu klient podaje tylko `title`, `content` i `tags`; podanie `id` lub `status` daje `422`.

**Reguła: cykl życia dokumentu.** Dozwolone przejścia: `draft` do `published`, `draft` do `archived`, `published` do `archived`. Ustawienie tego samego statusu nic nie zmienia. Pozostałe przejścia dają `409`, a nieznany status `422`. Reguła jest sprawdzana przed zmianą danych. Archiwizacja to świadome wycofanie dokumentu z wyszukiwania, więc nie da się jej cofnąć.

- Dozwolone: dokument 1 (`draft`), `PATCH /documents/1/status` z `{"status": "published"}` zwraca `200`.
- Niedozwolone: dokument 3 (`archived`), `PATCH /documents/3/status` z `{"status": "published"}` zwraca `409`, status zostaje `archived`.

**Dane początkowe** (dodawane przy starcie, gdy baza jest pusta): 1 "Dense retrieval with sentence embeddings" (`draft`), 2 "Approximate nearest neighbour search with HNSW graphs" (`published`), 3 "Ranking documents with inverted indexes" (`archived`).

## 3. Kontrakt API

| Metoda | Ścieżka | Znaczenie | Sukces | Błędy |
|---|---|---|---|---|
| GET | `/health` | status i nazwa usługi | 200 | brak |
| GET | `/ready` | gotowość: baza wymagana, cache opcjonalny | 200 (`ok` lub `degraded`) | 503 (`error`) |
| GET | `/documents` | lista; opcjonalnie `status`, `limit` (od 1 do 500, domyślnie 100), `offset` (od 0) | 200 | 422 |
| GET | `/documents/{id}` | szczegóły | 200 | 404, 422 |
| POST | `/documents` | utworzenie dokumentu (`draft`) | 201 | 409, 422 |
| PATCH | `/documents/{id}/status` | zmiana statusu | 200 | 404, 409, 422 |
| POST | `/documents/events/consume` | pobiera z kolejki najwyżej `limit` (od 1 do 1000, domyślnie 50) zdarzeń `DocumentIndexed` i zapisuje `indexed_at` | 200 | 422, 503 |

Przykłady dla danych początkowych, wykonane po kolei:

```text
GET /health -> 200
{"status": "ok", "service": "document-service"}

GET /documents/2 -> 200
{"id": 2, "title": "Approximate nearest neighbour search with HNSW graphs", "content": "Hierarchical navigable small world graphs find close vectors much faster than an exact scan, at the cost of sometimes missing a few true nearest neighbours.", "tags": ["cs.DS", "cs.IR"], "status": "published", "indexed_at": null}

POST /documents {"title": "Hybrid search with keyword and vector scores", "content": "Combining a keyword score with a vector similarity score can find relevant documents that either method misses alone.", "tags": ["cs.IR"]} -> 201
{"id": 4, "title": "Hybrid search with keyword and vector scores", "content": "Combining a keyword score with a vector similarity score can find relevant documents that either method misses alone.", "tags": ["cs.IR"], "status": "draft", "indexed_at": null}

PATCH /documents/1/status {"status": "published"} -> 200
{"id": 1, "title": "Dense retrieval with sentence embeddings", "content": "Sentence embedding models map short texts to dense vectors, so a document can be found by vector similarity even when it uses different words than the query.", "tags": ["cs.IR", "cs.CL"], "status": "published", "indexed_at": null}

GET /documents?status=published&limit=1&offset=1 -> 200
[{"id": 2, "title": "Approximate nearest neighbour search with HNSW graphs", "content": "Hierarchical navigable small world graphs find close vectors much faster than an exact scan, at the cost of sometimes missing a few true nearest neighbours.", "tags": ["cs.DS", "cs.IR"], "status": "published", "indexed_at": null}]

GET /documents/999 -> 404
{"detail": "Document 999 does not exist"}

PATCH /documents/3/status {"status": "published"} -> 409
{"detail": "Cannot change document status from 'archived' to 'published'"}

POST /documents {"title": "hybrid SEARCH with keyword and vector scores", "content": "Another text."} -> 409
{"detail": "Document with title 'hybrid SEARCH with keyword and vector scores' already exists"}

POST /documents {"title": "   ", "content": "Some text."} -> 422
{"detail": [{"type": "string_too_short", "loc": ["body", "title"], "msg": "String should have at least 1 character", "input": "   ", "ctx": {"min_length": 1}}]}
```

Błędy `404` i `409` (`HTTPException`) mają `detail` jako tekst. Błędy `422` (walidacja FastAPI) mają `detail` jako listę, gdzie `loc` wskazuje pole, a `msg` przyczynę. Pusta lista (np. `offset=10`) to `200` i `[]`, a nie `404`.

`GET /documents/{id}` ma nagłówek `X-Cache`: `MISS` (odczyt z bazy i zapis kopii do cache), `HIT` (kopia z cache) albo `BYPASS` (cache niedostępny, odczyt z bazy). Treść odpowiedzi jest taka sama w każdym przypadku. `GET /ready` zwraca np. `{"service": "document-service", "status": "degraded", "database": "ok", "cache": "down"}`.

Dobór kodów: `201`, bo powstaje zasób; `404`, bo nie ma zasobu ze ścieżki; `409`, bo poprawne żądanie koliduje z obecnym stanem (zajęty tytuł, niedozwolone przejście); `422`, bo dane nie spełniają kontraktu niezależnie od stanu.

## 4. Testy i stan danych w pierwszej wersji

Ta sekcja opisuje pierwszą wersję, w której dane były w pamięci procesu. Testy i dowody po przejściu na bazę i cache są w sekcji 7.

Testy w `tests/` dostają nową aplikację z `create_app()` (fixture w `tests/conftest.py`), więc nie zależą od kolejności. Po odrzuconej operacji porównują listę dokumentów ze stanem sprzed żądania. Wynik `.venv/bin/python -m pytest -q` w tej wersji: `17 passed`.

Scenariusze sprawdzono też przez `curl` na serwerze uruchomionym od nowa, po kolei i bez zmian w kodzie. Żądania i ciała są takie jak w sekcji 3.

| Scenariusz | Stan początkowy i dokładne żądanie | Oczekiwany status, treść i stan | Wynik rzeczywisty | Reset danych |
|---|---|---|---|---|
| Health | dane początkowe; `GET /health` | `200`, nazwa usługi | zgodny; `test_health` | niepotrzebny |
| Lista i szczegóły | dane początkowe; `GET /documents`, `GET /documents/2` | `200`, 3 dokumenty, komplet pól | zgodny; `test_list_and_get_seeded_documents` | niepotrzebny |
| Zapis i odczyt | dane początkowe; `POST /documents` (dokument 4), potem `GET /documents/4` | `201`, `draft`; `GET` zwraca te same dane | zgodny; `test_create_then_read` | restart |
| Brak zasobu | `GET /documents/999` | `404`, opis błędu | zgodny; `test_missing_document_returns_404` | niepotrzebny |
| Błędne dane | 4 dokumenty; `POST /documents` z tytułem `"   "` | `422`, `loc` `["body","title"]`; nadal 4 dokumenty | zgodny; `test_invalid_document_is_rejected_without_changing_state` | niepotrzebny |
| Konflikt | 4 dokumenty; `POST /documents` z tytułem "hybrid SEARCH with keyword and vector scores" | `409`; nadal 4 dokumenty | zgodny; `test_duplicate_title_is_rejected_without_changing_state` | niepotrzebny |
| Reguła biznesowa | `PATCH /documents/1/status` i `PATCH /documents/3/status`, oba z `{"status": "published"}` | `200` i `published`; `409` i dokument 3 nadal `archived` | zgodny; `test_allowed_transitions_are_visible_in_next_read`, `test_forbidden_transition_is_rejected_without_changing_state` | restart |
| Restart | po powyższych: `Ctrl+C`, ponowne uruchomienie, `GET /documents/4`, `GET /documents/1` | `404`; dokument 1 znowu `draft`; 3 dokumenty | zgodny | restart sam przywraca dane |

Dane przetrwały między żądaniami, bo obsługuje je ten sam proces i ten sam magazyn w `app.state`. Nie przetrwały restartu, bo magazyn istnieje tylko w pamięci procesu, a nowy proces tworzy go od nowa z danymi początkowymi. To samo robi `--reload` po zmianie kodu.

## 5. Porównanie architektur

```mermaid
flowchart LR
    subgraph M["Monolit: jeden proces"]
        MA["Dokumenty"] -->|"wywołanie w kodzie"| MB["Wyszukiwanie"]
    end
    MA --> MDB[("Wspólna baza, właściciel: cała aplikacja")]
    MB --> MDB
```

```mermaid
flowchart LR
    subgraph MM["Modularny monolit: jeden proces"]
        MMB["Moduł wyszukiwania"] -->|"wywołanie w kodzie"| MMA["Moduł dokumentów"]
    end
    MMA --> MMDA[("Schemat dokumentów, właściciel: moduł dokumentów")]
    MMB --> MMDB[("Schemat indeksu, właściciel: moduł wyszukiwania")]
```

```mermaid
flowchart LR
    subgraph P1["Proces: document-service :8101"]
        DS["Dokumenty i publikacja"]
    end
    subgraph P2["Proces: search-service :8102"]
        SS["Indeks i wyszukiwanie"]
    end
    SS -->|"HTTP GET /documents/{id}"| DS
    DS --> DDB[("Dokumenty, właściciel: document-service")]
    SS --> SDB[("Indeks, właściciel: search-service")]
```

1. *Dlaczego mikrousługa?* Ma jedną odpowiedzialność, własne dane, kontrakt HTTP i osobny proces; można ją uruchomić i wdrożyć bez search-service.
2. *Dlaczego nie tylko klasa lub moduł?* Moduł działa w procesie innej aplikacji i jest wdrażany razem z nią. `models.py`, `repository.py`, `cache.py` i `rules.py` to moduły wewnątrz tej jednej usługi.
3. *System jako monolit?* Jedna aplikacja i jedna baza; publikacja wywołuje indeksowanie w kodzie, w tej samej transakcji.
4. *Co zmienia podział?* HTTP zamiast wywołania funkcji. Dokument jest wyszukiwalny dopiero po synchronizacji. Awaria document-service zatrzymuje synchronizację, ale nie wyszukiwanie; awaria search-service zatrzymuje wyszukiwanie, ale nie dodawanie dokumentów.
5. *Koszty sieci?* Opóźnienie, przekroczenia czasu i częściowe awarie, więc potrzebne są limity czasu i operacje bezpieczne do powtórzenia. Testowanie całości jest trudniejsze.
6. *Czy to uzasadnione?* Dla obecnej skali wystarczyłby modularny monolit. Podział ma sens, bo wyszukiwanie wymaga modelu embeddingów i indeksów, czyli dużo więcej zasobów niż zarządzanie dokumentami, a indeks można przebudować bez zatrzymywania przyjmowania dokumentów.

## 6. Zmiany i decyzje: baza danych i cache

Sekcja opisuje przejście z pamięci procesu na bazę i cache. Później baza zmieniła się z SQLite na PostgreSQL bez zmian w API (pytanie 6 w sekcji 8).

- **Zachowano:** domenę, granice usługi, endpointy, identyfikatory liczbowe, format JSON, kody błędów, regułę cyklu życia, fabrykę `create_app()` i port 8101.
- **Zmieniono:** dane przeniesiono z pamięci procesu do SQLite przez SQLAlchemy 2.0, bo dokumenty i ich statusy muszą przetrwać restart. Wszystkie operacje korzystają z `DocumentRepository` (`app/repository.py`), które otwiera osobną sesję dla każdej operacji. Doszedł cache szczegółów dokumentu w Redis i `GET /ready`.
- **Właściciel danych:** tabelę `documents` zapisuje tylko document-service. Search-service nie pisze do niej i nie czyta jej bezpośrednio, tylko pobiera opublikowane dokumenty przez API. Indeks, embeddingi i zapytania należą do search-service i nie są tu zapisywane.
- **Model:** jedna tabela `documents` bez powiązań: `id` (klucz główny nadawany przez bazę), `title`, `title_key` (tytuł małymi literami, `UNIQUE`), `content`, `tags` (JSON) i `status`. Baza pilnuje unikalności tytułu także przy równoczesnych zapisach, a naruszenie `UNIQUE` daje `409`. Długości pól i dozwolone statusy sprawdza Pydantic, bo SQLite nie egzekwuje `String(n)`; PostgreSQL egzekwuje, dlatego klucz tytułu ma typ `Text` (niektóre znaki zamieniają się wtedy na dwa, np. niemieckie ostre s na "ss"). Później doszły tabele `document_index_status` (czas zaindeksowania, klucz obcy do `documents`) i `processed_events` (identyfikatory przetworzonych zdarzeń); opisuje je [README w katalogu głównym](../README.md).
- **Reguła:** zmiana statusu działa w jednej transakcji: odczyt dokumentu, sprawdzenie przejścia (`app/rules.py`), zmiana i commit. Odrzucone przejście (`409`) albo błąd wycofuje transakcję, więc stan się nie zmienia. Przykłady dozwolonego i odrzuconego przejścia są w sekcji 2.
- **Odczyt w cache:** tylko `GET /documents/{id}`, bo zmiana statusu dotyczy jednego klucza, a nowy dokument nie zmienia istniejących wpisów. Lista nie jest w cache, bo jedna zmiana dotyczyłaby wielu filtrów i stron. Kopia może być nieaktualna najwyżej do końca TTL i tylko po nieudanym unieważnieniu. O tym, co jest opublikowane, decyduje baza. Search-service pobiera przy indeksowaniu właśnie szczegóły dokumentu, więc po nieudanym unieważnieniu mógłby do końca TTL dostać starą kopię.
- **Klucz i TTL:** `{CACHE_PREFIX}:document:{id}`, np. `semsearch:document-service:document:1`, TTL 60 s. W cache trafia odpowiedź API (`model_dump(mode="json")`), a nie obiekt ORM. Wpis jest usuwany po zatwierdzeniu zmiany statusu w bazie; odrzucona zmiana go nie usuwa.

## 7. Dowody: baza i cache

Testy automatyczne (w wersji z bazą i cache `23 passed`; aktualny wynik w [README w katalogu głównym](../README.md)) używają atrapy `MemoryRedis` i osobnej bazy w katalogu tymczasowym. Cztery wymagane testy to: trwałość `test_data_survives_new_app_instance`, HIT/MISS `test_second_read_comes_from_cache`, unieważnienie `test_status_change_invalidates_cached_document` i awaria cache `test_redis_outage_does_not_block_reads_or_writes`. Dodatkowo są `test_failed_invalidation_can_leave_old_value_until_ttl` i dwa testy `/ready` w `tests/test_health.py`. Testy z pierwszej wersji (walidacja, konflikt, reguła, filtr) działają teraz na bazie; test pustego magazynu zastąpił test trwałości. Atrapa nie odmierza czasu, więc wygaśnięcie TTL sprawdzono tylko ręcznie.

Próby ręczne wykonano na rzeczywistym Redis 7.4 (`docker run --name semsearch-redis -p 127.0.0.1:6379:6379 -d redis:7-alpine`, na macOS przez colimę) i Uvicornie na porcie 8101, z nową bazą `DATABASE_URL=sqlite:///./manual-check.db`. Klucz dokumentu 1 to `semsearch:document-service:document:1`; `TTL`, `DEL` i `EXISTS` wykonano przez `docker exec semsearch-redis redis-cli`. Scenariusze szły po kolei, a ciało nowego dokumentu 4 jest takie jak w sekcji 3.

| Scenariusz | Stan początkowy i żądanie | Oczekiwany wynik | Wynik rzeczywisty | Reset |
|---|---|---|---|---|
| Zapis i odczyt po restarcie bez cache | dane początkowe; `PATCH /documents/1/status` z `published`, `POST /documents` (dokument 4); restart Uvicorna; `DEL` kluczy 1 i 4; `GET /documents/1`, `GET /documents/4` | `200` i `MISS`; dokument 1 `published`, dokument 4 istnieje | zgodny: `MISS`, `published`; dokument 4 `draft` | usunięcie pliku bazy |
| Reguła: sukces i odrzucenie bez zmiany | `PATCH /documents/1/status` z `published` (wyżej), `PATCH /documents/3/status` z `published`, `GET /documents/3` | `200`; `409`, dokument 3 nadal `archived` | zgodny: `200`; `409` "Cannot change document status from 'archived' to 'published'"; `archived` | niepotrzebny |
| MISS, potem HIT, liczba odczytów bazy | brak klucza dokumentu 2; dwa razy `GET /documents/2`, `TTL` klucza | `MISS`, potem `HIT` z tą samą treścią; baza czytana raz | zgodny: `MISS`, `HIT`, `TTL` `60`; jeden odczyt repozytorium sprawdza `test_second_read_comes_from_cache` | `DEL` klucza |
| Wygaśnięcie TTL | `CACHE_TTL_SECONDS=5`, brak klucza; `GET /documents/2`, `TTL` od razu i po 6 s, ponowny `GET` | `TTL` najwyżej `5`, potem `-2`, następny odczyt `MISS` | zgodny: `5`, `-2`, `MISS` | wpis wygasa sam |
| Zmiana i unieważnienie | dokument 4 `draft`, brak klucza; dwa razy `GET /documents/4`, `PATCH /documents/4/status` z `published`, `EXISTS` klucza, `GET /documents/4` | `MISS`, `HIT`; po zmianie brak klucza, potem `MISS` i `published` | zgodny: `MISS`, `HIT`, `EXISTS` `0`, `MISS` i `published` | niepotrzebny |
| Awaria GET, SET, DELETE cache | `docker stop semsearch-redis`; `GET /documents/2`, `POST /documents` (dokument 5), `PATCH /documents/5/status` z `published`, `GET /documents/5`, `GET /ready` | odczyty `200` z `BYPASS`; zapisy zatwierdzone; `/ready` `degraded` | zgodny: `BYPASS`, `201`, `200`, `BYPASS` i `published`, `degraded` z HTTP `200`; w logu "Cache unavailable" i "Invalidation failed" | `docker start semsearch-redis`; `/ready` znowu `ok`, następny `GET` `MISS` |
| Przywrócenie Redis, możliwa stara wartość | `CACHE_TTL_SECONDS=300`; `GET /documents/5` (`MISS`, kopia `published`); restart z `REDIS_URL=redis://127.0.0.1:9999/0`; `GET`, `PATCH /documents/5/status` z `archived`; restart z działającym Redis; `GET /documents/5` | `BYPASS`, `PATCH` `200`; potem `HIT` ze starym `published`, a baza ma `archived` | zgodny: `HIT` z `published`; `GET /documents?status=archived` zawiera dokument 5; `TTL` `299` | `DEL` klucza, potem `MISS` i `archived` |

Przy zatrzymanym Redisie zawodzi już odczyt kopii, więc nie dochodzi do jej zapisu. Gdy zawiedzie sam zapis kopii (`SET`), `JsonCache.put` zwraca `False` i odpowiedź dostaje `BYPASS`. Błąd usunięcia (`DELETE`) jest tylko logowany, bo zmiana jest już zatwierdzona w bazie.

## 8. Porównanie i ograniczenia

1. *Co zmieniło się dla klienta API, a co wewnątrz usługi?* Dla klienta dane przetrwają restart i doszły nagłówek `X-Cache` oraz `GET /ready`; ścieżki, JSON i kody błędów są te same. Wewnątrz magazyn w pamięci zastąpiło repozytorium z SQLAlchemy i SQLite, a odczyt szczegółów przechodzi przez cache.
2. *Dlaczego baza i cache nie robią z aplikacji systemu mikrousług?* To nadal jeden proces z jedną odpowiedzialnością. Baza i Redis są zasobami tej usługi, a nie usługami z własnym API i regułami. System mikrousług powstanie dopiero z search-service, który ma własne dane i komunikuje się przez HTTP.
3. *Czy druga usługa powinna pisać do tych samych tabel?* Nie. Mogłaby ominąć regułę cyklu życia, a każda zmiana schematu wymagałaby wspólnego wdrożenia obu usług. Search-service czyta opublikowane dokumenty przez API i zapisuje tylko własny indeks.
4. *Skutki awarii.* Proces aplikacji: API nie odpowiada, ale zatwierdzone dane są w pliku bazy i wracają po restarcie. Redis: odpowiedzi z `BYPASS`, większe obciążenie bazy, `/ready` zwraca `degraded`, a po nieudanym unieważnieniu możliwa jest stara kopia do końca TTL. Baza: `/ready` zwraca `503`, zapisy i odczyty spoza cache kończą się błędem serwera, a cache może jeszcze przez chwilę oddawać kopie szczegółów.
5. *Jakie opóźnienie dopuszcza odbiorca?* Autor dostaje w odpowiedzi stan z bazy, a po udanym unieważnieniu następny odczyt jest aktualny. Opóźnienie do 60 s (TTL) zdarza się tylko po nieudanym unieważnieniu i dotyczy szczegółów jednego dokumentu, co dla czytelnika szczegółów jest dopuszczalne. Search-service przy indeksowaniu też czyta szczegóły z cache, więc w tym samym przypadku mógłby zindeksować dokument według starej kopii; ponowne indeksowanie po wygaśnięciu TTL to naprawia.
6. *Co sprawdzić przy zmianie SQLite na PostgreSQL?* Sterownik i `DATABASE_URL`; ustawienia tylko dla SQLite (`check_same_thread`, `PRAGMA foreign_keys`) są włączane wyłącznie dla adresów `sqlite`. Dalej: typ `JSON` dla tagów (w PostgreSQL raczej `JSONB`), błąd przy wartości dłuższej niż `String(n)`, mapowanie błędu unikalności na `409` oraz migracje zamiast `create_all`. Testy trzeba uruchomić na PostgreSQL, bo ORM nie gwarantuje pełnej zgodności. Przy przejściu na PostgreSQL potrzebne okazały się: sterownik `psycopg`, `pool_pre_ping` (połączenia po restarcie bazy), klucz tytułu jako `Text` i blokada `FOR UPDATE OF documents`, bo PostgreSQL nie blokuje strony złączenia zewnętrznego z `document_index_status`. Wszystkie testy przechodzą na obu bazach; `JSON` dla tagów zostaje, bo tagów nie przeszukuje się w bazie.

Ograniczenia:

- **Nieudane unieważnienie:** commit w bazie i `DEL` w Redis nie są jedną transakcją. Gdy `DEL` zawiedzie, stara kopia zostaje do końca TTL (ostatni scenariusz w sekcji 7). Krótki TTL ogranicza ten czas.
- **Współbieżność:** prosty cache-aside nie daje ścisłej spójności. Odczyt, który pobrał dane z bazy przed zmianą, może zapisać starą kopię już po unieważnieniu. Równoczesne zmiany statusu tego samego dokumentu wykonują się po kolei: zmiana blokuje wiersz (`SELECT ... FOR UPDATE`), więc druga widzi już nowy status (`test_status_change_waits_for_a_concurrent_change_of_the_same_document`).
- **Zmiany schematu:** `create_all` nie zmienia istniejących kolumn, więc zmiana modelu wymaga migracji (np. Alembic) albo nowej bazy.
- **Pozostałe:** dokumentów nie można edytować ani usuwać, a nie ma uwierzytelniania.

Cache jest właściwy dla tego odbiorcy, bo stara kopia szczegółów nie powoduje błędnej decyzji: o publikacji decyduje baza, a reguła cyklu życia zawsze sprawdza stan w bazie, nie w cache.

## 9. Dokumentacja wykorzystana podczas pracy

| Odnośnik do fragmentu | Rozwiązywany problem | Co zastosowano w kodzie | Jak sprawdzono działanie |
|---|---|---|---|
| Pydantic: [StringConstraints](https://pydantic.dev/docs/validation/latest/api/pydantic/types/#pydantic.types.StringConstraints) | `min_length=1` przepuszczał tytuł `"   "` | `StringConstraints(strip_whitespace=True, min_length=1, max_length=200)` w `app/models.py` | test z tytułem `"   "` daje `422`, a lista się nie zmienia |
| FastAPI: [Handling Errors](https://fastapi.tiangolo.com/tutorial/handling-errors/) | zamiana wyjątków magazynu na `404` i `409` z opisem | `raise HTTPException(status_code=..., detail=str(exc))` w `app/main.py` | testy braku zasobu, duplikatu i niedozwolonego przejścia sprawdzają kod i `detail` |
| SQLAlchemy: [Framing out a begin / commit / rollback block](https://docs.sqlalchemy.org/en/20/orm/session_basics.html#framing-out-a-begin-commit-rollback-block) | dodanie dokumentu i zmiana statusu bez częściowego zapisu po błędzie | `with self.sessions.begin() as db:` w `app/repository.py`: poprawne wyjście zatwierdza, wyjątek wycofuje; osobna sesja dla każdej operacji | testy `409` i `422` porównują stan bazy przed i po żądaniu; dwa pierwsze scenariusze w sekcji 7 |
| redis-py: [Retry Helpers](https://redis.readthedocs.io/en/stable/retry.html) | według dokumentacji domyślny `Retry` to 3 ponowienia z rosnącym opóźnieniem, co spowalniałoby API przy awarii Redisa; wartości domyślne zależą od wersji i sposobu tworzenia klienta | `Redis.from_url(..., socket_connect_timeout=0.3, socket_timeout=0.3, retry=Retry(NoBackoff(), 0))` w `app/cache.py` | scenariusze awarii w sekcji 7: odpowiedź od razu z `BYPASS`; `test_redis_outage_does_not_block_reads_or_writes` |

## 10. Autorzy, AI i kolejny etap

- Autor: Piotr Gorzkiewicz
- AI: Claude Opus 5.5 (Anthropic), pomoc przy analizie wymagań oraz szkicu kodu, testów i README, także przy przejściu na SQLite i Redis. Weryfikacja: uruchomienie testów, ręczne sprawdzenie API przez `curl` i ręczne scenariusze z rzeczywistym Redis z sekcji 7.
- Kolejny etap: rejestracja w Eurece, indeksowanie w search-service, bramka API, zdarzenia przez RabbitMQ i wyszukiwanie semantyczne w search-service (PostgreSQL z pgvector) działają (opis w [README w katalogu głównym](../README.md) i w README search-service); dalej synchronizacja całego indeksu, import danych i pomiary.
