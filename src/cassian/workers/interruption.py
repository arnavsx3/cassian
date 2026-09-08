import json
import logging
from dataclasses import dataclass
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

IMDS_BASE_URL = "http://169.254.169.254/latest"
IMDS_TOKEN_URL = f"{IMDS_BASE_URL}/api/token"
SPOT_ACTION_URL = f"{IMDS_BASE_URL}/meta-data/spot/instance-action"


@dataclass(frozen=True, slots=True)
class SpotInterruptionNotice:
    action: str
    interruption_time: str | None


class InterruptionMonitor(Protocol):
    def check(self) -> SpotInterruptionNotice | None: ...


class ImdsSpotInterruptionMonitor:
    def __init__(self, timeout_seconds: float = 1.0) -> None:
        self.timeout_seconds = timeout_seconds
        self._token: str | None = None

    def check(self) -> SpotInterruptionNotice | None:
        try:
            token = self._token or self._fetch_token()
            if token is None:
                return None

            request = Request(
                SPOT_ACTION_URL,
                headers={"X-aws-ec2-metadata-token": token},
            )

            try:
                with urlopen(request, timeout=self.timeout_seconds) as response:
                    payload = json.loads(response.read().decode("utf-8"))
            except HTTPError as exc:
                if exc.code == 404:
                    return None
                if exc.code in {401, 403}:
                    self._token = None
                    return None
                raise

            action = payload.get("action")
            if not isinstance(action, str):
                logger.warning("IMDS interruption response had no valid action")
                return None

            interruption_time = payload.get("time")
            return SpotInterruptionNotice(
                action=action,
                interruption_time=(
                    interruption_time if isinstance(interruption_time, str) else None
                ),
            )
        except (HTTPError, URLError, OSError, TimeoutError, ValueError) as exc:
            logger.warning("Could not query Spot interruption metadata: %s", exc)
            return None

    def _fetch_token(self) -> str | None:
        request = Request(
            IMDS_TOKEN_URL,
            method="PUT",
            headers={
                "X-aws-ec2-metadata-token-ttl-seconds": "21600",
            },
        )

        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                self._token = response.read().decode("utf-8")
                return self._token
        except (HTTPError, URLError, OSError, TimeoutError) as exc:
            logger.warning("Could not retrieve IMDSv2 token: %s", exc)
            return None
