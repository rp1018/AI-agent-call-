enum CallStatus {
  ringing,
  answered,
  connecting,
  active,
  rejected,
  expired,
  ended,
  failed,
  unknown;

  static CallStatus fromString(String? raw) {
    switch (raw?.toLowerCase()) {
      case 'ringing':
        return CallStatus.ringing;
      case 'answered':
        return CallStatus.answered;
      case 'connecting':
        return CallStatus.connecting;
      case 'active':
        return CallStatus.active;
      case 'rejected':
        return CallStatus.rejected;
      case 'expired':
        return CallStatus.expired;
      case 'ended':
        return CallStatus.ended;
      case 'failed':
        return CallStatus.failed;
      default:
        return CallStatus.unknown;
    }
  }
}

class IncomingCallPayload {
  final String callId;
  final String roomName;
  final String bridgeId;
  final String callerName;
  final String? reason;
  final String? workspace;
  final DateTime createdAt;
  final DateTime expiresAt;

  const IncomingCallPayload({
    required this.callId,
    required this.roomName,
    required this.bridgeId,
    required this.callerName,
    this.reason,
    this.workspace,
    required this.createdAt,
    required this.expiresAt,
  });

  bool get isExpired => DateTime.now().toUtc().isAfter(expiresAt.toUtc());

  static IncomingCallPayload? tryFromMap(Map<String, dynamic> map) {
    final callId = map['call_id']?.toString() ?? '';
    final roomName = map['room_name']?.toString() ?? '';
    if (callId.isEmpty || roomName.isEmpty) return null;

    final now = DateTime.now().toUtc();
    final created =
        DateTime.tryParse(map['created_at']?.toString() ?? '') ?? now;
    final expires =
        DateTime.tryParse(map['expires_at']?.toString() ?? '') ??
        created.add(const Duration(seconds: 45));

    return IncomingCallPayload(
      callId: callId,
      roomName: roomName,
      bridgeId: map['bridge_id']?.toString() ?? 'win-pc-primary',
      callerName: map['caller_name']?.toString() ?? 'Antigravity',
      reason: map['reason']?.toString(),
      workspace: map['workspace']?.toString(),
      createdAt: created,
      expiresAt: expires,
    );
  }

  Map<String, dynamic> toJson() => {
    'type': 'incoming_call',
    'call_id': callId,
    'room_name': roomName,
    'bridge_id': bridgeId,
    'caller_name': callerName,
    'reason': reason,
    'workspace': workspace,
    'created_at': createdAt.toUtc().toIso8601String(),
    'expires_at': expiresAt.toUtc().toIso8601String(),
  };
}

enum ApprovalStatus {
  pending,
  approved,
  rejected,
  expired,
  cancelled;

  static ApprovalStatus fromString(String? raw) {
    switch (raw?.toLowerCase()) {
      case 'pending':
        return ApprovalStatus.pending;
      case 'approved':
        return ApprovalStatus.approved;
      case 'rejected':
        return ApprovalStatus.rejected;
      case 'expired':
        return ApprovalStatus.expired;
      case 'cancelled':
        return ApprovalStatus.cancelled;
      default:
        return ApprovalStatus.pending;
    }
  }
}

enum AgentVoiceState {
  idle,
  listening,
  thinking,
  speaking;

  static AgentVoiceState fromRaw(String? raw) {
    final normalized = (raw ?? '').toLowerCase();
    if (normalized.contains('listen')) return AgentVoiceState.listening;
    if (normalized.contains('think')) return AgentVoiceState.thinking;
    if (normalized.contains('speak')) return AgentVoiceState.speaking;
    return AgentVoiceState.idle;
  }
}

class HealthResponse {
  final String status;
  final bool bridgeOnline;
  final bool antigravityReady;
  final String connectionState;
  final String? statusDetail;
  final int activeCalls;

  const HealthResponse({
    required this.status,
    required this.bridgeOnline,
    required this.antigravityReady,
    this.connectionState = 'disconnected',
    this.statusDetail,
    required this.activeCalls,
  });

  factory HealthResponse.fromJson(Map<String, dynamic> json) {
    return HealthResponse(
      status: (json['status'] ?? 'unknown').toString(),
      bridgeOnline: json['bridge_online'] == true,
      antigravityReady: json['antigravity_ready'] == true,
      connectionState: (json['connection_state'] ?? 'disconnected').toString(),
      statusDetail: json['status_detail']?.toString(),
      activeCalls: (json['active_calls'] as num?)?.toInt() ?? 0,
    );
  }
}

class DeviceRecord {
  final String deviceId;
  final String userId;
  final String platform;
  final String deviceName;
  final String appVersion;
  final DateTime registeredAt;

