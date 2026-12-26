"""Parsing tool output into results."""

import unittest

from vetaal_eval.adapters.base import parse_hits

OCBI_LIKE = '''Found 3 results for "x":

[1] function "add_line" in crates/ignore/src/gitignore.rs:513-597 (score: 0.91)
```
fn add_line
```

[2] block in crates/ignore/src/walk.rs:10-20 (score: 0.50)
```
[3] not a header
```

[3] block in crates/ignore/src/walk.rs:30-40 (score: 0.40)
```
x
```'''

PATTERN = (r'^\[\d+\] \S+(?: "(?P<symbol>[^"]*)")? in (?P<path>.+?):(?P<start_line>\d+)-(?P<end_line>\d+)'
           r' \((?:score|similarity):')


class RegexRanges(unittest.TestCase):
    def test_ranges_without_merging(self):
        """Three headers -> three results with their ranges; the fenced "[3] not a header" line does
        not match; results 2 and 3 share a file but stay separate with merge = false."""
        hits = parse_hits(OCBI_LIKE, None, {"format": "regex", "merge": False, "pattern": PATTERN}, "/r")
        self.assertEqual([(h.path, h.start_line, h.end_line, h.symbol) for h in hits], [
            ("crates/ignore/src/gitignore.rs", 513, 597, "add_line"),
            ("crates/ignore/src/walk.rs", 10, 20, None),
            ("crates/ignore/src/walk.rs", 30, 40, None),
        ])


if __name__ == "__main__":
    unittest.main()
