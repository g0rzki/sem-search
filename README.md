# SemSearch

Wyszukiwarka dokumentów, która dopasowuje wyniki do znaczenia zapytania, a nie tylko do słów kluczowych. System składa się z niezależnych usług komunikujących się przez HTTP.

| Katalog | Zawartość |
|---|---|
| [`document-service/`](document-service/README.md) | przechowywanie dokumentów i zarządzanie ich publikacją (port 8101) |
| [`search-service/`](search-service/README.md) | indeks opublikowanych dokumentów i wyszukiwanie (port 8102) |
| `eureka-server/` | rejestr usług Spring Cloud Netflix Eureka (port 8761) |
| `gateway/` | bramka API Spring Cloud Gateway, jedyny adres dla klientów (port 8080) |
| `tests/integration/` | testy wysyłające żądania przez działającą bramkę |

## Usługi i granice odpowiedzialności

| Usługa | Odpowiedzialność | Właściciel danych | Nazwa w Eurece | Port |
|---|---|---|---|---:|
| document-service | dokumenty, walidacja, cykl życia (publikacja) | tabela `documents` w `documents.db` (SQLite) i jej cache w Redis | `DOCUMENT-SERVICE` | 8101 |
| search-service | indeks opublikowanych dokumentów i wyszukiwanie | tabela `index_entries` w `search.db` (SQLite) | `SEARCH-SERVICE` | 8102 |
| eureka-server | rejestr instancji: nazwa, adres, port, stan | brak danych domenowych | nie rejestruje się | 8761 |

O tym, czy dokument jest opublikowany, decyduje document-service. Search-service nie czyta jego bazy: pobiera dokument przez API i zapisuje własną kopię tytułu, treści i tagów, bo potrzebuje ich do wyszukiwania i wyświetlania wyników. Każda usługa ma osobny plik bazy i zapisuje tylko do niego.

## Uruchomienie

Wymagania: Python 3.12, JDK 21 i Maven 3.9 lub nowszy dla bramki (na macOS `brew install openjdk@21 maven`) oraz Docker (np. colima) dla rejestru i Redisa. Rejestr można też uruchomić bez Dockera: `cd eureka-server && mvn spring-boot:run`. Wersje: FastAPI i SQLAlchemy jak w plikach `requirements.txt` usług, `py-eureka-client` 0.13.3, rejestr i bramka na Spring Boot 4.1.1 i Spring Cloud 2025.1.3.

Kolejność: Redis, rejestr, document-service, search-service, bramka. Każdą usługę uruchamia się w osobnym terminalu, w jej katalogu, bez `--reload`, bo zmiana zmiennych wymaga ponownego uruchomienia procesu.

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

cd gateway
mvn spring-boot:run
```

Panel rejestru: http://127.0.0.1:8761/. Obie usługi powinny być widoczne jako `UP`. Bramka nie rejestruje się w Eurece, więc nie ma jej w panelu; działa, gdy `curl -s http://127.0.0.1:8080/health` zwraca `"status":"ok"` i `"service":"api-gateway"`. Zatrzymanie: `Ctrl+C` w terminalach bramki i usług (klient wyrejestrowuje instancję), potem `docker stop semsearch-eureka semsearch-redis`.

| Zmienna | document-service | search-service | Znaczenie |
|---|---|---|---|
| `EUREKA_SERVER_URL` | `http://127.0.0.1:8761` | `http://127.0.0.1:8761` | adres rejestru bez `/eureka` (klient dodaje `eureka_context="/eureka"`) |
| `SERVICE_NAME` | `DOCUMENT-SERVICE` | `SEARCH-SERVICE` | nazwa usługi w rejestrze |
| `SERVICE_PORT` | `8101` | `8102` | port zgłaszany do rejestru, musi być równy `--port` Uvicorna |
| `INSTANCE_IP` | `127.0.0.1` | `127.0.0.1` | adres osiągalny dla innych procesów |
| `INSTANCE_HOST` | `localhost` | `localhost` | nazwa hosta w zgłoszeniu; klient łączy się z instancją przez nią |
| `DATABASE_URL` | `sqlite:///./documents.db` | `sqlite:///./search.db` | baza usługi |

Bramka: `GATEWAY_PORT` (domyślnie `8080`) i `GATEWAY_EUREKA_URL` (domyślnie `http://127.0.0.1:8761/eureka/`; klient Spring wymaga końcowego `/eureka/`). Zmiana `application.yml` wymaga ponownego uruchomienia bramki.

