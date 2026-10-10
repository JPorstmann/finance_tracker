from pathlib import Path
from src.finance_tracker.extractors import sparkasse

if __name__ == "__main__":
    sample_file = Path(__file__).parent.parent / "data" / "raw" / "sparkasse_giro" / "Konto_1225750985-Auszug_2026_0009.PDF"
    print(sample_file)
    sample_data, sample_balances = sparkasse.extract_data(sample_file)
    print(f'sample data:\n {sample_data.head()}\n sample balances:\n {sample_balances.head()}')