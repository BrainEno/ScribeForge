# ScribeForge 商业级古籍/旧书数字化架构总览 (v2)

本文档系统梳理 ScribeForge 商业级升级后的分层架构、核心算法模块、质量门禁与 Flutter 桌面端工作台集成，覆盖从老旧扫描件预处理、复杂版面结构还原、双引擎 OCR 仲裁到商业出版签发的全链路。

## 1. 老旧扫描件预处理 2.0 (Old-Book Scan Preprocessing)

| 模块 | 职责与核心能力 |
| --- | --- |
| `domain/spread.py` & `adapters/spread_splitter.py` | 跨页双面扫描中缝检测与安全拆分；内置窄缝保护 (`min_bright_gutter_px = max(24, round(orig_w * 0.028))`) 与阴影阈值守卫，防止横排单页正文被误切。 |
| `adapters/restoration.py` | 局部背景纸张泛黄均衡、墨迹透印 (bleed-through) 抑制、装订阴影去除与非破坏性对比度自适应增强。 |
| `adapters/dewarp.py` | 书脊曲面变形检测与基于文本行基线估计的轻量几何展平。 |
| `domain/scan_pipeline_profiles.py` | 7 套年代与印刷工艺修复预设（民国铅印、古籍线装、学术影印、现代胶印等）及基于遥测指标的自动推荐器。 |
| `domain/scan_quality_diagnostics.py` | 10 类光学与几何缺陷诊断分类体系，自动生成逐页修复计划与整书健康度评估。 |
| `domain/scan_book_spine_and_crop_planner.py` | 整书奇偶页 (recto/verso) 版心统一裁切规划，检测中缝对称偏差并自动保护全幅插图与旁注墨迹。 |
| `domain/scan_batch_triage.py` | 面向 300–600+ 页大部头扫描书的四车道分诊规划（快速通道 / 标准修复 / 深度修复 / 人工介入），自动发现漏页、重页、页码倒序与扫描仪 DPI/幅面漂移。 |

## 2. 版面噪音过滤与结构还原 (Layout, Noise & Structure)

| 模块 | 职责与核心能力 |
| --- | --- |
| `domain/layout_reading_order.py` | 递归 XY-Cut 多栏阅读顺序重建（支持 1/2/3+ 栏、跨栏通栏标题/页脚、竖排右起/左起 CJK 自动检测、双语对照栏配对、边注隔离与浮动图注归属）。 |
| `domain/noise_filter.py` | 仅隔离不静默删除的噪音过滤器：识别书眉、页脚、水印、馆藏章、条码/索书号、扫描黑边乱码与跨页重复边注，附带严格正文保护守卫与审计日志。 |
| `domain/footnote_linker.py` | 支持 6 类行内与页底脚注标记样式、正文上部字号基线判断、跨页续注拼接、孤立脚注告警，以及 EPUB 3 `noteref`/`aside` 与 Markdown 导出。 |
| `domain/table_recovery.py` | 基于 X/Y 轨道聚类的表格还原，支持 `colspan`/`rowspan` 推断、表头识别、正文防误判守卫，以及 HTML/Markdown/CSV 多格式输出。 |
| `domain/book_structure_recovery.py` | 多级中/英/罗马数字目录树重建（检测缺章、重号、倒序、层级跳跃）、诗歌/戏剧/题词/引文/图注块分类，以及跨页英文断词连字符还原与中文断句拼接。 |
| `domain/bilingual_alignment_engine.py` | 基于 Gale-Church 思想的动态规划 1:1 / 2:1 / 1:2 双语段落对齐与平行对照 HTML/Markdown 渲染。 |

## 3. 多引擎 OCR 仲裁、词典校对与学术编校

| 模块 | 职责与核心能力 |
| --- | --- |
| `domain/ocr_engine_fusion_arbitrator.py` | 多引擎 OCR 候选行评分与确定性仲裁（结合置信度、乱码/控制符惩罚、括号配对与分歧度，输出 `auto_accept` / `prefer_with_flag` / `escalate_review`）。 |
| `domain/ocr_post_correction_lexicon.py` | 古籍与旧书高频形近字词典（己/已、未/末、日/曰、候/侯、辩/辨等）、异体字/旧字形保留或现代化策略、西文长 s (`ſ`) 与连字 (`ﬁ`/`ﬂ`/`rn`→`m`) 修复，支持 URL/代码保护与逐页回滚。 |
| `domain/cjk_editorial_rules.py` | GB/T 15834 标点规范、省略号/破折号统一、全角数字字母规范化、引号风格统一与盘古之白排版。 |
| `domain/batch_proofing_engine.py` | CJK 半角标点修复（保护 URL）、批量查找替换试运行 (dry-run) 与可撤销日志。 |
| `domain/book_glossary_and_index.py` | 书名与专有名词抽取、有界编辑距离 OCR 拼写漂移检测与页码范围压缩索引生成。 |
| `domain/book_citation_and_bibliography.py` | GB/T 7714 与西文参考文献解析、正文引文交叉核验（定位孤立引文与未引用书目），支持 GB/T 7714 / Chicago / MLA / BibTeX 导出。 |
| `domain/book_typography_metrics_and_readability.py` | 中文字数与西文词数统计、预计阅读时长、对话占比、词汇丰富度与章节篇幅均衡度异常检测。 |