  const DeviceRecord({
    required this.deviceId,
    required this.userId,
    required this.platform,
    required this.deviceName,
    required this.appVersion,
    required this.registeredAt,
  });

  factory DeviceRecord.fromJson(Map<String, dynamic> json) {
    return DeviceRecord(
      deviceId: json['device_id'] as String,
      userId: json['user_id'] as String,
      platform: (json['platform'] ?? 'android').toString(),
      deviceName: (json['device_name'] ?? 'Android').toString(),
      appVersion: (json['app_version'] ?? '1.0.0').toString(),
      registeredAt: DateTime.parse(json['registered_at'] as String),
    );
  }
}

class BridgeStatusRecord {
  final String bridgeId;
  final bool online;
  final bool antigravityReady;
  final String connectionState;
  final String? statusDetail;
  final List<String> allowedWorkspaces;
  final String? defaultWorkspace;
  final DateTime? lastHeartbeat;

  const BridgeStatusRecord({
    required this.bridgeId,
    required this.online,
    required this.antigravityReady,
    this.connectionState = 'disconnected',
    this.statusDetail,
    this.allowedWorkspaces = const [],
    this.defaultWorkspace,
    this.lastHeartbeat,
  });

  factory BridgeStatusRecord.fromJson(Map<String, dynamic> json) {
    return BridgeStatusRecord(
      bridgeId: json['bridge_id'] as String,
      online: json['online'] == true,
      antigravityReady: json['antigravity_ready'] == true,
      connectionState: (json['connection_state'] ?? 'disconnected').toString(),
      statusDetail: json['status_detail']?.toString(),
      allowedWorkspaces: (json['allowed_workspaces'] as List<dynamic>? ?? [])
          .map((e) => e.toString())
          .toList(),
      defaultWorkspace: json['default_workspace'] as String?,
      lastHeartbeat: json['last_heartbeat'] != null
          ? DateTime.tryParse(json['last_heartbeat'].toString())
          : null,
    );
  }
}

class CallSession {
  final String callId;
  final String userId;
  final String deviceId;
  final String bridgeId;
  final String roomName;
  final String? workspace;
  final CallStatus status;
  final String? acpSessionId;
  final DateTime createdAt;
  final DateTime? endedAt;
  final String? endReason;

  const CallSession({
    required this.callId,
    required this.userId,
    required this.deviceId,
    required this.bridgeId,
    required this.roomName,
    this.workspace,
    required this.status,
    this.acpSessionId,
    required this.createdAt,
    this.endedAt,
    this.endReason,
  });

  factory CallSession.fromJson(Map<String, dynamic> json) {
    return CallSession(
      callId: json['call_id'] as String,
      userId: json['user_id'] as String,
      deviceId: json['device_id'] as String,
      bridgeId: json['bridge_id'] as String,
      roomName: json['room_name'] as String,
      workspace: json['workspace'] as String?,
      status: CallStatus.fromString(json['status'] as String?),
      acpSessionId: json['acp_session_id'] as String?,
      createdAt: DateTime.parse(json['created_at'] as String),
      endedAt: json['ended_at'] != null
          ? DateTime.tryParse(json['ended_at'].toString())
          : null,
      endReason: json['end_reason'] as String?,
    );
  }
}

class JoinCallResponse {
  final String callId;
  final String roomName;
  final String livekitUrl;
  final String accessToken;
  final String participantIdentity;
  final bool bridgeOnline;

  const JoinCallResponse({
    required this.callId,
    required this.roomName,
    required this.livekitUrl,
    required this.accessToken,
    required this.participantIdentity,
    required this.bridgeOnline,
  });

  factory JoinCallResponse.fromJson(Map<String, dynamic> json) {
    return JoinCallResponse(
      callId: json['call_id'] as String,
      roomName: json['room_name'] as String,
      livekitUrl: json['livekit_url'] as String,
      accessToken: json['access_token'] as String,
      participantIdentity: json['participant_identity'] as String,
      bridgeOnline: json['bridge_online'] == true,
    );
  }
}

class ApprovalOption {
  final String optionId;
  final String name;
  final String kind;

  const ApprovalOption({
    required this.optionId,
    required this.name,
    required this.kind,
  });

  factory ApprovalOption.fromJson(Map<String, dynamic> json) {
    return ApprovalOption(
      optionId: (json['option_id'] ?? json['optionId'] ?? '').toString(),
      name: (json['name'] ?? '').toString(),
      kind: (json['kind'] ?? '').toString(),
    );
  }
}

