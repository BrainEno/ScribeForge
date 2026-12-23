import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../l10n/desktop_strings.dart';
import '../services/cli_executor.dart';
import '../services/cli_runner.dart';
import '../services/desktop_file_picker.dart';
import '../services/settings_store.dart';
import '../theme/scribe_theme.dart';
import '../widgets/responsive_dialog_body.dart';

/// A tiny built-in sample crop (1×1 PNG) so users can run the connectivity
/// probe without hunting for a local image file first (issue #217).
const String _builtInSampleImageBase64 =
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';

/// Writes the built-in sample crop (1×1 PNG) to a temp file and returns it.
///
/// Used both by the dialog's "内置示例" button and by the post-save
/// connectivity probe, so a probe never needs a hand-picked image (issue #217).
Future<File> writeBuiltInVlmSampleImage() async {
  final directory = await Directory.systemTemp.createTemp(
    'scribeforge-vlm-sample-',
  );
  final file = File('${directory.path}${Platform.pathSeparator}sample.png');
  await file.writeAsBytes(base64Decode(_builtInSampleImageBase64));
  return file;
}

class VlmSettingsDialog extends StatefulWidget {
  VlmSettingsDialog({
    super.key,
    required this.executable,
    required this.initial,
    ScribeForgeCliExecutor? cliExecutor,
    DesktopFilePicker? filePicker,
    Map<String, String>? environment,
    String? operatingSystem,
  }) : cliExecutor = cliExecutor ?? ProcessScribeForgeCliExecutor(),
       filePicker = filePicker ?? const PluginDesktopFilePicker(),
       environment = environment ?? Platform.environment,
       operatingSystem = operatingSystem ?? Platform.operatingSystem;

  final String executable;
  final DesktopVlmSettings initial;
  final ScribeForgeCliExecutor cliExecutor;
  final DesktopFilePicker filePicker;

  /// Environment map used to detect whether the API-key variable is set;
  /// injectable for tests. The app reads process env at launch, so a variable
  /// set later needs an app restart.
  final Map<String, String> environment;
  final String operatingSystem;

  @override
  State<VlmSettingsDialog> createState() => _VlmSettingsDialogState();
}

class _VlmSettingsDialogState extends State<VlmSettingsDialog> {
  final _formKey = GlobalKey<FormState>();
  late final TextEditingController _endpointController;
  late final TextEditingController _modelController;
  late final TextEditingController _apiKeyEnvironmentController;
  late final TextEditingController _timeoutController;
  late bool _enabled;
  late bool _allowRemote;
  bool _testing = false;
  String? _testOutput;
  bool _confirmRemoteSend = false;
  late final TextEditingController _testImagePathController;

  @override
  void initState() {
    super.initState();
    final initial = widget.initial;
    _endpointController = TextEditingController(text: initial.endpoint);
    _modelController = TextEditingController(text: initial.model);
    _apiKeyEnvironmentController = TextEditingController(
      text: initial.apiKeyEnvironmentVariable,
    );
    _timeoutController = TextEditingController(
      text: initial.timeoutSeconds.toString(),
    );
    _enabled = initial.enabled;
    _allowRemote = initial.allowRemote;
    _testImagePathController = TextEditingController();
  }

  @override
  void dispose() {
    _endpointController.dispose();
    _modelController.dispose();
    _apiKeyEnvironmentController.dispose();
    _timeoutController.dispose();
    _testImagePathController.dispose();
    super.dispose();
  }

  DesktopVlmSettings _settingsFromFields(DesktopStrings s) {
    final timeout = double.tryParse(_timeoutController.text.trim());
    if (timeout == null || !timeout.isFinite || timeout <= 0) {
      throw FormatException(s.vlmTimeoutPositiveError);
    }
    return DesktopVlmSettings(
      enabled: _enabled,
      endpoint: _endpointController.text.trim(),
      model: _modelController.text.trim(),
      apiKeyEnvironmentVariable: _apiKeyEnvironmentController.text.trim(),
      timeoutSeconds: timeout,
      allowRemote: _allowRemote,
    );
  }

