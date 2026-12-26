"""What the agent may do (screen 180). Fixed in code: no request and no setting changes it, and
the agent has no tool for anything beyond it. `available` says whether the thing exists yet."""


def _item(key, label, available=True):
    return {"key": key, "label": label, "available": available}


AUTONOMY = "assisted"

ALLOWED = (
    _item("product_knowledge_analysis", "Product knowledge analysis"),
    _item("marketing_research", "Marketing research", False),
    _item("content_draft_generation", "Content draft generation", False),
    _item("performance_analysis", "Performance analysis", False),
    _item("report_preparation", "Report preparation", False),
    _item("optimization_recommendations", "Optimization recommendations", False),
)

APPROVAL_REQUIRED = (
    _item("confirmed_fact_changes", "Changes to confirmed facts"),
    _item("strategy_activation", "Strategy activation", False),
    _item("weekly_plan_activation", "Weekly plan activation", False),
    _item("telegram_publishing", "Telegram publishing", False),
    _item("approved_content_changes", "Changes to approved content", False),
    _item("active_strategy_changes", "Changes to active strategy", False),
)

RESTRICTED = (
    _item("spending_money", "Spending money"),
    _item("changing_integration_credentials", "Changing integration credentials"),
    _item("changing_team_permissions", "Changing team permissions"),
    _item("deleting_products", "Deleting products"),
    _item("increasing_ai_budget", "Increasing AI budget limits"),
)
