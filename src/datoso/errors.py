"""Errors seeds raise for expected failures, and how core reports them."""
import logging

logger = logging.getLogger(__name__)


class SeedError(Exception):
    """An expected seed failure: core shows its message without a traceback."""


class SeedFetchError(SeedError):
    """The fetch can't complete (site down, captcha, missing tool…); core stops that seed's fetch."""


class DownloadError(SeedFetchError):
    """A download tool (wget, curl, aria2c) failed: its exit code was not 0."""


class SeedProcessError(SeedError):
    """One DAT can't be processed; core marks that DAT as Error and continues with the next one."""


def report(exc: BaseException, context: str) -> None:
    """Log an error: a SeedError as its message, anything else also with its traceback (-v and the log file)."""
    if isinstance(exc, SeedError):
        logger.error('%s: %s', context, exc)
        return
    logger.error('%s: %s: %s', context, type(exc).__name__, exc)
    logger.debug('Traceback:', exc_info=exc)
