import os
import json
from datetime import datetime
from dotenv import load_dotenv

# Load env before imports that use it
load_dotenv()

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request, Depends, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from filler_service import GFormFiller, BrowserManager
from auth import oauth, get_user, require_login, SECRET_KEY

import sys
try:
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)
except:
    pass

# Simple JSON Database for User Tracking
USER_DB_FILE = "user_db.json"

def load_users():
    if os.path.exists(USER_DB_FILE):
        try:
            with open(USER_DB_FILE, "r") as f:
                return json.load(f)
        except:
            return {}
    return {}

def save_users(users):
    with open(USER_DB_FILE, "w") as f:
        json.dump(users, f, indent=4)

def update_user_login(user_info):
    users = load_users()
    email = user_info.get('email')
    if not email:
        return
        
    if email not in users:
        users[email] = {
            "name": user_info.get('name', 'Unknown'),
            "picture": user_info.get('picture', ''),
            "first_login": datetime.now().isoformat(),
            "forms_filled": 0
        }
    users[email]["last_login"] = datetime.now().isoformat()
    # Update latest info
    users[email]["name"] = user_info.get('name', users[email]["name"])
    users[email]["picture"] = user_info.get('picture', users[email]["picture"])
    save_users(users)

def increment_usage(email):
    users = load_users()
    if email in users:
        users[email]["forms_filled"] = users[email].get("forms_filled", 0) + 1
        save_users(users)

app = FastAPI()
# https_only=False to ensure cookie is sent even if proxy headers are wonky
# same_site='lax' is still good practice
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY, https_only=False, same_site="lax")

# Mount static files
# Mount static files
app.mount("/static", StaticFiles(directory="static"), name="static")

templates = Jinja2Templates(directory="templates")

# VNC Proxy
import asyncio
import websockets
from filler_service import DisplayAllocator

@app.websocket("/vnc_ws")
@app.websocket("/vnc/vnc_ws")
async def vnc_proxy_endpoint(websocket: WebSocket):
    import sys
    
    # 1. Get User Session
    session = websocket.scope.get("session", {})
    user = session.get("user")
    
    # Allow anonymous purely for debug if needed, but for multi-tenant we need user
    # If no user, maybe default to slot 0 (Display :10/5910) or Error?
    # Security: If no user, REJECT.
    if not user:
        await websocket.close(code=1008) # Policy Violation
        return

    email = user.get("email")
    
    # 2. Get Assigned Display/Port
    display = DisplayAllocator.get_display(email) # e.g. ":10"
    port = 5900 + int(display.replace(":", ""))
    
    sys.stderr.write(f"VNC: User {email} connecting to Display {display} (Port {port})...\n")
    sys.stderr.flush()
    
    # 3. Handle Protocols
    protocols = websocket.headers.get("sec-websocket-protocol", "").split(",")
    # sys.stderr.write(f"VNC: Client protocols: {protocols}\n")
    
    chosen_protocol = None
    for p in protocols:
        p = p.strip()
        if p in ['binary', 'base64']:
            chosen_protocol = p
            break
            
    await websocket.accept(subprotocol=chosen_protocol)
    sys.stderr.write(f"VNC: Accepted with protocol {chosen_protocol}\n")
    
    # 4. Bridge WebSocket <-> TCP (x11vnc)
    try:
        reader, writer = await asyncio.open_connection("localhost", port)
        
        async def forward_ws_to_tcp():
            try:
                while True:
                    data = await websocket.receive_bytes()
                    writer.write(data)
                    await writer.drain()
            except Exception as e:
                # sys.stderr.write(f"WS->TCP Error: {e}\n")
                pass

        async def forward_tcp_to_ws():
            try:
                while True:
                    data = await reader.read(4096)
                    if not data:
                        break
                    await websocket.send_bytes(data)
            except Exception as e:
                # sys.stderr.write(f"TCP->WS Error: {e}\n")
                pass

        await asyncio.gather(forward_ws_to_tcp(), forward_tcp_to_ws())
        
    except Exception as e:
        sys.stderr.write(f"VNC Proxy Error: {e}\n")
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except:
             pass
    
    sys.stderr.write("VNC: Connection closed.\n")
    sys.stderr.flush()

