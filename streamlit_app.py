"""Compatibility landing page for users launching the old Streamlit entry point."""
import streamlit as st

st.set_page_config(page_title="KMAI SYSTEM ATTACK")
st.title("KMAI SYSTEM ATTACK")
st.markdown("Giao diện chính sử dụng Web Lab và kho dữ liệu chung.")
st.code("python web_server.py --port 8765", language="powershell")
st.markdown("[Mở Web Lab tại 127.0.0.1:8765](http://127.0.0.1:8765)")
