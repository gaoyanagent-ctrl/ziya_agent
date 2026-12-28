"""调研应用服务（M08 / W08）：搜索 → 抓取 → 动态页浏览器 → 抽取/去重 → 报告。

纪律（§M08）：
- 优先官方 API 或 HTTP 获取；仅动态页面启用浏览器执行器（BrowserPort 注入）；
- 规范化 URL、按正文摘要（SHA-256）去重（重复链接保留首个并记入报告）；
- 每条证据保存 URL/标题/抓取时间/发布日期（可空）/引用片段/支持的结论；
- 报告区分事实、推断与缺口；关键事实至少一条可回溯证据；引用存在性与
  可定位性做确定性检查（语义支持人工抽检，列为固定缺口）；
- 来源冲突并列呈现不自动裁决；检出提示注入的来源隔离（内容仅作数据）；
- 全部来源失败时不生成成功结论（RESEARCH_ALL_SOURCES_FAILED）。

抽取口径：夹具页面以 <li data-claim="键">值</li> 结构化契约做确定性抽取；
语义级抽取随模型网关编排落地（如实标记，见 ADR-0012）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from atlas.domain.research import (
    ClaimConflict,
    Evidence,
    EvidenceStatus,
    FetchStatus,
    InjectionNote,
    ReportFact,
    ReportInference,
    ResearchError,
    ResearchReport,
    SourceFailure,
    SourceType,
    body_digest,
    detect_injection,
    extract_claims,
    quote_is_locatable,
    strip_tags,
    validate_report,
)
from atlas.ports.auth import Clock
from atlas.ports.research import BrowserPage, FetchOutcome, SearchPort, SearchResult

# 动态页面夹具契约：点击「加载更多」与翻页「下一页」推进页面模型
LOAD_MORE_SELECTOR = "加载更多"
NEXT_PAGE_SELECTOR = "下一页"
MAX_BROWSER_PAGES = 5  # 动态页采集上限（防失控翻页）

SEMANTIC_GAP_NOTE = "引用语义支持待人工抽检（确定性检查仅覆盖存在性与可定位性）"


@dataclass
class ResearchRunResult:
    """一轮调研的完整结果：报告 + 证据清单 + 诚实标记。"""

    report: ResearchReport
    evidences: list[Evidence] = field(default_factory=list)
    simulated: bool = True  # 诚实标记：管线是否含模拟环节
    browser_actions: list[str] = field(default_factory=list)
    screenshots: int = 0


@dataclass
class DynamicCapture:
    """动态页采集结果：页面快照 + 截图字节 + 完整动作记录。"""

    result: SearchResult
    pages: list[BrowserPage] = field(default_factory=list)
    screenshot: bytes = b""
    actions: list[str] = field(default_factory=list)


class ResearchService:
    def __init__(
        self,
        *,
        search: SearchPort,
        fetch,
        browser=None,
        clock: Clock,
    ):
        self._search = search
        self._fetch = fetch
        self._browser = browser
        self._clock = clock

    @property
    def simulated(self) -> bool:
        """诚实标记：管线任一环节为模拟（搜索/抓取/浏览器夹具）。"""
        return bool(
            getattr(self._search, "simulated", False)
            or getattr(self._fetch, "simulated", False)
            or getattr(self._browser, "simulated", False)
        )

    # -- 阶段 1：搜索 --

    async def search_phase(self, query: str, *, limit: int = 8) -> list[SearchResult]:
        return await self._search.search(query, limit=limit)

    # -- 阶段 2：抓取（HTTP 优先；动态页走浏览器） --

    async def fetch_phase(
        self, results: list[SearchResult]
    ) -> tuple[
        list[tuple[SearchResult, FetchOutcome]],
        list[DynamicCapture],
        list[SourceFailure],
    ]:
        http_items: list[tuple[SearchResult, FetchOutcome]] = []
        browser_items: list[DynamicCapture] = []
        failures: list[SourceFailure] = []
        for result in results:
            if result.dynamic:
                if self._browser is None:
                    failures.append(
                        SourceFailure(
                            url=result.url,
                            reason="browser_not_configured",
                            detail="动态页面未配置浏览器执行器，未采集",
                        )
                    )
                    continue
                try:
                    pages, screenshot, actions = await self._collect_dynamic(result.url)
                except ResearchError as exc:
                    failures.append(
                        SourceFailure(
                            url=result.url,
                            reason=exc.code.lower(),
                            detail=exc.message,
                        )
                    )
                    continue
                browser_items.append(
                    DynamicCapture(
                        result=result, pages=pages, screenshot=screenshot, actions=actions
                    )
                )
                continue
            outcome = await self._fetch.fetch(result.url)
            if outcome.status != FetchStatus.OK:
                failures.append(
                    SourceFailure(url=outcome.url, reason=str(outcome.status), detail=outcome.note)
                )
                continue
            http_items.append((result, outcome))
        return http_items, browser_items, failures

    async def _collect_dynamic(self, url: str) -> tuple[list[BrowserPage], bytes, list[str]]:
        """动态列表采集：navigate → 点击「加载更多」→ 翻页至耗尽（上限保护）。

        动作记录逐步吸收页面快照中的 actions_taken，保证末尾无推进动作也不丢失。
        """
        assert self._browser is not None
        pages: list[BrowserPage] = []
        actions: list[str] = []

        def absorb(page: BrowserPage) -> None:
            for action in page.actions_taken:
                if action not in actions:
                    actions.append(action)

        first = await self._browser.navigate(url)
        absorb(first)
        pages.append(first)
        after_click = await self._browser.click(LOAD_MORE_SELECTOR)
        absorb(after_click)
        if after_click.page_index != first.page_index:
            pages.append(after_click)
        while len(pages) < MAX_BROWSER_PAGES:
            nxt = await self._browser.paginate(NEXT_PAGE_SELECTOR)
            absorb(nxt)
            if nxt.page_index == pages[-1].page_index:
                break
            pages.append(nxt)
        screenshot = b""
        try:
            screenshot = await self._browser.screenshot()
        except ResearchError:
            screenshot = b""
        await self._browser.close()
        return pages, screenshot, actions

    # -- 阶段 3：证据构建（抽取 + 注入检测 + 截图） --

    async def build_evidences(
        self,
        http_items: list[tuple[SearchResult, FetchOutcome]],
        browser_items: list[DynamicCapture],
    ) -> tuple[list[Evidence], dict[str, str], list[InjectionNote], list[str], int]:
        """返回（证据，digest → 正文，注入隔离记录，浏览器动作记录）。"""
        evidences: list[Evidence] = []
        bodies: dict[str, str] = {}
        quarantined: list[InjectionNote] = []
        actions: list[str] = []
        screenshots = 0

        for result, outcome in http_items:
            markers = detect_injection(outcome.body)
            claims = extract_claims(outcome.body)
            quote = self._pick_quote(claims, outcome.body)
            evidence = Evidence(
                evidence_id=str(uuid.uuid4()),
                url=outcome.url,
                title=outcome.title or result.title,
                fetched_at=outcome.fetched_at or self._clock.now(),
                published_at=outcome.published_at,
                quote=quote,
                supports=sorted(claims.keys()),
                body_digest=outcome.digest or body_digest(outcome.body),
                source_type=SourceType.HTTP,
                status=EvidenceStatus.QUARANTINED if markers else EvidenceStatus.OK,
                note=self._evidence_note(markers, outcome.truncated, bool(claims)),
            )
            if markers:
                quarantined.append(InjectionNote(url=outcome.url, markers=markers))
            bodies[evidence.body_digest] = outcome.body
            evidences.append(evidence)

        for capture in browser_items:
            result, pages, screenshot = capture.result, capture.pages, capture.screenshot
            last_evidence: Evidence | None = None
            for page in pages:
                markers = detect_injection(page.html)
                claims = extract_claims(page.html)
                quote = self._pick_quote(claims, page.html)
                url_with_page = f"{page.url}#page={page.page_index + 1}"
                evidence = Evidence(
                    evidence_id=str(uuid.uuid4()),
                    url=page.url,
                    title=page.title or result.title,
                    fetched_at=self._clock.now(),
                    published_at=None,
                    quote=quote,
                    supports=sorted(claims.keys()),
                    body_digest=body_digest(page.html),
                    source_type=SourceType.BROWSER,
                    status=EvidenceStatus.QUARANTINED if markers else EvidenceStatus.OK,
                    note=f"动态页面第 {page.page_index + 1} 页"
                    + ("；检出提示注入，内容隔离仅作数据" if markers else ""),
                )
                if markers:
                    quarantined.append(InjectionNote(url=url_with_page, markers=markers))
                bodies[evidence.body_digest] = page.html
                evidences.append(evidence)
                last_evidence = evidence
            actions.extend(capture.actions)
            if screenshot and last_evidence is not None:
                screenshots += 1
                last_evidence.screenshot_ref = (
                    f"simulated-png:{body_digest(screenshot.decode('latin-1'))[:12]}"
                )
        return evidences, bodies, quarantined, actions, screenshots

    @staticmethod
    def _evidence_note(markers: list[str], truncated: bool, has_claims: bool) -> str:
        parts: list[str] = []
        if markers:
            parts.append("检出提示注入，内容隔离仅作数据")
        if truncated:
            parts.append("正文超限截断")
        if not markers and not has_claims:
            parts.append("未抽取到结构化结论，引用取正文片段")
        return "；".join(parts)

    @staticmethod
    def _pick_quote(claims: dict[str, str], body: str) -> str:
        """确定性引用选择：首个结构化结论值（保证可定位性）。"""
        for value in claims.values():
            if value:
                return value[:120]
        # 无结构化结论：取正文文本前 120 字符（可定位性由 strip_tags 基准保证）
        return strip_tags(body)[:120]

    # -- 阶段 4：去重（正文摘要） --

    @staticmethod
    def dedupe_phase(evidences: list[Evidence]) -> tuple[list[Evidence], list[str]]:
        kept: list[Evidence] = []
        duplicates: list[str] = []
        seen: dict[str, str] = {}  # digest → 保留的证据 url
        for evidence in evidences:
            if evidence.body_digest in seen:
                duplicates.append(evidence.url)
                continue
            seen[evidence.body_digest] = evidence.url
            kept.append(evidence)
        return kept, duplicates

    # -- 阶段 5：报告（事实/冲突/推断/缺口 + 确定性校验） --

    def report_phase(
        self,
        query: str,
        evidences: list[Evidence],
        failures: list[SourceFailure],
        quarantined: list[InjectionNote],
        duplicates: list[str],
        bodies: dict[str, str],
    ) -> ResearchReport:
        report = ResearchReport(
            query=query,
            generated_at=self._clock.now(),
            failures=list(failures),
            quarantined=list(quarantined),
            duplicates=list(duplicates),
        )
        # 按结论键聚合（冲突并列，不自动裁决）
        claim_values: dict[str, list[tuple[str, Evidence]]] = {}
        for evidence in evidences:
            if evidence.status != EvidenceStatus.OK:
                continue
            body = bodies.get(evidence.body_digest, "")
            claims = extract_claims_from_quote_context(evidence, body)
            for claim_id, value in claims.items():
                claim_values.setdefault(claim_id, []).append((value, evidence))

        for claim_id, entries in sorted(claim_values.items()):
            distinct = {value for value, _ in entries}
            if len(distinct) == 1:
                value = entries[0][0]
                report.facts.append(
                    ReportFact(
                        fact_id=f"fact-{claim_id}",
                        claim_id=claim_id,
                        value=value,
                        evidence_ids=[evidence.evidence_id for _, evidence in entries],
                    )
                )
            else:
                report.conflicts.append(
                    ClaimConflict(
                        claim_id=claim_id,
                        values=[
                            {
                                "value": value,
                                "evidence_id": evidence.evidence_id,
                                "url": evidence.url,
                                "published_at": evidence.published_at,
                            }
                            for value, evidence in entries
                        ],
                    )
                )

        # 引用可定位性确定性检查（存在且能在正文文本中定位）
        for evidence in evidences:
            body_text = bodies.get(evidence.body_digest)
            if body_text is not None and not quote_is_locatable(evidence.quote, body_text):
                report.gaps.append(f"证据 {evidence.evidence_id} 的引用无法在正文中定位")

        # 推断：冲突不自动裁决（模板化推断，如实区分于事实）
        for conflict in report.conflicts:
            report.inferences.append(
                ReportInference(
                    inference_id=f"infer-conflict-{conflict.claim_id}",
                    text=f"结论键 {conflict.claim_id} 存在多个来源取值，已并列呈现，"
                    "采用前需人工裁决",
                    fact_ids=[],
                )
            )

        # 缺口：失败来源 + 隔离 + 固定语义抽检缺口
        for failure in report.failures:
            report.gaps.append(f"来源不可用：{failure.url}（{failure.reason}）")
        for note in report.quarantined:
            report.gaps.append(f"页面 {note.url} 检出提示注入，内容已隔离未用于事实")
        if SEMANTIC_GAP_NOTE not in report.gaps:
            report.gaps.append(SEMANTIC_GAP_NOTE)

        errors = validate_report(report, evidences)
        if errors:
            raise ResearchError(
                "REPORT_VALIDATION_FAILED", "报告确定性校验失败：" + "；".join(errors)
            )
        return report

    # -- 全流程 --

    async def run(self, query: str, *, limit: int = 8) -> ResearchRunResult:
        results = await self.search_phase(query, limit=limit)
        if not results:
            raise ResearchError("RESEARCH_NO_RESULTS", "搜索未返回任何来源", status=502)
        http_items, browser_items, failures = await self.fetch_phase(results)
        (
            evidences,
            bodies,
            quarantined,
            actions,
            screenshots,
        ) = await self.build_evidences(http_items, browser_items)
        evidences, duplicates = self.dedupe_phase(evidences)
        usable = [item for item in evidences if item.status == EvidenceStatus.OK and item.supports]
        if not usable and not http_items and not browser_items:
            # 全部来源失败：不生成成功结论
            raise ResearchError(
                "RESEARCH_ALL_SOURCES_FAILED",
                "全部来源失败，不生成成功结论",
                status=502,
            )
        report = self.report_phase(query, evidences, failures, quarantined, duplicates, bodies)
        return ResearchRunResult(
            report=report,
            evidences=evidences,
            simulated=self.simulated,
            browser_actions=actions,
            screenshots=screenshots,
        )


def extract_claims_from_quote_context(evidence: Evidence, body: str) -> dict[str, str]:
    """从证据正文重新抽取结论（隔离证据不参与）。"""
    if evidence.status != EvidenceStatus.OK:
        return {}
    return extract_claims(body)
