# SemSearch

Wyszukiwarka dokumentów, która dopasowuje wyniki do znaczenia zapytania, a nie tylko do słów kluczowych. System składa się z niezależnych usług komunikujących się przez HTTP.

| Katalog | Zawartość |
|---|---|
| [`document-service/`](document-service/README.md) | przechowywanie dokumentów i zarządzanie ich publikacją (port 8101) |
| [`search-service/`](search-service/README.md) | indeks opublikowanych dokumentów i wyszukiwanie (port 8102) |
| `eureka-server/` | rejestr usług Spring Cloud Netflix Eureka (port 8761) |

## Usługi i granice odpowiedzialności

| Usługa | Odpowiedzialność | Właściciel danych | Nazwa w Eurece | Port |
|---|---|---|---|---:|
| document-service | dokumenty, walidacja, cykl życia (publikacja) | tabela `documents` w `documents.db` (SQLite) i jej cache w Redis | `DOCUMENT-SERVICE` | 8101 |
| search-service | indeks opublikowanych dokumentów i wyszukiwanie | tabela `index_entries` w `search.db` (SQLite) | `SEARCH-SERVICE` | 8102 |
| eureka-server | rejestr instancji: nazwa, adres, port, stan | brak danych domenowych | nie rejestruje się | 8761 |

O tym, czy dokument jest opublikowany, decyduje document-service. Search-service nie czyta jego bazy: pobiera dokument przez API i zapisuje własną kopię tytułu, treści i tagów, bo potrzebuje ich do wyszukiwania i wyświetlania wyników. Każda usługa ma osobny plik bazy i zapisuje tylko do niego.

## Uruchomienie

Wymagania: Python 3.12 oraz Docker (na macOS np. colima) dla rejestru i Redisa. Rejestr można też uruchomić bez Dockera przez JDK 21 i Maven 3.9: `cd eureka-server && mvn spring-boot:run`.

Kolejność: Redis, rejestr, document-service, search-service. Każdą usługę uruchamia się w osobnym terminalu, w jej katalogu, bez `--reload`, bo zmiana zmiennych wymaga ponownego uruchomienia procesu.

```bash
docker run --name semsearch-redis -p 127.0.0.1:6379:6379 -d redis:7-alpine
docker build -t semsearch-eureka eureka-server
docker run --name semsearch-eureka -p 127.0.0.1:8761:8761 -d semsearch-eureka

cd document-service
.venv/bin/python -m uvicorn app.main:app --port 8101

cd search-service
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:app --port 8102
```

Panel rejestru: http://127.0.0.1:8761/. Obie usługi powinny być widoczne jako `UP`. Zatrzymanie: `Ctrl+C` w terminalach usług (klient wyrejestrowuje instancję), potem `docker stop semsearch-eureka semsearch-redis`.

| Zmienna | document-service | search-service | Znaczenie |
|---|---|---|---|
| `EUREKA_SERVER_URL` | `http://127.0.0.1:8761` | `http://127.0.0.1:8761` | adres rejestru bez `/eureka` (klient dodaje `eureka_context="/eureka"`) |
| `SERVICE_NAME` | `DOCUMENT-SERVICE` | `SEARCH-SERVICE` | nazwa usługi w rejestrze |
| `SERVICE_PORT` | `8101` | `8102` | port zgłaszany do rejestru, musi być równy `--port` Uvicorna |
| `INSTANCE_IP` | `127.0.0.1` | `127.0.0.1` | adres osiągalny dla innych procesów |
| `INSTANCE_HOST` | `localhost` | `localhost` | nazwa hosta w zgłoszeniu; klient łączy się z instancją przez nią |
| `DATABASE_URL` | `sqlite:///./documents.db` | `sqlite:///./search.db` | baza usługi |

Wartości w tabeli są domyślne, więc lokalnie nie trzeba ich ustawiać. Zmienne Redisa i cache opisuje [README document-service](document-service/README.md).

**Cykl życia klienta rejestru.** Klient Eureki powstaje raz w `create_app()`. W document-service kolejność jest taka: przygotowanie bazy i cache (`storage_lifespan`), start klienta (rejestracja i heartbeat co 30 s), obsługa żądań, zatrzymanie klienta (wyrejestrowanie), zamknięcie Redisa i bazy. Gdy rejestr nie działa, usługa i tak startuje, a klient próbuje się połączyć w tle.

Testy (bez rejestru, z atrapą klienta `FakeEurekaClient`):

```bash
cd document-service && .venv/bin/python -m pytest -q
cd search-service && .venv/bin/python -m pytest -q
```

## Komunikacja między usługami

- **Wywołanie:** `POST /index/documents/{id}` w search-service pobiera dokument z usługi `DOCUMENT-SERVICE` przez `GET /documents/{id}`. Adres instancji pochodzi z lokalnej kopii rejestru (`do_service`), a nie z kodu.
- **Dane:** odpowiedź to JSON dokumentu (`id`, `title`, `content`, `tags`, `status`). Search-service czyta tylko potrzebne pola, więc nowe pola w odpowiedzi go nie psują.
- **Reguła search-service:** do indeksu trafia tylko dokument `published`; inny status daje `409` i nic nie zapisuje.
- **Limit czasu:** 3 s na jedno wywołanie (`timeout=3`), bez ponawiania.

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