Wartości w tabeli są domyślne, więc lokalnie nie trzeba ich ustawiać. Zmienne Redisa i cache opisuje [README document-service](document-service/README.md).

**Cykl życia klienta rejestru.** Klient Eureki powstaje raz w `create_app()`. W document-service kolejność jest taka: przygotowanie bazy i cache (`storage_lifespan`), start klienta (rejestracja i heartbeat co 30 s), obsługa żądań, zatrzymanie klienta (wyrejestrowanie), zamknięcie Redisa i bazy. Gdy rejestr nie działa, usługa i tak startuje, a klient próbuje się połączyć w tle.

Testy (bez rejestru, z atrapą klienta `FakeEurekaClient`):

```bash
cd document-service && .venv/bin/python -m pytest -q
cd search-service && .venv/bin/python -m pytest -q
```

Testy integracyjne wymagają działającego Redisa, rejestru, obu usług i bramki. Tworzą własne dokumenty z unikalnymi tytułami, więc można je powtarzać bez czyszczenia baz. Uruchamia się je z katalogu głównego (adres bramki: `GATEWAY_URL`, domyślnie `http://127.0.0.1:8080`):

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r tests/integration/requirements.txt
.venv/bin/python -m pytest tests/integration -q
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

## Bramka API

Klient zna tylko adres `http://127.0.0.1:8080` i ścieżki `/api/...`. Bramka dopasowuje trasę po ścieżce, usuwa pierwszy segment (`StripPrefix=1`), wybiera instancję usługi z kopii rejestru (`lb://NAZWA`) i dodaje nagłówek `X-Gateway: api-gateway`. Metoda, ciało, kody odpowiedzi i nagłówek `X-Cache` przechodzą bez zmian.

| Metoda i ścieżka klienta | Trasa | Usługa docelowa | Ścieżka w usłudze | Właściciel danych i powód udostępnienia |
|---|---|---|---|---|
| `GET /api/documents`, `GET /api/documents/{id}` | `documents` | `lb://DOCUMENT-SERVICE` | `/documents`, `/documents/{id}` | document-service; odczyt listy i szczegółów (szczegóły z cache) |
| `POST /api/documents`, `PATCH /api/documents/{id}/status` | `documents` | `lb://DOCUMENT-SERVICE` | `/documents`, `/documents/{id}/status` | document-service; dodanie i publikacja, reguła sprawdzana w usłudze |
| `POST /api/index/documents/{id}`, `GET /api/index/documents/{id}` | `index` | `lb://SEARCH-SERVICE` | `/index/documents/{id}` | search-service; indeksowanie z pobraniem dokumentu z document-service |
| `GET /api/search` | `search` | `lb://SEARCH-SERVICE` | `/search` | search-service; wyszukiwanie |

**Nieudostępnione:** `/health`, `/ready`, `/docs` i `/openapi.json` obu usług. To endpointy techniczne dla osoby uruchamiającej system, a nie dla klienta; sprawdza się je na portach 8101 i 8102. Automatyczne trasy dla wszystkich usług z rejestru są wyłączone (`discovery.locator.enabled: false`).

**Podział odpowiedzialności.** Bramka nie ma logiki domenowej ani połączenia z bazami czy Redisem. Zapis do `documents` i unieważnianie cache robi tylko document-service, a regułę cyklu życia sprawdza document-service. Rejestr przechowuje tylko adresy. Search-service nadal wywołuje document-service bezpośrednio (adres z rejestru), a nie przez bramkę: ruch wewnętrzny nie zależałby wtedy od dodatkowego procesu i nie przechodziłby przez zbędny pośredni etap.

**Skutki zatrzymania usług.** Bez document-service nie działa trasa `documents` i indeksowanie (search-service odpowiada wtedy `503`), ale `GET /api/search` działa na istniejącym indeksie. Bez search-service nie działają trasy `index` i `search`, a trasa `documents` działa.

**Limity czasu.** `connect-timeout: 1000` ms i `response-timeout: 5s`. Wywołanie search-service do document-service ma limit 3 s, więc przy zawieszonym document-service search-service zdąży odpowiedzieć własnym `503`, zanim bramka przerwie żądanie (`504`).

