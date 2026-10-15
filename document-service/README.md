# Document Service

Usługa przechowuje dokumenty i zarządza ich publikacją. Tylko dokumenty opublikowane będą dostępne do wyszukiwania.

## Uruchomienie i testy

Wymagania: Python 3.12 lub nowszy. Polecenia wykonuje się w katalogu `document-service/`.

**macOS / Linux:**

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m uvicorn app.main:app --reload --port 8101
```

**Windows (PowerShell):**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8101
```

Dokumentacja API: [Swagger UI](http://localhost:8101/docs). Sprawdzenie działania: `curl -s http://localhost:8101/health` zwraca `{"status":"ok","service":"document-service"}`.

## 1. Problem i granice

Użytkownik chce znaleźć dokumenty pasujące znaczeniowo do zapytania, nawet gdy używają innych słów (np. "car" i "vehicle"). Zanim dokument da się wyszukać, trzeba go dodać i opublikować. Tym zajmuje się document-service.

**Usługa odpowiada za:**

- przechowywanie dokumentów (tytuł, treść, tagi),
- walidację danych i unikalność tytułu,
- cykl życia dokumentu (statusy i dozwolone przejścia),
- listę dokumentów z filtrem po statusie i stronicowaniem.

**Usługa nie odpowiada za:**

- embeddingi, indeksy i wyszukiwanie (search-service),
- konta użytkowników i uwierzytelnianie,
- interfejs WWW.

**Pojęcia domenowe:**

| Pojęcie | Znaczenie | Kto zmienia |
|---|---|---|
| Dokument | tytuł, treść i tagi (np. kategoria arXiv `cs.IR`) | autor przez API usługi |
| Status | etap cyklu życia: `draft`, `published`, `archived` | autor przez zmianę statusu |
| Indeks wyszukiwania | opublikowane dokumenty zapisane jako wektory i indeks pełnotekstowy | tylko search-service |
| Zapytanie | tekst, tryb wyszukiwania i liczba wyników | użytkownik wyszukujący |

Autor to rola (może nim być np. skrypt importu), a nie konto użytkownika.

**Planowane usługi:**

| Usługa | Odpowiedzialność | Własne dane | Operacje | Potrzebuje od innej usługi |
|---|---|---|---|---|
| document-service (port 8101) | dokumenty i ich publikacja | dokumenty ze statusem | lista, szczegóły, dodanie, zmiana statusu | nic |
| search-service (port 8102, planowana) | indeksowanie i wyszukiwanie | indeks: kopia tekstu, embedding, indeks pełnotekstowy | synchronizacja indeksu, wyszukiwanie | listy opublikowanych dokumentów |

Podział wynika z odpowiedzialności, a nie z tabel: document-service decyduje, co jest opublikowane, a search-service, jak to przeszukać. Każda usługa zmienia tylko własne dane. Dokument w document-service ma status i cykl życia, a w search-service jest tylko wpisem indeksu (tekst i wektor), więc to dwa osobne konteksty (bounded context).

**Przyszła komunikacja (szkic, jeszcze niezaimplementowany).** Search-service pobiera opublikowane dokumenty strona po stronie:

```
GET /documents?status=published&limit=100&offset=0
```

Odpowiedź `200`:

```json
[{"id": 2, "title": "Approximate nearest neighbour search with HNSW graphs", "content": "...", "tags": ["cs.DS", "cs.IR"], "status": "published"}]
```

Jeśli document-service nie odpowiada, synchronizacja kończy się błędem `503`, a wyszukiwanie działa dalej na istniejącym indeksie.

## 2. Model i reguła biznesowa

| Pole | Typ | Zasady | Kto nadaje |
|---|---|---|---|
| `id` | liczba | kolejne liczby od 1 | serwer |
| `title` | tekst | wymagany, od 1 do 200 znaków, unikalny bez rozróżniania wielkości liter | klient |
| `content` | tekst | wymagany, od 1 do 5000 znaków | klient |
| `tags` | lista tekstów | opcjonalna, najwyżej 10 tagów po 50 znaków | klient |
| `status` | `draft`, `published` albo `archived` | nowy dokument ma `draft` | serwer, zmiana przez `PATCH /documents/{id}/status` |

Spacje na początku i końcu tekstu są usuwane, więc tytuł złożony z samych spacji jest niepoprawny. Przy tworzeniu klient podaje tylko `title`, `content` i `tags`. Próba podania `id` lub `status` kończy się błędem `422`.

**Reguła biznesowa: cykl życia dokumentu.** Dozwolone przejścia to `draft` do `published`, `draft` do `archived` oraz `published` do `archived`. Zarchiwizowanego dokumentu nie można ponownie opublikować ani przywrócić do szkicu, a opublikowany nie wraca do szkicu. Ustawienie tego samego statusu jest dozwolone i nic nie zmienia.

- Dozwolone: dokument 1 ma `draft`, `PATCH /documents/1/status` z `{"status": "published"}` zwraca `200`.
- Niedozwolone: dokument 3 ma `archived`, `PATCH /documents/3/status` z `{"status": "published"}` zwraca `409`, a status zostaje `archived`.

Nieznany status (np. `"deleted"`) to błąd danych (`422`). Reguła jest sprawdzana przed zmianą danych, więc odrzucona operacja niczego nie zmienia. Archiwizacja to świadome wycofanie dokumentu z wyszukiwania, dlatego nie da się jej cofnąć przypadkiem.

**Dane początkowe** (tworzone przy każdym starcie usługi):

| id | title | status |
|---|---|---|
| 1 | Dense retrieval with sentence embeddings | `draft` |
| 2 | Approximate nearest neighbour search with HNSW graphs | `published` |
| 3 | Ranking documents with inverted indexes | `archived` |
