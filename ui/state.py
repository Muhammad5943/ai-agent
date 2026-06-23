import streamlit as st

def init_session_state():
    """Menginisialisasi session state yang diperlukan oleh Streamlit."""
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "uploaded_files" not in st.session_state:
        st.session_state.uploaded_files = []
        
def clear_chat_history():
    """Membersihkan riwayat percakapan."""
    st.session_state.messages = []
    st.session_state.uploaded_files = []
    st.rerun()
