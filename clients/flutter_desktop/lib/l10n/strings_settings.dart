part of 'desktop_strings.dart';

/// Settings, runtime health check, runtime location, and VLM settings strings.
extension DesktopSettingsStrings on DesktopStrings {
  // Runtime health dialog
  String get runtimeHealthTitle => tr('测试 OCR 环境', 'Test OCR Environment');
  String get runtimeHealthIntro => tr(
    '使用内置的英文示例图片分别运行 MinerU 和 PaddleOCR，不读取或修改你的书籍，也不会安装模型。检查可能需要几分钟并占用内存或显存。',
    'Runs MinerU and PaddleOCR against a built-in English sample image without '
        'reading your books or downloading models. This may take a few minutes '
        'and use RAM or VRAM.',
  );
  String get runtimeHealthPrivacyNote => tr(
    '会使用临时文件和模型缓存，并请求离线模式；第三方组件并非由系统网络隔离。通过只证明此刻示例可运行，不代表整本书或中文识别准确。',
    'Uses temporary files and cached models with offline mode requested; '
        'third-party components are not OS-sandboxed. Passing confirms the '
        'sample runs now, not full-book accuracy.',
  );
  String get runtimeHealthCancellingStatus =>
      tr('正在取消，请稍候…', 'Cancelling, please wait…');
  String runtimeHealthCheckingStatus(String? current) => tr(
    '正在检查 ${current ?? '运行环境'}…',
    'Checking ${current ?? 'runtime environment'}…',
  );
  String get runtimeHealthResultCancelled => tr('检查已取消', 'Check cancelled');
  String get runtimeHealthResultPassed =>
      tr('两个引擎的示例识别均通过', 'Both OCR engines passed the sample check');
  String get runtimeHealthResultFailed =>
      tr('检查未全部通过', 'Not all engine checks passed');
  String runtimeHealthItemLine(String label, String stateLabel) =>
      tr('$label：$stateLabel', '$label: $stateLabel');
  String get runtimeHealthFailureHint => tr(
    '可返回环境设置重新检测，或选择对应引擎进行修复。分享诊断前请检查是否含有私人信息。',
    'Return to Runtime Settings to re-detect or repair the affected engine. '
        'Review diagnostics for private paths before sharing.',
  );
  String get runtimeHealthCancellingButton => tr('正在取消…', 'Cancelling…');
  String get runtimeHealthCancelButton => tr('取消检查', 'Cancel check');
  String get runtimeHealthStartButton => tr('开始示例检查', 'Run sample check');
  String get runtimeHealthRerunButton => tr('再次检查', 'Run again');
  String get runtimeHealthExitMismatchError =>
      tr('检查退出码与报告不一致', 'Health check exit code did not match the report');
  String runtimeHealthUnableToFinish(Object error, String diagnostics) => tr(
    '无法完成检查：$error${diagnostics.isEmpty ? '' : '\n$diagnostics'}',
    'Could not complete check: $error${diagnostics.isEmpty ? '' : '\n$diagnostics'}',
  );
  String runtimeHealthCancelFailed(Object error) =>
      tr('取消请求失败：$error', 'Failed to cancel check: $error');

