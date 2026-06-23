from flask import Flask, request, jsonify, render_template, Response
from ollama_client import chat, list_models
import json
import uuid

app = Flask(__name__)

# Simpan histori sesi di memory
sessions = {}

SYSTEM_PROMPT = "Kamu adalah AI Agent spesialis coding. Bantu user menulis dan memperbaiki kode dengan reasoning yang kuat."

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/models", methods=["GET"])
def get_models():
    return jsonify({"models": list_models()})

@app.route("/api/chat", methods=["POST"])
def chat_endpoint():
    data = request.json
    session_id = data.get("session_id", str(uuid.uuid4()))
    user_message = data.get("message", "")
    model = data.get("model", "qwen-coder:32b")
    
    if session_id not in sessions:
        sessions[session_id] = [{"role": "system", "content": SYSTEM_PROMPT}]
    
    sessions[session_id].append({"role": "user", "content": user_message})
    
    def generate():
        full_response = ""
        for chunk in chat(sessions[session_id], model=model):
            full_response += chunk
            yield f"data: {json.dumps({'chunk': chunk})}\n\n"
        
        sessions[session_id].append({"role": "assistant", "content": full_response})
        yield f"data: {json.dumps({'done': True, 'session_id': session_id})}\n\n"
    
    return Response(generate(), mimetype="text/event-stream")

@app.route("/api/reset", methods=["POST"])
def reset():
    session_id = request.json.get("session_id")
    if session_id in sessions:
        del sessions[session_id]
    return jsonify({"status": "success"})

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
