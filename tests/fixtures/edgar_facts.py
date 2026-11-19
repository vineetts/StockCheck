"""Minimal SEC companyfacts payload in the real JSON shape."""


def _dur(val, fy, end, start, form="10-K", filed=None):
    return {"start": start, "end": end, "val": val, "fy": fy, "fp": "FY", "form": form,
            "filed": filed or f"{int(end[:4])}-08-15", "accn": f"0000-{end}"}


def _inst(val, end, form="10-K", filed=None):
    return {"end": end, "val": val, "fy": int(end[:4]), "fp": "FY", "form": form,
            "filed": filed or f"{int(end[:4])}-08-15", "accn": f"0000-{end}"}


def acme_facts(revenue_2025=1000e6):
    return {"cik": 1234, "entityName": "Acme Corp", "facts": {
        "us-gaap": {
            "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": [
                _dur(revenue_2025, 2025, "2025-06-30", "2024-07-01"),
                _dur(900e6, 2024, "2024-06-30", "2023-07-01"),
                _dur(800e6, 2023, "2023-06-30", "2022-07-01"),
                _dur(240e6, 2025, "2025-06-30", "2025-04-01", form="10-Q"),  # quarter: ignored
            ]}},
            "NetIncomeLoss": {"units": {"USD": [
                _dur(150e6, 2025, "2025-06-30", "2024-07-01"),
                _dur(120e6, 2024, "2024-06-30", "2023-07-01"),
            ]}},
            "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": [
                _dur(220e6, 2025, "2025-06-30", "2024-07-01"),
                _dur(180e6, 2024, "2024-06-30", "2023-07-01"),
                _dur(140e6, 2023, "2023-06-30", "2022-07-01"),
            ]}},
            "LongTermDebt": {"units": {"USD": [_inst(250e6, "2025-06-30"), _inst(250e6, "2024-06-30")]}},
            "CommonStockSharesOutstanding": {"units": {"shares": [_inst(100e6, "2025-06-30"),
                                                                  _inst(101e6, "2024-06-30")]}},
        }}}


TICKERS = {"0": {"cik_str": 1234, "ticker": "ACME", "title": "Acme Corp"},
           "1": {"cik_str": 1067983, "ticker": "BRK-B", "title": "Berkshire Hathaway"}}
