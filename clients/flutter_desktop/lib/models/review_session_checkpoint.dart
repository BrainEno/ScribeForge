import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';

import 'batch_review_session.dart';

/// One persisted bookmark attached to a review item inside a large book.
@immutable
class PersistedBookmark {
  const PersistedBookmark({
    required this.itemKey,
    required this.pageNumber,
    required this.note,
    required this.createdAtIso,
  });

  final String itemKey;
  final int pageNumber;
  final String note;
  final String createdAtIso;

  Map<String, dynamic> toJson() => <String, dynamic>{
    'item_key': itemKey,
    'page_number': pageNumber,
    'note': note,
    'created_at': createdAtIso,
  };

  factory PersistedBookmark.fromJson(Map<String, dynamic> json) {
    return PersistedBookmark(
      itemKey: (json['item_key'] as String?) ?? '',
      pageNumber: (json['page_number'] as num?)?.toInt() ?? 1,
      note: (json['note'] as String?) ?? '',
      createdAtIso: (json['created_at'] as String?) ?? '',
    );
  }
}

/// Serializable checkpoint for resuming 300–600 page proofreading sessions
/// without losing current page position, active filter, or bookmarked items.
@immutable
class ReviewSessionCheckpoint {
  const ReviewSessionCheckpoint({
    required this.projectId,
    this.schemaVersion = 1,
    this.lastPageNumber = 1,
    this.lastItemKey,
    this.activePreset = BatchTriagePreset.all,
    this.unresolvedOnly = false,
    this.totalReviewedLifetime = 0,
    this.bookmarks = const <PersistedBookmark>[],
    this.updatedAtIso = '',
  });

  final String projectId;
  final int schemaVersion;
  final int lastPageNumber;
  final String? lastItemKey;
  final BatchTriagePreset activePreset;
  final bool unresolvedOnly;
  final int totalReviewedLifetime;
  final List<PersistedBookmark> bookmarks;
  final String updatedAtIso;

  ReviewSessionCheckpoint copyWith({
    int? lastPageNumber,
    String? lastItemKey,
    bool clearLastItemKey = false,
    BatchTriagePreset? activePreset,
    bool? unresolvedOnly,
    int? totalReviewedLifetime,
    List<PersistedBookmark>? bookmarks,
    String? updatedAtIso,
  }) {
    return ReviewSessionCheckpoint(
      projectId: projectId,
      schemaVersion: schemaVersion,
      lastPageNumber: lastPageNumber ?? this.lastPageNumber,
      lastItemKey: clearLastItemKey ? null : (lastItemKey ?? this.lastItemKey),
      activePreset: activePreset ?? this.activePreset,
      unresolvedOnly: unresolvedOnly ?? this.unresolvedOnly,
      totalReviewedLifetime:
          totalReviewedLifetime ?? this.totalReviewedLifetime,
      bookmarks: bookmarks ?? this.bookmarks,
      updatedAtIso: updatedAtIso ?? this.updatedAtIso,
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
    'schema_version': schemaVersion,
    'project_id': projectId,
    'last_page_number': lastPageNumber,
    'last_item_key': lastItemKey,
    'active_preset': activePreset.name,
    'unresolved_only': unresolvedOnly,
    'total_reviewed_lifetime': totalReviewedLifetime,
    'bookmarks': bookmarks.map((b) => b.toJson()).toList(growable: false),
    'updated_at': updatedAtIso,
  };

  factory ReviewSessionCheckpoint.fromJson(Map<String, dynamic> json) {
    final rawPreset = json['active_preset'] as String?;
    final preset = BatchTriagePreset.values.firstWhere(
      (p) => p.name == rawPreset,
      orElse: () => BatchTriagePreset.all,
    );
    final rawBookmarks = json['bookmarks'];
    final bookmarkList = rawBookmarks is List
        ? rawBookmarks
              .whereType<Map>()
              .map(
                (entry) => PersistedBookmark.fromJson(
                  entry.map((k, v) => MapEntry(k.toString(), v)),
                ),
              )
              .where((b) => b.itemKey.isNotEmpty)
              .toList(growable: false)
        : const <PersistedBookmark>[];
    return ReviewSessionCheckpoint(
      projectId: (json['project_id'] as String?) ?? '',
      schemaVersion: (json['schema_version'] as num?)?.toInt() ?? 1,
      lastPageNumber: (json['last_page_number'] as num?)?.toInt() ?? 1,
      lastItemKey: json['last_item_key'] as String?,
      activePreset: preset,
      unresolvedOnly: (json['unresolved_only'] as bool?) ?? false,
      totalReviewedLifetime:
          (json['total_reviewed_lifetime'] as num?)?.toInt() ?? 0,
      bookmarks: bookmarkList,
      updatedAtIso: (json['updated_at'] as String?) ?? '',
    );
  }
}

/// Atomic JSON file store for [ReviewSessionCheckpoint] records.
class ReviewCheckpointStore {
  const ReviewCheckpointStore({required this.directory});

  final Directory directory;

  File _fileFor(String projectId) {
    final safeId = projectId.replaceAll(RegExp(r'[^a-zA-Z0-9_\-]'), '_');
    return File(
      '${directory.path}${Platform.pathSeparator}checkpoint_$safeId.json',
    );
  }

  /// Load a saved checkpoint, or return `null` if absent or unreadable.
  Future<ReviewSessionCheckpoint?> load(String projectId) async {
    final file = _fileFor(projectId);
    if (!await file.exists()) return null;
    try {
      final raw = await file.readAsString(encoding: utf8);
      final decoded = jsonDecode(raw);
      if (decoded is Map<String, dynamic>) {
        return ReviewSessionCheckpoint.fromJson(decoded);
      }
      if (decoded is Map) {
        return ReviewSessionCheckpoint.fromJson(
          decoded.map((k, v) => MapEntry(k.toString(), v)),
        );
      }
    } catch (_) {
      return null;
    }
    return null;
  }

  /// Atomically save [checkpoint] as UTF-8 JSON via temp-file rename.
  Future<File> save(ReviewSessionCheckpoint checkpoint) async {
    if (!await directory.exists()) {
      await directory.create(recursive: true);
    }
    final target = _fileFor(checkpoint.projectId);
    final tmp = File('${target.path}.tmp');
    final encoded = const JsonEncoder.withIndent('  ')
        .convert(checkpoint.toJson());
    await tmp.writeAsString(encoded, encoding: utf8, flush: true);
    if (await target.exists()) {
      await target.delete();
    }
    return tmp.rename(target.path);
  }
}
