This documentation provides the technical architecture and API summary for the **Meal Planner** application. This system is a Flask-based automated meal planning and recipe management engine that includes fridge/freezer inventory tracking and peer-to-peer data synchronization.

---

## 🏗️ Application Architecture

The application follows a **Monolithic MVC** pattern with a specialized **Hybrid-Storage** model. It combines structured SQLite tables with unstructured JSON blobs to allow for schema-agnostic data growth.

* **Core Framework:** Flask (Python).
* **Database:** SQLite via SQLAlchemy. Every major model uses a `data` column (JSON) to store dynamic attributes.
* **Recipe Engine:** Uses **Markdown with YAML Frontmatter**. Recipes are stored as files for portability but indexed in the `Recipe` table for fast querying and API access.
* **Inventory System:** A "Leftover" tracking engine that manages quantities, shelf life, and "thawing" logic.
* **Worker Layer:** Python threads manage asynchronous P2P data "pulls" and email notifications.

---

## 🗄️ Database Structure (Schema-Agnostic)

The system uses SQLite as a relational wrapper around a document-store logic. Most tables consist of a Primary Key and a single JSON blob.

### Key Tables & Content

| Table | Key (ID) | JSON Data Content (`data` column) |
| --- | --- | --- |
| **Recipe** | Filename | Title, Image URL, Markdown content, Labels, Side Dishes, Categories. |
| **MealPlan** | `year-week` | `start_date`, `plans` (dict mapping category to 7-day meal lists). |
| **Leftover** | Integer | `recipe_name`, `date_cooked`, `is_frozen`, `is_consumed`, `quantity`. |
| **Category** | Slug | Human-readable name (e.g., "Breakfast", "Quick Food"). |
| **Setting** | String | Global configs: `week_start_day`, `labels`, `notification_recipients`. |
| **DayHistory** | Composite | Backup of a single day's recipe for "Undo" functionality. |

---

## 📡 API Endpoints Summary

### 1. Recipe Management

| Endpoint | Method | Parameters | Description |
| --- | --- | --- | --- |
| `/api/recipes` | `GET` | None | Returns a list of all recipes (Title + Filename). |
| `/api/search-recipes` | `GET` | `q` (Query) | Real-time search with image suggestions and categories. |
| `/api/labels` | `GET/POST` | `label` (on POST) | Manages the central list of tags (Vegetarian, Spicy, etc.). |
| `/api/bulk-assign-labels` | `POST` | `filenames`, `labels`, `action` | Batch add/remove tags from multiple recipes. |

### 2. Meal Planning API

| Endpoint | Method | Parameters | Description |
| --- | --- | --- | --- |
| `/assign-recipe/<y>/<w>/<cat>/<idx>` | `POST` | `filename` | Manages manual overrides of the automated planner. |
| `/api/label-restrictions` | `GET/POST` | `label`, `limit` | Sets constraints (e.g., "No more than 2 'Spicy' meals per week"). |
| `/publish-plan/<y>/<w>/<cat>` | `POST` | None | Triggers emails of the weekly plan to all recipients. |

### 3. Inventory (Fridge/Freezer)

| Endpoint | Method | Parameters | Description |
| --- | --- | --- | --- |
| `/api/leftovers` | `GET` | None | Returns non-consumed fridge items younger than 8 days. |
| `/log-cooked-recipe` | `POST` | `recipe_name`, `quantities` | Adds items to fridge or freezer from a completed meal. |
| `/consume-leftover/<id>` | `POST` | `consume_all` (bool) | Decrements quantity or marks item as gone. |
| `/thaw-leftover/<id>` | `POST` | None | Moves item from Freezer to Fridge and resets shelf life. |

### 4. System & P2P Sync

| Endpoint | Method | Parameters | Description |
| --- | --- | --- | --- |
| `/export-data` | `GET` | None | Zips the entire `/data` directory for backup or transfer. |
| `/api/export-data` | `GET` | None | Peer-to-peer sync endpoint (returns ZIP). |
| `/api/pull-status` | `GET` | None | Returns JSON status of a background sync operation. |
| `/api/upload-proxy` | `POST` | `file` | Forwards image uploads to a central object storage service. |

---

## ⚙️ Automated Planner Logic

When `/generate` is called, the engine performs the following:

1. **Lookback:** Scans the previous week's plan to avoid immediate repeats.
2. **Constraint Solving:** Checks `label_restrictions`. If a "Healthy" limit is set to 3, the generator stops picking "Healthy" recipes once the quota is filled.
3. **Persistence:** Respects "Locked" days. If a user locks Monday, the generator only replaces Tuesday-Sunday.
4. **Shuffle:** Selects random recipes from the remaining category pool.

---

## 🛠️ Implementation Notes for Android

* **JSON Parsing:** Since the database uses dynamic JSON, use a flexible parser (like `Moshi` or `Gson`) and handle optional fields gracefully.
* **Date Formats:** All dates are stored as `ISO 8601` strings (`YYYY-MM-DD`).
* **Image Prepending:** Local images are returned as relative paths (e.g., `/assets/image.jpg`). Prepend the server IP/URL for mobile rendering.
* **Reboot Logic:** Note that the system may reboot the Python process during a `pull` operation; the Android app should include a retry mechanism if the server becomes temporarily unreachable during a sync.
