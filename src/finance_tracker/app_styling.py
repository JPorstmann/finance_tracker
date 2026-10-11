from base64 import b64encode
from pathlib import Path
from collections.abc import Callable
from datetime import date

import streamlit as st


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

def apply_app_style() -> None:
    """
    Apply custom CSS styling to the application.
    """
    eu_flag = _image_data_uri(ASSET_DIR / "europe-flag-icon.png")
    uk_flag = _image_data_uri(ASSET_DIR / "united-kingdom-flag-icon.png")

    st.markdown(
        f"""
        <style>
        .st-key-decimal_eu button,
        .st-key-decimal_uk button {{
            width: 2.6rem;
            height: 2.6rem;
            min-width: 2.6rem;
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
        </style>
        """,
        unsafe_allow_html=True,
    )

def render_compact_controls(scan_function: Callable[[], int]) -> tuple[bool, date, date]:
    """
    Render number-format, date-range, and data-import controls.

    Args:
        scan_function: Function used to scan and import new files.

    Returns:
        True if European decimal formatting is selected.
        start_date: selected start date
        end_date: selected end date
    """
    if "decimal_comma" not in st.session_state:
        st.session_state.decimal_comma = True

    decimal_col, start_col, end_col, extract_col, _ = st.columns(
        [1.2, 1.4, 1.4, 1.5, 5.5],
        vertical_alignment="bottom",
    )

    with decimal_col:
        st.caption("Decimal Selection")

        eu_col, uk_col = st.columns(2)

        with eu_col:
            st.button(
                "",
                key="decimal_eu",
                type=(
                    "primary"
                    if st.session_state.decimal_comma
                    else "secondary"
                ),
                on_click=_set_decimal_format,
                args=(True,),
            )

        with uk_col:
            st.button(
                "",
                key="decimal_uk",
                type=(
                    "primary"
                    if not st.session_state.decimal_comma
                    else "secondary"
                ),
                on_click=_set_decimal_format,
                args=(False,),
            )

    with start_col:
        start_date = st.date_input(
            "From",
            value=st.session_state.transfer_start_date,
            key="transfer_start_date",
            format="DD.MM.YYYY",
        )

    with end_col:
        end_date = st.date_input(
            "To",
            value=st.session_state.transfer_end_date,
            key="transfer_end_date",
            format="DD.MM.YYYY",
        )

    with extract_col:
        st.caption("\u00a0")

        if st.button(
            "Extract New Data",
            width="content",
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