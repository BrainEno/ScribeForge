import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../theme/scribe_theme.dart';

/// One book exposed inside the current LAN Wireless Library session (#319).
@immutable
class SharedBookEntry {
  const SharedBookEntry({
    required this.bookId,
    required this.title,
    this.author = '',
    this.format = 'EPUB',
    this.sizeBytes = 0,
  });

  final String bookId;
  final String title;
  final String author;
  final String format;
  final int sizeBytes;

  factory SharedBookEntry.fromMap(Map<Object?, Object?> map, int index) {
    final rawTitle = '${map['title'] ?? ''}'.trim();
    final rawFmt = '${map['format'] ?? map['media_type'] ?? 'EPUB'}'.trim();
    final fmt = rawFmt.contains('epub')
        ? 'EPUB'
        : rawFmt.contains('pdf')
        ? 'PDF'
        : rawFmt.contains('mobi')
        ? 'MOBI'
        : rawFmt.toUpperCase();
    return SharedBookEntry(
      bookId: '${map['book_id'] ?? index}',
      title: rawTitle.isEmpty ? '电子书 ${index + 1}' : rawTitle,
      author: '${map['author'] ?? ''}'.trim(),
      format: fmt.isEmpty ? 'EPUB' : fmt,
      sizeBytes: map['size_bytes'] is int ? map['size_bytes'] as int : 0,
    );
  }
}

/// One recorded transfer or authentication failure event (token-redacted).
@immutable
class TransferFailureEntry {
  const TransferFailureEntry({
    required this.timestamp,
    required this.reason,
    required this.statusCode,
    this.bookTitle = '',
    this.clientIp = '',
  });

  final String timestamp;
  final String reason;
  final int statusCode;
  final String bookTitle;
  final String clientIp;

  factory TransferFailureEntry.fromMap(Map<Object?, Object?> map) {
    return TransferFailureEntry(
      timestamp: '${map['timestamp'] ?? ''}',
      reason: '${map['reason'] ?? '传输失败'}',
      statusCode: map['status_code'] is int ? map['status_code'] as int : 0,
      bookTitle: '${map['book_title'] ?? ''}',
      clientIp: '${map['client_ip'] ?? ''}',
    );
  }
}

