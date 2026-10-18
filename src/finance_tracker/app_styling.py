from base64 import b64encode
from collections.abc import Callable
from datetime import date
from pathlib import Path

import streamlit as st

from finance_tracker.queries import load_data_date_range


ASSET_DIR = Path(__file__).parent.parent.parent / "assets"


def _image_data_uri(path: Path) -> str:
    """
    Convert an image file to a base64 data URI.

    Args:
        path: Path to the image file.

    Returns:
        Base64 encoded image URI.
    """
    encoded = b64encode(path.read_bytes()).decode()
    return f"data:image/png;base64,{encoded}"


def _set_decimal_format(decimal_comma: bool) -> None:
    """
    Set the selected decimal format.

    Args:
        decimal_comma: Use European decimal formatting if True.
    """
    st.session_state.decimal_comma = decimal_comma


def _set_full_date_range() -> None:
    """Reset the dashboard period to the complete available data range."""
    start_date, end_date = load_data_date_range()

    if start_date is None or end_date is None:
        return

    st.session_state.dashboard_date_range = (
        start_date,
        end_date,
    )

    st.session_state.transfer_start_date = start_date
    st.session_state.transfer_end_date = end_date


def apply_app_style() -> None:
    """Apply custom application styling."""
    eu_flag = _image_data_uri(ASSET_DIR / "europe-flag-icon.png")
    uk_flag = _image_data_uri(ASSET_DIR / "united-kingdom-flag-icon.png")

    st.markdown(
        f"""
        <style>
        section[data-testid="stSidebar"] {{
            width: 245px !important;
            min-width: 245px !important;
            background-color: #151922;
            border-right: 1px solid #252c37;
        }}

        section[data-testid="stSidebar"] > div {{
            width: 245px !important;
        }}

        section[data-testid="stSidebar"] [data-testid="stVerticalBlock"] {{
            gap: 0.35rem;
        }}

        section[data-testid="stSidebar"] .stButton {{
            margin-bottom: -0.15rem;
        }}

        section[data-testid="stSidebar"] .stButton > button {{
            min-height: 2.1rem;
            padding-top: 0.20rem;
            padding-bottom: 0.20rem;
            border-radius: 0.45rem;
            border: 1px solid #343c49;
            background-color: transparent;
        }}

        section[data-testid="stSidebar"] .stButton > button:hover {{
            border-color: #4f6878;
            background-color: #202733;
        }}

        section[data-testid="stSidebar"] .stButton > button[kind="primary"] {{
            background-color: #39566B;
            border-color: #56768C;
            color: white;
        }}

        section[data-testid="stSidebar"] .stButton > button[kind="primary"]:hover {{
            background-color: #46697F;
            border-color: #65879C;
        }}

        section[data-testid="stSidebar"] hr {{
            margin-top: 0.65rem;
            margin-bottom: 0.65rem;
            border-color: #303744;
        }}

        section[data-testid="stSidebar"] [data-testid="stCaptionContainer"] {{
            margin-top: 0.25rem;
            margin-bottom: 0.05rem;
        }}

        .st-key-decimal_eu button,
        .st-key-decimal_uk button {{
            width: 2.35rem;
            height: 2.35rem;
            min-width: 2.35rem;
            min-height: 2.35rem;
            padding: 0;
            border-radius: 50%;
            overflow: hidden;

            background-position: center;
            background-repeat: no-repeat;
            background-size: cover;

            font-size: 0;
        }}

        .st-key-decimal_eu button {{
            background-image: url("{eu_flag}");
            background-size: 145%;
        }}

        .st-key-decimal_uk button {{
            background-image: url("{uk_flag}");
            background-size: 145%;
        }}

        .st-key-sidebar_controls [data-testid="stDateInput"] {{
            width: 100%;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_sidebar_controls(
    scan_function: Callable[[], int],
) -> tuple[bool, date, date]:
    """
    Render global application controls inside the sidebar.

    Args:
        scan_function: Function used to scan and import new files.

    Returns:
        Decimal format selection and inclusive date range.
    """
    if "decimal_comma" not in st.session_state:
        st.session_state.decimal_comma = True

    if "dashboard_date_range" not in st.session_state:
        st.session_state.dashboard_date_range = (
            st.session_state.transfer_start_date,
            st.session_state.transfer_end_date,
        )

    with st.container(key="sidebar_controls"):
        st.caption("FORMAT")

        eu_col, uk_col, spacer_col = st.columns(
            [1, 1, 2.3],
            vertical_alignment="center",
        )

        with eu_col:
            st.button(
                "",
                key="decimal_eu",
                type="primary" if st.session_state.decimal_comma else "secondary",
                on_click=_set_decimal_format,
                args=(True,),
            )

        with uk_col:
            st.button(
                "",
                key="decimal_uk",
                type="primary" if not st.session_state.decimal_comma else "secondary",
                on_click=_set_decimal_format,
                args=(False,),
            )

        st.caption("PERIOD")

        selected_range = st.date_input(
            "Period",
            key="dashboard_date_range",
            format="DD.MM.YYYY",
            label_visibility="collapsed",
        )

        if isinstance(selected_range, tuple) and len(selected_range) == 2:
            start_date, end_date = selected_range
        else:
            start_date = st.session_state.transfer_start_date
            end_date = st.session_state.transfer_end_date

        st.session_state.transfer_start_date = start_date
        st.session_state.transfer_end_date = end_date

        range_col, extract_col = st.columns(
            [1, 2],
            vertical_alignment="center",
        )

        with range_col:
            st.button(
                "All",
                key="full_date_range",
                help="Show full available data range",
                width="stretch",
                on_click=_set_full_date_range,
            )

        with extract_col:
            if st.button(
                "Extract",
                key="extract_new_data",
                help="Scan source folders and import new files",
                width="stretch",
            ):
                imported_files = scan_function()

                if imported_files:
                    st.toast(
                        f"{imported_files} new file(s) imported.",
                        icon="✅",
                        duration="infinite",
                    )
                else:
                    st.toast(
                        "No new files found.",
                        icon="ℹ️",
                        duration="infinite",
                    )

    return st.session_state.decimal_comma, start_date, end_date