  // VLM settings dialog
  String get vlmTitle =>
      tr('视觉模型（VLM）复核设置', 'Vision Model (VLM) Review Settings');
  String get vlmEnableTitle =>
      tr('在 OCR 时启用 VLM 复核', 'Enable VLM review during OCR');
  String get vlmEnableSubtitle => tr(
    '启用后，OCR 冲突可交由所配置的视觉模型检查。',
    'When enabled, OCR disagreements can be inspected by the configured vision '
        'model.',
  );
  String get vlmEndpointLabel =>
      tr('OpenAI 兼容接口地址', 'OpenAI-compatible endpoint URL');
  String get vlmEndpointHelper => tr(
    '默认允许本机回环地址（127.0.0.1 / localhost）。',
    'Local loopback addresses (127.0.0.1 / localhost) are allowed by default.',
  );
  String get vlmEndpointRequiredError => tr(
    '启用 VLM 复核时必须填写接口地址。',
    'Endpoint URL is required when VLM review is enabled.',
  );
  String get vlmModelLabel => tr('视觉模型名称', 'Vision model name');
  String get vlmModelRequiredError => tr(
    '启用 VLM 复核时必须填写模型名称。',
    'Model name is required when VLM review is enabled.',
  );
  String get vlmApiKeyEnvLabel =>
      tr('API 密钥环境变量名（可选）', 'API key environment variable name (optional)');
  String get vlmApiKeyEnvHelper => tr(
    '只保存变量名，不会保存密钥本身。',
    'Only the variable name is stored; the secret value is never saved.',
  );
  String get vlmTimeoutLabel => tr('请求超时（秒）', 'Request timeout (seconds)');
  String get vlmTimeoutPositiveError =>
      tr('超时时间必须是大于 0 的数字。', 'Timeout must be a number greater than 0.');
  String get vlmTimeoutValidatorError =>
      tr('请输入大于 0 的超时秒数。', 'Enter a timeout greater than 0 seconds.');
  String get vlmAllowRemoteTitle =>
      tr('允许远程 HTTPS 接口', 'Allow remote HTTPS endpoints');
  String get vlmAllowRemoteSubtitle => tr(
    '仅当你确实要把复核裁切图发送到该服务时才启用。纯 HTTP 的远程地址会被拒绝。',
    'Enable only if you intend to send review crop images to a remote service. '
        'Plain HTTP remote endpoints are rejected.',
  );
  String get vlmPrecheckPrivacyNote => tr(
    '预检只发送你明确选择的那张图片，不会打开项目数据库，也不会把结果保存为已采纳文本。',
    'The connectivity test sends only the image you choose; it never opens '
        'your project database or saves accepted text.',
  );
  String get vlmTestImageLabel => tr('测试图片路径', 'Test image path');
  String get vlmTestImageHint =>
      tr('选择图片，或使用内置示例裁切图', 'Choose an image or use the built-in sample crop');
  String get vlmBuiltInSampleButton => tr('内置示例', 'Built-in sample');
  String get vlmTestingButton => tr('正在测试接口…', 'Testing endpoint…');
  String get vlmTestButton => tr('用图片测试…', 'Test with image…');
  String get vlmPickTestImageTitle => tr('选择测试图片', 'Choose test image');
  String get vlmMissingEndpointOrModelError => tr(
    '请输入接口地址和模型名称后再测试。',
    'Enter an endpoint URL and model name before testing.',
  );
  String get vlmMissingTestImageError => tr(
    '请先选择测试图片（可使用内置示例裁切图）。',
    'Choose a test image first (or use the built-in sample crop).',
  );
  String vlmConfirmRemoteRequired(String host) => tr(
    '本次测试会把图片发送到远程端点 $host。请先勾选“我确认发送到远程端点”，或改用本机地址。',
    'This test will send the image to remote host $host. Check the remote '
        'confirmation box first, or use a local loopback endpoint.',
  );
  String vlmConfirmRemoteCheckbox(String host) => tr(
    '我确认将测试图片发送到远程端点 $host',
    'I confirm sending the test image to remote host $host',
  );
  String vlmTestingStatus(String imagePath, String endpoint, String model) =>
      tr(
        '正在测试：图片 $imagePath → $endpoint (模型 $model)…',
        'Testing: image $imagePath -> $endpoint (model $model)…',
      );
  String vlmExitCodeLine(int exitCode) =>
      tr('\n\n退出码：$exitCode', '\n\nExit code: $exitCode');
  String get vlmProbeSuccessLine => tr(
    '\n预检成功。本次输出不会保存为裁决结果。',
    '\nPrecheck succeeded. Output is not saved as a review decision.',
  );
  String get vlmProbeUncertainLine => tr(
    '\n模型返回不确定或为空；请检查示例裁切图与提示词。',
    '\nModel returned uncertain or empty output; check the sample image and '
        'prompt.',
  );
  String get vlmProbeFailureLine => tr(
    '\n预检失败。请检查接口地址、模型、环境变量令牌与网络设置。',
    '\nPrecheck failed. Verify endpoint URL, model name, API key env var, and '
        'network settings.',
  );
  String vlmProbeLaunchError(Object error) =>
      tr('\n无法启动 VLM 预检：$error', '\nFailed to launch VLM precheck: $error');
  String vlmSampleCreationError(Object error) =>
      tr('无法生成内置示例图：$error', 'Failed to create built-in sample image: $error');
  String get vlmApiKeyUnsetHint => tr(
    '未设置变量名；如果服务需要密钥，请填写环境变量名（例如 SCRIBE_VLM_TOKEN）。',
    'No variable name set; if your endpoint requires an API key, enter the '
        'environment variable name (e.g. SCRIBE_VLM_TOKEN).',
  );
  String vlmApiKeyPresentHint(String name) => tr(
    '已检测到环境变量 $name（值不会显示也不会保存）。',
    'Detected environment variable $name (value is never shown or stored).',
  );
  String vlmApiKeyMissingGuidance(String name, {required bool isWindows}) {
    if (isWindows) {
      return tr(
        '未检测到环境变量 $name。可在 PowerShell 中运行 '
                'setx $name "你的密钥"（永久生效），或在当前窗口用 '
                r'$env:' +
            '$name="你的密钥"' +
            '；设置后需要重启本应用才能生效。',
        'Environment variable $name not detected. In PowerShell run '
                'setx $name "YOUR_KEY" (persistent) or '
                r'$env:' +
            '$name="YOUR_KEY"' +
            ', then restart this app.',
      );
    }
    return tr(
      '未检测到环境变量 $name。可在终端运行 export $name="你的密钥" '
          '（或写入 ~/.zshrc / ~/.bashrc 永久生效）；设置后需要重启本应用。',
      'Environment variable $name not detected. In your terminal run '
          'export $name="YOUR_KEY" (or add it to ~/.zshrc / ~/.bashrc), '
          'then restart this app.',
    );
  }

  String vlmSendSummary({
    required String imageDisplay,
    required String hostDisplay,
    required String modelDisplay,
  }) => tr(
    '测试将发送：$imageDisplay → $hostDisplay，模型 $modelDisplay。',
    'Test will send: $imageDisplay -> $hostDisplay, model $modelDisplay.',
  );
  String get vlmNotSelectedImage => tr('（未选择图片）', '(no image selected)');
  String get vlmNotFilledEndpoint => tr('（未填写接口地址）', '(no endpoint set)');
}
