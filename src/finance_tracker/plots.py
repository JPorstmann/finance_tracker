import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from finance_tracker.formatter import format_number


# Bank transaction plot colors.
POSITIVE_COLOR = "#8FB996"
NEGATIVE_COLOR = "#D88C8C"
BALANCE_COLOR = "#39566B"
EDGE_COLOR = "#000000"

# Overview colors.
LIABILITY_COLOR = "#D97777"
MUTED_TEXT_COLOR = "#9099A8"
DONUT_EDGE_COLOR = "#202833"


def _get_asset_colors(count: int) -> list[str]:
    """
    Sample evenly spaced colors from the Plotly Tealgrn colorscale.

    Args:
        count: Number of required asset colors.

    Returns:
        List of colors for asset accounts.
    """
    if count <= 0:
        return []

    positions = [0.5] if count == 1 else [0.01 + index * (0.98 / (count - 1)) for index in range(count)]
    return px.colors.sample_colorscale(px.colors.sequential.Tealgrn, positions)


def _get_donut_layout(account_count: int) -> tuple[list[float], list[float], int]:
    """
    Calculate donut size and figure height based on account count.

    Args:
        account_count: Number of accounts displayed.

    Returns:
        X-domain, Y-domain, and figure height.
    """
    if account_count <= 4:
        x_domain = [0.04, 0.57]
    elif account_count <= 7:
        x_domain = [0.03, 0.52]
    else:
        x_domain = [0.02, 0.47]

    y_domain = [0.20, 0.94]
    figure_height = max(420, 255 + account_count * 44)

    return x_domain, y_domain, figure_height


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
    daily_income = transactions[transactions["amount"] > 0].groupby("date")["amount"].sum()
    daily_expenses = transactions[transactions["amount"] < 0].groupby("date")["amount"].sum()

    fig = go.Figure()

    # Draw every transaction as an individual block.
    for transaction in transactions.itertuples():
        fig.add_bar(
            x=[transaction.date],
            y=[transaction.amount],
            marker={
                "color": POSITIVE_COLOR if transaction.amount >= 0 else NEGATIVE_COLOR,
                "line": {"color": EDGE_COLOR, "width": 1},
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
            customdata=[format_number(value, decimal_comma) for value in daily_income.values],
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
            customdata=[format_number(value, decimal_comma) for value in daily_expenses.values],
            hovertemplate="Ausgaben: %{customdata} €<extra></extra>",
            showlegend=False,
        )

    # Plot the running account balance.
    fig.add_scatter(
        x=balance_line.index,
        y=balance_line.values,
        mode="lines+markers",
        name="Kontostand",
        line={"color": BALANCE_COLOR, "width": 3},
        customdata=[format_number(value, decimal_comma) for value in balance_line.values],
        hovertemplate="Kontostand: %{customdata} €<extra></extra>",
    )

    fig.update_layout(
        barmode="relative",
        hovermode="x unified",
        separators=",." if decimal_comma else ".,",
        xaxis_title="Datum",
        yaxis_title="EUR",
        legend_title_text="",
    )

    fig.update_xaxes(tickformat="%d.%m.%Y", hoverformat="%d.%m.%Y")

    return fig


def create_account_donut(
    overview_df: pd.DataFrame,
    decimal_comma: bool = True,
) -> go.Figure:
    """
    Create an assets and liabilities donut overview.

    Slice size is based on the absolute account value, while displayed values and the net total retain their original sign.

    Args:
        overview_df: Account overview containing Account, Value, and Date.
        decimal_comma: Use European number formatting if True.

    Returns:
        Plotly assets and liabilities donut figure.
    """
    account_count = len(overview_df)

    total_assets = overview_df.loc[overview_df["Value"] > 0, "Value"].sum()
    total_liabilities = overview_df.loc[overview_df["Value"] < 0, "Value"].sum()
    net_total = overview_df["Value"].sum()

    # Pie charts require positive slice sizes.
    plot_values = overview_df["Value"].abs()

    asset_count = int((overview_df["Value"] >= 0).sum())
    asset_colors = _get_asset_colors(asset_count)
    x_domain, y_domain, figure_height = _get_donut_layout(account_count)

    asset_index = 0
    colors = []
    custom_data = []

    for row in overview_df.itertuples():
        if row.Value >= 0:
            colors.append(asset_colors[asset_index])
            asset_index += 1
            account_type = "ASSET"
        else:
            colors.append(LIABILITY_COLOR)
            account_type = "LIABILITY"

        custom_data.append([
            format_number(row.Value, decimal_comma),
            row.Date.strftime("%d.%m.%Y"),
            account_type,
        ])

    # The Pie title is positioned relative to the Pie trace itself and therefore stays centered when the figure resizes.
    fig = go.Figure(
        go.Pie(
            labels=overview_df["Account"],
            values=plot_values,
            hole=0.55,
            domain={"x": x_domain, "y": y_domain},
            marker={"colors": colors, "line": {"color": DONUT_EDGE_COLOR, "width": 1}},
            customdata=custom_data,
            texttemplate="%{label}<br>%{customdata[0]} €",
            textposition="outside",
            hovertemplate="%{label}<br>%{customdata[1]}: € %{customdata[0]}<extra></extra>",
            showlegend=False,
            sort=False,
            title={
                "text": f"Net Total<br><b>{format_number(net_total, decimal_comma)} €</b>",
                "position": "middle center",
                "font": {"size": 18},
            },
        )
    )

    # Compress account rows as account count increases.
    start_y = 0.84
    row_spacing = min(0.14, 0.70 / max(account_count, 1))

    # Account list on the right.
    for index, row in enumerate(overview_df.itertuples()):
        y = start_y - index * row_spacing
        account_type = "ASSET" if row.Value >= 0 else "LIABILITY"

        fig.add_annotation(
            x=0.64,
            y=y,
            xanchor="left",
            yanchor="middle",
            text=f"<b>{row.Account}</b><br><span style='font-size:11px'>{account_type}</span>",
            showarrow=False,
            align="left",
            font={"size": 14},
        )

        fig.add_annotation(
            x=0.98,
            y=y,
            xanchor="right",
            yanchor="middle",
            text=f"<b>{format_number(row.Value, decimal_comma)} €</b>",
            showarrow=False,
            font={"size": 14, "color": LIABILITY_COLOR if row.Value < 0 else None},
        )

    # Asset summary.
    fig.add_annotation(
        x=0.08,
        y=0.07,
        xanchor="left",
        text=f"Assets<br><b>{format_number(total_assets, decimal_comma)} €</b>",
        showarrow=False,
        align="left",
        font={"size": 15, "color": asset_colors[0] if asset_colors else POSITIVE_COLOR},
    )

    # Liability summary.
    fig.add_annotation(
        x=0.38,
        y=0.07,
        xanchor="left",
        text=f"Liabilities<br><b>{format_number(total_liabilities, decimal_comma)} €</b>",
        showarrow=False,
        align="left",
        font={"size": 15, "color": LIABILITY_COLOR},
    )

    # Explain how liabilities are represented geometrically.
    fig.add_annotation(
        x=0.70,
        y=0.07,
        xanchor="left",
        text="Slice size based on absolute<br>account balance",
        showarrow=False,
        align="left",
        font={"size": 12, "color": MUTED_TEXT_COLOR},
    )

    fig.update_layout(
        height=figure_height,
        margin={"t": 25, "b": 25, "l": 30, "r": 30},
    )

    return fig