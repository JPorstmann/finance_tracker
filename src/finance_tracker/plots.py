import pandas as pd
import plotly.graph_objects as go

from finance_tracker.formatter import format_number


POSITIVE_COLOR = "#8FB996"
NEGATIVE_COLOR = "#D88C8C"
BALANCE_COLOR = "#39566B"
EDGE_COLOR = "#000000"


def create_bank_plot(
    transaction_df: pd.DataFrame,
    balance_df: pd.DataFrame,
    decimal_comma: bool = True,
) -> go.Figure:
    """
    Create a combined transaction and account balance plot.

    Args:
        transaction_df: Account transactions with date and amount columns.
        balance_df: Account balance snapshots with date and value columns.
        decimal_comma: Use European number formatting if True.

    Returns:
        Plotly figure containing transaction bars and the balance line.

    Raises:
        ValueError: If no balance snapshot is available.
    """
    if balance_df.empty:
        raise ValueError("At least one balance snapshot is required.")

    transactions = transaction_df.copy()
    balances = balance_df.copy()

    transactions["date"] = pd.to_datetime(transactions["date"])
    balances["date"] = pd.to_datetime(balances["date"])

    transactions = transactions.sort_values("date")
    balances = balances.sort_values("date")

    # Use the first known balance as the starting point.
    start_date = balances.iloc[0]["date"]
    start_balance = balances.iloc[0]["value"]

    transactions = transactions[transactions["date"] > start_date]

    # Calculate the running account balance.
    daily_sum = transactions.groupby("date")["amount"].sum()
    running_balance = start_balance + daily_sum.cumsum()

    balance_line = pd.concat([
        pd.Series([start_balance], index=[start_date]),
        running_balance,
    ]).sort_index()

    # Calculate daily income and expenses for the hover trace.
    daily_income = (
        transactions[transactions["amount"] > 0]
        .groupby("date")["amount"]
        .sum()
    )

    daily_expenses = (
        transactions[transactions["amount"] < 0]
        .groupby("date")["amount"]
        .sum()
    )

    fig = go.Figure()

    # Draw every transaction as an individual block.
    for transaction in transactions.itertuples():
        fig.add_bar(
            x=[transaction.date],
            y=[transaction.amount],
            marker={
                "color": (
                    POSITIVE_COLOR
                    if transaction.amount >= 0
                    else NEGATIVE_COLOR
                ),
                "line": {
                    "color": EDGE_COLOR,
                    "width": 1,
                },
            },
            hoverinfo="skip",
            showlegend=False,
        )

    # Add daily income to the unified hover only.
    if not daily_income.empty:
        fig.add_scatter(
            x=daily_income.index,
            y=daily_income.values,
            mode="markers",
            marker={"opacity": 0},
            customdata=[
                format_number(value, decimal_comma)
                for value in daily_income.values
            ],
            hovertemplate="Einnahmen: %{customdata} €<extra></extra>",
            showlegend=False,
        )

    # Add daily expenses to the unified hover only.
    if not daily_expenses.empty:
        fig.add_scatter(
            x=daily_expenses.index,
            y=daily_expenses.values,
            mode="markers",
            marker={"opacity": 0},
            customdata=[
                format_number(value, decimal_comma)
                for value in daily_expenses.values
            ],
            hovertemplate="Ausgaben: %{customdata} €<extra></extra>",
            showlegend=False,
        )

    # Plot the running account balance.
    fig.add_scatter(
        x=balance_line.index,
        y=balance_line.values,
        mode="lines+markers",
        name="Kontostand",
        line={
            "color": BALANCE_COLOR,
            "width": 3,
        },
        customdata=[
            format_number(value, decimal_comma)
            for value in balance_line.values
        ],
        hovertemplate=(
            "Kontostand: %{customdata} €"
            "<extra></extra>"
        ),
    )

    fig.update_layout(
        barmode="relative",
        hovermode="x unified",
        separators=",." if decimal_comma else ".,",
        xaxis_title="Datum",
        yaxis_title="EUR",
        legend_title_text="",
    )

    fig.update_xaxes(
        tickformat="%d.%m.%Y",
        hoverformat="%d.%m.%Y",
    )

    return fig


def create_account_donut(
    overview_df: pd.DataFrame,
    decimal_comma: bool = True,
) -> go.Figure:
    """
    Create a donut chart showing the current value of all accounts.

    Args:
        overview_df: Account overview containing Account, Value, and Date.
        decimal_comma: Use European number formatting if True.

    Returns:
        Plotly donut chart containing current account values.
    """
    total_value = overview_df["Value"].sum()

    custom_data = [
        [
            format_number(row.Value, decimal_comma),
            row.Date.strftime("%d.%m.%Y"),
        ]
        for row in overview_df.itertuples()
    ]

    hover_text = [
        (
            f"{row.Account}<br>"
            f"{row.Date.strftime('%d.%m.%Y')}: "
            f"€ {format_number(row.Value, decimal_comma)}"
        )
        for row in overview_df.itertuples()
    ]

    fig = go.Figure(
        go.Pie(
            labels=overview_df["Account"],
            values=overview_df["Value"],
            hole=0.58,
            # Controls the donut size within the plot area.
            domain={
                "x": [0.1, 0.9],
                "y": [0.1, 0.9],
            },
            customdata=custom_data,
            hovertext=hover_text,
            texttemplate="%{label}<br>%{customdata[0]} €",
            textposition="outside",
            hovertemplate="%{hovertext}<extra></extra>",
        )
    )

    # Display the combined account value in the center.
    fig.add_annotation(
        x=0.5,
        y=0.5,
        text=(
            "Total<br>"
            f"<b>{format_number(total_value, decimal_comma)} €</b>"
        ),
        showarrow=False,
        font={"size": 18},
    )

    fig.update_layout(
        showlegend=False,
        margin={"t": 30, "b": 30, "l": 80, "r": 80},
    )

    return fig