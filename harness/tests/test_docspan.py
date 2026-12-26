"""Extending accepted ranges over attached docs and attributes, worked by hand."""

import unittest

from vetaal_eval.docspan import attached_start

SRC = """\
use std::io;

// plain comment, not a doc
/// Doc line one.
/// Doc line two.
#[cfg(any(
    unix,
    windows))]
#[inline]
pub fn alpha() {}

/**
 * Block doc.
 */
fn beta() {}
fn gamma() {}
    /// indented doc in a macro body
    fn delta() {}
""".split("\n")


class AttachedStart(unittest.TestCase):
    def test_docs_and_multiline_attribute(self):
        """alpha: 9 #[inline], 6-8 a three-line attribute, 4-5 docs; line 3 is a plain
        comment, so the scan stops there -> 4."""
        self.assertEqual(attached_start(SRC, 10), 4)

    def test_block_doc(self):
        """beta: lines 12-14 are one /** */ block; line 11 is blank -> 12."""
        self.assertEqual(attached_start(SRC, 15), 12)

    def test_nothing_attached(self):
        """gamma: line 15 is code -> unchanged."""
        self.assertEqual(attached_start(SRC, 16), 16)

    def test_indented(self):
        self.assertEqual(attached_start(SRC, 18), 17)

    def test_first_line(self):
        self.assertEqual(attached_start(SRC, 1), 1)


if __name__ == "__main__":
    unittest.main()
