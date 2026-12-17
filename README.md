# SemSearch

Wyszukiwarka dokumentów, która dopasowuje wyniki do znaczenia zapytania, a nie tylko do słów kluczowych. System składa się z niezależnych usług komunikujących się przez HTTP.

| Katalog | Zawartość |
|---|---|
| [`document-service/`](document-service/README.md) | przechowywanie dokumentów i zarządzanie ich publikacją (port 8101) |
| [`search-service/`](search-service/README.md) | indeks opublikowanych dokumentów i wyszukiwanie (port 8102) |
| `eureka-server/` | rejestr usług Spring Cloud Netflix Eureka (port 8761) |
| `gateway/` | bramka API Spring Cloud Gateway, jedyny adres dla klientów (port 8080) |
| `tests/integration/` | testy wysyłające żądania przez działającą bramkę |
| `scripts/` | import abstraktów arXiv przez API |
| `data/sample-1k.jsonl` | 1000 abstraktów z próby do szybkiego startu bez pobierania danych z Kaggle |
| `benchmark/` | pomiary trybów wyszukiwania przez API i ich wyniki |
| `compose.yaml`, `postgres/` | cały system w kontenerach; PostgreSQL z rozszerzeniem pgvector i osobnymi bazami usług |

Do działania potrzebne są też PostgreSQL (bazy usług), Redis (cache document-service) i RabbitMQ (zdarzenia między usługami).

## Usługi i granice odpowiedzialności

| Usługa | Odpowiedzialność | Właściciel danych | Nazwa w Eurece | Port |
|---|---|---|---|---:|
| document-service | dokumenty, walidacja, cykl życia (publikacja), czas zaindeksowania | tabele `documents`, `document_index_status` i `processed_events` w bazie `documents` (PostgreSQL) oraz cache dokumentów w Redis | `DOCUMENT-SERVICE` | 8101 |
| search-service | indeks opublikowanych dokumentów i wyszukiwanie | tabela `index_entries` w bazie `search` (PostgreSQL z pgvector): kopia tekstu, embedding, indeks pełnotekstowy | `SEARCH-SERVICE` | 8102 |
| eureka-server | rejestr instancji: nazwa, adres, port, stan | brak danych domenowych | nie rejestruje się | 8761 |
| gateway | jedyny adres dla klientów: trasy `/api/...` do usług, strona (GUI) | brak danych | `API-GATEWAY` | 8080 |

O tym, czy dokument jest opublikowany, decyduje document-service. Search-service nie czyta jego bazy: pobiera dokument przez API i zapisuje własną kopię tytułu, treści i tagów, bo potrzebuje ich do wyszukiwania i wyświetlania wyników, oraz liczy z nich embedding. Każda usługa ma własną bazę i zapisuje tylko do niej.

## Uruchomienie

Są dwa sposoby. Cały system w Docker Compose to sposób podstawowy: jedno polecenie buduje obrazy i uruchamia wszystkie kontenery. Uruchomienie na hoście (usługi w terminalach, w Dockerze tylko infrastruktura) służy do pracy nad kodem, testów i pomiarów.

### Docker Compose

Wymagania: Docker z Compose v2 (np. colima, co najmniej 4 GB pamięci dla maszyny wirtualnej: `colima start --memory 4`). Pierwsze budowanie trwa kilka minut, bo obraz search-service pobiera PyTorch i model. Kontenery z uruchomienia na hoście (`semsearch-eureka`, `semsearch-redis`, `semsearch-rabbitmq`) trzeba najpierw zatrzymać, bo zajmują te same porty.

```bash
docker stop semsearch-eureka semsearch-redis semsearch-rabbitmq
docker compose up --build -d
docker compose ps
```

Wszystkie kontenery mają być `running`, a te z healthcheckiem `healthy`. Potem: strona http://127.0.0.1:8080/, panel rejestru http://127.0.0.1:8761/, panel RabbitMQ http://127.0.0.1:15672/. Zatrzymanie: `docker compose down` (dane zostają w wolumenach) albo `docker compose down -v` (usuwa też wolumeny, czyli dane).

### Na hoście

Wymagania: Python 3.12, JDK 21 i Maven 3.9 lub nowszy dla bramki (na macOS `brew install openjdk@21 maven`) oraz Docker (np. colima) dla PostgreSQL, rejestru, Redisa i RabbitMQ. Rejestr można też uruchomić bez Dockera: `cd eureka-server && mvn spring-boot:run`. Wersje: FastAPI i SQLAlchemy jak w plikach `requirements.txt` usług, `py-eureka-client` 0.13.3, `pika` 1.5 (zakres `>=1.3,<2.0`), RabbitMQ 3.13 (obraz `rabbitmq:3.13-management-alpine`), rejestr i bramka na Spring Boot 4.1.1 i Spring Cloud 2025.1.3.

Kolejność: PostgreSQL, Redis, RabbitMQ, rejestr, document-service, search-service, bramka. Każdą usługę uruchamia się w osobnym terminalu, w jej katalogu, bez `--reload`, bo zmiana zmiennych wymaga ponownego uruchomienia procesu. Środowisko `.venv` każdej usługi tworzy się raz: `python3.12 -m venv .venv` i `.venv/bin/python -m pip install -r requirements.txt` w jej katalogu.

```bash
# katalog główny repozytorium
docker compose up -d postgres
docker run --name semsearch-redis -p 127.0.0.1:6379:6379 -d redis:7-alpine
docker run --name semsearch-rabbitmq -p 127.0.0.1:5672:5672 -p 127.0.0.1:15672:15672 -d rabbitmq:3.13-management-alpine
docker build -t semsearch-eureka eureka-server
docker run --name semsearch-eureka -p 127.0.0.1:8761:8761 -d semsearch-eureka

# terminal 2, katalog document-service
.venv/bin/python -m uvicorn app.main:app --port 8101

# terminal 3, katalog search-service
.venv/bin/python -m uvicorn app.main:app --port 8102

# terminal 4, katalog gateway
mvn spring-boot:run
```

Panel rejestru: http://127.0.0.1:8761/. Widoczne powinny być trzy aplikacje jako `UP`: `DOCUMENT-SERVICE`, `SEARCH-SERVICE` i `API-GATEWAY`. Bramka rejestruje się tylko po to, żeby panel pokazywał cały działający system; nikt nie wywołuje jej po nazwie z rejestru. Jej stan sprawdza też `curl -s http://127.0.0.1:8080/health` (`"status":"ok"`, `"service":"api-gateway"`). Zatrzymanie: `Ctrl+C` w terminalach bramki i usług (klient wyrejestrowuje instancję), potem `docker stop semsearch-eureka semsearch-rabbitmq semsearch-redis` i `docker compose stop` (dane zostają w wolumenie `postgres_data`; `docker compose down -v` je usuwa). Panel RabbitMQ: http://127.0.0.1:15672/ (`guest` / `guest`), zakładki Exchanges i Queues.

| Zmienna | document-service | search-service | Znaczenie |
|---|---|---|---|
| `EUREKA_SERVER_URL` | `http://127.0.0.1:8761` | `http://127.0.0.1:8761` | adres rejestru bez `/eureka` (klient dodaje `eureka_context="/eureka"`) |
| `SERVICE_NAME` | `DOCUMENT-SERVICE` | `SEARCH-SERVICE` | nazwa usługi w rejestrze |
| `SERVICE_PORT` | `8101` | `8102` | port zgłaszany do rejestru, musi być równy `--port` Uvicorna |
| `INSTANCE_IP` | `127.0.0.1` | `127.0.0.1` | adres osiągalny dla innych procesów |
| `INSTANCE_HOST` | `localhost` | `localhost` | nazwa hosta w zgłoszeniu; klient łączy się z instancją przez nią |
| `DATABASE_URL` | `postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/documents` | `postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/search` | baza usługi |
| `EMBEDDING_MODEL` | nie dotyczy | `sentence-transformers/all-MiniLM-L6-v2` | model embeddingów (wektory 384) |
| `RABBITMQ_URL` | `amqp://guest:guest@127.0.0.1:5672/%2F` | to samo | broker zdarzeń |

Bramka: `GATEWAY_PORT` (domyślnie `8080`), `GATEWAY_EUREKA_URL` (domyślnie `http://127.0.0.1:8761/eureka/`; klient Spring wymaga końcowego `/eureka/`) i `INSTANCE_IP` (adres zgłaszany do rejestru, domyślnie `127.0.0.1`). Zmiana `application.yml` wymaga ponownego uruchomienia bramki.

