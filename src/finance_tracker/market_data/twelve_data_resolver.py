from difflib import SequenceMatcher

from finance_tracker.market_data.twelve_data import _get


PREFERRED_MIC_CODES = {
    "XETR": 100,
    "XFRA": 90,
    "XMUN": 80,
    "XDUS": 70,
}


def _name_similarity(
    source_name: str,
    candidate_name: str,
) -> float:
    """
    Calculate similarity between instrument names.

    Args:
        source_name: Instrument name from the local database.
        candidate_name: Instrument name returned by Twelve Data.

    Returns:
        Similarity score between 0.0 and 1.0.
    """
    return SequenceMatcher(
        None,
        source_name.lower(),
        candidate_name.lower(),
    ).ratio()


def _candidate_score(
    candidate: dict,
    instrument_name: str,
) -> float:
    """
    Calculate a suitability score for a Twelve Data candidate.

    Args:
        candidate: Twelve Data symbol candidate.
        instrument_name: Local instrument name.

    Returns:
        Candidate score.
    """
    score = 0.0

    if candidate.get("currency") == "EUR":
        score += 100.0

    mic_code = candidate.get("mic_code")

    if mic_code in PREFERRED_MIC_CODES:
        score += PREFERRED_MIC_CODES[mic_code]

    access = candidate.get("access") or {}

    if access.get("plan") == "Basic":
        score += 200.0

    candidate_name = candidate.get("instrument_name") or ""

    score += _name_similarity(
        instrument_name,
        candidate_name,
    ) * 50.0

    return score


def search_symbol(
    symbol: str,
    outputsize: int = 30,
) -> list[dict]:
    """
    Search the Twelve Data symbol catalogue.

    Args:
        symbol: Symbol or text to search.
        outputsize: Maximum number of candidates.

    Returns:
        Twelve Data symbol candidates.
    """
    params = {
        "symbol": symbol,
        "outputsize": outputsize,
        "show_plan": "true",
    }

    response = _get(
        endpoint="symbol_search",
        params=params,
    )

    result = response.json()

    if result.get("status") == "error":
        raise RuntimeError(
            f"Twelve Data symbol search failed for {symbol}: "
            f"{result.get('message', result)}"
        )

    return result.get("data", [])


def analyze_symbol(
    symbol: str,
    instrument_name: str,
) -> list[dict]:
    """
    Search and rank Twelve Data candidates for an instrument.

    Args:
        symbol: OpenFIGI-derived ticker.
        instrument_name: Local instrument name.

    Returns:
        Ranked Twelve Data candidates.
    """
    candidates = search_symbol(symbol)

    analyzed = []

    for candidate in candidates:
        item = candidate.copy()

        item["score"] = _candidate_score(
            candidate=candidate,
            instrument_name=instrument_name,
        )

        analyzed.append(item)

    return sorted(
        analyzed,
        key=lambda candidate: candidate["score"],
        reverse=True,
    )