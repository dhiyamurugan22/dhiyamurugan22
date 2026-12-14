#!/usr/bin/env python3
"""Generate dark-purple GitHub Activity, Stats, and Streak SVG cards from live GitHub data."""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape

USERNAME = os.environ.get("GITHUB_USERNAME", "dhiyamurugan22")
ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"

GRAPHQL_URL = "https://api.github.com/graphql"

USER_OVERVIEW_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    createdAt
    repositories(privacy: PUBLIC, ownerAffiliations: OWNER, isFork: false, first: 100) {
      totalCount
      nodes {
        stargazerCount
      }
    }
    allPublicRepos: repositories(privacy: PUBLIC, ownerAffiliations: OWNER) {
      totalCount
    }
    repositoriesContributedTo(
      contributionTypes: [COMMIT, ISSUE, PULL_REQUEST, REPOSITORY]
      privacy: PUBLIC
      includeUserRepositories: true
    ) {
      totalCount
    }
    contributionsCollection(from: $from, to: $to) {
      totalCommitContributions
      totalPullRequestContributions
      totalIssueContributions
      totalRepositoriesWithContributedCommits
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
          }
        }
      }
    }
  }
}
"""

YEAR_CONTRIB_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      totalCommitContributions
      totalPullRequestContributions
      totalIssueContributions
      totalRepositoriesWithContributedCommits
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
          }
        }
      }
    }
  }
}
"""


def graphql_request(query: str, variables: dict, token: str) -> dict:
    """Execute a GitHub GraphQL API query and return the parsed data object."""
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "dhiyamurugan22-profile-updater",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        result = json.loads(resp.read().decode("utf-8"))
    if "errors" in result:
        raise RuntimeError(f"GitHub GraphQL errors: {result['errors']}")
    return result["data"]


