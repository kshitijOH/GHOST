"""Shared Streamlit presentation. Usage meters accept numeric values only."""

import streamlit as st


def configure_page() -> None:
    st.set_page_config(page_title="GHOST · AI workspace", layout="wide")
    st.html("""
    <style>
    .stMainBlockContainer {max-width:1380px; padding:4.8rem clamp(1.5rem,3.6vw,4rem) 5rem}
    .stApp {background-image:radial-gradient(ellipse 70% 540px at 15% 0%,#754aec1c,transparent),
        radial-gradient(ellipse 42% 380px at 94% 20%,#9268ef0d,transparent)}
    .stApp h1,.stApp h2,.stApp h3 {letter-spacing:-.035em; font-weight:600}
    .stApp h1 {font-size:clamp(1.85rem,3.2vw,2.95rem); line-height:1.12; letter-spacing:-.05em; padding:0}
    .stApp h3 {font-size:1.22rem; padding:.25rem 0}
    .stApp [data-testid="stCaptionContainer"] p {color:#c0bfce; line-height:1.55}
    .stApp [data-testid="stText"] {font-family:inherit; line-height:1.55; overflow-wrap:anywhere}
    .stApp [data-testid="stForm"],.stApp [data-testid="stExpander"] details,
    .stApp :is(.st-key-composer,.st-key-employee_card,.st-key-usage,.st-key-history) {
        background:linear-gradient(135deg,#18181f,#121216); border-radius:18px;
    }
    .stApp :is(.st-key-composer,.st-key-employee_card,.st-key-usage,.st-key-history),
    .stApp [data-testid="stForm"] {padding:clamp(1rem,2vw,1.55rem); border:1px solid #2a2a33}
    .stApp .st-key-composer {background:linear-gradient(145deg,#1c1929,#131317 55%);
        border-color:#403753; box-shadow:0 16px 46px #0003,inset 0 1px #ffffff09}
    .stApp [data-testid="stBaseButton-primary"],
    .stApp [data-testid="stBaseButton-primaryFormSubmit"] {
        background:linear-gradient(105deg,#6846cb,#7755e0); border-color:#9177ee; color:white; font-weight:600}
    .stApp .st-key-composer:focus-within {border-color:#9476f3;
        box-shadow:0 0 0 3px #8660e516,0 12px 42px #6030c416}
    .st-key-composer [data-baseweb="textarea"] {background:#0e0e14; border-radius:14px}
    .st-key-composer textarea {font-size:1.08rem; line-height:1.65; padding:1.1rem}
    .st-key-composer textarea::placeholder {color:#aaa8bb}
    .st-key-composer button {min-height:2.85rem}
    .st-key-employee_card [data-testid="stMarkdownContainer"] strong {font-size:1.1rem}
    .st-key-employee_card [data-testid="stBadge"] {margin-block:.14rem}
    .st-key-usage [data-testid="stVerticalBlock"],
    .st-key-usage [data-testid="stVerticalBlockBorderWrapper"] {gap:.4rem}
    .st-key-usage [data-testid="stText"] {font-size:.9rem; font-variant-numeric:tabular-nums}
    .ghost-meter {display:flex; align-items:center; gap:.65rem; color:#c4bfd6; font-size:.8rem}
    .ghost-meter span {min-width:3.2rem}
    .ghost-meter progress {flex:1; width:100%; height:6px; border:none; appearance:none;
        background:#32313c; border-radius:6px; overflow:hidden; accent-color:#ab90ff}
    .ghost-meter progress::-webkit-progress-bar {background:#32313c}
    .ghost-meter progress::-webkit-progress-value {background:linear-gradient(90deg,#8865ef,#bfadff)}
    .ghost-meter progress::-moz-progress-bar {background:#ab90ff}
    .stApp button:disabled {opacity:.62}
    .stApp [data-testid="stSidebar"] {border-right:1px solid #282832;
        background:linear-gradient(170deg,#191627,#101014 22rem)}
    .stApp [data-testid="stSidebar"] a[href^="#"] {
        display:block; padding:.65rem .8rem; color:#d1d0df; font-weight:500;
        text-decoration:none; border-radius:9px; font-size:.94rem}
    .stApp [data-testid="stSidebar"] a[href^="#"]:hover {background:#242031; color:#d5caff}
    .stApp [data-testid="stSidebar"] [data-testid="stCaptionContainer"] p {
        font-size:.69rem; letter-spacing:.14em; font-weight:650; color:#b7b2c8}
    .stApp [data-testid="stSidebar"] [data-testid="stVerticalBlock"] {gap:.42rem}
    .stApp:has(#workspace:target) a[href="#workspace"],
    .stApp:has(#execution:target) a[href="#execution"],
    .stApp:has(#usage:target) a[href="#usage"],
    .stApp:has(#history:target) a[href="#history"],
    .stApp:not(:has(:target)) a[href="#workspace"] {
        background:#9d7aff20; box-shadow:inset 3px 0 #ac90ff; color:#ebe5ff}
    @media(prefers-reduced-motion:no-preference){
        .stApp button,.stApp a,.stApp .st-key-composer,.stApp .st-key-employee_card {
            transition:background-color .16s,border-color .16s,box-shadow .16s,filter .16s}
        .stApp .st-key-employee_card:hover {border-color:#57486f}
        .stApp button:enabled:hover {filter:brightness(1.12)}
    }
    .stApp [id] {scroll-margin-top:5rem}
    .st-key-login {max-width:430px; margin:clamp(1rem,8vh,6rem) auto 0}
    .st-key-login h3 {text-align:center; font-size:1.35rem}
    .ghost-logo {display:flex; align-items:center; gap:.7rem; font-size:1.15rem;
        font-weight:750; letter-spacing:.2em; margin:.4rem 0 1.6rem}
    .ghost-logo::before {content:""; width:36px; height:36px; border-radius:50%;
        background:repeating-linear-gradient(125deg,#b6a3ff 0 4px,transparent 4px 6px);
        box-shadow:0 0 24px #907aff30}
    .st-key-login .ghost-logo {justify-content:center; margin-bottom:.5rem}
    .stApp [data-testid="stTable"] {overflow-x:auto}
    @media(max-width:760px){
        .stMainBlockContainer {padding:4.5rem 1rem 3rem}
        .stApp [data-testid="stColumn"] {min-width:100%}
    }
    </style>
    """)


def brand() -> None:
    st.html('<div class="ghost-logo">GHOST</div>')


def navigation(configured: bool, has_assignment: bool) -> None:
    with st.sidebar:
        brand()
        st.caption("WORKSPACE")
        if configured:
            st.markdown("[:material/edit_square:  Assignment](#workspace)")
            if has_assignment:
                st.markdown("[:material/timeline:  Execution](#execution)")
            st.markdown("[:material/donut_small:  Usage](#usage)")
        st.markdown("[:material/history:  Recent activity](#history)")
        st.divider()
        st.caption("ACCOUNT & ACTIONS")


def usage_meter(used: int, limit: int, *, project: bool = False) -> None:
    """Render a bounded quota gauge separately from workflow progress."""
    if limit <= 0:
        return
    label = "Project" if project else "You"
    value = max(0, min(int(used), int(limit)))
    st.html(
        f'<label class="ghost-meter"><span>{label}</span>'
        f'<progress value="{value}" max="{int(limit)}"></progress></label>'
    )