| Plik | Co ustawia |
|---|---|
| `compose.yaml` | kontenery całego systemu: obrazy, zmienne środowiskowe, healthchecki, kolejność startu (`depends_on`), wolumeny `postgres_data` i `rabbitmq_data`, porty na hoście |
| `postgres/init.sql` | bazy `documents`, `search` i ich testowe odpowiedniki; wykonywany tylko przy pustym wolumenie |
| `document-service/app/main.py` | domyślne `DATABASE_URL` (baza `documents`), `REDIS_URL`, `CACHE_PREFIX`, `CACHE_TTL_SECONDS` |
| `search-service/app/main.py`, `app/embeddings.py`, `app/db_models.py` | domyślne `DATABASE_URL` (baza `search`) i `EMBEDDING_MODEL`; parametry HNSW `m` i `ef_construction` |
| `*/app/discovery.py` | klient Eureki usługi: `EUREKA_SERVER_URL`, `SERVICE_NAME`, `SERVICE_PORT`, `INSTANCE_IP`, `INSTANCE_HOST` |
| `*/app/messaging.py`, `*/app/main.py` | `RABBITMQ_URL` i wymiennik `semsearch.events` (`messaging.py`), klucz `document.indexed` i kolejka `document-service.index-events` (`main.py`) |
| `document-service/Dockerfile`, `search-service/Dockerfile` | obrazy usług: Python 3.12 slim, Uvicorn na `0.0.0.0`; obraz search-service zawiera PyTorch w wersji CPU i model all-MiniLM-L6-v2 (start bez internetu) |
| `gateway/Dockerfile`, `eureka-server/Dockerfile` | obrazy bramki i rejestru budowane wieloetapowo: Maven buduje jar, obraz końcowy ma tylko JRE 21 i jar |
| `*/.dockerignore` | pliki pomijane przy budowaniu obrazu: `.venv`, cache, testy, lokalne bazy, `.env`, `target/` |
| `gateway/src/main/resources/application.yml` | port i adres bramki, trasy, limity czasu, nagłówek `X-Gateway`, rejestracja w Eurece |
| `gateway/src/main/resources/static/index.html` | strona (GUI) |
| `eureka-server/src/main/resources/application.yml` | port rejestru 8761; rejestr sam się nie rejestruje |
| `*/requirements.txt`, `gateway/pom.xml`, `eureka-server/pom.xml` | zależności i ich wersje |
| `*/pytest.ini`, `*/tests/conftest.py` | uruchamianie testów, atrapy i `TEST_DATABASE_URL` |

Każda usługa zna tylko adres własnej bazy: document-service łączy się z `documents`, search-service z `search`, a dane drugiej usługi dostaje wyłącznie przez HTTP i RabbitMQ.

Wartości w tabeli są domyślne, więc lokalnie nie trzeba ich ustawiać. Bazy tworzy `postgres/init.sql` przy pierwszym starcie kontenera z pustym wolumenem; hasło `semsearch` służy tylko do lokalnego uruchomienia. Search-service przy pierwszym starcie pobiera model z Hugging Face (około 90 MB, potem z pamięci podręcznej w `~/.cache/huggingface`) i ładuje go kilka sekund przed obsługą żądań; działa na CPU. Zmienne Redisa i cache opisuje [README document-service](document-service/README.md).

**Cykl życia klienta rejestru.** Klient Eureki powstaje raz w `create_app()`. W document-service kolejność jest taka: przygotowanie bazy i cache (`storage_lifespan`), start klienta (rejestracja i heartbeat co 30 s), obsługa żądań, zatrzymanie klienta (wyrejestrowanie), zamknięcie Redisa i bazy. Gdy rejestr nie działa, usługa i tak startuje, a klient próbuje się połączyć w tle.

Testy (bez rejestru i brokera: atrapy `FakeEurekaClient` i `InMemoryEventBroker`; document-service domyślnie na SQLite w katalogu tymczasowym, search-service na atrapach repozytorium indeksu i modelu embeddingów):

```bash
(cd document-service && .venv/bin/python -m pytest -q)
(cd search-service && .venv/bin/python -m pytest -q)
```

Wynik: document-service `32 passed, 2 skipped`, search-service `38 passed, 13 skipped`. Pominięte testy wymagają PostgreSQL; uruchamia je zmienna `TEST_DATABASE_URL` z bazami testowymi z `compose.yaml` (wynik `34 passed` i `51 passed`):

```bash
(cd document-service && TEST_DATABASE_URL=postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/documents_test .venv/bin/python -m pytest -q)
(cd search-service && TEST_DATABASE_URL=postgresql+psycopg://semsearch:semsearch@127.0.0.1:5432/search_test .venv/bin/python -m pytest -q)
```

