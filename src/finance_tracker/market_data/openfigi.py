import os

import httpx


OPENFIGI_URL = "https://api.openfigi.com/v3/mapping"

DEFAULT_CURRENCY = "EUR"

EXCHANGE_PRIORITY = {
    "GY": 100,  # Xetra
    "GT": 100,  # Xetra ETF Exchange
    "GF": 90,   # Frankfurt
    "GZ": 80,   # gettex
    "GR": 70,   # Germany composite
    "GD": 60,   # Düsseldorf
}

PREFERRED_EXCHANGES = {
    "Common Stock": ("GY", "GF", "GZ", "GR", "GD"),
    "Mutual Fund": ("GT", "GF", "GZ", "GR", "GD"),
}


def _get_headers() -> dict[str, str]:
    """
    Build OpenFIGI request headers.

    Returns:
        HTTP request headers.
    """
    headers = {
        "Content-Type": "application/json",
    }

    api_key = os.getenv("OPENFIGI_API_KEY")

    if api_key:
        headers["X-OPENFIGI-APIKEY"] = api_key

    return headers


def _create_mapping_job(
    isin: str,
    currency: str | None = DEFAULT_CURRENCY,
) -> dict:
    """
    Create an OpenFIGI mapping request for an ISIN.

    Args:
        isin: International Securities Identification Number.
        currency: Preferred trading currency.

    Returns:
        OpenFIGI mapping job.
    """
    job = {
        "idType": "ID_ISIN",
        "idValue": isin,
    }

    if currency is not None:
        job["currency"] = currency

    return job


def _get_preferred_exchange_order(
    security_type: str | None,
) -> tuple[str, ...]:
    """
    Return preferred exchanges for a security type.

    Args:
        security_type: OpenFIGI security type.

    Returns:
        Ordered preferred exchange codes.
    """
    return PREFERRED_EXCHANGES.get(
        security_type,
        ("GY", "GT", "GF", "GZ", "GR", "GD"),
    )


def _filter_preferred_candidates(
    candidates: list[dict],
) -> list[dict]:
    """
    Filter candidates to preferred German trading venues.

    Args:
        candidates: OpenFIGI mapping candidates.

    Returns:
        Preferred German candidates, or original candidates if none match.
    """
    if not candidates:
        return []

    security_type = candidates[0].get("securityType2")
    preferred_exchanges = _get_preferred_exchange_order(
        security_type,
    )

    filtered = [
        candidate
        for candidate in candidates
        if candidate.get("exchCode") in preferred_exchanges
    ]

    return filtered or candidates


def _candidate_score(candidate: dict) -> int:
    """
    Calculate the ranking score for an OpenFIGI candidate.

    Args:
        candidate: OpenFIGI mapping candidate.

    Returns:
        Candidate ranking score.
    """
    exchange = candidate.get("exchCode")

    return EXCHANGE_PRIORITY.get(exchange, 0)


def rank_candidates(candidates: list[dict]) -> list[dict]:
    """
    Filter and rank OpenFIGI candidates.

    Args:
        candidates: OpenFIGI mapping candidates.

    Returns:
        Preferred candidates ordered by exchange priority.
    """
    filtered = _filter_preferred_candidates(candidates)

    return sorted(
        filtered,
        key=_candidate_score,
        reverse=True,
    )


def select_preferred_candidates(
    candidates: list[dict],
) -> list[dict]:
    """
    Select candidates from the highest-priority available exchange.

    Args:
        candidates: Ranked OpenFIGI mapping candidates.

    Returns:
        Candidates from the best available exchange.
    """
    if not candidates:
        return []

    security_type = candidates[0].get("securityType2")
    preferred_exchanges = _get_preferred_exchange_order(
        security_type,
    )

    for exchange in preferred_exchanges:
        matching = [
            candidate
            for candidate in candidates
            if candidate.get("exchCode") == exchange
        ]

        if matching:
            return matching

    return candidates


def resolve_isin(
    isin: str,
    currency: str | None = DEFAULT_CURRENCY,
) -> list[dict]:
    """
    Resolve an ISIN to preferred OpenFIGI candidates.

    Args:
        isin: International Securities Identification Number.
        currency: Preferred trading currency.

    Returns:
        Preferred OpenFIGI candidate instruments.

    Raises:
        RuntimeError: If the OpenFIGI request fails.
    """
    payload = [
        _create_mapping_job(
            isin=isin,
            currency=currency,
        )
    ]

    response = httpx.post(
        OPENFIGI_URL,
        headers=_get_headers(),
        json=payload,
        timeout=15.0,
    )

    response.raise_for_status()

    result = response.json()[0]

    if "error" in result:
        raise RuntimeError(
            f"OpenFIGI error for {isin}: {result['error']}"
        )

    candidates = rank_candidates(
        result.get("data", [])
    )

    return select_preferred_candidates(candidates)


def resolve_isins(
    isins: list[str],
    currency: str | None = DEFAULT_CURRENCY,
) -> dict[str, list[dict]]:
    """
    Resolve multiple ISINs through OpenFIGI.

    Args:
        isins: ISINs to resolve.
        currency: Preferred trading currency.

    Returns:
        Preferred candidate instruments keyed by ISIN.

    Raises:
        RuntimeError: If an OpenFIGI request fails.
    """
    if not isins:
        return {}

    api_key = os.getenv("OPENFIGI_API_KEY")
    max_batch_size = 100 if api_key else 10

    resolved = {}

    for start in range(0, len(isins), max_batch_size):
        batch = isins[start:start + max_batch_size]

        payload = [
            _create_mapping_job(
                isin=isin,
                currency=currency,
            )
            for isin in batch
        ]

        response = httpx.post(
            OPENFIGI_URL,
            headers=_get_headers(),
            json=payload,
            timeout=15.0,
        )

        response.raise_for_status()

        results = response.json()

        for isin, result in zip(batch, results, strict=True):
            if "error" in result:
                raise RuntimeError(
                    f"OpenFIGI error for {isin}: "
                    f"{result['error']}"
                )

            candidates = rank_candidates(
                result.get("data", [])
            )

            resolved[isin] = select_preferred_candidates(
                candidates
            )

    return resolved