```mermaid
flowchart LR
    K["Klient HTTP"] -->|"/api/..."| G["API Gateway :8080"]
    G -->|"lb://DOCUMENT-SERVICE"| D["document-service :8101"]
    G -->|"lb://SEARCH-SERVICE"| S["search-service :8102"]
    S -->|"GET /documents/{id}"| D
    D --> DB[("documents.db")]
    D --> R[("Redis, cache dokumentów")]
    S --> SDB[("search.db")]
    G -. "pobranie rejestru" .-> E["Eureka :8761"]
    D -. "rejestracja" .-> E
    S -. "rejestracja i rejestr" .-> E
```

## Dowody: rejestr i odnajdywanie

Testy automatyczne nie potrzebują rejestru: atrapa `FakeEurekaClient` zapisuje wywołania `do_service` i podaje odpowiedź albo wyjątek. Wymagane testy search-service: `test_published_document_is_fetched_by_service_name_and_indexed` (nazwa `DOCUMENT-SERVICE`, ścieżka, `json`, `timeout=3`), `test_dependency_errors_are_mapped_without_indexing` (`404`, `502`, dwa razy `503`), `test_unpublished_document_is_not_indexed` (`409`) oraz `test_registry_client_follows_app_lifecycle` w obu usługach (start i stop klienta). Wynik: document-service `24 passed` (testy z pierwszych wersji bez zmian), search-service `14 passed`.

Próby ręczne: rejestr z `eureka-server/` w Dockerze (colima), document-service i search-service uruchomione jak w sekcji Uruchomienie, bazy od nowa.

| Scenariusz | Stan początkowy i żądanie | Oczekiwany wynik | Wynik rzeczywisty | Przywrócenie stanu |
|---|---|---|---|---|
| Rejestracja | rejestr, potem obie usługi; panel 8761 | obie instancje `UP` | zgodny: `DOCUMENT-SERVICE 127.0.0.1:8101 UP`, `SEARCH-SERVICE 127.0.0.1:8102 UP`; search-service dosięgnął document-service 4 s po rejestracji | niepotrzebne |
| Odnajdywanie | `POST /index/documents/2` (dokument `published`) | `200`, tytuł z document-service | zgodny: `200`, tytuł "Approximate nearest neighbour search with HNSW graphs" | niepotrzebne |
| Brak zasobu | `POST /index/documents/999` | `404` "Document 999 does not exist" | zgodny | niepotrzebne |
| Reguła search-service | `POST /index/documents/1` (dokument `draft`) | `409`, brak wpisu w indeksie | zgodny: `409` "Document 1 is not published"; `GET /index/documents/1` daje `404` | niepotrzebne |
| Awaria zależności | `Ctrl+C` w document-service, ponownie `POST /index/documents/2` | `503`; `/health` search-service `200` | zgodny: `503` "Document service is unavailable"; `/health` `200` | uruchomienie document-service |
| Ponowne uruchomienie | document-service znowu działa; to samo żądanie co sekundę | znowu `200` | zgodny: `200` od razu, bo kopia rejestru w search-service miała jeszcze ten sam adres | niepotrzebne |
| Testy automatyczne | `pytest -q` w obu usługach, bez rejestru | wszystkie przechodzą, w tym mapowanie `502` | `24 passed`, `14 passed` | niepotrzebne |

## Dowody: bramka

Zachowane bez zmian: obie usługi z ich API, bazami, cache document-service i rejestracją w Eurece oraz wszystkie testy jednostkowe. Dodane: `gateway/` (konfiguracja bramki) i `tests/integration/`. Zmienione: search-service usuwa z indeksu dokument, który przestał być opublikowany (nowy test, razem 24 i 15 testów), oraz pliki README.

Testy integracyjne (`tests/integration/test_gateway_integration.py`, wynik `5 passed` przy działającym systemie):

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

## Ograniczenia

