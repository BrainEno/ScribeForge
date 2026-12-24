import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/next_step_guidance.dart';
import 'package:scribeforge_desktop/models/project_status.dart';

void main() {
  group('nextStepGuidance', () {
    test('actions expose their matching button labels', () {
      expect(NextStepAction.none.buttonLabel, '');
      expect(NextStepAction.configureBackend.buttonLabel, '去设置');
      expect(NextStepAction.initEnvironment.buttonLabel, '下载并配置');
      expect(NextStepAction.importBook.buttonLabel, '去导入');
      expect(NextStepAction.resumeLastProject.buttonLabel, '继续上次项目');
      expect(NextStepAction.relinkSource.buttonLabel, '去关联源文件');
      expect(NextStepAction.goProcess.buttonLabel, '去处理');
      expect(NextStepAction.goReview.buttonLabel, '去复核');
      expect(NextStepAction.goExport.buttonLabel, '去导出');
    });

    NextStepGuidance guidance({
      bool backendChecked = true,
      bool backendLaunchFailed = false,
      bool runtimeSetupRequired = false,
      bool hasProject = false,
      bool hasSource = false,
      bool sourceMismatch = false,
      int pagesWithBothOcr = 0,
      int pagesTotal = 0,
      int reviewQueued = 0,
      bool importIncomplete = false,
      bool sourceExtentMismatch = false,
      bool sourceExtentUnknown = false,
      String? lastProjectStore,
    }) {
      return nextStepGuidance(
        backendChecked: backendChecked,
        backendLaunchFailed: backendLaunchFailed,
        runtimeSetupRequired: runtimeSetupRequired,
        hasProject: hasProject,
        hasSource: hasSource,
        sourceMismatch: sourceMismatch,
        pagesWithBothOcr: pagesWithBothOcr,
        pagesTotal: pagesTotal,
        reviewQueued: reviewQueued,
        importIncomplete: importIncomplete,
        sourceExtentMismatch: sourceExtentMismatch,
        sourceExtentUnknown: sourceExtentUnknown,
        lastProjectStore: lastProjectStore,
      );
    }

    test('backend launch failure points at the settings page', () {
      final step = guidance(backendLaunchFailed: true);
      expect(step.action, NextStepAction.configureBackend);
      expect(step.message, contains('设置'));
    });

    test('runtime setup required offers one-click initialization first', () {
      final step = guidance(runtimeSetupRequired: true);
      expect(step.action, NextStepAction.initEnvironment);
      expect(step.message, contains('初始化'));
    });

    test('setup requirement wins over a missing book', () {
      final step = guidance(runtimeSetupRequired: true, hasProject: false);
      expect(step.action, NextStepAction.initEnvironment);
    });

    test('no project and no source asks for a book import', () {
      final step = guidance();
      expect(step.action, NextStepAction.importBook);
      expect(step.message, contains('导入'));
    });

    test('a selected source without a project goes to processing', () {
      final step = guidance(hasSource: true);
      expect(step.action, NextStepAction.goProcess);
    });

    test('source mismatch asks to relink before anything else', () {
      final step = guidance(
        hasProject: true,
        sourceMismatch: true,
        pagesWithBothOcr: 3,
        pagesTotal: 3,
      );
      expect(step.action, NextStepAction.relinkSource);
    });

    test('unfinished import goes to processing even with zero pages', () {
      final step = guidance(hasProject: true, importIncomplete: true);
      expect(step.action, NextStepAction.goProcess);
      expect(step.message, contains('导入尚未完成'));
    });

    test(
      'source count mismatch directs user to restore rather than export',
      () {
        final step = guidance(hasProject: true, sourceExtentMismatch: true);
        expect(step.action, NextStepAction.goProcess);
        expect(step.message, contains('恢复备份'));
      },
    );

    test('unknown source count cannot be called a complete book', () {
      final step = guidance(hasProject: true, sourceExtentUnknown: true);
      expect(step.action, NextStepAction.goProcess);
      expect(step.message, contains('尚未核实'));
    });

    test('unfinished OCR pages go to the processing page', () {
      final step = guidance(
        hasProject: true,
        pagesWithBothOcr: 2,
        pagesTotal: 5,
        reviewQueued: 1,
      );
      expect(step.action, NextStepAction.goProcess);
    });

    test('finished OCR with a queued review goes to the review page', () {
      final step = guidance(
        hasProject: true,
        pagesWithBothOcr: 5,
        pagesTotal: 5,
        reviewQueued: 3,
      );
      expect(step.action, NextStepAction.goReview);
      expect(step.count, 3);
      expect(step.message, contains('3'));
    });

    test('everything done points at export', () {
      final step = guidance(
        hasProject: true,
        pagesWithBothOcr: 5,
        pagesTotal: 5,
        reviewQueued: 0,
      );
      expect(step.action, NextStepAction.goExport);
      expect(step.message, contains('导出'));
    });

    test('a zero-page project goes straight to export, not processing', () {
      final step = guidance(hasProject: true, pagesTotal: 0);
      expect(step.action, NextStepAction.goExport);
    });

    test('nothing to say while the backend status is not checked yet', () {
      final step = guidance(backendChecked: false);
      expect(step.action, NextStepAction.none);
    });

    test('a remembered project offers one-click resume before import', () {
      final step = guidance(lastProjectStore: '/books/Sample.scribeforge');
      expect(step.action, NextStepAction.resumeLastProject);
      expect(step.message, contains('一键继续'));
      expect(step.message, contains('/books/Sample.scribeforge'));
    });

    test('resume does not override an already open project', () {
      final step = guidance(
        hasProject: true,
        pagesWithBothOcr: 5,
        pagesTotal: 5,
        lastProjectStore: '/books/Sample.scribeforge',
      );
      expect(step.action, NextStepAction.goExport);
    });

    test('resume does not override backend or setup problems', () {
      expect(
        guidance(backendLaunchFailed: true, lastProjectStore: '/x').action,
        NextStepAction.configureBackend,
      );
      expect(
        guidance(runtimeSetupRequired: true, lastProjectStore: '/x').action,
        NextStepAction.initEnvironment,
      );
    });

    test('a selected source wins over the remembered project', () {
      final step = guidance(
        hasSource: true,
        lastProjectStore: '/books/Sample.scribeforge',
      );
      expect(step.action, NextStepAction.goProcess);
    });
  });

  group('planProjectResume', () {
    ProjectStatusSnapshot snapshot({
      String title = 'Sample',
      String? importState = 'succeeded',
      int pagesTotal = 10,
      int? sourcePagesTotal = 10,
      int pagesWithBothOcrSuccess = 10,
      int reviewQueued = 0,
      int pendingJobs = 0,
      int runningJobs = 0,
      int failedJobs = 0,
    }) => ProjectStatusSnapshot(
      projectId: 1,
      title: title,
      sourceUri: '/books/sample.pdf',
      sourceSha256: 'abc',
      pagesTotal: pagesTotal,
      importState: importState,
      sourcePagesTotal: sourcePagesTotal,
      pagesWithBothOcrSuccess: pagesWithBothOcrSuccess,
      reviewQueued: reviewQueued,
      pendingJobs: pendingJobs,
      runningJobs: runningJobs,
      succeededJobs: 0,
      failedJobs: failedJobs,
      failedJobDetails: const <FailedJobSummary>[],
      activeJobs: const <ActiveJobSummary>[],
    );

    test(
      'auto-resumes unfinished OCR on Process tab when runtime is ready',
      () {
        final plan = planProjectResume(
          status: snapshot(pagesWithBothOcrSuccess: 4, pendingJobs: 2),
          sourceMatches: true,
          backendConnected: true,
          runtimeReady: true,
        );
        expect(plan.targetTabIndex, 1);
        expect(plan.autoRunProcess, isTrue);
        expect(plan.notice, contains('正在从断点继续'));
      },
    );

    test('routes unfinished OCR to Process without auto-run when runtime is not ready', () {
      final plan = planProjectResume(
        status: snapshot(pagesWithBothOcrSuccess: 4, failedJobs: 1),
        sourceMatches: true,
        backendConnected: true,
        runtimeReady: false,
      );
      expect(plan.targetTabIndex, 1);
      expect(plan.autoRunProcess, isFalse);
      expect(plan.notice, contains('完成 OCR 环境配置'));
    });

    test('pauses safely on Process tab when source does not match', () {
      final plan = planProjectResume(
        status: snapshot(pagesWithBothOcrSuccess: 4),
        sourceMatches: false,
        backendConnected: true,
        runtimeReady: true,
      );
      expect(plan.targetTabIndex, 1);
      expect(plan.autoRunProcess, isFalse);
      expect(plan.notice, contains('源文件未匹配'));
    });

    test('pauses safely on Process tab when page extent mismatches', () {
      final plan = planProjectResume(
        status: snapshot(pagesTotal: 8, sourcePagesTotal: 10),
        sourceMatches: true,
        backendConnected: true,
        runtimeReady: true,
      );
      expect(plan.targetTabIndex, 1);
      expect(plan.autoRunProcess, isFalse);
      expect(plan.notice, contains('页数与原书不一致'));
    });

    test('routes completed OCR with queued review to Review tab', () {
      final plan = planProjectResume(
        status: snapshot(reviewQueued: 3),
        sourceMatches: true,
        backendConnected: true,
        runtimeReady: true,
      );
      expect(plan.targetTabIndex, 2);
      expect(plan.autoRunProcess, isFalse);
      expect(plan.notice, contains('3 项'));
    });

    test('routes fully reviewed project to Export tab', () {
      final plan = planProjectResume(
        status: snapshot(reviewQueued: 0),
        sourceMatches: true,
        backendConnected: true,
        runtimeReady: true,
      );
      expect(plan.targetTabIndex, 4);
      expect(plan.autoRunProcess, isFalse);
      expect(plan.notice, contains('导出'));
    });
  });
}
