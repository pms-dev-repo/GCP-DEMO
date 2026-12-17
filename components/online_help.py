import streamlit as st


@st.dialog("Online Help")
def render_online_help():
    st.write("Select a property, open a workspace, and review an activity in Document History.")