/// Parsed handshake & live status snapshot returned by `scribeforge share --json` (#319).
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
    this.status = 'listening',
    this.mode = 'single',
    this.interfaceName = 'lan',
    this.interfaceKind = 'lan',
    this.isLanReachable = true,
    this.isLoopback = false,
    this.ttlSeconds = 900,
    this.remainingSeconds = 900,
    this.downloadCount = 0,
    this.bytesTransferred = 0,
    this.activeConnections = 0,
    this.books = const <SharedBookEntry>[],
    this.recentFailures = const <TransferFailureEntry>[],
  });

  final String host;
  final int port;
  final String token;
  final String url;
  final String opdsUrl;
  final String expiresAt;
  final List<List<bool>> qrMatrix;
  final String bookTitle;
  final String status;
  final String mode;
  final String interfaceName;
  final String interfaceKind;
  final bool isLanReachable;
  final bool isLoopback;
  final int ttlSeconds;
  final int remainingSeconds;
  final int downloadCount;
  final int bytesTransferred;
  final int activeConnections;
  final List<SharedBookEntry> books;
  final List<TransferFailureEntry> recentFailures;

  String get modeLabel => switch (mode) {
    'multi' => '多本合集',
    'bookshelf' => '整架共享',
    _ => '单本分享',
  };

  String get redactedToken {
    if (token.length <= 6) return '***';
    return '${token.substring(0, 3)}…${token.substring(token.length - 3)}';
  }

  String get formattedBytes => formatByteSize(bytesTransferred);

  String get formattedRemainingTtl {
    final secs = remainingSeconds < 0 ? 0 : remainingSeconds;
    final mins = secs ~/ 60;
    final rem = secs % 60;
    if (mins <= 0) return '$rem 秒';
    return '$mins 分 ${rem.toString().padLeft(2, '0')} 秒';
  }

  factory WirelessShareSession.fromJsonText(String rawJson) {
    final Object? decoded;
    try {
      decoded = jsonDecode(rawJson);
    } on FormatException {
      throw const FormatException('无法解析无线传书握手 JSON');
    }
    if (decoded is! Map) {
      throw const FormatException('Invalid wireless share handshake payload');
    }
    final url = '${decoded['url'] ?? ''}'.trim();
    final port = decoded['port'] is int ? decoded['port'] as int : 0;
    if (url.isEmpty || port <= 0) {
      throw const FormatException('无线传书握手缺少有效的 URL 或端口');
    }

    final rawMatrix = decoded['qr_matrix'];
    final matrix = <List<bool>>[];
    if (rawMatrix is List) {
      for (final row in rawMatrix) {
        if (row is List) {
          matrix.add(row.map((cell) => cell == true).toList(growable: false));
        } else {
          throw const FormatException('二维码矩阵格式损坏');
        }
      }
    }
    if (matrix.isNotEmpty) {
      final expectedDim = matrix.length;
      for (final row in matrix) {
        if (row.length != expectedDim) {
          throw const FormatException('二维码矩阵非正方形');
        }
      }
    }

    final bookEntries = <SharedBookEntry>[];
    final rawBooks = decoded['books'];
    if (rawBooks is List) {
      for (var i = 0; i < rawBooks.length; i++) {
        final item = rawBooks[i];
        if (item is Map) {
          bookEntries.add(SharedBookEntry.fromMap(item, i));
        }
      }
    }
    final title = bookEntries.isNotEmpty ? bookEntries.first.title : '电子书';

    final failures = <TransferFailureEntry>[];
    final rawFailures = decoded['recent_failures'];
    if (rawFailures is List) {
      for (final item in rawFailures) {
        if (item is Map) {
          failures.add(TransferFailureEntry.fromMap(item));
        }
      }
    }

    final host = '${decoded['host'] ?? ''}'.trim();
    final isLoopback = decoded['is_loopback'] is bool
        ? decoded['is_loopback'] as bool
        : (host == '127.0.0.1' || host == '::1' || host == 'localhost');
    final isLanReachable = decoded['is_lan_reachable'] is bool
        ? decoded['is_lan_reachable'] as bool
        : !isLoopback;

    return WirelessShareSession(
      host: host,
      port: port,
      token: '${decoded['token'] ?? ''}',
      url: url,
      opdsUrl: '${decoded['opds_url'] ?? ''}',
      expiresAt: '${decoded['expires_at'] ?? ''}',
      qrMatrix: matrix,
      bookTitle: title,
      status: '${decoded['status'] ?? 'listening'}',
      mode:
          '${decoded['mode'] ?? (bookEntries.length > 1 ? 'multi' : 'single')}',
      interfaceName: '${decoded['interface_name'] ?? 'lan'}',
      interfaceKind: '${decoded['interface_kind'] ?? 'lan'}',
      isLanReachable: isLanReachable,
      isLoopback: isLoopback,
      ttlSeconds: decoded['ttl_seconds'] is int
          ? decoded['ttl_seconds'] as int
          : 900,
      remainingSeconds: decoded['remaining_seconds'] is int
          ? decoded['remaining_seconds'] as int
          : (decoded['ttl_seconds'] is int
                ? decoded['ttl_seconds'] as int
                : 900),
      downloadCount: decoded['download_count'] is int
          ? decoded['download_count'] as int
          : 0,
      bytesTransferred: decoded['bytes_transferred'] is int
          ? decoded['bytes_transferred'] as int
          : 0,
      activeConnections: decoded['active_connections'] is int
          ? decoded['active_connections'] as int
          : 0,
      books: bookEntries,
      recentFailures: failures,
    );
  }
}

/// Human-readable byte size formatter used in the transfer center.
String formatByteSize(int bytes) {
  if (bytes < 1024) return '$bytes B';
  if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KB';
  return '${(bytes / (1024 * 1024)).toStringAsFixed(2)} MB';
}

/// Crisp, dependency-free QR code renderer driven directly by the backend
/// ISO/IEC 18004 boolean matrix with an enforced 4-module quiet zone.
class QrMatrixPainter extends CustomPainter {
  const QrMatrixPainter(this.matrix, {this.quietZone = 4});

  final List<List<bool>> matrix;
  final int quietZone;

