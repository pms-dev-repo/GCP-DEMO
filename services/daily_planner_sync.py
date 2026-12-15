from services.demo import figures


def sync_daily_planner(code):
    return {"rows_loaded": len(figures(code))}