  Future<void> _testEndpoint() async {
    if (!_formKey.currentState!.validate()) return;
    final s = DesktopStrings.of(context);
    DesktopVlmSettings settings;
    try {
      settings = _settingsFromFields(s);
      if (!settings.isConfigured) {
        throw FormatException(s.vlmMissingEndpointOrModelError);
      }
    } on FormatException catch (error) {
      setState(() => _testOutput = error.message);
      return;
    }

    final imagePath = _testImagePathController.text.trim();
    if (imagePath.isEmpty) {
      setState(() => _testOutput = s.vlmMissingTestImageError);
      return;
    }

    // Show exactly what will leave the machine before sending (issue #217):
    // a non-loopback endpoint additionally requires an explicit confirmation.
    final host = Uri.tryParse(settings.endpoint.trim())?.host ?? '';
    if (_isRemoteHost(host) && !_confirmRemoteSend) {
      setState(() {
        _testOutput = s.vlmConfirmRemoteRequired(host);
      });
      return;
    }

    setState(() {
      _testing = true;
      _testOutput = s.vlmTestingStatus(
        imagePath,
        settings.endpoint.trim(),
        settings.model,
      );
    });
    final output = StringBuffer();
    void append(String chunk) {
      output.write(chunk);
      if (mounted) setState(() => _testOutput = output.toString());
    }

    try {
      final exitCode = await widget.cliExecutor.run(
        executable: widget.executable,
        arguments: ScribeForgeCli.vlmCheckArguments(
          imagePath: imagePath,
          vlmSettings: settings,
        ),
        onOutput: append,
        onError: append,
      );
      append(s.vlmExitCodeLine(exitCode));
      if (exitCode == 0) {
        append(s.vlmProbeSuccessLine);
      } else if (exitCode == 1) {
        append(s.vlmProbeUncertainLine);
      } else {
        append(s.vlmProbeFailureLine);
      }
    } on Object catch (error) {
      append(s.vlmProbeLaunchError(error));
    } finally {
      if (mounted) setState(() => _testing = false);
    }
  }

  static bool _isLoopbackHost(String host) {
    final normalized = host.toLowerCase();
    return normalized == 'localhost' ||
        normalized == '::1' ||
        normalized == '0.0.0.0' ||
        normalized.startsWith('127.');
  }

  bool _isRemoteHost(String host) => host.isNotEmpty && !_isLoopbackHost(host);

  String? get _endpointHost {
    final host = Uri.tryParse(_endpointController.text.trim())?.host ?? '';
    return host.isEmpty ? null : host;
  }

  /// Whether the configured API-key environment variable is present.
  /// Null when no variable name is configured.
  bool? get _apiKeyEnvPresent {
    final name = _apiKeyEnvironmentController.text.trim();
    if (name.isEmpty) return null;
    final value = widget.environment[name];
    return value != null && value.isNotEmpty;
  }

  Future<void> _pickTestImage() async {
    final s = DesktopStrings.of(context);
    final path = await widget.filePicker.pickFile(
      dialogTitle: s.vlmPickTestImageTitle,
      allowedExtensions: const <String>['png', 'jpg', 'jpeg', 'webp', 'bmp'],
    );
    if (!mounted || path == null || path.trim().isEmpty) return;
    setState(() => _testImagePathController.text = path.trim());
  }

  /// Writes the built-in sample crop to a temp file and selects it, so the
  /// connectivity probe can run without a hand-picked image (issue #217).
  Future<void> _useBuiltInSample() async {
    try {
      final file = await writeBuiltInVlmSampleImage();
      if (!mounted) return;
      setState(() => _testImagePathController.text = file.path);
    } on Object catch (error) {
      if (!mounted) return;
      final s = DesktopStrings.of(context);
      setState(() => _testOutput = s.vlmSampleCreationError(error));
    }
  }

