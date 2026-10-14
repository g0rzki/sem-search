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
