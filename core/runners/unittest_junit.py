import argparse
import fnmatch
import os
import sys
import traceback
import unittest
import xml.etree.ElementTree as tree


class Recorder(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.rows = {}
        self.order = []

    def _row(self, test):
        if test.id() not in self.rows:
            self.order.append(test.id())
            self.rows[test.id()] = []
        return self.rows[test.id()]

    def _problem(self, test, tag, err):
        kind, value, trace = err
        text = "".join(traceback.format_exception(kind, value, trace))
        self._row(test).append((tag, kind.__name__, str(value), text))

    def startTest(self, test):
        super().startTest(test)
        self._row(test)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._problem(test, "failure", err)

    def addError(self, test, err):
        super().addError(test, err)
        self._problem(test, "error", err)

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self._problem(test, "failure" if issubclass(err[0], test.failureException) else "error", err)

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self._row(test).append(("skipped", "skip", reason, ""))

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self._row(test).append(("skipped", "expected-failure", "expected failure", ""))

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self._row(test).append(("failure", "UnexpectedSuccess", "unexpected success", ""))


def clean(text):
    return "".join(c if c in "\t\n" or " " <= c < "\ud800" or "\ue000" <= c <= "\ufffd" else "?" for c in text)


def write(result, path):
    suite = tree.Element("testsuite", name="unittest", tests=str(len(result.order)))
    for ident in result.order:
        classname, _, name = ident.rpartition(".")
        case = tree.SubElement(suite, "testcase", classname=clean(classname), name=clean(name))
        for tag, kind, message, text in result.rows[ident]:
            element = tree.SubElement(case, tag, type=kind, message=clean(message))
            element.text = clean(text)
    tree.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)


def package_top(start, stop):
    top = start
    while top != stop and os.path.isfile(os.path.join(top, "__init__.py")):
        top = os.path.dirname(top)
    return top


NEVER_LISTED = ("__pycache__", "node_modules", "site-packages")


def unpackaged(start, pattern):
    for folder, folders, files in os.walk(start):
        folders[:] = sorted(n for n in folders if not n.startswith(".") and n not in NEVER_LISTED)
        parts = os.path.relpath(folder, start).split(os.sep)
        below = [os.path.join(start, *parts[: at + 1]) for at in range(len(parts))] if parts != ["."] else []
        bare = [path for path in below if not os.path.isfile(os.path.join(path, "__init__.py"))]
        if not bare:
            continue
        where = "its folder" if bare[0] == folder else "the folder %s" % os.path.relpath(bare[0])
        for name in sorted(files):
            if fnmatch.fnmatch(name, pattern) and name.endswith(".py") and name[:-3].isidentifier():
                yield "not run: %s: %s has no __init__.py" % (os.path.relpath(os.path.join(folder, name)), where)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("-s", "--start", default=".")
    parser.add_argument("-p", "--pattern", default="test*.py")
    parser.add_argument("-o", "--output", required=True)
    options = parser.parse_args()
    cwd = os.getcwd()
    sys.path.insert(0, cwd)
    start = os.path.abspath(options.start)
    top = package_top(start, cwd)
    suite = unittest.defaultTestLoader.discover(start, pattern=options.pattern, top_level_dir=top)
    result = unittest.TextTestRunner(resultclass=Recorder, verbosity=1).run(suite)
    write(result, options.output)
    left = list(unpackaged(start, options.pattern))
    with open(options.output + ".not-run", "w", encoding="utf-8", errors="backslashreplace") as handle:
        handle.write("".join(line + "\n" for line in left))
    for line in left:
        print(line, file=sys.stderr)
    return 0 if result.wasSuccessful() and result.testsRun else 1


if __name__ == "__main__":
    sys.exit(main())
