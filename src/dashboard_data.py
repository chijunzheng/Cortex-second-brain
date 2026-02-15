"""Compatibility shim for dashboard data module location."""

from importlib import import_module as _import_module

_impl = _import_module("src.domain.finance.analytics.dashboard_data")

rebuild_dashboard_data = _impl.rebuild_dashboard_data
update_dashboard_incremental = _impl.update_dashboard_incremental
ensure_dashboard_sheets = _impl.ensure_dashboard_sheets
get_monthly_summary_store = _impl.get_monthly_summary_store
get_daily_spending_store = _impl.get_daily_spending_store
clear_monthly_summary_store = _impl.clear_monthly_summary_store
clear_daily_spending_store = _impl.clear_daily_spending_store


def __getattr__(name):
    return getattr(_impl, name)


def __dir__():
    return sorted(set(globals()) | set(dir(_impl)))
