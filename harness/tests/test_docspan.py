"""Extending accepted ranges over attached docs and attributes, worked by hand."""

import unittest

from vetaal_eval.docspan import attached_start, attached_start_lang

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


TS = """\
import { x } from 'y'

// plain comment
/**
 * JSDoc for a class.
 */
@Component({
  selector: 'a',
})
@Injectable()
export class A {}

/* not a doc */
function b() {}
/** one-line doc */
export const c = () => 1
""".split("\n")

PY = """\
import os

# plain comment
@pytest.fixture(
    scope="session",
)
@other
def f():
    pass

class C:
    @property
    def g(self):
        return 1
""".split("\n")


class AttachedStartLang(unittest.TestCase):
    def test_ts_jsdoc_and_decorators(self):
        """class A at 11: 10 @Injectable(), 7-9 a three-line decorator, 4-6 JSDoc;
        line 3 is a plain comment -> 4."""
        self.assertEqual(attached_start_lang(TS, 11, "src/a.ts"), 4)

    def test_ts_plain_block_comment_not_attached(self):
        """b at 14: line 13 is /* */, not /** */ -> unchanged."""
        self.assertEqual(attached_start_lang(TS, 14, "src/a.ts"), 14)

    def test_ts_one_line_doc(self):
        self.assertEqual(attached_start_lang(TS, 16, "src/a.tsx"), 15)

    def test_py_decorators(self):
        """f at 8: 7 @other, 4-6 multi-line decorator; 3 is a # comment -> 4."""
        self.assertEqual(attached_start_lang(PY, 8, "a.py"), 4)

    def test_py_indented_decorator(self):
        self.assertEqual(attached_start_lang(PY, 13, "a.py"), 12)

    def test_py_jsdoc_not_used(self):
        self.assertEqual(attached_start_lang(["/** x */", "def f(): pass"], 2, "a.py"), 2)

    def test_other_files_unchanged(self):
        self.assertEqual(attached_start_lang(["/// d", "x"], 2, "a.go"), 2)

    def test_rust_unchanged(self):
        self.assertEqual(attached_start_lang(SRC, 10, "a.rs"), 4)


if __name__ == "__main__":
    unittest.main()
