import os
import re
import xml.etree.ElementTree as tree

from core.result import Unchecked

ASSERTION_TYPE = re.compile(r"(?:^|\.)(?:AssertionError|AssertionFailedError)$")
ASSERTION_MESSAGE = re.compile(r"^\s*(?:AssertionError\b|assert )")
NODE_ASSERTION = re.compile(r"^\s*(?:cause: )?AssertionError \[ERR_ASSERTION\]", re.MULTILINE)
ASSERTION_TEXT = re.compile(
    r"^\s*(?:E\s+assert |E\s+AssertionError\b|AssertionError:|(?:java\.lang\.|org\.opentest4j\.|junit\.framework\.)Assertion\w*Error\b"
    r"|cause: AssertionError \[ERR_ASSERTION\]|AssertionError \[ERR_ASSERTION\]|code: 'ERR_ASSERTION')",
    re.MULTILINE,
)


class Case:
    def __init__(self, suites, classname, name, status, assertion, file=""):
        self.key = (suites, classname, name, file)
        self.name = name
        self.classname = classname
        self.status = status
        self.assertion = assertion

    def answers_to(self, wanted):
        return wanted in (self.name, "%s.%s" % (self.classname, self.name))


def _is_assertion(failure):
    kind = failure.get("type")
    if kind and ASSERTION_TYPE.search(kind):
        return True
    if kind == "testCodeFailure":
        return bool(NODE_ASSERTION.search(failure.text or ""))
    if kind:
        return False
    return bool(
        ASSERTION_MESSAGE.search(failure.get("message") or "") or ASSERTION_TEXT.search(failure.text or "")
    )


def _case(element, suites, root):
    kinds = {child.tag for child in element}
    failures = element.findall("failure")
    if "error" in kinds:
        status = "error"
    elif failures:
        status = "failed"
    elif "skipped" in kinds or element.get("status") in ("skipped", "disabled", "notrun"):
        status = "skipped"
    else:
        status = "passed"
    assertion = status == "failed" and all(_is_assertion(f) for f in failures)
    file = element.get("file") or ""
    if root and file.startswith(root + os.sep):
        file = file[len(root) + 1 :]
    return Case(suites, element.get("classname") or "", element.get("name") or "", status, assertion, file)


def parse(data, tree_root=None):
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise Unchecked("The test report holds a document type declaration and was refused.")
    try:
        root = tree.fromstring(data)
    except (tree.ParseError, ValueError):
        raise Unchecked("The test report is not readable JUnit XML.")
    if root.tag not in ("testsuites", "testsuite"):
        raise Unchecked("The test report is not JUnit XML.")
    cases = []

    def walk(element, suites):
        for child in element:
            if child.tag == "testcase":
                cases.append(_case(child, suites, tree_root))
            elif child.tag == "testsuite":
                walk(child, suites + (child.get("name") or "",))

    walk(root, (root.get("name") or "",) if root.tag == "testsuite" else ())
    return cases


def one(cases, wanted):
    found = [case for case in cases if case.answers_to(wanted)]
    return found[0] if len(found) == 1 else None