Testy integracyjne wymagają działającego Redisa, RabbitMQ, rejestru, obu usług i bramki. Tworzą własne dokumenty z unikalnymi tytułami, więc można je powtarzać bez czyszczenia baz. Uruchamia się je z katalogu głównego (adres bramki: `GATEWAY_URL`, domyślnie `http://127.0.0.1:8080`):

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r tests/integration/requirements.txt
.venv/bin/python -m pytest tests/integration -q
```

Wynik: `7 passed`.

## Dane: abstrakty arXiv

Źródłem jest snapshot metadanych arXiv udostępniony przez Cornell University na Kaggle ([Cornell-University/arxiv](https://www.kaggle.com/datasets/Cornell-University/arxiv)), plik `arxiv-metadata-oai-snapshot.json`: jeden obiekt JSON w wierszu. Plik nie jest częścią repozytorium; pobiera się go ze strony zbioru (wymaga konta Kaggle) i rozpakowuje. Skrypt `scripts/import_arxiv.py` używa tylko pól `id`, `title`, `abstract` i `categories` i działa w trzech krokach, uruchamianych z katalogu głównego w środowisku `.venv` z testów integracyjnych:

```bash
.venv/bin/python -m pip install -r scripts/requirements.txt
.venv/bin/python scripts/import_arxiv.py sample --source ~/Downloads/arxiv-metadata-oai-snapshot.json
.venv/bin/python scripts/import_arxiv.py load
.venv/bin/python scripts/import_arxiv.py index
```

- **`sample`** czyta plik wiersz po wierszu i zostawia prace z co najmniej jedną kategorią `cs.*`. Z tytułu i streszczenia usuwa złamania wierszy i powtórzone białe znaki, pomija streszczenia krótsze niż 50 znaków oraz teksty dłuższe niż limity document-service (tytuł 200, treść 5000 znaków), a kategorie zapisuje jako tagi (najwyżej 10). Z pozostałych wybiera 20 000 prac o najmniejszym skrócie SHA-256 z `ziarno:id` (domyślnie ziarno 42), bez powtórzonych tytułów (bez względu na wielkość liter) i streszczeń. Wynik trafia do `data/sample.jsonl` (ignorowany przez git) w kolejności skrótu, więc pierwsze N wierszy to też losowa próba. Na końcu wypisuje liczbę przeczytanych prac, prac z `cs.*` i zapisanych.
- **`load`** dla każdego wiersza wysyła przez bramkę `POST /api/documents`, a potem `PATCH /api/documents/{id}/status` ze statusem `published`. Tytuł, który już istnieje (`409`), jest pomijany, więc przerwany import można uruchomić ponownie. `--limit N` ładuje tylko pierwsze N dokumentów.
- **`index`** woła `POST /api/index/sync`, aż `remaining` będzie 0, a potem `POST /api/documents/events/consume?limit=1000`, aż kolejka będzie pusta, żeby document-service zapisał `indexed_at`.

**Szybki start bez Kaggle.** Repozytorium zawiera `data/sample-1k.jsonl`: pierwsze 1000 wierszy próby (losowy podzbiór, 1,3 MB; metadane arXiv są udostępnione na licencji CC0). Na działającym systemie wystarczą dwa kroki, razem około minuty:

```bash
.venv/bin/python scripts/import_arxiv.py load --input data/sample-1k.jsonl
.venv/bin/python scripts/import_arxiv.py index
```

Potem wszystkie trzy tryby działają na stronie i w API. Pełna kolekcja 20 000 abstraktów i powtórzenie pomiarów wymagają pliku z Kaggle.

Dokumenty dostają id w kolejności z pliku, a synchronizacja z `max_documents` bierze opublikowane dokumenty o najmniejszych id. Dzięki temu mniejsze kolekcje (np. 1000 dokumentów) są podzbiorami tej samej próby. Do kolekcji należy też przykładowy opublikowany dokument, który document-service tworzy w pustej bazie.

Testy skryptu (atrapa bramki z `httpx.MockTransport`):

```bash
(cd scripts && ../.venv/bin/python -m pytest -q)
```

Wynik: `7 passed`.

## Pomiary

Narzędzie `benchmark/run_benchmark.py` wysyła żądania przez bramkę, tak jak strona wyszukiwania, i zapisuje wyniki w `benchmark/results/` jako CSV: jeden wiersz na zapytanie, tryb i ustawienie. Każde zapytanie jest wysyłane raz na rozgrzewkę, a potem `--repeats` razy (domyślnie 3). Wiersz zawiera mediany z tych powtórzeń: czas zmierzony przez klienta (`client_ms`), czasy z `timings_ms` (`embedding_ms`, `database_ms`, `total_ms`) i `overhead_ms` (czas klienta minus `total`).

Zapytania to 20 ręcznie napisanych z `benchmark/queries.json` (osiem z `different_words: true` opisuje temat innymi słowami, niż zwykle używają streszczenia) oraz tytuły 180 dokumentów wylosowanych (ziarno 42) spośród 1000 opublikowanych dokumentów o najmniejszych id. Dokumenty tych tytułów są więc w każdej wielkości kolekcji. Przed pomiarami cała próba musi być zaimportowana i zaindeksowana (sekcja wyżej).

```bash
.venv/bin/python -m pip install -r benchmark/requirements.txt
.venv/bin/python benchmark/run_benchmark.py recall
.venv/bin/python benchmark/run_benchmark.py scale
.venv/bin/python benchmark/run_benchmark.py overhead
.venv/bin/python benchmark/run_benchmark.py pool
# oceny w benchmark/judgments.csv: w kolumnie relevant 1 (trafny) albo 0
.venv/bin/python benchmark/run_benchmark.py precision
.venv/bin/python benchmark/plot_results.py
```

| Polecenie | Co robi | Pliki w `benchmark/results/` |
|---|---|---|
| `recall` | wyszukiwanie `exact` jako wzorzec; potem dla `m` 8, 16 i 32 przebudowa HNSW (`ef_construction` 64) i wyszukiwanie `hnsw` z `ef_search` 10, 20, 40, 80 i 160; recall@10 to część dokumentów z top-10 `exact`, które znalazł `hnsw`. Na końcu indeks wraca do `m` 16 | `recall.csv`, `recall_builds.csv` |
| `scale` | kolekcje 20 000, 10 000, 5000 i 1000 dokumentów (`POST /index/sync` z `max_documents`, od największej, więc każdy krok tylko usuwa wpisy), dla każdej przebudowa HNSW z ustawieniami domyślnymi i trzy tryby z domyślnym `ef_search` 40. Na końcu synchronizacja całej kolekcji: embeddingi usuniętych dokumentów są liczone ponownie, a ich zdarzenia pobiera `scripts/import_arxiv.py index` | `scale.csv`, `scale_builds.csv` |
| `overhead` | te same zapytania `hnsw` przez bramkę i bezpośrednio do search-service (port 8102, `--service`), na zmianę dla każdego zapytania | `overhead.csv` |
| `pool` | top-10 trzech trybów dla zapytań ręcznych. Do oceny trafia każda para zapytanie i dokument, posortowana po id dokumentu, bez informacji, który tryb ją znalazł i na którym miejscu. Ponowne uruchomienie zachowuje istniejące oceny | `pool.csv` oraz `benchmark/judgments.csv` |
| `precision` | precision@10 każdego trybu z ocen, bez żądań: liczba trafnych w top-10 podzielona przez 10, także gdy tryb znalazł mniej wyników. Dokument bez oceny liczy się jako nietrafny, a ich liczba jest w kolumnie `unjudged` | `precision.csv` |

Pliki `*_builds.csv` zawierają liczbę wpisów, ustawienia, czas samego `CREATE INDEX` HNSW (`build_ms`) oraz rozmiary indeksu HNSW, indeksu GIN i tabeli w bajtach. Ponowne uruchomienie polecenia nadpisuje jego pliki.

`plot_results.py` (pandas i matplotlib) czyta pliki, które już są, i zapisuje obok nich tabele `*_summary.csv` (liczba zapytań, mediana i 95. percentyl czasów, średni recall@10 lub precision@10) oraz wykresy:

| Wykres | Co pokazuje |
|---|---|
| `recall.png` | dwa panele dla `m` 8, 16 i 32 względem `ef_search`: średni recall@10 (linia `exact` = 1) i mediana czasu bazy (czas `exact` podany w opisie, bo jest poza osią) |
| `scale.png` | mediana czasu bazy trzech trybów względem liczby dokumentów (skala logarytmiczna) |
| `scale_builds.png` | czas budowy indeksu HNSW oraz rozmiary indeksów HNSW i GIN względem liczby dokumentów |
| `precision.png` | średnie precision@10 trzech trybów dla wszystkich zapytań ręcznych oraz osobno dla zapytań ze słowami z dokumentów i z innymi słowami |

Narzut HTTP i bramki opisuje tylko tabela `overhead_summary.csv`. Każdy tryb ma na wszystkich wykresach ten sam kolor.

Testy narzędzi (atrapa API z `httpx.MockTransport`, małe tabele dla wykresów):

```bash
(cd benchmark && ../.venv/bin/python -m pytest -q)
```

Wynik: `14 passed`.

### Wyniki

Przebieg 17.12.2026: MacBook Air (Apple M4, 16 GB), usługi na hoście, PostgreSQL w Dockerze, 20 001 dokumentów (próba 20 000 abstraktów i przykładowy dokument), 200 zapytań, mediany z trzech powtórzeń po rozgrzewce. Pliki CSV i wykresy są w `benchmark/results/`; czasy w ms.

| Pomiar | Wynik |
|---|---|
| `exact`, 20 001 dokumentów | baza: mediana 42,1, p95 49,2 |
| `hnsw`, `m` 16, `ef_search` 40 | recall@10 0,980; baza: mediana 2,6, p95 3,4 |
| `hnsw`, `m` 32, `ef_search` 160 | recall@10 0,999; baza: mediana 4,1 |
| skala 1000 -> 20 000 dokumentów, mediana bazy | `hnsw` 2,0 -> 2,3; `exact` 3,8 -> 41,3; `keyword` 6,3 -> 110,1 |
| budowa HNSW (`m` 16), 20 000 dokumentów | 3,1 s, 41 MB (GIN 12 MB, tabela 92 MB) |
| precision@10, 20 zapytań | `hnsw` 0,66; `exact` 0,65; `keyword` 0,28 |
| precision@10, 8 zapytań innymi słowami | `hnsw` 0,74; `exact` 0,71; `keyword` 0,21 |
| narzut HTTP, mediana | bezpośrednio 0,6; przez bramkę 1,1 |

Oceny trafności w `benchmark/judgments.csv` (375 par, 163 trafne) wystawił asystent AI (Claude, Anthropic) według jednego kryterium: dokument jest trafny, gdy jego głównym tematem jest to, o co pyta zapytanie; samo wspólne słowo nie wystarcza. Oceniający widział zapytanie, tytuł i streszczenie, ale nie tryb ani miejsce na liście. Plik można sprawdzić lub poprawić; `run_benchmark.py precision` i `plot_results.py` przeliczają wtedy wyniki.

## Komunikacja między usługami

- **Wywołanie:** `POST /index/documents/{id}` w search-service pobiera dokument z usługi `DOCUMENT-SERVICE` przez `GET /documents/{id}`. Adres instancji pochodzi z lokalnej kopii rejestru (`do_service`), a nie z kodu.
- **Dane:** odpowiedź to JSON dokumentu (`id`, `title`, `content`, `tags`, `status`, `indexed_at`). Search-service czyta tylko potrzebne pola, więc nowe pola w odpowiedzi go nie psują.
- **Reguła search-service:** do indeksu trafia tylko dokument `published`; inny status daje `409`, nic nie zapisuje i usuwa z indeksu starszą kopię dokumentu, jeśli była.
- **Limit czasu:** 3 s na jedno wywołanie (`timeout=3`), bez ponawiania.
- **Synchronizacja:** `POST /index/sync` czyta z document-service wszystkie opublikowane dokumenty stronami po 500 (`GET /documents?status=published&limit=500&offset=...`), dokłada do indeksu brakujące (najwyżej `batch` na wywołanie, domyślnie 500, embeddingi liczone jedną partią) i usuwa te, które przestały być opublikowane. Klient woła ją, aż `remaining` będzie 0. Bez document-service kończy się `503` i niczego nie zmienia; wyszukiwanie działa dalej na istniejącym indeksie.

| Sytuacja | Odpowiedź search-service | Znaczenie |
|---|---|---|
| dokument istnieje i jest opublikowany | `200` i wpis indeksu | wywołanie udane |
| dokument istnieje, ale nie jest opublikowany | `409` | reguła search-service |
| document-service zwrócił `404` | `404` | nie ma takiego dokumentu |
| document-service zwrócił inny błąd HTTP | `502` | zależność odpowiedziała błędem |
| brak instancji w rejestrze, brak połączenia lub timeout | `503` | nie udało się uzyskać odpowiedzi |

`HTTPError` dziedziczy po `URLError`, dlatego jest obsługiwany pierwszy; bez tego `404` zamieniłoby się w `503`. Odpowiedź z błędem zawiera tylko `detail`, bez tracebacku.

```mermaid
sequenceDiagram
    participant D as document-service :8101
    participant E as Eureka :8761
    participant S as search-service :8102
    participant K as Klient
    D->>E: rejestracja, potem heartbeat co 30 s
    S->>E: rejestracja i pobranie rejestru
    E-->>S: lista instancji (kopia odświeżana co 30 s)
    K->>S: POST /index/documents/2
    Note over S: adres DOCUMENT-SERVICE z lokalnej kopii rejestru
    S->>D: GET /documents/2
    D-->>S: 200, dokument (status published)
    S-->>K: 200, wpis indeksu
```

Żądanie dotyczące dokumentu nie przechodzi przez rejestr: rejestr podaje tylko adres instancji, a dane płyną bezpośrednio między usługami.

## Bramka API

Klient zna tylko adres `http://127.0.0.1:8080` i ścieżki `/api/...`. Bramka dopasowuje trasę po ścieżce, usuwa pierwszy segment (`StripPrefix=1`), wybiera instancję usługi z kopii rejestru (`lb://NAZWA`) i dodaje nagłówek `X-Gateway: api-gateway`. Metoda, ciało, kody odpowiedzi i nagłówek `X-Cache` przechodzą bez zmian.

