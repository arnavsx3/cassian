import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class CassianApiError(RuntimeError):
    """Raised when the Cassian API cannot provide dashboard data."""


def normalize_base_url(base_url: str) -> str:
    return base_url.strip().rstrip("/")


def fetch_json(
    *,
    base_url: str,
    path: str,
    timeout_seconds: float = 30.0,
) -> Any:
    url = f"{normalize_base_url(base_url)}/{path.lstrip('/')}"
    request = Request(url, headers={"Accept": "application/json"})

    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise CassianApiError(
            f"Cassian API returned HTTP {exc.code} for {path}."
        ) from exc
    except TimeoutError as exc:
        raise CassianApiError(f"Cassian API timed out while loading {path}.") from exc
    except URLError as exc:
        raise CassianApiError(
            f"Could not reach the Cassian API at {normalize_base_url(base_url)}."
        ) from exc
    except json.JSONDecodeError as exc:
        raise CassianApiError(f"Cassian API returned invalid JSON for {path}.") from exc
