"""Writes a short report about the evaluation."""


def render_report(rows):
    lines = ["| id | score |", "|---|---|"]
    for row in rows:
        lines.append(f"| {row['id']} | {row['score']} |")
    return "\n".join(lines)
