from pathlib import Path
from finance_tracker.extractors import sparkasse
from finance_tracker.plots import create_bank_plot

if __name__ == "__main__":
    sample_file = Path(__file__).parent.parent / "data" / "raw" / "sparkasse_giro" / "Konto_1225750985-Auszug_2026_0010.PDF"
    print(sample_file)
    sample_data, sample_balances = sparkasse.extract_data(sample_file)
    sample_data = sample_data.rename(columns={"Datum": "date", "Erläuterung": "description", "Betrag EUR": "amount",})
    sample_balances = sample_balances.rename(columns={"Datum": "date", "Betrag EUR": "value",})
    print(f'sample data:\n {sample_data.head()}\n sample balances:\n {sample_balances.head()}')
    fig = create_bank_plot(sample_data, sample_balances)
    fig.show()