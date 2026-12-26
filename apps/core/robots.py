"""robots.txt rules (RFC 9309), matched in linear time because the file is untrusted."""

MAX_LINES = 2000
MAX_PATTERN = 500


def _matches(pattern: str, path: str) -> bool:
    anchored = pattern.endswith("$")
    first, *rest = pattern.removesuffix("$").split("*")
    if not path.startswith(first):
        return False
    position = len(first)
    if not rest:
        return not anchored or position == len(path)
    last = rest.pop()
    for part in rest:
        found = path.find(part, position)
        if found < 0:
            return False
        position = found + len(part)
    if anchored:
        return path.endswith(last) and len(path) - len(last) >= position
    return path.find(last, position) >= 0


def is_allowed(text: str, agent: str, path: str) -> bool:
    """Whether `agent` may fetch `path` (with its query) under this robots.txt."""
    agent = agent.lower()
    groups: dict[str, list] = {}
    names, in_rules = [], False
    for line in text.splitlines()[:MAX_LINES]:
        field, _, value = line.split("#", 1)[0].partition(":")
        field, value = field.strip().lower(), value.strip()
        if field == "user-agent":
            if in_rules:
                names, in_rules = [], False
            names.append(value.lower())
            groups.setdefault(value.lower(), [])
        elif field in ("allow", "disallow"):
            in_rules = True
            if value and len(value) <= MAX_PATTERN:
                for name in names:
                    groups[name].append((field == "allow", value))
    rules = groups.get(agent, groups.get("*", []))
    # The longest pattern wins; on a tie, allow.
    matching = [(len(pattern), allow) for allow, pattern in rules if _matches(pattern, path)]
    return max(matching)[1] if matching else True
