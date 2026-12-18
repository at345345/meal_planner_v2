import smtplib
import ssl
import traceback
import json
import os
import mimetypes
from email.message import EmailMessage
from datetime import datetime
import io
import markdown

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# Path to the config file
CONFIG_PATH = os.path.join(os.path.dirname(__file__), 'config.json')
ASSETS_DIR = os.path.join(os.path.dirname(__file__), 'data', 'assets')

def load_smtp_config():
    """Loads SMTP configuration from config.json."""
    if not os.path.exists(CONFIG_PATH):
        return None
    try:
        with open(CONFIG_PATH, 'r') as f:
            return json.load(f)
    except Exception as e:
        print(f"Error loading config.json: {e}")
        return None

def get_smtp_connection(config):
    """Creates an SMTP connection based on configuration."""
    smtp_settings = config.get('smtp', {})
    smtp_host = smtp_settings.get('host', '').strip()
    smtp_port = int(smtp_settings.get('port', 587))
    smtp_user = smtp_settings.get('username', '').strip()
    smtp_password = smtp_settings.get('password', '').strip()
    
    if not all([smtp_host, smtp_port, smtp_user, smtp_password]):
        return None, "Incomplete SMTP settings."

    try:
        context = ssl.create_default_context()
        if smtp_port == 465:
            server = smtplib.SMTP_SSL(smtp_host, smtp_port, context=context, timeout=30)
            server.login(smtp_user, smtp_password)
            return server, None
        else:
            server = smtplib.SMTP(smtp_host, smtp_port, timeout=30)
            if smtp_settings.get('use_tls', True):
                try:
                    server.starttls(context=context)
                except Exception as tls_err:
                    print(f"STARTTLS failed (proceeding without it): {tls_err}")
            server.login(smtp_user, smtp_password)
            return server, None
    except Exception as e:
        return None, f"Failed to connect to SMTP: {e}"

def attach_inline_image(msg, img_url, cid, max_dim=None):
    """
    Attempts to read a local asset and attach it as an inline image with CID.
    Returns the CID if attached, otherwise the original URL.
    If HAS_PIL is true and max_dim is provided, resizes the image.
    """
    if not img_url or img_url.startswith('http'):
        return None

    # Check if it's a local asset path
    filename = os.path.basename(img_url)
    img_path = os.path.join(ASSETS_DIR, filename)

    if os.path.exists(img_path):
        try:
            img_data = None
            subtype = 'png'
            
            if HAS_PIL and max_dim:
                try:
                    with Image.open(img_path) as img:
                        # Original format
                        original_format = img.format or 'PNG'
                        
                        # Only resize if larger than max_dim in either dimension
                        if img.width > max_dim or img.height > max_dim:
                            img.thumbnail((max_dim, max_dim))
                            
                            img_byte_arr = io.BytesIO()
                            # Use JPEG for standard images to save space, unless it's a PNG we want to keep transparent
                            if original_format == 'PNG':
                                img.save(img_byte_arr, format='PNG', optimize=True)
                                subtype = 'png'
                            else:
                                if img.mode != 'RGB':
                                    img = img.convert('RGB')
                                img.save(img_byte_arr, format='JPEG', quality=85)
                                subtype = 'jpeg'
                            
                            img_data = img_byte_arr.getvalue()
                except Exception as resize_err:
                    print(f"Resize failed for {img_path}: {resize_err}")

            if img_data is None:
                # Fallback to reading full file if resizing skipped or failed
                with open(img_path, 'rb') as f:
                    img_data = f.read()
                subtype = (mimetypes.guess_type(img_path)[0] or 'image/png').split('/')[-1]
            
            msg.add_related(img_data, maintype='image', subtype=subtype, cid=cid)
            return f"cid:{cid}"
        except Exception as e:
            print(f"Failed to attach image {img_path}: {e}")
    
    return None