## 4. 商业出版预检、排版样式、合规签发与归档

| 模块 | 职责与核心能力 |
| --- | --- |
| `domain/book_preflight.py` | 6 维度 0–100 出版预检评分卡、高风险优先复核页排序与 PASS/WARN/BLOCK 发布门禁。 |
| `domain/publishing_themes.py` | 5 套商业级 EPUB 3 / HTML5 排版主题（古典竖排、现代文学、学术专著、西文衬线、墨水屏极简）与样式编译器。 |
| `domain/epub_print_css_optimizer.py` | EPUB 3 + CSS Paged Media (`@page`) 商业印刷样式编译器（A5/B5/6x9in/口袋本/学术专著裁切尺寸、奇偶页眉、暗黑模式与墨水屏适配及合规审计）。 |
| `domain/epub_navigation_and_landmarks.py` | EPUB 3 `nav.xhtml` 嵌套目录、原书页码映射 (`page-list`) 与结构地标 (`landmarks`) 生成与合规检查。 |
| `domain/epub_quality_auditor.py` | 纯 Python EPUB 3 容器结构、mimetype、OPF、spine/manifest、XHTML 合法性与内部锚点闭环审计。 |
| `domain/publishing_style_validator.py` | 出版前排版与无障碍校验（标题跳级、失效章节交叉引用、WCAG/EPUB Accessibility 插图 `alt` 文本、引号混用与未闭合括号）。 |
| `domain/export_distribution_profiles.py` | ISBN-10/13 校验位验证与 5 大书城（Apple Books、Kindle KDP、Kobo、Google Play Books、微信读书）上架就绪度检查。 |
| `domain/book_licensing_and_watermark_policy.py` | 中英文商业版权页 (Colophon) XHTML 生成与无 PII 社会化 DRM 溯源印记。 |
| `domain/document_diff_and_qa_signoff.py` | 原始 OCR 与定稿字符级修订差异报告、热点页排名与四角色（扫描/校对/排版/出版总检）防篡改 SHA-256 会签证书。 |
| `domain/book_release_bundle_builder.py` | 多格式交付包 SHA-256 校验清单与标准 ONIX 3.0 XML 书店分发元数据生成。 |
| `domain/scan_archive_integrity_verifier.py` | 面向图书馆/馆藏级交付的 BagIt SHA-256 归档包完整性校验与页码文件名缺口检测。 |
| `domain/commercial_sla_and_cost_estimator.py` | 基于分诊车道与硬件档位（CPU / Apple Silicon MPS / CUDA GPU）的工时、单页成本与商业交付 SLA 评估器。 |
| `domain/project_workspace_manifest.py` | 8 阶段流水线状态机、配置 SHA-256 指纹与增量续跑失效规划。 |
| `domain/multiformat_export_planner.py` | EPUB3 / MOBI / Print PDF / HTML5 / Markdown / DOCX 六格式导出规划器。 |
| `pipeline/commercial_book_pipeline.py` & `cli/_analysis.py` | 端到端商业书籍处理流水线编排与 `scan-audit` / `layout-analyze` / `preflight-book` / `themes-list` CLI 子命令。 |

## 5. Flutter Desktop 商业出版工作台

所有新增界面与组件 100% 遵循设计令牌规范 (`ScribePalette`, `ScribeType`, `ScribeSpacing`, `ScribeRadii`)，并通过 `design_token_compliance_test.dart` 与完整 Widget 测试套件验证：

- **预处理实验室 (`scan_restoration_lab_panel.dart`)**：参数调优、修复预设与逐页诊断指标。
- **版面与结构审查 (`layout_structure_panel.dart`, `reading_order_overlay.dart`, `toc_and_footnote_inspector.dart`)**：阅读顺序叠加层、噪音隔离抽检、目录树与脚注闭环检查。
- **批量校对与术语基准 (`batch_proofing_studio_panel.dart`, `glossary_and_benchmark_panel.dart`)**：一键标点/词典批量校对与质量基准面板。
- **预检、主题与渠道分发 (`book_preflight_panel.dart`, `publishing_theme_studio.dart`, `distribution_readiness_panel.dart`)**：6 维预检评分、主题预览与 5 大电子书城上架就绪检查。
- **大部头分诊、编校差异与四角色签发 (`batch_triage_and_qa_panel.dart`)**：四车道分诊过滤、页码/DPI 异常告警、四角色会签门禁与 ONIX 3.0 商业发行包校验和总览。
