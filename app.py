import streamlit as st
import os
import json
from core import OLLAMA_BASE_URL
from core.permissions import classify_protected_config
from core import OllamaProvider, OpenAIProvider
from core.enhanced_agent import EnhancedCodingAgent
from core.learning_engine import LearningMemory
from tools import get_default_registry
from ui import apply_styling, init_session_state, render_sidebar, render_file_uploader, render_chat_history

# 1. Page configuration
st.set_page_config(
    page_title="Aj Bot Agent",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="expanded"
)

# 2. Apply Custom styling
apply_styling()

# 3. Render Header
st.markdown("<h1>Aj Bot Agent</h1>", unsafe_allow_html=True)
st.markdown("<p style='color: #9ca3af; font-size: 1.1rem;'>AI Agent lokal bertenaga Groq / OpenRouter / NVIDIA NIM / Ollama dengan dukungan eksekusi tools & file attachment.</p>", unsafe_allow_html=True)

# 4. Initialize session state
init_session_state()

# 5. Initialize base providers and registry
ollama_base_provider = OllamaProvider(OLLAMA_BASE_URL)
tool_registry = get_default_registry()

# 6. Render Sidebar & Get configuration
config = render_sidebar(ollama_base_provider)

provider = config["provider"]
api_key = config["api_key"]
api_base = config.get("api_base")
model_name = config["model_name"]
max_tokens = config["max_tokens"]
temperature = config["temperature"]
workspace_path = config["workspace_path"]
is_multimodal = config["is_multimodal"]
memory_dir = os.path.join(workspace_path, ".agent_memory")

# Statistik dibaca langsung dari memory di disk: agent dibuat ulang tiap pesan (lihat
# langkah 10), jadi di sini belum ada objek agent — dan isi yang bermakna memang
# hanya yang tersimpan di .agent_memory.
with st.sidebar:
    st.divider()
    st.markdown("### 🧠 Agent Intelligence")

    if st.button("Show Agent Stats"):
        if not os.path.isdir(memory_dir):
            # LearningMemory() membuat folder ini; tombol baca tidak boleh menulis ke workspace.
            st.info("Belum ada data: agent belum pernah berjalan di workspace ini.")
        else:
            try:
                stats = LearningMemory(memory_dir).get_stats()
                col1, col2 = st.columns(2)
                with col1:
                    st.metric("Patterns Learned", stats.get("patterns_learned", 0))
                    st.metric("Errors Tracked", stats.get("errors_encountered", 0))
                with col2:
                    st.metric("Solutions Saved", stats.get("solutions_saved", 0))
                    st.metric("Knowledge Facts", stats.get("knowledge_facts", 0))
            except Exception as e:
                st.warning(f"Could not load stats: {e}")

# 7. Render File Uploader (for user attachment context)
attached_images, attached_text_files = render_file_uploader()

# 8. Render Chat History
render_chat_history(st.session_state.messages)

# 9. Handle User Chat Input
settings_valid = True
if provider != "Ollama Local" and not api_key:
    st.info("💡 Silakan masukkan API Key di sidebar untuk mulai chat.")
    settings_valid = False

if settings_valid and (user_input := st.chat_input("Tanyakan sesuatu tentang proyek Anda, atau minta AI menganalisis gambar/file...")):
    
    # Construct message content format
    user_content = [{"type": "text", "text": user_input}]
    
    if attached_images:
        user_content.extend(attached_images)
        
    if attached_text_files:
        files_context = "\n\n[ATTACHED FILES]:\n"
        for tf in attached_text_files:
            files_context += f"\n--- {tf['name']} ---\n{tf['content'][:3000]}\n"
        user_content[0]["text"] += files_context
        
    # Render user message
    st.chat_message("user").write(user_input)
    if attached_images:
        cols = st.columns(len(attached_images))
        for i, img in enumerate(attached_images):
            with cols[i]:
                st.caption(f"🖼️ Gambar {i+1}")
                
    # Save to history
    st.session_state.messages.append({"role": "user", "content": user_content})
    
    # 10. Instantiate the selected LLM Provider (Dependency Injection)
    if provider == "Ollama Local":
        llm_provider = OllamaProvider(OLLAMA_BASE_URL)
    else:
        llm_provider = OpenAIProvider(base_url=api_base, api_key=api_key, provider_name=provider)
        
    # Instantiate Agent
    agent = EnhancedCodingAgent(provider=llm_provider, tool_registry=tool_registry, memory_dir=memory_dir)
    
    # 11. Run agent process in assistant message bubble
    with st.chat_message("assistant"):
        response_container = [st.empty()]
        current_text = [""]
        active_status = [None]
        
        # Callbacks implementation
        def on_chunk(delta):
            current_text[0] += delta
            response_container[0].markdown(current_text[0])
            
        def on_tool_start(name, args):
            # UI ini tidak punya lapisan izin, tetapi konfigurasi Claude, startup shell,
            # dan sistem tetap terlarang.
            blocked = classify_protected_config(name, args, workspace_path)
            if blocked:
                st.error(f"⊘ {name} ditolak: {blocked}")
                return False
            active_status[0] = st.status(f"🔧 Menjalankan: {name}")
            active_status[0].write(f"Args: `{json.dumps(args)}`")
            
        def on_tool_end(name, result):
            if active_status[0]:
                active_status[0].update(label=f"✅ Selesai: {name}", state="complete")
            # Shift response container down so text generated after the tool 
            # renders below the status widget.
            response_container[0] = st.empty()
            current_text[0] = ""
            
        try:
            new_messages = agent.run(
                messages=st.session_state.messages,
                model=model_name,
                workspace_path=workspace_path,
                temperature=temperature,
                max_tokens=max_tokens,
                on_chunk=on_chunk,
                on_tool_start=on_tool_start,
                on_tool_end=on_tool_end
            )
            
            # Save assistant results to state
            st.session_state.messages.extend(new_messages)
            
        except Exception as e:
            error_msg = f"⚠️ Error: {str(e)}"
            response_container[0].error(error_msg)
            st.session_state.messages.append({"role": "assistant", "content": error_msg})

# Footer
st.markdown("---")
st.caption("🚀 Aj Bot Agent | Ollama Local • Groq • OpenRouter • NVIDIA NIM")
