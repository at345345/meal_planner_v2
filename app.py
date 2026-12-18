import os
import sys
import json
import random
import markdown
import re
import time
import subprocess
import shutil
import unicodedata
import difflib
from datetime import datetime, timedelta
# Import requests for downloading
import requests
import pdfkit
import email_utils
# Import warnings to suppress SSL warnings
import warnings
from requests.packages.urllib3.exceptions import InsecureRequestWarning
from flask import Flask, render_template, render_template_string, abort, redirect, url_for, request, jsonify, flash, send_file, send_from_directory, Response
from collections import defaultdict
from werkzeug.utils import secure_filename
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.orm.attributes import flag_modified
import frontmatter
import email_utils
from io import BytesIO 
import zipfile
import tempfile
import threading
import uuid
import copy
import asyncio
import mcp_server
from asgiref.wsgi import WsgiToAsgi
from starlette.applications import Starlette
from starlette.routing import Mount
from PIL import Image, ImageOps

# Suppress only the single warning from urllib3 needed for verify=False
warnings.simplefilter('ignore', InsecureRequestWarning)

app = Flask(__name__)

# --- SQLAlchemy Configuration ---
# Set the path for the SQLite database file
db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'history.db')
os.makedirs(os.path.dirname(db_path), exist_ok=True) # Ensure the 'data' directory exists

app.config['SQLALCHEMY_DATABASE_URI'] = f'sqlite:///{db_path}'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)

# --- Configuration Loading ---
def load_app_config():
    """Loads configuration from config.json (root) or data/config.json."""
    # Priority 1: root config.json
    try:
        if os.path.exists('config.json'):
            with open('config.json', 'r') as f:
                return json.load(f)
    except:
        pass
    
    # Priority 2: data/config.json
    try:
        with open('data/config.json', 'r') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

APP_CONFIG = load_app_config()

# --- Configuration ---
# Move recipes and assets into 'data' for persistence
RECIPES_DIR = os.path.join('data', 'recipes')
ASSETS_DIR = os.path.join('data', 'assets')

app.config['SECRET_KEY'] = 'a-very-secret-key-for-flash-messages' 
app.config['UPLOAD_FOLDER'] = 'data'


# --- Error Pages (themed, mobile-safe) ---
@app.errorhandler(404)
def not_found(e):
    return render_template_string('''
<!doctype html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>404 - Page Not Found</title>
    <link rel="stylesheet" href="{{ url_for('static', filename='css/style.css') }}">
    <style>
        .error-page { min-height: 100vh; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 16px; padding: 24px; text-align: center; }
        .error-page h1 { font-size: 3rem; margin: 0; color: var(--md-primary); }
        .error-page p { color: var(--md-on-surface-variant); margin: 0; }
    </style>
</head>
<body>
    <div class="error-page">
        <h1>404</h1>
        <p>That page doesn't exist (or the recipe was moved).</p>
        <a href="{{ url_for('dashboard') }}" class="btn btn-primary">Go to Dashboard</a>
    </div>
</body>
</html>'''), 404


@app.errorhandler(500)
def internal_error(e):
    return render_template_string('''
<!doctype html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>500 - Server Error</title>
    <link rel="stylesheet" href="{{ url_for('static', filename='css/style.css') }}">
    <style>
        .error-page { min-height: 100vh; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 16px; padding: 24px; text-align: center; }
        .error-page h1 { font-size: 3rem; margin: 0; color: var(--md-error); }
        .error-page p { color: var(--md-on-surface-variant); margin: 0; }
    </style>
</head>
<body>
    <div class="error-page">
        <h1>500</h1>
        <p>Something went wrong on our side. Please try again.</p>
        <a href="{{ url_for('dashboard') }}" class="btn btn-primary">Go to Dashboard</a>
    </div>
</body>
</html>'''), 500

def get_category_list():
    """Returns a list of category names (strings) for backward compatibility and routes."""
    return [c['name'] for c in get_all_categories()]

def find_category(cat_str):
    """Finds the canonical category name from a string (slug or name, case-insensitive)."""
    if not cat_str: return None
    categories = get_all_categories()
    for c in categories:
        if c['slug'] == cat_str.lower() or c['name'].lower() == cat_str.lower():
            return c['name']
    return None

# Ensure directories exist on startup
os.makedirs(RECIPES_DIR, exist_ok=True)
os.makedirs(ASSETS_DIR, exist_ok=True)
ASSETS_INGREDIENTS_DIR = os.path.join(ASSETS_DIR, 'ingredients')
os.makedirs(ASSETS_INGREDIENTS_DIR, exist_ok=True)

# Migration: Move old files if they exist
def migrate_storage():
    old_recipes = 'recipes'
    old_assets = 'assets'
    
    # Check if old directories exist and are not the same as new ones
    for old, new in [(old_recipes, RECIPES_DIR), (old_assets, ASSETS_DIR)]:
        if os.path.exists(old) and os.path.abspath(old) != os.path.abspath(new):
            print(f"Migrating {old} to {new}...")
            for item in os.listdir(old):
                s = os.path.join(old, item)
                d = os.path.join(new, item)
                if os.path.exists(d):
                    if os.path.isdir(s): shutil.rmtree(s)
                    else: os.remove(s)
                else:
                    shutil.move(s, d)
            try:
                os.rmdir(old)
            except OSError:
                pass # Directory not empty or other issue

migrate_storage()

# --- SQLAlchemy Models ---
class Setting(db.Model):
    id = db.Column(db.String, primary_key=True)
    data = db.Column(db.JSON, nullable=False)

class MealPlan(db.Model):
    id = db.Column(db.String, primary_key=True) # "year-week"
    data = db.Column(db.JSON, nullable=False)

class PlanHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    data = db.Column(db.JSON, nullable=False)

class DayHistory(db.Model):
    id = db.Column(db.String, primary_key=True) # "year-week-category-day_index"
    data = db.Column(db.JSON, nullable=False)

class RefreshHistory(db.Model):
    id = db.Column(db.String, primary_key=True) # "year-week-category-day_index"
    data = db.Column(db.JSON, nullable=False)


