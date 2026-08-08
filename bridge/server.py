import http.server
import json
import sys

PORT = 8000

class BridgeHandler(http.server.SimpleHTTPRequestHandler):
    def do_POST(self):
        content_length = int(self.headers['Content-Length'])
        post_data = self.rfile.read(content_length)
        data = json.loads(post_data)
        
        # Ini adalah titik di mana pesan dari VS Code akan diterima
        user_message = data.get("message", "")
        print(f"Received from Extension: {user_message}")

        # Di sini nantinya kita hubungkan ke fungsi utama AJ-Bot
        response_text = f"AJ-Bot received your message: '{user_message}'. I am processing this in the background."
        
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps({"status": "success", "reply": response_text}).encode())

if __name__ == "__main__":
    print(f"Bridge Server running on port {PORT}...")
    server = http.server.HTTPServer(('localhost', PORT), BridgeHandler)
    server.serve_forever()
