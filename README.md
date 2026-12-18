# Meal Planner

A self-hosted Flask web application for planning meals, managing recipes, tracking fridge/freezer inventory, and generating shopping lists.

## Features

- **Weekly meal planning** — organize breakfast/lunch/dinner per day, with leftover-aware planning
- **Recipe management** — Markdown files with YAML frontmatter, image handling, labels, difficulty, side dishes
- **Fridge & freezer inventory** — track leftovers with cooking dates, shelf life, and frozen flags
- **Shopping lists** — auto-generated from your meal plan, with checked/reset state
- **AI-assisted features (optional)** — recipe Q&A chat and AI recipe edits via any Ollama-compatible LLM. The app works fully without it; these features just return an error if no LLM endpoint is configured.
- **Email notifications** — weekly plan emails and leftover alerts via SMTP
- **MCP server** — optional AI-integration endpoint wrapping the app's API

---

## Quick Start with Docker Compose (recommended)

```bash
git clone https://github.com/at345345/meal_planner_v2.git
cd meal_planner_v2
docker compose up -d --build
```

The app will be available at **http://localhost:5000**.

Your data (recipes, database, assets) persists in the `./data` directory.

A working `docker-compose.yaml` is included — it builds the image locally, mounts `./data` for persistence, and wires up the env vars:

```yaml
services:
  mealplanner:
    build: .                                          # builds from the local Dockerfile
    image: ghcr.io/at345345/meal_planner_v2:latest    # (or comment out `build` to pull this instead)
    container_name: mealplanner
    restart: unless-stopped
    ports:
      - "5000:5000"
    volumes:
      - ./data:/app/data
    extra_hosts:
      - "host.docker.internal:host-gateway"           # reach Ollama/MinIO on the host (Linux)
    environment:
      - BASE_URL=http://localhost:5000                # (Optional)
      - OLLAMA_URL=http://host.docker.internal:11434  # (Optional)
      - OLLAMA_MODEL=gemma4:e4b                       # (Optional)
      - MINIO_UPLOADER_URL=http://host.docker.internal:11461  # (Optional)
```

Useful commands:

```bash
docker compose up -d        # start in background
docker compose logs -f      # follow logs
docker compose down         # stop (data in ./data is kept)
```

### Using the pre-built image

To skip building, comment out the `build: .` line in `docker-compose.yaml` so Compose pulls the image published to GitHub Container Registry, then `docker compose up -d`.

---

## Configuration

**Every environment variable below is optional.** The app starts and runs perfectly with an empty environment — all of these only enable extra integrations (AI chat, image uploads, share links) when you actually use those features.

Set them in `docker-compose.yaml` under `environment:` or pass them with `docker run -e`:

| Variable | Required? | Default | What it enables |
|---|---|---|---|
| `BASE_URL` (Optional) | No | *(derived from the request)* | Public URL used in shared-recipe emails/links |
| `OLLAMA_URL` (Optional) | No | `http://localhost:11434` | AI features (recipe chat & AI edits). If unset/unreachable, only those features error out — the rest of the app is unaffected. |
| `OLLAMA_MODEL` (Optional) | No | `gemma4:e4b` | Which model to send to Ollama |
| `MINIO_UPLOADER_URL` (Optional) | No | `http://localhost:11461` | Optional MinIO image uploader service |

If you don't run Ollama or MinIO, you can delete those lines from `docker-compose.yaml` entirely — nothing else changes.

Example — enabling AI features with an Ollama instance on another machine:

```yaml
environment:
  - OLLAMA_URL=http://192.168.1.50:11434
  - OLLAMA_MODEL=llama3.1:8b
```

### Email notifications (optional)

Create a `config.json` in the project root (or `data/config.json` for persistence inside Docker) with your SMTP settings:

```json
{
    "smtp": {
        "host": "smtp.gmail.com",
        "port": 587,
        "username": "you@gmail.com",
        "password": "your-app-password",
        "use_tls": true
    },
    "from_email": "you@gmail.com"
}
```

Email features are disabled gracefully if this file is absent.

---

## Run Manually (without Docker)

### Requirements

- Python 3.10+
- `ffmpeg` (for audio processing) and `wkhtmltopdf` (for recipe PDF export) installed on the host

```bash
# Ubuntu/Debian
sudo apt-get install ffmpeg wkhtmltopdf
```

### Setup

```bash
git clone https://github.com/at345345/meal_planner_v2.git
cd meal_planner_v2

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

python app.py
```

The app runs on **http://localhost:5000**. Data is stored in `./data` (SQLite database, recipes, assets).

Optionally set environment variables before starting:

```bash
OLLAMA_URL=http://localhost:11434 OLLAMA_MODEL=llama3.1:8b python app.py
```

---

## Run with Docker (without Compose)

```bash
docker build -t mealplanner .
docker run -d \
  --name mealplanner \
  -p 5000:5000 \
  -v $(pwd)/data:/app/data \
  -e OLLAMA_URL=http://host.docker.internal:11434 \
  -e OLLAMA_MODEL=gemma4:e4b \
  mealplanner
```

> On Linux, add `--add-host=host.docker.internal:host-gateway` if you reference `host.docker.internal`.

---

## Data & Persistence

Everything the app produces lives in the `data/` directory:

- `data/history.db` — SQLite database (meal plans, inventory, settings)
- `data/recipes/` — Markdown recipe files
- `data/assets/` — recipe images and thumbnails
- `data/config.json` — SMTP/email configuration

Back up or migrate by copying this directory.

## Documentation

- [`docs/Application Details.md`](docs/Application%20Details.md) — architecture overview
- [`docs/api_docs.md`](docs/api_docs.md) — JSON API reference
- [`docs/db_info.md`](docs/db_info.md) — database schema notes
- [`docs/ollama.md`](docs/ollama.md) — Ollama integration guide

## License

See the repository for license information.