| Metoda i ścieżka klienta | Trasa | Usługa docelowa | Ścieżka w usłudze | Właściciel danych i powód udostępnienia |
|---|---|---|---|---|
| `GET /api/documents`, `GET /api/documents/{id}` | `documents` | `lb://DOCUMENT-SERVICE` | `/documents`, `/documents/{id}` | document-service; odczyt listy i szczegółów (szczegóły z cache) |
| `POST /api/documents`, `PATCH /api/documents/{id}/status` | `documents` | `lb://DOCUMENT-SERVICE` | `/documents`, `/documents/{id}/status` | document-service; dodanie i publikacja, reguła sprawdzana w usłudze |
| `POST /api/documents/events/consume` | `documents` | `lb://DOCUMENT-SERVICE` | `/documents/events/consume` | document-service; pobranie zdarzeń z kolejki na żądanie |
| `POST /api/index/documents/{id}`, `GET /api/index/documents/{id}`, `POST /api/index/sync` | `index` | `lb://SEARCH-SERVICE` | `/index/documents/{id}`, `/index/sync` | search-service; indeksowanie z pobraniem dokumentu z document-service |
| `GET /api/index/stats`, `POST /api/index/hnsw` | `index` | `lb://SEARCH-SERVICE` | `/index/stats`, `/index/hnsw` | search-service; stan indeksu i przebudowa HNSW do pomiarów, przez bramkę, bo tak samo jak wyszukiwanie wywołuje je narzędzie pomiarowe |
| `GET /api/search` | `search` | `lb://SEARCH-SERVICE` | `/search` | search-service; wyszukiwanie |

**Strona (GUI).** Pod `http://127.0.0.1:8080/` bramka serwuje statyczny plik `gateway/src/main/resources/static/index.html` (HTML i JavaScript bez frameworka). Strona wysyła żądania `/api/...` przez te same trasy co każdy klient, więc w bramce nie ma przez nią logiki domenowej. Ma dwie zakładki:

- **Search:** tryb (`hnsw`, `exact`, `keyword` albo wszystkie trzy obok siebie), liczba wyników i `ef_search`. Pasek nad wynikami dzieli czas na: embedding zapytania, bazę, resztę obsługi w search-service (z `timings_ms`) oraz HTTP i bramkę (czas zmierzony w przeglądarce minus `total`). Kliknięcie tytułu pobiera dokument przez `GET /api/documents/{id}` i pokazuje drogę odpowiedzi: nagłówek `X-Gateway` oraz `X-Cache` (`MISS`: odczyt z PostgreSQL i zapis do Redisa, `HIT`: odczyt z Redisa, `BYPASS`: Redis niedostępny). Adres z zapytaniem (`?q=...&mode=...`) można zapisać i otworzyć ponownie.
- **Documents:** tabela dokumentów z filtrem statusu i stronicowaniem (`GET /api/documents`), przyciski Publish i Archive (`PATCH .../status`, niedozwolone przejście daje komunikat z `409`), formularz dodania szkicu (`POST /api/documents`, z komunikatami `409` i `422`), liczba wpisów indeksu (`GET /api/index/stats`), przycisk Synchronise index (`POST /api/index/sync`) i Process index events (`POST /api/documents/events/consume`, po nim kolumna Indexed at pokazuje czas zaindeksowania).

Błąd każdego żądania strona pokazuje wraz z kodem: `detail` z usługi albo opis odpowiedzi bramki (`503`: w rejestrze nie ma działającej instancji, `500`/`502`: bramka nie połączyła się z usługą, `504`: przekroczony czas) albo informację, że bramka nie odpowiada. Po zatrzymaniu search-service zakładka Search i liczba wpisów indeksu pokazują błąd, a tabela dokumentów działa dalej; po zatrzymaniu document-service wyszukiwanie działa, a tabela i synchronizacja pokazują błąd.

**Nieudostępnione:** `/health`, `/ready`, `/docs` i `/openapi.json` obu usług. To endpointy techniczne dla osoby uruchamiającej system, a nie dla klienta; sprawdza się je na portach 8101 i 8102. Automatyczne trasy dla wszystkich usług z rejestru są wyłączone (`discovery.locator.enabled: false`).

**Podział odpowiedzialności.** Bramka nie ma logiki domenowej ani połączenia z bazami czy Redisem. Zapis do `documents` i unieważnianie cache robi tylko document-service, a regułę cyklu życia sprawdza document-service. Rejestr przechowuje tylko adresy. Search-service nadal wywołuje document-service bezpośrednio (adres z rejestru), a nie przez bramkę: ruch wewnętrzny nie zależałby wtedy od dodatkowego procesu i nie przechodziłby przez zbędny pośredni etap.

**Skutki zatrzymania usług.** Bez document-service nie działa trasa `documents` i indeksowanie (search-service odpowiada wtedy `503`), ale `GET /api/search` działa na istniejącym indeksie. Bez search-service nie działają trasy `index` i `search`, a trasa `documents` działa.

**Limity czasu.** `connect-timeout: 1000` ms i `response-timeout: 5s`. Wywołanie search-service do document-service ma limit 3 s, więc przy zawieszonym document-service search-service zdąży odpowiedzieć własnym `503`, zanim bramka przerwie żądanie (`504`). Trasa `index` ma w metadanych `response-timeout: 120000` ms, bo synchronizacja partii dokumentów (pobranie listy i embeddingi) trwa dłużej niż 5 s.

```mermaid
flowchart LR
    K["Klient HTTP"] -->|"/api/..."| G["API Gateway :8080"]
    G -->|"lb://DOCUMENT-SERVICE"| D["document-service :8101"]
    G -->|"lb://SEARCH-SERVICE"| S["search-service :8102"]
    S -->|"GET /documents/{id}"| D
    D --> DB[("PostgreSQL: documents")]
    D --> R[("Redis, cache dokumentów")]
    S --> SDB[("PostgreSQL: search")]
    S -->|"DocumentIndexed"| Q[["RabbitMQ: semsearch.events"]]
    Q -->|"document-service.index-events"| D
    G -. "rejestracja i rejestr" .-> E["Eureka :8761"]
    D -. "rejestracja" .-> E
    S -. "rejestracja i rejestr" .-> E
```

## Komunikacja asynchroniczna

Po zaindeksowaniu dokumentu search-service publikuje zdarzenie, a document-service zapisuje na tej podstawie, kiedy dokument trafił do indeksu (`indexed_at`). Autor widzi wtedy w szczegółach dokumentu, czy opublikowany dokument jest już wyszukiwalny.

| Element | Wartość | Uzasadnienie |
|---|---|---|
| Producent i operacja | search-service, `POST /index/documents/{id}` (przez bramkę `POST /api/index/documents/{id}`) i `POST /index/sync` (jedno zdarzenie na każdy dodany dokument, wszystkie przez jedno połączenie) | tylko search-service wie, że dokument jest w indeksie |
| Zdarzenie | `DocumentIndexed` | fakt, który już nastąpił |
| Wymiennik | `semsearch.events`, typ `topic`, trwały | producent nie zna kolejek odbiorców |
| Klucz routingu | `document.indexed` | kolejne zdarzenia mogą mieć inne klucze, np. `document.removed` |
| Kolejka | `document-service.index-events`, trwała, związana kluczem `document.indexed` | deklaruje ją konsument przy starcie i przed każdym pobieraniem, więc zdarzenia czekają też, gdy jest wyłączony |
| Konsument i skutek | document-service: zapis `indexed_at` w tabeli `document_index_status`, unieważnienie klucza dokumentu w Redis | właściciel danych dokumentu |

```json
{"event_id": "evt-010946b167e3", "event_type": "DocumentIndexed", "document_id": 2, "indexed_at": "2026-11-22T17:41:09.680626+00:00", "occurred_at": "2026-11-22T17:41:09.681853+00:00"}
```

**Synchronicznie czy asynchronicznie.** Pobranie dokumentu przed indeksowaniem zostaje synchroniczne (HTTP po nazwie z rejestru), bo search-service potrzebuje jego treści i statusu, zanim cokolwiek zapisze. Informacja zwrotna, że dokument jest w indeksie, nie jest potrzebna od razu, więc idzie przez broker: search-service nie czeka, aż document-service ją zapisze, a gdy document-service zostanie wyłączony po zaindeksowaniu, zdarzenie czeka w kolejce. Samo indeksowanie nadal wymaga działającego document-service, bez niego kończy się `503`.

**Kolejność w producencie.** Sprawdzenie dokumentu i reguły (`409` dla nieopublikowanego), zapis wpisu i commit, dopiero potem publikacja. Odrzucone żądanie (`404`, `409`, `422`) nie publikuje niczego, a zdarzenie nie może dotyczyć zapisu, który się nie udał. Gdy broker nie działa, wpis zostaje zapisany, a klient dostaje `503`; ponowne indeksowanie odświeża wpis i wysyła nowe zdarzenie. Pełnym rozwiązaniem byłby Transactional Outbox (zdarzenie zapisane w tabeli w tej samej transakcji i wysyłane osobno).

