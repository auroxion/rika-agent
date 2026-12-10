---
name: research-web
description: Research the live web. Use for current events, prices, versions, releases, library docs outside the workspace, or any fact that may have changed recently. Enabled by default.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: research
---

# Web research

1. Reach for `web_search` first; narrow with precise, current queries (include the year when freshness matters).
2. Follow up with `fetch_url` on the most authoritative hits (official docs, repos, primary sources) before stating anything as fact.
3. Cite every external claim with the URL it came from; label inference clearly.
4. If sources conflict, report the disagreement with dates instead of picking a winner.
5. Stay on the public web: no logins, forms, or submissions — ask the user instead.