# Mount noVNC (only if exists - mostly for Docker)
if os.path.exists("/opt/novnc"):
    app.mount("/vnc", StaticFiles(directory="/opt/novnc", html=True), name="vnc")

@app.get("/login")
async def login(request: Request):
    print("DEBUG: /login headers:", request.headers)
    redirect_uri = request.url_for('auth')
    # Force HTTPS if using ngrok/public URL (fix for redirect_uri_mismatch)
    if "ngrok" in str(redirect_uri) or "hf.space" in str(redirect_uri):
        redirect_uri = str(redirect_uri).replace("http://", "https://")
    print(f"DEBUG: Redirect URI: {redirect_uri}")
    return await oauth.google.authorize_redirect(request, redirect_uri)

@app.get("/auth")
async def auth(request: Request):
    print("DEBUG: /auth headers:", request.headers)
    print("DEBUG: Session (pre-token):", request.session)
    try:
        token = await oauth.google.authorize_access_token(request)
        user = token.get('userinfo')
        if user:
            request.session['user'] = dict(user)
            update_user_login(dict(user))
        return RedirectResponse(url='/')
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JSONResponse({"error": str(e)}, status_code=400)

# @app.get("/dev_login")
# async def dev_login(request: Request):
#     # Enable dev login for local testing
#     dev_user = {
#         "name": "Developer",
#         "email": "dev@example.com",
#         "picture": "",
#         "verified_email": True
#     }
#     request.session['user'] = dev_user
#     update_user_login(dev_user)
#     return RedirectResponse(url='/')

@app.get("/logout")
async def logout(request: Request):
    request.session.pop('user', None)
    return RedirectResponse(url='/')

@app.get("/", response_class=HTMLResponse)
async def get(request: Request):
    user = get_user(request)
    if not user:
        return templates.TemplateResponse("login.html", {"request": request})
    return templates.TemplateResponse("index.html", {"request": request, "user": user})

@app.get("/browser/status")
async def get_browser_status(user: dict = Depends(require_login)):
    manager = BrowserManager.get_instance(user['email'])
    return JSONResponse({"is_open": manager.is_open()})

@app.post("/browser/open")
async def open_browser(user: dict = Depends(require_login)):
    manager = BrowserManager.get_instance(user['email'])
    try:
        await manager.launch_browser()
        return JSONResponse({"status": "success", "message": "Browser opened"})
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

@app.websocket("/ws/fill")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    
    try:
        data = await websocket.receive_json()
        url = data.get("url")
        api_key = data.get("api_key") or os.getenv("GEMINI_API_KEY")
        user_email = data.get("user_email")
        
        if not url:
            await websocket.send_json({"type": "error", "message": "URL is required"})
            return
            
        if user_email:
            increment_usage(user_email)

        filler = GFormFiller(api_key, user_email)
        await filler.analyze_and_fill(url, websocket)
        
        await websocket.send_json({"type": "complete", "message": "Form filling complete! Verify in the remote browser."})
        
    except WebSocketDisconnect:
        print("Client disconnected")
    except Exception as e:
        await websocket.send_json({"type": "error", "message": str(e)})

@app.get("/debug_session")
async def debug_session(request: Request):
    print("DEBUG: /debug_session headers:", request.headers)
    count = request.session.get("count", 0) + 1
    request.session["count"] = count
    print(f"DEBUG: Session Count: {count}")
    return JSONResponse({"count": count, "session": request.session})

@app.get("/admin", response_class=HTMLResponse)
async def admin_dashboard(request: Request):
    user = request.session.get('user')
    if not user:
        return RedirectResponse(url='/')
    
    # Simple Admin Check
    admin_emails = os.getenv("ADMIN_EMAILS", "").split(",")
    # Allow dev_user if explicitly in list or if list is empty (for testing)? 
    # Better: Allow dev_user if in list OR if it's the dev_user and we are in dev mode (implied by usage)
    # For now, stick to the logic: must be in ADMIN_EMAILS.
    
    if user['email'] not in admin_emails:
         return HTMLResponse("<h1>Access Denied</h1><p>You are not an admin.</p>", status_code=403)

    users_data = load_users()
    return templates.TemplateResponse("admin.html", {"request": request, "users": users_data, "user": user})
