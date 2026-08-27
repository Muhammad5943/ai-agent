import streamlit as st
import base64

# streamlit-paste-button adalah komponen pihak ketiga dan hanya dipakai untuk SATU
# kemudahan: menempel gambar dari clipboard. Sebelum ini ia diimpor di tingkat modul
# tanpa penjaga, sehingga paket yang tidak terpasang menjatuhkan SELURUH aplikasi
# dengan ModuleNotFoundError di app.py:8 — bukan hanya mematikan tombolnya.
# File uploader di bawah tetap menerima gambar tanpa paket ini.
try:
    from streamlit_paste_button import paste_image_button
except ImportError:
    paste_image_button = None

def render_file_uploader() -> tuple[list[dict], list[dict]]:
    """
    Menampilkan file uploader dan memproses file gambar/teks yang diunggah.
    Mengembalikan tuple (attached_images, attached_text_files).
    """
    st.markdown("---")
    upload_cols = st.columns([3, 1])
    with upload_cols[0]:
        uploaded_files = st.file_uploader(
            "���📎 Lampirkan File (Gambar untuk multimodal, atau file teks)",
            type=["png", "jpg", "jpeg", "gif", "webp", "txt", "py", "js", "md", "json"],
            accept_multiple_files=True,
            help="Upload gambar untuk analisis vision, atau file teks untuk dibaca AI"
        )
    
    attached_images = []
    attached_text_files = []
    
    if uploaded_files:
        for uploaded_file in uploaded_files:
            file_type = uploaded_file.type
            file_bytes = uploaded_file.getvalue()
            
            if file_type.startswith("image/"):
                # Encode image to base64 for multimodal
                base64_image = base64.b64encode(file_bytes).decode('utf-8')
                mime_type = file_type
                attached_images.append({
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{mime_type};base64,{base64_image}"
                    }
                })
                st.image(uploaded_file, caption=f"���📷 {uploaded_file.name}", width=200)
            else:
                # Text file - read content
                try:
                    text_content = file_bytes.decode('utf-8', errors='ignore')
                    attached_text_files.append({
                        "name": uploaded_file.name,
                        "content": text_content
                    })
                    with st.expander(f"📄 {uploaded_file.name}"):
                        st.code(text_content[:1000] + ("..." if len(text_content) > 1000 else ""), language="text")
                except Exception:
                    st.warning(f"Tidak dapat membaca {uploaded_file.name}")
    
    # Paste button for clipboard image — hanya bila komponennya terpasang.
    if paste_image_button is None:
        st.caption(
            "📋 Tempel dari clipboard tidak tersedia — paket `streamlit-paste-button` "
            "belum terpasang (`pip install streamlit-paste-button`). "
            "Gambar tetap bisa dikirim lewat file uploader di atas."
        )
    else:
        pasted_data = paste_image_button(label="📋 Tempel Gambar dari Clipboard", key="paste_button")
        if pasted_data.image_data is not None:
            # Convert PIL Image to bytes
            import io
            img_byte_arr = io.BytesIO()
            pasted_data.image_data.save(img_byte_arr, format='PNG')
            img_bytes = img_byte_arr.getvalue()

            base64_image = base64.b64encode(img_bytes).decode('utf-8')
            attached_images.append({
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/png;base64,{base64_image}"
                }
            })
            st.image(pasted_data.image_data, caption="📷 Gambar dari Clipboard", width=200)
    
    st.markdown("---")
    return attached_images, attached_text_files

def render_chat_history(messages: list[dict]):
    """
    Menampilkan seluruh riwayat percakapan.
    """
    for msg in messages:
        role = msg["role"]
        # Skip system messages in UI
        if role == "system":
            continue
            
        content = msg.get("content", "")
        
        # Sembunyikan tool response / internal messages dari rendering chat utama
        if role == "tool":
            continue
            
        if role == "user":
            if isinstance(content, list):
                text_parts = [p["text"] for p in content if p.get("type") == "text"]
                st.chat_message("user").write("\n".join(text_parts))
            else:
                st.chat_message("user").write(content)
        elif role == "assistant" and content:
            st.chat_message("assistant").write(content)