**Konsument.** `POST /documents/events/consume` pobiera z `auto_ack=False` najwyżej `limit` wiadomości (od 1 do 1000, domyślnie 50; po synchronizacji wielu dokumentów woła się go, aż `consumed_messages` będzie 0). Dla każdej: odczyt tylko pól `event_id`, `document_id`, `indexed_at` (pozostałe pola są ignorowane), w jednej transakcji zapis `event_id` w tabeli `processed_events` i `indexed_at`, commit, unieważnienie klucza w Redis, dopiero potem `basic_ack`. Powtórzone `event_id` kończy się samym `ack` bez zmian, bo RabbitMQ może dostarczyć wiadomość więcej niż raz. Wiadomość, której nie da się przetworzyć, wraca do kolejki (`basic_nack` z `requeue=True`), a endpoint zwraca `422`. Zdarzenie dla nieistniejącego dokumentu jest potwierdzane bez zmian, żeby nie wracało w nieskończoność. Zdarzenie z czasem wcześniejszym niż zapisany nie cofa `indexed_at`, bo wiadomości mogą przyjść w innej kolejności, niż zostały wysłane. Odpowiedź podaje liczbę pobranych wiadomości (`consumed_messages`), nowych, wcześniej nieprzetworzonych zdarzeń (`unique_events_processed`) i dokumentów, w których zmienił się `indexed_at` (`documents_updated`).

**Saga.** To choreografia: search-service ogłasza fakt, a document-service sam decyduje, co z nim zrobić; nie ma koordynatora wysyłającego polecenia.

```mermaid
sequenceDiagram
    participant K as Klient
    participant G as Gateway :8080
    participant S as search-service
    participant D as document-service
    participant Q as RabbitMQ
    K->>G: POST /api/index/documents/2
    G->>S: POST /index/documents/2
    S->>D: GET /documents/2 (adres z rejestru)
    D-->>S: 200, published
    Note over S: zapis wpisu, commit, publikacja
    S->>Q: DocumentIndexed (document.indexed)
    S-->>K: 200, wpis indeksu
    K->>G: POST /api/documents/events/consume
    G->>D: POST /documents/events/consume
    D->>Q: basic_get
    Q-->>D: DocumentIndexed
    Note over D: zapis indexed_at i event_id, commit, DEL klucza w Redis
    D->>Q: basic_ack
    D-->>K: 200, liczby pobranych wiadomości i przetworzonych zdarzeń
```

## Dowody: rejestr i odnajdywanie

Testy automatyczne nie potrzebują rejestru: atrapa `FakeEurekaClient` zapisuje wywołania `do_service` i podaje odpowiedź albo wyjątek. Wymagane testy search-service: `test_published_document_is_fetched_by_service_name_and_indexed` (nazwa `DOCUMENT-SERVICE`, ścieżka, `json`, `timeout=3`), `test_dependency_errors_are_mapped_without_indexing` (`404`, `502`, dwa razy `503`), `test_unpublished_document_is_not_indexed` (`409`) oraz `test_registry_client_follows_app_lifecycle` w obu usługach (start i stop klienta). Testy z pierwszych wersji document-service przechodzą bez zmian.

Próby ręczne: rejestr z `eureka-server/` w Dockerze (colima), document-service i search-service uruchomione jak w sekcji Uruchomienie, bazy od nowa.

| Scenariusz | Stan początkowy i żądanie | Oczekiwany wynik | Wynik rzeczywisty | Przywrócenie stanu |
|---|---|---|---|---|
| Rejestracja | rejestr, potem obie usługi; panel 8761 | obie instancje `UP` | zgodny: `DOCUMENT-SERVICE 127.0.0.1:8101 UP`, `SEARCH-SERVICE 127.0.0.1:8102 UP`; search-service dosięgnął document-service 4 s po rejestracji | niepotrzebne |
| Odnajdywanie | `POST /index/documents/2` (dokument `published`) | `200`, tytuł z document-service | zgodny: `200`, tytuł "Approximate nearest neighbour search with HNSW graphs" | niepotrzebne |
| Brak zasobu | `POST /index/documents/999` | `404` "Document 999 does not exist" | zgodny | niepotrzebne |
| Reguła search-service | `POST /index/documents/1` (dokument `draft`) | `409`, brak wpisu w indeksie | zgodny: `409` "Document 1 is not published"; `GET /index/documents/1` daje `404` | niepotrzebne |
| Awaria zależności | `Ctrl+C` w document-service, ponownie `POST /index/documents/2` | `503`; `/health` search-service `200` | zgodny: `503` "Document service is unavailable"; `/health` `200` | uruchomienie document-service |
| Ponowne uruchomienie | document-service znowu działa; to samo żądanie co sekundę | znowu `200` | zgodny: `200` od razu, bo kopia rejestru w search-service miała jeszcze ten sam adres | niepotrzebne |
| Testy automatyczne | `pytest -q` w obu usługach, bez rejestru | wszystkie przechodzą, w tym mapowanie `502` | zgodny (wynik w sekcji Uruchomienie) | niepotrzebne |

## Dowody: bramka

Zachowane bez zmian: obie usługi z ich API, bazami, cache document-service i rejestracją w Eurece oraz wszystkie testy jednostkowe. Dodane: `gateway/` (konfiguracja bramki) i `tests/integration/`. Zmienione: search-service, który usuwa z indeksu dokument, gdy ten przestał być opublikowany (nowy test), oraz pliki README.

Testy integracyjne bramki (`tests/integration/test_gateway_integration.py`, w tej próbie `5 passed`; razem z testami zdarzeń jest ich 7, wynik w sekcji Uruchomienie):

- `test_document_read_has_gateway_and_cache_headers`: `200`, te same dane co przy zapisie, `X-Gateway`, `X-Cache` najpierw `MISS`, potem `HIT`.
- `test_status_change_through_gateway_is_saved_and_invalidates_cache`: `PATCH` daje `200`, następny odczyt ma `published` i `X-Cache: MISS`.
- `test_search_service_indexes_document_fetched_from_document_service`: indeksowanie przez bramkę zwraca tytuł z document-service, a wyszukiwanie znajduje dokument.
- `test_validation_and_business_rule_errors_pass_through_gateway`: `422` z `loc` `["body","title"]` i `409` dla `archived` na `published`, oba z `X-Gateway`; status się nie zmienia.
- `test_missing_document_differs_from_missing_route`: `404` z usługi ma `X-Gateway` i `detail`, `404` bramki go nie ma.

Próby ręczne na działającym systemie (bramka na JDK 21.0.13 i Maven 3.10.2, bazy usług od nowa):

| Scenariusz | Żądanie i stan procesów | Oczekiwany wynik | Wynik rzeczywisty | Wniosek |
|---|---|---|---|---|
| Odczyt z document-service, MISS i HIT | wszystko działa; dwa razy `GET /api/documents/2` | `200`, `X-Gateway`, `X-Cache` `MISS`, potem `HIT` | zgodny: `200`, `X-Gateway: api-gateway`, `MISS`, potem `HIT` | nagłówek usługi przechodzi przez bramkę |
| Zapis, unieważnienie i odczyt | `PATCH /api/documents/1/status` (`published`), potem dwa razy `GET` | `200`; potem `MISS` z `published` i `HIT` | zgodny | zapis przez bramkę unieważnia cache |
| `422` i `409` | `POST /api/documents` z tytułem `"   "`; `PATCH /api/documents/3/status` (`published`) | `422` i `409` z `detail` i `X-Gateway`; dane bez zmian | zgodny: `422` z `loc` `["body","title"]`; `409` "Cannot change document status from 'archived' to 'published'"; dokument 3 nadal `archived` | bramka nie zmienia błędów usług |
| Odczyt przez search-service | `POST /api/index/documents/2` | `200` z tytułem z document-service | zgodny; `GET /api/search?q=graphs` znajduje dokument 2 z wynikiem `1.0` | wywołanie wewnętrzne działa za bramką |
| Brak zasobu i brak trasy | `GET /api/documents/999`; `GET /internal-only` | `404` z `X-Gateway` i `detail`; `404` bez `X-Gateway`, brak wpisu w logu Uvicorna | zgodny: "Document 999 does not exist"; `404` bramki w formacie Springa (`timestamp`, `path`, `error`), w logach usług 0 wpisów `/internal-only` | `404` trzeba odróżniać po nagłówkach i logach |
| Zatrzymany search-service | `Ctrl+C` w search-service; `GET /api/search?q=graphs`, `GET /api/documents/2` | błąd bramki (`503` albo `500`); trasa `documents` działa | `500` bez `X-Gateway` (także po 10 s), bo adres był jeszcze w kopii rejestru bramki; `GET /api/documents/2` `200` | awaria jednej usługi nie wyłącza drugiej trasy |
| Zatrzymany document-service | search-service znowu działa; `Ctrl+C` w document-service; `POST /api/index/documents/2`, `GET /api/search?q=graphs` | `503` z search-service z `X-Gateway`; wyszukiwanie `200`; `/health` search-service `200` | zgodny: `503` "Document service is unavailable"; trasa `documents` daje `500` bez `X-Gateway` | zależność z wywołania wewnętrznego |
| Ponowne uruchomienie | uruchomienie document-service; to samo żądanie co kilka sekund | znowu `200` bez restartu bramki | zgodny: `200` od razu, bo kopia rejestru bramki miała ten sam adres | bramka odświeża kopię rejestru sama |
| Zatrzymana bramka | `Ctrl+C` w bramce; `GET /api/documents/2` i `GET http://127.0.0.1:8101/documents/2` | odmowa połączenia na 8080 (brak odpowiedzi HTTP); port 8101 działa | zgodny: `curl` kod 7, brak odpowiedzi HTTP; 8101 `200` | bramka to pojedynczy punkt wejścia |