def send_recipe_notification(recipe_data, action="added", recipients=None, base_url=None):
    """Sends a notification email when a recipe is added or updated."""
    if not recipients:
        return False, "No recipients."

    config = load_smtp_config()
    if not config:
        return False, "SMTP configuration not found."

    from_email = config.get('from_email', '').strip() or config.get('smtp', {}).get('username', '')
    
    if not base_url:
        base_url = os.environ.get('BASE_URL') or config.get('base_url', 'http://localhost:5000')
    
    base_url = base_url.rstrip('/')

    title = recipe_data.get('title', 'New Recipe')
    filename = recipe_data.get('filename', '')
    recipe_url = f"{base_url}/recipe/{filename}"
    original_image_url = recipe_data.get('image_url', '')

    subject = f"Recipe {action.capitalize()}: {title}"
    
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = f"Meal Planner <{from_email}>"
    msg['To'] = ", ".join(recipients)
    
    print(f"Attempting to send recipe notification for '{title}' to {recipients}...")

    # CID definition
    image_cid = "recipe_image"
    final_img_src = original_image_url
    
    if original_image_url:
        if not original_image_url.startswith('http'):
            final_img_src = f"cid:{image_cid}"
        else:
            final_img_src = original_image_url

    # Render recipe content
    content_md = recipe_data.get('content_md') or ''
    content_html = markdown.markdown(content_md)

    html_body = f"""
    <html>
    <body style="font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background-color: #f4f6f8; padding: 20px;">
        <div style="max-width: 800px; margin: 0 auto; background: white; padding: 30px; border-radius: 12px; box-shadow: 0 4px 15px rgba(0,0,0,0.05);">
            <h2 style="color: #2c3e50; margin-top: 0;">Recipe {action.capitalize()}</h2>
            <p style="color: #475569;">A recipe has been {action} in your Meal Planner.</p>
            
            <div style="margin: 20px 0; border: 1px solid #eee; border-radius: 8px; overflow: hidden;">
                {f'<div style="height: 300px; overflow: hidden;"><img src="{final_img_src}" style="width: 100%; height: 100%; object-fit: cover;"></div>' if final_img_src else ''}
                <div style="padding: 20px;">
                    <h3 style="margin: 0 0 15px 0; color: #1a73e8; font-size: 24px;">{title}</h3>
                    
                    <div style="line-height: 1.6; color: #333; font-size: 16px;">
                        {content_html}
                    </div>

                    <div style="margin-top: 30px; padding-top: 20px; border-top: 1px solid #eee; text-align: center;">
                        <a href="{recipe_url}" style="display: inline-block; background: #1a73e8; color: white; padding: 12px 24px; border-radius: 6px; text-decoration: none; font-weight: bold;">View in Meal Planner</a>
                    </div>
                </div>
            </div>
            
            <hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;">
            <p style="color: #7f8c8d; font-size: 0.8em; text-align: center;">Meal Planner Notification</p>
        </div>
    </body>
    </html>
    """
    
    # We set the HTML as the primary content using add_related
    # This makes the root part of the email multipart/related with the HTML part as the root
    msg.set_content(html_body, subtype='html')
    
    # If we have a local image, attach it to the related root
    if original_image_url and not original_image_url.startswith('http'):
        attach_inline_image(msg, original_image_url, image_cid, max_dim=1000)

    try:
        server, error = get_smtp_connection(config)
        if error:
            print(f"SMTP Connection Error: {error}")
            return False, error
        with server:
            server.send_message(msg)
        print(f"Email for '{title}' sent successfully.")
        return True, "Email sent successfully."
    except Exception as e:
        print(f"Error sending recipe notification email: {e}")
        traceback.print_exc()
        return False, f"Failed to send email: {e}"

