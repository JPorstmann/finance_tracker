def format_number(value: float, decimal_comma: bool = True) -> str:
    """
    Format a number using the selected decimal convention.

    Args:
        value: Number to format.
        decimal_comma: Use European number formatting if True.

    Returns:
        Formatted number string.
    """
    value_str = f"{value:,.2f}"

    if decimal_comma:
        return value_str.translate(
            str.maketrans({",": ".", ".": ","})
        )

    return value_str