## Dowody: zdarzenia

Zachowane bez zmian: API obu usług, baza i cache document-service, rejestracja w Eurece, trasy bramki i wcześniejsze testy. Dodane: `app/messaging.py` w obu usługach (`pika`), w document-service tabele `document_index_status` i `processed_events`, pole `indexed_at` oraz `POST /documents/events/consume` (także przez bramkę), `tests/test_events.py` w obu usługach i `tests/integration/test_event_flow.py`. Zmienione: `POST /index/documents/{id}`, który publikuje zdarzenie po zapisie, oraz pliki README.

Testy automatyczne z `InMemoryEventBroker` (bez RabbitMQ). Search-service (`tests/test_events.py`): `test_indexing_publishes_document_indexed_event` (klucz `document.indexed`, pola zdarzenia), `test_event_is_published_after_the_entry_is_saved` (na PostgreSQL także `test_event_is_published_after_the_entry_is_committed` w `tests/test_postgres.py`: wpis widoczny z innej sesji), `test_rejected_indexing_publishes_nothing` (`409` i `404` bez publikacji), `test_invalid_document_id_publishes_nothing` (`422`), `test_broker_outage_returns_503_after_commit_and_retry_sends_event`. Document-service (`tests/test_events.py`): `test_consumed_event_updates_document_and_invalidates_cache` (`indexed_at`, `X-Cache` `MISS` po przetworzeniu), `test_repeated_event_is_applied_once` (3 wiadomości, `unique_events_processed: 2`), `test_older_event_does_not_move_indexed_at_back`, `test_invalid_event_stays_in_queue_and_changes_nothing`, `test_event_for_unknown_document_is_acknowledged_without_changes`, `test_broker_outage_returns_503_and_service_still_starts`, `test_queue_is_bound_on_consume_after_broker_was_down_at_startup`. Testy integracyjne przez bramkę i RabbitMQ: `tests/integration/test_event_flow.py`. Wyniki wszystkich testów są w sekcji Uruchomienie.

Próby ręczne przez bramkę: RabbitMQ 3.13.7 w Dockerze, bazy usług od nowa. Stan kolejki odczytany przez `rabbitmqctl list_queues`, bo liczniki w API panelu odświeżają się co 5 s.

| Scenariusz | Stan początkowy i działanie | Oczekiwany wynik | Wynik rzeczywisty (HTTP, kolejka, dane) | Wniosek |
|---|---|---|---|---|
| Publikacja po zapisie | dokument 2 `published`; dwa razy `GET /api/documents/2`, potem `POST /api/index/documents/2` | `MISS`, `HIT`; `200`; w kolejce `Ready: 1`, wiadomość trwała | zgodny: `MISS`, `HIT` z `indexed_at: null`; `200`; `Ready: 1`; podgląd wiadomości w API panelu: `DocumentIndexed`, `event_id` `evt-c017818f41e8`, klucz `document.indexed`, `delivery_mode: 2` | zdarzenie czeka w trwałej kolejce |
| Pobranie, ACK i cache | `POST /api/documents/events/consume`, potem dwa razy `GET /api/documents/2` | `consumed_messages: 1`; kolejka `Ready: 0`; `indexed_at` ustawione, `MISS`, potem `HIT` | zgodny: `consumed_messages: 1`, `unique_events_processed: 1`, `documents_updated: 1`; `Ready: 0`, `Unacked: 0`; `indexed_at` równe czasowi z indeksu, `MISS`, `HIT` | ACK po zapisie, konsument unieważnia cache |
| Powtórzone `event_id` | nowy dokument 4 opublikowany; ta sama wiadomość wysłana dwa razy przez API panelu (`/api/exchanges/%2F/semsearch.events/publish`), potem pobranie | `Ready: 2`; `consumed_messages: 2`, `unique_events_processed: 1` | zgodny: `Ready: 2`; `consumed_messages: 2`, `unique_events_processed: 1`, `documents_updated: 1`; `indexed_at` z wiadomości | idempotentność po `event_id` |
| Odrzucenie `409` i `422` | `POST /api/index/documents/1` (dokument `draft`) i `POST /api/index/documents/abc` | `409` i `422`; w kolejce bez nowej wiadomości | zgodny: `409`, `422` (błąd walidacji FastAPI), `Ready: 0` | walidacja i reguła przed zapisem i publikacją |
| Zatrzymany konsument | `POST /api/index/documents/2`; `Ctrl+C` w document-service; ponowne `POST /api/index/documents/2`; uruchomienie document-service i pobranie | `Ready: 1` także po zatrzymaniu; drugie indeksowanie `503`; po pobraniu `Ready: 0` i nowe `indexed_at` | zgodny: `Ready: 1` przed i po zatrzymaniu; `503` `Document service is unavailable`; po starcie `consumed_messages: 1`, `unique_events_processed: 1`, `Ready: 0`, `indexed_at` z indeksowania przed przerwą | broker przechowuje zdarzenie; indeksowanie zależy synchronicznie od document-service |
| Zatrzymany broker | `docker stop semsearch-rabbitmq`; `POST /api/index/documents/2` i `POST /api/documents/events/consume`; potem `docker start` i oba żądania jeszcze raz | oba `503`; wpis w indeksie zapisany, bez zdarzenia; po starcie `200`, `Ready: 1` | zgodny: oba `503` `Message broker is unavailable`; `GET /index/documents/2` (port 8102) pokazuje nowy `indexed_at`, czyli wpis zapisany mimo błędu; po starcie indeksowanie `200`, `Ready: 1`, pobranie `unique_events_processed: 1`, `documents_updated: 1`, `GET /api/documents/2` z najnowszym `indexed_at` i `MISS` | publikacja po commicie: awaria brokera nie cofa zapisu, ponowienie wysyła zdarzenie; kolejka i wiązanie przetrwały restart |

## Kontenery

Cały system uruchamia `compose.yaml` (polecenia w sekcji Uruchomienie). Usługi Pythona, rejestr i bramka mają własne obrazy budowane z repozytorium; infrastruktura korzysta z gotowych obrazów.

| Usługa Compose | Obraz | Port w sieci Compose | Port na hoście | Healthcheck | Wolumen |
|---|---|---:|---|---|---|
| `postgres` | `pgvector/pgvector:pg17` | 5432 | `127.0.0.1:5432` (testy, pomiary, uruchomienie na hoście) | `pg_isready` | `postgres_data` |
| `redis` | `redis:7-alpine` | 6379 | brak | `redis-cli ping` | brak (cache) |
| `rabbitmq` | `rabbitmq:3.13-management-alpine` | 5672, 15672 | `127.0.0.1:15672` (panel) | `rabbitmq-diagnostics ping` | `rabbitmq_data` |
| `eureka` | `eureka-server/Dockerfile` | 8761 | `127.0.0.1:8761` (panel) | połączenie TCP z portem | brak |
| `document-service` | `document-service/Dockerfile` | 8101 | brak | `GET /health` | brak |
| `search-service` | `search-service/Dockerfile` | 8102 | brak | `GET /health` | brak |
| `gateway` | `gateway/Dockerfile` | 8080 | `127.0.0.1:8080` | brak (nikt na nią nie czeka) | brak |

```mermaid
flowchart LR
    K["Klient: przeglądarka, skrypty"] -->|"127.0.0.1:8080"| G["gateway"]
    subgraph N["sieć Compose sem-search_default"]
        G -->|"lb://"| D["document-service :8101"]
        G -->|"lb://"| S["search-service :8102"]
        S -->|"HTTP po nazwie"| D
        D -. "rejestracja" .-> E["eureka :8761"]
        S -. "rejestracja" .-> E
        G -. "rejestracja i rejestr" .-> E
        D --> R["redis :6379"]
        D --> P[("postgres: documents")]
        S --> P2[("postgres: search")]
        S -->|"DocumentIndexed"| Q["rabbitmq :5672"]
        Q --> D
    end
    P --- V1[("wolumen postgres_data")]
    P2 --- V1
    Q --- V2[("wolumen rabbitmq_data")]
```

**127.0.0.1 a nazwy usług.** W kontenerze `127.0.0.1` oznacza sam ten kontener, więc adresy z uruchomienia na hoście (`127.0.0.1:5432`, `127.0.0.1:8761`) w kontenerach nie działają. Kontenery łączą się po nazwach usług Compose, które rozwiązuje DNS sieci `sem-search_default`: `postgres`, `redis`, `rabbitmq`, `eureka`. Usługi zgłaszają do rejestru `INSTANCE_HOST` i `INSTANCE_IP` równe nazwie usługi (np. `document-service`), więc bramka i search-service łączą się z adresem, który istnieje w tej sieci. Zmienne ustawia `compose.yaml`; wartości domyślne w kodzie dalej służą do uruchomienia na hoście.

**0.0.0.0.** Uvicorn (`--host 0.0.0.0` w Dockerfile) i bramka (`SERVER_ADDRESS=0.0.0.0`) nasłuchują na wszystkich interfejsach kontenera. Przy `127.0.0.1` przyjmowałyby tylko połączenia z wnętrza własnego kontenera, a inne kontenery i przekierowany port nie mogłyby się połączyć. Na hoście porty są opublikowane tylko na `127.0.0.1`, więc nie są widoczne z sieci lokalnej.

