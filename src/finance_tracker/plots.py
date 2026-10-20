import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from datetime import date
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


def get_account_colors(accounts: list[str]) -> dict[str, str]:
    """
    Assign stable colors to account names.

    Args:
        accounts: Account names in the desired color order.

    Returns:
        Mapping from account name to color.
    """
    colors = _get_asset_colors(len(accounts))
    return dict(zip(accounts, colors))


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


def _wrap_label(
    text: str,
    max_length: int = 28,
) -> str:
    """
    Wrap a label into multiple Plotly lines.

    Args:
        text: Label text.
        max_length: Approximate maximum characters per line.

    Returns:
        Label containing Plotly line breaks.
    """
    words = text.split()

    lines = []
    current_line = []

    for word in words:
        candidate = " ".join(current_line + [word])

        if current_line and len(candidate) > max_length:
            lines.append(" ".join(current_line))
            current_line = [word]
        else:
            current_line.append(word)

    if current_line:
        lines.append(" ".join(current_line))

    return "<br>".join(lines)


def create_bank_plot(
    transaction_df: pd.DataFrame,
    balance_df: pd.DataFrame,
    start_date: pd.Timestamp | None = None,
    end_date: pd.Timestamp | None = None,
    decimal_comma: bool = True,
) -> go.Figure:
    """
    Create a combined transaction and account balance plot for a selected period.

    Args:
        transaction_df: Account transactions with date and amount columns.
        balance_df: Account balance snapshots including the latest snapshot at or before the selected start date.
        start_date: Optional inclusive start date of the visible period.
        end_date: Optional inclusive end date of the visible period.
        decimal_comma: Use European number formatting if True.

    Returns:
        Plotly figure containing transaction bars and the running balance line.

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

    visible_start = pd.Timestamp(start_date) if start_date is not None else None
    visible_end = pd.Timestamp(end_date) if end_date is not None else None

    # The first retained snapshot establishes the balance calculation starting point.
    calculation_start_date = balances.iloc[0]["date"]
    calculation_start_balance = balances.iloc[0]["value"]

    calculation_transactions = transactions[transactions["date"] > calculation_start_date]

    daily_sum = calculation_transactions.groupby("date")["amount"].sum()
    running_balance = calculation_start_balance + daily_sum.cumsum()

    balance_line = pd.concat(
        [
            pd.Series([calculation_start_balance], index=[calculation_start_date]),
            running_balance,
        ]
    ).sort_index()

    # Restrict the visible plot while preserving the correct opening balance.
    if visible_start is not None:
        balance_before_start = balance_line[balance_line.index <= visible_start]

        if not balance_before_start.empty:
            opening_balance = balance_before_start.iloc[-1]
            balance_line = balance_line[balance_line.index >= visible_start]

            if visible_start not in balance_line.index:
                balance_line = pd.concat(
                    [
                        pd.Series([opening_balance], index=[visible_start]),
                        balance_line,
                    ]
                ).sort_index()

        transactions = transactions[transactions["date"] >= visible_start]

    if visible_end is not None:
        transactions = transactions[transactions["date"] <= visible_end]
        balance_line = balance_line[balance_line.index <= visible_end]

    # Calculate daily visible income and expenses for unified hover information.
    daily_income = transactions[transactions["amount"] > 0].groupby("date")["amount"].sum()
    daily_expenses = transactions[transactions["amount"] < 0].groupby("date")["amount"].sum()

    fig = go.Figure()

    # Draw every visible transaction as an individual block.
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

    # Invisible traces provide aggregate daily income/expense values in the unified hover.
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

    fig.update_xaxes(
        tickformat="%d.%m.%Y",
        hoverformat="%d.%m.%Y",
        range=[visible_start, visible_end] if visible_start is not None and visible_end is not None else None,
    )

    return fig


def create_account_donut(overview_df: pd.DataFrame,
                         account_colors: dict[str, str],
                         decimal_comma: bool = True) -> go.Figure:
    """
    Create an assets and liabilities donut overview.

    Slice size is based on the absolute account value, while displayed values and the net total retain their original sign.

    Args:
        overview_df: Account overview containing Account, Value, and Date.
        account_colors: Dictionary mapping account names to color.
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
            colors.append(account_colors[row.Account])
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

    hover_text = [(f"{row.Account}<br>"
                   f"{row.Date.strftime('%d.%m.%Y')}: " 
                   f"€ {format_number(row.Value, decimal_comma)}") for row in overview_df.itertuples()]

    # The Pie title is positioned relative to the Pie trace itself and therefore stays centered when the figure resizes.
    fig = go.Figure(
        go.Pie(
            labels=overview_df["Account"],
            values=plot_values,
            hole=0.55,
            domain={"x": x_domain, "y": y_domain},
            marker={"colors": colors, "line": {"color": DONUT_EDGE_COLOR, "width": 1}},
            customdata=custom_data,
            hovertext=hover_text,
            texttemplate="%{label}<br>%{customdata[0]} €",
            textposition="outside",
            hovertemplate="%{hovertext}<extra></extra>",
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


def create_transfer_sankey(flow_df: pd.DataFrame,
                           account_colors: dict[str, str],
                           decimal_comma: bool = True) -> go.Figure:
    """
    Create a Sankey diagram of confirmed transfers between accounts.

    Args:
        flow_df: Aggregated transfer flows.
        account_colors: Dictionary mapping account names to color.
        decimal_comma: Use European number formatting if True.

    Returns:
        Plotly Sankey figure.

    Raises:
        ValueError: If no transfer flows are available.
    """
    if flow_df.empty:
        raise ValueError("At least one transfer flow is required.")

    accounts = list(
        dict.fromkeys(flow_df["source_account"].tolist() + flow_df["destination_account"].tolist())
    )
    account_indices = {account: index for index, account in enumerate(accounts)}

    source_indices = flow_df["source_account"].map(account_indices).tolist()
    destination_indices = flow_df["destination_account"].map(account_indices).tolist()
    values = flow_df["total_amount"].tolist()

    node_colors = _get_asset_colors(len(accounts))
    link_colors = ["rgba(64, 170, 160, 0.28)"] * len(flow_df)

    hover_data = [
        [format_number(row.total_amount, decimal_comma), int(row.transfer_count)]
        for row in flow_df.itertuples()
    ]

    fig = go.Figure(
        go.Sankey(
            arrangement="snap",
            node={
                "label": accounts,
                "color": [account_colors[account] for account in accounts],# node_colors,
                "pad": 18,
                "thickness": 14,
                "line": {
                    "color": "rgba(255, 255, 255, 0.12)",
                    "width": 0.8,
                },
                "hovertemplate": "%{label}<extra></extra>",
            },
            link={
                "source": source_indices,
                "target": destination_indices,
                "value": values,
                "color": link_colors,
                "customdata": hover_data,
                "hovertemplate": (
                    "%{source.label} → %{target.label}<br>"
                    "%{customdata[0]} €<br>"
                    "%{customdata[1]} transfers"
                    "<extra></extra>"
                ),
            },
        )
    )

    fig.update_layout(
        height=300,
        margin={"t": 10, "b": 10, "l": 20, "r": 20},
        font={"size": 12},
    )

    return fig


def create_monthly_cash_flow(
    transaction_df: pd.DataFrame,
    start_date: date,
    end_date: date,
    account_type: str,
    decimal_comma: bool = True,
) -> go.Figure:
    """
    Create a compact monthly cash-flow overview.

    Args:
        transaction_df: Transactions within the selected period.
        start_date: Inclusive start date of the selected period.
        end_date: Inclusive end date of the selected period.
        account_type: Account type used to select appropriate labels.
        decimal_comma: Use European number formatting if True.

    Returns:
        Monthly Plotly cash-flow figure.
    """
    transactions = transaction_df.copy()
    transactions["date"] = pd.to_datetime(transactions["date"])

    start_timestamp = pd.Timestamp(start_date)
    end_timestamp = pd.Timestamp(end_date)

    transactions = transactions[
        (transactions["date"] >= start_timestamp)
        & (transactions["date"] <= end_timestamp)
    ].copy()

    transactions["month"] = transactions["date"].dt.to_period("M").dt.to_timestamp()

    positive = transactions.loc[transactions["amount"] > 0].groupby("month")["amount"].sum()
    negative = -transactions.loc[transactions["amount"] < 0].groupby("month")["amount"].sum()

    months = positive.index.union(negative.index).sort_values()

    positive = positive.reindex(months, fill_value=0.0)
    negative = negative.reindex(months, fill_value=0.0)
    net = positive - negative

    if account_type == "credit_card":
        positive_label = "Payments"
        negative_label = "Charges"
    else:
        positive_label = "Income"
        negative_label = "Spending"

    maximum_flow = max(positive.max(), negative.max(), 1.0)

    rows = []

    for month in months:
        rows.extend(
            [
                {
                    "month": month.strftime("%b %Y"),
                    "flow": positive_label,
                    "normalized": positive.loc[month] / maximum_flow,
                    "value": positive.loc[month],
                    "label": f"{format_number(positive.loc[month], decimal_comma)} €",
                },
                {
                    "month": month.strftime("%b %Y"),
                    "flow": negative_label,
                    "normalized": negative.loc[month] / maximum_flow,
                    "value": negative.loc[month],
                    "label": f"{format_number(negative.loc[month], decimal_comma)} €",
                },
            ]
        )

    plot_df = pd.DataFrame(rows)

    fig = px.bar(
        plot_df,
        x="normalized",
        y="flow",
        facet_col="month",
        facet_col_wrap=4,
        orientation="h",
        color="flow",
        text="label",
        color_discrete_map={
            positive_label: POSITIVE_COLOR,
            negative_label: NEGATIVE_COLOR,
        },
        custom_data=["value"],
    )

    fig.update_traces(
        textposition="inside",
        insidetextanchor="middle",
        textfont={
            "color": "white",
            "size": 11,
        },
        hovertemplate="%{y}: %{customdata[0]:,.2f} €<extra></extra>",
        marker_line_color=EDGE_COLOR,
        marker_line_width=0.5,
    )

    # Remove Plotly's "month=" prefix from facet titles.
    fig.for_each_annotation(
        lambda annotation: annotation.update(
            text=annotation.text.split("=")[-1]
        )
    )

    # Keep every monthly panel on the same normalized scale.
    fig.update_xaxes(
        range=[0, 1],
        showticklabels=False,
        title=None,
        showgrid=False,
        zeroline=False,
    )

    fig.update_yaxes(
        title=None,
        categoryorder="array",
        categoryarray=[negative_label, positive_label],
    )

    month_count = len(months)
    columns_per_row = min(4, month_count)
    row_count = max(1, (month_count + 3) // 4)

    fig.update_layout(
        height=190 + row_count * 120,
        showlegend=False,
        bargap=0.35,
        margin={
            "t": 35,
            "b": 45,
            "l": 20,
            "r": 20,
        },
        uniformtext_minsize=9,
        uniformtext_mode="hide",
    )

    # Add the monthly net result underneath each panel.
    annotations = list(fig.layout.annotations)

    for index, month in enumerate(months):
        column = index % 4
        row = index // 4

        x_position = (column + 0.5) / columns_per_row
        y_position = 0.02 + row * (1 / row_count)

        net_value = net.loc[month]

        if net_value > 0:
            net_color = POSITIVE_COLOR
            sign = "+"
        elif net_value < 0:
            net_color = NEGATIVE_COLOR
            sign = ""
        else:
            net_color = MUTED_TEXT_COLOR
            sign = ""

        annotations.append(
            {
                "x": x_position,
                "y": y_position,
                "xref": "paper",
                "yref": "paper",
                "text": f"<b>{sign}{format_number(net_value, decimal_comma)} €</b>",
                "showarrow": False,
                "font": {
                    "size": 11,
                    "color": net_color,
                },
            }
        )

    fig.update_layout(annotations=annotations)

    return fig


def create_broker_allocation_donut(
    holdings_df: pd.DataFrame,
    decimal_comma: bool = True,
    maximum_slices: int = 8,
) -> go.Figure:
    """
    Create a portfolio allocation donut.

    Args:
        holdings_df: Holdings containing name and market_value columns.
        decimal_comma: Use European number formatting if True.
        maximum_slices: Maximum number of individually displayed positions.

    Returns:
        Portfolio allocation donut figure.

    Raises:
        ValueError: If no positive holdings are available.
    """
    holdings = holdings_df[
        ["name", "market_value"]
    ].copy()

    holdings = holdings[
        holdings["market_value"] > 0
    ].sort_values(
        "market_value",
        ascending=False,
    )

    if holdings.empty:
        raise ValueError("At least one positive holding is required.")

    total_value = holdings["market_value"].sum()

    if len(holdings) > maximum_slices:
        visible = holdings.iloc[: maximum_slices - 1].copy()
        other_value = holdings.iloc[maximum_slices - 1:]["market_value"].sum()

        other = pd.DataFrame(
            [
                {
                    "name": "Other",
                    "market_value": other_value,
                }
            ]
        )

        holdings = pd.concat(
            [visible, other],
            ignore_index=True,
        )

    holdings["allocation"] = holdings["market_value"] / total_value * 100

    custom_data = [
        [
            format_number(row.market_value, decimal_comma),
            format_number(row.allocation, decimal_comma),
        ]
        for row in holdings.itertuples()
    ]

    fig = go.Figure(
        go.Pie(
            labels=holdings["name"],
            values=holdings["market_value"],
            hole=0.62,
            customdata=custom_data,
            textinfo="none",
            sort=False,
            hovertemplate=(
                "<b>%{label}</b><br>"
                "%{customdata[0]} €<br>"
                "%{customdata[1]} %"
                "<extra></extra>"
            ),
        )
    )

    fig.add_annotation(
        x=0.5,
        y=0.5,
        text=(
            "Securities<br>"
            f"<b>{format_number(total_value, decimal_comma)} €</b>"
        ),
        showarrow=False,
        align="center",
        font={"size": 15},
    )

    fig.update_layout(
        height=380,
        showlegend=True,
        legend={
            "orientation": "v",
            "x": 1.02,
            "y": 0.5,
            "xanchor": "left",
            "yanchor": "middle",
        },
        margin={
            "t": 15,
            "b": 15,
            "l": 10,
            "r": 10,
        },
    )

    return fig


def create_broker_top_holdings(
    holdings_df: pd.DataFrame,
    decimal_comma: bool = True,
) -> go.Figure:
    """
    Create a horizontal bar chart for the largest broker holdings.

    Args:
        holdings_df: Valued holdings containing name, market_value and allocation.
        decimal_comma: Use European number formatting if True.

    Returns:
        Horizontal holdings allocation chart.
    """
    if holdings_df.empty:
        raise ValueError("At least one holding is required.")

    holdings = holdings_df.copy()

    if "allocation" not in holdings.columns:
        total_value = float(holdings["market_value"].sum())

        holdings["allocation"] = (
            holdings["market_value"] / total_value * 100
            if total_value
            else 0.0
        )

    holdings = holdings.sort_values(
        "allocation",
        ascending=True,
    )

    holdings["display_name"] = holdings["name"].map(
        lambda value: _wrap_label(
            str(value),
            max_length=30,
        )
    )

    custom_data = [
        [
            row.name,
            format_number(row.market_value, decimal_comma),
            format_number(row.allocation, decimal_comma),
        ]
        for row in holdings.itertuples()
    ]

    fig = go.Figure()

    fig.add_bar(
        x=holdings["allocation"],
        y=holdings["display_name"],
        orientation="h",
        customdata=custom_data,
        text=[
            f"{format_number(value, decimal_comma)} %"
            for value in holdings["allocation"]
        ],
        textposition="outside",
        hovertemplate=(
            "<b>%{customdata[0]}</b><br>"
            "Value: %{customdata[1]} €<br>"
            "Allocation: %{customdata[2]} %"
            "<extra></extra>"
        ),
    )

    fig.update_layout(
        height=280,
        showlegend=False,
        margin={
            "t": 10,
            "b": 20,
            "l": 10,
            "r": 55,
        },
        xaxis_title=None,
        yaxis_title=None,
    )

    fig.update_xaxes(
        showgrid=False,
        showticklabels=False,
        zeroline=False,
        range=[
            0,
            max(
                float(holdings["allocation"].max()) * 1.2,
                1.0,
            ),
        ],
    )

    fig.update_yaxes(
        showgrid=False,
        automargin=True,
        tickfont={
            "size": 10,
        },
    )

    return fig


def create_broker_snapshot_history(
    snapshot_df: pd.DataFrame,
    decimal_comma: bool = True,
) -> go.Figure:
    """
    Create official broker portfolio-value history.

    Args:
        snapshot_df: Broker snapshots ordered by date.
        decimal_comma: Use European number formatting if True.

    Returns:
        Portfolio-value history figure.

    Raises:
        ValueError: If no snapshot history is available.
    """
    if snapshot_df.empty:
        raise ValueError("At least one broker snapshot is required.")

    snapshots = snapshot_df.copy()
    snapshots["date"] = pd.to_datetime(snapshots["date"])

    fig = go.Figure()

    fig.add_scatter(
        x=snapshots["date"],
        y=snapshots["total_value"],
        mode="lines+markers",
        name="Portfolio Value",
        customdata=[
            format_number(value, decimal_comma)
            for value in snapshots["total_value"]
        ],
        hovertemplate="%{customdata} €<extra></extra>",
        line={"width": 3},
    )

    if "securities_value" in snapshots:
        fig.add_scatter(
            x=snapshots["date"],
            y=snapshots["securities_value"],
            mode="lines+markers",
            name="Securities",
            customdata=[
                format_number(value, decimal_comma)
                for value in snapshots["securities_value"]
            ],
            hovertemplate="%{customdata} €<extra></extra>",
            line={"width": 1.5},
        )

    fig.update_layout(
        height=360,
        hovermode="x unified",
        separators=",." if decimal_comma else ".,",
        xaxis_title=None,
        yaxis_title="EUR",
        legend={
            "orientation": "h",
            "x": 0,
            "y": 1.08,
        },
        margin={
            "t": 35,
            "b": 25,
            "l": 20,
            "r": 20,
        },
    )

    fig.update_xaxes(
        tickformat="%d.%m.%Y",
        hoverformat="%d.%m.%Y",
    )

    return fig


def create_broker_value_history(
    history_df: pd.DataFrame,
    snapshot_df: pd.DataFrame | None = None,
    decimal_comma: bool = True,
) -> go.Figure:
    """
    Create a historical broker portfolio valuation chart.

    Reconstructed total account values are shown as a line. Official broker
    snapshots are displayed as separate diamond markers where available.

    Args:
        history_df: Historical reconstructed broker valuations.
        snapshot_df: Optional official broker snapshots.
        decimal_comma: Use European number formatting if True.

    Returns:
        Portfolio history figure.

    Raises:
        ValueError: If no historical valuations are available.
    """
    if history_df.empty:
        raise ValueError("At least one historical valuation is required.")

    history = history_df.copy()
    history["date"] = pd.to_datetime(history["date"])

    value_column = "total_value" if "total_value" in history.columns else "market_value"
    has_cash = "cash_value" in history.columns
    has_securities = "securities_value" in history.columns

    hover_data = []

    for row in history.itertuples(index=False):
        total_value = float(getattr(row, value_column))
        securities_value = (
            float(getattr(row, "securities_value"))
            if has_securities
            else total_value
        )
        cash_value = getattr(row, "cash_value", None) if has_cash else None
        cash_text = (
            format_number(float(cash_value), decimal_comma)
            if cash_value is not None and pd.notna(cash_value)
            else "Unavailable"
        )

        hover_data.append(
            [
                format_number(total_value, decimal_comma),
                format_number(securities_value, decimal_comma),
                cash_text,
                int(row.valued_positions),
                int(row.position_count),
                "Complete" if row.complete else "Partial",
            ]
        )

    fig = go.Figure()

    fig.add_scatter(
        x=history["date"],
        y=history[value_column],
        mode="lines+markers",
        name="Portfolio Value",
        line={
            "color": BALANCE_COLOR,
            "width": 3,
        },
        marker={
            "size": 8,
        },
        customdata=hover_data,
        hovertemplate=(
            "<b>%{x|%d.%m.%Y}</b><br>"
            "Portfolio value: %{customdata[0]} €<br>"
            "Securities: %{customdata[1]} €<br>"
            "Cash: %{customdata[2]} €<br>"
            "Valued positions: %{customdata[3]} / %{customdata[4]}<br>"
            "History: %{customdata[5]}"
            "<extra></extra>"
        ),
    )

    if snapshot_df is not None and not snapshot_df.empty:
        snapshots = snapshot_df.copy()
        snapshots["date"] = pd.to_datetime(snapshots["date"])

        snapshot_value_column = (
            "total_value"
            if "total_value" in snapshots.columns
            else "securities_value"
        )

        snapshot_hover_data = [
            [
                format_number(float(row.total_value), decimal_comma),
                format_number(float(row.securities_value), decimal_comma),
                format_number(float(row.cash_value), decimal_comma),
            ]
            for row in snapshots.itertuples(index=False)
        ]

        fig.add_scatter(
            x=snapshots["date"],
            y=snapshots[snapshot_value_column],
            mode="markers",
            name="Official Statement",
            marker={
                "size": 16,
                "symbol": "diamond",
                "color": "#D6A84B",
                "line": {
                    "width": 2,
                    "color": "#FFFFFF",
                },
            },
            customdata=snapshot_hover_data,
            hovertemplate=(
                "<b>Official statement</b><br>"
                "%{x|%d.%m.%Y}<br>"
                "Portfolio value: %{customdata[0]} €<br>"
                "Securities: %{customdata[1]} €<br>"
                "Cash: %{customdata[2]} €"
                "<extra></extra>"
            ),
        )

    fig.update_layout(
        height=380,
        hovermode="x unified",
        separators=",." if decimal_comma else ".,",
        xaxis_title=None,
        yaxis_title="EUR",
        legend={
            "orientation": "h",
            "x": 0,
            "y": 1.08,
            "xanchor": "left",
            "yanchor": "bottom",
        },
        margin={
            "t": 55,
            "b": 30,
            "l": 20,
            "r": 20,
        },
    )

    fig.update_xaxes(
        tickformat="%b %Y",
        hoverformat="%d.%m.%Y",
        showgrid=False,
    )

    fig.update_yaxes(
        showgrid=True,
        zeroline=False,
    )

    return fig


def create_asset_allocation_donut(
    allocation_df: pd.DataFrame,
    decimal_comma: bool = True,
) -> go.Figure:
    """
    Create an asset-class allocation donut.

    Args:
        allocation_df: Portfolio asset-class allocation.
        decimal_comma: Use European number formatting if True.

    Returns:
        Asset allocation donut figure.
    """
    if allocation_df.empty:
        raise ValueError("Asset allocation is empty.")

    total_value = allocation_df["market_value"].sum()

    custom_data = [
        [
            format_number(row.market_value, decimal_comma),
            format_number(row.allocation, decimal_comma),
        ]
        for row in allocation_df.itertuples()
    ]

    fig = go.Figure(
        go.Pie(
            labels=allocation_df["label"],
            values=allocation_df["market_value"],
            hole=0.62,
            sort=False,
            textinfo="none",
            customdata=custom_data,
            hovertemplate=(
                "<b>%{label}</b><br>"
                "%{customdata[0]} €<br>"
                "%{customdata[1]} %"
                "<extra></extra>"
            ),
        )
    )

    fig.add_annotation(
        x=0.5,
        y=0.5,
        text=(
            "Portfolio<br>"
            f"<b>{format_number(total_value, decimal_comma)} €</b>"
        ),
        showarrow=False,
        align="center",
    )

    fig.update_layout(
        height=380,
        showlegend=True,
        legend={
            "orientation": "v",
            "x": 1.02,
            "y": 0.5,
            "xanchor": "left",
            "yanchor": "middle",
        },
        margin={
            "t": 15,
            "b": 15,
            "l": 10,
            "r": 10,
        },
    )

    return fig


def create_broker_income_cost_chart(
    income_df: pd.DataFrame,
    decimal_comma: bool = True,
) -> go.Figure:
    """
    Create a monthly broker income, fee, and tax chart.

    Income is plotted above zero. Fees and taxes retain their signed cash-flow
    direction, so costs appear below zero and tax refunds can appear above zero.

    Args:
        income_df: Monthly income and cost aggregation.
        decimal_comma: Use European number formatting if True.

    Returns:
        Relative monthly income and cost bar chart.
    """
    if income_df.empty:
        raise ValueError("At least one income or cost period is required.")

    data = income_df.copy()
    data["date"] = pd.to_datetime(data["date"])

    fig = go.Figure()

    series = (
        ("Income", "income", POSITIVE_COLOR),
        ("Fees", "fees", NEGATIVE_COLOR),
        ("Taxes", "taxes", "#B98F8F"),
    )

    for label, column, color in series:
        values = data[column].fillna(0.0)

        fig.add_bar(
            x=data["date"],
            y=values,
            name=label,
            marker={
                "color": color,
                "line": {
                    "color": EDGE_COLOR,
                    "width": 0.5,
                },
            },
            customdata=[
                format_number(value, decimal_comma)
                for value in values
            ],
            hovertemplate=(
                f"<b>{label}</b><br>"
                "%{x|%b %Y}<br>"
                "%{customdata} €"
                "<extra></extra>"
            ),
        )

    fig.update_layout(
        barmode="relative",
        hovermode="x unified",
        separators=",." if decimal_comma else ".,",
        showlegend=True,
        legend={
            "orientation": "h",
            "x": 0,
            "y": 1.05,
            "xanchor": "left",
            "yanchor": "bottom",
        },
        xaxis_title=None,
        yaxis_title="EUR",
        margin={
            "t": 35,
            "b": 25,
            "l": 10,
            "r": 10,
        },
    )

    fig.update_xaxes(
        tickformat="%b %Y",
        hoverformat="%b %Y",
        showgrid=False,
    )

    fig.update_yaxes(
        zeroline=True,
        zerolinewidth=1,
    )

    return fig


def create_broker_overview_history(
    history_df: pd.DataFrame,
    decimal_comma: bool = True,
) -> go.Figure:
    """
    Create combined broker-account portfolio history.

    Args:
        history_df: Combined broker history.
        decimal_comma: Use European number formatting if True.

    Returns:
        Combined broker portfolio history figure.
    """
    if history_df.empty:
        raise ValueError("At least one historical valuation is required.")

    history = history_df.copy()
    history["date"] = pd.to_datetime(history["date"])

    custom_data = [
        [
            format_number(float(row.total_value), decimal_comma),
            format_number(float(row.securities_value), decimal_comma),
            format_number(float(row.cash_value), decimal_comma),
            "Complete" if row.complete else "Partial",
        ]
        for row in history.itertuples(index=False)
    ]

    fig = go.Figure()

    fig.add_scatter(
        x=history["date"],
        y=history["total_value"],
        mode="lines+markers",
        name="Broker Portfolio",
        line={
            "color": BALANCE_COLOR,
            "width": 3,
        },
        marker={
            "size": 8,
        },
        customdata=custom_data,
        hovertemplate=(
            "<b>%{x|%d.%m.%Y}</b><br>"
            "Portfolio value: %{customdata[0]} €<br>"
            "Securities: %{customdata[1]} €<br>"
            "Cash: %{customdata[2]} €<br>"
            "History: %{customdata[3]}"
            "<extra></extra>"
        ),
    )

    fig.update_layout(
        height=380,
        hovermode="x unified",
        separators=",." if decimal_comma else ".,",
        xaxis_title=None,
        yaxis_title="EUR",
        showlegend=False,
        margin={
            "t": 20,
            "b": 30,
            "l": 20,
            "r": 20,
        },
    )

    fig.update_xaxes(
        tickformat="%b %Y",
        hoverformat="%d.%m.%Y",
        showgrid=False,
    )

    fig.update_yaxes(
        showgrid=True,
        zeroline=False,
    )

    return fig