- **Niedostępna usługa:** search-service odpowiada `503` od razu po odmowie połączenia; przy zawieszonej usłudze czeka do 3 s. Nie ma ponawiania ani wyłącznika obwodu.
- **Kopia rejestru:** klient odświeża ją co 30 s, więc po zatrzymaniu usługi jej adres może jeszcze przez chwilę być w kopii (wynik: odmowa połączenia, czyli `503`). Po `Ctrl+C` klient wyrejestrowuje instancję; po nagłej awarii wpis znika dopiero po wygaśnięciu dzierżawy (90 s), a mechanizm self-preservation może to opóźnić. W próbie wpis zniknął z odpowiedzi rejestru 26 s po `Ctrl+C`: serwer odpowiada z pamięci podręcznej odświeżanej co około 30 s. Z tego samego powodu nowa instancja nie jest widoczna dla innych usług od razu po rejestracji.
- **Niedostępny rejestr:** usługi startują i obsługują żądania; search-service korzysta z już pobranej kopii rejestru, a nowy proces bez kopii odpowiada `503`.
- **Bramka:** jedna instancja to pojedynczy punkt awarii dla klientów. Nie uwierzytelnia ani nie szyfruje ruchu i nie zamyka portów 8101 i 8102, które nadal są dostępne lokalnie. Po zatrzymaniu usługi bramka przez czas odświeżenia kopii rejestru kieruje ruch pod stary adres i zwraca `500` zamiast `503`; w próbie trwało to co najmniej 10 s. Takie odpowiedzi tworzy sama bramka, więc nie mają nagłówka `X-Gateway` z `default-filters`.
- **Spójność indeksu:** wpis jest kopią z chwili indeksowania. Archiwizacja dokumentu nie usuwa wpisu od razu: znika dopiero przy ponownym indeksowaniu, które zwraca `409` i usuwa nieaktualną kopię. Do tego czasu zarchiwizowany dokument może pojawiać się w wynikach.

## Dokumentacja wykorzystana podczas pracy

| Źródło i wersja | Rozwiązywany problem | Zastosowanie | Jak sprawdzono |
|---|---|---|---|
| [py-eureka-client](https://github.com/keijack/python-eureka-client) 0.13.3 | rejestracja usługi Python i wywołanie drugiej usługi po nazwie, bez gubienia kodu `404` | `EurekaClient` ze `strict_service_error_policy=False`, `start()` i `stop()` w lifespan, `do_service(..., return_type="json", timeout=3)` | testy mapowania błędów; ręcznie `404` dla dokumentu 999 |
| Netflix: [Eureka REST operations](https://github.com/Netflix/eureka/wiki/Eureka-REST-operations) | co klient wysyła do rejestru i kiedy znika wpis | rejestracja (`POST`), heartbeat (`PUT`), wyrejestrowanie (`DELETE`) przy zamykaniu; adres bazowy bez `/eureka`, bo serwer Spring udostępnia API pod `/eureka/*` | panel 8761 po starcie i po `Ctrl+C` |
| Spring Cloud Gateway: [Configuration Properties](https://docs.spring.io/spring-cloud-gateway/reference/appendix.html), Spring Cloud 2025.1.3 | trasy do dwóch usług z jawnymi limitami czasu i nagłówkiem diagnostycznym | `spring.cloud.gateway.server.webflux.routes`, `httpclient.connect-timeout`, `httpclient.response-timeout`, `default-filters` w `gateway/src/main/resources/application.yml` | testy integracyjne sprawdzają `X-Gateway`; brak nagłówka przy braku trasy |
| Spring Cloud Gateway: [StripPrefix](https://docs.spring.io/spring-cloud-gateway/reference/spring-cloud-gateway-server-webflux/gatewayfilter-factories/stripprefix-factory.html) i [ReactiveLoadBalancerClientFilter](https://docs.spring.io/spring-cloud-gateway/reference/spring-cloud-gateway-server-webflux/global-filters.html) | usunięcie `/api` przed przekazaniem i wybór instancji po nazwie z rejestru | `StripPrefix=1` i `uri: lb://DOCUMENT-SERVICE`, `lb://SEARCH-SERVICE` | logi Uvicorna pokazują ścieżki bez `/api`; po zatrzymaniu usługi bramka zwraca błąd tylko dla jej trasy |
| FastAPI: [Lifespan Events](https://fastapi.tiangolo.com/advanced/events/) | start klienta rejestru po przygotowaniu bazy i cache oraz zamknięcie w odwrotnej kolejności | `storage_lifespan` zagnieżdżony w `lifespan` w `create_app()` | `test_registry_client_follows_app_lifecycle` |

## Autor i AI

- Autor: Piotr Gorzkiewicz
- AI: Claude Opus 5.5 (Anthropic), pomoc przy projekcie drugiej usługi, konfiguracji bramki oraz szkicu kodu, testów i README. Weryfikacja: testy obu usług, próba z odwróconą kolejnością obsługi wyjątków (testy ją wykrywają) i ręczne scenariusze z rzeczywistym rejestrem.
