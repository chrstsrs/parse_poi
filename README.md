# Parse Poi
Minimal Django project that imports Point of Interest (PoI) data from CSV / JSON / XML into a local database and lets you browse it in Django Admin.
What’s included:

- poi app with PoI model (name, external_id, category, latitude, longitude, ratings_avg)

- Django Admin configured to:

    - show: internal ID, name, external ID, category, avg. rating

    - search: internal ID (exact), external ID

    - filter: category

- Streaming management command: import_poi (handles very large files)

## Requirements

- Python 3.10+

- SQLite (default; no extra setup)

Setup a virtual environment
``` bash
python -m venv venv
```
Activate it:

- On Windows PowerShell
``` bash
.\venv\Scripts\Activate.ps1
```
- On macOS/Linux
``` bash
source venv/bin/activate
```
Install the requirements and migrate
``` bash
pip install -r requirements.txt
```
Make migrations (optional) and migrate
``` bash
python manage.py makemigrations
python manage.py migrate
```

Run the admin

``` bash
python manage.py createsuperuser
python manage.py runserver
```
visit:

http://127.0.0.1:8000/admin/


## Import data (streaming)

It automatically detects the file extension (.csv, .json, .xml) and routes each to the correct streaming importer.

During import, invalid records are skipped (e.g., missing/non-numeric coordinates) so the job keeps running. At the end of each file, a summary reports how many rows were imported and how many were skipped. If you need to avoid duplicates when re-running the same file, set unique=True on external_id to make imports idempotent.
- CSV (headers: poi_id, poi_name, poi_latitude, poi_longitude, poi_category, poi_ratings)
``` bash
python manage.py import_poi assets/pois.csv
```

- JSON (array of objects with id, name, coordinates{latitude, longitude}, category, ratings, description)
``` bash
python manage.py import_poi assets/pois.json
```

- XML (records with pid, pname, platitude, plongitude, pcategory, pratings)
``` bash
python manage.py import_poi assets/pois.xml
```

The importer skips rows missing latitude/longitude. It batches inserts for speed and low memory.

## Notes

This project intentionally does not expose an API (no DRF/views/urls), per exercise scope.

For very large files (~1M rows), imports may take time on SQLite. The command streams files to keep memory low.