**`ports` a `expose`.** `ports` publikuje port na hoście; dostają go tylko bramka, panele rejestru i RabbitMQ oraz PostgreSQL (do testów i pomiarów). `expose` jedynie opisuje port dostępny w sieci Compose: usługi, Redis i AMQP nie są osiągalne z hosta, co pokazuje scenariusz 2.

**Wolumeny.** Dane PostgreSQL i RabbitMQ (trwałe kolejki i wiadomości) leżą w nazwanych wolumenach, które przeżywają `docker compose down` i ponowne `up`. `down -v` usuwa także wolumeny: przy następnym starcie `postgres/init.sql` tworzy puste bazy, a document-service przykładowe dokumenty. Bez wolumenu dane znikałyby przy `down`, bo usuwa on kontenery razem z ich systemem plików; `restart` zatrzymuje i uruchamia ten sam kontener, więc jego pliki zostają. RabbitMQ ma stałą nazwę hosta, bo dane trzyma w katalogu nazwanym od nazwy węzła.

**Kolejność startu.** `depends_on` z `condition: service_healthy`: usługi startują, gdy PostgreSQL, Redis (document-service), RabbitMQ i rejestr przechodzą healthcheck, a bramka po zdrowych usługach. Healthcheck search-service ma `start_period` 30 s na załadowanie modelu.

**Obrazy.** Usługi Pythona: `python:3.12-slim`, zależności z `requirements.txt`, bez testów i `.venv` (`.dockerignore`). Obraz search-service instaluje PyTorch w wersji CPU (domyślne koło dla Linuksa x86 zawiera biblioteki CUDA, kilka GB) i pobiera model przy budowaniu, a w kontenerze ustawia `HF_HUB_OFFLINE=1`. Rejestr i bramka: budowanie wieloetapowe, Maven z JDK 21 buduje jar, obraz końcowy zawiera tylko JRE 21 i jar.

```bash
docker compose up --build -d      # budowanie obrazów i start w tle
docker compose ps                 # stan i healthchecki
docker compose logs -f search-service
docker compose restart document-service
docker compose down               # usuwa kontenery i sieć, wolumeny zostają
docker compose down -v            # usuwa też wolumeny, czyli wszystkie dane
```

Testy jednostkowe działają bez kontenerów (sekcja Uruchomienie); testy integracyjne z hosta trafiają w bramkę na `127.0.0.1:8080`, więc działają tak samo z usługami w kontenerach.

## Dowody: kontenery

Uruchomienie 17.12.2026 na Macu (Apple M4, colima 4 CPU, 6 GB), na bazie z kolekcją pomiarową (20 001 dokumentów). Polecenia wysyłane z hosta przez bramkę `127.0.0.1:8080`.

| # | Scenariusz | Działanie | Oczekiwany wynik | Wynik |
|---|---|---|---|---|
| 1 | start i rejestr | `docker compose up --build -d`, `docker compose ps`, `GET /eureka/apps` | wszystkie kontenery działają, usługi z healthcheckiem `healthy`, trzy aplikacje `UP` | 7 kontenerów `running`, 6 `healthy` (bramka nie ma healthchecku); `DOCUMENT-SERVICE`, `SEARCH-SERVICE`, `API-GATEWAY` `UP` |
| 2 | izolacja portów | `curl` z hosta na 8101, 8102, 6379, 5672; `docker compose exec search-service` z zapytaniem do `http://document-service:8101/health` | z hosta brak połączenia, w sieci Compose odpowiedź | z hosta wszystkie cztery porty zamknięte; z search-service `{"status":"ok","service":"document-service"}` |
| 3 | przepływ synchroniczny | `POST /api/documents`, dwa razy `GET /api/documents/20004`, duplikat tytułu, pusty tytuł, publikacja, `POST /api/index/documents/20004` | `MISS`, potem `HIT`; `409`; `422`; search-service pobiera dokument z document-service po nazwie z rejestru | `201` (id 20004), `MISS`, `HIT`, oba z `X-Gateway: api-gateway`; `409`; `422`; publikacja `200`; indeksowanie `200` z wpisem indeksu |
| 4 | przepływ asynchroniczny | `rabbitmqctl list_queues`, `POST /api/documents/events/consume`, dwa razy `GET` dokumentu | jedna wiadomość w kolejce; po pobraniu `indexed_at` i świeży odczyt | `document-service.index-events 1`; `consumed_messages 1`, `unique_events_processed 1`, `documents_updated 1`; `MISS` z `indexed_at`, potem `HIT` |
| 5 | trwałość | `docker compose down`, `docker compose up -d --wait`, `GET` dokumentu i `GET /api/index/stats` | dokument i indeks bez zmian | zapytanie wysłane w chwili startu bramki dostało pustą odpowiedź (bramka nie miała jeszcze pobranego rejestru); chwilę później dokument 20004 `published` z tym samym `indexed_at`, indeks 20 002 wpisy (kolekcja pomiarowa i dokument testowy) |
| 6 | restart jednego kontenera | `docker compose restart document-service`, po 40 s `GET` dokumentu i wpis w rejestrze | usługa wraca i rejestruje się ponownie | `200`, `DOCUMENT-SERVICE` `UP` |

`docker compose down -v` nie był wykonywany w tym przebiegu, bo usunąłby kolekcję pomiarową; jego skutek opisuje akapit o wolumenach.

## Podsumowanie architektury

- **Mikrousługi przy jednej osobie.** Dwie usługi domenowe wynikają z dwóch odpowiedzialności: dokumenty i ich cykl życia oraz indeks i wyszukiwanie. Każda ma własne dane i może być wdrażana osobno, ale całość to siedem kontenerów, więcej konfiguracji i trudniejsze śledzenie błędów niż w modularnym monolicie. Przy jednym autorze zysk to głównie czytelna granica danych i niezależność wyszukiwania od document-service.
- **Spójność i sprzężenie.** Logika dokumentu (walidacja, reguła przejść) i logika wyszukiwania (embeddingi, tryby, indeksy) są w jednym miejscu każda. Sprzężenie czasowe jest tylko przy indeksowaniu: search-service potrzebuje wtedy działającego document-service, a samo wyszukiwanie działa bez niego.
- **Monolit rozproszony i DRY.** Usługi nie dzielą bazy ani biblioteki z kodem domenowym, a wspólna wersja nie jest potrzebna do wdrożenia jednej z nich. `messaging.py` jest świadomie skopiowany w obu usługach: wspólna biblioteka byłaby zgodna z DRY, ale wymusiłaby wspólne wydania i wiązała usługi.
- **Synchronicznie czy asynchronicznie.** HTTP tam, gdzie wynik jest potrzebny od razu (treść dokumentu przed zapisem w indeksie, wyszukiwanie); zdarzenie tam, gdzie informacja może dojść później (czas zaindeksowania).
- **Strangler Fig i wersjonowanie.** Bramka jest miejscem, w którym można stopniowo przenosić ścieżki do nowej implementacji (np. `/api/v2/search` do nowej usługi), nie zmieniając klientów. Kontrakty rozszerzane są wstecznie zgodnie: `timings_ms` i nowe tryby doszły do `/search` bez zmiany istniejących pól.
- **CI/CD i Kubernetes.** Potok: testy jednostkowe bez kontenerów, budowanie obrazów, `docker compose up` i testy integracyjne przez bramkę. W Kubernetesie każda usługa byłaby obiektem Deployment z Service (DNS w miejsce nazw Compose, Service mógłby też zastąpić Eurekę), healthchecki stałyby się sondami readiness i liveness, a PostgreSQL dostałby PersistentVolumeClaim w miejsce wolumenu.

## Ograniczenia

