"""Phase benchmark (SPEC §14.1.4): companies whose lifecycle phase is not controversial.

The expected phases were written down before the tool was run on any of them. Do not edit
one to match a result: a miss is reviewed and explained in README.md in this folder.
"""
EXPECTED = {
    1: ["JOBY", "ACHR", "QS", "PLUG", "IONQ", "RGTI", "LCID", "BRN.AX"],
    2: ["SNOW", "NET", "MDB", "IOT", "S", "GTLB", "RBRK", "TEM"],
    3: ["AMZN", "NOW", "NFLX", "UBER", "MELI", "DDOG", "SHOP", "LLY", "AXON", "XRO.AX", "WTC.AX", "HUB.AX"],
    4: ["AAPL", "KO", "PG", "JNJ", "MCD", "PEP", "HD", "CSCO", "TXN", "CL", "UNP", "LMT",
        "WES.AX", "WOW.AX", "TLS.AX", "COL.AX", "BXB.AX", "TCL.AX"],
    5: ["INTC", "KSS", "M", "NWL", "WU", "CHGG", "HBI", "LUMN", "SIRI", "NEC.AX"],
}
COMPANIES = {symbol: phase for phase, symbols in EXPECTED.items() for symbol in symbols}
TARGET = 0.80
