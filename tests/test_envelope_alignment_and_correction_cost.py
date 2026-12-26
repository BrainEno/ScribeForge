"""Tests for envelope-guided granularity rejoin and Human Correction Cost metrics."""

from __future__ import annotations

from scribeforge.domain.alignment import AlignmentStatus, align_pages
from scribeforge.domain.correction_cost import measure_human_correction_cost
from scribeforge.domain.ocr import BoundingBox, OCRLine, PageOCRResult
from scribeforge.domain.risk import assess_page, review_candidates


def _line(text: str, x: float, y: float, w: float, h: float, conf: float = 0.96) -> OCRLine:
    return OCRLine(
        text=text,
        box=BoundingBox(x=x, y=y, width=w, height=h),
        confidence=conf,
    )


def _page(engine: str, lines: list[OCRLine], page_index: int = 0) -> PageOCRResult:
    return PageOCRResult(
        page_index=page_index,
        engine=engine,
        engine_version="1.0",
        lines=tuple(lines),
        blocks=(),
    )


def test_envelope_rejoin_matches_multiple_consecutive_paragraph_blocks_against_visual_lines() -> (
    None
):
    """MinerU emits 3 consecutive paragraph blocks (4, 5, and 3 lines = 12 lines total).

    Previously, fixed 8-line slicing split across paragraph 1/2 and 2/3, leaving
    all 3 paragraphs unmatched and producing 15 fake missing_or_extra_line items.
    Envelope-guided rejoin must pair each paragraph with its exact overlapping lines.
    """

    p1_lines = [
        "东大街的夜风吹过港口码头，水手们沿着湿滑的石阶走回酒馆，",
        "远处的灯塔每隔十秒扫过一道微弱的白光，把街角照得忽明忽暗，",
        "没人知道这艘船明天清晨会不会准时起锚驶向地中海的深水区，",
        "码头尽头的货栈早已拉下铁门，只剩几盏煤油灯在雾气里微亮，",
        "港湾里的汽笛又拉响了一阵长音，回声在石墙之间来回撞击，",
        "只有酒馆门口的木牌在风里轻轻摇晃，发出断断续续的咯吱声。",
    ]
    p2_lines = [
        "普鲁费恩推开沉重的橡木门，发现吧台前已经挤满了穿蓝呢大衣的人，",
        "空气里混杂着廉价朗姆酒、潮湿羊毛和旧烟斗留下的辛辣气味，",
        "角落里有人低声哼着一支走调的水手歌谣，节拍慢得像退潮的海浪，",
        "他挑了一张靠窗的空凳子坐下，把手插进风衣口袋里暖着指尖，",
        "远处的留声机忽然卡住了针头，同一句旋律反复转了三四圈，",
        "窗外的雨点正顺着玻璃蜿蜒滑落，把街灯拉成一条条晃动的金线。",
    ]
    p3_lines = [
        "过了大约一刻钟，女侍端来两杯热咖啡，顺手抹干桌面的水渍，",
        "她看了看墙上停摆的挂钟，提醒客人们渡轮半小时后就要收锚，",
        "街角又传来一阵急促的哨声，几个水手抓起帽子匆匆推门而出，",
        "吧台后那只花猫跳上柜台，懒洋洋地舔了舔沾满雨水的爪尖，",
        "门外传来马车碾过积水的声音，车夫低声吆喝着让路人避开，",
        "整间屋子突然安静了一瞬，随后又恢复了低沉而杂乱的谈笑声。",
    ]

    primary = _page(
        "mineru",
        [
            _line("V.", 0.88, 0.04, 0.02, 0.015),
            _line("".join(p1_lines), 0.12, 0.10, 0.76, 0.24),
            _line("".join(p2_lines), 0.12, 0.36, 0.76, 0.24),
            _line("".join(p3_lines), 0.12, 0.62, 0.76, 0.24),
            _line("3", 0.88, 0.91, 0.02, 0.015),
        ],
    )

    sec_lines: list[OCRLine] = [_line("V.", 0.882, 0.041, 0.018, 0.014)]
    for i, text in enumerate(p1_lines):
        sec_lines.append(_line(text, 0.125, 0.104 + i * 0.038, 0.75, 0.024))
    for i, text in enumerate(p2_lines):
        sec_lines.append(_line(text, 0.125, 0.364 + i * 0.038, 0.75, 0.024))
    for i, text in enumerate(p3_lines):
        sec_lines.append(_line(text, 0.125, 0.624 + i * 0.038, 0.75, 0.024))
    sec_lines.append(_line("3", 0.882, 0.911, 0.018, 0.014))
    secondary = _page("paddleocr", sec_lines)

    alignment = align_pages(primary, secondary)
    risks = assess_page(alignment, primary, secondary)
    candidates = review_candidates(alignment, risks, primary, secondary)

    assert len(alignment.pairs) == 5
    assert all(p.status is AlignmentStatus.MATCHED for p in alignment.pairs)
    assert all(p.text_similarity == 1.0 for p in alignment.pairs)
    assert candidates == ()


def test_measure_human_correction_cost_tracks_rate_and_batch_dedup_savings() -> None:
    page_results = []
    for pi in range(4):
        p = _page(
            "mineru",
            [
                _line("第一章的开头正文完全一致没有分歧。", 0.12, 0.15, 0.76, 0.025),
                _line("此处出现重复标点分歧:测试句子。", 0.12, 0.22, 0.76, 0.025),
            ],
            page_index=pi,
        )
        s = _page(
            "paddleocr",
            [
                _line("第一章的开头正文完全一致没有分歧。", 0.12, 0.15, 0.76, 0.025),
                _line("此处出现重复标点分歧：测试句子。", 0.12, 0.22, 0.76, 0.025),
            ],
            page_index=pi,
        )
        al = align_pages(p, s)
        risks = assess_page(al, p, s)
        cands = review_candidates(al, risks, p, s, threshold=0.20)
        page_results.append((al, risks, cands))

    report = measure_human_correction_cost(page_results)
    assert report.pages == 4
    assert report.total_pairs == 8
    assert report.auto_clean_pairs == 4
    assert report.review_candidate_pairs == 4
    assert report.review_candidates_per_100_pages == 100.0
    assert report.dedup_savings_pairs == 3
    assert report.effective_review_pairs_after_batch_dedup == 1
    assert report.estimated_minutes_per_100_pages_after_batch_dedup < (
        report.estimated_minutes_per_100_pages
    )
    payload = report.to_dict()
    assert payload["top_repeated_patterns"][0]["occurrences"] == 4
    assert payload["top_repeated_patterns"][0]["batch_savings"] == 3
