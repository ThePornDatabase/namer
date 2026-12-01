import time
from enum import Enum
from io import BytesIO
from typing import Optional

from loguru import logger
from requests import Session
from requests.exceptions import ConnectionError, Timeout, ChunkedEncodingError
from requests_cache import CacheMixin
from requests_ratelimiter import LimiterMixin, LimiterSession


class RequestType(Enum):
    GET = 'GET'
    POST = 'POST'
    HEAD = 'HEAD'


class CachedLimiterSession(CacheMixin, LimiterMixin, Session):
    """Session with caching and rate-limiting."""


class Http:
    RATE_LIMIT = {
        'per_minute': 60,
        'requests_per_period': 10,
        'period': 10,
        'burst': 1,
    }

    RETRIES = 3
    RETRY_BACKOFF = 1
    RETRY_STATUSES = (429, 500, 502, 503, 504)

    session = LimiterSession(**RATE_LIMIT)

    @staticmethod
    def create_cache_session(*args, **kwargs) -> CachedLimiterSession:
        return CachedLimiterSession(*args, **{**Http.RATE_LIMIT, **kwargs})

    @staticmethod
    def request(method: RequestType, url: str, **kwargs):
        logger.debug(f'Requesting {method.value} "{url}"')

        retries = kwargs.pop('retries', Http.RETRIES)
        backoff = kwargs.pop('retry_backoff', Http.RETRY_BACKOFF)

        cache_session: Optional[CachedLimiterSession] = kwargs.pop('cache_session', None)
        session = cache_session if isinstance(cache_session, CachedLimiterSession) else Http.session

        for attempt in range(retries + 1):
            try:
                response = session.request(method.value, url, **kwargs)
                if response.status_code not in Http.RETRY_STATUSES or attempt >= retries:
                    return response

                retry_after = response.headers.get('Retry-After')
                try:
                    delay = float(retry_after) if retry_after else backoff * (2 ** attempt)
                except (ValueError, TypeError):
                    delay = backoff * (2 ** attempt)

                response.close()

                logger.warning(f'HTTP {response.status_code} for "{url}". Retrying in {delay:.1f}s ({attempt + 1}/{retries})')
                time.sleep(delay)
            except (ConnectionError, Timeout, ChunkedEncodingError) as error:
                if attempt >= retries:
                    raise

                delay = backoff * (2 ** attempt)

                logger.warning(f'{type(error).__name__} for "{url}". Retrying in {delay:.1f}s ({attempt + 1}/{retries})')
                time.sleep(delay)

        raise RuntimeError('Unexpected retry loop termination')

    @staticmethod
    def get(url: str, **kwargs):
        return Http.request(RequestType.GET, url, **kwargs)

    @staticmethod
    def post(url: str, **kwargs):
        return Http.request(RequestType.POST, url, **kwargs)

    @staticmethod
    def head(url: str, **kwargs):
        return Http.request(RequestType.HEAD, url, **kwargs)

    @staticmethod
    def download_file(url: str, **kwargs) -> Optional[BytesIO]:
        kwargs.setdefault('stream', True)

        with Http.get(url, **kwargs) as response:
            if not response.ok:
                return None

            file = BytesIO()

            for data in response.iter_content(1024):
                if data:
                    file.write(data)

            file.seek(0)
            return file
