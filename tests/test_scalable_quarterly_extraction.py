import pdfplumber
from pathlib import Path
from finance_tracker.extractors.scalable_quarterly import extract_data, QuarterlyStatementResult


if __name__ == "__main__":


    sample_file = Path(__file__).parent.parent / "data" / "raw" / "scalable_primary/quarterly/20260720 Bericht ueber die Finanzportfolioverwaltung Primary Scalable Capital.pdf"
    print(sample_file)
    sample_data = extract_data(sample_file)


    with pdfplumber.open(sample_file) as pdf:
        for page_number, page in enumerate(pdf.pages, start=1):
            print(f"\nPAGE {page_number}")

            for table_number, table in enumerate(
                    page.extract_tables(),
                    start=1,
            ):
                print(f"\nTABLE {table_number}")

                for row in table:
                    print(row)

    # print(sample_data)