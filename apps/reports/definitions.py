"""What every reported number means and where it comes from (screen 151). Code computes by
these words; change both together."""

LEDGER = "mavio_publishing_log"
TASKS = "mavio_task_log"
TRACKER = "mavio_link_tracker"
PERSON = "entered_by_a_person"


def _metric(key, name, unit, source, definition, limitation) -> dict:
    return {
        "key": key,
        "name": name,
        "unit": unit,
        "source": source,
        "definition": definition,
        "limitation": limitation,
    }


METRICS = (
    _metric(
        "tracked_clicks",
        "Tracked link clicks",
        "clicks",
        TRACKER,
        "Requests of Mavio's short links by what looks like a person, counted by day.",
        "Not unique people, visits or conversions. Repeats, bots and previews are left out.",
    ),
    _metric(
        "published_posts",
        "Published posts",
        "posts",
        LEDGER,
        "Posts that Telegram confirmed as sent, by the day they were sent.",
        "Says nothing about who saw them.",
    ),
    _metric(
        "published_by_person",
        "Published, as a person says",
        "posts",
        PERSON,
        "Posts whose sending was uncertain and that a person marked as published.",
        "Not confirmed by Telegram, so never added to the confirmed number.",
    ),
    _metric(
        "planned_tasks",
        "Planned tasks",
        "tasks",
        TASKS,
        "Tasks not cancelled whose time, else deadline, else plan week starts in the range.",
        "A task with no date and no plan is in no range.",
    ),
    _metric(
        "completed_tasks",
        "Completed tasks",
        "tasks",
        TASKS,
        "Of the planned tasks, those that are completed now.",
        "Finishing work does not show that it worked.",
    ),
    _metric(
        "completion_rate",
        "Completion rate",
        "percent",
        TASKS,
        "Completed tasks divided by planned tasks.",
        "Operational only.",
    ),
    _metric(
        "publishing_success_rate",
        "Publishing success rate",
        "percent",
        LEDGER,
        "Confirmed posts divided by confirmed and failed ones, by the time they were due.",
        "Uncertain, blocked and cancelled sendings are in neither number.",
    ),
    _metric(
        "approval_wait_hours",
        "Average wait for approval",
        "hours",
        "mavio_audit_log",
        "From sending a post for review to its approval, of approvals in the range.",
        "Posts approved without being sent for review are not counted.",
    ),
    _metric(
        "views",
        "Views",
        "views",
        None,
        "Not measured: the Telegram Bot API does not give them.",
        "Unavailable.",
    ),
    _metric(
        "reactions",
        "Reactions",
        "reactions",
        None,
        "Not measured.",
        "Unavailable.",
    ),
    _metric(
        "sign_ups",
        "Sign-ups",
        "people",
        None,
        "Not measured: there is no tracking on the website.",
        "Unavailable.",
    ),
)
UNSUPPORTED = ("views", "reactions", "sign_ups")