def send_weekly_plan_email(year, week, category, plan_data, recipients=None, is_publish=False, base_url=None):
    """Sends the weekly meal plan to recipients with inline images."""
    if not recipients:
        return False, "No recipients."

    config = load_smtp_config()
    if not config:
        return False, "SMTP configuration not found."

    from_email = config.get('from_email', '').strip() or config.get('smtp', {}).get('username', '')
    
    if not base_url:
        base_url = os.environ.get('BASE_URL') or config.get('base_url', 'http://localhost:5000')
    
    base_url = base_url.rstrip('/')

    subject = f"Weekly Meal Plan: Week {week}, {year} ({category.capitalize()})"
    if is_publish:
        subject = f"🍽️ Your Published Meal Plan: Week {week}, {year}"

    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = f"Meal Planner <{from_email}>"
    msg['To'] = ", ".join(recipients)
    
    # Build the HTML list of recipes and collect local images
    plan_html = ""
    local_images = []

    for i, day in enumerate(plan_data):
        day_name = day.get('day_name', 'Unknown Day')
        recipe = day.get('recipe')
        
        recipe_title = "None scheduled"
        recipe_url = "#"
        recipe_img_tag = ""
        
        if recipe and recipe.get('filename') != 'none':
            recipe_title = recipe.get('title', 'Unknown Recipe')
            recipe_url = f"{base_url}/recipe/{recipe.get('filename')}"
            img = recipe.get('image_url', '')
            
            final_img_src = ""
            if img:
                if img.startswith('http'):
                    final_img_src = img
                else:
                    cid = f"plan_img_{i}"
                    final_img_src = f"cid:{cid}"
                    local_images.append((img, cid))
                
                recipe_img_tag = f'<img src="{final_img_src}" style="width: 50px; height: 50px; border-radius: 4px; object-fit: cover; margin-right: 15px; vertical-align: middle;">'

        plan_html += f"""
        <div style="padding: 15px; border-bottom: 1px solid #eee; display: flex; align-items: center;">
            <div style="width: 100px; font-weight: bold; color: #5f6368;">{day_name}</div>
            <div style="flex: 1;">
                {recipe_img_tag}
                <a href="{recipe_url}" style="color: #1a73e8; text-decoration: none; font-weight: 500; font-size: 16px;">{recipe_title}</a>
            </div>
        </div>
        """

    html_body = f"""
    <html>
    <body style="font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background-color: #f4f6f8; padding: 20px;">
        <div style="max-width: 600px; margin: 0 auto; background: white; padding: 30px; border-radius: 12px; box-shadow: 0 4px 15px rgba(0,0,0,0.05);">
            <div style="text-align: center; margin-bottom: 30px;">
                <h1 style="color: #2c3e50; margin: 0;">Weekly Meal Plan</h1>
                <p style="color: #7f8c8d; margin: 5px 0;">Week {week}, {year} • {category.capitalize()}</p>
            </div>
            
            <div style="background: #fff; border: 1px solid #e0e0e0; border-radius: 10px; overflow: hidden;">
                {plan_html}
            </div>
            
            <div style="margin-top: 30px; text-align: center;">
                <a href="{base_url}/plan/{year}/{week}/{category}" style="display: inline-block; background: #1a73e8; color: white; padding: 12px 25px; border-radius: 8px; text-decoration: none; font-weight: bold;">Open Full Plan</a>
            </div>
            
            <hr style="border: none; border-top: 1px solid #eee; margin: 30px 0;">
            <p style="color: #7f8c8d; font-size: 0.8em; text-align: center;">Sent with ❤️ from your Meal Planner</p>
        </div>
    </body>
    </html>
    """

    # Primary content is the HTML
    msg.set_content(html_body, subtype='html')

    # Add related assets
    for img_url, cid in local_images:
        # These are small thumbnails in the list, 200px is plenty
        attach_inline_image(msg, img_url, cid, max_dim=200)

    try:
        print(f"[DEBUG] Attempting to connect to SMTP for weekly plan...")
        server, error = get_smtp_connection(config)
        if error:
            print(f"[DEBUG] SMTP connection error: {error}")
            return False, error
        with server:
            print(f"[DEBUG] SMTP connection established. Sending message...")
            server.send_message(msg)
        print(f"[DEBUG] Weekly plan email sent successfully to {recipients}.")
        return True, "Email sent successfully."
    except Exception as e:
        print(f"[DEBUG] Exception in send_weekly_plan_email: {e}")
        traceback.print_exc()
        return False, f"Failed to send email: {e}"

def send_recipe_share_email(recipe_data, recipients, base_url=None):
    """Sends the full recipe details to recipients."""
    if not recipients:
        return False, "No recipients."

    config = load_smtp_config()
    if not config:
        return False, "SMTP configuration not found."

    from_email = config.get('from_email', '').strip() or config.get('smtp', {}).get('username', '')
    
    if not base_url:
        base_url = os.environ.get('BASE_URL') or config.get('base_url', 'http://localhost:5000')
    
    base_url = base_url.rstrip('/')

    title = recipe_data.get('title', 'Recipe')
    filename = recipe_data.get('filename', '')
    recipe_url = f"{base_url}/recipe/{filename}"
    image_url = recipe_data.get('image_url', '')
    
    # Render recipe content
    import markdown
    content_md = recipe_data.get('content_md', '')
    content_html = markdown.markdown(content_md)

    subject = f"🍽️ Shared Recipe: {title}"
    
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = f"Meal Planner <{from_email}>"
    msg['To'] = ", ".join(recipients)
    
    image_cid = "recipe_image"
    final_img_src = image_url
    
    if image_url and not image_url.startswith('http'):
        final_img_src = f"cid:{image_cid}"

    html_body = f"""
    <html>
    <body style="font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background-color: #f8fafc; padding: 20px; color: #1e293b;">
        <div style="max-width: 800px; margin: 0 auto; background: white; padding: 40px; border-radius: 16px; box-shadow: 0 10px 25px rgba(0,0,0,0.05);">
            <div style="text-align: center; margin-bottom: 30px;">
                 <h1 style="color: #0f172a; margin: 0; font-size: 32px;">{title}</h1>
            </div>

            {f'<div style="margin-bottom: 30px; border-radius: 12px; overflow: hidden; height: 300px;"><img src="{final_img_src}" style="width: 100%; height: 100%; object-fit: cover;"></div>' if final_img_src else ''}
            
            <div style="line-height: 1.6; font-size: 16px;">
                {content_html}
            </div>
            
            <div style="margin-top: 40px; padding-top: 20px; border-top: 1px solid #e2e8f0; text-align: center;">
                <a href="{recipe_url}" style="display: inline-block; background: #2563eb; color: white; padding: 12px 24px; border-radius: 8px; text-decoration: none; font-weight: 600;">View in Meal Planner</a>
            </div>
            
            <p style="color: #64748b; font-size: 12px; text-align: center; margin-top: 40px;">
                Sent from your favorite Meal Planner app.
            </p>
        </div>
    </body>
    </html>
    """
    
    msg.set_content(html_body, subtype='html')
    
    if image_url and not image_url.startswith('http'):
        attach_inline_image(msg, image_url, image_cid, max_dim=1000)

    try:
        server, error = get_smtp_connection(config)
        if error:
            return False, error
        with server:
            server.send_message(msg)
        return True, "Email sent successfully."
    except Exception as e:
        traceback.print_exc()
        return False, f"Failed to send email: {e}"

