"""Explicit live Phase 4 acceptance check. Each launch consumes provider quota."""

from pathlib import Path
from urllib.parse import urlsplit

from docx import Document
from openpyxl import load_workbook
from pypdf import PdfReader

from ghost.config import OUTPUT_DIR
from ghost.core.budget import LimitReached, RequestBudget
from ghost.core.executor import ExecutionPolicy
from ghost.core.llm_client import GeminiClient
from ghost.core.planner import TaskPlanner
from ghost.core.recovery import RecoveryPolicy
from ghost.core.tavily_client import TavilySearchClient
from ghost.core.workflow import GhostWorkflow
from ghost.tools.builtin import build_registry
from ghost.tools.research import ResearchReport, assessment_details

OBJECTIVE = (
    "Research the web to find the capital city of Australia. Give the city name "
    "and cite supporting excerpts from at least two different websites. "
    "For a separate numerical check calculate the sum of 12500 and 18750. "
    "Generate an Excel workbook, a Word document and a PDF, each including "
    "the same research findings with clickable citations and the computed sum. "
    "Use the title Australia Capital Check and no extra commentary."
)


def check(condition, label):
    if not condition:
        raise ValueError(label)


def print_assessment(report: ResearchReport) -> None:
    status, reason = assessment_details(report.query, report.sources, report.findings)
    print("Assessment", status, reason, "sources", len(report.sources),
          "findings", len(report.findings), "cited", [f.source_id for f in report.findings],
          flush=True)


def evidence(report):
    check(isinstance(report, ResearchReport) and report.status == "corroborated", "evidence")
    sources = {s.id: s for s in report.sources}
    cited = set()
    for f in report.findings:
        s = sources[f.source_id]
        check(f.quote in s.evidence and f.answer in f.quote, "unbacked quote")
        check(f.answer.casefold() == "canberra", "unexpected answer")
        cited.add(s.url)
        print(s.id, urlsplit(s.url)._replace(query="", fragment="").geturl(),
              ascii(f.quote))
    check(len(cited) >= 2, "missing citations")
    return cited


def inspect(artifact, report, urls, total):
    path = Path(artifact.relative_path).resolve(strict=True)
    check(path.parent == OUTPUT_DIR / artifact.task_id.hex and path.name == artifact.filename
          and path.suffix == "." + artifact.file_type
          and path.stat().st_size == artifact.size_bytes > 0, "artifact metadata")
    if artifact.file_type == "xlsx":
        book = load_workbook(path)
        rows = list(book["Sources"].rows)[1:]
        check({r[2].hyperlink.target for r in rows} == urls, "Excel links")
        check([(r[0].value, r[3].value, r[4].value) for r in rows] ==
              [(f.source_id, f.answer, f.quote) for f in report.findings], "Excel quotes")
        check(book["Calculation"]["A2"].value == total
              and len(book.sheetnames) == artifact.worksheet_count, "Excel values")
        print("Sheets", book.sheetnames)
        book.close()
        return
    if artifact.file_type == "docx":
        doc = Document(path)
        text = " ".join(p.text for p in doc.paragraphs)
        links = {h.url for p in doc.paragraphs for h in p.hyperlinks}
    else:
        reader = PdfReader(path, strict=True)
        check(len(reader.pages) == artifact.page_count, "page count")
        text = " ".join(p.extract_text() for p in reader.pages)
        links = {a.get_object()["/A"]["/URI"] for p in reader.pages for a in p.get("/Annots", [])}
    check(links == urls and str(total) in text and report.limitations in " ".join(text.split()),
          "document content")
    for f in report.findings:
        check("".join(f.quote.split()) in "".join(text.split())
              and f"[{f.source_id}]" in text, "document quotation")


def check_capacity(plan, gemini, tavily, reserve):
    """Check the generated plan before spending credits on its dependencies."""
    searches = sum(task.capability == "web_research" for task in plan.tasks)
    texts = sum(task.capability == "gemini_text" for task in plan.tasks)
    if searches > tavily.remaining or searches + texts + reserve > gemini.remaining:
        raise LimitReached("Insufficient provider budget for planned tasks and explicit test.")


def main():
    gemini, tavily = RequestBudget(4), RequestBudget(2)
    # Leave at least one generation for research and one for explicit routing.
    client = GeminiClient(max_attempts=2, outbound_budget=gemini)
    search = TavilySearchClient(max_attempts=1, outbound_budget=tavily)
    try:
        registry = build_registry(client, search=search, documents=True, excel=True)

        class AcceptancePlanner(TaskPlanner):
            def create_plan(self, objective, catalogue, *, employee_id=None):
                plan = super().create_plan(objective, catalogue, employee_id=employee_id)
                try:
                    check_capacity(plan, gemini, tavily, reserve=int(employee_id == "executive_assistant"))
                except LimitReached:
                    print("Insufficient provider budget for remaining acceptance checks.")
                    raise
                return plan

        def run(objective, selection, expected):
            check(gemini.remaining >= 1, "No Gemini budget for planning")
            planner = AcceptancePlanner(
                client, repair=False, retry_temporary=gemini.remaining >= 2,
            )
            graph = GhostWorkflow(
                registry, planner=planner,
                policy=ExecutionPolicy(max_api_requests=gemini.remaining + tavily.remaining),
                recovery=RecoveryPolicy(max_total=0),
            )
            result = graph.run(objective, employee_id=selection)
            print(result.execution_id, result.status, result.error, result.api_requests,
                  result.state.employee_id, client.last_error)
            outputs = {}
            if result.summary:
                ids = {task.id: i for i, task in enumerate(result.state.plan.tasks, 1)}
                for task in result.state.plan.tasks:
                    outcome = result.summary.results.get(task.id)
                    print(ids[task.id], task.capability, task.status, [ids[d] for d in task.dependencies],
                          outcome.result.error if outcome else None)
                    if outcome:
                        outputs[task.capability] = outcome.output
                        if isinstance(outcome.output, ResearchReport):
                            print_assessment(outcome.output)
                for proof in result.state.verifications:
                    print(proof.status, proof.reason)
                for artifact in result.state.artifacts:
                    print(artifact.relative_path, artifact.size_bytes, getattr(artifact, "page_count", None))
            check(result.plan_source == "planner" and result.status == "completed"
                  and result.state.employee_id == expected, "workflow")
            return result, outputs

        result, outputs = run(OBJECTIVE, "auto", "executive_assistant")
        export_tasks = [task for task in result.state.plan.tasks
                        if task.capability in {"excel", "word", "pdf"}]
        references = {(task.arguments["research"].task_id, task.arguments["value"].task_id)
                      for task in export_tasks}
        check(len(references) == 1, "exports must reuse the same evidence and calculation")
        research_id, calculation_id = references.pop()
        report = result.summary.results[research_id].output
        urls = evidence(report)
        total = 12500 + 18750
        check(result.summary.results[calculation_id].output.value == total, "arithmetic")
        check({a.file_type for a in result.state.artifacts} == {"xlsx", "docx", "pdf"}, "formats")
        for artifact in result.state.artifacts:
            inspect(artifact, report, urls, total)
        print("All three artifacts independently verified.")
        _, second = run("Multiply 37 by 12.", "data_analyst", "data_analyst")
        check(second["calculator"].value == 37 * 12, "explicit calculation")
        print("Explicit selection verified.")
    finally:
        client.close()
        print("Gemini", gemini.used, "Tavily", tavily.used)


if __name__ == "__main__":
    main()
