from pathlib import Path
from finance_tracker.extractors import scalable
from finance_tracker.plots import create_bank_plot

if __name__ == "__main__":
    sample_file = Path(__file__).parent.parent / "data" / "raw" / "scalable_capital_broker" / "20260802 Monthly account statement Broker Scalable Capital.pdf"
    print(sample_file)
    sample_data = scalable.extract_data(sample_file)
    sample_data = sample_data.rename(columns={"Datum": "date", "Erläuterung": "description", "Betrag EUR": "amount",})
    print(sample_data.head())
    # fig = create_bank_plot(sample_data, sample_balances)
    # fig.show()