class Leftover(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    data = db.Column(db.JSON, nullable=False)

class Snack(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    data = db.Column(db.JSON, nullable=False)

class Category(db.Model):
    id = db.Column(db.String, primary_key=True) # slug
    data = db.Column(db.JSON, nullable=False) # {name: "Breakfast"}

class Instance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    data = db.Column(db.JSON, default=dict, nullable=False)
    @property
    def name(self): return self.data.get('name', 'Unknown')
    @property
    def url(self): return self.data.get('url', '')

class Recipe(db.Model):
    id = db.Column(db.String, primary_key=True) # filename
    data = db.Column(db.JSON, nullable=False)

class RecipeCookLog(db.Model):
    id = db.Column(db.String, primary_key=True) # recipe filename
    data = db.Column(db.JSON, nullable=False)
    # data: {'last_planned': 'YYYY-MM-DD', 'last_planned_at': '<ISO-8601 local>'}

class Ingredient(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    data = db.Column(db.JSON, nullable=False) # {name: "Ingredient Name", image_url: "...", ...}

class AIJob(db.Model):
    id = db.Column(db.String, primary_key=True) # UUID
    data = db.Column(db.JSON, nullable=False) # {filename, changes, status, result, error, original_content, created_at}

class AIDraft(db.Model):
    id = db.Column(db.String, primary_key=True) # UUID
    data = db.Column(db.JSON, nullable=False) # {filename, prompt, section, created_at}

class RecipeComment(db.Model):
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    data = db.Column(db.JSON, nullable=False)
    # data: {
    #   'filename': str,        # recipe filename (comment key)
    #   'text': str,
    #   'created_at': str,      # ISO-8601 local, e.g. datetime.now().isoformat()
    #   'updated_at': str | None # ISO-8601 local, set when edited, None otherwise
    # }

def format_comment_time(iso_str):
    """'2025-07-18T14:45:00' -> 'Jul 18, 2025 2:45 PM'"""
    if not iso_str:
        return None
    from datetime import datetime as _dt
    return _dt.fromisoformat(iso_str).strftime('%b %d, %Y %-I:%M %p')

def format_relative_time(iso_str):
    """'2025-07-18T14:45:00' -> '(2 days ago)' — returns WITH parentheses."""
    if not iso_str:
        return None
    from datetime import datetime as _dt
    now = _dt.now()
    ts = _dt.fromisoformat(iso_str)
    if ts.tzinfo is not None:
        ts = ts.replace(tzinfo=None)
    diff = now - ts
    seconds = int(diff.total_seconds())

    if seconds < 0:
        return "(just now)"

    if seconds < 60:
        return "(just now)"
    
    minutes = seconds // 60
    if minutes < 60:
        return f"({minutes} min ago)"
    
    hours = minutes // 60
    if hours < 24:
        unit = "hour" if hours == 1 else "hours"
        return f"({hours} {unit} ago)"
    
    days = diff.days
    if days < 7:
        unit = "day" if days == 1 else "days"
        return f"({days} {unit} ago)"
    
    weeks = days // 7
    if days < 30:
        unit = "week" if weeks == 1 else "weeks"
        return f"({weeks} {unit} ago)"
    
    months = days // 30
    if days < 365:
        unit = "month" if months == 1 else "months"
        return f"({months} {unit} ago)"
    
    years = days // 365
    unit = "year" if years == 1 else "years"
    return f"({years} {unit} ago)"

# --- Sync State ---
pull_status = {'status': 'idle', 'message': ''}
pull_lock = threading.Lock()

import_status = {'status': 'idle', 'current_file': '', 'count': 0, 'total': 0, 'assets_imported': 0, 'errors': []}
import_lock = threading.Lock()

# --- Database Helpers ---
def check_and_migrate_db():
    """Ensures database tables are created."""
    with app.app_context():
        print(f"DEBUG: Initializing database at {app.config['SQLALCHEMY_DATABASE_URI']}")
        print(f"DEBUG: Registered tables: {list(db.metadata.tables.keys())}")
        db.create_all()
        # Verify tables actually exist
        from sqlalchemy import inspect
        inspector = inspect(db.engine)
        existing_tables = inspector.get_table_names()
        print(f"DEBUG: Tables in database: {existing_tables}")
        
        if 'recipe' not in existing_tables:
            print("WARNING: 'recipe' table still missing after create_all!")
            # Force creation of specific model if missing
            Recipe.__table__.create(db.engine)
            print("DEBUG: Forced creation of 'recipe' table.")
            
        migrate_recipes_to_db()

def migrate_recipes_to_db():
    """Migrates recipes from RECIPES_DIR to the Recipe table in the database."""
    if not os.path.exists(RECIPES_DIR):
        return
    
    files = [f for f in os.listdir(RECIPES_DIR) if f.endswith('.md')]
    count = 0
    for filename in files:
        # Check if already in DB
        existing = db.session.get(Recipe, filename)
        if not existing:
            recipe_data = parse_recipe_file(filename)
            if recipe_data:
                new_recipe = Recipe(id=filename, data=recipe_data)
                db.session.add(new_recipe)
                count += 1
    if count > 0:
        db.session.commit()
        print(f"Migrated {count} recipes to database.")


# --- Settings Helper ---
def get_week_start_day():
    """Fetches the week start day from settings, defaults to 'monday'."""
    setting = db.session.get(Setting, 'week_start_day')
    return setting.data.get('value', 'monday') if setting else 'monday'

def get_all_labels():
    """Fetches all central labels from settings."""
    setting = db.session.get(Setting, 'labels')
    if setting:
        return setting.data.get('values', [])
    return ["Vegetarian", "Quick", "Cheap", "Healthy", "Spicy"] # Default labels

def save_labels(labels):
    """Saves the central labels list to settings."""
    setting = db.session.get(Setting, 'labels')
    if setting:
        setting.data['values'] = sorted(list(set(labels)))
        flag_modified(setting, "data")
    else:
        new_setting = Setting(id='labels', data={'values': sorted(list(set(labels)))})
        db.session.add(new_setting)
    db.session.commit()

# --- Notification Helpers ---

def get_notification_recipients():
    """Fetches the list of notification recipients from settings."""
    setting = db.session.get(Setting, 'notification_recipients')
    return setting.data.get('emails', []) if setting else []

def save_notification_recipients(emails):
    """Saves the list of notification recipients to settings."""
    setting = db.session.get(Setting, 'notification_recipients')
    if not setting:
        setting = Setting(id='notification_recipients', data={'emails': emails})
        db.session.add(setting)
    else:
        setting.data['emails'] = emails
        flag_modified(setting, "data")
    db.session.commit()

def get_label_restrictions():
    """Fetches all label restrictions from settings."""
    setting = db.session.get(Setting, 'label_restrictions')
    return setting.data.get('restrictions', []) if setting else []

def save_label_restrictions(restrictions):
    """Saves the label restrictions list to settings."""
    setting = db.session.get(Setting, 'label_restrictions')
    if not setting:
        setting = Setting(id='label_restrictions', data={'restrictions': restrictions})
        db.session.add(setting)
    else:
        setting.data['restrictions'] = restrictions
        flag_modified(setting, "data")
    db.session.commit()

def get_enabled_emails():
    """Returns a list of email addresses that have notifications enabled."""
    recipients = get_notification_recipients()
    return [r['email'] for r in recipients if r.get('enabled', False)]

# --- Category Helpers ---
def get_all_categories():
    """Fetches all categories from database, falling back to defaults if empty."""
    cats = Category.query.all()
    if not cats:
        # Initial seeding
        defaults = ['Breakfast', 'Lunch', 'Dinner', 'Side Dish', 'Dessert', 'Snack', 'Appetizer', 'Condiment', 'Drink', 'Quick Food']
        for name in defaults:
            slug = slugify(name)
            if not db.session.get(Category, slug):
                new_cat = Category(id=slug, data={'name': name})
                db.session.add(new_cat)
        db.session.commit()
        cats = Category.query.all()
    
    # Return as list of dicts
    return [{'slug': c.id, 'name': c.data.get('name')} for c in cats]

def save_category(name):
    """Adds or updates a category."""
    slug = slugify(name)
    existing = db.session.get(Category, slug)
    if not existing:
        new_cat = Category(id=slug, data={'name': name})
        db.session.add(new_cat)
        db.session.commit()
    return slug

def delete_category(slug):
    """Deletes a category."""
    cat = db.session.get(Category, slug)
    if cat:
        db.session.delete(cat)
        db.session.commit()
        return True
    return False


# --- Helper Functions (Existing functions are unchanged) ---
def get_app_version():
    """Reads the version from the .version file."""
    try:
        with open('.version', 'r') as f:
            return f.read().strip()
    except FileNotFoundError:
        return 'dev'

@app.after_request
def set_no_cache_headers(response):
    if response.content_type and response.content_type.startswith('text/html'):
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
    return response

@app.context_processor
def inject_version():
    """Injects the app version into all templates."""
    return dict(app_version=get_app_version())

@app.context_processor
def inject_static_version():
    """Injects static_version (mtime of style.css) into all templates for CSS cache-busting."""
    try:
        css_path = os.path.join(app.root_path, 'static', 'css', 'style.css')
        static_version = int(os.path.getmtime(css_path))
    except OSError:
        static_version = 0
    return dict(static_version=static_version)

@app.context_processor
def inject_current_week():
    """Injects current year and week into all templates."""
    now = datetime.now()
    year, week, weekday = now.isocalendar()
    
    week_start_day = get_week_start_day()
    
    if week_start_day == 'saturday' and weekday >= 6: # Saturday (6) or Sunday (7)
        # This day belongs to the *next* planning week
        target_date = now.date() + timedelta(days=2) # Push to next Monday to get correct ISO week
        year, week, _ = target_date.isocalendar()
    
    try:
        all_instances = Instance.query.all()
    except Exception:
        all_instances = []
        
    # Count un-applied completed AI jobs for the navigation badge
    try:
        from sqlalchemy import text
        completed_ai_jobs_count = AIJob.query.filter(text("json_extract(data, '$.status') = 'completed'")).count()
    except Exception:
        completed_ai_jobs_count = 0

    return dict(
        current_year=year, 
        current_week=week,
        all_instances=all_instances,
        completed_ai_jobs_count=completed_ai_jobs_count
    )

def restore_data_from_zip(zip_path_or_file, db_handle):
    """
    Restores the data directory from a given zip file.
    Destructive operation using atomic swap logic where possible.
    """
    basedir = os.path.dirname(os.path.abspath(__file__))
    backup_dir = os.path.join(basedir, 'data_temp_backup')
    extract_dir = tempfile.mkdtemp(prefix='data_new_')

    try:
        with zipfile.ZipFile(zip_path_or_file, 'r') as zip_ref:
            zip_ref.extractall(extract_dir)
    except Exception as e:
        if os.path.exists(extract_dir):
            shutil.rmtree(extract_dir)
        return False, f"Failed to extract new data zip: {e}"

    try:
        if db_handle:
            db_handle.session.remove()
            db_handle.engine.dispose()
        
        if os.path.exists(backup_dir):
            shutil.rmtree(backup_dir)
        os.makedirs(backup_dir)

        # Move contents of DATA_DIR to backup
        current_data_files = os.listdir('data')
        for item in current_data_files:
            shutil.move(os.path.join('data', item), backup_dir)
        
        # Move contents of extract_dir to DATA_DIR (which should be empty now)
        for item in os.listdir(extract_dir):
            shutil.move(os.path.join(extract_dir, item), 'data')

        if os.path.exists(backup_dir):
            shutil.rmtree(backup_dir)
            
        return True, "Data restored successfully! Restart recommended."

    except Exception as e:
        # Restore backup
        try:
            for item in os.listdir('data'):
                item_path = os.path.join('data', item)
                if os.path.isdir(item_path):
                    shutil.rmtree(item_path)
                else:
                    os.remove(item_path)
            
            if os.path.exists(backup_dir):
                for item in os.listdir(backup_dir):
                    shutil.move(os.path.join(backup_dir, item), 'data')
                shutil.rmtree(backup_dir)
        except Exception as restore_e:
             return False, f"CRITICAL: Failed to restore data ({e}) AND failed to restore backup ({restore_e})."
        
        return False, f"Failed to swap data contents: {e}. Original data preserved."
    
    finally:
        if os.path.exists(extract_dir):
            shutil.rmtree(extract_dir)
        if os.path.exists(backup_dir):
            shutil.rmtree(backup_dir)

def _run_pull_task(app_instance, instance_id):
    global pull_status
    with app_instance.app_context():
        tmp_zip_path = None
        try:
            instance = db.session.get(Instance, instance_id)
            if not instance:
                raise Exception("Instance not found")
            
            remote_export_url = f"{instance.url}/export-data"
            
            with pull_lock:
                pull_status = {'status': 'running', 'message': f'Pulling from {instance.name}...'}
            
            # Use a session or direct request, disable SSL verify if needed
            response = requests.get(remote_export_url, timeout=60, verify=False) 
            response.raise_for_status()

            if 'application/zip' not in response.headers.get('Content-Type', ''):
                raise Exception('Remote instance did not return a zip file.')
            
            with pull_lock:
                pull_status = {'status': 'running', 'message': 'Saving temporary file...'}
            
            with tempfile.NamedTemporaryFile(delete=False, suffix='.zip') as tmp_zip:
                tmp_zip.write(response.content)
                tmp_zip_path = tmp_zip.name

            with pull_lock:
                pull_status = {'status': 'running', 'message': 'Restoring data...'}
            
            success, message = restore_data_from_zip(tmp_zip_path, db)

            if success:
                with pull_lock:
                    pull_status = {'status': 'success', 'message': f"{message} Rebooting application..."}
                
                # Give frontend time to see success message
                time.sleep(3)
                
                # Reboot the application
                python = sys.executable
                os.execv(python, [python] + sys.argv)
            else:
                raise Exception(message)

        except requests.exceptions.RequestException as e:
            with pull_lock:
                pull_status = {'status': 'error', 'message': f'Connection failed: {e}'}
        except Exception as e:
            with pull_lock:
                pull_status = {'status': 'error', 'message': f'Error: {e}'}
        finally:
            if tmp_zip_path and os.path.exists(tmp_zip_path):
                os.remove(tmp_zip_path)

def get_week_details(year, week):
    """Calculates details for a given year and week."""
    try:
        # Get the Monday of the given week as an anchor
        anchor_monday = datetime.fromisocalendar(year, week, 1).date()
    except ValueError:
        # Handle invalid week numbers by aborting
        abort(404)
        
    week_start_day = get_week_start_day()

    if week_start_day == 'saturday':
        start_date = anchor_monday - timedelta(days=2) # Week starts on the Saturday before the ISO week's Monday
    else:
        start_date = anchor_monday # Week starts on Monday
        
    end_date = start_date + timedelta(days=6)
    
    # Previous week logic
    prev_week_start = start_date - timedelta(days=7)
    prev_year, prev_week, prev_weekday = prev_week_start.isocalendar()
    if week_start_day == 'saturday' and prev_weekday >= 6:
            target_prev = prev_week_start + timedelta(days=2)
            prev_year, prev_week, _ = target_prev.isocalendar()

    # Next week logic
    next_week_start = start_date + timedelta(days=7)
    next_year, next_week, next_weekday = next_week_start.isocalendar()
    if week_start_day == 'saturday' and next_weekday >= 6:
        target_next = next_week_start + timedelta(days=2)
        next_year, next_week, _ = target_next.isocalendar()

    # Current week check
    now = datetime.now()
    current_year, current_week, weekday = now.isocalendar()
    if week_start_day == 'saturday' and weekday >= 6:
        target_current = now.date() + timedelta(days=2)
        current_year, current_week, _ = target_current.isocalendar()
        
    is_current = (year == current_year and week == current_week)
    
    display_str = f"Week {week} ({start_date.strftime('%b %d')} - {end_date.strftime('%b %d')})"
    if is_current:
        display_str = f"Week {week} (Current)"

    return {
        'year': year,
        'week': week,
        'start_date': start_date,
        'end_date': end_date,
        'prev_week': {'year': prev_year, 'week': prev_week},
        'next_week': {'year': next_year, 'week': next_week},
        'is_current': is_current,
        'display_str': display_str
    }

def slugify(value):
    """
    Normalizes string, converts to lowercase, removes non-alpha characters,
    and converts spaces to hyphens.
    """
    value = unicodedata.normalize('NFKD', value).encode('ascii', 'ignore').decode('ascii')
    value = re.sub(r'[^\w\s-]', '', value).strip().lower()
    value = re.sub(r'[-\s]+', '-', value)
    return value

def render_markdown(text):
    """
    Renders markdown to HTML with specific extensions and lenient list parsing.
    """
    if not text:
        return ""

    # Standard markdown requires a blank line before a list if it follows a paragraph.
    # We pre-process to auto-insert that blank line for a better user experience.
    lines = text.split('\n')
    new_lines = []
    for i, line in enumerate(lines):
        # Check if current line starts a list item (e.g. "- item", "* item", "1. item")
        if re.match(r'^\s*[-*+]\s+', line) or re.match(r'^\s*\d+\.\s+', line):
            if i > 0:
                prev_line = lines[i-1].strip()
                if prev_line: # Not blank
                    # Is the previous line NOT a list item and NOT a header?
                    is_prev_list_item = re.match(r'^\s*[-*+]\s+', lines[i-1]) or re.match(r'^\s*\d+\.\s+', lines[i-1])
                    is_prev_header = re.match(r'^\s*#', lines[i-1])
                    if not (is_prev_list_item or is_prev_header):
                        new_lines.append('')
        new_lines.append(line)

    processed_text = '\n'.join(new_lines)
    return markdown.markdown(processed_text, extensions=['fenced_code', 'tables', 'nl2br'])


def get_recipes_by_category(category):
    """
    Gets all recipes that match a specific category.
    Checks the 'categories' list in metadata or falls back to filename prefix.
    """
    category_lower = category.lower()
    category_spaced_prefix = category_lower + ' -' 
    category_combined_prefix = category_lower.replace(' ', '')
    
    all_recipes_db = Recipe.query.all()
    filtered = []
    for r in all_recipes_db:
        recipe_data = r.data
        # 1. Check explicit categories list
        recipe_cats = [c.lower() for c in recipe_data.get('categories', [])]
        if category_lower in recipe_cats:
            filtered.append(recipe_data)
            continue
            
        # 2. Check legacy 'course' field
        if recipe_data.get('metadata', {}).get('course', '').lower() == category_lower:
            filtered.append(recipe_data)
            continue

        # 3. Fallback to filename prefix for migration compatibility
        filename = r.id.lower()
        if filename.startswith(category_spaced_prefix) or filename.startswith(category_combined_prefix):
            filtered.append(recipe_data)
    
    return filtered


def get_all_recipes():
    """Gets all recipes from the database."""
    return [r.data for r in Recipe.query.all()]

def parse_recipe_file(filename):
    """Parses a single recipe Markdown file with YAML front matter."""
    try:
        filepath = os.path.join(RECIPES_DIR, filename)
        with open(filepath, 'r', encoding='utf-8') as f:
            post = frontmatter.load(f)
            metadata = post.metadata or {}
            
            # Fallback title if not in metadata
            default_title = filename.replace('.md', '').replace('-', ' ').title()
            if ' - ' in default_title:
                default_title = default_title.split(' - ', 1)[1]
            
            title = metadata.get('title', default_title)
            
            # Side Dishes: Linked recipe filenames (list)
            side_dishes = metadata.get('side_dishes', [])
            if not isinstance(side_dishes, list):
                side_dishes = [side_dishes] if side_dishes else []
            # Legacy support for single side_dish
            if 'side_dish' in metadata and metadata['side_dish'] not in side_dishes:
                side_dishes.append(metadata['side_dish'])
            
            # Labels: Ensure it's a list
            labels = metadata.get('labels', [])
            if isinstance(labels, str):
                labels = [l.strip() for l in labels.split(',') if l.strip()]
            
            # --- MODIFIED: Image Parsing & Downloading Logic ---
            updated_content, image_url = download_recipe_images(post.content)
            
            if not image_url:
                image_url = metadata.get('images', {}).get('main')
            # --- END MODIFIED ---
            
            return {'filename': filename, 'title': title, 'image_url': image_url, 'metadata': metadata, 'content_md': updated_content, 'labels': labels, 'side_dishes': side_dishes}
    except Exception as e:
        print(f"Error parsing {filename}: {e}")
        return None

def get_recipe_data(filename):
    """Fetches recipe data from database, with fallback to file parsing."""
    if not filename: return None
    
    recipe_row = db.session.get(Recipe, filename)
    if recipe_row:
        return recipe_row.data
    
    # Fallback to filesystem
    if os.path.exists(os.path.join(RECIPES_DIR, filename)):
        return parse_recipe_file(filename)
    
    return None

def save_plan_to_history(year, week, category):
    """Saves the current plan for a week and category to the history."""
    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")

    if not period_plan_data or 'plans' not in period_plan_data.data:
        return

    current_plan = period_plan_data.data['plans'].get(category)
    if not current_plan:
        return

    # Filter PlanHistory in Python (since category is inside the JSON 'data' field)
    all_history = PlanHistory.query.all()
    category_history = [h for h in all_history if h.data.get('category') == category]
    category_history.sort(key=lambda h: h.data.get('timestamp', 0), reverse=True)

    if category_history and category_history[0].data.get('plan') == current_plan:
        return

    history_entry = PlanHistory(
        data={
            'timestamp': time.time(),
            'start_date': period_plan_data.data.get('start_date'),
            'plan': current_plan,
            'category': category,
            'year': year,
            'week': week
        }
    )
    db.session.add(history_entry)

    # Trim history to the last 10 entries for this category
    if len(category_history) >= 10:
        # Sort ascending to find oldest
        category_history.sort(key=lambda h: h.data.get('timestamp', 0))
        to_delete = category_history[:(len(category_history) - 9)]
        for entry in to_delete:
            db.session.delete(entry)
    
    db.session.commit()

def record_recipe_planned(filename, target_date):
    """Record that a recipe was planned (or cooked) on target_date.

    Stores the LATEST date per recipe in RecipeCookLog. Never raises —
    a failure here must not break the surrounding request.
    """
    try:
        if not filename or filename == 'none' or str(filename).startswith('leftover-'):
            return
        date_str = target_date.strftime('%Y-%m-%d')
        row = db.session.get(RecipeCookLog, filename)
        if row is None:
            db.session.add(RecipeCookLog(id=filename, data={
                'last_planned': date_str,
                'last_planned_at': datetime.now().isoformat()
            }))
        elif row.data.get('last_planned', '') < date_str:
            row.data['last_planned'] = date_str
            row.data['last_planned_at'] = datetime.now().isoformat()
            flag_modified(row, 'data')
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        print(f"Error recording planned date for {filename}: {e}")

def backfill_recipe_cook_log():
    """One-time backfill: if RecipeCookLog is empty, derive last-planned dates
    from all existing meal plans so the feature has data immediately."""
    if RecipeCookLog.query.first() is not None:
        return
    for plan in MealPlan.query.all():
        for category, days in (plan.data.get('plans') or {}).items():
            for day in days:
                recipe = day.get('recipe') or {}
                fn = recipe.get('filename')
                full_date = day.get('full_date') or plan.data.get('start_date')
                if fn and fn != 'none' and not fn.startswith('leftover-') and full_date:
                    try:
                        record_recipe_planned(fn, datetime.strptime(full_date, '%Y-%m-%d').date())
                    except Exception:
                        pass


# --- Helper: Get Mutable Reference for Swapping ---
def resolve_plan_reference(target_date, category, preferred_id=None):
    """
    Core logic to find a meal plan reference for a physical date.
    Returns: (plan_row, day_list, index_in_list) or (None, None, None)
    """
    target_year = target_date.year
    target_week = target_date.isocalendar()[1]
    
    # IDs to check (preferred_id first, then others)
    potential_ids = []
    if preferred_id:
        potential_ids.append(preferred_id)
        # Also add version without leading zero if preferred_id has one, or vice-versa
        alt_id = preferred_id.replace('-0', '-') if '-0' in preferred_id else None
        if not alt_id and '-' in preferred_id:
            y, w = preferred_id.split('-')
            if len(w) == 1:
                alt_id = f"{y}-{w.zfill(2)}"
        
        if alt_id and alt_id not in potential_ids:
            potential_ids.append(alt_id)

    potential_ids.extend([
        f"{target_year}-{target_week}",
        f"{target_year}-{target_week:02}", # Try leading zero version
        f"{target_year}-{target_week-1 if target_week > 1 else 52}",
        f"{target_year}-{target_week-1 if target_week > 1 else 52:02}",
        f"{target_year}-{target_week+1 if target_week < 52 else 1}",
        f"{target_year}-{target_week+1 if target_week < 52 else 1:02}",
    ])
    
    # Deduplicate while preserving order
    seen = set()
    potential_ids = [x for x in potential_ids if not (x in seen or seen.add(x))]
    
    candidates = MealPlan.query.filter(MealPlan.id.in_(potential_ids)).all()
    # Sort candidates according to potential_ids priority
    id_map = {id_val: i for i, id_val in enumerate(potential_ids)}
    candidates.sort(key=lambda x: id_map.get(x.id, 999))
    
    for plan in candidates:
        try:
            plan_start = datetime.strptime(plan.data['start_date'], '%Y-%m-%d').date()
            plan_end = plan_start + timedelta(days=6)
            
            if plan_start <= target_date <= plan_end:
                delta = (target_date - plan_start).days
                if plan.data.get('plans') and category in plan.data['plans']:
                    if 0 <= delta < len(plan.data['plans'][category]):
                        return plan, plan.data['plans'][category], delta
        except Exception:
            continue
    return None, None, None

def get_mutable_plan_reference(target_date, category, preferred_id=None):
    """
    Finds the specific database record and list index for a given date.
    Returns: (meal_plan_row, day_list, index_in_list)
    """
    return resolve_plan_reference(target_date, category, preferred_id)

def find_meal_for_date(target_date, category, preferred_id=None):
    """
    Returns the specific meal object for a physical date.
    """
    plan, day_list, idx = resolve_plan_reference(target_date, category, preferred_id)
    if plan and day_list:
        return day_list[idx]
    return None



# --- Helper: Check Locks & Notify ---
def check_and_notify_if_all_locked(year, week, category):
    """
    Checks if all recipes in the plan for the given week/category are locked.
    If so, triggers the weekly plan email notification.
    """
    print(f"[DEBUG] check_and_notify_if_all_locked called for {year}-{week}-{category}")
    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")
    if not period_plan_data:
        print(f"[DEBUG] No period_plan_data found for {year}-{week}")
        return
        
    if category not in period_plan_data.data.get('plans', {}):
        print(f"[DEBUG] Category {category} not in period_plan_data.data['plans']")
        return

    plan_data = period_plan_data.data['plans'][category]
    
    # Filter for days that have a real recipe assigned
    days_with_recipes = [
        d for d in plan_data 
        if d.get('recipe') and d['recipe'].get('filename') != 'none'
    ]
    
    print(f"[DEBUG] Found {len(days_with_recipes)} days with recipes")

    # If no recipes are assigned at all, we probably shouldn't send the "locked" email yet.
    if not days_with_recipes:
        return

    # Check if ALL of these days are locked
    all_locked = all(d.get('locked', False) for d in days_with_recipes)
    print(f"[DEBUG] all_locked: {all_locked}")

    if all_locked:
        enabled_emails = get_enabled_emails()
        print(f"[DEBUG] enabled_emails: {enabled_emails}")
        if enabled_emails:
            # Capture base_url from request
            try:
                base_url = request.url_root
                print(f"[DEBUG] base_url from request: {base_url}")
            except RuntimeError:
                base_url = None
                print(f"[DEBUG] base_url from request failed (RuntimeError)")

            # Use threading to avoid blocking the request
            print(f"[DEBUG] Starting email thread for weekly plan...")
            threading.Thread(
                target=email_utils.send_weekly_plan_email, 
                args=(year, week, category, plan_data, enabled_emails, False, base_url)
            ).start()
        else:
            print("[DEBUG] No enabled emails found.")

# --- URL Helpers ---

def get_recipe_full_url(filename):
    if not filename or filename == 'none' or 'leftover-' in filename: return None
    return url_for('recipe_detail', filename=filename, _external=True)

def get_plan_full_url(year, week, category):
    return url_for('display_plan', year=year, week=week, category=category, _external=True)

def get_category_full_url(category_name):
    return url_for('browse', filter=category_name, _external=True)

def get_asset_full_url(path):
    if not path: return None
    if path.startswith('http'): return path
    if path.startswith('/assets/'):
        return url_for('serve_asset', filename=path[8:], _external=True)
    if path.startswith('assets/'):
        return url_for('serve_asset', filename=path[7:], _external=True)
    return path


# --- Routes ---


@app.route('/')
def index():
    return redirect(url_for('dashboard'))

@app.route('/dashboard')
def dashboard():
    all_recipes = get_all_recipes()
    total_recipes = len(all_recipes)
    
    # Calculate counts per category
    categories_with_counts = []
    for category in get_category_list():
        count = len(get_recipes_by_category(category))
        categories_with_counts.append({
            'name': category,
            'count': count
        })
    
    # Fridge/Freezer stats
    fridge_count = 0
    eat_soon_count = 0
    try:
        all_leftovers = Leftover.query.all()
        fridge_items = [l for l in all_leftovers if not l.data.get('is_consumed') and not l.data.get('is_frozen')]
        fridge_count = len(fridge_items)
        
        # Calculate 'Eat Soon' count
        now_date = datetime.now().date()
        for item in fridge_items:
            try:
                cooked_date = datetime.strptime(item.data['date_cooked'], '%Y-%m-%d').date()
                days_old = (now_date - cooked_date).days
                shelf_life = item.data.get('shelf_life', 7)
                if days_old > (shelf_life - 3) and days_old <= shelf_life:
                    eat_soon_count += 1
            except Exception:
                continue
    except Exception as e:
        print(f"Error fetching leftovers for dashboard: {e}")

    # Snacks
    try:
        all_snacks = Snack.query.all()
        snack_items = [s for s in all_snacks if not s.data.get('is_consumed')]
        snack_count = len(snack_items)
        
        # Calculate how long each snack has been open
        for s in snack_items:
            date_added_str = s.data.get('date_added')
            if date_added_str:
                date_added = datetime.strptime(date_added_str, '%Y-%m-%d').date()
                s.days_open = (datetime.now().date() - date_added).days
            else:
                s.days_open = 0
    except Exception as e:
        print(f"Error fetching snacks for dashboard: {e}")
        snack_items = []
        snack_count = 0

    return render_template('dashboard.html', 
                       total_recipes=total_recipes, 
                       category_counts=categories_with_counts,
                       fridge_count=fridge_count,
                       snack_count=snack_count,
                       snack_items=snack_items,
                       eat_soon_count=eat_soon_count,
                       now=datetime.now())

@app.route('/browse')
def browse():
    all_recipes = get_all_recipes()
    filter_category = find_category(request.args.get('filter'))
    sort = request.args.get('sort')
    if sort not in ('last_made_asc', 'last_made_desc'):
        sort = None

    # Calculate counts per category
    categories_with_counts = []
    for category_name in get_category_list():
        count = len(get_recipes_by_category(category_name))
        categories_with_counts.append((category_name, count))

    if filter_category:
        recipes_to_display = get_recipes_by_category(filter_category)
    else:
        recipes_to_display = all_recipes

    for r in recipes_to_display:
        r['card_image_url'] = card_image_url(r.get('image_url'))

    planned_map = {}
    for row in RecipeCookLog.query.all():
        d = (row.data or {}).get('last_planned')
        if not d:
            continue
        try:
            planned = datetime.strptime(d, '%Y-%m-%d').date()
        except Exception:
            continue
        planned_map[row.id] = {
            'date_str': d,
            'display_date': datetime.strptime(d, '%Y-%m-%d').strftime('%b %-d'),
            'days_since': (datetime.now().date() - planned).days,
        }

    if sort:
        # date_str is 'YYYY-MM-DD' so string comparison == chronological.
        # No record = never made/planned: sentinel sorts it FIRST for asc
        # (top — "haven't made in some time"), LAST for desc (bottom).
        sentinel = '0001-01-01'
        recipes_to_display.sort(
            key=lambda r: planned_map.get(r.get('filename'), {}).get('date_str', sentinel),
            reverse=(sort == 'last_made_desc'),
        )

    return render_template('browse.html',
                           recipes=recipes_to_display,
                           all_categories=categories_with_counts,
                           total_recipes=len(all_recipes),
                           active_filter=filter_category,
                           all_labels=get_all_labels(),
                           planned_map=planned_map,
                           active_sort=sort)

@app.route('/api/recipes')
def api_get_recipes():
    """Returns a list of all recipes for the 'Add Leftover' searchable dropdown."""
    all_recipes = get_all_recipes()
    all_recipes.sort(key=lambda r: r['title'].lower() if r.get('title') else '')
    return jsonify([{
        'title': r['title'],
        'filename': r['filename'],
        'full_url': get_recipe_full_url(r['filename'])
    } for r in all_recipes if r])

@app.route('/api/search-recipes')
def api_search_recipes():
    """Search recipes by title and return suggestions with images."""
    query = request.args.get('q', '').lower()
    if not query:
        return jsonify([])
    
    all_recipes = get_all_recipes()
    results = []
    for r in all_recipes:
        if query in r['title'].lower():
            # Safer category access to avoid IndexError if categories is []
            cats = r.get('categories')
            if not cats:
                cats = [r.get('metadata', {}).get('course', 'Uncategorized')]

            results.append({
                'title': r['title'],
                'filename': r['filename'],
                'image_url': get_asset_full_url(r.get('image_url')) or None,
                'category': cats[0] if cats else 'Uncategorized',
                'full_url': get_recipe_full_url(r['filename'])
            })
    
    # Sort by relevance: title starts with query first, then contains query
    results.sort(key=lambda x: (not x['title'].lower().startswith(query), x['title'].lower()))
    
    return jsonify(results[:8]) # Return top 8 results

@app.route('/api/labels', methods=['GET', 'POST'])
def api_labels():
    if request.method == 'GET':
        return jsonify(get_all_labels())
    
    data = request.get_json()
    new_label = data.get('label')
    if not new_label:
        return jsonify({'status': 'error', 'message': 'Label name required'}), 400
    
    current_labels = get_all_labels()
    if new_label not in current_labels:
        current_labels.append(new_label)
        save_labels(current_labels)
    
    return jsonify({'status': 'success', 'labels': get_all_labels()})

@app.route('/api/central-labels/<string:label>', methods=['DELETE'])
def api_delete_central_label(label):
    current_labels = get_all_labels()
    if label in current_labels:
        current_labels.remove(label)
        save_labels(current_labels)
        return jsonify({'status': 'success', 'labels': get_all_labels()})
    return jsonify({'status': 'error', 'message': 'Label not found'}), 404

@app.route('/api/recipe/<path:filename>/labels', methods=['POST'])
def api_recipe_labels(filename):
    recipe_row = db.session.get(Recipe, filename)
    if not recipe_row:
        return jsonify({'status': 'error', 'message': 'Recipe not found'}), 404
    
    data = request.get_json()
    new_labels = data.get('labels') # Expecting full list of labels
    
    if new_labels is None:
        return jsonify({'status': 'error', 'message': 'Labels list required'}), 400

    # Ensure all new labels are in the central list
    central_labels = get_all_labels()
    updated_central = False
    for l in new_labels:
        if l not in central_labels:
            central_labels.append(l)
            updated_central = True
    if updated_central:
        save_labels(central_labels)

    # Update recipe in database
    recipe_row.data['labels'] = new_labels
    recipe_row.data['metadata']['labels'] = new_labels
    flag_modified(recipe_row, "data")
    db.session.commit()

    return jsonify({'status': 'success', 'labels': new_labels})


@app.route('/api/side-dishes', methods=['GET'])
def api_side_dishes():
    """Returns all recipes."""
    all_recipes = get_all_recipes()
    # Sort by title
    all_recipes.sort(key=lambda x: x['title'].lower() if x and 'title' in x else '')
    return jsonify([{
        'title': r['title'],
        'filename': r['filename'],
        'full_url': get_recipe_full_url(r['filename'])
    } for r in all_recipes if r])

@app.route('/api/recipe/<path:filename>/side-dishes', methods=['POST'])
def api_recipe_side_dishes(filename):
    recipe_row = db.session.get(Recipe, filename)
    if not recipe_row:
        return jsonify({'status': 'error', 'message': 'Recipe not found'}), 404
    
    data = request.get_json()
    side_dishes = data.get('side_dishes', []) # List of filenames

    # Update recipe in database
    recipe_row.data['side_dishes'] = side_dishes
    recipe_row.data['metadata']['side_dishes'] = side_dishes
    if 'side_dish' in recipe_row.data['metadata']: 
        del recipe_row.data['metadata']['side_dish'] # Clean up legacy
    
    flag_modified(recipe_row, "data")
    db.session.commit()

    return jsonify({'status': 'success', 'side_dishes': side_dishes})


@app.route('/create-recipe', methods=['GET', 'POST'])
def create_recipe():
    if request.method == 'POST':
        recipe_name = request.form.get('recipe_name')
        categories = request.form.getlist('categories')
        recipe_difficulty = request.form.get('recipe_difficulty', 'Medium')
        recipe_body = request.form.get('recipe_body', '')

        if not recipe_name or not categories:
            flash("Recipe Name and at least one Category are required.", "error")
            return render_template('recipe_form.html', form_data=request.form, recipe=None, all_categories=get_all_categories())

        # Primary category (first selected)
        recipe_course = categories[0]

        post = frontmatter.loads(recipe_body)
        post['difficulty'] = recipe_difficulty
        post['course'] = recipe_course
        post['title'] = recipe_name
        
        filename = f"{recipe_course.title()} - {recipe_name}.md"

        existing = db.session.get(Recipe, filename)
        if existing:
            flash(f"A recipe with this name and course already exists ('{filename}').", "error")
            return render_template('recipe_form.html', form_data=request.form, recipe=None, all_categories=get_category_list())

        # --- MODIFIED: Image Downloading & Content Update ---
        updated_content, first_local_url = download_recipe_images(post.content)
        image_url = first_local_url or post.metadata.get('images', {}).get('main')
        md_content = frontmatter.dumps(frontmatter.Post(updated_content, **post.metadata))

        # Basic recipe data for storage
        recipe_data = {
            'filename': filename,
            'title': recipe_name,
            'image_url': image_url, 
            'metadata': post.metadata,
            'content_md': updated_content,
            'labels': post.metadata.get('labels', []),
            'side_dishes': post.metadata.get('side_dishes', []),
            'categories': categories # New field
        }
        
        # Handle tags/labels consistency
        if isinstance(recipe_data['labels'], str):
            recipe_data['labels'] = [l.strip() for l in recipe_data['labels'].split(',') if l.strip()]

        new_recipe = Recipe(id=filename, data=recipe_data)
        db.session.add(new_recipe)
        db.session.commit()
        
        # Trigger notification in background
        enabled_emails = get_enabled_emails()
        if enabled_emails:
            base_url = request.url_root
            threading.Thread(
                target=email_utils.send_recipe_notification, 
                args=(recipe_data, "added", enabled_emails, base_url)
            ).start()

        # Sync to disk
        try:
            new_path = os.path.join(RECIPES_DIR, filename)
            with open(new_path, 'w', encoding='utf-8') as f:
                f.write(md_content)
        except Exception as e:
            print(f"Warning: Could not save new recipe to disk {filename}: {e}")

        flash(f"Successfully added recipe '{recipe_name}' to database!", "success")
        return redirect(url_for('recipe_detail', filename=filename))

    preset_category = request.args.get('preset', '')
    return render_template('recipe_form.html', form_data={}, recipe=None, all_categories=get_all_categories(), preset_category=preset_category)

@app.route('/api/notifications/recipients', methods=['GET', 'POST'])
def api_notification_recipients():
    if request.method == 'GET':
        return jsonify(get_notification_recipients())
    
    data = request.get_json()
    emails = data.get('emails')
    if emails is None:
        return jsonify({'status': 'error', 'message': 'Emails list required'}), 400
    
    save_notification_recipients(emails)
    return jsonify({'status': 'success'})

@app.route('/publish-plan/<int:year>/<int:week>/<string:category>', methods=['POST'])
def publish_plan(year, week, category):
    category = find_category(category)
    if not category:
        abort(404)

    # Resolve plan
    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")
    if not period_plan_data or category not in period_plan_data.data.get('plans', {}):
        flash("No plan found to publish.", "error")
        return redirect(url_for('display_plan', year=year, week=week, category=category))

    plan_data = period_plan_data.data['plans'][category]
    enabled_emails = get_enabled_emails()

    if not enabled_emails:
        flash("No enabled notification recipients found. Add them in Settings.", "warning")
        return redirect(url_for('display_plan', year=year, week=week, category=category))

    enabled_emails = get_enabled_emails()
    base_url = request.url_root
    success, message = email_utils.send_weekly_plan_email(year, week, category, plan_data, enabled_emails, is_publish=True, base_url=base_url)
    
    if success:
        save_plan_to_history(year, week, category)
        flash("Weekly plan published and emailed successfully!", "success")
    else:
        flash(f"Failed to send emails: {message}", "error")

    return redirect(url_for('display_plan', year=year, week=week, category=category))

@app.route('/edit-recipe/<path:filename>', methods=['GET', 'POST'])
def edit_recipe(filename):
    recipe_row = db.session.get(Recipe, filename)
    if not recipe_row:
        abort(404)

    if request.method == 'POST':
        original_filename = request.form.get('original_filename')
        recipe_name = request.form.get('recipe_name')
        categories = request.form.getlist('categories')
        recipe_difficulty = request.form.get('recipe_difficulty')
        recipe_body_from_form = request.form.get('recipe_body', '')

        if not recipe_name or not categories:
            flash("Recipe Name and at least one Category are required.", "error")
            form_data = {'recipe_name': recipe_name, 'categories': categories, 'recipe_body': recipe_body_from_form}
            return render_template('recipe_form.html', form_data=form_data, recipe=recipe_row.data, all_categories=get_all_categories())
        
        # Primary category
        recipe_course = categories[0]
        
        try:
            post = frontmatter.loads(recipe_body_from_form)
            if recipe_difficulty:
                post['difficulty'] = recipe_difficulty
            post['course'] = recipe_course
            post['title'] = recipe_name
        except Exception:
            post = None

        # --- MODIFIED: Image Downloading & Content Update (always runs) ---
        raw_content = post.content if post is not None else recipe_body_from_form
        updated_content, first_local_url = download_recipe_images(raw_content)
        metadata = post.metadata if post is not None else {}
        image_url = first_local_url or metadata.get('images', {}).get('main') or recipe_row.data.get('image_url')
        # Build the disk body from the LOCALIZED content so on-disk files never
        # carry external image URLs.
        if post is not None:
            final_content = frontmatter.dumps(frontmatter.Post(updated_content, **metadata))
        else:
            final_content = updated_content

        # Handle title replacement in content if needed
        # (Keeping existing logic for consistency with markdown structure)
        old_title = ''
        old_course_title_case = ''
        if ' - ' in original_filename:
            filename_no_ext = original_filename.replace('.md', '')
            parts = filename_no_ext.split(' - ', 1)
            if len(parts) == 2:
                old_course_title_case = parts[0]
                old_title = parts[1]
        
        if old_title and old_course_title_case:
            old_header_pattern = re.compile(
                r"^\s*#\s*" + re.escape(old_course_title_case) + r"\s*-\s*" + re.escape(old_title) + r"\s*$",
                re.IGNORECASE | re.MULTILINE
            )
            new_header = f"# {recipe_course.title()} - {recipe_name}"
            
            if old_header_pattern.search(final_content):
                final_content = old_header_pattern.sub(new_header, final_content, 1)
            else:
                old_title_pattern = re.compile(
                    r"^\s*#\s*" + re.escape(old_title) + r"\s*$",
                    re.IGNORECASE | re.MULTILINE
                )
                if old_title_pattern.search(final_content):
                        final_content = old_title_pattern.sub(new_header, final_content, 1)

        new_filename = f"{recipe_course.title()} - {recipe_name}.md"

        # Update recipe data
        updated_data = {
            'filename': new_filename,
            'title': recipe_name,
            'image_url': image_url,
            'metadata': metadata,
            'content_md': updated_content,
            'labels': metadata.get('labels', []),
            'side_dishes': metadata.get('side_dishes', []),
            'categories': categories # New field
        }

        if new_filename != original_filename:
            # Delete old from DB and Disk
            db.session.delete(recipe_row)
            old_path = os.path.join(RECIPES_DIR, original_filename)
            if os.path.exists(old_path):
                try:
                    os.remove(old_path)
                except Exception as e:
                    print(f"Warning: Could not delete old file {old_path}: {e}")
            
            new_recipe = Recipe(id=new_filename, data=updated_data)
            db.session.add(new_recipe)
        else:
            recipe_row.data = updated_data
            flag_modified(recipe_row, "data")
        
        db.session.commit()
        
        # Trigger notification in background
        enabled_emails = get_enabled_emails()
        if enabled_emails:
            base_url = request.url_root
            threading.Thread(
                target=email_utils.send_recipe_notification, 
                args=(updated_data, "updated", enabled_emails, base_url)
            ).start()
        
        # Always sync to disk
        try:
            new_path = os.path.join(RECIPES_DIR, new_filename)
            with open(new_path, 'w', encoding='utf-8') as f:
                f.write(final_content)
        except Exception as e:
            print(f"Warning: Could not save recipe to disk {new_filename}: {e}")

        flash(f"Successfully updated '{recipe_name}'!", "success")
        return redirect(url_for('browse'))

    # GET request
    recipe_data = recipe_row.data
    # Reconstruct raw body for the editor
    post = frontmatter.Post(recipe_data['content_md'], **recipe_data['metadata'])
    raw_body_content = frontmatter.dumps(post)
    
    recipe_for_template = {
        'filename': recipe_data['filename'],
        'title': recipe_data['title'],
        'course': recipe_data['metadata'].get('course', ''),
        'categories': recipe_data.get('categories', []),
        'difficulty': recipe_data['metadata'].get('difficulty', ''),
        'body': raw_body_content
    }
    return render_template('recipe_form.html', recipe=recipe_for_template, form_data={}, all_categories=get_all_categories(), preset_category='')

@app.route('/api/bulk-assign-labels', methods=['POST'])
def bulk_assign_labels():
    data = request.get_json()
    if not data:
        return jsonify({'success': False, 'message': 'No data provided'}), 400
    
    filenames = data.get('filenames', [])
    labels_to_change = data.get('labels', [])
    action = data.get('action', 'add') # 'add' or 'remove'
    
    if not filenames or not labels_to_change:
        return jsonify({'success': False, 'message': 'Filenames and labels are required'}), 400

    updated_count = 0
    errors = []

    for filename in filenames:
        recipe_row = db.session.get(Recipe, filename)
        if not recipe_row:
            errors.append(f"Recipe not found: {filename}")
            continue

        try:
            # Load current data
            recipe_data = recipe_row.data
            current_labels = recipe_data.get('labels', [])
            
            modified = False
            if action == 'add':
                # Add new labels if not already present
                for label in labels_to_change:
                    if label not in current_labels:
                        current_labels.append(label)
                        modified = True
            elif action == 'remove':
                # Remove labels if present
                for label in labels_to_change:
                    if label in current_labels:
                        current_labels.remove(label)
                        modified = True
            
            if modified:
                # Update DB
                recipe_data['labels'] = current_labels
                # Also update metadata for frontmatter consistency
                if 'metadata' not in recipe_data:
                    recipe_data['metadata'] = {}
                recipe_data['metadata']['labels'] = current_labels
                
                recipe_row.data = recipe_data
                flag_modified(recipe_row, "data")
                
                # Update File on Disk
                file_path = os.path.join(RECIPES_DIR, filename)
                if os.path.exists(file_path):
                    with open(file_path, 'r', encoding='utf-8') as f:
                        post = frontmatter.load(f)
                    
                    post.metadata['labels'] = current_labels
                    
                    with open(file_path, 'w', encoding='utf-8') as f:
                        f.write(frontmatter.dumps(post))
                
                updated_count += 1
        except Exception as e:
            errors.append(f"Error updating {filename}: {str(e)}")
            continue

    if updated_count > 0:
        db.session.commit()
    
    return jsonify({
        'success': True, 
        'updated_count': updated_count, 
        'errors': errors
    })

@app.route('/delete-recipe/<path:filename>', methods=['POST'])
def delete_recipe(filename):
    recipe_row = db.session.get(Recipe, filename)
    if not recipe_row:
        flash(f"Recipe '{filename}' not found.", "error")
        return redirect(url_for('browse'))

    try:
        # Delete associated image if it exists
        image_url = recipe_row.data.get('image_url')
        if image_url:
            img_filename = image_url.split('/')[-1]
            local_image_path = os.path.join(ASSETS_DIR, img_filename)
            if os.path.exists(local_image_path):
                os.remove(local_image_path)
            stem, _ = os.path.splitext(os.path.basename(local_image_path))
            thumb_path = os.path.join(ASSETS_DIR, f"{stem}_thumb.jpg")
            if os.path.exists(thumb_path):
                os.remove(thumb_path)
    except Exception as e:
        print(f"Warning: Could not delete asset for {filename}. Reason: {e}")

    # Delete markdown file
    try:
        md_path = os.path.join(RECIPES_DIR, filename)
        if os.path.exists(md_path):
            os.remove(md_path)
    except Exception as e:
        print(f"Warning: Could not delete recipe file {filename}: {e}")

    db.session.delete(recipe_row)
    db.session.commit()

    flash(f"Successfully deleted recipe '{filename}'!", "success")
    return redirect(url_for('browse'))


# --- NEW ROUTE: Toggle Leftover Status ---
@app.route('/toggle-leftover/<int:year>/<int:week>/<string:category>/<int:day_index>', methods=['POST'])
def toggle_leftover(year, week, category, day_index):
    category = find_category(category)
    if not category or not (0 <= day_index < 7):
        return jsonify({'status': 'error', 'message': 'Invalid request'}), 400

    # Calculate actual physical date based on visual context
    try:
        week_details = get_week_details(year, week)
        target_date = week_details['start_date'] + timedelta(days=day_index)
    except Exception as e:
        return jsonify({'status': 'error', 'message': f'Date calculation failed: {e}'}), 500

    # Use resolve_plan_reference to find the correct record (prioritize currently viewed ID)
    period_plan_data, day_list, idx = resolve_plan_reference(target_date, category, preferred_id=f"{year}-{week}")
    
    if not period_plan_data or not day_list:
        return jsonify({'status': 'error', 'message': 'Plan not found for this date'}), 404

    day_plan = day_list[idx]
    
    # Check if a valid recipe exists to make leftovers from
    if not day_plan.get('recipe') or day_plan['recipe'].get('filename') == 'none' or 'leftover-' in day_plan['recipe'].get('filename', ''):
        return jsonify({'status': 'error', 'message': 'Cannot mark an empty or already assigned leftover meal as a new leftover.'}), 400

    currently_has = day_plan.get('has_leftover', False)
    day_plan['has_leftover'] = not currently_has
    
    recipe_name = day_plan['recipe']['title']
    date_str = day_plan['full_date']

    if day_plan['has_leftover']:
        # Add to the global Leftover table
        new_leftover = Leftover(
            data={
                'recipe_name': recipe_name, 
                'date_cooked': date_str,
                'original_filename': day_plan['recipe'].get('filename'),
                'is_consumed': False,
                'shelf_life': 7,
                'is_frozen': False,
                'quantity': 1
            }
        )
        db.session.add(new_leftover)
        
        # Trigger email notification
        enabled_emails = get_enabled_emails()
        if enabled_emails:
            try:
                base_url = request.url_root
            except RuntimeError:
                base_url = None
            
            threading.Thread(
                target=email_utils.send_leftover_notification,
                args=(new_leftover.data, "created", enabled_emails, base_url)
            ).start()
    else:
        # Remove from global Leftover table if unchecked
        # Filtering in Python due to JSON field
        all_leftovers = Leftover.query.all()
        to_delete = [l for l in all_leftovers if l.data.get('recipe_name') == recipe_name and l.data.get('date_cooked') == date_str]
        for l in to_delete:
            db.session.delete(l)

    flag_modified(period_plan_data, "data")
    db.session.commit()
    return jsonify({'status': 'success', 'has_leftover': day_plan['has_leftover']})

# --- NEW ROUTE: API to get all available recipes for selection ---
@app.route('/api/all-recipes-for-leftovers', methods=['GET'])
def get_all_recipes_for_leftovers():
    all_recipes = get_all_recipes()
    return jsonify([
        {
            'filename': r['filename'],
            'title': r['title'],
            'image_url': get_asset_full_url(r.get('image_url')),
            'full_url': get_recipe_full_url(r['filename'])
        }
        for r in all_recipes if r['filename'] != 'none'
    ])

# --- NEW ROUTE: API to get available non-consumed leftovers (legacy) ---
@app.route('/api/leftovers', methods=['GET'])
def get_available_leftovers_api():
    # Only return items younger than 8 days and not already consumed
    limit_date = datetime.now().date() - timedelta(days=8)
    limit_date_str = limit_date.strftime('%Y-%m-%d')
    
    all_leftovers = Leftover.query.all()
    filtered = [l for l in all_leftovers if not l.data.get('is_consumed') and l.data.get('date_cooked', '') > limit_date_str]
    filtered.sort(key=lambda l: l.data.get('date_cooked', ''))
    
    now = datetime.now().date()
    
    available_leftovers = []
    for item in filtered:
        cooked_date = datetime.strptime(item.data['date_cooked'], '%Y-%m-%d').date()
        days_old = (now - cooked_date).days
        
        status = "Fresh"
        if days_old > 4: status = "Eat Soon"

        available_leftovers.append({
            'id': item.id,
            'name': item.data['recipe_name'],
            'age': days_old,
            'status': status,
            'date': item.data['date_cooked'],
            'filename': item.data.get('original_filename'),
            'recipe_full_url': get_recipe_full_url(item.data.get('original_filename'))
        })
            
    return jsonify(available_leftovers)


# --- UPDATED ROUTE: Assign Leftover to a Day (Handles new OR existing) ---
@app.route('/assign-leftover/<int:year>/<int:week>/<string:category>/<int:day_index>', methods=['POST'])
def assign_leftover(year, week, category, day_index):
    category = find_category(category)
    if not category or not (0 <= day_index < 7):
        return jsonify({'status': 'error', 'message': 'Invalid request'}), 400

    data = request.get_json()
    recipe_filename = data.get('recipe_filename')
    date_cooked_str = data.get('date_cooked') # YYYY-MM-DD
    
    if not recipe_filename or not date_cooked_str:
         return jsonify({'status': 'error', 'message': 'Missing recipe or cook date.'}), 400

    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")
    
    if not period_plan_data or category not in period_plan_data.data.get('plans', {}):
        return jsonify({'status': 'error', 'message': 'Plan not found'}), 404
        
    day_plan = period_plan_data.data['plans'][category][day_index]
    
    # 1. Create a NEW Leftover entry based on selection/date
    
    # Get recipe title from filename (or assume title is filename if not found)
    recipe_data = get_recipe_data(recipe_filename)
    recipe_title = recipe_data['title'] if recipe_data else recipe_filename.replace('.md', '').title()
    recipe_image = recipe_data.get('image_url') if recipe_data else None
    
    # Create the new Leftover entry
    new_leftover = Leftover(
        data={
            'recipe_name': recipe_title,
            'date_cooked': date_cooked_str,
            'original_filename': recipe_filename,
            'is_consumed': True, # Mark as consumed immediately since it's scheduled
            'shelf_life': 7,
            'is_frozen': False,
            'quantity': 1
        }
    )
    db.session.add(new_leftover)
    db.session.flush() # Get the new ID

    # 2. Update the plan day entry to reflect the leftover meal
    day_plan['recipe'] = {
        'filename': f'leftover-{new_leftover.id}', # Special marker filename
        'title': f'{recipe_title} (Leftover)',
        'image_url': recipe_image, 
        'leftover_id': new_leftover.id
    }
    
    # 3. Mark the selected day as locked and ensure no leftover flag is set
    day_plan['locked'] = True
    day_plan['has_leftover'] = False 

    flag_modified(period_plan_data, "data")
    db.session.commit()
    
    target_date = get_week_details(year, week)['start_date'] + timedelta(days=day_index)
    record_recipe_planned(recipe_filename, target_date)
    
    # Check if this action completed the week's locks
    check_and_notify_if_all_locked(year, week, category)
    
    # Redirect back to the plan page
    return redirect(url_for('display_plan', year=year, week=week, category=category))



@app.route('/api/upload-proxy', methods=['POST'])
def upload_proxy():
    if 'file' not in request.files:
        return jsonify({'error': 'No file part'}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'No selected file'}), 400

    try:
        base = secure_filename(file.filename) or 'image.png'
        ext = base.rsplit('.', 1)[-1].lower() if '.' in base else ''
        if ext not in ('png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp'):
            ext = 'png'
        filename = f"{uuid.uuid4()}_image.{ext}"
        file.save(os.path.join(ASSETS_DIR, filename))
        return jsonify({'url': f"![{base}](/assets/{filename})", 'filename': filename})
    except Exception as e:
        print(f"Upload Proxy Exception: {str(e)}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/history/<history_type>', methods=['GET'])
def get_history(history_type):
    if history_type not in ['recent_recipes', 'search_history']:
        return jsonify({'error': 'Invalid history type'}), 400
    
    setting = db.session.get(Setting, f'user_{history_type}')
    return jsonify(setting.data if setting else [])

@app.route('/api/history/<history_type>', methods=['POST'])
def save_history(history_type):
    if history_type not in ['recent_recipes', 'search_history']:
        return jsonify({'error': 'Invalid history type'}), 400
    
    data = request.json
    if not isinstance(data, list):
        return jsonify({'error': 'Data must be a list'}), 400
    
    setting = db.session.get(Setting, f'user_{history_type}')
    if not setting:
        setting = Setting(id=f'user_{history_type}', data=data)
        db.session.add(setting)
    else:
        setting.data = data
    
    db.session.commit()
    return jsonify({'status': 'success'})


@app.route('/export-recipes')
def export_recipes():
    """Exports all recipes from the database as a zip of Markdown files and bundled local assets."""
    all_recipes = Recipe.query.all()
    
    referenced_assets = set()
    db_changed = False
    
    memory_file = BytesIO()
    with zipfile.ZipFile(memory_file, 'w', zipfile.ZIP_DEFLATED) as zf:
        for r in all_recipes:
            recipe_data = dict(r.data or {})
            orig_content = recipe_data.get('content_md', '')
            orig_image_url = recipe_data.get('image_url')
            
            # Run download_recipe_images best-effort
            updated_content, first_local = download_recipe_images(orig_content)
            new_image_url = first_local or orig_image_url
            if isinstance(new_image_url, str) and new_image_url.startswith(('http://', 'https://')):
                fetched = fetch_remote_image_to_assets(new_image_url)
                if fetched:
                    new_image_url = fetched
            
            # Heal DB if localization changed content or image_url
            if updated_content != orig_content or new_image_url != orig_image_url:
                recipe_data['content_md'] = updated_content
                recipe_data['image_url'] = new_image_url
                r.data = recipe_data
                flag_modified(r, 'data')
                db_changed = True
                
            # Collect referenced asset basenames
            # 1. From markdown body images
            body_imgs = re.findall(r'!\[.*?\]\((.*?)\)', updated_content)
            for img in body_imgs:
                img = img.strip()
                if img.startswith('/assets/') or img.startswith('assets/') or img.startswith('./assets/'):
                    asset_name = os.path.basename(img)
                    if asset_name:
                        referenced_assets.add(asset_name)
                        
            # 2. From recipe_data image_url
            if new_image_url and isinstance(new_image_url, str):
                if new_image_url.startswith('/assets/') or new_image_url.startswith('assets/') or new_image_url.startswith('./assets/'):
                    asset_name = os.path.basename(new_image_url)
                    if asset_name:
                        referenced_assets.add(asset_name)

            # 3. From metadata.images.main
            metadata = copy.deepcopy(recipe_data.get('metadata', {}))
            if isinstance(metadata, dict) and isinstance(metadata.get('images'), dict):
                main_img = metadata['images'].get('main')
                if main_img and isinstance(main_img, str):
                    if main_img.startswith('/assets/') or main_img.startswith('assets/') or main_img.startswith('./assets/'):
                        asset_name = os.path.basename(main_img)
                        if asset_name:
                            referenced_assets.add(asset_name)
                            
            # Prepare export Markdown content: replace leading /assets/ with assets/
            export_content = updated_content.replace('/assets/', 'assets/')
            
            # Rewrite metadata images values and image_url if leading /assets/
            if isinstance(metadata, dict):
                if 'images' in metadata and isinstance(metadata['images'], dict):
                    for k, v in metadata['images'].items():
                        if isinstance(v, str) and v.startswith('/assets/'):
                            metadata['images'][k] = v[1:]
                if 'image_url' in metadata and isinstance(metadata['image_url'], str) and metadata['image_url'].startswith('/assets/'):
                    metadata['image_url'] = metadata['image_url'][1:]
                    
            post = frontmatter.Post(export_content, **metadata)
            md_string = frontmatter.dumps(post)
            
            filename = r.id if r.id.endswith('.md') else f"{r.id}.md"
            zf.writestr(filename, md_string)

        # Write each referenced asset file under assets/<name> in zip
        for asset_name in sorted(referenced_assets):
            asset_path = os.path.join(ASSETS_DIR, asset_name)
            if os.path.exists(asset_path):
                zf.write(asset_path, arcname=f"assets/{asset_name}")
            else:
                print(f"Warning: Referenced asset file missing from disk: {asset_path}")
                
    if db_changed:
        db.session.commit()
        
    memory_file.seek(0)
    return send_file(memory_file, mimetype='application/zip', as_attachment=True, download_name=f'recipes_export_{datetime.now().strftime("%Y%m%d_%H%M%S")}.zip')

@app.route('/import-recipes', methods=['POST'])
def import_recipes():
    """Starts asynchronous recipe import."""
    global import_status
    if 'recipe_files' not in request.files:
        flash("No files uploaded.", "error")
        return redirect(url_for('settings'))
    
    files = request.files.getlist('recipe_files')
    if not files or not files[0].filename:
        flash("No files selected.", "error")
        return redirect(url_for('settings'))

    with import_lock:
        if import_status['status'] == 'running':
            flash("An import is already in progress.", "warning")
            return redirect(url_for('settings'))
        
        # Reset status
        import_status = {'status': 'running', 'current_file': 'Starting...', 'count': 0, 'total': 0, 'assets_imported': 0, 'errors': []}

    # Save files to a temporary directory to process in thread
    temp_import_dir = tempfile.mkdtemp()
    for f in files:
        if f.filename:
            f.save(os.path.join(temp_import_dir, secure_filename(f.filename)))

    base_url = request.url_root
    thread = threading.Thread(target=_run_import_task, args=(app, temp_import_dir, base_url))
    thread.daemon = True
    thread.start()

    return jsonify({'status': 'success', 'message': 'Import started'})

@app.route('/api/import-status')
def api_import_status():
    global import_status
    with import_lock:
        return jsonify(import_status)

@app.route('/api/import-dismiss', methods=['POST'])
def api_import_dismiss():
    global import_status
    with import_lock:
        import_status = {'status': 'idle', 'current_file': '', 'count': 0, 'total': 0, 'assets_imported': 0, 'errors': []}
    return jsonify({'status': 'success'})

def _run_import_task(app_instance, temp_dir, base_url=None):
    global import_status
    
    with app_instance.app_context():
        try:
            files = os.listdir(temp_dir)
            
            # Pre-scan for total (including zip contents)
            total = 0
            for filename in files:
                if filename.endswith('.zip'):
                    try:
                        with zipfile.ZipFile(os.path.join(temp_dir, filename), 'r') as zf:
                            total += len([i for i in zf.infolist() if i.filename.endswith('.md') and not i.filename.startswith('__MACOSX/')])
                    except: pass
                elif filename.endswith('.md'):
                    total += 1
            
            with import_lock:
                import_status['total'] = total
                import_status['assets_imported'] = 0
            
            imported_count = 0
            assets_imported_count = 0

            for filename in files:
                filepath = os.path.join(temp_dir, filename)
                
                if filename.endswith('.zip'):
                    try:
                        with zipfile.ZipFile(filepath, 'r') as zf:
                            # Pass 1: Extract assets/ entries into ASSETS_DIR
                            for zip_info in zf.infolist():
                                if zip_info.filename.startswith('__MACOSX/') or zip_info.is_dir():
                                    continue
                                if zip_info.filename.startswith('assets/'):
                                    asset_rel = zip_info.filename[len('assets/'):]
                                    if not asset_rel:
                                        continue
                                    asset_name = os.path.basename(asset_rel)
                                    if not asset_name:
                                        continue
                                    target_path = os.path.join(ASSETS_DIR, asset_name)
                                    with zf.open(zip_info) as src, open(target_path, 'wb') as dst:
                                        dst.write(src.read())
                                    assets_imported_count += 1
                                    with import_lock:
                                        import_status['assets_imported'] = assets_imported_count

                            # Pass 2: Process .md entries
                            for zip_info in zf.infolist():
                                if zip_info.filename.endswith('.md') and not zip_info.filename.startswith('__MACOSX/'):
                                    with import_lock:
                                        import_status['current_file'] = f"Zip: {zip_info.filename}"
                                    
                                    with zf.open(zip_info) as md_f:
                                        content = md_f.read().decode('utf-8')
                                        if process_recipe_content(zip_info.filename, content, base_url):
                                            imported_count += 1
                                            with import_lock:
                                                import_status['count'] = imported_count
                    except Exception as e:
                        with import_lock:
                            import_status['errors'].append(f"Zip {filename}: {str(e)}")
                
                elif filename.endswith('.md'):
                    try:
                        with import_lock:
                            import_status['current_file'] = filename
                        
                        with open(filepath, 'r', encoding='utf-8') as f:
                            content = f.read()
                            if process_recipe_content(filename, content, base_url):
                                imported_count += 1
                                with import_lock:
                                    import_status['count'] = imported_count
                    except Exception as e:
                        with import_lock:
                            import_status['errors'].append(f"{filename}: {str(e)}")
            
            db.session.commit()
            with import_lock:
                import_status['status'] = 'completed'
                import_status['current_file'] = 'Finished'
                import_status['count'] = imported_count
                import_status['assets_imported'] = assets_imported_count
                
        except Exception as e:
            with import_lock:
                import_status['status'] = 'error'
                import_status['current_file'] = 'Error'
                import_status['errors'].append(f"Fatal: {str(e)}")
        finally:
            shutil.rmtree(temp_dir)

THUMB_MAX_WIDTH = 480
THUMB_QUALITY = 82
THUMB_MIN_ORIGINAL_BYTES = 100_000  # originals smaller than this don't need a thumb

def make_image_thumbnail(original_path):
    """Best-effort: create <stem>_thumb.jpg next to the original.

    Returns the '/assets/<stem>_thumb.jpg' URL on success (including when the
    thumbnail already exists), or None when the file is too small, not an
    image, or generation fails (never raises).
    """
    try:
        if not original_path or not os.path.exists(original_path):
            return None
        dir_path = os.path.dirname(original_path) or ASSETS_DIR
        stem, _ = os.path.splitext(os.path.basename(original_path))
        if stem.endswith('_thumb'):
            return f"/assets/{os.path.basename(original_path)}"
        thumb_filename = f"{stem}_thumb.jpg"
        thumb_path = os.path.join(dir_path, thumb_filename)
        if os.path.exists(thumb_path):
            return f"/assets/{thumb_filename}"
        if os.path.getsize(original_path) < THUMB_MIN_ORIGINAL_BYTES:
            return None

        with Image.open(original_path) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode in ('RGBA', 'LA', 'P') or 'A' in img.mode:
                bg = Image.new('RGB', img.size, (255, 255, 255))
                bg.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
                img = bg
            img = img.convert('RGB')

            width, height = img.size
            if width > THUMB_MAX_WIDTH:
                new_width = THUMB_MAX_WIDTH
                new_height = max(1, int(round(height * (THUMB_MAX_WIDTH / width))))
                img = img.resize((new_width, new_height), Image.LANCZOS)

            img.save(thumb_path, 'JPEG', quality=THUMB_QUALITY, optimize=True)
            return f"/assets/{thumb_filename}"
    except Exception as e:
        print(f"Warning: Failed to create thumbnail for {original_path}: {e}")
        return None

def card_image_url(image_url):
    """Map a recipe image_url to its card thumbnail URL when the thumbnail
    exists (or can be generated), else return image_url unchanged."""
    if image_url and image_url.startswith('/assets/'):
        clean_url = image_url.lstrip('/')
        rel_path = clean_url.split('/', 1)[1] if '/' in clean_url else clean_url
        original_path = os.path.join(ASSETS_DIR, rel_path)
        if not os.path.exists(original_path):
            try:
                alt_path = os.path.join(ASSETS_DIR, image_url.split('/', 1)[1])
                if os.path.exists(alt_path):
                    original_path = alt_path
            except Exception:
                pass
        if os.path.exists(original_path):
            return make_image_thumbnail(original_path) or image_url
    return image_url

def fetch_remote_image_to_assets(img_url):
    """Downloads a remote image URL into ASSETS_DIR (3 retries, validated response).
    Returns the local '/assets/<name>' URL on success, or None on failure."""
    img_name = secure_filename(img_url.split('/')[-1])
    if not img_name:
        return None
    local_img_path = os.path.join(ASSETS_DIR, img_name)
    
    if os.path.exists(local_img_path):
        return f"/assets/{img_name}"
    
    for attempt in range(3):
        try:
            res = requests.get(img_url, timeout=20, verify=False)
            content_type = res.headers.get('content-type', '').lower()
            c = res.content or b''
            is_magic = (
                c.startswith(b'\x89PNG') or
                c.startswith(b'\xff\xd8') or
                c.startswith(b'GIF8') or
                (c.startswith(b'RIFF') and len(c) >= 12 and c[8:12] == b'WEBP') or
                c.startswith(b'BM')
            )
            if res.status_code == 200 and len(c) > 0 and (content_type.startswith('image/') or is_magic):
                with open(local_img_path, 'wb') as f:
                    f.write(c)
                return f"/assets/{img_name}"
        except Exception:
            pass
        if attempt < 2:
            time.sleep(2)
    
    print(f"Warning: Failed to download image from {img_url}")
    return None

def download_recipe_images(content):
    """Finds image URLs in markdown content, downloads them, and returns (updated_content, first_local_url)."""
    all_images = re.findall(r'!\[.*?\]\((.*?)\)', content)
    first_local_url = None
    updated_content = content
    
    for raw_img_url in all_images:
        img_url = raw_img_url.strip()
        if not img_url:
            continue
        
        # 1. Remote http/https URL
        if img_url.startswith(('http://', 'https://')):
            local_url = fetch_remote_image_to_assets(img_url)
            if local_url:
                pattern = r'(?<![a-zA-Z0-9_\-\.~%/])' + re.escape(img_url) + r'(?![a-zA-Z0-9_\-\.~%/])'
                updated_content = re.sub(pattern, lambda m: local_url, updated_content)
                if not first_local_url:
                    first_local_url = local_url

        # 2. Relative asset reference (assets/<name> or ./assets/<name>)
        elif img_url.startswith('assets/') or img_url.startswith('./assets/'):
            clean_rel = img_url[2:] if img_url.startswith('./') else img_url
            asset_name = clean_rel[len('assets/'):]
            if asset_name and os.path.exists(os.path.join(ASSETS_DIR, asset_name)):
                local_url = f"/assets/{asset_name}"
                pattern = r'(?<![a-zA-Z0-9_\-\.~%/])' + re.escape(img_url) + r'(?![a-zA-Z0-9_\-\.~%/])'
                updated_content = re.sub(pattern, lambda m: local_url, updated_content)
                if not first_local_url:
                    first_local_url = local_url

        # 3. Already absolute /assets/<name> URL
        elif img_url.startswith('/assets/'):
            if not first_local_url:
                first_local_url = img_url
            
    return updated_content, first_local_url

def process_recipe_content(filename, content, base_url=None):
    """Parses MD content and saves to DB."""
    try:
        post = frontmatter.loads(content)
        metadata = post.metadata or {}
        
        # Fallback title/course if not in metadata
        basename = os.path.basename(filename)
        default_title = basename.replace('.md', '').replace('-', ' ').title()
        if ' - ' in default_title:
            default_title = default_title.split(' - ', 1)[1]
        
        title = metadata.get('title', default_title)
        course = metadata.get('course', '')
        
        if not course and ' - ' in basename:
            course = basename.split(' - ', 1)[0].lower()

        # --- MODIFIED: Image Downloading & Content Update ---
        updated_content, first_local_url = download_recipe_images(post.content)
        image_url = first_local_url or metadata.get('images', {}).get('main')

        recipe_data = {
            'filename': basename,
            'title': title,
            'image_url': image_url, 
            'metadata': metadata,
            'content_md': updated_content,
            'labels': metadata.get('labels', []),
            'side_dishes': metadata.get('side_dishes', [])
        }
        
        # Consistent labels format
        if isinstance(recipe_data['labels'], str):
            recipe_data['labels'] = [l.strip() for l in recipe_data['labels'].split(',') if l.strip()]

        existing = db.session.get(Recipe, basename)
        if existing:
            existing.data = recipe_data
            flag_modified(existing, "data")
        else:
            new_recipe = Recipe(id=basename, data=recipe_data)
            db.session.add(new_recipe)

        # Trigger notification
        enabled_emails = get_enabled_emails()
        if enabled_emails:
            email_utils.send_recipe_notification(recipe_data, "added" if not existing else "updated", enabled_emails, base_url)

        return True
    except Exception as e:
        print(f"Error importing {filename}: {e}")
        return False



@app.route('/assets/<path:filename>')
def serve_asset(filename):
    """Serves files from the assets directory."""
    return send_from_directory(ASSETS_DIR, filename, max_age=31536000)

@app.route('/settings/export-db', methods=['GET'])
def export_db():
    """Provides the SQLite database file for download."""
    try:
        return send_file(
            db_path,
            as_attachment=True,
            download_name=f'meal_planner_backup_{datetime.now().strftime("%Y-%m-%d")}.db'
        )
    except FileNotFoundError:
        flash("Database not found. Nothing to export.", "error")
        return redirect(request.referrer or url_for('index'))

@app.route('/settings/import-db', methods=['POST'])
def import_db():
    """Imports a user-uploaded SQLite database file."""
    if 'db_file' not in request.files:
        flash('No file part in the request.', 'error')
        return redirect(request.referrer or url_for('index'))
    
    file = request.files['db_file']
    if file.filename == '':
        flash('No selected file.', 'error')
        return redirect(request.referrer or url_for('index'))

    if file and file.filename.endswith('.db'):
        # In Flask-SQLAlchemy, the engine holds open connections.
        # It's safest to just replace the file and let the app restart.
        file.save(db_path)
        flash('Database imported successfully! Please restart the application for changes to take effect.', 'success')
    else:
        flash('Invalid file type. Please upload a .db file.', 'error')

    return redirect(request.referrer or url_for('index'))

@app.route('/settings', methods=['GET', 'POST'])
def settings():
    """Handles the settings page for week start and data management."""
    if request.method == 'POST':
        week_start = request.form.get('week_start_day')
        if week_start in ['monday', 'saturday']:
            setting = db.session.get(Setting, 'week_start_day')
            if setting:
                setting.data['value'] = week_start
                flag_modified(setting, "data")
            else:
                new_setting = Setting(id='week_start_day', data={'value': week_start})
                db.session.add(new_setting)
            db.session.commit()
            flash('Settings saved successfully!', 'success')
        return redirect(url_for('settings'))
        
    # GET request
    current_week_start = get_week_start_day()
    return render_template('settings.html', 
                           current_week_start=current_week_start,
                           all_categories=get_all_categories())

@app.route('/ai-jobs')
def ai_jobs():
    jobs = AIJob.query.order_by(AIJob.id.desc()).all()
    return render_template('ai_jobs.html', jobs=jobs)



# Recipe update via Git is disabled. Use Markdown Import instead.


PLAN_CATEGORIES = ['Breakfast', 'Lunch', 'Dinner']


@app.route('/plan/<int:year>/<int:week>/<string:category>')
def display_plan(year, week, category):
    category = find_category(category)
    if not category:
        abort(404)

    week_details = get_week_details(year, week)
    today_iso = datetime.now().date().isoformat()

    # --- 1. Attempt to load exact match first (Performance) ---
    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")
    category_plan = None
    
    # Check if the DB record exactly matches the current visual week start date
    if period_plan_data and period_plan_data.data.get('start_date') == week_details['start_date'].strftime('%Y-%m-%d'):
        if period_plan_data.data.get('plans') and category in period_plan_data.data['plans']:
            category_plan = period_plan_data.data['plans'][category]
    
    # --- 2. "Stitch" mode: If no exact match, build plan from overlaps ---
    if not category_plan:
        category_plan = []
        start_date = week_details['start_date']
        
        for i in range(7):
            current_day_date = start_date + timedelta(days=i)
            found_data = find_meal_for_date(current_day_date, category)
            
            if found_data:
                day_data = found_data.copy()
                day_data['full_date'] = current_day_date.strftime('%Y-%m-%d')
                day_data['date'] = current_day_date.strftime('%B %d')
                day_data['day_name'] = current_day_date.strftime('%A')
                category_plan.append(day_data)
            else:
                category_plan.append({
                    'full_date': current_day_date.strftime('%Y-%m-%d'),
                    'date': current_day_date.strftime('%B %d'),
                    'day_name': current_day_date.strftime('%A'),
                    'recipe': None,
                    'locked': False,
                    'has_leftover': False
                })

    # --- 2.5 Auto-Generation: If no recipes found and it's current/future week, generate automatically ---
    plan_is_empty = all(day.get('recipe') is None for day in category_plan)
    if plan_is_empty:
        today = datetime.now().date()
        if week_details['end_date'] >= today:
            # We must verify there are actually recipes in this category to avoid infinite loops
            if get_recipes_by_category(category):
                return generate_plan(year, week, category)

    # --- 3. Post-Processing (Standard Logic) ---
    if category_plan:
        for i, day in enumerate(category_plan):
            if 'full_date' not in day:
                day['full_date'] = (week_details['start_date'] + timedelta(days=i)).strftime('%Y-%m-%d')
            if 'day_name' not in day:
                day['day_name'] = (week_details['start_date'] + timedelta(days=i)).strftime('%A')
            if 'has_leftover' not in day:
                day['has_leftover'] = False

            # --- NEW: Image persistence fix ---
            # If a recipe is assigned, verify its image_url is still valid
            if day.get('recipe') and day['recipe'].get('filename'):
                img_url = day['recipe'].get('image_url')
                # If image is local and either points to the old path or is missing from disk
                if img_url and ('/assets/' in img_url or not img_url.startswith('http')):
                    image_filename = img_url.split('/')[-1]
                    local_path = os.path.join(ASSETS_DIR, image_filename)
                    if not os.path.exists(local_path):
                        # Re-parse to get fallback remote URL
                        recipe_info = get_recipe_data(day['recipe']['filename'])
                        if recipe_info and recipe_info.get('image_url'):
                            day['recipe']['image_url'] = recipe_info['image_url']
            # --- END Image persistence fix ---

            # Check if an undo action is available for this day
            day['undo_available'] = db.session.get(DayHistory, f"{year}-{week}-{category}-{i}") is not None

            # Resolve side dishes for this day
            if day.get('recipe') and day['recipe'].get('filename') and day['recipe']['filename'] != 'none':
                sd_list = day.get('side_dishes', [])
                if sd_list:
                    resolved = []
                    for sd_info in sd_list:
                        sd_fn = sd_info.get('filename', '') if isinstance(sd_info, dict) else str(sd_info)
                        if sd_fn:
                            sd_data = get_recipe_data(sd_fn)
                            if sd_data:
                                resolved.append({
                                    'filename': sd_fn,
                                    'title': sd_data['title'],
                                    'image_url': sd_data.get('image_url')
                                })
                            elif isinstance(sd_info, dict):
                                resolved.append(sd_info)  # keep stale data if recipe missing
                        elif isinstance(sd_info, dict):
                            resolved.append(sd_info)
                    day['side_dishes'] = resolved

    all_locked = False
    if category_plan:
        recipe_days = [day for day in category_plan if day.get('recipe')]
        if recipe_days:
            all_locked = all(day.get('locked', False) for day in recipe_days)
            
            # --- REFRESH RECIPE METADATA (Labels) ---
            # Ensure we are checking against the current state of recipes, not stale plan data
            for day in recipe_days:
                if day['recipe'].get('filename') and day['recipe']['filename'] != 'none':
                    # Fetch fresh data
                    fresh_data = get_recipe_data(day['recipe']['filename'])
                    if fresh_data:
                        # Update labels in the plan object for this request
                        day['recipe']['labels'] = fresh_data.get('labels', [])

    # --- Label Restrictions Warning Logic ---
    restriction_warnings = []
    exceeded_labels = set()
    if category_plan:
        restrictions = get_label_restrictions()
        if restrictions:
            current_counts = defaultdict(int)
            for day in category_plan:
                # Refresh recipe metadata already handled above
                if day.get('recipe') and day['recipe'].get('labels'):
                    for label in day['recipe']['labels']:
                        current_counts[label] += 1
            
            for res in restrictions:
                # Case-insensitive check might be needed
                count = current_counts.get(res['label'], 0)
                if count > res['limit']:
                    restriction_warnings.append(f"Label '{res['label']}' has exceeded the limit of {res['limit']} this week (current: {count})")
                    exceeded_labels.add(res['label'])

    return render_template('index.html',
                           plan=category_plan,
                           active_category=category,
                           all_categories=[c for c in get_all_categories() if c['name'] in PLAN_CATEGORIES],
                           week_details=week_details,
                           year=year,
                           week=week,
                           all_locked=all_locked,
                           today_iso=today_iso,
                           restriction_warnings=restriction_warnings,
                           exceeded_labels=exceeded_labels)

@app.route('/ingredients', methods=['GET', 'POST', 'DELETE'])
def ingredients():
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'add':
            name = request.form.get('name', '').strip()
            image_url = request.form.get('image_url', '')
            if name:
                new_ing = Ingredient(data={'name': name, 'image_url': image_url})
                db.session.add(new_ing)
                db.session.commit()
                flash('Ingredient added successfully!')
            else:
                flash('Name is required!', 'error')
        elif action == 'edit':
            ing_id = request.form.get('id')
            name = request.form.get('name')
            image_url = request.form.get('image_url')
            ing = db.session.get(Ingredient, int(ing_id))
            if ing:
                ing.data['name'] = name
                ing.data['image_url'] = image_url
                flag_modified(ing, "data")
                db.session.commit()
                flash('Ingredient updated successfully!')
        elif action == 'delete':
            ing_id = request.form.get('id')
            ing = db.session.get(Ingredient, int(ing_id))
            if ing:
                db.session.delete(ing)
                db.session.commit()
                flash('Ingredient deleted!')
        elif action == 'merge':
            # This handles form-based merge if needed, but we'll likely use AJAX
            source_ids = request.form.getlist('source_ids')
            target_id = request.form.get('target_id')
            if source_ids and target_id:
                for s_id in source_ids:
                    if s_id != target_id:
                        ing = db.session.get(Ingredient, int(s_id))
                        if ing: db.session.delete(ing)
                db.session.commit()
                flash('Ingredients merged successfully!')

    all_ingredients = Ingredient.query.all()
    # Sort by name
    all_ingredients.sort(key=lambda x: x.data.get('name', '').lower())
    return render_template('ingredients.html', ingredients=all_ingredients)

@app.route('/api/mark_ingredient', methods=['POST'])
def mark_ingredient():
    data = request.json
    name = data.get('name', '').strip()
    action = data.get('action', 'new') # 'new', 'link', 'unmark'
    target_id = data.get('target_id')

    if not name:
        return jsonify({'success': False, 'message': 'Name is required'}), 400
    
    if action == 'unmark':
        # Find if this name is a primary name or an alias
        ings = Ingredient.query.all()
        for ing in ings:
            if ing.data.get('name', '').lower() == name.lower():
                # If it's the primary name, we can't just 'unmark' easily without deleting/renaming
                # For now, let's treat it as deleting the ingredient if it was exactly this
                db.session.delete(ing)
                db.session.commit()
                return jsonify({'success': True, 'message': 'Ingredient removed'})
            
            aliases = ing.data.get('aliases', [])
            if name.lower() in [a.lower() for a in aliases]:
                ing.data['aliases'] = [a for a in aliases if a.lower() != name.lower()]
                flag_modified(ing, "data")
                db.session.commit()
                return jsonify({'success': True, 'message': 'Alias removed'})
        
        return jsonify({'success': False, 'message': 'Ingredient not found'}), 404

    if action == 'link' and target_id:
        ing = db.session.get(Ingredient, int(target_id))
        if not ing:
            return jsonify({'success': False, 'message': 'Target ingredient not found'}), 404
        
        aliases = ing.data.get('aliases', [])
        if name.lower() not in [a.lower() for a in aliases] and name.lower() != ing.data.get('name', '').lower():
            aliases.append(name)
            ing.data['aliases'] = aliases
            flag_modified(ing, "data")
            db.session.commit()
        return jsonify({'success': True, 'message': f'Linked to {ing.data.get("name")}'})

    # Default: Create new
    # Check if exists (as primary or alias)
    existing = Ingredient.query.all()
    for ing in existing:
        if ing.data.get('name', '').lower() == name.lower():
            return jsonify({'success': True, 'message': 'Ingredient already exists', 'id': ing.id})
        if name.lower() in [a.lower() for a in ing.data.get('aliases', [])]:
             return jsonify({'success': True, 'message': 'Ingredient already exists as an alias', 'id': ing.id})
    
    new_ing = Ingredient(data={'name': name, 'image_url': '', 'aliases': []})
    db.session.add(new_ing)
    db.session.commit()
    return jsonify({'success': True, 'id': new_ing.id})

@app.route('/api/ingredients', methods=['GET'])
def get_ingredients_api():
    all_ings = Ingredient.query.all()
    results = []
    for i in all_ings:
        ing_data = copy.deepcopy(i.data)
        ing_data['image_url'] = get_asset_full_url(ing_data.get('image_url'))
        results.append({
            'id': i.id,
            'data': ing_data,
            'full_url': url_for('ingredients', _external=True)
        })
    return jsonify(results)

@app.route('/api/merge_ingredients', methods=['POST'])
def merge_ingredients_api():
    data = request.json
    source_ids = data.get('source_ids', [])
    target_id = data.get('target_id')
    
    if not source_ids or not target_id:
        return jsonify({'success': False, 'message': 'Source IDs and Target ID are required'}), 400
        
    try:
        target_ing = db.session.get(Ingredient, int(target_id))
        if not target_ing:
            return jsonify({'success': False, 'message': 'Target ingredient not found'}), 404
        
        target_aliases = set(target_ing.data.get('aliases', []))
        target_name = target_ing.data.get('name', '')

        for s_id in source_ids:
            if int(s_id) != int(target_id):
                source_ing = db.session.get(Ingredient, int(s_id))
                if source_ing:
                    source_name = source_ing.data.get('name', '')
                    source_aliases = source_ing.data.get('aliases', [])
                    
                    # Add source name as alias if it's different
                    if source_name.lower() != target_name.lower():
                        target_aliases.add(source_name)
                    
                    # Add all source aliases
                    for alias in source_aliases:
                        if alias.lower() != target_name.lower():
                            target_aliases.add(alias)
                    
                    db.session.delete(source_ing)
        
        target_ing.data['aliases'] = list(target_aliases)
        flag_modified(target_ing, "data")
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500

@app.route('/api/ingredients/duplicates')
def get_duplicate_ingredients_api():
    """Identifies potential duplicate ingredients based on name normalization."""
    ings = Ingredient.query.all()
    
    def normalize(name):
        if not name: return ""
        n = name.lower().strip()
        if n.endswith('s'): n = n[:-1] # Simple plural removal
        if n.endswith('ie'): n = n[:-2] + 'y' # berries -> berry
        return n

    buckets = {} # normalized_name -> [list of ingredients]
    for ing in ings:
        name = ing.data.get('name', '')
        norm = normalize(name)
        if norm not in buckets: buckets[norm] = []
        buckets[norm].append({
            'id': ing.id,
            'name': name,
            'image_url': ing.data.get('image_url', ''),
            'aliases': ing.data.get('aliases', [])
        })
    
    # Filter for buckets with more than 1 item
    duplicates = [items for items in buckets.values() if len(items) > 1]
    
    # Also find if a name exists as an alias elsewhere
    name_to_ing = {ing.data.get('name', '').lower(): ing for ing in ings}
    cross_duplicates = []
    seen_ids = set() # To avoid adding same pairs from buckets/cross_overlaps into fuzzy
    
    # Track which IDs are already in groups
    for group in duplicates:
        for item in group:
            seen_ids.add(item['id'])
            
    for ing in ings:
        aliases = ing.data.get('aliases', [])
        for alias in aliases:
            a_norm = alias.lower().strip()
            if a_norm in name_to_ing and name_to_ing[a_norm].id != ing.id:
                # Potential overlap
                other = name_to_ing[a_norm]
                cross_duplicates.append([
                    {'id': ing.id, 'name': ing.data.get('name'), 'image_url': ing.data.get('image_url')},
                    {'id': other.id, 'name': other.data.get('name'), 'image_url': other.data.get('image_url')}
                ])
                seen_ids.add(ing.id)
                seen_ids.add(other.id)

    # --- Fuzzy Matching (Phase 3) ---
    fuzzy_matches = []
    # For performance, only compare ingredients that aren't already grouped
    remaining_ings = [i for i in ings if i.id not in seen_ids]
    
    # Also compare against already grouped ones to find cross-overlaps that might be fuzzy
    # but for simplicity, let's just compare all unique ingredient names
    unique_names = []
    ing_map = {} # name -> ing
    for ing in ings:
        name = ing.data.get('name', '').lower().strip()
        if name and name not in ing_map:
            unique_names.append(name)
            ing_map[name] = ing

    processed_pairs = set()
    for i in range(len(unique_names)):
        for j in range(i + 1, len(unique_names)):
            name1 = unique_names[i]
            name2 = unique_names[j]
            
            # Skip if they are already in the same bucket (normalization would catch them)
            if normalize(name1) == normalize(name2):
                continue
                
            similarity = difflib.SequenceMatcher(None, name1, name2).ratio()
            if similarity >= 0.85: # Threshold for fuzzy match
                ing1 = ing_map[name1]
                ing2 = ing_map[name2]
                
                # Check if this pair is already captured in buckets or cross_overlaps
                # (approximate check: if both IDs are in seen_ids, we might skip)
                # But let's be more precise: only add if they aren't already together.
                
                fuzzy_matches.append([
                    {'id': ing1.id, 'name': ing1.data.get('name'), 'image_url': ing1.data.get('image_url'), 'similarity': round(similarity, 2)},
                    {'id': ing2.id, 'name': ing2.data.get('name'), 'image_url': ing2.data.get('image_url'), 'similarity': round(similarity, 2)}
                ])

    return jsonify({
        'buckets': duplicates,
        'cross_overlaps': cross_duplicates,
        'fuzzy_matches': fuzzy_matches
    })

@app.route('/api/ingredients/upload', methods=['POST'])
def upload_ingredient_image():
    """Handles image uploads for ingredients (file or base64)."""
    try:
        if 'image' in request.files:
            file = request.files['image']
            if file.filename == '':
                return jsonify({'success': False, 'message': 'No selected file'}), 400
            
            ext = file.filename.rsplit('.', 1)[1].lower() if '.' in file.filename else 'png'
            filename = f"{uuid.uuid4()}.{ext}"
            filepath = os.path.join(ASSETS_INGREDIENTS_DIR, filename)
            file.save(filepath)
            
            return jsonify({
                'success': True, 
                'url': f"/assets/ingredients/{filename}"
            })
            
        elif request.json and 'image_base64' in request.json:
            data = request.json['image_base64']
            if ',' in data:
                data = data.split(',')[1]
            
            # Detect extension from base64 if possible
            ext = 'png'
            if 'image_base64' in request.json and ';' in request.json['image_base64']:
                meta = request.json['image_base64'].split(';')[0]
                if 'image/' in meta:
                    ext = meta.split('/')[-1]

            filename = f"{uuid.uuid4()}.{ext}"
            filepath = os.path.join(ASSETS_INGREDIENTS_DIR, filename)
            
            import base64
            with open(filepath, "wb") as f:
                f.write(base64.b64decode(data))
                
            return jsonify({
                'success': True, 
                'url': f"/assets/ingredients/{filename}"
            })
            
        return jsonify({'success': False, 'message': 'No image data provided'}), 400
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500

@app.route('/api/shopping_list/<int:year>/<int:week>/<category>')
def get_shopping_list(year, week, category):
    plan_row = db.session.get(MealPlan, f"{year}-{week}")
    if not plan_row or category not in plan_row.data.get('plans', {}):
        return jsonify([])
    
    checked_items = plan_row.data.get('checked_shopping_list', {}).get(category, [])

    plan_days = plan_row.data['plans'][category]
    recipe_filenames = []
    for d in plan_days:
        if d.get('recipe') and d['recipe'].get('filename') and d['recipe']['filename'] != 'none':
            recipe_filenames.append(d['recipe']['filename'])
            # Also catch side dishes
            side_dishes = d['recipe'].get('side_dishes', [])
            if isinstance(side_dishes, list):
                recipe_filenames.extend([sd['filename'] for sd in side_dishes if isinstance(sd, dict) and sd.get('filename')])
    
    # Aggregate items
    ingredients = Ingredient.query.all()
    ingredient_data = [{'name': i.data.get('name'), 'image_url': get_asset_full_url(i.data.get('image_url'))} for i in ingredients if i.data.get('name')]
    
    found_ingredients = {}
    for filename in list(set(recipe_filenames)):
        recipe = get_recipe_data(filename)
        if recipe and recipe.get('content_md'):
            recipe_content = recipe['content_md'].lower()
            for ing in ingredient_data:
                ing_name = ing['name']
                # Basic check: look for the word (case insensitive)
                if ing_name.lower() in recipe_content:
                    found_ingredients[ing_name] = ing['image_url']
    
    return jsonify([{'name': name, 'image_url': url, 'checked': name in checked_items} for name, url in found_ingredients.items()])

@app.route('/api/shopping_list/<int:year>/<int:week>/<category>/toggle', methods=['POST'])
def toggle_shopping_list_item(year, week, category):
    data = request.get_json()
    item_name = data.get('name')
    if not item_name:
        return jsonify({'success': False, 'message': 'Item name required'}), 400

    plan_row = db.session.get(MealPlan, f"{year}-{week}")
    if not plan_row:
        return jsonify({'success': False, 'message': 'Meal plan not found'}), 404

    if 'checked_shopping_list' not in plan_row.data:
        plan_row.data['checked_shopping_list'] = {}

    if category not in plan_row.data['checked_shopping_list']:
        plan_row.data['checked_shopping_list'][category] = []

    checked_items = plan_row.data['checked_shopping_list'][category]
    is_checked = False

    if item_name in checked_items:
        checked_items.remove(item_name)
    else:
        checked_items.append(item_name)
        is_checked = True

    flag_modified(plan_row, "data")
    db.session.commit()

    return jsonify({'success': True, 'checked': is_checked})

@app.route('/api/shopping_list/<int:year>/<int:week>/<category>/reset', methods=['POST'])
def reset_shopping_list(year, week, category):
    plan_row = db.session.get(MealPlan, f"{year}-{week}")
    if plan_row and 'checked_shopping_list' in plan_row.data and category in plan_row.data['checked_shopping_list']:
        plan_row.data['checked_shopping_list'][category] = []
        flag_modified(plan_row, "data")
        db.session.commit()

    return jsonify({'success': True})

@app.route('/api/settings/show_checked_shopping_list', methods=['GET', 'POST'])
def api_show_checked_shopping_list():
    if request.method == 'GET':
        setting = db.session.get(Setting, 'show_checked_shopping_list')
        return jsonify({'show': setting.data.get('value', False) if setting else False})

    data = request.get_json()
    show = data.get('show', False)

    setting = db.session.get(Setting, 'show_checked_shopping_list')
    if setting:
        setting.data['value'] = show
        flag_modified(setting, "data")
    else:
        new_setting = Setting(id='show_checked_shopping_list', data={'value': show})
        db.session.add(new_setting)

    db.session.commit()
    return jsonify({'success': True})

@app.route('/api/theme', methods=['GET', 'POST'])
def api_theme():
    if request.method == 'GET':
        setting = db.session.get(Setting, 'theme')
        theme = 'light'
        if setting and isinstance(setting.data, dict):
            theme = setting.data.get('theme') or setting.data.get('value') or 'light'
        if theme not in ('light', 'dark'):
            theme = 'light'
        return jsonify({'theme': theme})

    data = request.get_json(silent=True) or {}
    theme = data.get('theme')
    if theme not in ('light', 'dark'):
        return jsonify({'error': 'Invalid theme. Must be "light" or "dark".'}), 400

    setting = db.session.get(Setting, 'theme')
    if setting:
        if not isinstance(setting.data, dict):
            setting.data = {}
        setting.data['theme'] = theme
        setting.data['value'] = theme
        flag_modified(setting, "data")
    else:
        setting = Setting(id='theme', data={'theme': theme, 'value': theme})
        db.session.add(setting)

    db.session.commit()
    return jsonify({'theme': theme})

@app.route('/api/categories', methods=['GET', 'POST'])
def api_categories():
    if request.method == 'GET':
        categories = get_all_categories()
        for cat in categories:
            cat['full_url'] = get_category_full_url(cat['name'])
        return jsonify(categories)
    
    data = request.get_json()
    name = data.get('name')
    if not name:
        return jsonify({'status': 'error', 'message': 'Category name required'}), 400
    
    slug = save_category(name)
    return jsonify({
        'status': 'success',
        'slug': slug,
        'name': name,
        'full_url': get_category_full_url(name)
    })

@app.route('/api/categories/<string:slug>', methods=['DELETE'])
def api_delete_category(slug):
    if delete_category(slug):
        return jsonify({'status': 'success'})
    return jsonify({'status': 'error', 'message': 'Category not found'}), 404

@app.route('/lock-all/<int:year>/<int:week>/<string:category>', methods=['POST'])
def lock_all(year, week, category):
    print(f"[DEBUG] lock_all route called for {year}-{week}-{category}")
    category = find_category(category)
    if not category:
        print(f"[DEBUG] Invalid category: {category}")
        return jsonify({'status': 'error', 'message': 'Invalid category'}), 400

    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")

    if period_plan_data and period_plan_data.data.get('plans', {}).get(category):
        for day_plan in period_plan_data.data['plans'][category]:
            if day_plan.get('recipe'):
                day_plan['locked'] = True
        flag_modified(period_plan_data, "data")
        db.session.commit()

        # Check notification (will likely trigger since we just locked all)
        check_and_notify_if_all_locked(year, week, category)

    return redirect(url_for('display_plan', year=year, week=week, category=category))

@app.route('/unlock-all/<int:year>/<int:week>/<string:category>', methods=['POST'])
def unlock_all(year, week, category):
    category = find_category(category)
    if not category:
        return jsonify({'status': 'error', 'message': 'Invalid category'}), 400

    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")

    if period_plan_data and period_plan_data.data.get('plans', {}).get(category):
        for day_plan in period_plan_data.data['plans'][category]:
            if day_plan.get('recipe'):
                day_plan['locked'] = False
        flag_modified(period_plan_data, "data")
        db.session.commit()

    return redirect(url_for('display_plan', year=year, week=week, category=category))

@app.route('/api/label-restrictions', methods=['GET', 'POST'])
def api_label_restrictions():
    if request.method == 'POST':
        data = request.get_json()
        label = data.get('label')
        limit = data.get('limit')
        min_limit = data.get('min_limit', 0)
        if not label or limit is None:
            return jsonify({'status': 'error', 'message': 'Label and limit are required.'}), 400
        
        try:
            limit = int(limit)
            min_limit = int(min_limit)
        except ValueError:
            return jsonify({'status': 'error', 'message': 'Limit must be a number.'}), 400

        restrictions = get_label_restrictions()
        # Update existing or add new
        found = False
        for r in restrictions:
            if r['label'] == label:
                r['limit'] = limit
                r['min_limit'] = min_limit
                found = True
                break
        if not found:
            restrictions.append({'label': label, 'limit': limit, 'min_limit': min_limit})
        
        save_label_restrictions(restrictions)
        return jsonify({'status': 'success', 'restrictions': restrictions})
    
    return jsonify(get_label_restrictions())

@app.route('/api/label-restrictions/<string:label>', methods=['DELETE'])
def api_delete_label_restriction(label):
    restrictions = get_label_restrictions()
    new_restrictions = [r for r in restrictions if r['label'] != label]
    if len(new_restrictions) < len(restrictions):
        save_label_restrictions(new_restrictions)
        return jsonify({'status': 'success'})
    return jsonify({'status': 'error', 'message': 'Restriction not found.'}), 404



@app.route('/generate/<int:year>/<int:week>/<string:category>', methods=['POST'])
def generate_plan(year, week, category):
    category = find_category(category)
    if not category:
        abort(404)

    all_recipes_in_category = get_recipes_by_category(category)
    
    # --- Determine recipes to avoid ---
    # --- Determine recipes to avoid ---
    recipes_to_avoid = set()
    week_details = get_week_details(year, week)
    
    # 1. Avoid recipes from the previous week's plan (Robust Lookup)
    # We use the middle of the previous week to ensure we hit the correct plan regardless of ID format
    prev_week_target_date = week_details['start_date'] - timedelta(days=4) 
    
    # Use resolve_plan_reference to find whatever plan covers that date
    prev_plan_data, prev_day_list, _ = resolve_plan_reference(prev_week_target_date, category)
    
    if prev_day_list:
        for day in prev_day_list:
             if day.get('recipe') and day['recipe'].get('filename') != 'none':
                recipes_to_avoid.add(day['recipe']['filename'])

    # 2. Get currently locked recipes for the period being generated
    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")
    current_category_plan = []
    
    if period_plan_data and period_plan_data.data.get('plans'):
        current_category_plan = period_plan_data.data['plans'].get(category, [])

    locked_recipes = {}
    if current_category_plan:
        for i, day in enumerate(current_category_plan):
            # Only keep it if it is strictly locked and has a valid recipe
            if day.get('locked') and day.get('recipe') and day['recipe'].get('filename') != 'none':
                locked_recipes[i] = day['recipe']
            
            # --- IMPROVEMENT: Avoid repeating NON-locked recipes from the *current* generation ---
            # If the user hits "Generate" again, they likely want to see different options than what is currently shown.
            # So we add the *unlocked* recipes currently on the screen to the avoid list.
            if not day.get('locked') and day.get('recipe') and day['recipe'].get('filename') != 'none':
                recipes_to_avoid.add(day['recipe']['filename'])

    return finish_plan_generation(year, week, category, all_recipes_in_category, recipes_to_avoid, locked_recipes)

def finish_plan_generation(year, week, category, category_recipes, recipes_to_avoid, locked_recipes):
    locked_indices = locked_recipes.keys()
    locked_filenames = {r['filename'] for r in locked_recipes.values() if r and r['filename'] != 'none'}

    available_recipes = [
        r for r in category_recipes
        if r['filename'] not in recipes_to_avoid and r['filename'] not in locked_filenames
    ]

    num_to_select = 7 - len(locked_recipes)

    # If we don't have enough unique recipes, allow repeats (excluding locked ones)
    if len(available_recipes) < num_to_select:
        available_recipes.extend([r for r in category_recipes if r['filename'] not in locked_filenames])

    # Select random recipes
    if available_recipes:
        selected_recipes = random.sample(available_recipes, min(num_to_select, len(available_recipes)))
    else:
        selected_recipes = []

    # --- Label Restrictions Logic ---
    restrictions = get_label_restrictions()
    label_counts = defaultdict(int)
    
    # Count labels from locked recipes
    for recipe in locked_recipes.values():
        if recipe and recipe.get('labels'):
            for label in recipe['labels']:
                label_counts[label] += 1
    
    # Sort restrictions by limit (strictest first) to prioritize them
    restrictions.sort(key=lambda x: x['limit'])
    
    def can_add_recipe(recipe, current_counts, restrictions):
        if not recipe.get('labels'):
            return True
        for res in restrictions:
            if res['label'] in recipe['labels']:
                if current_counts[res['label']] >= res['limit']:
                    return False
        return True

    # Filter available recipes based on restrictions
    # We'll do this dynamically during selection to be more robust
    
    start_date = get_week_details(year, week)['start_date']
    start_date_str = start_date.strftime('%Y-%m-%d')
    new_plan = []

    for i in range(7):
        current_date = start_date + timedelta(days=i)
        day_info = {
            'date': current_date.strftime('%B %d'),
            'day_name': current_date.strftime('%A'),
            'full_date': current_date.strftime('%Y-%m-%d'),
            'has_leftover': False 
        }

        if i in locked_recipes:
            # RESTORE LOCKED RECIPE
            day_info['recipe'] = locked_recipes[i]
            day_info['locked'] = True
        else:
            # ASSIGN NEW RECIPE (respecting restrictions)
            # Find a recipe that fits the restrictions
            selected_recipe = None
            
            # Shuffle available_recipes to keep it random
            random.shuffle(available_recipes)
            
            # Find priority recipes that help meet a minimum label limit
            priority_recipes = []
            for r in available_recipes:
                if can_add_recipe(r, label_counts, restrictions):
                    helps_min = False
                    if r.get('labels'):
                        for label in r['labels']:
                            for res in restrictions:
                                if res['label'] == label and label_counts[label] < res.get('min_limit', 0):
                                    helps_min = True
                                    break
                            if helps_min:
                                break
                    if helps_min:
                        priority_recipes.append(r)
            
            # Select priority recipe if available, else a general recipe that fits max limits
            selected_recipe = None
            if priority_recipes:
                selected_recipe = random.choice(priority_recipes)
            else:
                for r in available_recipes:
                    if can_add_recipe(r, label_counts, restrictions):
                        selected_recipe = r
                        break
            
            if selected_recipe:
                # Update counts
                if selected_recipe.get('labels'):
                    for label in selected_recipe['labels']:
                        label_counts[label] += 1
                # Remove from available to avoid repetition in the same week
                available_recipes.remove(selected_recipe)
            
            if selected_recipe:
                day_info['recipe'] = selected_recipe
                day_info['locked'] = False
            else:
                # If no recipe fits, try to fallback to ANY recipe that isn't locked
                # (This shouldn't happen often if there are enough recipes)
                if available_recipes:
                    fallback = available_recipes.pop(0)
                    day_info['recipe'] = fallback
                    if fallback.get('labels'):
                        for label in fallback['labels']:
                            label_counts[label] += 1
                else:
                    day_info['recipe'] = {'filename': 'none', 'title': 'No Recipe Available', 'image_url': None}
                day_info['locked'] = False
        
        new_plan.append(day_info)

    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")

    if not period_plan_data:
        period_plan_data = MealPlan(id=f"{year}-{week}", data={'year': year, 'week': week, 'start_date': start_date_str, 'plans': {}})
        db.session.add(period_plan_data)
    
    # Update start date to match current settings to fix any drift
    period_plan_data.data['start_date'] = start_date_str
    
    if not period_plan_data.data.get('plans'):
        period_plan_data.data['plans'] = {}
    
    period_plan_data.data['plans'][category] = new_plan
    flag_modified(period_plan_data, "data")

    # Clear old history since it's a full regeneration
    # Filtering in Python due to JSON field
    all_day_history = DayHistory.query.all()
    for h in [h for h in all_day_history if h.data.get('year') == year and h.data.get('week') == week and h.data.get('category') == category]:
        db.session.delete(h)

    all_refresh_history = RefreshHistory.query.all()
    for h in [h for h in all_refresh_history if h.data.get('year') == year and h.data.get('week') == week and h.data.get('category') == category]:
        db.session.delete(h)

    db.session.commit()

    for i, day_info in enumerate(new_plan):
        recipe = day_info.get('recipe') or {}
        if recipe.get('filename') and recipe['filename'] != 'none':
            record_recipe_planned(recipe['filename'], start_date + timedelta(days=i))

    # Trigger notification IF all recipes ended up locked (e.g. if we only restored locked ones)
    # Note: Usually generate_plan creates unlocked recipes, so this won't trigger unless everything was already locked.
    check_and_notify_if_all_locked(year, week, category)

    return redirect(url_for('display_plan', year=year, week=week, category=category))


# --- NEW ROUTE: Manually Select a Recipe for a Day ---
@app.route('/assign-recipe/<int:year>/<int:week>/<string:category>/<int:day_index>', methods=['POST'])
def assign_recipe(year, week, category, day_index):
    category = find_category(category)
    if not category or not (0 <= day_index < 7):
        return jsonify({'status': 'error', 'message': 'Invalid request'}), 400

    data = request.get_json()
    filename = data.get('filename')
    
    if not filename:
         return jsonify({'status': 'error', 'message': 'Missing filename.'}), 400

    # Calculate actual date (robust method)
    try:
        week_details = get_week_details(year, week)
        target_date = week_details['start_date'] + timedelta(days=day_index)
    except Exception:
        return jsonify({'status': 'error', 'message': 'Date calculation failed'}), 500

    # Get mutable plan reference
    plan, day_list, idx = resolve_plan_reference(target_date, category, preferred_id=f"{year}-{week}")

    if not plan or day_list is None:
        return jsonify({'status': 'error', 'message': 'Plan not found'}), 404
    
    # Parse the chosen recipe
    recipe_data = get_recipe_data(filename)
    if not recipe_data:
         return jsonify({'status': 'error', 'message': 'Recipe not found'}), 404

    # Update the day
    day_list[idx]['recipe'] = {
        'filename': filename,
        'title': recipe_data['title'],
        'image_url': recipe_data['image_url']
    }
    
    # Automatically lock manually assigned recipes
    day_list[idx]['locked'] = True 
    day_list[idx]['has_leftover'] = False 

    flag_modified(plan, "data")
    db.session.commit()

    record_recipe_planned(filename, target_date)

    # Check notification
    check_and_notify_if_all_locked(year, week, category)
    
    return jsonify({'status': 'success'})


@app.route('/restore-defaults/<int:year>/<int:week>/<string:category>', methods=['POST'])
def restore_defaults(year, week, category):
    if category != 'dinner':
        return redirect(url_for('display_plan', year=year, week=week, category=category))

    all_recipes_in_category = get_recipes_by_category(category)
    recipes_to_avoid = set()

    # ***FIX***: Need week_details here to check start_date
    week_details = get_week_details(year, week)

    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")
    current_category_plan = []

    # ***FIX***: If start date is stale, ignore old plan data
    if period_plan_data and period_plan_data.data.get('start_date') == week_details['start_date'].strftime('%Y-%m-%d'):
        if period_plan_data.data.get('plans'):
            current_category_plan = period_plan_data.data['plans'].get(category, [])
        
    locked_recipes = {}
    user_locked_indices = set()
    if current_category_plan:
        for i, day in enumerate(current_category_plan):
            if day.get('locked') and day.get('recipe'):
                locked_recipes[i] = day['recipe']
                user_locked_indices.add(i)

    burger_recipe = next((r for r in all_recipes_in_category if 'burger' in r['filename'].lower()),
                             {'filename': 'none', 'title': 'Burger Night', 'image_url': None})
    pizza_recipe = next((r for r in all_recipes_in_category if 'pizza' in r['filename'].lower()),
                             {'filename': 'none', 'title': 'Pizza Night', 'image_url': None})

    # Adjust default days based on week start
    week_start_day = get_week_start_day()
    if week_start_day == 'saturday':
        # Sat=0, Sun=1, Mon=2, Tue=3, Wed=4, Thu=5, Fri=6
        thursday_index = 5
        friday_index = 6
    else:
        # Mon=0, Tue=1, Wed=2, Thu=3, Fri=4, Sat=5, Sun=6
        thursday_index = 3
        friday_index = 4

    locked_recipes[thursday_index] = burger_recipe # Thursday
    locked_recipes[friday_index] = pizza_recipe  # Friday

    # Combine user locks with default locks
    for i in user_locked_indices:
        if i not in locked_recipes: # User lock takes precedence if not default day
            day = current_category_plan[i]
            if day.get('recipe'):
                locked_recipes[i] = day['recipe']


    return finish_plan_generation(year, week, category, all_recipes_in_category, recipes_to_avoid, locked_recipes)

@app.route('/clear-day/<int:year>/<int:week>/<string:category>/<int:day_index>', methods=['POST'])
def clear_day(year, week, category, day_index):
    category = find_category(category)
    if not category or not (0 <= day_index < 7):
        return jsonify({'status': 'error', 'message': 'Invalid request'}), 400

    try:
        week_details = get_week_details(year, week)
        target_date = week_details['start_date'] + timedelta(days=day_index)
    except Exception:
        return jsonify({'status': 'error', 'message': 'Date calculation failed'}), 500

    plan, day_list, idx = resolve_plan_reference(target_date, category, preferred_id=f"{year}-{week}")

    if not plan or day_list is None:
        return jsonify({'status': 'error', 'message': 'Plan not found'}), 404
    
    # Clear the recipe data
    day_list[idx]['recipe'] = {'filename': 'none', 'title': 'No Meal Assigned', 'image_url': None}
    day_list[idx]['locked'] = False
    day_list[idx]['has_leftover'] = False 
    
    flag_modified(plan, "data")
    db.session.commit()
    
    return jsonify({'status': 'success'})

@app.route('/toggle-lock/<int:year>/<int:week>/<string:category>/<int:day_index>', methods=['POST'])
def toggle_lock(year, week, category, day_index):
    category = find_category(category)
    if not category or not (0 <= day_index < 7):
        return jsonify({'status': 'error', 'message': 'Invalid request'}), 400

    try:
        week_details = get_week_details(year, week)
        view_start_date = week_details['start_date']
        target_date = view_start_date + timedelta(days=day_index)
    except Exception as e:
         return jsonify({'status': 'error', 'message': f'Date calculation failed: {e}'}), 500

    plan, day_list, idx = resolve_plan_reference(target_date, category, preferred_id=f"{year}-{week}")

    if not plan:
        return jsonify({'status': 'error', 'message': 'No meal plan exists for this date to lock.'}), 404

    try:
        # Toggle
        current_status = day_list[idx].get('locked', False)
        day_list[idx]['locked'] = not current_status
        
        flag_modified(plan, "data")
        db.session.commit()

        # Check notification if we just locked a day
        if day_list[idx]['locked']:
             check_and_notify_if_all_locked(year, week, category)

        return jsonify({'status': 'success', 'locked': not current_status})

    except (KeyError, IndexError) as e:
        db.session.rollback()
        return jsonify({'status': 'error', 'message': f'Could not update lock. Error: {e}'}), 500

@app.route('/swap-days/<int:year>/<int:week>/<string:category>', methods=['POST'])
def swap_days(year, week, category):
    category = find_category(category)
    if not category:
        return jsonify({'status': 'error', 'message': 'Invalid category'}), 400

    data = request.get_json()
    if not data:
        return jsonify({'status': 'error', 'message': 'Invalid request body'}), 400


    source_index = data.get('source_index')
    dest_index = data.get('dest_index')

    try:
        source_index = int(source_index)
        dest_index = int(dest_index)
    except (ValueError, TypeError):
        return jsonify({'status': 'error', 'message': 'Invalid index format'}), 400

    if not (0 <= source_index < 7 and 0 <= dest_index < 7):
        return jsonify({'status': 'error', 'message': 'Invalid day index'}), 400

    if source_index == dest_index:
        return jsonify({'status': 'success', 'message': 'Source and destination are the same.'})

    # 1. Calculate the Actual Dates based on the Visual Week
    week_details = get_week_details(year, week)
    visual_start_date = week_details['start_date']
    
    source_date = visual_start_date + timedelta(days=source_index)
    dest_date = visual_start_date + timedelta(days=dest_index)

    # 2. Find the database records for these specific dates
    preferred_id = f"{year}-{week}"
    plan_a, list_a, idx_a = resolve_plan_reference(source_date, category, preferred_id=preferred_id)
    plan_b, list_b, idx_b = resolve_plan_reference(dest_date, category, preferred_id=preferred_id)

    if not plan_a or not plan_b:
        return jsonify({'status': 'error', 'message': 'Could not find plan data for one or both dates'}), 404

    try:
        # 3. Capture current states
        day_a_recipe = copy.deepcopy(list_a[idx_a].get('recipe'))
        day_a_locked = list_a[idx_a].get('locked', False)
        day_a_leftover = list_a[idx_a].get('has_leftover', False)
        
        day_b_recipe = copy.deepcopy(list_b[idx_b].get('recipe'))
        day_b_locked = list_b[idx_b].get('locked', False)
        day_b_leftover = list_b[idx_b].get('has_leftover', False)

        print(f"Swapping {source_date} (ID:{plan_a.id}, idx:{idx_a}) with {dest_date} (ID:{plan_b.id}, idx:{idx_b})")

        # 4. Perform the Swap
        list_a[idx_a]['recipe'] = day_b_recipe
        list_a[idx_a]['locked'] = day_b_locked
        list_a[idx_a]['has_leftover'] = day_b_leftover
        
        list_b[idx_b]['recipe'] = day_a_recipe
        list_b[idx_b]['locked'] = day_a_locked
        list_b[idx_b]['has_leftover'] = day_a_leftover

        # 5. Save Changes
        # Re-assign to be absolutely sure nested mutation is picked up
        plan_a.data['plans'][category] = list_a
        flag_modified(plan_a, "data")
        
        if plan_a != plan_b:
            plan_b.data['plans'][category] = list_b
            flag_modified(plan_b, "data")
            
        db.session.commit()
        print(f"Swap committed successfully.")
        
        if day_b_recipe and day_b_recipe.get('filename'):
            record_recipe_planned(day_b_recipe['filename'], source_date)
        if day_a_recipe and day_a_recipe.get('filename'):
            record_recipe_planned(day_a_recipe['filename'], dest_date)

        return jsonify({'status': 'success', 'message': 'Days swapped successfully'})

    except (KeyError, IndexError, AttributeError) as e:
        db.session.rollback()
        return jsonify({'status': 'error', 'message': f'Could not perform swap. Error: {e}'}), 500


@app.route('/refresh-day/<int:year>/<int:week>/<string:category>/<int:day_index>', methods=['POST'])
def refresh_day(year, week, category, day_index):
    if category not in get_category_list() or not (0 <= day_index < 7):
        abort(404)

    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")

    if not period_plan_data or category not in period_plan_data.data.get('plans', {}):
        return redirect(url_for('display_plan', year=year, week=week, category=category))

    current_plan = period_plan_data.data['plans'][category]
    
    # --- Save the "before" state for UNDO ---
    recipe_to_replace = current_plan[day_index]['recipe']
    if recipe_to_replace and recipe_to_replace.get('filename') != 'none':
        day_history_id = f"{year}-{week}-{category}-{day_index}"
        day_history_entry = db.session.get(DayHistory, day_history_id)
        if day_history_entry:
            day_history_entry.data['recipe'] = recipe_to_replace
            flag_modified(day_history_entry, "data")
        else:
            day_history_entry = DayHistory(
                id=day_history_id,
                data={
                    'year': year, 'week': week, 'category': category,
                    'day_index': day_index, 'recipe': recipe_to_replace
                }
            )
            db.session.add(day_history_entry)

    # --- New Refresh Logic ---
    recipes_in_plan = {day['recipe']['filename'] for day in current_plan if day.get('recipe') and day['recipe'].get('filename') != 'none'}
    all_category_recipes_map = {r['filename']: r for r in get_recipes_by_category(category)}

    refresh_history_id = f"{year}-{week}-{category}-{day_index}"
    refresh_history = db.session.get(RefreshHistory, refresh_history_id)
    seen_recipes = set(refresh_history.data['seen_filenames']) if refresh_history else set()

    # Determine available recipes (not in plan and not seen recently)
    available_filenames = set(all_category_recipes_map.keys()) - recipes_in_plan - seen_recipes
    
    # If we've run out of unseen recipes, reset the seen list for this day
    if not available_filenames:
        if refresh_history:
            db.session.delete(refresh_history)
        seen_recipes = set()
        available_filenames = set(all_category_recipes_map.keys()) - recipes_in_plan

    if available_filenames:
        new_recipe_filename = random.choice(list(available_filenames))
        new_recipe = all_category_recipes_map[new_recipe_filename]
        
        current_plan[day_index]['recipe'] = new_recipe
        current_plan[day_index]['locked'] = False
        current_plan[day_index]['has_leftover'] = False 
        flag_modified(period_plan_data, "data")

        # Update the seen history for this day
        seen_recipes.add(new_recipe_filename)
        if refresh_history:
            refresh_history.data['seen_filenames'] = list(seen_recipes)
            flag_modified(refresh_history, "data")
        else:
            refresh_history = RefreshHistory(
                id=refresh_history_id,
                data={
                    'year': year, 'week': week, 'category': category,
                    'day_index': day_index, 'seen_filenames': list(seen_recipes)
                }
            )
            db.session.add(refresh_history)
    else:
        flash(f"Could not find another unique recipe for {category}.", "error")

    db.session.commit()
    if available_filenames:
        target_date = get_week_details(year, week)['start_date'] + timedelta(days=day_index)
        record_recipe_planned(new_recipe_filename, target_date)
    return redirect(url_for('display_plan', year=year, week=week, category=category))

@app.route('/undo-refresh/<int:year>/<int:week>/<string:category>/<int:day_index>', methods=['POST'])
def undo_refresh(year, week, category, day_index):
    """Restores the last recipe for a given day from the day_history table."""
    history_entry = db.session.get(DayHistory, f"{year}-{week}-{category}-{day_index}")

    if history_entry:
        period_plan_data = db.session.get(MealPlan, f"{year}-{week}")
        
        if period_plan_data and category in period_plan_data.data.get('plans', {}):
            current_plan = period_plan_data.data['plans'][category]
            # Restore the recipe from history
            current_plan[day_index]['recipe'] = history_entry.data['recipe']
            current_plan[day_index]['has_leftover'] = False 
            flag_modified(period_plan_data, "data")
            
            # Remove the used history entry
            db.session.delete(history_entry)
            db.session.commit()
            flash("Last change for that day has been undone.", "success")
        else:
            flash("Could not find the current plan to restore to.", "error")
    else:
        flash("No undo history found for that day.", "error")

    return redirect(url_for('display_plan', year=year, week=week, category=category))


@app.route('/reset-day/<int:year>/<int:week>/<string:category>/<int:day_index>', methods=['POST'])
def reset_day(year, week, category, day_index):
    if category not in get_category_list() or not (0 <= day_index < 7):
        abort(404)

    try:
        week_details = get_week_details(year, week)
        target_date = week_details['start_date'] + timedelta(days=day_index)
    except Exception:
        return redirect(url_for('display_plan', year=year, week=week, category=category))

    plan, day_list, idx = get_mutable_plan_reference(target_date, category)

    if plan and day_list is not None:
        # Clear the recipe data
        day_list[idx]['recipe'] = {'filename': 'none', 'title': 'No Meal Assigned', 'image_url': None}
        day_list[idx]['locked'] = False
        day_list[idx]['has_leftover'] = False 
        
        flag_modified(plan, "data")
        db.session.commit()

    return redirect(url_for('display_plan', year=year, week=week, category=category))


# --- Side Dish Management for Meal Plans ---
@app.route('/api/plan/<int:year>/<int:week>/<string:category>/<int:day_index>/side-dish', methods=['POST'])
def add_side_dish_to_plan(year, week, category, day_index):
    """Add a side dish to a specific day's plan."""
    category = find_category(category)
    if not category or not (0 <= day_index < 7):
        return jsonify({'status': 'error', 'message': 'Invalid request'}), 400

    data = request.get_json()
    sd_filename = data.get('filename')
    if not sd_filename:
        return jsonify({'status': 'error', 'message': 'Missing side dish filename'}), 400

    # Resolve week details and target date
    try:
        week_details = get_week_details(year, week)
        target_date = week_details['start_date'] + timedelta(days=day_index)
    except Exception:
        return jsonify({'status': 'error', 'message': 'Date calculation failed'}), 500

    plan, day_list, idx = resolve_plan_reference(target_date, category)
    if not plan or day_list is None:
        return jsonify({'status': 'error', 'message': 'Plan not found'}), 404

    # Get side dish recipe data
    sd_data = get_recipe_data(sd_filename)
    if not sd_data:
        return jsonify({'status': 'error', 'message': 'Side dish recipe not found'}), 404

    # Initialize side_dishes list if not present
    if 'side_dishes' not in day_list[idx]:
        day_list[idx]['side_dishes'] = []

    # Check if already added
    existing = [sd for sd in day_list[idx]['side_dishes'] if sd.get('filename') == sd_filename]
    if existing:
        return jsonify({'status': 'error', 'message': 'Side dish already added'}), 400

    day_list[idx]['side_dishes'].append({
        'filename': sd_filename,
        'title': sd_data['title'],
        'image_url': sd_data.get('image_url')
    })

    flag_modified(plan, "data")
    db.session.commit()

    return jsonify({'status': 'success', 'side_dishes': day_list[idx]['side_dishes']})


@app.route('/api/plan/<int:year>/<int:week>/<string:category>/<int:day_index>/side-dish/<path:sd_filename>', methods=['DELETE'])
def remove_side_dish_from_plan(year, week, category, day_index, sd_filename):
    """Remove a side dish from a specific day's plan."""
    category = find_category(category)
    if not category or not (0 <= day_index < 7):
        return jsonify({'status': 'error', 'message': 'Invalid request'}), 400

    try:
        week_details = get_week_details(year, week)
        target_date = week_details['start_date'] + timedelta(days=day_index)
    except Exception:
        return jsonify({'status': 'error', 'message': 'Date calculation failed'}), 500

    plan, day_list, idx = resolve_plan_reference(target_date, category)
    if not plan or day_list is None:
        return jsonify({'status': 'error', 'message': 'Plan not found'}), 404

    side_dishes = day_list[idx].get('side_dishes', [])
    side_dishes = [sd for sd in side_dishes if sd.get('filename') != sd_filename]
    day_list[idx]['side_dishes'] = side_dishes

    flag_modified(plan, "data")
    db.session.commit()

    return jsonify({'status': 'success', 'side_dishes': side_dishes})


# --- Assign Recipe to Day API Routes ---
@app.route('/api/plan/week/<int:year>/<int:week>/<string:category>', methods=['GET'])
def get_plan_week_api(year, week, category):
    """JSON read of one week's plan for a category for the modal (read-only)."""
    category = find_category(category)
    if not category:
        return jsonify({'status': 'error', 'message': 'Invalid category'}), 404

    week_details = get_week_details(year, week)
    today_iso = datetime.now().date().isoformat()

    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")
    category_plan = None
    if period_plan_data and period_plan_data.data.get('start_date') == week_details['start_date'].strftime('%Y-%m-%d'):
        if period_plan_data.data.get('plans') and category in period_plan_data.data['plans']:
            category_plan = period_plan_data.data['plans'][category]

    days = []
    start_date = week_details['start_date']
    for i in range(7):
        current_day_date = start_date + timedelta(days=i)
        full_date_str = current_day_date.strftime('%Y-%m-%d')
        date_str = current_day_date.strftime('%B %d')
        day_name_str = current_day_date.strftime('%A')

        if category_plan and i < len(category_plan):
            day_data = category_plan[i]
        else:
            day_data = find_meal_for_date(current_day_date, category) or {}

        recipe = day_data.get('recipe')
        if not recipe or not isinstance(recipe, dict) or not recipe.get('filename') or recipe.get('filename') == 'none':
            recipe_normalized = None
        else:
            recipe_normalized = {
                'filename': recipe.get('filename'),
                'title': recipe.get('title'),
                'image_url': recipe.get('image_url')
            }

        days.append({
            'day_index': i,
            'day_name': day_name_str,
            'date': date_str,
            'full_date': full_date_str,
            'is_today': (full_date_str == today_iso),
            'recipe': recipe_normalized,
            'locked': bool(day_data.get('locked', False)),
            'has_leftover': bool(day_data.get('has_leftover', False)),
            'side_dishes': day_data.get('side_dishes', [])
        })

    return jsonify({
        'status': 'success',
        'week': {
            'year': year,
            'week': week,
            'display_str': week_details['display_str'],
            'is_current': week_details['is_current'],
            'prev_week': week_details['prev_week'],
            'next_week': week_details['next_week']
        },
        'days': days
    })


@app.route('/api/plan/assign', methods=['POST'])
def assign_recipe_to_day_api():
    """Assign a recipe to a specific day, creating a skeleton plan if needed."""
    data = request.get_json() or {}
    year = data.get('year')
    week = data.get('week')
    category_raw = data.get('category')
    day_index = data.get('day_index')
    filename = data.get('filename')
    mode = data.get('mode')

    category = find_category(category_raw) if category_raw else None
    if not category:
        return jsonify({'status': 'error', 'message': 'Invalid category'}), 404

    if (year is None or week is None or day_index is None or not (0 <= day_index < 7)
            or mode not in {'replace', 'side_dish'} or not filename):
        return jsonify({'status': 'error', 'message': 'Invalid request'}), 400

    week_details = get_week_details(year, week)
    target_date = week_details['start_date'] + timedelta(days=day_index)

    recipe_data = get_recipe_data(filename)
    if not recipe_data:
        return jsonify({'status': 'error', 'message': 'Recipe not found'}), 404

    plan, day_list, idx = resolve_plan_reference(target_date, category, preferred_id=f"{year}-{week}")
    if plan is None or day_list is None:
        start_str = week_details['start_date'].strftime('%Y-%m-%d')
        plan = db.session.get(MealPlan, f"{year}-{week}")
        if not plan:
            plan = MealPlan(id=f"{year}-{week}", data={'year': year, 'week': week, 'start_date': start_str, 'plans': {}})
            db.session.add(plan)
        if not plan.data.get('plans'):
            plan.data['plans'] = {}
        plan.data['start_date'] = start_str
        if category not in plan.data['plans']:
            plan.data['plans'][category] = [
                {
                    'date': (week_details['start_date'] + timedelta(days=i)).strftime('%B %d'),
                    'day_name': (week_details['start_date'] + timedelta(days=i)).strftime('%A'),
                    'full_date': (week_details['start_date'] + timedelta(days=i)).strftime('%Y-%m-%d'),
                    'recipe': None,
                    'locked': False,
                    'has_leftover': False
                }
                for i in range(7)
            ]
        flag_modified(plan, "data")
        db.session.commit()

        plan, day_list, idx = resolve_plan_reference(target_date, category, preferred_id=f"{year}-{week}")
        if plan is None or day_list is None:
            return jsonify({'status': 'error', 'message': 'Plan not found'}), 404

    if mode == 'replace':
        day_list[idx]['recipe'] = {
            'filename': filename,
            'title': recipe_data['title'],
            'image_url': recipe_data.get('image_url')
        }
        day_list[idx]['locked'] = True
        day_list[idx]['has_leftover'] = False
    elif mode == 'side_dish':
        if 'side_dishes' not in day_list[idx]:
            day_list[idx]['side_dishes'] = []
        existing = [sd for sd in day_list[idx]['side_dishes'] if sd.get('filename') == filename]
        if existing:
            return jsonify({'status': 'error', 'message': 'Side dish already added'}), 400
        day_list[idx]['side_dishes'].append({
            'filename': filename,
            'title': recipe_data['title'],
            'image_url': recipe_data.get('image_url')
        })

    flag_modified(plan, "data")
    db.session.commit()
    if mode == 'replace':
        record_recipe_planned(filename, target_date)
    check_and_notify_if_all_locked(year, week, category)

    return jsonify({'status': 'success'})


@app.route('/history/<int:year>/<int:week>/<string:category>')
def plan_history(year, week, category):
    category = find_category(category)
    if not category:
        abort(404)
    
    all_history = PlanHistory.query.all()
    filtered_history = [h for h in all_history if h.data.get('category') == category]
    filtered_history.sort(key=lambda h: h.data.get('timestamp', 0), reverse=True)
    return render_template('history.html', history=filtered_history, category=category, year=year, week=week)

# --- NEW ROUTE: Log a cooked recipe from the recipe detail page ---
@app.route('/log-cooked-recipe', methods=['POST'])
def log_cooked_recipe():
    data = request.get_json()
    if not data:
        return jsonify({'status': 'error', 'message': 'Invalid request'}), 400

    recipe_name = data.get('recipe_name')
    date_cooked = data.get('date_cooked')
    filename = data.get('filename')
    
    fridge_quantity = int(data.get('fridge_quantity', 0))
    fridge_shelf_life = int(data.get('fridge_shelf_life', 7))

    freezer_quantity = int(data.get('freezer_quantity', 0))
    freezer_shelf_life = int(data.get('freezer_shelf_life', 90))

    if not recipe_name or not date_cooked:
        return jsonify({'status': 'error', 'message': 'Recipe name and date are required.'}), 400

    try:
        all_leftovers = Leftover.query.all()
        # Add Fridge Entry
        if fridge_quantity > 0:
            existing_fridge = next((l for l in all_leftovers if l.data.get('recipe_name') == recipe_name and l.data.get('date_cooked') == date_cooked and not l.data.get('is_frozen') and not l.data.get('is_consumed')), None)
            
            if existing_fridge:
                existing_fridge.data['quantity'] = existing_fridge.data.get('quantity', 0) + fridge_quantity
                flag_modified(existing_fridge, "data")
            else:
                new_fridge_leftover = Leftover(data={
                    'recipe_name': recipe_name,
                    'date_cooked': date_cooked,
                    'original_filename': filename,
                    'is_consumed': False,
                    'shelf_life': fridge_shelf_life,
                    'is_frozen': False,
                    'quantity': fridge_quantity
                })
                db.session.add(new_fridge_leftover)
                
                # Trigger email notification
                enabled_emails = get_enabled_emails()
                if enabled_emails:
                    try:
                        base_url = request.url_root
                    except RuntimeError:
                        base_url = None
                    
                    threading.Thread(
                        target=email_utils.send_leftover_notification,
                        args=(new_fridge_leftover.data, "created", enabled_emails, base_url)
                    ).start()

        # Add Freezer Entry
        if freezer_quantity > 0:
            existing_freezer = next((l for l in all_leftovers if l.data.get('recipe_name') == recipe_name and l.data.get('date_cooked') == date_cooked and l.data.get('is_frozen') and not l.data.get('is_consumed')), None)

            if existing_freezer:
                existing_freezer.data['quantity'] = existing_freezer.data.get('quantity', 0) + freezer_quantity
                flag_modified(existing_freezer, "data")
            else:
                db.session.add(Leftover(data={
                    'recipe_name': recipe_name,
                    'date_cooked': date_cooked,
                    'original_filename': filename,
                    'is_consumed': False,
                    'shelf_life': freezer_shelf_life,
                    'is_frozen': True,
                    'quantity': freezer_quantity
                }))

        db.session.commit()
        if filename:
            record_recipe_planned(filename, datetime.strptime(date_cooked, '%Y-%m-%d').date())
        return jsonify({'status': 'success', 'message': 'Logged successfully.'})
    except Exception as e:
        db.session.rollback()
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/ai/draft/add', methods=['POST'])
def ai_draft_add():
    """Save a draft change request."""
    data = request.json
    filename = data.get('filename')
    prompt = data.get('prompt')
    section = data.get('section')

    if not filename or not prompt:
        return jsonify({'status': 'error', 'message': 'Missing filename or prompt'}), 400

    draft_id = str(uuid.uuid4())
    draft_data = {
        'filename': filename,
        'prompt': prompt,
        'section': section,
        'created_at': datetime.now().isoformat()
    }

    new_draft = AIDraft(id=draft_id, data=draft_data)
    db.session.add(new_draft)
    db.session.commit()
    return jsonify({'status': 'success', 'draft_id': draft_id})

@app.route('/api/ai/drafts/<path:filename>')
def ai_drafts_list(filename):
    """List all pending draft changes for a recipe."""
    all_drafts = AIDraft.query.all()
    recipe_drafts = [
        {'id': d.id, 'prompt': d.data.get('prompt'), 'section': d.data.get('section'), 'created_at': d.data.get('created_at')}
        for d in all_drafts if d.data.get('filename') == filename
    ]
    return jsonify(recipe_drafts)

@app.route('/api/ai/draft/delete/<draft_id>', methods=['POST'])
def ai_draft_delete(draft_id):
    """Delete a draft change."""
    draft = db.session.get(AIDraft, draft_id)
    if draft:
        db.session.delete(draft)
        db.session.commit()
    return jsonify({'status': 'success'})

@app.route('/api/ai/review/submit', methods=['POST'])
def ai_review_submit():
    """Convert all drafts for a recipe into a single AIJob."""
    data = request.json
    filename = data.get('filename')

    if not filename:
        return jsonify({'status': 'error', 'message': 'Missing filename'}), 400

    # Get all drafts
    all_drafts = AIDraft.query.all()
    recipe_drafts = [d for d in all_drafts if d.data.get('filename') == filename]

    if not recipe_drafts:
        return jsonify({'status': 'error', 'message': 'No drafts found for this recipe'}), 400

    recipe_row = db.session.get(Recipe, filename)
    if not recipe_row:
        return jsonify({'status': 'error', 'message': 'Recipe not found'}), 404

    # Reconstruct original content
    recipe_data = recipe_row.data
    post = frontmatter.Post(recipe_data['content_md'], **recipe_data['metadata'])
    original_content = frontmatter.dumps(post)

    changes = [{'section': d.data.get('section'), 'prompt': d.data.get('prompt')} for d in recipe_drafts]

    job_id = str(uuid.uuid4())
    job_data = {
        'filename': filename,
        'changes': changes,
        'status': 'pending',
        'created_at': datetime.now().isoformat(),
        'original_content': original_content
    }

    new_job = AIJob(id=job_id, data=job_data)
    db.session.add(new_job)

    # Delete drafts after submitting
    for d in recipe_drafts:
        db.session.delete(d)

    db.session.commit()
    return jsonify({'status': 'success', 'job_id': job_id})

@app.route('/api/ai/jobs/<path:filename>')
def ai_recipe_jobs(filename):
    """Get all AI jobs for a specific recipe."""
    all_jobs = AIJob.query.all()
    recipe_jobs = [
        {'id': j.id, 'status': j.data.get('status'), 'created_at': j.data.get('created_at'), 'error': j.data.get('error')}
        for j in all_jobs if j.data.get('filename') == filename
    ]
    # Sort by date
    recipe_jobs.sort(key=lambda x: x['created_at'], reverse=True)
    return jsonify(recipe_jobs)

@app.route('/api/ai/job/<job_id>')
def ai_job_status(job_id):
    """Get status and result of a specific job."""
    job = db.session.get(AIJob, job_id)
    if not job:
        return jsonify({'status': 'error', 'message': 'Job not found'}), 404

    # Add id to the returned data for convenience
    data = copy.deepcopy(job.data)
    data['id'] = job.id
    if data.get('filename'):
        data['recipe_full_url'] = get_recipe_full_url(data['filename'])
    return jsonify(data)

@app.route('/api/ai/latest-completed/<path:filename>')
def ai_latest_completed(filename):
    """Get the latest completed AI job for a recipe."""
    all_jobs = AIJob.query.all()
    recipe_jobs = [j for j in all_jobs if j.data.get('filename') == filename and j.data.get('status') == 'completed']
    if not recipe_jobs:
        return jsonify({'status': 'none'})

    # Sort by created_at descending
    recipe_jobs.sort(key=lambda j: j.data.get('created_at', ''), reverse=True)
    job = recipe_jobs[0]

    data = copy.deepcopy(job.data)
    data['id'] = job.id
    data['recipe_full_url'] = get_recipe_full_url(filename)
    return jsonify(data)

@app.route('/api/ai/apply/<job_id>', methods=['POST'])
def ai_apply_change(job_id):
    """Permanently apply the AI-generated changes."""
    job = db.session.get(AIJob, job_id)
    if not job or job.data.get('status') != 'completed':
        return jsonify({'status': 'error', 'message': 'Job not found or not completed'}), 404

    filename = job.data.get('filename')
    updated_content_raw = job.data.get('result')

    recipe_row = db.session.get(Recipe, filename)
    if not recipe_row:
        return jsonify({'status': 'error', 'message': 'Recipe not found'}), 404

    try:
        # Parse the new content
        post = frontmatter.loads(updated_content_raw)

        # Update metadata if changed by AI (though we asked it to maintain it)
        metadata = post.metadata
        content_md = post.content

        # Sync images logic (reuse existing download_recipe_images)
        updated_content_with_images, first_local_url = download_recipe_images(content_md)
        image_url = first_local_url or metadata.get('images', {}).get('main') or recipe_row.data.get('image_url')

        recipe_data = {
            'filename': filename,
            'title': metadata.get('title', recipe_row.data.get('title')),
            'image_url': image_url,
            'metadata': metadata,
            'content_md': updated_content_with_images,
            'labels': metadata.get('labels', recipe_row.data.get('labels', [])),
            'side_dishes': metadata.get('side_dishes', recipe_row.data.get('side_dishes', [])),
            'categories': recipe_row.data.get('categories', [])
        }

        # Consistent labels
        if isinstance(recipe_data['labels'], str):
            recipe_data['labels'] = [l.strip() for l in recipe_data['labels'].split(',') if l.strip()]

        recipe_row.data = recipe_data
        flag_modified(recipe_row, "data")

        # Reconstruct final markdown with local image URLs for disk sync
        final_post = frontmatter.Post(updated_content_with_images, **metadata)
        final_markdown = frontmatter.dumps(final_post)

        # Save to disk
        file_path = os.path.join(RECIPES_DIR, filename)
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(final_markdown)

        # Delete the job after applying
        db.session.delete(job)
        db.session.commit()

        return jsonify({'status': 'success', 'message': 'Change applied successfully'})

    except Exception as e:
        db.session.rollback()
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/ai/discard/<job_id>', methods=['POST'])
def ai_discard_job(job_id):
    """Discard an AI job."""
    job = db.session.get(AIJob, job_id)
    if not job:
        return jsonify({'status': 'error', 'message': 'Job not found'}), 404

    db.session.delete(job)
    db.session.commit()
    return jsonify({'status': 'success'})

@app.route('/api/render-markdown', methods=['POST'])
def api_render_markdown():
    """Utility to render markdown for comparison UI."""
    data = request.json
    content = data.get('content', '')
    return jsonify({'html': render_markdown(content)})

@app.route('/api/ai/chat', methods=['POST'])
def ai_chat():
    """Handle chat requests about a specific recipe."""
    data = request.json
    filename = data.get('filename')
    question = data.get('question')
    history = data.get('history', []) # list of {role, content}

    if not filename or not question:
        return jsonify({'error': 'Missing filename or question'}), 400

    recipe_row = db.session.get(Recipe, filename)
    if not recipe_row:
        return jsonify({'error': 'Recipe not found'}), 404

    # Construct context from recipe content
    recipe_data = recipe_row.data
    context = (
        f"You are a culinary expert. Answer questions about the following recipe:\n\n"
        f"Title: {recipe_data.get('title')}\n"
        f"Content:\n{recipe_data.get('content_md')}\n\n"
        "Keep your answers concise and focused on the recipe."
    )

    messages = [{"role": "system", "content": context}]
    messages.extend(history)
    messages.append({"role": "user", "content": question})

    try:
        ollama_url = os.environ.get("OLLAMA_URL", "http://localhost:11434") + "/api/chat"
        payload = {
            "model": os.environ.get("OLLAMA_MODEL", "gemma4:e4b"),
            "messages": messages,
            "stream": False
        }

        response = requests.post(ollama_url, json=payload, timeout=60)
        response.raise_for_status()
        result = response.json()

        answer = result['message']['content'].strip()
        # Render markdown to HTML for the chat UI
        answer_html = render_markdown(answer)

        return jsonify({
            'answer': answer,
            'answer_html': answer_html
        })

    except Exception as e:
        return jsonify({'error': f"AI service error: {str(e)}"}), 502

@app.route('/consume-leftover/<int:item_id>', methods=['POST'])
def consume_leftover(item_id):
    item = db.session.get(Leftover, item_id)
    if not item:
        return jsonify({'status': 'error', 'message': 'Item not found'}), 404
    
    try:
        data = request.get_json() or {}
        consume_all = data.get('consume_all', False)
        quantity = item.data.get('quantity', 1)

        if consume_all or quantity <= 1:
            item.data['is_consumed'] = True
            item.data['quantity'] = 0
            message = "Item removed."
        else:
            item.data['quantity'] = quantity - 1
            message = "One serving consumed."
            
        flag_modified(item, "data")
        db.session.commit()
        return jsonify({
            'status': 'success', 
            'message': message, 
            'quantity': item.data['quantity'], 
            'is_consumed': item.data['is_consumed']
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/fridge/tv')
def view_fridge_tv():
    all_leftovers = Leftover.query.all()
    fridge_items_raw = [l for l in all_leftovers if not l.data.get('is_consumed') and not l.data.get('is_frozen')]
    fridge_items_raw.sort(key=lambda l: l.data.get('date_cooked', ''))
    
    fridge_items = []
    now = datetime.now().date()

    for item in fridge_items_raw:
        try:
            image_url = None
            category = "Other"
            if item.data.get('original_filename'):
                recipe_data = get_recipe_data(item.data['original_filename'])
                if recipe_data:
                    image_url = get_asset_full_url(recipe_data.get('image_url'))
                    category = recipe_data.get('metadata', {}).get('course', 'Other').title()

            cooked_date = datetime.strptime(item.data['date_cooked'], '%Y-%m-%d').date()
            days_old = (now - cooked_date).days
            
            shelf_life = item.data.get('shelf_life', 7)
            days_remaining = shelf_life - days_old
            
            status = "Fresh"
            status_class = "fresh"
            
            if days_old > (shelf_life - 3) and days_old <= shelf_life: 
                status = "Eat Soon"
                status_class = "eat-soon"
            if days_old > shelf_life: 
                status = "Expired"
                status_class = "expired"

            fridge_items.append({
                'name': item.data['recipe_name'],
                'age': days_old,
                'days_remaining': days_remaining,
                'status': status,
                'status_class': status_class,
                'date': cooked_date.strftime('%b %d'),
                'image_url': image_url,
                'category': category
            })
        except Exception as e:
            print(f"Error processing item {item.id}: {e}")
            
    return render_template('fridge_tv.html', items=fridge_items)

@app.route('/fridge', methods=['GET'])
def view_fridge():
    all_leftovers = Leftover.query.all()
    fridge_items_raw = [l for l in all_leftovers if not l.data.get('is_consumed') and not l.data.get('is_frozen')]
    fridge_items_raw.sort(key=lambda l: l.data.get('date_cooked', ''))
    
    fridge_items = []
    now = datetime.now().date()

    for item in fridge_items_raw:
        try:
            image_url = None
            if item.data.get('original_filename'):
                recipe_data = get_recipe_data(item.data['original_filename'])
                if recipe_data:
                    image_url = get_asset_full_url(recipe_data.get('image_url'))

            cooked_date = datetime.strptime(item.data['date_cooked'], '%Y-%m-%d').date()
            days_old = (now - cooked_date).days
            
            shelf_life = item.data.get('shelf_life', 7)
            days_remaining = shelf_life - days_old
            
            status = "Fresh"
            if days_old > (shelf_life - 3) and days_old <= shelf_life: status = "Eat Soon"
            if days_old > shelf_life: status = "Expired"

            fridge_items.append({
                'id': item.id,
                'name': item.data['recipe_name'],
                'age': days_old,
                'days_remaining': days_remaining,
                'status': status,
                'date': item.data['date_cooked'],
                'filename': item.data.get('original_filename'),
                'image_url': image_url,
                'quantity': item.data.get('quantity', 1),
                'shelf_life': shelf_life,
                'recipe_full_url': get_recipe_full_url(item.data.get('original_filename'))
            })
        except Exception as e:
            print(f"Error processing item {item.id}: {e}")
    
    return render_template('fridge.html', items=fridge_items)

@app.route('/snacks', methods=['GET'])
def view_snacks():
    all_snacks = Snack.query.all()
    snack_items_raw = [s for s in all_snacks if not s.data.get('is_consumed')]
    snack_items_raw.sort(key=lambda s: s.data.get('date_added', ''), reverse=True)
    
    snack_items = []
    for item in snack_items_raw:
        date_added_str = item.data.get('date_added', datetime.now().strftime('%Y-%m-%d'))
        date_added = datetime.strptime(date_added_str, '%Y-%m-%d').date()
        days_open = (datetime.now().date() - date_added).days

        # Resolve image from linked recipe
        image_url = None
        linked_filename = item.data.get('filename')
        if linked_filename:
            recipe_data = get_recipe_data(linked_filename)
            if recipe_data:
                image_url = recipe_data.get('image_url')

        snack_items.append({
            'id': item.id,
            'name': item.data.get('name', 'Unknown Snack'),
            'quantity': item.data.get('quantity', 0),
            'date_added': date_added_str,
            'days_open': days_open,
            'shelf_life': item.data.get('shelf_life', 30),
            'days_remaining': item.data.get('shelf_life', 30) - days_open,
            'filename': linked_filename,
            'image_url': image_url,
        })

    return render_template('snacks.html', items=snack_items)

@app.route('/api/snacks', methods=['POST'])
def add_snack():
    data = request.json
    name = data.get('name')
    quantity = int(data.get('quantity', 1))
    date_added = data.get('date_added', datetime.now().strftime('%Y-%m-%d'))
    shelf_life = int(data.get('shelf_life', 30))
    
    if not name:
        return jsonify({'status': 'error', 'message': 'Snack name is required'}), 400
        
    new_snack = Snack(data={
        'name': name,
        'quantity': quantity,
        'date_added': date_added,
        'shelf_life': shelf_life,
        'is_consumed': False
    })
    db.session.add(new_snack)
    db.session.commit()
    return jsonify({'status': 'success', 'message': 'Snack added!', 'id': new_snack.id})

@app.route('/api/snacks/log-recipe', methods=['POST'])
def log_recipe_as_snack():
    data = request.json
    filename = data.get('filename')
    recipe_name = data.get('recipe_name')
    quantity = data.get('quantity', 1)
    date_added = data.get('date_added', datetime.now().strftime('%Y-%m-%d'))
    shelf_life = data.get('shelf_life', 30)

    if not recipe_name:
        return jsonify({'status': 'error', 'message': 'Missing recipe name'}), 400

    new_snack = Snack(data={
        'name': recipe_name,
        'filename': filename,
        'quantity': int(quantity),
        'date_added': date_added,
        'shelf_life': int(shelf_life),
        'is_consumed': False
    })
    db.session.add(new_snack)
    db.session.commit()
    return jsonify({'status': 'success', 'message': 'Added to snacks!'})

@app.route('/api/snacks/<int:snack_id>/consume', methods=['POST'])
def consume_snack(snack_id):
    snack = db.session.get(Snack, snack_id)
    if not snack:
        return jsonify({'status': 'error', 'message': 'Snack not found'}), 404
        
    data = request.json
    consume_all = data.get('consume_all', False)
    
    if consume_all:
        snack.data['quantity'] = 0
        snack.data['is_consumed'] = True
    else:
        snack.data['quantity'] = max(0, snack.data.get('quantity', 0) - 1)
        if snack.data['quantity'] == 0:
            snack.data['is_consumed'] = True
            
    flag_modified(snack, "data")
    db.session.commit()
    return jsonify({
        'status': 'success', 
        'quantity': snack.data['quantity'], 
        'is_consumed': snack.data['is_consumed']
    })

@app.route('/api/snacks/<int:snack_id>', methods=['POST'])
def update_snack(snack_id):
    snack = db.session.get(Snack, snack_id)
    if not snack:
        return jsonify({'status': 'error', 'message': 'Snack not found'}), 404
        
    data = request.json
    snack.data['name'] = data.get('name', snack.data.get('name'))
    snack.data['quantity'] = int(data.get('quantity', snack.data.get('quantity')))
    snack.data['date_added'] = data.get('date_added', snack.data.get('date_added'))
    snack.data['shelf_life'] = int(data.get('shelf_life', snack.data.get('shelf_life', 30)))
    
    if snack.data['quantity'] > 0:
        snack.data['is_consumed'] = False
    else:
        snack.data['is_consumed'] = True
        
    flag_modified(snack, "data")
    db.session.commit()
    return jsonify({'status': 'success', 'message': 'Snack updated!'})

@app.route('/freezer', methods=['GET'])
def view_freezer():
    all_leftovers = Leftover.query.all()
    freezer_items_raw = [l for l in all_leftovers if not l.data.get('is_consumed') and l.data.get('is_frozen')]
    freezer_items_raw.sort(key=lambda l: l.data.get('date_cooked', ''), reverse=True)
    
    freezer_items = []
    
    for item in freezer_items_raw:
        try:
            image_url = None
            if item.data.get('original_filename'):
                recipe_data = get_recipe_data(item.data['original_filename'])
                if recipe_data:
                    image_url = get_asset_full_url(recipe_data.get('image_url'))

            freezer_items.append({
                'id': item.id,
                'name': item.data['recipe_name'],
                'date': item.data['date_cooked'],
                'filename': item.data.get('original_filename'),
                'image_url': image_url,
                'quantity': item.data.get('quantity', 1),
                'shelf_life': item.data.get('shelf_life', 90)
            })
        except Exception as e:
            print(f"Error processing item {item.id}: {e}")
            
    return render_template('freezer.html', items=freezer_items)

@app.route('/thaw-leftover/<int:item_id>', methods=['POST'])
def thaw_leftover(item_id):
    item = db.session.get(Leftover, item_id)
    if not item:
        return jsonify({'status': 'error', 'message': 'Item not found'}), 404
    
    try:
        item.data['is_frozen'] = False
        item.data['date_cooked'] = datetime.now().strftime('%Y-%m-%d')
        item.data['shelf_life'] = 7
        flag_modified(item, "data")
        db.session.commit()
        return jsonify({'status': 'success', 'message': 'Item thawed and moved to fridge!'})
    except Exception as e:
        db.session.rollback()
        return jsonify({'status': 'error', 'message': str(e)}), 500

# ... (rest of existing app.py code)



@app.route('/restore-plan/<int:year>/<int:week>/<string:category>/<int:doc_id>', methods=['POST'])
def restore_plan(year, week, category, doc_id):
    if category not in get_category_list():
        abort(404)

    historical_entry = db.session.get(PlanHistory, doc_id)

    if not historical_entry:
        flash("History entry not found.", "error")
        return redirect(url_for('plan_history', year=year, week=week, category=category))

    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")

    start_date = get_week_details(year, week)['start_date']
    restored_plan = historical_entry.data['plan']

    for i, day in enumerate(restored_plan):
        current_date = start_date + timedelta(days=i)
        day['full_date'] = current_date.strftime('%Y-%m-%d')
        day['date'] = current_date.strftime('%B % d')
        day['day_name'] = (start_date + timedelta(days=i)).strftime('%A')
        day['has_leftover'] = False

    if not period_plan_data:
        period_plan_data = MealPlan(
            id=f"{year}-{week}",
            data={
                'year': year,
                'week': week,
                'start_date': start_date.strftime('%Y-%m-%d'),
                'plans': {}
            }
        )
        db.session.add(period_plan_data)
    
    if not period_plan_data.data.get('plans'):
        period_plan_data.data['plans'] = {}

    period_plan_data.data['plans'][category] = restored_plan
    flag_modified(period_plan_data, "data")
    db.session.commit()
    
    timestamp = historical_entry.data.get('timestamp', 0)
    flash(f"Plan from {datetime.fromtimestamp(timestamp).strftime('%Y-%m-%d')} has been restored.", "success")
    return redirect(url_for('display_plan', year=year, week=week, category=category))

@app.route('/export-week-plan/<int:year>/<int:week>')
def export_week_plan(year, week):
    """Exports the meal plan for a specific week as a JSON file."""
    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")
    if not period_plan_data:
        flash("No plan found for this week to export.", "error")
        return redirect(request.referrer or url_for('index'))

    export_data = period_plan_data.data

    return Response(
        json.dumps(export_data, indent=4),
        mimetype='application/json',
        headers={'Content-Disposition': f'attachment;filename=meal_plan_{year}_week_{week}.json'}
    )

@app.route('/import-week-plan/<int:year>/<int:week>', methods=['POST'])
def import_week_plan(year, week):
    """Imports a meal plan for a specific week from a JSON file."""
    if 'plan_file' not in request.files:
        flash('No file part in the request.', 'error')
        return redirect(request.referrer or url_for('index'))
    
    file = request.files['plan_file']
    if file.filename == '':
        flash('No selected file.', 'error')
        return redirect(request.referrer or url_for('index'))

    if file and file.filename.endswith('.json'):
        try:
            data = json.load(file)
            if 'plans' not in data:
                flash('Invalid JSON format: missing plans.', 'error')
                return redirect(request.referrer or url_for('index'))

            plan_id = f"{year}-{week}"
            period_plan_data = db.session.get(MealPlan, plan_id)
            
            week_details = get_week_details(year, week)
            start_date_str = week_details['start_date'].strftime('%Y-%m-%d')

            if not period_plan_data:
                period_plan_data = MealPlan(
                    id=plan_id,
                    data={
                        'year': year,
                        'week': week,
                        'start_date': start_date_str,
                        'plans': data['plans']
                    }
                )
                db.session.add(period_plan_data)
            else:
                period_plan_data.data['plans'] = data['plans']
                period_plan_data.data['start_date'] = start_date_str
                flag_modified(period_plan_data, "data")
            
            db.session.commit()
            flash(f"Meal plan for year {year} week {week} imported successfully!", "success")
        except Exception as e:
            db.session.rollback()
            flash(f"Error importing plan: {str(e)}", "error")
    else:
        flash('Invalid file type. Please upload a .json file.', 'error')

    return redirect(request.referrer or url_for('index'))
@app.route('/settings/export-fridge')
def export_fridge():
    """Exports the fridge leftovers as a JSON file."""
    all_leftovers = Leftover.query.all()
    fridge_items = [l for l in all_leftovers if not l.data.get('is_frozen') and not l.data.get('is_consumed')]
    
    export_data = [{
        'recipe_name': l.data['recipe_name'],
        'date_cooked': l.data['date_cooked'],
        'original_filename': l.data.get('original_filename'),
        'shelf_life': l.data.get('shelf_life', 7),
        'quantity': l.data.get('quantity', 1)
    } for l in fridge_items]

    return Response(
        json.dumps(export_data, indent=4),
        mimetype='application/json',
        headers={'Content-Disposition': f'attachment;filename=fridge_inventory_{datetime.now().strftime("%Y-%m-%d")}.json'}
    )

@app.route('/settings/import-fridge', methods=['POST'])
def import_fridge():
    """Imports fridge leftovers from a JSON file."""
    if 'fridge_file' not in request.files:
        flash('No file part in the request.', 'error')
        return redirect(url_for('view_fridge'))
    
    file = request.files['fridge_file']
    if file.filename == '':
        flash('No selected file.', 'error')
        return redirect(url_for('view_fridge'))

    if file and file.filename.endswith('.json'):
        try:
            data = json.load(file)
            for item in data:
                db.session.add(Leftover(data={
                    'recipe_name': item['recipe_name'],
                    'date_cooked': item['date_cooked'],
                    'original_filename': item.get('original_filename'),
                    'shelf_life': item.get('shelf_life', 7),
                    'quantity': item.get('quantity', 1),
                    'is_frozen': False,
                    'is_consumed': False
                }))
            db.session.commit()
            flash('Fridge inventory imported successfully!', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Error importing fridge inventory: {str(e)}', 'error')
    else:
        flash('Invalid file type. Please upload a .json file.', 'error')

    return redirect(url_for('view_fridge'))

@app.route('/settings/export-freezer')
def export_freezer():
    """Exports the freezer leftovers as a JSON file."""
    all_leftovers = Leftover.query.all()
    freezer_items = [l for l in all_leftovers if l.data.get('is_frozen') and not l.data.get('is_consumed')]
    
    export_data = [{
        'recipe_name': l.data['recipe_name'],
        'date_cooked': l.data['date_cooked'],
        'original_filename': l.data.get('original_filename'),
        'shelf_life': l.data.get('shelf_life', 7),
        'quantity': l.data.get('quantity', 1)
    } for l in freezer_items]

    return Response(
        json.dumps(export_data, indent=4),
        mimetype='application/json',
        headers={'Content-Disposition': f'attachment;filename=freezer_inventory_{datetime.now().strftime("%Y-%m-%d")}.json'}
    )

@app.route('/settings/import-freezer', methods=['POST'])
def import_freezer():
    """Imports freezer leftovers from a JSON file."""
    if 'freezer_file' not in request.files:
        flash('No file part in the request.', 'error')
        return redirect(url_for('view_freezer'))
    
    file = request.files['freezer_file']
    if file.filename == '':
        flash('No selected file.', 'error')
        return redirect(url_for('view_freezer'))

    if file and file.filename.endswith('.json'):
        try:
            data = json.load(file)
            if not isinstance(data, list):
                flash('Invalid JSON format: expected a list of items.', 'error')
                return redirect(url_for('view_freezer'))

            for item in data:
                 # Basic validation
                if not all(k in item for k in ('recipe_name', 'date_cooked')):
                    continue

                new_leftover = Leftover(data={
                    'recipe_name': item['recipe_name'],
                    'date_cooked': item['date_cooked'],
                    'original_filename': item.get('original_filename'),
                    'shelf_life': item.get('shelf_life', 7),
                    'quantity': item.get('quantity', 1),
                    'is_frozen': True,
                    'is_consumed': False
                })
                db.session.add(new_leftover)
            
            db.session.commit()
            flash(f"Freezer inventory imported successfully!", "success")
        except Exception as e:
            db.session.rollback()
            flash(f"Error importing freezer data: {str(e)}", "error")
    else:
        flash('Invalid file type. Please upload a .json file.', 'error')

    return redirect(url_for('view_freezer'))

@app.route('/api/recipe/<path:filename>/share-email', methods=['POST'])
def api_share_recipe_email(filename):
    data = request.json
    recipients = data.get('emails', [])
    
    if isinstance(recipients, str):
        recipients = [e.strip() for e in recipients.split(',') if e.strip()]
    
    if not recipients:
        return jsonify({'status': 'error', 'message': 'No recipients specified.'}), 400
        
    recipe_data = get_recipe_data(filename)
    if not recipe_data:
        return jsonify({'status': 'error', 'message': 'Recipe not found.'}), 404
        
    base_url = request.url_root
    success, message = email_utils.send_recipe_share_email(recipe_data, recipients, base_url=base_url)
    if success:
        return jsonify({'status': 'success', 'message': message})
    else:
        return jsonify({'status': 'error', 'message': message}), 500

MINIO_UPLOADER_URL = os.environ.get("MINIO_UPLOADER_URL", "http://localhost:11461") + "/upload"
MINIO_UPLOADER_BUCKET = "wiki"


def sanitize_pdf_html_img(match):
    src = match.group(1)
    if src.startswith('http://') or src.startswith('https://'):
        return match.group(0)
    elif src.startswith('/assets/'):
        asset_filename = src.replace('/assets/', '')
        abs_image_path = os.path.abspath(os.path.join(ASSETS_DIR, asset_filename))
        if os.path.exists(abs_image_path):
            new_src = "file://" + abs_image_path
            return match.group(0).replace(src, new_src)
        else:
            return ""
    else:
        return ""


def build_recipe_pdf_html(recipe_data):
    title = recipe_data.get('title', 'Recipe')
    content_md = recipe_data.get('content_md', '')
    content_html = render_markdown(content_md)
    content_html = re.sub(r'<img[^>]*src=["\']([^"\']*)["\'][^>]*>', sanitize_pdf_html_img, content_html)
    image_url = recipe_data.get('image_url', '')
    if image_url:
        print(f"Original image_url: {image_url}")
        if not image_url.startswith('http'):
            # Check if it's an /assets/ path
            if image_url.startswith('/assets/'):
                asset_filename = image_url.replace('/assets/', '')
                abs_image_path = os.path.abspath(os.path.join(ASSETS_DIR, asset_filename))
                if os.path.exists(abs_image_path):
                    image_url = "file://" + abs_image_path
                    print(f"Resolved to local path: {image_url}")
            else:
                base_url = os.environ.get('BASE_URL') or request.url_root.rstrip('/')
                if image_url.startswith('/'):
                    image_url = f"{base_url}{image_url}"
                else:
                    image_url = f"{base_url}/{image_url}"
                print(f"Resolved to HTTP path: {image_url}")

    # Simple CSS for PDF
    pdf_css = """
    @page { margin: 1cm; }
    body { font-family: 'Segoe UI', Helvetica, Arial, sans-serif; color: #1e293b; line-height: 1.6; padding: 20px; }
    .header { text-align: center; margin-bottom: 30px; border-bottom: 2px solid #e2e8f0; padding-bottom: 20px; }
    h1 { color: #0f172a; margin: 0; font-size: 28px; }
    .cover-image { width: 100%; height: 250px; object-fit: cover; border-radius: 12px; margin-bottom: 30px; display: block; margin-left: auto; margin-right: auto; }
    .content { font-size: 14px; }
    pre { background: #f1f5f9; padding: 15px; border-radius: 8px; font-family: monospace; white-space: pre-wrap; }
    table { width: 100%; border-collapse: collapse; margin: 20px 0; }
    th, td { border: 1px solid #e2e8f0; padding: 12px; text-align: left; }
    th { background: #f8fafc; }
    img { max-width: 100%; height: auto; border-radius: 8px; }
    """
    
    # Build full HTML
    html_src = f"""
    <html>
    <head>
        <meta charset="UTF-8">
        <style>{pdf_css}</style>
    </head>
    <body>
        <div class="header">
            <h1>{title}</h1>
        </div>
        {f'<img src="{image_url}" class="cover-image">' if image_url else ''}
        <div class="content">
            {content_html}
        </div>
    </body>
    </html>
    """
    return html_src


def generate_recipe_pdf_bytes(filename):
    recipe_data = get_recipe_data(filename)
    if not recipe_data:
        return None

    html_src = build_recipe_pdf_html(recipe_data)

    options = {
        'page-size': 'A4',
        'margin-top': '0.75in',
        'margin-right': '0.75in',
        'margin-bottom': '0.75in',
        'margin-left': '0.75in',
        'encoding': "UTF-8",
        'no-outline': None,
        'quiet': '',
        'enable-local-file-access': '',
        'load-error-handling': 'ignore'
    }

    wk_path = shutil.which('wkhtmltopdf')
    config = pdfkit.configuration(wkhtmltopdf=wk_path) if wk_path else None

    print(f"Generating PDF for {filename} using {wk_path or 'default path'}...")
    pdf = pdfkit.from_string(html_src, False, options=options, configuration=config)
    return pdf


@app.route('/recipe/<path:filename>/pdf')
def recipe_pdf(filename):
    recipe_data = get_recipe_data(filename)
    if not recipe_data:
        abort(404)
        
    try:
        pdf = generate_recipe_pdf_bytes(filename)
        if not pdf:
            abort(404)

        from flask import make_response
        response = make_response(pdf)
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'attachment; filename="{filename.replace(".md", "")}.pdf"'
        
        return response
    except Exception as e:
        import traceback
        print(f"Error generating PDF: {e}")
        print(traceback.format_exc())
        flash(f"Error generating PDF: {str(e)}", "error")
        return redirect(url_for('recipe_detail', filename=filename))


@app.route('/api/recipe/<path:filename>/share-link', methods=['POST'])
def recipe_share_link(filename):
    recipe_data = get_recipe_data(filename)
    if not recipe_data:
        return jsonify({'status': 'error', 'message': 'Recipe not found.'}), 404

    try:
        pdf_bytes = generate_recipe_pdf_bytes(filename)
        if not pdf_bytes:
            return jsonify({'status': 'error', 'message': 'Recipe not found.'}), 404

        base_name = filename[:-3] if filename.endswith('.md') else filename
        safe_name = (secure_filename(base_name) or "recipe") + ".pdf"

        res = requests.post(
            MINIO_UPLOADER_URL,
            data={"bucket_name": MINIO_UPLOADER_BUCKET},
            files={"file": (safe_name, pdf_bytes, "application/pdf")},
            timeout=60
        )

        if res.status_code == 200:
            res_json = res.json()
            if 'url' in res_json:
                url = res_json['url']
                row = db.session.get(Recipe, filename)
                if row is None:
                    row = Recipe(id=filename, data=get_recipe_data(filename) or {})
                    db.session.add(row)
                row.data['share_link'] = {
                    'url': url,
                    'generated_at': datetime.now().isoformat()
                }
                flag_modified(row, 'data')
                db.session.commit()

                return jsonify({
                    'status': 'success',
                    'message': 'Shareable link generated.',
                    'url': url
                })

        print(f"Uploader returned status {res.status_code}: {res.text}")
        return jsonify({'status': 'error', 'message': 'Failed to upload PDF.'}), 500
    except Exception as e:
        import traceback
        print(f"Error in recipe_share_link: {e}")
        print(traceback.format_exc())
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/recipe/<path:filename>/share-link', methods=['GET'])
def get_recipe_share_link(filename):
    recipe_data = get_recipe_data(filename)
    if not recipe_data:
        return jsonify({'status': 'error', 'message': 'Recipe not found.'}), 404

    share_link = recipe_data.get('share_link')
    if not share_link or not isinstance(share_link, dict) or not share_link.get('url'):
        return jsonify({'status': 'success', 'has_link': False})

    url = share_link.get('url')
    generated_at = share_link.get('generated_at')
    valid = False

    try:
        res = requests.head(url, timeout=6, allow_redirects=True)
        if res.status_code == 405:
            with requests.get(url, stream=True, timeout=6, allow_redirects=True) as get_res:
                valid = get_res.ok
        else:
            valid = res.ok
    except Exception as e:
        print(f"Validation error for share link ({filename}): {e}")
        valid = False

    return jsonify({
        'status': 'success',
        'has_link': True,
        'url': url,
        'generated_at': generated_at,
        'valid': valid
    })



@app.route('/recipe/<path:filename>')
@app.route('/recipe/<path:filename>/<int:year>/<int:week>/<string:category>')
def recipe_detail(filename, year=None, week=None, category=None):
    recipe_data = get_recipe_data(filename)
    if not recipe_data:
        abort(404)

    recipe_metadata = recipe_data.get('metadata', {})
    recipe_md_body = recipe_data.get('content_md', '')

    # Render markdown body to HTML
    recipe_html_content = render_markdown(recipe_md_body)
        
    # Resolve side dishes if they exist
    resolved_side_dishes = []
    for sd_filename in recipe_data.get('side_dishes', []):
        sd_data = get_recipe_data(sd_filename)
        if sd_data:
            resolved_side_dishes.append(sd_data)

    # Fetch comments for recipe
    recipe_comments = []
    all_rc = RecipeComment.query.all()
    matched = [rc for rc in all_rc if rc.data.get('filename') == filename]
    matched.sort(key=lambda x: x.data.get('created_at', ''), reverse=True)  # newest first
    recipe_comments = [
        {
            'id': rc.id,
            'text': rc.data.get('text', ''),
            'created_ts': rc.data.get('created_at'),
            'created_display': format_comment_time(rc.data.get('created_at')),
            'created_relative': format_relative_time(rc.data.get('created_at')),
            'updated_ts': rc.data.get('updated_at'),
            'updated_display': format_comment_time(rc.data.get('updated_at')) if rc.data.get('updated_at') else None,
            'updated_relative': format_relative_time(rc.data.get('updated_at')) if rc.data.get('updated_at') else None,
        }
        for rc in matched
    ]

    return render_template('recipe.html',
                           title=recipe_data['title'],
                           recipe=recipe_metadata,
                           recipe_html=recipe_html_content,
                           filename=filename,
                           category=category,
                           year=year,
                           week=week,
                           labels=recipe_data.get('labels', []),
                           categories=recipe_data.get('categories', []),
                           all_labels=get_all_labels(),
                           side_dishes=resolved_side_dishes,
                           notification_recipients=get_notification_recipients(),
                           recipe_comments=recipe_comments)


# --- NEW ROUTE: Update Leftover Item ---
@app.route('/update-leftover/<int:item_id>', methods=['POST'])
def update_leftover(item_id):
    item = db.get_or_404(Leftover, item_id)
    data = request.json
    
    try:
        if 'quantity' in data:
            item.data['quantity'] = int(data['quantity'])
            
        if 'date_cooked' in data:
            item.data['date_cooked'] = data['date_cooked']
            
        if 'shelf_life' in data:
            item.data['shelf_life'] = int(data['shelf_life'])
            
        if 'is_frozen' in data:
             item.data['is_frozen'] = bool(data['is_frozen'])

        flag_modified(item, "data")
        db.session.commit()
        return jsonify({'status': 'success', 'message': 'Item updated successfully'})
    except Exception as e:
        db.session.rollback()
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/recipe-comments', methods=['POST'])
def api_create_recipe_comment():
    data = request.get_json(silent=True) or {}
    filename = (data.get('filename') or '').strip()
    text = (data.get('text') or '').strip()

    if not filename or not text:
        return jsonify({'status': 'error', 'message': 'Filename and text are required'}), 400

    try:
        now_iso = datetime.now().isoformat()
        cdata = {
            'filename': filename,
            'text': text,
            'created_at': now_iso,
            'updated_at': None
        }
        comment = RecipeComment(data=cdata)
        db.session.add(comment)
        db.session.commit()

        res_comment = {
            'id': comment.id,
            'text': text,
            'created_ts': now_iso,
            'created_display': format_comment_time(now_iso),
            'created_relative': format_relative_time(now_iso),
            'updated_ts': None,
            'updated_display': None,
            'updated_relative': None
        }
        return jsonify({'status': 'ok', 'comment': res_comment})
    except Exception as e:
        db.session.rollback()
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/recipe-comments/<int:comment_id>', methods=['PUT'])
def api_update_recipe_comment(comment_id):
    comment = db.session.get(RecipeComment, comment_id)
    if not comment:
        return jsonify({'status': 'error', 'message': 'Comment not found'}), 404

    data = request.get_json(silent=True) or {}
    text = (data.get('text') or '').strip()
    if not text:
        return jsonify({'status': 'error', 'message': 'Text is required'}), 400

    try:
        now_iso = datetime.now().isoformat()
        comment.data['text'] = text
        comment.data['updated_at'] = now_iso
        flag_modified(comment, 'data')
        db.session.commit()

        cdata = comment.data
        res_comment = {
            'id': comment.id,
            'text': cdata.get('text', ''),
            'created_ts': cdata.get('created_at'),
            'created_display': format_comment_time(cdata.get('created_at')),
            'created_relative': format_relative_time(cdata.get('created_at')),
            'updated_ts': cdata.get('updated_at'),
            'updated_display': format_comment_time(cdata.get('updated_at')),
            'updated_relative': format_relative_time(cdata.get('updated_at'))
        }
        return jsonify({'status': 'ok', 'comment': res_comment})
    except Exception as e:
        db.session.rollback()
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/recipe-comments/<path:filename>', methods=['GET'])
def api_get_recipe_comments(filename):
    try:
        all_comments = RecipeComment.query.all()
        matched = [rc for rc in all_comments if rc.data.get('filename') == filename]
        matched.sort(key=lambda x: x.data.get('created_at', ''), reverse=True)

        comments_list = [
            {
                'id': rc.id,
                'text': rc.data.get('text', ''),
                'created_ts': rc.data.get('created_at'),
                'created_display': format_comment_time(rc.data.get('created_at')),
                'created_relative': format_relative_time(rc.data.get('created_at')),
                'updated_ts': rc.data.get('updated_at'),
                'updated_display': format_comment_time(rc.data.get('updated_at')) if rc.data.get('updated_at') else None,
                'updated_relative': format_relative_time(rc.data.get('updated_at')) if rc.data.get('updated_at') else None,
            }
            for rc in matched
        ]
        return jsonify({'status': 'ok', 'comments': comments_list})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/export-data')
def export_data():
    """Creates a zip archive of the data/ directory and sends it for download."""
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            zip_name = 'data_export'
            zip_path = os.path.join(tmpdir, zip_name)
            shutil.make_archive(base_name=zip_path, format='zip', root_dir='data')
            return send_file(f"{zip_path}.zip", as_attachment=True, download_name='data_export.zip')
    except Exception as e:
        flash(f'Error exporting data: {e}', 'error')
        return redirect(url_for('settings'))

@app.route('/import-data', methods=['POST'])
def import_data():
    """Handles the file upload for manual data import."""
    file = request.files.get('zip_file')
    if not file or file.filename == '' or not file.filename.endswith('.zip'):
        flash('Invalid file. Please upload a .zip file.', 'error')
        return redirect(url_for('settings'))

    success, message = restore_data_from_zip(file, db)
    flash(message, 'success' if success else 'error')
    if success: flash("Restart recommended.", "info")
    return redirect(url_for('settings'))

@app.route('/add-instance', methods=['POST'])
def add_instance():
    name = request.form.get('name')
    url = request.form.get('url')
    if not name or not url:
        flash('Name and URL required.', 'error')
        return redirect(url_for('settings'))
    
    url = url.rstrip('/')
    try:
        if any(inst.data.get('url') == url for inst in Instance.query.all()):
             flash(f'Error: Instance with URL "{url}" already exists.', 'error')
             return redirect(url_for('settings'))

        new_instance = Instance(data={'name': name, 'url': url})
        db.session.add(new_instance)
        db.session.commit()
        flash('Instance added.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error adding instance: {e}', 'error')
    return redirect(url_for('settings'))

@app.route('/delete-instance/<int:instance_id>', methods=['POST'])
def delete_instance(instance_id):
    instance = db.session.get(Instance, instance_id)
    if not instance:
        abort(404)
    try:
        inst_name = instance.name 
        db.session.delete(instance)
        db.session.commit()
        flash(f'Instance "{inst_name}" deleted.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error deleting instance: {e}', 'error')
    return redirect(url_for('settings'))

@app.route('/start-pull/<int:instance_id>', methods=['POST'])
def start_pull(instance_id):
    global pull_status
    with pull_lock:
        if pull_status['status'] == 'running':
            flash('Pull in progress.', 'warning')
            return redirect(url_for('pull_status_page')) 
        
        pull_status = {'status': 'running', 'message': 'Initializing pull...'}
        thread = threading.Thread(target=_run_pull_task, args=(app, instance_id))
        thread.daemon = True
        thread.start()
    
    return redirect(url_for('pull_status_page'))

@app.route('/pull-status')
def pull_status_page():
    return render_template('pull_status.html')

@app.route('/api/pull-status')
def api_pull_status():
    global pull_status
    with pull_lock:
        status_copy = pull_status.copy()
    return jsonify(status_copy)

@app.route('/api/proxy/feedback', methods=['POST'])
def proxy_feedback():
    # 1. Load configuration
    config = load_app_config()
    feedback_host = config.get('feedback_host', '').rstrip('/')
    application_name = config.get('application_name', 'Meal Planner')

    if not feedback_host:
        return jsonify({'error': 'Feedback host not configured'}), 500

    # 2. Extract and format data
    data = request.json
    f_type = data.get('type', 'FEEDBACK').upper()
    description = data.get('description', '').strip()
    
    if not description:
        return jsonify({'error': 'Description is required'}), 400

    # Generate title from first 50 chars of description
    title = description[:50] + ('...' if len(description) > 50 else '')
    formatted_title = f"[{application_name}] [{f_type}] {title}"
    
    # 3. Forward to external API
    target_url = f"{feedback_host}/api/trello/feedback"
    try:
        resp = requests.post(target_url, json={
            'title': formatted_title,
            'description': description
        }, timeout=10)
        return jsonify(resp.json()), resp.status_code
    except Exception as e:
        return jsonify({'error': str(e)}), 500

def seed_nodes():
    """Reads nodes from nodes.json and saves them to the DB if they don't exist (by URL)."""
    basedir = os.path.dirname(os.path.abspath(__file__))
    nodes_file = os.path.join(basedir, 'nodes.json')
    
    if not os.path.exists(nodes_file):
        print(f"No nodes.json found at {nodes_file}, skipping seeding.")
        return

    try:
        existing_instances = Instance.query.all()
        existing_urls = {inst.data.get('url', '').rstrip('/') for inst in existing_instances if inst.data.get('url')}

        with open(nodes_file, 'r') as f:
            predefined_nodes = json.load(f)
        
        count = 0
        for node_data in predefined_nodes:
            name = node_data.get('name')
            url = node_data.get('url')
            
            if name and url:
                clean_url = url.rstrip('/')
                if clean_url not in existing_urls:
                    print(f"Seeding new node: {name} ({clean_url})")
                    new_instance = Instance(data={'name': name, 'url': clean_url})
                    db.session.add(new_instance)
                    existing_urls.add(clean_url)
                    count += 1
        
        if count > 0:
            db.session.commit()
            print(f"Seeding complete. Added {count} new nodes.")
        else:
            print("No new nodes to seed.")

    except Exception as e:
        print(f"Error seeding nodes: {e}")
        db.session.rollback()


def localize_recipe_assets():
    """Idempotent background thread to localize external recipe assets."""
    try:
        with app.app_context():
            all_recipes = Recipe.query.all()
            updated_count = 0
            http_pattern = re.compile(r'!\[[^\]]*\]\(https?://')

            for r in all_recipes:
                recipe_data = dict(r.data or {})
                content_md = recipe_data.get('content_md', '')
                image_url = recipe_data.get('image_url')
                metadata = copy.deepcopy(recipe_data.get('metadata', {}))
                main_image = metadata.get('images', {}).get('main') if isinstance(metadata, dict) and isinstance(metadata.get('images'), dict) else None

                has_http = (
                    bool(http_pattern.search(content_md)) or
                    (isinstance(image_url, str) and image_url.startswith(('http://', 'https://'))) or
                    (isinstance(main_image, str) and main_image.startswith(('http://', 'https://')))
                )

                if has_http:
                    updated_content, first_local = download_recipe_images(content_md)
                    new_image_url = first_local or image_url

                    # Heal external image_url / images.main even when the body has no images
                    if isinstance(new_image_url, str) and new_image_url.startswith(('http://', 'https://')):
                        fetched = fetch_remote_image_to_assets(new_image_url)
                        if fetched:
                            new_image_url = fetched

                    changed = False
                    if updated_content != content_md:
                        recipe_data['content_md'] = updated_content
                        changed = True
                    if new_image_url != image_url:
                        recipe_data['image_url'] = new_image_url
                        changed = True

                    if isinstance(metadata, dict) and isinstance(metadata.get('images'), dict):
                        m_main = metadata['images'].get('main')
                        if isinstance(m_main, str) and m_main.startswith(('http://', 'https://')):
                            m_local = new_image_url if (isinstance(new_image_url, str) and new_image_url.startswith('/assets/')) else first_local
                            if not m_local or not m_local.startswith('/assets/'):
                                m_local = fetch_remote_image_to_assets(m_main)
                            if m_local:
                                metadata['images']['main'] = m_local
                                recipe_data['metadata'] = metadata
                                changed = True

                    if changed:
                        r.data = recipe_data
                        flag_modified(r, "data")
                        updated_count += 1

                        # Sync to disk (RECIPES_DIR)
                        try:
                            filename = r.id if r.id.endswith('.md') else f"{r.id}.md"
                            file_path = os.path.join(RECIPES_DIR, filename)
                            post = frontmatter.Post(updated_content, **metadata)
                            final_md = frontmatter.dumps(post)
                            with open(file_path, 'w', encoding='utf-8') as f:
                                f.write(final_md)
                        except Exception as e:
                            print(f"Warning: Could not save localized recipe {r.id} to disk: {e}")

            if updated_count > 0:
                db.session.commit()

            # Count remaining remote URLs across all recipes in DB
            remaining_external = 0
            for r in Recipe.query.all():
                r_data = r.data or {}
                c_md = r_data.get('content_md', '')
                img_u = r_data.get('image_url')
                meta = r_data.get('metadata', {})
                m_img = meta.get('images', {}).get('main') if isinstance(meta, dict) and isinstance(meta.get('images'), dict) else None
                if (
                    bool(http_pattern.search(c_md)) or
                    (isinstance(img_u, str) and img_u.startswith(('http://', 'https://'))) or
                    (isinstance(m_img, str) and m_img.startswith(('http://', 'https://')))
                ):
                    remaining_external += 1

            print(f"Asset localization: {updated_count} recipes updated, {remaining_external} remote URLs still external")

    except Exception as e:
        print(f"Error in localize_recipe_assets migration: {e}")

# Create database tables and migrate if needed
with app.app_context():
    check_and_migrate_db()
    migrate_recipes_to_db()
    seed_nodes()
    backfill_recipe_cook_log()

threading.Thread(target=localize_recipe_assets, daemon=True).start()

# --- AI Background Worker ---

def process_ai_jobs(app_instance):
    """
    Background task to process AI change requests using Ollama.
    """
    with app_instance.app_context():
        print("[DEBUG] AI Background Worker started.")
        while True:
            try:
                # Find the next pending job
                all_jobs = AIJob.query.all()
                pending_jobs = [j for j in all_jobs if j.data.get('status') == 'pending']

                if not pending_jobs:
                    time.sleep(5)
                    continue

                # Sort by created_at if available
                pending_jobs.sort(key=lambda j: j.data.get('created_at', ''))
                job = pending_jobs[0]

                print(f"[DEBUG] Processing AI Job: {job.id}")
                job.data['status'] = 'processing'
                flag_modified(job, "data")
                db.session.commit()

                # Call Ollama API
                try:
                    original_content = job.data.get('original_content', '')
                    changes = job.data.get('changes', [])

                    system_msg = (
                        "You are a helpful culinary assistant. Your task is to update a recipe's Markdown content based on multiple user requests. "
                        "You will be provided with the entire Markdown file and a list of specific changes requested. "
                        "Return ONLY the updated Markdown content for the entire recipe after applying ALL requested changes. "
                        "Do not include any conversational text, explanations, or Markdown code blocks markers (like ```markdown). "
                        "Maintain the original frontmatter and structure, only modifying the relevant parts as requested."
                    )

                    changes_str = "\n".join([f"- In section \"{c['section']}\", do: \"{c['prompt']}\"" for c in changes])

                    user_msg = (
                        f"Original Recipe Markdown:\n\n{original_content}\n\n"
                        f"Requested Changes:\n{changes_str}\n\n"
                        "Please provide the updated Markdown for the entire recipe after applying all these changes now."
                    )

                    # Ollama endpoint
                    ollama_url = os.environ.get("OLLAMA_URL", "http://localhost:11434") + "/api/chat"
                    payload = {
                        "model": os.environ.get("OLLAMA_MODEL", "gemma4:e4b"),
                        "messages": [
                            {"role": "system", "content": system_msg},
                            {"role": "user", "content": user_msg}
                        ],
                        "stream": False
                    }

                    # Long timeout for LLM generation
                    response = requests.post(ollama_url, json=payload, timeout=300)
                    response.raise_for_status()
                    result = response.json()

                    updated_markdown = result['message']['content'].strip()

                    # Basic cleanup in case LLM included code blocks
                    if updated_markdown.startswith("```"):
                        lines = updated_markdown.split('\n')
                        if lines[0].startswith("```"): lines = lines[1:]
                        if lines and lines[-1].startswith("```"): lines = lines[:-1]
                        updated_markdown = '\n'.join(lines).strip()

                    job.data['status'] = 'completed'
                    job.data['result'] = updated_markdown
                    print(f"[DEBUG] AI Job {job.id} completed successfully.")

                except requests.exceptions.RequestException as e:
                    print(f"[ERROR] Ollama instance unreachable or error: {e}")
                    job.data['status'] = 'failed'
                    job.data['error'] = f"AI service unavailable: {str(e)}"
                except Exception as e:
                    print(f"[ERROR] AI Job {job.id} failed: {e}")
                    job.data['status'] = 'failed'
                    job.data['error'] = str(e)

                flag_modified(job, "data")
                db.session.commit()

            except Exception as e:
                print(f"[ERROR] Error in process_ai_jobs loop: {e}")
                time.sleep(10)

# --- Expiring Leftover Notifications ---

def check_expiring_leftovers(app_instance):
    """
    Background task to check for leftovers that expire in exactly 2 days.
    """
    with app_instance.app_context():
        print("[DEBUG] Running check_expiring_leftovers background task...")
        now = datetime.now().date()
        target_remaining = 2
        
        try:
            all_leftovers = Leftover.query.all()
            # Filter for non-consumed, non-frozen items
            fridge_items = [l for l in all_leftovers if not l.data.get('is_consumed') and not l.data.get('is_frozen')]
            
            to_notify = []
            for item in fridge_items:
                try:
                    cooked_date = datetime.strptime(item.data['date_cooked'], '%Y-%m-%d').date()
                    days_old = (now - cooked_date).days
                    shelf_life = item.data.get('shelf_life', 7)
                    days_remaining = shelf_life - days_old
                    
                    if days_remaining == target_remaining:
                        # Enrich data for the email
                        email_data = copy.deepcopy(item.data)
                        email_data['days_remaining'] = days_remaining
                        to_notify.append(email_data)
                except Exception as e:
                    print(f"[DEBUG] Error checking item {item.id}: {e}")
            
            if to_notify:
                enabled_emails = get_enabled_emails()
                if enabled_emails:
                    # Fallback base URL
                    config = load_app_config()
                    base_url = config.get('base_url', 'http://localhost:5000')
                    
                    print(f"[DEBUG] Found {len(to_notify)} expiring items. Sending notifications...")
                    for data in to_notify:
                        email_utils.send_leftover_notification(data, "expiring", enabled_emails, base_url)
            else:
                print("[DEBUG] No expiring items found today.")
        except Exception as e:
            print(f"[DEBUG] Database error in check_expiring_leftovers: {e}")

def schedule_expiring_notifications(app_instance):
    """
    Schedules the expiring notifications check to run once a day.
    """
    # Wait a bit on startup to let things settle
    time.sleep(10)
    while True:
        try:
            check_expiring_leftovers(app_instance)
        except Exception as e:
            print(f"Error in background notification task: {e}")
        
        # Run every 24 hours
        time.sleep(24 * 3600)

# Start background threads
threading.Thread(target=schedule_expiring_notifications, args=(app,), daemon=True).start()
threading.Thread(target=process_ai_jobs, args=(app,), daemon=True).start()

# --- NEW API Endpoints (Android App Support) ---

def _api_get_current_planning_year_week():
    now = datetime.now()
    year, week, weekday = now.isocalendar()
    setting = db.session.get(Setting, 'week_start_day')
    week_start_day = setting.data.get('value', 'monday') if setting else 'monday'
    if week_start_day == 'saturday' and weekday >= 6:
        target_date = now.date() + timedelta(days=2)
        year, week, _ = target_date.isocalendar()
    return year, week

def _api_get_next_planning_year_week(year=None, week=None):
    if year is None or week is None:
        year, week = _api_get_current_planning_year_week()
    current_date = datetime.fromisocalendar(year, week, 1)
    next_date = current_date + timedelta(days=7)
    next_year, next_week, _ = next_date.isocalendar()
    return next_year, next_week

def _api_get_inventory_data(is_frozen):
    all_leftovers = Leftover.query.all()
    items_raw = [l for l in all_leftovers if not l.data.get('is_consumed') and l.data.get('is_frozen') == is_frozen]
    if is_frozen:
        items_raw.sort(key=lambda l: l.data.get('date_cooked', ''), reverse=True)
    else:
        items_raw.sort(key=lambda l: l.data.get('date_cooked', ''))
    items = []
    now = datetime.now().date()
    for item in items_raw:
        try:
            image_url = None
            if item.data.get('original_filename'):
                recipe_data = get_recipe_data(item.data['original_filename'])
                if recipe_data:
                    image_url = get_asset_full_url(recipe_data.get('image_url'))
            cooked_date = datetime.strptime(item.data['date_cooked'], '%Y-%m-%d').date()
            days_old = (now - cooked_date).days
            shelf_life = item.data.get('shelf_life', 90 if is_frozen else 7)
            status = "Fresh"
            if days_old > (shelf_life - 3) and days_old <= shelf_life: status = "Eat Soon"
            if days_old > shelf_life: status = "Expired"
            items.append({
                'id': item.id,
                'name': item.data['recipe_name'],
                'age': days_old,
                'days_remaining': shelf_life - days_old,
                'status': status,
                'date': item.data['date_cooked'],
                'filename': item.data.get('original_filename'),
                'image_url': image_url,
                'quantity': item.data.get('quantity', 1),
                'shelf_life': shelf_life,
                'recipe_full_url': get_recipe_full_url(item.data.get('original_filename'))
            })
        except Exception: continue
    return items

def _api_get_plan_data_internal(year, week, category):
    category = find_category(category)
    if not category: return None, None
    week_details = get_week_details(year, week)
    period_plan_data = db.session.get(MealPlan, f"{year}-{week}")
    category_plan = None
    if period_plan_data and period_plan_data.data.get('start_date') == week_details['start_date'].strftime('%Y-%m-%d'):
        if period_plan_data.data.get('plans') and category in period_plan_data.data['plans']:
            category_plan = period_plan_data.data['plans'][category]
    if not category_plan:
        category_plan = []
        start_date = week_details['start_date']
        for i in range(7):
            current_day_date = start_date + timedelta(days=i)
            found_data = find_meal_for_date(current_day_date, category)
            if found_data:
                day_data = found_data.copy()
                day_data['full_date'] = current_day_date.strftime('%Y-%m-%d')
                day_data['date'] = current_day_date.strftime('%B %d')
                day_data['day_name'] = current_day_date.strftime('%A')
                category_plan.append(day_data)
            else:
                category_plan.append({
                    'full_date': current_day_date.strftime('%Y-%m-%d'),
                    'date': current_day_date.strftime('%B %d'),
                    'day_name': current_day_date.strftime('%A'),
                    'recipe': None,
                    'locked': False,
                    'has_leftover': False
                })
    if category_plan:
        for i, day in enumerate(category_plan):
            if day.get('recipe') and day['recipe'].get('filename'):
                img_url = day['recipe'].get('image_url')
                if img_url and ('/assets/' in img_url or not img_url.startswith('http')):
                    image_filename = img_url.split('/')[-1]
                    if not os.path.exists(os.path.join(ASSETS_DIR, image_filename)):
                        recipe_info = get_recipe_data(day['recipe']['filename'])
                        if recipe_info and recipe_info.get('image_url'):
                            day['recipe']['image_url'] = recipe_info['image_url']
            if day.get('recipe') and day['recipe'].get('filename') and day['recipe']['filename'] != 'none':
                day['recipe']['full_url'] = get_recipe_full_url(day['recipe']['filename'])
                if 'leftover-' not in day['recipe']['filename']:
                    fresh_data = get_recipe_data(day['recipe']['filename'])
                    if fresh_data: day['recipe']['labels'] = fresh_data.get('labels', [])
    return category_plan, week_details

def _api_get_shopping_list_data_internal(year, week, category):
    plan_days, _ = _api_get_plan_data_internal(year, week, category)
    if not plan_days: return []

    plan_row = db.session.get(MealPlan, f"{year}-{week}")
    checked_items = []
    if plan_row:
        checked_items = plan_row.data.get('checked_shopping_list', {}).get(category, [])

    recipe_filenames = []
    for d in plan_days:
        if d.get('recipe') and d['recipe'].get('filename') and d['recipe']['filename'] != 'none':
            recipe_filenames.append(d['recipe']['filename'])
            side_dishes = d['recipe'].get('side_dishes', [])
            if isinstance(side_dishes, list):
                recipe_filenames.extend([sd['filename'] for sd in side_dishes if isinstance(sd, dict) and sd.get('filename')])
    ingredients = Ingredient.query.all()
    ingredient_data = [{'name': i.data.get('name'), 'image_url': get_asset_full_url(i.data.get('image_url'))} for i in ingredients if i.data.get('name')]
    found_ingredients = {}
    for filename in list(set(recipe_filenames)):
        recipe = get_recipe_data(filename)
        if recipe and recipe.get('content_md'):
            recipe_content = recipe['content_md'].lower()
            for ing in ingredient_data:
                if ing['name'].lower() in recipe_content:
                    found_ingredients[ing['name']] = ing['image_url']
    return [{'name': name, 'image_url': url, 'checked': name in checked_items} for name, url in found_ingredients.items()]

@app.route('/api/inventory/fridge')
def api_inventory_fridge():
    return jsonify(_api_get_inventory_data(is_frozen=False))

@app.route('/api/inventory/freezer')
def api_inventory_freezer():
    return jsonify(_api_get_inventory_data(is_frozen=True))

@app.route('/api/inventory/add', methods=['POST'])
def api_inventory_add():
    data = request.json
    if not data:
        return jsonify({'status': 'error', 'message': 'No data provided'}), 400
    
    recipe_filename = data.get('filename')
    recipe_name = data.get('name')
    quantity = data.get('quantity', 1)
    is_frozen = data.get('is_frozen', False)
    
    if not recipe_name and not recipe_filename:
        return jsonify({'status': 'error', 'message': 'Recipe name or filename is required'}), 400
        
    if recipe_filename and not recipe_name:
        recipe_data = get_recipe_data(recipe_filename)
        if recipe_data:
            recipe_name = recipe_data.get('title', recipe_filename)
        else:
            recipe_name = recipe_filename
            
    shelf_life = data.get('shelf_life', 90 if is_frozen else 7)
    date_cooked = data.get('date_cooked', datetime.now().strftime('%Y-%m-%d'))
    
    try:
        new_leftover = Leftover(data={
            'recipe_name': recipe_name,
            'date_cooked': date_cooked,
            'original_filename': recipe_filename,
            'is_consumed': False,
            'shelf_life': shelf_life,
            'is_frozen': is_frozen,
            'quantity': quantity
        })
        db.session.add(new_leftover)
        db.session.commit()
        
        # Trigger email notification
        enabled_emails = get_enabled_emails()
        if enabled_emails:
            try:
                base_url = request.url_root
            except RuntimeError:
                base_url = None
            
            threading.Thread(
                target=email_utils.send_leftover_notification,
                args=(new_leftover.data, "created", enabled_emails, base_url)
            ).start()
            
        item_data = copy.deepcopy(new_leftover.data)
        item_data['recipe_full_url'] = get_recipe_full_url(recipe_filename)

        return jsonify({
            'status': 'success',
            'message': 'Leftover added successfully',
            'id': new_leftover.id,
            'item': item_data
        }), 201
    except Exception as e:
        db.session.rollback()
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/inventory/consume/<int:item_id>', methods=['POST'])
def api_inventory_consume(item_id):
    return consume_leftover(item_id)

@app.route('/api/inventory/item/<int:item_id>', methods=['DELETE'])
def api_inventory_delete(item_id):
    item = db.session.get(Leftover, item_id)
    if not item:
        return jsonify({'status': 'error', 'message': 'Item not found'}), 404
    
    try:
        db.session.delete(item)
        db.session.commit()
        return jsonify({'status': 'success', 'message': 'Item deleted successfully'})
    except Exception as e:
        db.session.rollback()
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/plan/current')
def api_plan_current():
    year, week = _api_get_current_planning_year_week()
    plan, _ = _api_get_plan_data_internal(year, week, 'dinner')
    return jsonify({
        'year': year,
        'week': week,
        'plan': plan,
        'full_url': get_plan_full_url(year, week, 'dinner')
    })

@app.route('/api/plan/next')
def api_plan_next():
    curr_y, curr_w = _api_get_current_planning_year_week()
    year, week = _api_get_next_planning_year_week(curr_y, curr_w)
    plan, _ = _api_get_plan_data_internal(year, week, 'dinner')
    return jsonify({
        'year': year,
        'week': week,
        'plan': plan,
        'full_url': get_plan_full_url(year, week, 'dinner')
    })

@app.route('/api/plan/specific/<int:year>/<int:week>/<string:category>')
def api_plan_specific_route(year, week, category):
    plan, _ = _api_get_plan_data_internal(year, week, category)
    return jsonify({
        'year': year,
        'week': week,
        'category': category,
        'plan': plan,
        'full_url': get_plan_full_url(year, week, category)
    })

@app.route('/api/recipes/list')
def api_recipes_list():
    all_recipes = [r for r in get_all_recipes() if r]
    all_recipes.sort(key=lambda r: r['title'].lower() if r.get('title') else '')

    category = request.args.get('category')
    if category:
        cat_lower = category.lower()
        filtered = []
        for r in all_recipes:
            cats = r.get('categories', [])
            if isinstance(cats, str):
                cats = [cats]
            if any(isinstance(c, str) and c.lower() == cat_lower for c in cats):
                filtered.append(r)
        all_recipes = filtered

    ALLOWED_FIELDS = {'title', 'filename', 'image_url', 'labels', 'categories', 'full_url', 'metadata', 'content_md'}

    fields_param = request.args.get('fields')
    requested_fields = None
    if fields_param is not None:
        raw_fields = [f.strip() for f in fields_param.split(',') if f.strip()]
        valid_requested = [f for f in raw_fields if f in ALLOWED_FIELDS]
        if raw_fields and not valid_requested:
            return jsonify({
                'error': 'Invalid fields parameter',
                'valid_fields': sorted(list(ALLOWED_FIELDS))
            }), 400
        requested_fields = valid_requested

    detail_param = request.args.get('detail', '').lower() == 'true'

    has_limit = 'limit' in request.args
    has_offset = 'offset' in request.args

    should_paginate = has_limit or has_offset or (fields_param is not None) or ('detail' in request.args)

    if should_paginate:
        limit = 50
        offset = 0
        if has_limit:
            try:
                limit = int(request.args['limit'])
            except (ValueError, TypeError):
                pass
        if has_offset:
            try:
                offset = int(request.args['offset'])
            except (ValueError, TypeError):
                pass

        if offset < 0:
            offset = 0
        if limit < 0:
            limit = 50

        all_recipes = all_recipes[offset : offset + limit]

    DEFAULT_LIST_FIELDS = ['title', 'filename', 'image_url', 'labels', 'categories', 'full_url']
    DEFAULT_DETAIL_FIELDS = ['title', 'filename', 'image_url', 'labels', 'categories', 'full_url', 'metadata', 'content_md']

    if requested_fields is not None:
        fields_to_include = requested_fields
    elif detail_param:
        fields_to_include = DEFAULT_DETAIL_FIELDS
    else:
        fields_to_include = DEFAULT_LIST_FIELDS

    result = []
    for r in all_recipes:
        full_r = None
        if 'metadata' in fields_to_include or 'content_md' in fields_to_include:
            if 'metadata' in r and 'content_md' in r:
                full_r = r
            else:
                full_r = get_recipe_data(r.get('filename')) or r

        item = {}
        for f in fields_to_include:
            if f == 'title':
                item['title'] = r.get('title', '')
            elif f == 'filename':
                item['filename'] = r.get('filename', '')
            elif f == 'image_url':
                item['image_url'] = get_asset_full_url(r.get('image_url'))
            elif f == 'labels':
                item['labels'] = r.get('labels', [])
            elif f == 'categories':
                item['categories'] = r.get('categories', [])
            elif f == 'full_url':
                item['full_url'] = get_recipe_full_url(r.get('filename'))
            elif f == 'metadata':
                item['metadata'] = (full_r or r).get('metadata', {})
            elif f == 'content_md':
                item['content_md'] = (full_r or r).get('content_md', '')
        result.append(item)

    return jsonify(result)

@app.route('/api/recipes/search')
def api_recipes_search_route():
    query = request.args.get('q', '').lower()
    if not query: return jsonify([])
    all_recipes = get_all_recipes()
    results = []
    for r in all_recipes:
        if query in r['title'].lower():
            # Safer category access to avoid IndexError if categories is []
            cats = r.get('categories')
            if not cats:
                cats = [r.get('metadata', {}).get('course', 'Uncategorized')]

            results.append({
                'title': r['title'],
                'filename': r['filename'],
                'image_url': get_asset_full_url(r.get('image_url')) or None,
                'category': cats[0] if cats else 'Uncategorized',
                'full_url': get_recipe_full_url(r['filename'])
            })
    results.sort(key=lambda x: (not x['title'].lower().startswith(query), x['title'].lower()))
    return jsonify(results[:8])

@app.route('/api/recipe/details/<path:filename>')
def api_recipe_details_route(filename):
    recipe_data = get_recipe_data(filename)
    if not recipe_data: return jsonify({'error': 'Recipe not found'}), 404
    recipe_html_content = render_markdown(recipe_data.get('content_md', ''))
    details = copy.deepcopy(recipe_data)
    details['image_url'] = get_asset_full_url(details.get('image_url'))
    details['html_content'] = recipe_html_content
    details['full_url'] = get_recipe_full_url(filename)
    return jsonify(details)

@app.route('/api/shopping-list/current')
def api_shopping_list_current_route():
    year, week = _api_get_current_planning_year_week()
    items = _api_get_shopping_list_data_internal(year, week, 'dinner')
    return jsonify({'year': year, 'week': week, 'items': items})

@app.route('/api/shopping-list/next')
def api_shopping_list_next_route():
    curr_y, curr_w = _api_get_current_planning_year_week()
    year, week = _api_get_next_planning_year_week(curr_y, curr_w)
    items = _api_get_shopping_list_data_internal(year, week, 'dinner')
    return jsonify({'year': year, 'week': week, 'items': items})

# --- V2 API Endpoints (New Recipe Management) ---

@app.route('/api/v2/recipes', methods=['POST'])
def api_v2_create_recipe():
    data = request.get_json()
    if not data:
        return jsonify({'error': 'No data provided'}), 400

    recipe_name = data.get('title')
    categories = data.get('categories')
    recipe_difficulty = data.get('difficulty', 'Medium')
    recipe_body = data.get('content_md', '')

    if not recipe_name or not categories or not isinstance(categories, list):
        return jsonify({'error': 'Title and a list of categories are required.'}), 400

    # Primary category
    recipe_course = categories[0]

    try:
        post = frontmatter.loads(recipe_body)
        post['difficulty'] = recipe_difficulty
        post['course'] = recipe_course
        post['title'] = recipe_name

        # Sanitize filename
        safe_course = "".join([c for c in recipe_course if c.isalnum() or c in (' ', '-', '_')]).strip()
        safe_name = "".join([c for c in recipe_name if c.isalnum() or c in (' ', '-', '_')]).strip()
        filename = f"{safe_course.title()} - {safe_name}.md"

        existing = db.session.get(Recipe, filename)
        if existing:
            return jsonify({'error': f"A recipe with this name and course already exists ('{filename}')."}), 409

        # Process images and update content
        updated_content, first_local_url = download_recipe_images(post.content)
        post.content = updated_content
        image_url = first_local_url or post.metadata.get('images', {}).get('main')

        recipe_data = {
            'filename': filename,
            'title': recipe_name,
            'image_url': image_url,
            'metadata': post.metadata,
            'content_md': updated_content,
            'labels': post.metadata.get('labels', []),
            'side_dishes': post.metadata.get('side_dishes', []),
            'categories': categories
        }

        if isinstance(recipe_data['labels'], str):
            recipe_data['labels'] = [l.strip() for l in recipe_data['labels'].split(',') if l.strip()]

        new_recipe = Recipe(id=filename, data=recipe_data)
        db.session.add(new_recipe)
        db.session.commit()

        enabled_emails = get_enabled_emails()
        if enabled_emails:
            base_url = request.url_root
            threading.Thread(
                target=email_utils.send_recipe_notification,
                args=(recipe_data, "added", enabled_emails, base_url)
            ).start()

        # Sync to disk with updated content
        try:
            md_content = frontmatter.dumps(post)
            new_path = os.path.join(RECIPES_DIR, filename)
            with open(new_path, 'w', encoding='utf-8') as f:
                f.write(md_content)
        except Exception as e:
            print(f"Warning: Could not save new recipe to disk {filename}: {e}")

        recipe_data['full_url'] = get_recipe_full_url(filename)
        recipe_data['image_url'] = get_asset_full_url(recipe_data.get('image_url'))

        return jsonify({
            'status': 'success',
            'filename': filename,
            'recipe': recipe_data
        }), 201

    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

@app.route('/api/v2/recipes/<path:filename>', methods=['PUT'])
def api_v2_update_recipe(filename):
    recipe_row = db.session.get(Recipe, filename)
    if not recipe_row:
        return jsonify({'error': 'Recipe not found'}), 404

    data = request.get_json()
    if not data:
        return jsonify({'error': 'No data provided'}), 400

    recipe_data = recipe_row.data
    existing_metadata = recipe_data.get('metadata', {})

    recipe_name = data.get('title', recipe_data.get('title'))
    categories = data.get('categories', recipe_data.get('categories'))
    recipe_difficulty = data.get('difficulty', existing_metadata.get('difficulty'))
    recipe_body = data.get('content_md')

    if not recipe_name or not categories or not isinstance(categories, list):
        return jsonify({'error': 'Title and a list of categories are required.'}), 400

    # Primary category
    recipe_course = categories[0]

    try:
        # Load existing content or new content
        if recipe_body:
            post = frontmatter.loads(recipe_body)
            # Merge metadata: existing as base, new frontmatter overrides
            merged_metadata = copy.deepcopy(existing_metadata)
            merged_metadata.update(post.metadata)
            post.metadata = merged_metadata
        else:
            post = frontmatter.Post(recipe_data.get('content_md', ''), **existing_metadata)

        # Apply explicit field updates
        post['difficulty'] = recipe_difficulty
        post['course'] = recipe_course
        post['title'] = recipe_name

        # Sanitize new filename
        safe_course = "".join([c for c in recipe_course if c.isalnum() or c in (' ', '-', '_')]).strip()
        safe_name = "".join([c for c in recipe_name if c.isalnum() or c in (' ', '-', '_')]).strip()
        new_filename = f"{safe_course.title()} - {safe_name}.md"

        # Check for collision if renaming
        if new_filename != filename:
            if db.session.get(Recipe, new_filename):
                return jsonify({'error': f"A recipe with this name and course already exists ('{new_filename}')."}), 409

        # Process images and update content
        updated_content, first_local_url = download_recipe_images(post.content)
        post.content = updated_content
        image_url = first_local_url or post.metadata.get('images', {}).get('main') or recipe_data.get('image_url')

        updated_data = {
            'filename': new_filename,
            'title': recipe_name,
            'image_url': image_url,
            'metadata': post.metadata,
            'content_md': updated_content,
            'labels': post.metadata.get('labels', []),
            'side_dishes': post.metadata.get('side_dishes', []),
            'categories': categories
        }

        if isinstance(updated_data['labels'], str):
            updated_data['labels'] = [l.strip() for l in updated_data['labels'].split(',') if l.strip()]


        enabled_emails = get_enabled_emails()
        if enabled_emails:
            base_url = request.url_root
            threading.Thread(
                target=email_utils.send_recipe_notification,
                args=(updated_data, "updated", enabled_emails, base_url)
            ).start()

        # Re-apply title replacement logic on the dumped markdown if it exists in content
        try:
            final_markdown = frontmatter.dumps(post)
            old_title = ''
            old_course_title_case = ''
            if ' - ' in filename:
                filename_no_ext = filename.replace('.md', '')
                parts = filename_no_ext.split(' - ', 1)
                if len(parts) == 2:
                    old_course_title_case = parts[0]
                    old_title = parts[1]

            if old_title and old_course_title_case:
                old_header_pattern = re.compile(
                    r"^\s*#\s*" + re.escape(old_course_title_case) + r"\s*-\s*" + re.escape(old_title) + r"\s*$",
                    re.IGNORECASE | re.MULTILINE
                )
                new_header = f"# {recipe_course.title()} - {recipe_name}"

                if old_header_pattern.search(final_markdown):
                    final_markdown = old_header_pattern.sub(new_header, final_markdown, 1)
                else:
                    old_title_pattern = re.compile(
                        r"^\s*#\s*" + re.escape(old_title) + r"\s*$",
                        re.IGNORECASE | re.MULTILINE
                    )
                    if old_title_pattern.search(final_markdown):
                        final_markdown = old_title_pattern.sub(new_header, final_markdown, 1)

            # Ensure the database content reflects the title replacement
            updated_data['content_md'] = frontmatter.loads(final_markdown).content

        except Exception as e:
            print(f"Warning: Title replacement processing failed: {e}")
            final_markdown = frontmatter.dumps(post)

        if new_filename != filename:
            db.session.delete(recipe_row)
            new_recipe = Recipe(id=new_filename, data=updated_data)
            db.session.add(new_recipe)
        else:
            recipe_row.data = updated_data
            flag_modified(recipe_row, "data")

        db.session.commit()

        # Handle filesystem after successful DB commit
        if new_filename != filename:
            old_path = os.path.join(RECIPES_DIR, filename)
            if os.path.exists(old_path):
                try:
                    os.remove(old_path)
                except Exception as e:
                    print(f"Warning: Could not delete old file {old_path}: {e}")

        # Sync to disk with updated content
        try:
            new_path = os.path.join(RECIPES_DIR, new_filename)
            with open(new_path, 'w', encoding='utf-8') as f:
                f.write(final_markdown)
        except Exception as e:
            print(f"Warning: Could not save recipe to disk {new_filename}: {e}")

        updated_data['full_url'] = get_recipe_full_url(new_filename)
        updated_data['image_url'] = get_asset_full_url(updated_data.get('image_url'))

        return jsonify({
            'status': 'success',
            'filename': new_filename,
            'recipe': updated_data
        })

    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

# --- MCP Tools Playground Routes ---
@app.route('/mcp-tools')
def mcp_tools():
    return render_template('mcp_tools.html')

@app.route('/api/mcp/tools', methods=['GET'])
def api_mcp_tools():
    try:
        tools = asyncio.run(mcp_server.mcp.list_tools())
        tools_data = []
        for tool in tools:
            tools_data.append({
                'name': tool.name,
                'description': tool.description,
                'inputSchema': tool.inputSchema
            })
        return jsonify({'tools': tools_data})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/mcp/tools/call', methods=['POST'])
def api_mcp_tools_call():
    data = request.get_json() or {}
    name = data.get('name')
    arguments = data.get('arguments')

    if not name or not isinstance(name, str):
        return jsonify({'ok': False, 'error': 'Tool name is required and must be a string'}), 400

    if arguments is None:
        arguments = {}
    elif not isinstance(arguments, dict):
        return jsonify({'ok': False, 'error': 'Arguments must be a JSON object/dict'}), 400

    try:
        tools = asyncio.run(mcp_server.mcp.list_tools())
        registered_names = {t.name for t in tools}
        if name not in registered_names:
            return jsonify({'ok': False, 'error': f"Tool '{name}' is not registered"}), 400

        result = asyncio.run(mcp_server.mcp.call_tool(name, arguments))

        content_list = []
        structured_data = None

        if isinstance(result, dict):
            structured_data = result
        elif isinstance(result, (list, tuple)):
            for item in result:
                if hasattr(item, 'text') and isinstance(item.text, str):
                    content_list.append(item.text)
                elif isinstance(item, str):
                    content_list.append(item)
                else:
                    content_list.append(str(item))
        elif result is not None:
            if hasattr(result, 'text') and isinstance(result.text, str):
                content_list.append(result.text)
            else:
                content_list.append(str(result))

        return jsonify({
            'ok': True,
            'content': content_list,
            'structured': structured_data
        })
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500

# --- ASGI / MCP Integration ---
wsgi_asgi_app = WsgiToAsgi(app)

def create_asgi_app():
    from mcp_server import mcp

    # FastMCP uses streamable-http as default, let's get its Starlette app
    mcp_asgi = mcp.streamable_http_app()

    # Merge MCP routes with the Starlette wrapper
    # We mount the Flask app as a fallback at the root
    routes = mcp_asgi.router.routes + [
        Mount("/", app=wsgi_asgi_app)
    ]

    return Starlette(routes=routes, lifespan=mcp_asgi.router.lifespan_context)

asgi_app = create_asgi_app()

if __name__ == '__main__':
    import uvicorn
    uvicorn.run("app:asgi_app", host='0.0.0.0', port=5000)
