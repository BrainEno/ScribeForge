import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../theme/scribe_theme.dart';

/// Parsed handshake returned by `scribeforge share --json` (#319).
@immutable
class WirelessShareSession {
  const WirelessShareSession({
    required this.host,
    required this.port,
    required this.token,
    required this.url,
    required this.opdsUrl,
    required this.expiresAt,
    required this.qrMatrix,
    required this.bookTitle,
  });

  final String host;
  final int port;
  final String token;
  final String url;
  final String opdsUrl;
  final String expiresAt;
  final List<List<bool>> qrMatrix;
  final String bookTitle;

  factory WirelessShareSession.fromJsonText(String rawJson) {
    final decoded = jsonDecode(rawJson);
    if (decoded is! Map) {
      throw const FormatException('Invalid wireless share handshake payload');
    }
    final rawMatrix = decoded['qr_matrix'];
    final matrix = <List<bool>>[];
    if (rawMatrix is List) {
      for (final row in rawMatrix) {
        if (row is List) {
          matrix.add(row.map((cell) => cell == true).toList(growable: false));
        }
      }
    }
    var title = '电子书';
    final books = decoded['books'];
    if (books is List && books.isNotEmpty && books.first is Map) {
      final firstTitle = (books.first as Map)['title'];
      if (firstTitle is String && firstTitle.trim().isNotEmpty) {
        title = firstTitle.trim();
      }
    }
    return WirelessShareSession(
      host: '${decoded['host'] ?? ''}',
      port: decoded['port'] is int ? decoded['port'] as int : 0,
      token: '${decoded['token'] ?? ''}',
      url: '${decoded['url'] ?? ''}',
      opdsUrl: '${decoded['opds_url'] ?? ''}',
      expiresAt: '${decoded['expires_at'] ?? ''}',
      qrMatrix: matrix,
      bookTitle: title,
    );
  }
}

/// Crisp, dependency-free QR code renderer driven directly by the backend
/// ISO/IEC 18004 boolean matrix.
class QrMatrixPainter extends CustomPainter {
  const QrMatrixPainter(this.matrix, {this.quietZone = 3});

  final List<List<bool>> matrix;
  final int quietZone;

  @override
  void paint(Canvas canvas, Size size) {
    final bgPaint = Paint()..color = ScribePalette.paper;
    canvas.drawRect(Offset.zero & size, bgPaint);
    if (matrix.isEmpty) return;

    final dim = matrix.length;
    final total = dim + quietZone * 2;
    final cell = size.shortestSide / total;
    final fgPaint = Paint()..color = ScribePalette.ink;

    for (var r = 0; r < dim; r++) {
      final row = matrix[r];
      for (var c = 0; c < row.length; c++) {
        if (row[c]) {
          canvas.drawRect(
            Rect.fromLTWH(
              (c + quietZone) * cell,
              (r + quietZone) * cell,
              cell + 0.25,
              cell + 0.25,
            ),
            fgPaint,
          );
        }
      }
    }
  }

  @override
  bool shouldRepaint(covariant QrMatrixPainter oldDelegate) =>
      oldDelegate.matrix != matrix || oldDelegate.quietZone != quietZone;
}

/// Modal dialog presenting the local Wi-Fi QR transfer and OPDS 1.2 feed URLs.
class WirelessTransferDialog extends StatefulWidget {
  const WirelessTransferDialog({super.key, required this.session, this.onStop});

  final WirelessShareSession session;
  final VoidCallback? onStop;

  @override
  State<WirelessTransferDialog> createState() => _WirelessTransferDialogState();
}

class _WirelessTransferDialogState extends State<WirelessTransferDialog> {
  String? _copiedLabel;

  Future<void> _copy(String label, String text) async {
    await Clipboard.setData(ClipboardData(text: text));
    if (!mounted) return;
    setState(() => _copiedLabel = label);
  }

  @override
  Widget build(BuildContext context) {
    final session = widget.session;
    return AlertDialog(
      key: const ValueKey('wireless-transfer-dialog'),
      title: Row(
        children: <Widget>[
          const Icon(Icons.wifi_tethering, color: ScribePalette.forest),
          const SizedBox(width: ScribeSpacing.x2),
          Expanded(
            child: Text(
              '局域网无线传书 · ${session.bookTitle}',
              overflow: TextOverflow.ellipsis,
            ),
          ),
        ],
      ),
      content: SizedBox(
        width: 440,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              Text(
                '手机、iPad 或墨水屏阅读器连接同一 Wi-Fi 后扫码即可直连下载，不经过任何云端服务器。',
                style: Theme.of(context).textTheme.bodySmall,
              ),
              const SizedBox(height: ScribeSpacing.x3),
              Center(
                child: Container(
                  key: const ValueKey('wireless-transfer-qr-box'),
                  padding: const EdgeInsets.all(ScribeSpacing.x2),
                  decoration: BoxDecoration(
                    color: ScribePalette.paper,
                    borderRadius: BorderRadius.circular(ScribeRadii.card),
                    border: Border.all(color: ScribePalette.border),
                  ),
                  child: SizedBox(
                    width: 196,
                    height: 196,
                    child: CustomPaint(
                      painter: QrMatrixPainter(session.qrMatrix),
                    ),
                  ),
                ),
              ),
              const SizedBox(height: ScribeSpacing.x3),
              _urlCopyTile(
                key: const ValueKey('wireless-copy-direct-url'),
                label: '局域网直链下载',
                url: session.url,
              ),
              const SizedBox(height: ScribeSpacing.x2),
              _urlCopyTile(
                key: const ValueKey('wireless-copy-opds-url'),
                label: 'OPDS 1.2 书库地址（KOReader / Readest / Foliate）',
                url: session.opdsUrl,
              ),
              if (_copiedLabel != null) ...<Widget>[
                const SizedBox(height: ScribeSpacing.x2),
                Text(
                  '已复制：$_copiedLabel',
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    color: ScribePalette.success,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
      actions: <Widget>[
        FilledButton.icon(
          key: const ValueKey('wireless-stop-share-button'),
          onPressed: () {
            widget.onStop?.call();
            Navigator.of(context).pop();
          },
          icon: const Icon(Icons.stop_circle_outlined, size: 18),
          label: const Text('停止共享并关闭'),
        ),
      ],
    );
  }

  Widget _urlCopyTile({
    required Key key,
    required String label,
    required String url,
  }) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x2),
      decoration: BoxDecoration(
        color: ScribePalette.canvas,
        borderRadius: BorderRadius.circular(ScribeRadii.chip),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Row(
        children: <Widget>[
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  label,
                  style: const TextStyle(
                    fontSize: ScribeType.micro,
                    color: ScribePalette.mutedInk,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const SizedBox(height: 2),
                SelectableText(
                  url,
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    fontFamily: 'monospace',
                  ),
                ),
              ],
            ),
          ),
          IconButton(
            key: key,
            tooltip: '复制$label',
            icon: const Icon(Icons.copy_outlined, size: 18),
            onPressed: () => _copy(label, url),
          ),
        ],
      ),
    );
  }
}
