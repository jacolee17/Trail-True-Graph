"""Embed a completed report in the existing prototype for local viewing."""

import argparse
import json
from pathlib import Path

from run_flash_analysis import complete_risk_report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    if not complete_risk_report(report):
        parser.error("A complete risk report is required")
    root = Path(__file__).resolve().parents[1]
    html = (root / "prototype/core-mobile-flow.html").read_text(encoding="utf-8")
    start = html.index("        const reportId = new URL(window.location.href).searchParams.get(\"report\");")
    end = html.index('        if (initial === "detail")', start)
    data = json.dumps(report, ensure_ascii=False).replace("<", "\\u003c")
    bootstrap = (
        f"        const report = {data};\n"
        "        applyReport(report);\n"
        '        let initial = "report";\n'
        '        aiLogStatus.textContent = "SUCCEEDED";\n'
        "        aiLogJob.textContent = report.job_id;\n"
        "        appendAiLogEvents([{\n"
        "          id: 1, time: report.provenance.generated_at,\n"
        '          kind: "normalized", title: "完整风险分析结果",\n'
        "          data: {model: report.provenance.model,\n"
        "            scores: report.editorial_risk.scores,\n"
        "            evidence_summary: report.evidence_summary,\n"
        "            integrity: report.integrity}\n"
        "        }]);\n"
    )
    html = html[:start] + bootstrap + html[end:]
    args.output.write_text(html, encoding="utf-8")
    print(args.output.resolve())


if __name__ == "__main__":
    main()
