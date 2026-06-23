#!/usr/bin/env python3
"""
Test script untuk memverifikasi koneksi Ollama dan fitur multimodal.
Jalankan: python test_ollama.py
"""

import requests
import json
import base64
import sys

OLLAMA_BASE_URL = "http://localhost:11434"

def test_connection():
    """Test koneksi ke Ollama."""
    print("🔄 Testing Ollama connection...")
    try:
        resp = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=5)
        resp.raise_for_status()
        models = resp.json().get("models", [])
        print(f"✅ Ollama terhubung!")
        print(f"📦 Model yang tersedia:")
        for m in models:
            print(f"   • {m['name']}")
        return True
    except requests.exceptions.ConnectionError:
        print("❌ Tidak dapat terhubung ke Ollama.")
        print("   Pastikan Ollama sudah berjalan dengan: ollama serve")
        return False
    except Exception as e:
        print(f"❌ Error: {e}")
        return False

def test_chat(model="qwen2.5-coder:32b"):
    """Test chat sederhana dengan Ollama."""
    print(f"\n🔄 Testing chat dengan model: {model}")
    
    url = f"{OLLAMA_BASE_URL}/api/chat"
    payload = {
        "model": model,
        "messages": [
            {"role": "user", "content": "Halo! Siapa kamu?"}
        ],
        "stream": False
    }
    
    try:
        resp = requests.post(url, json=payload, timeout=30)
        resp.raise_for_status()
        result = resp.json()
        content = result["message"]["content"]
        print(f"✅ Chat berhasil!")
        print(f"🤖 Response: {content[:200]}...")
        return True
    except Exception as e:
        print(f"❌ Chat failed: {e}")
        return False

def test_vision(model="llava:latest"):
    """Test vision/multimodal dengan gambar dummy."""
    print(f"\n🔄 Testing vision dengan model: {model}")
    print("   (Membutuhkan model vision seperti llava, bakllava, moondream)")
    
    # Buat gambar base64 sederhana (1x1 pixel PNG merah)
    # Ini hanya untuk test API, bukan analisis beneran
    dummy_png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    
    url = f"{OLLAMA_BASE_URL}/api/chat"
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": "Apa warna di gambar ini?",
                "images": [dummy_png]
            }
        ],
        "stream": False
    }
    
    try:
        resp = requests.post(url, json=payload, timeout=30)
        if resp.status_code == 404:
            print(f"⚠️  Model {model} tidak ditemukan. Install dengan: ollama pull {model}")
            return False
        resp.raise_for_status()
        result = resp.json()
        content = result["message"]["content"]
        print(f"✅ Vision berhasil!")
        print(f"🤖 Response: {content[:200]}...")
        return True
    except Exception as e:
        print(f"❌ Vision test failed: {e}")
        return False

def test_tools(model="qwen2.5-coder:32b"):
    """Test tool calling."""
    print(f"\n🔄 Testing tool calling dengan model: {model}")
    
    tools = [
        {
            "type": "function",
            "function": {
                "name": "get_weather",
                "description": "Get weather info",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "location": {"type": "string"}
                    },
                    "required": ["location"]
                }
            }
        }
    ]
    
    url = f"{OLLAMA_BASE_URL}/api/chat"
    payload = {
        "model": model,
        "messages": [
            {"role": "user", "content": "Cuaca di Jakarta hari ini?"}
        ],
        "tools": tools,
        "stream": False
    }
    
    try:
        resp = requests.post(url, json=payload, timeout=30)
        resp.raise_for_status()
        result = resp.json()
        
        if "tool_calls" in result["message"]:
            print(f"✅ Tool calling didukung!")
            print(f"🔧 Tools: {json.dumps(result['message']['tool_calls'], indent=2)}")
        else:
            print(f"ℹ️  Model tidak menggunakan tool calling (response biasa)")
            print(f"🤖 Response: {result['message']['content'][:200]}...")
        return True
    except Exception as e:
        print(f"❌ Tool test failed: {e}")
        return False

def main():
    print("=" * 60)
    print("🧪 OLLAMA TEST SUITE")
    print("=" * 60)
    
    # Test 1: Connection
    if not test_connection():
        print("\n💡 Install Ollama: https://ollama.com/download")
        print("💡 Jalankan: ollama serve")
        sys.exit(1)
    
    # Get available models
    try:
        resp = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=5)
        models = [m["name"] for m in resp.json().get("models", [])]
    except:
        models = []
    
    if not models:
        print("\n⚠️  Tidak ada model yang terinstall.")
        print("💡 Install model: ollama pull qwen2.5-coder:32b")
        sys.exit(1)
    
    # Test 2: Chat dengan model coder (jika ada)
    coder_models = [m for m in models if "coder" in m.lower() or "qwen" in m.lower()]
    if coder_models:
        test_chat(coder_models[0])
    else:
        test_chat(models[0])
    
    # Test 3: Vision (jika ada model vision)
    vision_models = [m for m in models if any(v in m.lower() for v in ["llava", "bakllava", "moondream", "cogvlm"])]
    if vision_models:
        test_vision(vision_models[0])
    else:
        print("\n⚠️  Tidak ada model vision.")
        print("💡 Install: ollama pull llava:latest")
    
    # Test 4: Tools
    if coder_models:
        test_tools(coder_models[0])
    else:
        test_tools(models[0])
    
    print("\n" + "=" * 60)
    print("✅ TEST SELESAI")
    print("=" * 60)
    print("\n🚀 Jalankan AI Agent:")
    print("   streamlit run app.py")

if __name__ == "__main__":
    main()