def send_leftover_notification(leftover_data, action="created", recipients=None, base_url=None):
    """Sends a notification email when a leftover is created or about to expire."""
    if not recipients:
        return False, "No recipients."

    config = load_smtp_config()
    if not config:
        return False, "SMTP configuration not found."

    from_email = config.get('from_email', '').strip() or config.get('smtp', {}).get('username', '')
    
    if not base_url:
        base_url = os.environ.get('BASE_URL') or config.get('base_url', 'http://localhost:5000')
    
    base_url = base_url.rstrip('/')

    recipe_name = leftover_data.get('recipe_name', 'Unknown Dish')
    date_cooked = leftover_data.get('date_cooked', 'Unknown Date')
    filename = leftover_data.get('original_filename', '')
    recipe_url = f"{base_url}/recipe/{filename}" if filename else None
    
    # Days remaining for "expiring" action
    days_remaining = leftover_data.get('days_remaining')
    quantity = leftover_data.get('quantity', 1)

    if action == "expiring":
        subject = f"🛑 Expiring Soon: {recipe_name}"
        title_text = "Leftover Expiring Soon"
        body_intro = f"Your leftover <b>{recipe_name}</b> is about to go bad in {days_remaining} days!"
    else:
        subject = f"🥡 Leftover Saved: {recipe_name}"
        title_text = "New Leftover Logged"
        body_intro = f"A new leftover has been logged: <b>{recipe_name}</b>."

    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = f"Meal Planner <{from_email}>"
    msg['To'] = ", ".join(recipients)
    
    html_body = f"""
    <html>
    <body style="font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background-color: #f4f6f8; padding: 20px;">
        <div style="max-width: 600px; margin: 0 auto; background: white; padding: 30px; border-radius: 12px; box-shadow: 0 4px 15px rgba(0,0,0,0.05);">
            <h2 style="color: #2c3e50; margin-top: 0;">{title_text}</h2>
            <p style="color: #475569; font-size: 16px;">{body_intro}</p>
            
            <div style="margin: 20px 0; padding: 20px; border: 1px solid #eee; border-radius: 8px; background-color: #fafafa;">
                <p style="margin: 5px 0;"><b>Dish:</b> {recipe_name}</p>
                <p style="margin: 5px 0;"><b>Cooked:</b> {date_cooked}</p>
                <p style="margin: 5px 0;"><b>Quantity:</b> {quantity} serving(s)</p>
                {f'<p style="margin: 5px 0; color: #e74c3c;"><b>Days Remaining:</b> {days_remaining}</p>' if action == "expiring" else ''}
            </div>

            <div style="text-align: center; margin-top: 30px;">
                <a href="{base_url}/fridge" style="display: inline-block; background: #1a73e8; color: white; padding: 12px 24px; border-radius: 6px; text-decoration: none; font-weight: bold;">Open Fridge</a>
                {f'<br><br><a href="{recipe_url}" style="color: #1a73e8; text-decoration: none; font-size: 0.9em;">View Recipe Details</a>' if recipe_url else ''}
            </div>
            
            <hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;">
            <p style="color: #7f8c8d; font-size: 0.8em; text-align: center;">Meal Planner Notification</p>
        </div>
    </body>
    </html>
    """
    
    msg.set_content(html_body, subtype='html')

    try:
        server, error = get_smtp_connection(config)
        if error:
            return False, error
        with server:
            server.send_message(msg)
        return True, "Email sent successfully."
    except Exception as e:
        traceback.print_exc()
        return False, f"Failed to send email: {e}"