class ApprovalRequestRecord {
  final String approvalId;
  final String callId;
  final String bridgeId;
  final String toolName;
  final String title;
  final String kind;
  final String source;
  final String? workspace;
  final String? commandOrPath;
  final String explanation;
  final String riskLevel;
  final bool requiresConfirmation;
  final List<String> locations;
  final Map<String, dynamic> rawInput;
  final List<ApprovalOption> options;
  final ApprovalStatus status;
  final String? selectedOptionId;
  final DateTime createdAt;
  final DateTime expiresAt;

  const ApprovalRequestRecord({
    required this.approvalId,
    required this.callId,
    required this.bridgeId,
    required this.toolName,
    required this.title,
    required this.kind,
    this.source = 'call',
    this.workspace,
    this.commandOrPath,
    this.explanation = '',
    this.riskLevel = 'medium',
    this.requiresConfirmation = false,
    this.locations = const [],
    this.rawInput = const {},
    this.options = const [],
    this.status = ApprovalStatus.pending,
    this.selectedOptionId,
    required this.createdAt,
    required this.expiresAt,
  });

  factory ApprovalRequestRecord.fromJson(Map<String, dynamic> json) {
    final now = DateTime.now().toUtc();
    return ApprovalRequestRecord(
      approvalId: json['approval_id'] as String,
      callId: (json['call_id'] ?? '').toString(),
      bridgeId: (json['bridge_id'] ?? '').toString(),
      toolName: (json['tool_name'] ?? '').toString(),
      title: (json['title'] ?? 'Tool Permission').toString(),
      kind: (json['kind'] ?? 'tool').toString(),
      source: (json['source'] ?? 'call').toString(),
      workspace: json['workspace']?.toString(),
      commandOrPath: json['command_or_path']?.toString(),
      explanation: (json['explanation'] ?? '').toString(),
      riskLevel: (json['risk_level'] ?? 'medium').toString(),
      requiresConfirmation: json['requires_confirmation'] == true,
      locations: (json['locations'] as List<dynamic>? ?? [])
          .map((e) => e.toString())
          .toList(),
      rawInput: (json['raw_input'] as Map<String, dynamic>?) ?? const {},
      options: (json['options'] as List<dynamic>? ?? [])
          .whereType<Map<String, dynamic>>()
          .map(ApprovalOption.fromJson)
          .toList(),
      status: ApprovalStatus.fromString(json['status'] as String?),
      selectedOptionId: json['selected_option_id'] as String?,
      createdAt: json['created_at'] != null
          ? DateTime.parse(json['created_at'] as String)
          : now,
      expiresAt: json['expires_at'] != null
          ? DateTime.parse(json['expires_at'] as String)
          : now.add(const Duration(seconds: 90)),
    );
  }

  ApprovalRequestRecord copyWith({
    ApprovalStatus? status,
    String? selectedOptionId,
  }) {
    return ApprovalRequestRecord(
      approvalId: approvalId,
      callId: callId,
      bridgeId: bridgeId,
      toolName: toolName,
      title: title,
      kind: kind,
      source: source,
      workspace: workspace,
      commandOrPath: commandOrPath,
      explanation: explanation,
      riskLevel: riskLevel,
      requiresConfirmation: requiresConfirmation,
      locations: locations,
      rawInput: rawInput,
      options: options,
      status: status ?? this.status,
      selectedOptionId: selectedOptionId ?? this.selectedOptionId,
      createdAt: createdAt,
      expiresAt: expiresAt,
    );
  }
}

class TranscriptEntry {
  final String id;
  final String speaker; // 'user' | 'agent'
  final String text;
  final bool isFinal;
  final DateTime timestamp;

  const TranscriptEntry({
    required this.id,
    required this.speaker,
    required this.text,
    required this.isFinal,
    required this.timestamp,
  });

  TranscriptEntry copyWith({String? text, bool? isFinal}) {
    return TranscriptEntry(
      id: id,
      speaker: speaker,
      text: text ?? this.text,
      isFinal: isFinal ?? this.isFinal,
      timestamp: timestamp,
    );
  }
}

class TaskProgressItem {
  final String toolCallId;
  final String title;
  final String kind;
  final String status; // 'pending' | 'in_progress' | 'completed' | 'failed'
  final DateTime updatedAt;

  const TaskProgressItem({
    required this.toolCallId,
    required this.title,
    required this.kind,
    required this.status,
    required this.updatedAt,
  });

  TaskProgressItem copyWith({String? title, String? status}) {
    return TaskProgressItem(
      toolCallId: toolCallId,
      title: title ?? this.title,
      kind: kind,
      status: status ?? this.status,
      updatedAt: DateTime.now(),
    );
  }
}
