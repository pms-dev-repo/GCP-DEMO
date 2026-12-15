class DemoDataError(Exception):
    """The requested fixture data could not be prepared."""


class DailyPlannerExportError(DemoDataError):
    """The requested planner export could not be prepared."""
