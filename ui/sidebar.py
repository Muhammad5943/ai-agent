import streamlit as st
import os
from ui.state import clear_chat_history
from core.config import OLLAMA_BASE_URL, DEFAULT_WORKSPACE, OPENROUTER_MODELS, NVIDIA_NIM_MODELS

def render_sidebar(ollama_provider) -> dict:
    """
    Merender sidebar dan mengembalikan semua variabel konfigurasi.
    """
    config = {}
    
    with st.sidebar:
        st.markdown("### ⚙️ Konfigurasi API & Model")
        
        provider = st.selectbox(
            "Pilih Provider API",
            ["Ollama Local", "OpenRouter", "Groq", "NVIDIA NIM"],
            index=0,
            help="Pilih Ollama Local untuk model di laptop Anda tanpa API key"
        )
        
        config["provider"] = provider
        
        # Provider-specific configuration
        if provider == "Ollama Local":
            config["api_key"] = "ollama-local"  # Dummy key
            config["api_base"] = OLLAMA_BASE_URL
            
            # List available Ollama models
            ollama_models = ollama_provider.list_models()
            if ollama_models:
                selected_model = st.selectbox("Pilih Model Ollama", ollama_models)
            else:
                st.warning("⚠️ Tidak dapat terhubung ke Ollama. Pastikan Ollama berjalan.")
                selected_model = st.text_input("Nama Model Ollama", value="qwen2.5-coder:32b")
            
            custom_model = st.text_input("Atau gunakan model kustom", placeholder="contoh: llama3.2:3b")
            config["model_name"] = custom_model if custom_model else selected_model
            
            st.info("💡 Ollama berjalan di localhost:11434 - Tidak perlu API key!")
            
            # Check Ollama connection
            if ollama_models:
                st.success("✅ Ollama terhubung")
            else:
                st.error("❌ Tidak dapat terhubung ke Ollama")
                st.caption("Jalankan: `ollama serve` di terminal")
                
        elif provider == "OpenRouter":
            config["api_base"] = "https://openrouter.ai/api/v1"
            default_key = os.getenv("OPENROUTER_API_KEY", "")
            config["api_key"] = st.text_input("API Key OpenRouter", value=default_key, type="password")
            
            selected_model = st.selectbox("Pilih Model AI", OPENROUTER_MODELS)
            custom_model = st.text_input("Atau gunakan model kustom")
            config["model_name"] = custom_model if custom_model else selected_model

        elif provider == "Groq":
            config["api_base"] = "https://api.groq.com/openai/v1"
            default_key = os.getenv("GROQ_API_KEY", "")
            config["api_key"] = st.text_input("API Key Groq", value=default_key, type="password")
            selected_model = st.selectbox("Pilih Model Groq", ["openai/gpt-oss-120b"])
            custom_model = st.text_input("Atau gunakan model kustom")
            config["model_name"] = custom_model if custom_model else selected_model

        else:  # NVIDIA NIM
            config["api_base"] = "https://integrate.api.nvidia.com/v1"
            default_key = os.getenv("NVIDIA_API_KEY", "")
            config["api_key"] = st.text_input("API Key NVIDIA NIM", value=default_key, type="password")
            
            selected_model = st.selectbox("Pilih Model AI", NVIDIA_NIM_MODELS)
            custom_model = st.text_input("Atau gunakan model kustom")
            config["model_name"] = custom_model if custom_model else selected_model
        
        config["max_tokens"] = st.slider(
            "Max Output Tokens",
            min_value=256,
            max_value=8192,
            value=2048,
            step=256,
            help="Membatasi jumlah token keluaran."
        )
        
        config["temperature"] = st.slider(
            "Temperature",
            min_value=0.0,
            max_value=1.0,
            value=0.2,
            step=0.1,
            help="0 = deterministik, 1 = kreatif"
        )
        
        st.markdown("---")
        st.markdown("### 📁 Workspace Project")
        
        workspace_path_input = st.text_input(
            "Direktori Kerja (Absolute Path)",
            value=DEFAULT_WORKSPACE
        )
        workspace_path = os.path.expanduser(workspace_path_input)
        config["workspace_path"] = workspace_path
        
        if not os.path.exists(workspace_path):
            if st.button("Buat Folder Workspace"):
                try:
                    os.makedirs(workspace_path, exist_ok=True)
                    st.success(f"Workspace berhasil dibuat di: {workspace_path}")
                except Exception as e:
                    st.error(f"Gagal membuat folder: {str(e)}")
        else:
            st.caption(f"Status: ✅ Terhubung")
            
            # Show quick file browser
            with st.expander("📂 Lihat File di Workspace"):
                try:
                    files = os.listdir(workspace_path)
                    files.sort()
                    for f in files[:20]:  # Show max 20 files
                        fpath = os.path.join(workspace_path, f)
                        emoji = "📁" if os.path.isdir(fpath) else "📄"
                        st.caption(f"{emoji} {f}")
                    if len(files) > 20:
                        st.caption(f"... dan {len(files)-20} file lainnya")
                except Exception as e:
                    st.error(f"Error membaca folder: {e}")
        
        # Multimodal support indicator
        st.markdown("---")
        st.markdown("### 🖼️ Multimodal Support")
        multimodal_models = ["llava", "bakllava", "moondream", "cogvlm"]
        model_lower = config["model_name"].lower()
        is_multimodal = any(mm in model_lower for mm in multimodal_models) or provider == "OpenRouter"
        config["is_multimodal"] = is_multimodal
        
        if is_multimodal:
            st.success("✅ Upload gambar tersedia")
        else:
            st.info("ℹ️ Upload gambar: gunakan model vision seperti llava, bakllava, moondream")
    
        if st.button("🗑️ Hapus Riwayat Chat"):
            clear_chat_history()
            
    return config
