from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse
from passlib.hash import pbkdf2_sha256
import uvicorn
import sqlite3
import json
from datetime import datetime
import os

app = FastAPI()

# Track WebSocket connections per room: {incident_id: [WebSocket, ...]}
active_rooms = {}

def get_db_connection():
    conn = sqlite3.connect('database.db')
    conn.row_factory = sqlite3.Row # Enables column name access
    return conn

# 1. Signup Logic
@app.post("/signup")
async def signup(request: Request):
    data = await request.json()
    hashed = pbkdf2_sha256.hash(data['password'])
    
    db = get_db_connection()
    try:
        db.execute("INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                   (data['username'], hashed, data['role']))
        db.commit()
    except sqlite3.IntegrityError:
        db.close()
        return {"status": "fail", "message": "Username already exists"}
    db.close()
    return {"status": "User created"}

# 2. Login Logic
@app.post("/login")
async def login(request: Request):
    data = await request.json()
    db = get_db_connection()
    cursor = db.cursor()
    cursor.execute("SELECT * FROM users WHERE username = ?", (data['username'],))
    user = cursor.fetchone()
    db.close()
    
    if user and pbkdf2_sha256.verify(data['password'], user['password_hash']):
        return {"status": "success", "role": user['role'], "user_id": user['id']}
    
    return {"status": "fail", "message": "Invalid credentials"}

# SOS Update logic (Adapting for new schema)
@app.post("/sos")
async def trigger_sos(request: Request):
    data = await request.json()
    user_id = data.get('user_id', None) # Might be None for anonymous guests
    title = f"SOS Alert: {data.get('type')} at {data.get('location')}"
    
    db = get_db_connection()
    cursor = db.cursor()
    cursor.execute("INSERT INTO incidents (title, created_by, status) VALUES (?, ?, ?)", 
                   (title, user_id, 'open'))
    inc_id = cursor.lastrowid
    db.commit()
    db.close()
    
    return {"status": "success", "id": inc_id}

# Database helper for messages
def save_message_to_db(incident_id, sender_id, content):
    db = get_db_connection()
    db.execute("INSERT INTO messages (incident_id, sender_id, content) VALUES (?, ?, ?)", 
               (incident_id, sender_id, content))
    db.commit()
    db.close()

# 3. Real-time Message Sync (Incident Rooms)
@app.websocket("/chat/{incident_id}")
async def chat_room(websocket: WebSocket, incident_id: int):
    await websocket.accept()
    
    # Register connection to this specific room
    if incident_id not in active_rooms:
        active_rooms[incident_id] = []
    active_rooms[incident_id].append(websocket)
    
    db = get_db_connection()
    cursor = db.cursor()
    
    # Get the location from incident title: "SOS Alert: type at Location"
    cursor.execute("SELECT title FROM incidents WHERE id = ?", (incident_id,))
    inc_row = cursor.fetchone()
    inc_loc = inc_row['title'].split(' at ')[-1] if (inc_row and ' at ' in inc_row['title']) else "Unknown Room"
    
    cursor.execute("""
        SELECT m.*, u.username, u.role 
        FROM messages m 
        LEFT JOIN users u ON m.sender_id = u.id 
        WHERE m.incident_id = ? ORDER BY m.created_at ASC
    """, (incident_id,))
    
    history = []
    for row in cursor.fetchall():
        d = dict(row)
        if d.get('role') == 'guest':
            d['username'] = f"{d.get('username')} - {inc_loc}"
        elif d.get('role') == 'responder':
            d['username'] = f"Responder ({d.get('username')})"
        history.append(d)
        
    db.close()
    
    await websocket.send_json(history)
    
    try:
        while True:
            # Receive new message from client
            msg_data = await websocket.receive_text()
            msg = json.loads(msg_data)
            
            # Save to DB
            sender_id = msg.get('sender_id')
            save_message_to_db(incident_id, sender_id, msg.get('content'))
            
            # Fetch real user securely from DB (fixes browser cache 'Unknown' bug)
            db2 = get_db_connection()
            cur = db2.cursor()
            cur.execute("SELECT username, role FROM users WHERE id = ?", (sender_id,))
            u_row = cur.fetchone()
            db2.close()
            
            raw_user = u_row['username'] if u_row else 'Unknown'
            raw_role = u_row['role'] if u_row else 'Unknown'
            fmt_username = raw_user
            if raw_role == 'guest':
                fmt_username = f"{raw_user} - {inc_loc}"
            elif raw_role == 'responder':
                fmt_username = f"Responder ({raw_user})"
                
            # Broadcast to everyone else in the room
            broadcast_msg = json.dumps({
                "incident_id": incident_id,
                "sender_id": msg.get('sender_id'),
                "username": fmt_username,
                "role": raw_role,
                "content": msg.get('content'),
                "created_at": str(datetime.now())
            })
            
            for connection in active_rooms[incident_id]:
                await connection.send_text(broadcast_msg)
                
    except WebSocketDisconnect:
        active_rooms[incident_id].remove(websocket)
        if len(active_rooms[incident_id]) == 0:
            del active_rooms[incident_id]

EVACUATION_ACTIVE = False

@app.post("/api/evacuation")
async def set_evacuation(request: Request):
    global EVACUATION_ACTIVE
    data = await request.json()
    EVACUATION_ACTIVE = data.get("active", False)
    return {"status": "success"}

@app.get("/api/evacuation-status")
async def get_evacuation_status():
    return {"active": EVACUATION_ACTIVE}

@app.get("/api/incidents")
async def get_incidents():
    db = get_db_connection()
    cursor = db.cursor()
    cursor.execute("SELECT * FROM incidents WHERE status != 'resolved' ORDER BY id DESC")
    incidents = [dict(row) for row in cursor.fetchall()]
    db.close()
    return incidents

@app.get("/api/guest/incidents/{user_id}")
async def get_guest_incidents(user_id: int):
    db = get_db_connection()
    cursor = db.cursor()
    cursor.execute("SELECT * FROM incidents WHERE created_by = ? AND status != 'resolved' ORDER BY id DESC", (user_id,))
    incidents = [dict(row) for row in cursor.fetchall()]
    db.close()
    return incidents

@app.post("/api/incidents/{incident_id}/resolve")
async def resolve_incident(incident_id: int):
    db = get_db_connection()
    db.execute("UPDATE incidents SET status = 'resolved' WHERE id = ?", (incident_id,))
    db.commit()
    db.close()
    return {"status": "success"}

@app.get("/")
async def root():
    return RedirectResponse(url="/ui/login.html")

app.mount("/ui", StaticFiles(directory="./static"), name="static")

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False)
