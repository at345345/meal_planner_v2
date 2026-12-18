from mcp.server.fastmcp import FastMCP

# Initialize FastMCP server
mcp = FastMCP("Meal Planner API", host="0.0.0.0")

def get_flask_client():
    """Helper to get a Flask test client without circular imports."""
    from app import app
    return app.test_client()

@mcp.tool()
def list_recipes(detail: bool = False, fields: list = None, category: str = None, limit: int = 50, offset: int = 0):
    """List recipes with configurable depth and pagination. Call with no arguments for a lightweight title+filename listing. Pass fields=['labels','categories',...] to select specific sections. Pass detail=True (with limit/offset) to get full recipe data including content_md and metadata. Pass category to filter. Use limit/offset to page through results (default limit 50)."""
    client = get_flask_client()
    params = {
        'limit': limit,
        'offset': offset
    }
    if detail:
        params['detail'] = 'true'
    if category:
        params['category'] = category

    if fields is not None:
        if isinstance(fields, (list, tuple)):
            params['fields'] = ','.join(str(f) for f in fields)
        elif isinstance(fields, str):
            params['fields'] = fields
    elif not detail and not category:
        params['fields'] = 'title,filename'

    response = client.get('/api/recipes/list', query_string=params)
    return response.get_json()

@mcp.tool()
def search_recipes(q: str):
    """Search recipes by title and return suggestions with images."""
    client = get_flask_client()
    response = client.get(f'/api/recipes/search?q={q}')
    return response.get_json()

@mcp.tool()
def get_recipe_details(filename: str):
    """Returns full recipe data, metadata, and rendered HTML content."""
    client = get_flask_client()
    response = client.get(f'/api/recipe/details/{filename}')
    return response.get_json()

@mcp.tool()
def get_fridge_inventory():
    """Returns all non-consumed items currently in the fridge."""
    client = get_flask_client()
    response = client.get('/api/inventory/fridge')
    return response.get_json()

@mcp.tool()
def get_freezer_inventory():
    """Returns all non-consumed items currently in the freezer."""
    client = get_flask_client()
    response = client.get('/api/inventory/freezer')
    return response.get_json()

@mcp.tool()
def add_inventory_item(name: str, filename: str = None, quantity: int = 1, is_frozen: bool = False, date_cooked: str = None, shelf_life: int = None):
    """Adds a recipe as having leftovers, adding it to the fridge or freezer."""
    client = get_flask_client()
    payload = {
        "name": name,
        "filename": filename,
        "quantity": quantity,
        "is_frozen": is_frozen,
        "date_cooked": date_cooked,
        "shelf_life": shelf_life
    }
    response = client.post('/api/inventory/add', json=payload)
    return response.get_json()

@mcp.tool()
def consume_inventory_item(item_id: int, quantity: int = 1, consume_all: bool = False):
    """Decrements quantity or marks item as consumed."""
    client = get_flask_client()
    payload = {
        "quantity": quantity,
        "consume_all": consume_all
    }
    response = client.post(f'/api/inventory/consume/{item_id}', json=payload)
    return response.get_json()

@mcp.tool()
def delete_inventory_item(item_id: int):
    """Permanently removes an item from the database."""
    client = get_flask_client()
    response = client.delete(f'/api/inventory/item/{item_id}')
    return response.get_json()

@mcp.tool()
def get_current_plan():
    """Get the current week's dinner plan."""
    client = get_flask_client()
    response = client.get('/api/plan/current')
    return response.get_json()

@mcp.tool()
def get_next_plan():
    """Get next week's dinner plan."""
    client = get_flask_client()
    response = client.get('/api/plan/next')
    return response.get_json()

@mcp.tool()
def get_specific_plan(year: int, week: int, category: str):
    """Get meal plan for a specific year, week, and category."""
    client = get_flask_client()
    response = client.get(f'/api/plan/specific/{year}/{week}/{category}')
    return response.get_json()

@mcp.tool()
def get_current_shopping_list():
    """Get current week's shopping list (aggregated from dinner recipes)."""
    client = get_flask_client()
    response = client.get('/api/shopping-list/current')
    return response.get_json()

@mcp.tool()
def get_next_shopping_list():
    """Get next week's shopping list."""
    client = get_flask_client()
    response = client.get('/api/shopping-list/next')
    return response.get_json()

@mcp.tool()
def create_recipe_v2(title: str, categories: list, difficulty: str = "Medium", content_md: str = ""):
    """Create a new recipe (V2 API)."""
    client = get_flask_client()
    payload = {
        "title": title,
        "categories": categories,
        "difficulty": difficulty,
        "content_md": content_md
    }
    response = client.post('/api/v2/recipes', json=payload)
    return response.get_json()

@mcp.tool()
def update_recipe_v2(filename: str, title: str = None, categories: list = None, difficulty: str = None, content_md: str = None):
    """Update an existing recipe (V2 API)."""
    client = get_flask_client()
    payload = {}
    if title: payload["title"] = title
    if categories: payload["categories"] = categories
    if difficulty: payload["difficulty"] = difficulty
    if content_md: payload["content_md"] = content_md

    response = client.put(f'/api/v2/recipes/{filename}', json=payload)
    return response.get_json()
