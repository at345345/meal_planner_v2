# Meal Planner - API Documentation

This document describes the new API endpoints added to support the Android mobile application. All response formats are JSON.

---

## 🧊 Inventory (Fridge & Freezer)

### 1. Get Fridge Items
Returns all non-consumed items currently in the fridge.
- **Endpoint:** `GET /api/inventory/fridge`
- **Response:** List of items
  ```json
  [
    {
      "id": 123,
      "name": "Recipe Title",
      "age": 2,
      "days_remaining": 5,
      "status": "Fresh",
      "date": "2026-04-22",
      "filename": "Course - Title.md",
      "image_url": "http://server/assets/image.jpg",
      "quantity": 2,
      "shelf_life": 7,
      "recipe_full_url": "http://server/recipe/Course%20-%20Title.md"
    }
  ]
  ```

### 2. Get Freezer Items
Returns all non-consumed items currently in the freezer.
- **Endpoint:** `GET /api/inventory/freezer`
- **Response:** List of items (same format as fridge)

### 3. Add Leftover
Marks a recipe as having leftovers, adding it to the fridge or freezer.
- **Endpoint:** `POST /api/inventory/add`
- **Payload:**
  ```json
  {
    "name": "Recipe Title",
    "filename": "Course - Title.md", (optional)
    "quantity": 1, (optional, default 1)
    "is_frozen": false, (optional, default false)
    "date_cooked": "2026-04-22", (optional, default today)
    "shelf_life": 7 (optional, default 7 for fridge, 90 for freezer)
  }
  ```
- **Response:** `201 Created`

### 4. Consume Item
Decrements quantity or marks item as consumed.
- **Endpoint:** `POST /api/inventory/consume/<int:item_id>`
- **Payload:**
  ```json
  {
    "quantity": 1, (optional, default 1)
    "consume_all": false (optional, default false)
  }
  ```
- **Response:** `200 OK`

### 5. Remove Item
Permanently removes an item from the database.
- **Endpoint:** `DELETE /api/inventory/item/<int:item_id>`
- **Response:** `200 OK`

---

## 📅 Meal Planning

### 1. Get Current Week's Dinner Plan
- **Endpoint:** `GET /api/plan/current`
- **Response:**
  ```json
  {
    "year": 2026,
    "week": 17,
    "plan": [ ... 7 days of meal objects ... ],
    "full_url": "http://server/plan/2026/17/dinner"
  }
  ```

### 2. Get Next Week's Dinner Plan
- **Endpoint:** `GET /api/plan/next`
- **Response:** (same format as current)

### 3. Get Specific Plan
- **Endpoint:** `GET /api/plan/specific/<year>/<week>/<category>`
- **Response:**
  ```json
  {
    "year": 2026,
    "week": 17,
    "category": "dinner",
    "plan": [ ... ]
  }
  ```

---

## 🍳 Recipes

### 1. List All Recipes
Returns a full list of recipes with basic metadata.
- **Endpoint:** `GET /api/recipes/list`
- **Response:**
  ```json
  [
    {
      "title": "Recipe Title",
      "filename": "Course - Title.md",
      "image_url": "http://server/assets/image.jpg",
      "labels": ["Healthy"],
      "categories": ["Dinner"],
      "full_url": "http://server/recipe/Course%20-%20Title.md"
    }
  ]
  ```

### 2. Search Recipes
- **Endpoint:** `GET /api/recipes/search?q=<query>`
- **Response:** List of top 8 suggestions with images.

### 3. Get Recipe Details
Returns full recipe data, metadata, and rendered HTML content (using lenient markdown parsing).
- **Endpoint:** `GET /api/recipe/details/<path:filename>`
- **Response:**
  ```json
  {
    "title": "...",
    "filename": "...",
    "image_url": "http://server/assets/image.jpg",
    "labels": [...],
    "categories": [...],
    "metadata": { ... YAML frontmatter ... },
    "content_md": "...",
    "html_content": "<div>... rendered markdown ...</div>",
    "full_url": "http://server/recipe/Course%20-%20Title.md"
  }
  ```

---

## 🛒 Shopping Lists

### 1. Get Current Week's Shopping List
Aggregates ingredients for all dinner recipes in the current plan.
- **Endpoint:** `GET /api/shopping-list/current`
- **Response:**
  ```json
  {
    "year": 2026,
    "week": 17,
    "items": [
      { "name": "Ingredient", "image_url": "http://server/assets/ingredients/image.jpg", "checked": false }
    ]
  }
  ```

### 2. Get Next Week's Shopping List
- **Endpoint:** `GET /api/shopping-list/next`
- **Response:** (same format as current)

---

## 🏗️ Recipe Management (V2)

The V2 endpoints provide programmatic ways to create and update recipes, handling image processing and data synchronization.

### 1. Create Recipe
- **Endpoint:** `POST /api/v2/recipes`
- **Payload:**
  ```json
  {
    "title": "Recipe Title",
    "categories": ["Dinner", "Quick"],
    "difficulty": "Easy",
    "content_md": "# Recipe Title\n\nFull markdown body."
  }
  ```
- **Response:** `201 Created`
  ```json
  {
    "status": "success",
    "filename": "Dinner - Recipe Title.md",
    "recipe": {
      "filename": "...",
      "title": "...",
      "full_url": "http://server/recipe/Dinner%20-%20Recipe%20Title.md",
      ...
    }
  }
  ```

### 2. Update Recipe
- **Endpoint:** `PUT /api/v2/recipes/<path:filename>`
- **Payload:** Any of the following fields: `title`, `categories`, `difficulty`, `content_md`.
- **Response:** `200 OK`
  ```json
  {
    "status": "success",
    "filename": "Course - Updated Title.md",
    "recipe": { ... }
  }
  ```
  *Note: If the title or primary category changes, the filename and database ID will be updated accordingly.*
