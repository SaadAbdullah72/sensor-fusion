# Sensor Fusion Platform

A multi-sensor geospatial platform. It stores observations from five sensors (Sentinel-2, Sentinel-1, USGS 3DEP LiDAR, NEXRAD weather radar, UAV drone photos), shows them on a web map, analyses coverage, detects objects in drone photos with latitude/longitude, and generates PDF area reports.

## Requirements

- [Git](https://git-scm.com/)
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (running)
- [Node.js](https://nodejs.org/) LTS (for the web interface)
- About 15 GB free disk space (Docker images and data)

## Project structure

```
backend/       FastAPI API, ingestion, previews, heatmap, detections, reports
geoai_agent/   Rule-based analysis service and natural-language questions
detector/      Object detection (runs on demand)
frontend/      Expo / React Native web interface
db/            schema.sql and seed.sql (database setup)
docker-compose.yml
```

## Setup

### 1. Clone

```
git clone https://github.com/<username>/<repo>.git
cd <repo>
```

### 2. Create your environment files

Copy each example file and fill in the values. These files are ignored by Git; never commit them.

```
copy .env.example .env
copy backend\.env.example backend\.env
copy frontend\.env.example frontend\.env
```

| File | Variable | Needed for |
|---|---|---|
| `.env` | `GROQ_API_KEY` | Natural-language questions by place name (get a key at console.groq.com). The rest of the platform works without it. |
| `backend/.env` | `DATABASE_URL` | Keep the value from the example. |
| `backend/.env` | `COPERNICUS_*` | Downloading Sentinel-1/2 data (free account at dataspace.copernicus.eu, create S3 credentials there). |
| `frontend/.env` | `EXPO_PUBLIC_*` | API addresses. Keep the defaults. |

### 3. Start the backend services

```
docker compose up --build -d
```

The first build takes several minutes. The backend needs about a minute after starting to become ready (it loads a large library). Check:

```
curl.exe http://localhost:8000/sensors
```

When it returns JSON, run the database migrations:

```
docker compose exec backend alembic upgrade head
```

API documentation: http://localhost:8000/docs

### 4. Start the web interface

```
cd frontend
npm install
npx expo start --web
```

Open http://localhost:8081.

## Services and ports

| Service | Address |
|---|---|
| Web interface | http://localhost:8081 |
| Backend API | http://localhost:8000 |
| GeoAI agent | http://localhost:8001 |
| PostgreSQL / PostGIS | localhost:5433 (database `sensor_fusion`) |

## Adding data

The repository contains no data. Put files in `backend/data/`. Folders are created automatically when the backend starts.

- **Sentinel-1 / Sentinel-2 / NEXRAD:** files placed in `backend/data/sentinel1`, `sentinel2` or `nexrad` are ingested automatically within 30 seconds. Helper scripts download them for a location:

```
docker compose exec backend python scripts/fetch_nexrad.py KTBW 2026/11/09
docker compose exec backend python scripts/fetch_sentinel.py s2 27.959 -82.832
docker compose exec backend python scripts/fetch_sentinel.py s1 27.959 -82.832
```

- **LiDAR (USGS 3DEP):**

```
docker compose exec backend python scripts/fetch_3dep.py 27.958 -82.832
```
If the server refuses the download (HTTP 429), download the file shown in the output manually into `backend/data/usgs3dep/` and run the command again.

- **UAV drone photos:** download a geotagged dataset (for example `sand_key` from the table at https://github.com/OpenDroneMap/ODMdata), put the photos in `backend/data/sandkey/`, then:

```
curl.exe -X POST "http://localhost:8000/ingest/uav-exif?flight_folder_path=/app/data/sandkey"
```
The response contains the observation id used below.

## Object detection

```
docker compose run --rm detector python detect.py <observation_id> --static-radius 3.5 --person-min-width 0.35
```

- The first run builds the image and downloads the models (several GB).
- Add `--reuse` to repeat the fast steps using cached detections.

## Everyday commands

```
docker compose up -d            # start
docker compose down             # stop
docker compose logs backend     # backend logs
docker compose down -v          # stop and DELETE the database
```

## Troubleshooting

- **"Empty reply from server" right after starting:** the backend is still booting. Wait a minute and retry.
- **Map shows no data:** no observations have been ingested yet (see "Adding data").
- **Frontend shows "Failed to fetch":** the backend is not running or `frontend/.env` has the wrong address. Restart Expo with `npx expo start --web --clear` after changing `.env`.

## Working with Git

- Never commit `.env` files or `backend/data/`.
- Create a branch for each change (`git checkout -b feature/name`), push it, and open a Pull Request. Do not commit directly to `main`.

## Data sources and attribution

Contains modified Copernicus Sentinel data. NEXRAD data from NOAA/Unidata. LiDAR from USGS 3DEP. Map data © OpenStreetMap contributors.
