"""Every threshold, weight and limit in one place.

SPEC.md says every number it gives is a configurable default. They live here, not inline.
`load_config()` deep-merges user overrides (Settings page from Phase 2) on top of DEFAULTS.
Percentages are fractions (0.03 = 3%); "pts" are fractions too (0.01 = 1 percentage point).
"""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict[str, Any] = {
    # ------------------------------------------------------------------ data layer (§5)
    "data": {
        "reconcile_tolerance": 0.02,  # §5.4
        "reconcile_period_slack_days": 10,  # Yahoo and EDGAR period-end dates may differ by a few days
        "cache_ttl_s": {
            "price_open": 15 * 60,  # §5.3: 15 minutes during market hours, else until next open
            "statements": 7 * 24 * 3600,  # 7 days, or until a newer period is detected
            "profile": 7 * 24 * 3600,
            "analyst_news": 6 * 3600,
            "agent_news": 24 * 3600,
            "edgar_facts": 7 * 24 * 3600,
            "edgar_tickers": 7 * 24 * 3600,
            "search": 7 * 24 * 3600,
        },
        "sec_max_requests_per_s": 8,  # SEC fair access allows 10/s; stay under it
        "http_timeout_s": 20,
        "http_retries": 3,
        "history_period": "1y",
        "max_parallel_fetches": 6,
    },
    # ------------------------------------------------------------------ metrics (§6.2)
    "metrics": {
        "tax_rate_default": 0.25,
        "tax_rate_min": 0.0,
        "tax_rate_max": 0.40,
        "cagr_max_span_years": 5,  # revenue CAGR window (§6.3 "3-5 year CAGR")
        "dividend_cut_tolerance": 0.01,  # DPS falling by more than this counts as a cut
    },
    # ------------------------------------------------------------------ phase (§6.3)
    "phase": {
        "growing_cagr": 0.03,
        "returning_crr": 0.25,
        "decline_g": -0.02,
        "hyper_g": 0.10,
        "hyper_min_om": -0.40,
        "capital_return_crr": 0.40,
        "op_leverage_om_trend": 0.01,
        "confidence_band_g": 0.02,
        "confidence_band_om": 0.02,
        "confidence_band_crr": 0.08,
        "min_years": 2,
    },
    # ------------------------------------------------------------------ valuation (§6.4-6.5)
    "valuation": {
        "multiple_caps": {"pe": 150, "fwd_pe": 150, "pb": 50, "ev_ebitda": 80, "ps": 60, "pgp": 120,
                          "pfcf": 150},
        # §6.4 generic defaults without peers. fwd_pe/pfcf have no spec value: see DECISIONS.md D-07.
        "generic_multiples": {"pe": 15.0, "fwd_pe": 15.0, "ev_ebitda": 10.0, "ps": 3.0, "pgp": 6.0,
                              "pb": 2.0, "pfcf": 15.0},
        "beta_default": 1.0,
        "cost_of_debt_spread": 0.02,
        "dcf_years": 10,
        "dcf_fade": True,
        "dcf_growth_min": 0.0,
        "dcf_growth_max": 0.15,
        "reverse_dcf_low": -0.5,
        "reverse_dcf_high": 1.0,
        "sensitivity_discount_steps": [-0.02, -0.01, 0.0, 0.01, 0.02],
        "sensitivity_tg_steps": [-0.01, -0.005, 0.0, 0.005, 0.01],
        "estimated_method_cap": 1,  # TAM, replacement cost, sum of parts never rated above 1
        "er_max": 1.0,  # expected-return bisection upper bound
        # §6.5.2 matrix: ratings for phases 1..5. None = check only (never blended).
        "matrix": {
            "tam": [2, 2, 1, 0, 0],
            "ps": [2, 2, 2, 1, 0],
            "pgp": [1, 2, 2, 1, 0],
            "fwd_pe": [0, 0, 2, 2, 0],
            "fwd_pfcf": [0, 0, 2, 2, 0],
            "pe": [0, 0, 1, 2, 0],
            "pfcf": [0, 0, 1, 2, 0],
            "dcf": [0, 0, 1, 3, 0],
            "reverse_dcf": [None, None, None, None, None],
            "ev_ebitda": [0, 0, 1, 2, 0],
            "p_owner": [0, 0, 0, 2, 0],
            "graham": [0, 0, 0, 1, 2],
            "book": [0, 0, 0, 0, 2],
            "replacement": [0, 0, 0, 0, 1],
            "sotp": [0, 0, 0, 0, 1],
            "roe_pb": [0, 0, 0, 0, 0],  # banks/insurers only; rating set by sector rules
        },
        "estimated_methods": ["tam", "replacement", "sotp"],
        "reit_book_min_rating": 2,  # REITs: P/B as NAV proxy (DECISIONS.md D-09)
    },
    # ------------------------------------------------------------------ expected return (§6.6)
    "expected_return": {"bisection_iterations": 200},
    # ------------------------------------------------------------------ quality checks (§6.7)
    "checks": {
        "gm_trend": {"pass": -0.005, "warn": -0.02},
        "share_cagr": {"p12": (0.03, 0.06), "p35": (0.005, 0.02), "p4": (0.0, 0.01)},
        "sbc_pct_rev": {"p12": (0.10, 0.20), "p35": (0.05, 0.10)},
        "roic_vs_wacc": {"pass_spread": 0.03, "warn_spread": 0.0},
        "cash_returned_p5": (0.30, 0.10),
        "rev_growth_p1": (0.30, 0.15),
        "rev_growth_p2": (0.20, 0.10),
        "losses_narrowing_p2": (0.01, 0.0),
        "rule_of_40": (40.0, 25.0),
        "om_expanding_p3": (0.005, -0.005),
        "rev_growth_p4": (0.02, 0.0),
        "div_cover_p4": (1.5, 1.0),
        "cash_backed": (0.9, 0.6),
        "runway": (3.0, 1.5),
        "debt_load": (2.0, 3.5),
        "interest_cover": (8.0, 3.0),
        "current_ratio_p5": (1.5, 1.0),
        "status_score": {"pass": 1.0, "warn": 0.5, "fail": 0.0},
    },
    "dividend_safety": {"fcf_payout_max": 0.60, "nd_ebitda_max": 2.5},
    # ------------------------------------------------------------------ area ratings (§6.8)
    "areas": {
        "names": ["Moat", "Management", "Growth & profits", "Balance sheet"],
        "ai_share": 0.5,  # moat/management: 50% numbers + 50% AI when AI available
        "gm_level": [(0.60, 5.0), (0.40, 3.5), (0.20, 2.0), (float("-inf"), 1.0)],
        "roic_spread": [(0.10, 5.0), (0.05, 4.0), (0.0, 2.5), (float("-inf"), 1.0)],
        # gross margin vs peer median: piecewise-linear anchors (pts, score). DECISIONS.md D-11.
        "gm_vs_peer_anchors": [(-0.10, 1.0), (-0.05, 3.0), (0.05, 3.0), (0.10, 5.0)],
        "insider": [(0.10, 5.0), (0.05, 4.0), (0.01, 3.0), (float("-inf"), 2.0)],
        # §6.9.1 phase defaults (percent)
        "phase_weights": {
            1: {"Moat": 20, "Management": 15, "Growth & profits": 40, "Balance sheet": 25},
            2: {"Moat": 25, "Management": 15, "Growth & profits": 45, "Balance sheet": 15},
            3: {"Moat": 25, "Management": 20, "Growth & profits": 35, "Balance sheet": 20},
            4: {"Moat": 30, "Management": 30, "Growth & profits": 20, "Balance sheet": 20},
            5: {"Moat": 10, "Management": 25, "Growth & profits": 15, "Balance sheet": 50},
        },
        "adjust_cap_per_source": 10,
        "adjust_cap_total": 10,
    },
    # ------------------------------------------------------------------ decision (§6.10)
    "mos": {
        "base": 0.15,
        "min": 0.10,
        "max": 0.40,
        "phase_1_2": 0.10,
        "cyclical": 0.10,
        "emerging": 0.05,
        "nd_ebitda_over": 3.0,
        "nd_ebitda": 0.05,
        "thin_years": 3,
        "thin_max_na_inputs": 2,
        "thin": 0.05,
        "red_flag_each": 0.05,
        "red_flag_max": 0.10,
        "hype_perfection": 0.10,
        "hype_sentiment": 0.05,
        "wide_moat_area": 4.0,
        "wide_moat_om_sd": 0.03,
        "wide_moat": -0.05,
        "negative_sentiment_drawdown": 0.25,
    },
    "decision": {"min_business_buy": 3.5, "low_business": 2.5, "valuation_span": 0.4},
    # ------------------------------------------------------------------ hype triggers (§6.11)
    "hype": {
        "near_high": 0.90,
        "six_month_return": 0.30,
        "multiple_vs_peer": 2.0,
        "implied_vs_hist_growth": 0.10,
    },
    # ------------------------------------------------------------------ QA (§11)
    "qa": {
        "number_rel_tolerance": 0.01,
        "number_pct_tolerance": 0.005,  # 0.5 pt
        "allow_numbers_in_cited_passage": True,  # DECISIONS.md D-14
        "max_fix_retries": 2,
        "news_window_days": 90,
        "score_min": 0.0,
        "score_max": 5.0,
        "weight_adjust_max": 10,
    },
    # ------------------------------------------------------------------ industry classification
    "industry": {
        # Lower-cased substrings matched against Yahoo industry (and sector where noted).
        "banks": ["banks", "bank"],
        "insurers": ["insurance"],
        "reits": ["reit"],
        "miners": ["mining", "metals", "gold", "silver", "copper", "coal", "uranium", "aluminum",
                   "steel", "oil & gas e&p", "oil & gas integrated", "other precious"],
        "cyclical": ["mining", "metals", "gold", "silver", "copper", "coal", "uranium", "aluminum",
                     "steel", "oil & gas", "airlines", "chemicals", "auto manufacturers", "auto parts"],
        "cyclical_sectors": ["energy"],
        "software": ["software"],
    },
    # ------------------------------------------------------------------ trade history & performance (§19)
    "performance": {
        "base_currency": "AUD",
        "fy_start_month": 7,  # Australian financial year: 1 July – 30 June
        "history_ttl_s": 12 * 3600,  # daily price/dividend/split history
        "irr_low": -0.9999,
        "irr_high": 100.0,
        "irr_iterations": 300,
        "annualise_min_days": 365,  # shorter periods show the period return, not annualised
        "scenario_low_quantile": 0.10,  # bear band
        "scenario_high_quantile": 0.90,  # bull band
        "scenario_points_per_year": 12,
        "max_upload_rows": 20000,
    },
    # ------------------------------------------------------------------ jobs / UI
    "jobs": {"max_workers": 4},
}


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config(overrides: dict | None = None) -> dict:
    return deep_merge(DEFAULTS, overrides or {})


def db_path() -> Path:
    p = os.environ.get("STOCK_ANALYSER_DB")
    return Path(p) if p else ROOT / "var" / "stock_analyser.db"


def load_env() -> None:
    """Load `.env` into the process environment. Values are never logged or stored."""
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover
        return
    load_dotenv(ROOT / ".env", override=False)


def sec_user_agent() -> str | None:
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    return ua or None
