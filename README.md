# NARO Agricultural Data Platform (exam project, Question One)

Uganda Christian University, MSc Data Science and Analytics.
Data Engineering and Cloud Computing, Advent 2026 project based examination.
Bwire Jude Wandera (Reg No S25M19/025, Student No B35390).

The technical report (UCU answer script) is in [`report/`](report/): [PDF](report/B35390_Data_Engineering_and_Cloud_Computing_Answer_Script.pdf) and Word.

Local simulation of a cloud data platform for the National Agricultural Research
Organisation case study: offline collection in five districts, central
ingestion, validation, a star-schema warehouse, indicators and a dashboard.

The data is the synthetic NARO sample dataset supplied with the exam.

## How to run

Needs Python 3.10 or newer with pandas, numpy and matplotlib (nothing else).

```
cd NARO_Data_Platform
python run_pipeline.py                     # full run, about 5 seconds
python -m unittest discover -s tests -v    # 15 tests
```

Open `outputs/dashboard/naro_dashboard.html` in a browser for the dashboard.
The notebook `notebooks/NARO_Pipeline_Walkthrough.ipynb` runs the same steps
one at a time with the results shown under each cell.

To regenerate the diagrams (needs Graphviz): `python make_diagrams.py`.

With Docker: `docker build -t naro-pipeline .` then `docker run --rm naro-pipeline`.
The tests also run automatically on GitHub Actions on every push
(`.github/workflows/tests.yml`).

## Folder guide

| Path | What it holds |
|---|---|
| `data/source_raw/` | the exam files exactly as supplied (mobile forms, CSV uploads, weather JSON, market prices, production, geospatial) |
| `data/reference/` | district and crop lookups, data dictionary |
| `data/provided_processed/` | the clean files supplied with the exam, used only to test our cleaning |
| `naro_platform/config.py` | paths, connectivity assumptions, validation limits |
| `naro_platform/storage.py` | object storage stand-in with SHA-256 manifests |
| `naro_platform/edge_sync.py` | district device outbox (SQLite) and store-and-forward sync |
| `naro_platform/ingest.py` | batch uploads, weather API pull with retry and watermark, bronze build |
| `naro_platform/quality.py` | data quality rule register (39 rules) and issue log |
| `naro_platform/transform.py` | validation, cleaning, farmer reconciliation, quarantine (bronze to silver) |
| `naro_platform/warehouse.py` | star schema load, PII split, indicator queries |
| `naro_platform/dashboard.py` | charts and the HTML dashboard |
| `sql/01_schema.sql` | warehouse DDL (SQLite, with PostgreSQL notes) |
| `sql/02_indicators.sql` | the analytical queries (9 named queries) |
| `tests/test_pipeline.py` | unit and end to end tests |
| `docs/diagrams/` | architecture, data flow, ERD and sync diagrams (Graphviz source and PNG) |
| `outputs/` | everything the pipeline writes: edge devices, lake zones, warehouse, quality reports, indicators, figures, dashboard screenshots, dashboard, logs (including the runs and test results from the student's computer) |
| `report/` | the technical report (UCU answer script) as PDF (submitted version) and Word |
| `Dockerfile`, `.github/workflows/tests.yml` | container build and continuous integration |

## Pipeline stages

1. Offline capture into a SQLite outbox per district, then sync over a simulated
   unreliable link (connection probability per district in `config.py`).
2. District office and GIS files uploaded to the landing zone with manifests.
3. Weather pulled from a mock paginated JSON API with retry and an incremental watermark.
4. Bronze: checksums verified, lineage columns added, duplicate resends removed.
5. Silver: 39 rules applied; rows fixed, nulled, warned or quarantined, every decision logged.
6. Gold: star schema in `outputs/warehouse/naro_dw.sqlite`; phone numbers kept in a separate restricted store.
7. Indicators, charts and the dashboard.

Running the pipeline again is safe: synced device records are not resent, the
weather pull only asks for new observations, and the warehouse is rebuilt.
