# Use an official Python runtime (pinned to bookworm: trixie dropped the wkhtmltopdf package)
FROM python:3.10-slim-bookworm

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FLASK_APP=app.py \
    FLASK_RUN_HOST=0.0.0.0 \
    RECIPES_PATH=/app/recipes

# Set the working directory in the container
WORKDIR /app

# Install system dependencies (ffmpeg for pydub, git for recipes).
# wkhtmltopdf is no longer in Debian bookworm repos, so install the official
# wkhtmltox .deb (https://github.com/wkhtmltopdf/packaging) — needed for recipe PDFs.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg git wget ca-certificates && \
    wget -q https://github.com/wkhtmltopdf/packaging/releases/download/0.12.6.1-3/wkhtmltox_0.12.6.1-3.bookworm_amd64.deb -O /tmp/wkhtmltox.deb && \
    apt-get install -y --no-install-recommends /tmp/wkhtmltox.deb && \
    rm -f /tmp/wkhtmltox.deb && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

# Create the recipes directory (recipes are user-provided via the data volume
# or the app UI).
RUN mkdir -p /app/recipes


# Copy the requirements file and install Python dependencies
COPY requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the application code into the working directory
COPY . .

# Expose the port the app runs on
EXPOSE 5000

# The command to run the application
CMD ["python", "app.py"]