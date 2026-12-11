import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

import '../network/api_models.dart';

class CallHistoryEntry {
  final String callId;
  final String bridgeId;
  final String? workspace;
  final CallStatus status;
  final DateTime timestamp;
  final int? durationSeconds;

  const CallHistoryEntry({
    required this.callId,
    required this.bridgeId,
    this.workspace,
    required this.status,
    required this.timestamp,
    this.durationSeconds,
  });

  factory CallHistoryEntry.fromJson(Map<String, dynamic> json) {
    return CallHistoryEntry(
      callId: json['call_id'] as String,
      bridgeId: (json['bridge_id'] ?? 'win-pc-primary').toString(),
      workspace: json['workspace'] as String?,
      status: CallStatus.fromString(json['status'] as String?),
      timestamp: DateTime.parse(json['timestamp'] as String),
      durationSeconds: (json['duration_seconds'] as num?)?.toInt(),
    );
  }

  Map<String, dynamic> toJson() => {
        'call_id': callId,
        'bridge_id': bridgeId,
        'workspace': workspace,
        'status': status.name,
        'timestamp': timestamp.toUtc().toIso8601String(),
        'duration_seconds': durationSeconds,
      };
}

class CallHistoryStore {
  static const _storageKey = 'rp_call_history_v1';
  static const _maxEntries = 100;

  Future<List<CallHistoryEntry>> load() async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getStringList(_storageKey) ?? const [];
    final entries = <CallHistoryEntry>[];
    for (final item in raw) {
      try {
        final decoded = jsonDecode(item) as Map<String, dynamic>;
        entries.add(CallHistoryEntry.fromJson(decoded));
      } catch (_) {}
    }
    entries.sort((a, b) => b.timestamp.compareTo(a.timestamp));
    return entries;
  }

  Future<void> upsert(CallHistoryEntry entry) async {
    final prefs = await SharedPreferences.getInstance();
    final existing = await load();
    existing.removeWhere((e) => e.callId == entry.callId);
    existing.insert(0, entry);
    if (existing.length > _maxEntries) {
      existing.removeRange(_maxEntries, existing.length);
    }
    await prefs.setStringList(
      _storageKey,
      existing.map((e) => jsonEncode(e.toJson())).toList(),
    );
  }

  Future<void> clear() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_storageKey);
  }
}
