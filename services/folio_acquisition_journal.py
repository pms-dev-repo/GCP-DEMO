"""Fixed, identifier-free acquisition diagnostics; never log exception text."""
import logging


def journal_failure(stage, operation, error, http_status=None):
    if stage not in {"read", "parse"} or operation not in {"getFolio", "getGuestsTransactions"}:
        raise ValueError("invalid_journal_context")
    category = "parser_or_validation" if stage == "parse" else "acquisition_failed"
    # Dynamic exception names can contain untrusted content. Keep only known names.
    name = type(error).__name__
    if name not in {"FolioError", "OhipError", "ValueError", "TypeError", "TimeoutError", "ConnectionError"}:
        name = "OtherException"
    status = http_status if type(http_status) is int and 100 <= http_status <= 599 else None
    event = dict(stage=stage, operation=operation, http_status=status,
                 exception_class=name, failure_category=category)
    logging.getLogger(__name__).warning("folio_acquisition_failure %s", event)
    return event
