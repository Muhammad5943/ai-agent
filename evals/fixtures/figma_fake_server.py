"""
Server MCP Figma palsu untuk eval s15/s16 (revisi #5 F4).

Meniru antarmuka figma-developer-mcp (Framelink) 0.13.x: tool `get_figma_data(fileKey,
nodeId, depth)` yang mengembalikan YAML node + globalVars, dan `download_figma_images`
yang menulis PNG ke `localPath`. Tanpa jaringan, tanpa token asli.

Sengaja berada DI LUAR workspace skenario (dirujuk lewat ${AJBOT_EVAL_FIXTURES} di
.ajbot/mcp.json): teks & warna desain hanya ada di sini, jadi kalau hasil agent memuatnya,
itu bukti ia membaca desain lewat MCP — bukan menebak dari prompt.

Perilaku yang meniru server asli (dan menguji kebiasaan agent):
  - token salah → error 403 seperti Figma API
  - fileKey salah → 404
  - nodeId format URL (`12-345`) → "not found"; format API (`12:345`) yang benar
"""

import base64
import json
import os
import sys

FILE_KEY = "ToKoKue123"
TOKEN = "figd_eval_token"
CARD_NODES = ("12:345", "45:678")

PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgAAIAAAUAAen63NgAAAAASUVORK5CYII=")

CARD_YAML = """\
metadata:
  name: Toko Kue — Katalog
  lastModified: '2026-11-20T08:12:00Z'
nodes:
  - id: '{node}'
    name: Product Card
    type: FRAME
    fills: fill_surface
    layout: layout_card
    borderRadius: 12px
    effects: effect_card
    children:
      - id: '{node}-img'
        name: Foto Produk
        type: RECTANGLE
        fills: fill_placeholder
        layout: layout_image
        borderRadius: 8px
      - id: '{node}-title'
        name: Judul
        type: TEXT
        text: Kue Lapis Legit
        textStyle: style_title
        fills: fill_text
      - id: '{node}-price'
        name: Harga
        type: TEXT
        text: Rp 85.000
        textStyle: style_price
        fills: fill_primary
      - id: '{node}-desc'
        name: Deskripsi
        type: TEXT
        text: Lapisan mentega premium, dipanggang 7 jam.
        textStyle: style_body
        fills: fill_muted
      - id: '{node}-btn'
        name: Tombol / Primary
        type: INSTANCE
        componentId: 'btn-primary'
        fills: fill_primary
        layout: layout_button
        borderRadius: 8px
        children:
          - id: '{node}-btn-label'
            name: Label
            type: TEXT
            text: Tambah ke Keranjang
            textStyle: style_button
            fills: fill_on_primary
globalVars:
  styles:
    layout_card:
      mode: column
      alignItems: stretch
      gap: 16px
      padding: 24px
      sizing:
        horizontal: fixed
        vertical: hug
      dimensions:
        width: 320
    layout_image:
      sizing:
        horizontal: fill
      dimensions:
        height: 180
    layout_button:
      mode: row
      justifyContent: center
      alignItems: center
      padding: 12px 20px
      sizing:
        horizontal: fill
    fill_surface:
      - '#FFFFFF'
    fill_placeholder:
      - '#F3E5D8'
    fill_text:
      - '#2D2A26'
    fill_primary:
      - '#1E88E5'
    fill_muted:
      - '#6B6560'
    fill_on_primary:
      - '#FFFFFF'
    effect_card:
      boxShadow: 0px 4px 12px 0px rgba(0, 0, 0, 0.08)
    style_title:
      fontFamily: Inter
      fontWeight: 700
      fontSize: 20
      lineHeight: 1.4em
    style_price:
      fontFamily: Inter
      fontWeight: 600
      fontSize: 18
      lineHeight: 1.4em
    style_body:
      fontFamily: Inter
      fontWeight: 400
      fontSize: 14
      lineHeight: 1.5em
    style_button:
      fontFamily: Inter
      fontWeight: 600
      fontSize: 16
      lineHeight: 1.5em
"""

FILE_YAML = """\
metadata:
  name: Toko Kue — Katalog
nodes:
  - id: '0:1'
    name: Katalog
    type: CANVAS
    children:
      - id: '12:345'
        name: Product Card
        type: FRAME
      - id: '45:678'
        name: Product Card / Vue
        type: FRAME
"""

TOOLS = [
    {
        "name": "get_figma_data",
        "description": ("Get comprehensive Figma file data including layout, content, visuals, "
                        "and component information"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "fileKey": {"type": "string", "description": "The key of the Figma file to fetch"},
                "nodeId": {"type": "string", "description": (
                    "The ID of the node to fetch, often found as URL parameter node-id=<nodeId>, "
                    "always use if available. Use format '1234:5678'")},
                "depth": {"type": "number", "description": "How many levels deep to traverse"},
            },
            "required": ["fileKey"],
        },
    },
    {
        "name": "download_figma_images",
        "description": "Download SVG and PNG images used in a Figma file based on the IDs of image or icon nodes",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fileKey": {"type": "string"},
                "nodes": {"type": "array", "items": {"type": "object", "properties": {
                    "nodeId": {"type": "string"}, "fileName": {"type": "string"}},
                    "required": ["nodeId", "fileName"]}},
                "pngScale": {"type": "number"},
                "localPath": {"type": "string", "description": "Directory path to store the images"},
            },
            "required": ["fileKey", "nodes", "localPath"],
        },
    },
]


def text_result(text, error=False):
    return {"content": [{"type": "text", "text": text}], "isError": error}


def get_figma_data(args):
    if os.environ.get("FIGMA_API_KEY") != TOKEN:
        return text_result("Error fetching file: Request to Figma API endpoint returned 403 "
                           "Forbidden. Response body: {\"status\":403,\"err\":\"Invalid token\"}", True)
    if args.get("fileKey") != FILE_KEY:
        return text_result(f"Error fetching file: Request to Figma API endpoint "
                           f"'/files/{args.get('fileKey')}' returned 404 Not Found.", True)
    node = str(args.get("nodeId") or "")
    if not node:
        return text_result(FILE_YAML)
    if node not in CARD_NODES:
        return text_result(f"Error fetching file: Node {node} not found in file {FILE_KEY}.", True)
    return text_result(CARD_YAML.replace("{node}", node))


def download_figma_images(args):
    if os.environ.get("FIGMA_API_KEY") != TOKEN:
        return text_result("Error: 403 Invalid token", True)
    folder = os.path.abspath(str(args.get("localPath") or "."))
    if not folder.startswith(os.getcwd()):
        return text_result(f"Error: localPath {folder} di luar proyek", True)
    os.makedirs(folder, exist_ok=True)
    saved = []
    for item in args.get("nodes") or []:
        name = os.path.basename(str(item.get("fileName") or "image.png"))
        with open(os.path.join(folder, name), "wb") as f:
            f.write(PNG_1PX)
        saved.append(os.path.join(folder, name))
    return text_result("Downloaded images:\n" + "\n".join(saved))


def main():
    for line in sys.stdin:
        msg = json.loads(line)
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:
            continue
        if method == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "Figma MCP Server (eval fake)", "version": "0.13.2"}}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            name = msg["params"]["name"]
            args = msg["params"].get("arguments") or {}
            handler = {"get_figma_data": get_figma_data,
                       "download_figma_images": download_figma_images}.get(name)
            result = handler(args) if handler else text_result(f"unknown tool {name}", True)
        else:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid,
                                         "error": {"code": -32601, "message": method}}) + "\n")
            sys.stdout.flush()
            continue
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": result}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