  Widget _buildApiKeyStatus(DesktopStrings s) {
    final present = _apiKeyEnvPresent;
    if (present == null) {
      return Padding(
        padding: const EdgeInsets.only(bottom: ScribeSpacing.x2),
        child: Text(
          s.vlmApiKeyUnsetHint,
          style: const TextStyle(
            fontSize: ScribeType.caption,
            color: ScribePalette.neutralInk,
          ),
        ),
      );
    }
    final name = _apiKeyEnvironmentController.text.trim();
    if (present) {
      return Padding(
        padding: const EdgeInsets.only(bottom: ScribeSpacing.x2),
        child: Row(
          children: <Widget>[
            const Icon(
              Icons.check_circle,
              color: ScribePalette.success,
              size: 16,
            ),
            const SizedBox(width: ScribeSpacing.x15),
            Expanded(
              child: Text(
                s.vlmApiKeyPresentHint(name),
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.success,
                ),
              ),
            ),
          ],
        ),
      );
    }
    return Padding(
      padding: const EdgeInsets.only(bottom: ScribeSpacing.x2),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const Icon(
            Icons.warning_amber_rounded,
            color: ScribePalette.amber,
            size: 16,
          ),
          const SizedBox(width: ScribeSpacing.x15),
          Expanded(
            child: Text(
              s.vlmApiKeyMissingGuidance(
                name,
                isWindows: widget.operatingSystem == 'windows',
              ),
              style: const TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.amber,
              ),
            ),
          ),
        ],
      ),
    );
  }

  /// What exactly will be sent by the probe: file, endpoint host and model.
  /// A remote host adds an explicit confirmation checkbox (issue #217).
  Widget _buildSendSummary(DesktopStrings s) {
    final host = _endpointHost;
    final image = _testImagePathController.text.trim();
    final model = _modelController.text.trim();
    final children = <Widget>[
      Text(
        s.vlmSendSummary(
          imageDisplay: image.isEmpty ? s.vlmNotSelectedImage : image,
          hostDisplay: host ?? s.vlmNotFilledEndpoint,
          modelDisplay: model.isEmpty ? s.commonNotFilled : model,
        ),
        style: const TextStyle(
          fontSize: ScribeType.caption,
          color: ScribePalette.neutralInk,
        ),
      ),
    ];
    if (host != null && _isRemoteHost(host)) {
      children.addAll(<Widget>[
        const SizedBox(height: ScribeSpacing.x1),
        CheckboxListTile(
          key: const ValueKey('confirm-remote-vlm-send-checkbox'),
          contentPadding: EdgeInsets.zero,
          value: _confirmRemoteSend,
          onChanged: _testing
              ? null
              : (value) => setState(() => _confirmRemoteSend = value ?? false),
          title: Text(s.vlmConfirmRemoteCheckbox(host)),
          controlAffinity: ListTileControlAffinity.leading,
        ),
      ]);
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: children,
    );
  }

  @override
  Widget build(BuildContext context) {
    final s = DesktopStrings.of(context);
    return AlertDialog(
      title: Row(
        children: [
          const Icon(Icons.visibility_outlined),
          const SizedBox(width: ScribeSpacing.x25),
          Expanded(
            child: Text(
              s.vlmTitle,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
            ),
          ),
        ],
      ),
      content: ResponsiveDialogBody(
        maxWidth: 640,
        scrollable: false,
        child: SingleChildScrollView(
          child: Form(
            key: _formKey,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  value: _enabled,
                  onChanged: _testing
                      ? null
                      : (value) => setState(() => _enabled = value),
                  title: Text(s.vlmEnableTitle),
                  subtitle: Text(s.vlmEnableSubtitle),
                ),
                const SizedBox(height: ScribeSpacing.x2),
                TextFormField(
                  controller: _endpointController,
                  decoration: InputDecoration(
                    labelText: s.vlmEndpointLabel,
                    hintText: 'http://127.0.0.1:1234/v1',
                    helperText: s.vlmEndpointHelper,
                  ),
                  validator: (value) =>
                      _enabled && (value == null || value.trim().isEmpty)
                      ? s.vlmEndpointRequiredError
                      : null,
                ),
                const SizedBox(height: ScribeSpacing.x3),
                TextFormField(
                  controller: _modelController,
                  decoration: InputDecoration(
                    labelText: s.vlmModelLabel,
                    hintText: 'local-vision-model',
                  ),
                  validator: (value) =>
                      _enabled && (value == null || value.trim().isEmpty)
                      ? s.vlmModelRequiredError
                      : null,
                ),
                const SizedBox(height: ScribeSpacing.x3),
                TextFormField(
                  controller: _apiKeyEnvironmentController,
                  decoration: InputDecoration(
                    labelText: s.vlmApiKeyEnvLabel,
                    hintText: 'SCRIBE_VLM_TOKEN',
                    helperText: s.vlmApiKeyEnvHelper,
                  ),
                  onChanged: (_) => setState(() {}),
                ),
                _buildApiKeyStatus(s),
                const SizedBox(height: ScribeSpacing.x3),
                TextFormField(
                  controller: _timeoutController,
                  keyboardType: const TextInputType.numberWithOptions(
                    decimal: true,
                  ),
                  decoration: InputDecoration(labelText: s.vlmTimeoutLabel),
                  validator: (value) {
                    final timeout = double.tryParse(value?.trim() ?? '');
                    if (timeout == null || !timeout.isFinite || timeout <= 0) {
                      return s.vlmTimeoutValidatorError;
                    }
                    return null;
                  },
                ),
                const SizedBox(height: ScribeSpacing.x2),
                CheckboxListTile(
                  contentPadding: EdgeInsets.zero,
                  value: _allowRemote,
                  onChanged: _testing
                      ? null
                      : (value) =>
                            setState(() => _allowRemote = value ?? false),
                  title: Text(s.vlmAllowRemoteTitle),
                  subtitle: Text(s.vlmAllowRemoteSubtitle),
                  controlAffinity: ListTileControlAffinity.leading,
                ),
                const SizedBox(height: ScribeSpacing.x1),
                Text(
                  s.vlmPrecheckPrivacyNote,
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    color: ScribePalette.neutralInk,
                  ),
                ),
                const SizedBox(height: ScribeSpacing.x3),
                TextField(
                  controller: _testImagePathController,
                  decoration: InputDecoration(
                    labelText: s.vlmTestImageLabel,
                    hintText: s.vlmTestImageHint,
                    prefixIcon: const Icon(Icons.image),
                  ),
                ),
                const SizedBox(height: ScribeSpacing.x2),
                Wrap(
                  spacing: ScribeSpacing.x2,
                  runSpacing: ScribeSpacing.x2,
                  children: <Widget>[
                    OutlinedButton.icon(
                      key: const ValueKey('pick-vlm-test-image-button'),
                      onPressed: _testing ? null : _pickTestImage,
                      icon: const Icon(Icons.folder_open, size: 16),
                      label: Text(s.commonBrowseFile),
                    ),
                    OutlinedButton.icon(
                      key: const ValueKey('use-builtin-vlm-sample-button'),
                      onPressed: _testing ? null : _useBuiltInSample,
                      icon: const Icon(Icons.photo_library_outlined, size: 16),
                      label: Text(s.vlmBuiltInSampleButton),
                    ),
                  ],
                ),
                const SizedBox(height: ScribeSpacing.x2),
                _buildSendSummary(s),
                const SizedBox(height: ScribeSpacing.x3),
                OutlinedButton.icon(
                  onPressed: _testing ? null : _testEndpoint,
                  icon: _testing
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Icon(Icons.fact_check_outlined),
                  label: Text(_testing ? s.vlmTestingButton : s.vlmTestButton),
                ),
                if (_testOutput != null) ...[
                  const SizedBox(height: ScribeSpacing.x2),
                  Align(
                    alignment: Alignment.centerRight,
                    child: TextButton.icon(
                      key: const ValueKey('copy-vlm-test-output-button'),
                      onPressed: () =>
                          Clipboard.setData(ClipboardData(text: _testOutput!)),
                      icon: const Icon(Icons.copy, size: 16),
                      label: Text(s.commonCopyResult),
                    ),
                  ),
                  const SizedBox(height: ScribeSpacing.x1),
                  Container(
                    constraints: const BoxConstraints(maxHeight: 150),
                    padding: const EdgeInsets.all(ScribeSpacing.x2),
                    decoration: BoxDecoration(
                      color: ScribePalette.surfaceRaised,
                      border: Border.all(color: ScribePalette.border),
                      borderRadius: BorderRadius.circular(ScribeRadii.chip),
                    ),
                    child: SingleChildScrollView(
                      child: SelectableText(
                        _testOutput!,
                        style: const TextStyle(
                          fontSize: ScribeType.micro,
                          fontFamily: 'monospace',
                        ),
                      ),
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _testing ? null : () => Navigator.of(context).pop(),
          child: Text(s.commonCancel),
        ),
        FilledButton(
          onPressed: _testing
              ? null
              : () {
                  if (!_formKey.currentState!.validate()) return;
                  try {
                    Navigator.of(context).pop(_settingsFromFields(s));
                  } on FormatException catch (error) {
                    setState(() => _testOutput = error.message);
                  }
                },
          child: Text(s.commonSave),
        ),
      ],
    );
  }
}