def format_joined_ago(created_at: datetime, now: datetime) -> str:
    """Format account age into a concise 'Joined GitHub X ... ago' label."""
    days = max(0, (now - created_at).days)
    years = days // 365
    if years >= 1:
        return f"Joined GitHub {years} year{'s' if years > 1 else ''} ago"
    months = max(1, days // 30)
    return f"Joined GitHub {months} month{'s' if months > 1 else ''} ago"


def format_short_date(d: date, include_year: bool = False) -> str:
    """Format a date like 'Sep 20, 2025' or 'Dec 1'."""
    if include_year:
        return d.strftime("%b ") + str(d.day) + d.strftime(", %Y")
    return d.strftime("%b ") + str(d.day)


def compute_streaks(days_sorted: list[tuple[date, int]], today: date) -> dict:
    """Compute lifetime contributions, current streak, longest streak, and date labels."""
    if not days_sorted:
        return {
            "total": 0,
            "total_range": "No activity yet",
            "current": 0,
            "current_range": "No active streak",
            "longest": 0,
            "longest_range": "No streak yet",
        }

    total = sum(c for _, c in days_sorted)
    nonzero_days = [d for d, c in days_sorted if c > 0]
    first_active = nonzero_days[0] if nonzero_days else days_sorted[0][0]
    total_range = f"{format_short_date(first_active, include_year=True)} - Present"

    # Longest streak across all fetched days
    longest = 0
    longest_start = longest_end = None
    run = 0
    run_start = None
    for d, c in days_sorted:
        if c > 0:
            if run == 0:
                run_start = d
            run += 1
            if run >= longest:
                longest = run
                longest_start = run_start
                longest_end = d
        else:
            run = 0

    # Current streak: allow today to have 0 commits so an active streak isn't reset mid-day
    counts_by_date = dict(days_sorted)
    anchor = today if counts_by_date.get(today, 0) > 0 else today - timedelta(days=1)
    current = 0
    curr_end = anchor
    curr_start = anchor
    cursor = anchor
    while counts_by_date.get(cursor, 0) > 0:
        current += 1
        curr_start = cursor
        cursor -= timedelta(days=1)

    if current > 0:
        same_year = curr_start.year == curr_end.year == today.year
        current_range = (
            f"{format_short_date(curr_start, not same_year)} - {format_short_date(curr_end, not same_year)}"
        )
    else:
        current_range = "No active streak"

    if longest > 0 and longest_start and longest_end:
        same_year = longest_start.year == longest_end.year == today.year
        longest_range = (
            f"{format_short_date(longest_start, not same_year)} - {format_short_date(longest_end, not same_year)}"
        )
    else:
        longest_range = "No streak yet"

    return {
        "total": total,
        "total_range": total_range,
        "current": current,
        "current_range": current_range,
        "longest": longest,
        "longest_range": longest_range,
    }


def fetch_github_metrics(username: str, token: str) -> dict:
    """Fetch full-year graph, lifetime stats, and streaks for username."""
    now = datetime.now(timezone.utc)
    one_year_ago = now - timedelta(days=365)

    initial = graphql_request(
        USER_OVERVIEW_QUERY,
        {
            "login": username,
            "from": one_year_ago.isoformat(),
            "to": now.isoformat(),
        },
        token,
    )["user"]

    created_at = datetime.fromisoformat(initial["createdAt"].replace("Z", "+00:00"))
    public_repos = initial["allPublicRepos"]["totalCount"]
    total_stars = sum(n["stargazerCount"] for n in initial["repositories"]["nodes"])

    # Aggregate yearly windows from account creation through today
    all_days: dict[date, int] = {}
    total_commits = 0
    total_prs = 0
    total_issues = 0
    contributed_to = initial["repositoriesContributedTo"]["totalCount"]

    window_start = created_at
    while window_start < now:
        window_end = min(now, window_start + timedelta(days=364))
        if window_start <= one_year_ago and window_end == now and window_start == created_at:
            coll = initial["contributionsCollection"]
        else:
            coll = graphql_request(
                YEAR_CONTRIB_QUERY,
                {
                    "login": username,
                    "from": window_start.isoformat(),
                    "to": window_end.isoformat(),
                },
                token,
            )["user"]["contributionsCollection"]

        total_commits += coll["totalCommitContributions"]
        total_prs += coll["totalPullRequestContributions"]
        total_issues += coll["totalIssueContributions"]

        for week in coll["contributionCalendar"]["weeks"]:
            for day in week["contributionDays"]:
                d = date.fromisoformat(day["date"])
                all_days[d] = max(all_days.get(d, 0), day["contributionCount"])

        if window_end >= now:
            break
        window_start = window_end + timedelta(seconds=1)

    last_year_days: list[tuple[date, int]] = []
    for week in initial["contributionsCollection"]["contributionCalendar"]["weeks"]:
        for day in week["contributionDays"]:
            last_year_days.append((date.fromisoformat(day["date"]), day["contributionCount"]))
    last_year_days.sort(key=lambda x: x[0])

    days_sorted = sorted(all_days.items(), key=lambda x: x[0])
    streaks = compute_streaks(days_sorted, now.date())

    return {
        "username": username,
        "joined_label": format_joined_ago(created_at, now),
        "public_repos": public_repos,
        "total_stars": total_stars,
        "total_commits": total_commits,
        "total_prs": total_prs,
        "total_issues": total_issues,
        "contributed_to": contributed_to,
        "last_year_total": initial["contributionsCollection"]["contributionCalendar"]["totalContributions"],
        "last_year_days": last_year_days,
        "streaks": streaks,
    }


def smooth_spline_paths(values: list[int], width: float, height: float) -> tuple[str, str, int]:
    """Build smooth cubic Bezier SVG line and closed area paths using Catmull-Rom interpolation."""
    if not values:
        values = [0, 0]
    max_val = max(values)
    y_ceil = max(10, ((max_val + 4) // 5) * 5)
    if max_val > 0 and y_ceil == max_val:
        y_ceil += 5

    n = len(values)
    step_x = width / max(1, n - 1)
    pts = []
    for i, val in enumerate(values):
        x = i * step_x
        y = height - (val / y_ceil) * (height - 6)
        pts.append((x, y))

    line_parts = [f"M{pts[0][0]:.2f},{pts[0][1]:.2f}"]
    for i in range(n - 1):
        p0 = pts[i - 1] if i > 0 else pts[i]
        p1 = pts[i]
        p2 = pts[i + 1]
        p3 = pts[i + 2] if i + 2 < n else pts[i + 1]

        c1x = p1[0] + (p2[0] - p0[0]) / 6.0
        c1y = max(0.0, min(height, p1[1] + (p2[1] - p0[1]) / 6.0))
        c2x = p2[0] - (p3[0] - p1[0]) / 6.0
        c2y = max(0.0, min(height, p2[1] - (p3[1] - p1[1]) / 6.0))
        line_parts.append(
            f"C{c1x:.2f},{c1y:.2f},{c2x:.2f},{c2y:.2f},{p2[0]:.2f},{p2[1]:.2f}"
        )

    line_d = "".join(line_parts)
    area_d = f"{line_d}L{width:.2f},{height:.2f}L0,{height:.2f}Z"
    return line_d, area_d, y_ceil


def bucket_last_year(days: list[tuple[date, int]], num_buckets: int = 16) -> tuple[list[int], list[str], str]:
    """Bucket daily contributions into smooth intervals and return axis labels."""
    if not days:
        return [0] * num_buckets, [""] * 7, ""

    start_d = days[0][0]
    end_d = days[-1][0]
    range_label = f"{start_d.strftime('%b %Y').upper()} — {end_d.strftime('%b %Y').upper()}"

    chunk = max(1, len(days) // num_buckets)
    buckets = []
    for i in range(num_buckets):
        slice_days = days[i * chunk : (i + 1) * chunk] if i < num_buckets - 1 else days[i * chunk :]
        buckets.append(sum(c for _, c in slice_days))

    tick_labels = []
    for k in range(7):
        idx = min(len(days) - 1, round(k * (len(days) - 1) / 6))
        tick_labels.append(days[idx][0].strftime("%y/%m"))

    return buckets, tick_labels, range_label


def render_activity_svg(metrics: dict) -> str:
    """Render assets/activity-card.svg."""
    buckets, ticks, range_label = bucket_last_year(metrics["last_year_days"])
    line_d, area_d, y_ceil = smooth_spline_paths(buckets, width=514.0, height=114.0)

    y_ticks = [
        y_ceil,
        round(y_ceil * 0.75),
        round(y_ceil * 0.5),
        round(y_ceil * 0.25),
        0,
    ]
    tick_xs = [302, 384, 467, 550, 633, 716, 794]
    ticks_svg = "\n".join(
        f'    <text x="{x}" y="200">{escape(lbl)}</text>' for x, lbl in zip(tick_xs, ticks)
    )

    total_str = f"{metrics['streaks']['total']:,}"
    last_year_str = f"{metrics['last_year_total']:,}"
    repos_str = str(metrics["public_repos"])
    joined_str = escape(metrics["joined_label"])

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 860 225" width="860" height="225" role="img" aria-label="{escape(metrics['username'])} GitHub Contribution Graph">
  <defs>
    <linearGradient id="card-bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#171029" />
      <stop offset="38%" stop-color="#12101a" />
      <stop offset="100%" stop-color="#141120" />
    </linearGradient>

    <radialGradient id="left-glow" cx="10%" cy="15%" r="55%">
      <stop offset="0%" stop-color="#7c3aed" stop-opacity="0.22" />
      <stop offset="100%" stop-color="#12101a" stop-opacity="0" />
    </radialGradient>

    <linearGradient id="area-fill" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#a78bfa" stop-opacity="0.58" />
      <stop offset="65%" stop-color="#7c3aed" stop-opacity="0.22" />
      <stop offset="100%" stop-color="#4c1d95" stop-opacity="0.02" />
    </linearGradient>

    <linearGradient id="line-grad" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#8b5cf6" />
      <stop offset="65%" stop-color="#c4b5fd" />
      <stop offset="100%" stop-color="#a78bfa" />
    </linearGradient>
  </defs>

  <rect x="0.5" y="0.5" width="859" height="224" rx="14" fill="url(#card-bg)" stroke="#2e244d" stroke-width="1" />
  <rect x="1" y="1" width="858" height="223" rx="13.5" fill="url(#left-glow)" />

  <line x1="262" y1="18" x2="262" y2="207" stroke="#261e3f" stroke-width="1" />

  <text x="28" y="38" fill="#a78bfa" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="10.5" font-weight="700" letter-spacing="1.4">
    YOUR GITHUB UNIVERSE
  </text>

  <text x="28" y="88" fill="#f8fafc" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="44" font-weight="800" letter-spacing="-1">
    {total_str}
  </text>
  <text x="28" y="110" fill="#c4b5fd" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="13" font-weight="500">
    Contributions on GitHub
  </text>

  <g transform="translate(28, 144)">
    <path d="M2 2.5A2.5 2.5 0 0 1 4.5 0h8.75a.75.75 0 0 1 .75.75v12.5a.75.75 0 0 1-.75.75h-2.5a.75.75 0 0 1 0-1.5h1.75v-2h-8a1 1 0 0 0-.714 1.7.75.75 0 1 1-1.072 1.05A2.495 2.495 0 0 1 2 11.5Zm10.5-1h-8a1 1 0 0 0-1 1v6.708A2.486 2.486 0 0 1 4.5 9h8Z" fill="#9894ab" />
    <text x="24" y="12.5" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="12.5">
      <tspan fill="#ede9fe" font-weight="700">{repos_str}</tspan>
      <tspan fill="#9894ab"> Public repos</tspan>
    </text>
  </g>

  <g transform="translate(28, 174)">
    <path d="M8 0a8 8 0 1 1 0 16A8 8 0 0 1 8 0ZM1.5 8a6.5 6.5 0 1 0 13 0 6.5 6.5 0 0 0-13 0Zm7-3.25v2.992l2.028.812a.75.75 0 0 1-.557 1.392l-2.5-1A.751.751 0 0 1 7 8.25v-3.5a.75.75 0 0 1 1.5 0Z" fill="#9894ab" />
    <text x="24" y="12.5" fill="#9894ab" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="12.5">{joined_str}</text>
  </g>

  <text x="290" y="38" fill="#ede9fe" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="13.5" font-weight="600">
    Contributions in the last year ({last_year_str})
  </text>
  <text x="832" y="38" text-anchor="end" fill="#7c7694" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="10.5" letter-spacing="0.8">
    {escape(range_label)}
  </text>

  <g stroke="#241d38" stroke-width="1">
    <line x1="290" y1="62" x2="804" y2="62" />
    <line x1="290" y1="91" x2="804" y2="91" />
    <line x1="290" y1="120" x2="804" y2="120" />
    <line x1="290" y1="149" x2="804" y2="149" />
    <line x1="290" y1="178" x2="804" y2="178" />
  </g>

  <g fill="#6c6780" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="10" text-anchor="end">
    <text x="832" y="65">{y_ticks[0]}</text>
    <text x="832" y="94">{y_ticks[1]}</text>
    <text x="832" y="123">{y_ticks[2]}</text>
    <text x="832" y="152">{y_ticks[3]}</text>
    <text x="832" y="181">{y_ticks[4]}</text>
  </g>

  <g transform="translate(290, 64)">
    <path d="{area_d}" fill="url(#area-fill)" />
    <path d="{line_d}" fill="none" stroke="url(#line-grad)" stroke-width="2.2" stroke-linecap="round" />
  </g>

  <g fill="#7c7694" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="10.5" text-anchor="middle">
{ticks_svg}
  </g>
</svg>
"""


def render_stats_svg(metrics: dict) -> str:
    """Render assets/stats-card.svg."""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 236" width="360" height="236" role="img" aria-label="{escape(metrics['username'])} GitHub Stats">
  <defs>
    <linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#12101a" />
      <stop offset="100%" stop-color="#181326" />
    </linearGradient>
  </defs>

  <rect x="0.5" y="0.5" width="359" height="235" rx="14" fill="url(#bg)" stroke="#2e244d" stroke-width="1" />

  <text x="22" y="34" fill="#eef0f7" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="15.5" font-weight="700">
    Stats
  </text>
  <text x="22" y="53" fill="#88829e" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="11.5">
    Every commit is part of the story.
  </text>

  <g transform="translate(22, 76)">
    <path d="M8 .25a.75.75 0 0 1 .673.418l1.882 3.815 4.21.612a.75.75 0 0 1 .416 1.279l-3.046 2.97.719 4.192a.751.751 0 0 1-1.088.791L8 12.347l-3.766 1.98a.75.75 0 0 1-1.088-.79l.72-4.194L.818 6.374a.75.75 0 0 1 .416-1.28l4.21-.611L7.327.668A.75.75 0 0 1 8 .25Z" fill="none" stroke="#9894ab" stroke-width="1.2" transform="scale(0.88)" />
    <text x="24" y="12" fill="#b4b0c7" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="12.5">Total stars</text>
    <text x="316" y="12" text-anchor="end" fill="#f8fafc" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="13.5" font-weight="700">{metrics['total_stars']:,}</text>
  </g>
  <line x1="22" y1="97" x2="338" y2="97" stroke="#221b38" stroke-width="1" />

  <g transform="translate(22, 108)">
    <path d="M11.93 8.5a4.002 4.002 0 0 1-7.86 0H.75a.75.75 0 0 1 0-1.5h3.32a4.002 4.002 0 0 1 7.86 0h3.32a.75.75 0 0 1 0 1.5Zm-1.43-.75a2.5 2.5 0 1 0-5 0 2.5 2.5 0 0 0 5 0Z" fill="#a78bfa" transform="scale(0.88)" />
    <text x="24" y="12" fill="#b4b0c7" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="12.5">Total commits</text>
    <text x="316" y="12" text-anchor="end" fill="#f8fafc" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="13.5" font-weight="700">{metrics['total_commits']:,}</text>
  </g>
  <line x1="22" y1="129" x2="338" y2="129" stroke="#221b38" stroke-width="1" />

  <g transform="translate(22, 140)">
    <path d="M1.5 3.25a2.25 2.25 0 1 1 3 2.122v5.256a2.251 2.251 0 1 1-1.5 0V5.372A2.25 2.25 0 0 1 1.5 3.25Zm5.677-.177L9.573.677A.25.25 0 0 1 10 .854V2.5h1A2.5 2.5 0 0 1 13.5 5v5.628a2.251 2.251 0 1 1-1.5 0V5a1 1 0 0 0-1-1h-1v1.646a.25.25 0 0 1-.427.177L7.177 3.427a.25.25 0 0 1 0-.354Z" fill="#9894ab" transform="scale(0.88)" />
    <text x="24" y="12" fill="#b4b0c7" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="12.5">Total PRs</text>
    <text x="316" y="12" text-anchor="end" fill="#f8fafc" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="13.5" font-weight="700">{metrics['total_prs']:,}</text>
  </g>
  <line x1="22" y1="161" x2="338" y2="161" stroke="#221b38" stroke-width="1" />

  <g transform="translate(22, 172)">
    <path d="M8 9.5a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3ZM8 0a8 8 0 1 1 0 16A8 8 0 0 1 8 0ZM1.5 8a6.5 6.5 0 1 0 13 0 6.5 6.5 0 0 0-13 0Z" fill="#9894ab" transform="scale(0.88)" />
    <text x="24" y="12" fill="#b4b0c7" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="12.5">Total issues</text>
    <text x="316" y="12" text-anchor="end" fill="#f8fafc" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="13.5" font-weight="700">{metrics['total_issues']:,}</text>
  </g>
  <line x1="22" y1="193" x2="338" y2="193" stroke="#221b38" stroke-width="1" />

  <g transform="translate(22, 204)">
    <path d="M2 2.5A2.5 2.5 0 0 1 4.5 0h8.75a.75.75 0 0 1 .75.75v12.5a.75.75 0 0 1-.75.75h-2.5a.75.75 0 0 1 0-1.5h1.75v-2h-8a1 1 0 0 0-.714 1.7.75.75 0 1 1-1.072 1.05A2.495 2.495 0 0 1 2 11.5Zm10.5-1h-8a1 1 0 0 0-1 1v6.708A2.486 2.486 0 0 1 4.5 9h8Z" fill="#9894ab" transform="scale(0.88)" />
    <text x="24" y="12" fill="#b4b0c7" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="12.5">Contributed to</text>
    <text x="316" y="12" text-anchor="end" fill="#f8fafc" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="13.5" font-weight="700">{metrics['contributed_to']:,}</text>
  </g>
</svg>
"""


def render_streak_svg(metrics: dict) -> str:
    """Render assets/streak-card.svg."""
    st = metrics["streaks"]
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 484 236" width="484" height="236" role="img" aria-label="{escape(metrics['username'])} Contribution Streak">
  <defs>
    <linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#12101a" />
      <stop offset="100%" stop-color="#181326" />
    </linearGradient>
    <linearGradient id="center-card" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#22173d" />
      <stop offset="100%" stop-color="#161126" />
    </linearGradient>
    <linearGradient id="ring-grad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#c4b5fd" />
      <stop offset="100%" stop-color="#7c3aed" />
    </linearGradient>
  </defs>

  <rect x="0.5" y="0.5" width="483" height="235" rx="14" fill="url(#bg)" stroke="#2e244d" stroke-width="1" />

  <text x="24" y="34" fill="#eef0f7" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="15.5" font-weight="700">
    The rhythm of showing up
  </text>
  <text x="24" y="53" fill="#88829e" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="11.5">
    Small steps. Lasting impact.
  </text>

  <g transform="translate(82, 134)" text-anchor="middle">
    <text x="0" y="-4" fill="#f8fafc" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="28" font-weight="800">
      {st['total']:,}
    </text>
    <text x="0" y="20" fill="#c4b5fd" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="12" font-weight="600">
      Total contributions
    </text>
    <text x="0" y="39" fill="#7c7694" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="10.5">
      {escape(st['total_range'])}
    </text>
  </g>

  <rect x="166" y="72" width="152" height="146" rx="12" fill="url(#center-card)" stroke="#4c3582" stroke-width="1" />
  <g transform="translate(242, 122)">
    <circle cx="0" cy="0" r="30" fill="none" stroke="url(#ring-grad)" stroke-width="3.2" />
    <circle cx="0" cy="-30" r="8" fill="#1a1230" />
    <path d="M0,-36 C3,-33 4,-30 2.5,-27.5 C1.5,-26 -1.5,-26 -2.5,-27.5 C-4,-30 -2,-33 0,-36 Z" fill="#c4b5fd" />
    <text x="0" y="9" text-anchor="middle" fill="#f8fafc" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="24" font-weight="800">
      {st['current']}
    </text>
  </g>
  <text x="242" y="176" text-anchor="middle" fill="#c4b5fd" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="12" font-weight="700">
    Current streak
  </text>
  <text x="242" y="196" text-anchor="middle" fill="#88829e" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="10.5">
    {escape(st['current_range'])}
  </text>

  <g transform="translate(402, 134)" text-anchor="middle">
    <text x="0" y="-4" fill="#f8fafc" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="28" font-weight="800">
      {st['longest']}
    </text>
    <text x="0" y="20" fill="#c4b5fd" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="12" font-weight="600">
      Longest streak
    </text>
    <text x="0" y="39" fill="#7c7694" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="10.5">
      {escape(st['longest_range'])}
    </text>
    <text x="0" y="58" fill="#6c6780" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="9.5" letter-spacing="1.2">
      DAYS
    </text>
  </g>
</svg>
"""


def run_self_test() -> None:
    """Verify streak calculations and SVG rendering using deterministic sample data."""
    today = date(2026, 12, 14)
    sample_days = [(today - timedelta(days=i), 0) for i in range(364, -1, -1)]
    # Inject a 6-day streak earlier and a 2-day active streak ending yesterday
    sample_map = dict(sample_days)
    for offset in range(90, 96):
        sample_map[today - timedelta(days=offset)] = 5
    sample_map[today - timedelta(days=2)] = 3
    sample_map[today - timedelta(days=1)] = 4

    days_sorted = sorted(sample_map.items(), key=lambda x: x[0])
    streaks = compute_streaks(days_sorted, today)
    assert streaks["longest"] == 6, f"Expected longest=6, got {streaks}"
    assert streaks["current"] == 2, f"Expected current=2, got {streaks}"

    sample_metrics = {
        "username": USERNAME,
        "joined_label": "Joined GitHub 1 year ago",
        "public_repos": 11,
        "total_stars": 0,
        "total_commits": 118,
        "total_prs": 1,
        "total_issues": 0,
        "contributed_to": 15,
        "last_year_total": streaks["total"],
        "last_year_days": days_sorted,
        "streaks": streaks,
    }
    import xml.etree.ElementTree as ET

    for fn in (render_activity_svg, render_stats_svg, render_streak_svg):
        ET.fromstring(fn(sample_metrics))
    print("Self-test passed: streak math and SVG XML valid.")


def main() -> None:
    if "--self-test" in sys.argv:
        run_self_test()
        return

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise SystemExit("GH_TOKEN or GITHUB_TOKEN environment variable is required.")

    metrics = fetch_github_metrics(USERNAME, token)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    (ASSETS_DIR / "activity-card.svg").write_text(render_activity_svg(metrics), encoding="utf-8")
    (ASSETS_DIR / "stats-card.svg").write_text(render_stats_svg(metrics), encoding="utf-8")
    (ASSETS_DIR / "streak-card.svg").write_text(render_streak_svg(metrics), encoding="utf-8")
    print(f"Updated SVG cards for {USERNAME}: {metrics['last_year_total']} contributions (last year).")


if __name__ == "__main__":
    main()