  @override
  void paint(Canvas canvas, Size size) {
    final bgPaint = Paint()
      ..color = ScribePalette.paper
      ..isAntiAlias = false;
    canvas.drawRect(Offset.zero & size, bgPaint);
    if (matrix.isEmpty) return;

    final effectiveQuiet = quietZone < 4 ? 4 : quietZone;
    final dim = matrix.length;
    final total = dim + effectiveQuiet * 2;
    final side = size.shortestSide;
    final rawCell = side / total;
    final cell = rawCell >= 2.0 ? rawCell.floorToDouble() : rawCell;
    final renderedSide = cell * total;
    final offsetX = ((size.width - renderedSide) / 2).floorToDouble();
    final offsetY = ((size.height - renderedSide) / 2).floorToDouble();

    final fgPaint = Paint()
      ..color = ScribePalette.ink
      ..isAntiAlias = false;

    for (var r = 0; r < dim; r++) {
      final row = matrix[r];
      for (var c = 0; c < row.length; c++) {
        if (row[c]) {
          canvas.drawRect(
            Rect.fromLTWH(
              offsetX + (c + effectiveQuiet) * cell,
              offsetY + (r + effectiveQuiet) * cell,
              cell,
              cell,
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

/// Wireless Library & Transfer Management Center dialog (#319).
class WirelessTransferDialog extends StatefulWidget {
  const WirelessTransferDialog({
    super.key,
    required this.session,
    this.onStop,
    this.onExtendTtl,
    this.onRotateToken,
    this.onRefreshStatus,
  });

  final WirelessShareSession session;
  final VoidCallback? onStop;
  final Future<WirelessShareSession?> Function()? onExtendTtl;
  final Future<WirelessShareSession?> Function()? onRotateToken;
  final Future<WirelessShareSession?> Function()? onRefreshStatus;

  @override
  State<WirelessTransferDialog> createState() => _WirelessTransferDialogState();
}

class _WirelessTransferDialogState extends State<WirelessTransferDialog> {
  late WirelessShareSession _session;
  String? _feedbackMessage;
  bool _actionBusy = false;

  @override
  void initState() {
    super.initState();
    _session = widget.session;
  }

  Future<void> _copy(String label, String text) async {
    await Clipboard.setData(ClipboardData(text: text));
    if (!mounted) return;
    setState(() => _feedbackMessage = '已复制：$label');
  }

  Future<void> _runAction(
    Future<WirelessShareSession?> Function()? action,
    String successMessage,
  ) async {
    if (action == null || _actionBusy) return;
    setState(() => _actionBusy = true);
    try {
      final updated = await action();
      if (!mounted) return;
      setState(() {
        if (updated != null) {
          _session = updated;
        }
        _feedbackMessage = successMessage;
      });
    } on Object catch (err) {
      if (!mounted) return;
      setState(() => _feedbackMessage = '操作失败：$err');
    } finally {
      if (mounted) {
        setState(() => _actionBusy = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = _session;
    final headerTitle = s.books.length > 1
        ? '局域网无线书库 · ${s.books.length} 册（${s.modeLabel}）'
        : '局域网无线传书 · ${s.bookTitle}';

    return AlertDialog(
      key: const ValueKey('wireless-transfer-dialog'),
      title: Row(
        children: <Widget>[
          Icon(
            s.isLanReachable
                ? Icons.wifi_tethering
                : Icons.warning_amber_rounded,
            color: s.isLanReachable
                ? ScribePalette.forest
                : ScribePalette.amber,
          ),
          const SizedBox(width: ScribeSpacing.x2),
          Expanded(child: Text(headerTitle, overflow: TextOverflow.ellipsis)),
          _statusChip(
            label: s.isLanReachable ? '共享运行中' : '仅本机测试',
            foreground: s.isLanReachable
                ? ScribePalette.success
                : ScribePalette.amber,
            background: s.isLanReachable
                ? ScribePalette.successSurface
                : ScribePalette.amberSurface,
          ),
        ],
      ),
      content: SizedBox(
        width: ScribeBreakpoints.narrowDialogMaxWidth,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              Text(
                '手机、iPad 或墨水屏阅读器连接同一 Wi-Fi 后扫码即可浏览并流式下载，全程离线不经过任何云端服务器。',
                style: Theme.of(context).textTheme.bodySmall,
              ),
              const SizedBox(height: ScribeSpacing.x3),
              if (!s.isLanReachable || s.isLoopback) ...<Widget>[
                Container(
                  key: const ValueKey('wireless-loopback-warning'),
                  padding: const EdgeInsets.all(ScribeSpacing.x3),
                  decoration: BoxDecoration(
                    color: ScribePalette.amberSurface,
                    borderRadius: BorderRadius.circular(ScribeRadii.control),
                    border: Border.all(color: ScribePalette.amber),
                  ),
                  child: const Text(
                    '当前仅检测到本机回环地址（127.0.0.1），手机无法直接扫码访问。请确认电脑已连接 Wi-Fi 或有线局域网，并在启动前关闭仅限 VPN 的虚拟网卡冲突。',
                    style: TextStyle(
                      fontSize: ScribeType.caption,
                      color: ScribePalette.amber,
                    ),
                  ),
                ),
                const SizedBox(height: ScribeSpacing.x3),
              ],
              _metricsRow(s),
              const SizedBox(height: ScribeSpacing.x3),
              Center(
                child: Container(
                  key: const ValueKey('wireless-transfer-qr-box'),
                  padding: const EdgeInsets.all(ScribeSpacing.x3),
                  decoration: BoxDecoration(
                    color: ScribePalette.paper,
                    borderRadius: BorderRadius.circular(ScribeRadii.card),
                    border: Border.all(color: ScribePalette.border),
                  ),
                  child: SizedBox(
                    width: 224,
                    height: 224,
                    child: CustomPaint(
                      painter: QrMatrixPainter(s.qrMatrix, quietZone: 4),
                    ),
                  ),
                ),
              ),
              const SizedBox(height: ScribeSpacing.x3),
              _metadataStrip(s),
              const SizedBox(height: ScribeSpacing.x3),
              _urlCopyTile(
                key: const ValueKey('wireless-copy-direct-url'),
                label: '局域网书库与下载入口',
                url: s.url,
              ),
              const SizedBox(height: ScribeSpacing.x2),
              _urlCopyTile(
                key: const ValueKey('wireless-copy-opds-url'),
                label: 'OPDS 1.2 书库地址（支持 KOReader / Readest / Calibre 等阅读器）',
                url: s.opdsUrl,
              ),
              if (s.books.isNotEmpty) ...<Widget>[
                const SizedBox(height: ScribeSpacing.x3),
                _sharedBooksSection(s.books),
              ],
              if (s.recentFailures.isNotEmpty) ...<Widget>[
                const SizedBox(height: ScribeSpacing.x3),
                _failuresSection(s.recentFailures),
              ],
              const SizedBox(height: ScribeSpacing.x3),
              _diagnosticsCard(),
              if (_feedbackMessage != null) ...<Widget>[
                const SizedBox(height: ScribeSpacing.x2),
                Text(
                  _feedbackMessage!,
                  key: const ValueKey('wireless-feedback-banner'),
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
        if (widget.onExtendTtl != null)
          OutlinedButton.icon(
            key: const ValueKey('wireless-extend-ttl-button'),
            onPressed: _actionBusy
                ? null
                : () => _runAction(widget.onExtendTtl, '已延长共享有效期'),
            icon: const Icon(Icons.more_time, size: 18),
            label: const Text('延长共享时间'),
          ),
        if (widget.onRotateToken != null)
          OutlinedButton.icon(
            key: const ValueKey('wireless-rotate-token-button'),
            onPressed: _actionBusy
                ? null
                : () => _runAction(
                    widget.onRotateToken,
                    '已刷新安全令牌并重新生成二维码（旧链接已失效）',
                  ),
            icon: const Icon(Icons.refresh, size: 18),
            label: const Text('刷新令牌与二维码'),
          ),
        if (widget.onRefreshStatus != null)
          TextButton.icon(
            key: const ValueKey('wireless-refresh-status-button'),
            onPressed: _actionBusy
                ? null
                : () => _runAction(widget.onRefreshStatus, '已刷新传输状态'),
            icon: const Icon(Icons.sync, size: 18),
            label: const Text('刷新状态'),
          ),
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

  Widget _statusChip({
    required String label,
    required Color foreground,
    required Color background,
  }) {
    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: ScribeSpacing.x2,
        vertical: ScribeSpacing.x1,
      ),
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(ScribeRadii.chip),
      ),
      child: Text(
        label,
        style: TextStyle(
          fontSize: ScribeType.micro,
          color: foreground,
          fontWeight: FontWeight.w600,
        ),
      ),
    );
  }

  Widget _metricsRow(WirelessShareSession s) {
    return Wrap(
      spacing: ScribeSpacing.x2,
      runSpacing: ScribeSpacing.x2,
      children: <Widget>[
        _metricTile('共享模式', s.modeLabel),
        _metricTile('剩余时间', s.formattedRemainingTtl),
        _metricTile('已下载次数', '${s.downloadCount} 次'),
        _metricTile('已传输流量', s.formattedBytes),
        _metricTile('当前连接', '${s.activeConnections}'),
      ],
    );
  }

  Widget _metricTile(String label, String value) {
    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: ScribeSpacing.x25,
        vertical: ScribeSpacing.x15,
      ),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceRaised,
        borderRadius: BorderRadius.circular(ScribeRadii.chip),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Text(
            label,
            style: const TextStyle(
              fontSize: ScribeType.micro,
              color: ScribePalette.mutedInk,
            ),
          ),
          Text(
            value,
            style: const TextStyle(
              fontSize: ScribeType.caption,
              color: ScribePalette.ink,
              fontWeight: FontWeight.w600,
            ),
          ),
        ],
      ),
    );
  }

  Widget _metadataStrip(WirelessShareSession s) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x2),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceMuted,
        borderRadius: BorderRadius.circular(ScribeRadii.chip),
      ),
      child: Text(
        '监听地址：${s.host}:${s.port}（网卡 ${s.interfaceName}） · 会话令牌：${s.redactedToken}',
        style: const TextStyle(
          fontSize: ScribeType.micro,
          color: ScribePalette.neutralInk,
          fontFamily: 'monospace',
        ),
      ),
    );
  }

  Widget _sharedBooksSection(List<SharedBookEntry> books) {
    return Container(
      key: const ValueKey('wireless-shared-books-list'),
      padding: const EdgeInsets.all(ScribeSpacing.x25),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceRaised,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            '当前授权共享范围（${books.length} 册）',
            style: const TextStyle(
              fontSize: ScribeType.caption,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x15),
          for (final book in books.take(6))
            Padding(
              padding: const EdgeInsets.only(bottom: ScribeSpacing.x1),
              child: Row(
                children: <Widget>[
                  Expanded(
                    child: Text(
                      book.author.isEmpty
                          ? book.title
                          : '${book.title} · ${book.author}',
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: ScribeType.caption,
                        color: ScribePalette.ink,
                      ),
                    ),
                  ),
                  const SizedBox(width: ScribeSpacing.x2),
                  Text(
                    book.sizeBytes > 0
                        ? '${book.format} · ${formatByteSize(book.sizeBytes)}'
                        : book.format,
                    style: const TextStyle(
                      fontSize: ScribeType.micro,
                      color: ScribePalette.mutedInk,
                    ),
                  ),
                ],
              ),
            ),
          if (books.length > 6)
            Text(
              '以及其余 ${books.length - 6} 册授权书籍（手机端可搜索浏览）',
              style: const TextStyle(
                fontSize: ScribeType.micro,
                color: ScribePalette.mutedInk,
              ),
            ),
        ],
      ),
    );
  }

  Widget _failuresSection(List<TransferFailureEntry> failures) {
    return Container(
      key: const ValueKey('wireless-failures-log'),
      padding: const EdgeInsets.all(ScribeSpacing.x25),
      decoration: BoxDecoration(
        color: ScribePalette.amberSurface,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        border: Border.all(color: ScribePalette.amber),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            '最近异常与拦截记录（${failures.length}）',
            style: const TextStyle(
              fontSize: ScribeType.caption,
              fontWeight: FontWeight.w600,
              color: ScribePalette.amber,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x1),
          for (final item in failures.take(4))
            Text(
              '[${item.statusCode}] ${item.reason}${item.bookTitle.isNotEmpty ? '（${item.bookTitle}）' : ''}',
              style: const TextStyle(
                fontSize: ScribeType.micro,
                color: ScribePalette.amber,
              ),
            ),
        ],
      ),
    );
  }

  Widget _diagnosticsCard() {
    return Container(
      key: const ValueKey('wireless-network-diagnostics'),
      padding: const EdgeInsets.all(ScribeSpacing.x25),
      decoration: BoxDecoration(
        color: ScribePalette.infoSurface,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        border: Border.all(color: ScribePalette.border),
      ),
      child: const Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            '连接排查建议（局域网无法访问时）',
            style: TextStyle(
              fontSize: ScribeType.caption,
              fontWeight: FontWeight.w600,
              color: ScribePalette.info,
            ),
          ),
          SizedBox(height: ScribeSpacing.x1),
          Text(
            '1. 确认手机与电脑处于同一局域网 Wi-Fi，且路由器未开启「AP 隔离 / 访客网络」。\n'
            '2. Windows 用户请允许「专用网络」防火墙放行 ScribeForge 本地端口。\n'
            '3. 若电脑开启了代理或 VPN 虚拟网卡，请确认上方监听地址为真实局域网 IP（如 192.168.x.x）。',
            style: TextStyle(
              fontSize: ScribeType.micro,
              color: ScribePalette.neutralInk,
            ),
          ),
        ],
      ),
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
                const SizedBox(height: ScribeSpacing.x05),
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
