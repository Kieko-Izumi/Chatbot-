from flask import Flask, render_template, request, jsonify
import os
import time
import requests
import sqlite3
import logging
from datetime import datetime

app = Flask(__name__)

# Database file in the app folder
DB_PATH = os.path.join(os.path.dirname(__file__), "chat_history.db")

logging.basicConfig(level=logging.INFO)


def init_db():
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()
    except Exception as e:
        logging.exception("Failed to initialize DB: %s", e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def save_message(role: str, content: str):
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO messages (role, content, created_at) VALUES (?,?,?)",
            (role, content, datetime.utcnow().isoformat()),
        )
        conn.commit()
    except Exception:
        logging.exception("Failed to save message")
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_history(limit: int = 200):
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("SELECT role, content, created_at FROM messages ORDER BY id DESC LIMIT ?", (limit,))
        rows = cur.fetchall()
        # return oldest-first
        return [ {"role": r[0], "content": r[1], "created_at": r[2]} for r in reversed(rows) ]
    except Exception:
        logging.exception("Failed to read history")
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def pop_last_pair():
    """Remove the last user+bot pair (or last two messages) and return True if removed."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        # get last two ids
        cur.execute("SELECT id FROM messages ORDER BY id DESC LIMIT 2")
        rows = cur.fetchall()
        if not rows:
            return False
        ids = [r[0] for r in rows]
        cur.executemany("DELETE FROM messages WHERE id = ?", [(i,) for i in ids])
        conn.commit()
        return True
    except Exception:
        logging.exception("Failed to pop last pair")
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


@app.route("/", methods=["GET", "POST"])
def bot():
    return render_template("chatbot.html")


@app.route("/api/message", methods=["POST"])
def api_message():
    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip()
    if not message:
        return jsonify({"error": "No message provided"}), 400

    # save user message
    save_message("user", message)

    try:
        reply = get_bot_response(message)
    except requests.exceptions.Timeout:
        reply = "Request timed out while contacting model API."
    except requests.exceptions.RequestException as re:
        logging.exception("Model API request failed: %s", re)
        reply = "Model API error: %s" % str(re)
    except Exception as e:
        logging.exception("Unexpected error getting bot response: %s", e)
        reply = "Internal error while generating reply."

    # persist bot reply (even if error text)
    save_message("bot", reply)

    return jsonify({"reply": reply})


@app.route("/api/history", methods=["GET"])
def api_history():
    try:
        limit = int(request.args.get('limit', 200))
    except Exception:
        limit = 200
    history = get_history(limit=limit)
    return jsonify({"messages": history})


@app.route("/api/undo", methods=["POST"])
def api_undo():
    ok = pop_last_pair()
    if not ok:
        return jsonify({"error": "Nothing to undo"}), 400
    return jsonify({"ok": True})


def get_bot_response(message: str) -> str:
    """Return a bot response.

    If environment variables `GROK_API_URL` or `LLAMA_API_URL` are set the code will
    attempt to POST to those endpoints. Otherwise a simulated response is returned.
    """
    grok_url = os.getenv("GROK_API_URL")
    llama_url = os.getenv("LLAMA_API_URL")

    headers = {"Content-Type": "application/json"}
    # Try Grok-style API first
    if grok_url:
        r = requests.post(grok_url, json={"input": message}, headers=headers, timeout=15)
        r.raise_for_status()
        try:
            return r.json().get("reply") or r.text
        except Exception:
            return r.text

    # Try Llama-style API
    if llama_url:
        r = requests.post(llama_url, json={"prompt": message}, headers=headers, timeout=15)
        r.raise_for_status()
        try:
            return r.json().get("response") or r.text
        except Exception:
            return r.text

    # Fallback: simulated reply with a short delay
    time.sleep(1)
    return "Simulated response: " + message[::-1]


if __name__ == "__main__":
    init_db()
    app.run(debug=True)