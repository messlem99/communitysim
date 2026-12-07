"""Export release verdicts for CI systems that consume JUnit XML."""

from xml.etree import ElementTree as XML


def junit(report, path):
    counts = report["counts"]
    suite = XML.Element("testsuite", name="release", tests=str(len(report["cases"])),
                        failures=str(counts["failed"] + counts["inconclusive"]),
                        errors=str(counts["execution_error"]))
    for name, case in report["cases"].items():
        node = XML.SubElement(suite, "testcase", name=name)
        status = case["status"]
        if status != "passed":
            kind = "error" if status == "execution_error" else "failure"
            XML.SubElement(node, kind, message=status).text = case.get("error", status)
    XML.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)