- **Niedostępna usługa:** search-service odpowiada `503` od razu po odmowie połączenia; przy zawieszonej usłudze czeka do 3 s. Nie ma ponawiania ani wyłącznika obwodu.
- **Kopia rejestru:** klient odświeża ją co 30 s, więc po zatrzymaniu usługi jej adres może jeszcze przez chwilę być w kopii (wynik: odmowa połączenia, czyli `503`). Po `Ctrl+C` klient wyrejestrowuje instancję; po nagłej awarii wpis znika dopiero po wygaśnięciu dzierżawy (90 s), a mechanizm self-preservation może to opóźnić. W próbie wpis zniknął z odpowiedzi rejestru 26 s po `Ctrl+C`: serwer odpowiada z pamięci podręcznej odświeżanej co około 30 s. Z tego samego powodu nowa instancja nie jest widoczna dla innych usług od razu po rejestracji.
- **Niedostępny rejestr:** usługi startują i obsługują żądania; search-service korzysta z już pobranej kopii rejestru, a nowy proces bez kopii odpowiada `503`.
- **Bramka:** jedna instancja to pojedynczy punkt awarii dla klientów. Nie uwierzytelnia ani nie szyfruje ruchu. Przy uruchomieniu na hoście porty 8101 i 8102 są dostępne lokalnie z pominięciem bramki; w Docker Compose nie są publikowane (scenariusz 2 w sekcji Dowody: kontenery). Po zatrzymaniu usługi bramka przez czas odświeżenia kopii rejestru kieruje ruch pod stary adres i zwraca `500` zamiast `503`; w próbie trwało to co najmniej 10 s. Takie odpowiedzi tworzy sama bramka, więc nie mają nagłówka `X-Gateway` z `default-filters`.
- **Zdarzenie po commicie:** gdy broker nie działa albo proces zatrzyma się między commitem a publikacją, wpis jest w indeksie, a zdarzenia nie ma, więc `indexed_at` w document-service się nie zmienia. Klient dostaje `503` i może ponowić indeksowanie; ponowienia nie ma automatycznie. Synchronizacja przy awarii brokera zapisuje partię bez zdarzeń, a kolejne wywołanie uznaje te dokumenty za zaindeksowane, więc ich zdarzenia przepadają (`POST /index/documents/{id}` je wyśle).
- **Spójność ostateczna:** `indexed_at` pojawia się dopiero po pobraniu zdarzeń (`POST /documents/events/consume`); do tego czasu szczegóły dokumentu go nie mają. Pobieranie jest uruchamiane żądaniem, a nie przez stałego konsumenta w tle.
- **Zdarzenia bez kolejki:** wiadomość opublikowana, zanim kolejka konsumenta zostanie zadeklarowana i związana, jest odrzucana przez wymiennik. Kolejka powstaje przy pierwszym starcie document-service, więc dotyczy to tylko pierwszego uruchomienia przy wyłączonym brokerze.
- **Błędna wiadomość:** wraca do kolejki i blokuje kolejne pobrania (`422`), bo nie ma kolejki dla nieprzetworzonych wiadomości (dead letter queue).
- **Operacje administracyjne bez uwierzytelniania:** synchronizację i przebudowę indeksu może wywołać każdy klient bramki. Przebudowa blokuje tabelę (`VACUUM FULL`), więc w tym czasie wyszukiwanie czeka; służy tylko do pomiarów.
- **Spójność indeksu:** wpis jest kopią z chwili indeksowania. Archiwizacja dokumentu nie usuwa wpisu od razu: znika przy najbliższej synchronizacji albo przy ponownym indeksowaniu tego dokumentu (`409`). Do tego czasu zarchiwizowany dokument może pojawiać się w wynikach. Usunięcie z indeksu nie publikuje zdarzenia, więc `indexed_at` w document-service zostaje z ostatniego indeksowania.

## Dokumentacja wykorzystana podczas pracy

| Źródło i wersja | Rozwiązywany problem | Zastosowanie | Jak sprawdzono |
|---|---|---|---|
| Docker: [Multi-stage builds](https://docs.docker.com/build/building/multi-stage/) i [.dockerignore](https://docs.docker.com/build/concepts/context/#dockerignore-files) | małe obrazy bez narzędzi budowania i plików lokalnych | obrazy rejestru i bramki: etap Maven i etap z JRE; `.dockerignore` w każdym katalogu z obrazem | rozmiary obrazów w `docker images`; obraz bramki uruchamia się bez Mavena |
| Docker Compose: [Networking in Compose](https://docs.docker.com/compose/how-tos/networking/) i [Control startup order](https://docs.docker.com/compose/how-tos/startup-order/) | nazwy usług zamiast `127.0.0.1` w kontenerach i start po gotowości zależności | zmienne z nazwami usług, `expose` i `ports` na `127.0.0.1`, `depends_on` z `condition: service_healthy` i healthchecki | scenariusze 1, 2 i 6 w sekcji Dowody: kontenery |
| [py-eureka-client](https://github.com/keijack/python-eureka-client) 0.13.3 | rejestracja usługi Python i wywołanie drugiej usługi po nazwie, bez gubienia kodu `404` | `EurekaClient` ze `strict_service_error_policy=False`, `start()` i `stop()` w lifespan, `do_service(..., return_type="json", timeout=3)` | testy mapowania błędów; ręcznie `404` dla dokumentu 999 |
| Netflix: [Eureka REST operations](https://github.com/Netflix/eureka/wiki/Eureka-REST-operations) | co klient wysyła do rejestru i kiedy znika wpis | rejestracja (`POST`), heartbeat (`PUT`), wyrejestrowanie (`DELETE`) przy zamykaniu; adres bazowy bez `/eureka`, bo serwer Spring udostępnia API pod `/eureka/*` | panel 8761 po starcie i po `Ctrl+C` |
| Spring Cloud Gateway: [Configuration Properties](https://docs.spring.io/spring-cloud-gateway/reference/appendix.html), Spring Cloud 2025.1.3 | trasy do dwóch usług z jawnymi limitami czasu i nagłówkiem diagnostycznym | `spring.cloud.gateway.server.webflux.routes`, `httpclient.connect-timeout`, `httpclient.response-timeout`, `default-filters` w `gateway/src/main/resources/application.yml` | testy integracyjne sprawdzają `X-Gateway`; brak nagłówka przy braku trasy |
| Spring Cloud Gateway: [StripPrefix](https://docs.spring.io/spring-cloud-gateway/reference/spring-cloud-gateway-server-webflux/gatewayfilter-factories/stripprefix-factory.html) i [ReactiveLoadBalancerClientFilter](https://docs.spring.io/spring-cloud-gateway/reference/spring-cloud-gateway-server-webflux/global-filters.html) | usunięcie `/api` przed przekazaniem i wybór instancji po nazwie z rejestru | `StripPrefix=1` i `uri: lb://DOCUMENT-SERVICE`, `lb://SEARCH-SERVICE` | logi Uvicorna pokazują ścieżki bez `/api`; po zatrzymaniu usługi bramka zwraca błąd tylko dla jej trasy |
| RabbitMQ: [Consumer Acknowledgements and Publisher Confirms](https://www.rabbitmq.com/docs/confirms) | wiadomość nie może zniknąć przed zapisaniem zmiany, a powtórne dostarczenie nie może jej zapisać drugi raz | `basic_get(auto_ack=False)`, `basic_ack` po commicie, `basic_nack(requeue=True)` przy błędzie; tabela `processed_events` | testy powtórzonego i błędnego zdarzenia; ręcznie duplikat wysłany przez API panelu RabbitMQ |
| Pika: [BlockingConnection i BlockingChannel](https://pika.github.io/pika/latest/modules/adapters/blocking/) 1.5 | trwały wymiennik, kolejka i trwała wiadomość JSON | `exchange_declare(exchange_type="topic", durable=True)`, `queue_declare(durable=True)`, `queue_bind`, `basic_publish` z `delivery_mode` `Persistent`; wersja `<2.0`, bo `BlockingConnection` ma zostać usunięte w 2.0 | ręcznie: `Ready: 1` przy zatrzymanym konsumencie, kolejka i wiązanie po restarcie brokera |
| [pgvector](https://github.com/pgvector/pgvector) (obraz `pgvector/pgvector:pg17`) | przybliżone i dokładne najbliższe sąsiedztwo na tej samej tabeli | kolumna `vector(384)`, operator `<=>` (odległość kosinusowa), indeks `hnsw` z `vector_cosine_ops`, `m` i `ef_construction`, ustawienie `hnsw.ef_search` | `tests/test_postgres.py`: plan zapytania (`hnsw` z indeksem, `exact` bez), te same najbliższe wektory, przebudowa z innymi parametrami |
| PostgreSQL 17: [Full Text Search](https://www.postgresql.org/docs/17/textsearch-controls.html) i [Planner Method Configuration](https://www.postgresql.org/docs/17/runtime-config-query.html) | wyszukiwanie po słowach w tej samej bazie i wymuszenie dokładnego skanu | generowana kolumna `to_tsvector('english', ...)` z indeksem GIN, `plainto_tsquery` z OR, `ts_rank_cd`; `set_config('enable_indexscan', 'off', true)` tylko w transakcji zapytania | `tests/test_postgres.py`: ranking, rdzenie słów, zasięg ustawień |
| [sentence-transformers](https://sbert.net/) i model [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) | wektor tekstu na CPU | `SentenceTransformer(...).encode(..., normalize_embeddings=True)` partiami po 64; ten sam model dla dokumentów i zapytań | kolumna `vector(384)` odrzuca wektor o innej długości; w testach atrapa z tym samym `encode` |
| FastAPI: [Lifespan Events](https://fastapi.tiangolo.com/advanced/events/) | start klienta rejestru po przygotowaniu bazy i cache oraz zamknięcie w odwrotnej kolejności | `storage_lifespan` zagnieżdżony w `lifespan` w `create_app()` | `test_registry_client_follows_app_lifecycle` |

## Autor i AI

- Autor: Piotr Gorzkiewicz
- AI: Claude Opus 5.5 (Anthropic), pomoc przy projekcie drugiej usługi, konfiguracji bramki, kontrakcie zdarzenia, przejściu na PostgreSQL z pgvector, stronie wyszukiwania, skrypcie importu, narzędziu pomiarowym, obrazach Dockera i pliku Compose oraz szkicu kodu, testów i README. Weryfikacja: testy obu usług, próby z celowo usuniętym fragmentem kodu (odwrócona kolejność obsługi wyjątków, publikacja przed commitem, brak unieważnienia cache, brak sprawdzenia `event_id`; testy wykrywają każdą) oraz ręczne scenariusze z rzeczywistym rejestrem, bramką i brokerem, także w kontenerach.
